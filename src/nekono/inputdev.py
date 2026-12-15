"""evdev keyboard input: device discovery, SYN_DROPPED filtering, selector loop."""

from __future__ import annotations

import selectors
import time
from typing import Any, Callable, Iterable

from .songfile import NekonoError

KEY_A = 30  # Linux input code used by the spec to recognise keyboards.

EV_SYN = 0
SYN_REPORT = 0
SYN_DROPPED = 3
EV_KEY = 1


def _load_evdev():
    try:
        import evdev  # type: ignore

        return evdev
    except Exception as exc:  # pragma: no cover - depends on the system
        raise NekonoError(f"evdev tidak tersedia: {exc}") from exc


def matches_device(name: str, device_filter: str | None, excludes: Iterable[str]) -> bool:
    """True when the device name passes --device and --exclude filters."""
    if device_filter and device_filter not in name:
        return False
    return not any(substr and substr in name for substr in excludes)


class SynDroppedFilter:
    """Classify evdev events around SYN_DROPPED.

    Returns one of: ``"pass"`` (deliver to trigger), ``"drop"`` (discard),
    ``"sync"`` (ordinary SYN event, discard), ``"resync"`` (SYN_REPORT after a
    drop: caller must resync active keys and discard this event).
    """

    def __init__(self) -> None:
        self.dropping = False

    def classify(self, event_type: int, event_code: int) -> str:
        if event_type == EV_SYN:
            if event_code == SYN_DROPPED:
                self.dropping = True
                return "drop"
            if event_code == SYN_REPORT and self.dropping:
                self.dropping = False
                return "resync"
            return "sync"
        return "drop" if self.dropping else "pass"


def discover_keyboards(
    device_filter: str | None = None,
    excludes: Iterable[str] = (),
) -> tuple[list[Any], list[str]]:
    """Open every readable keyboard device (EV_KEY with KEY_A) that passes the filters.

    Returns ``(devices, errors)``; the caller owns and must close the devices.
    """
    evdev = _load_evdev()
    excludes = list(excludes)
    paths = sorted(evdev.list_devices())
    devices: list[Any] = []
    errors: list[str] = []
    for path in paths:
        try:
            device = evdev.InputDevice(path)
        except OSError as exc:
            errors.append(f"{path}: {exc}")
            continue
        try:
            name = device.name or ""
            if not matches_device(name, device_filter, excludes):
                device.close()
                continue
            capabilities = device.capabilities()
            key_codes = capabilities.get(evdev.ecodes.EV_KEY, [])
            if KEY_A not in key_codes:
                device.close()
                continue
            devices.append(device)
        except OSError as exc:
            errors.append(f"{path}: {exc}")
            try:
                device.close()
            except OSError:
                pass
    return devices, errors


def union_active_keys(devices: Iterable[Any]) -> set[int]:
    keys: set[int] = set()
    for device in devices:
        try:
            keys.update(int(key) for key in device.active_keys())
        except OSError:
            continue
    return keys


def run_input_loop(
    devices: list[Any],
    trigger: Any,
    handle_commands: Callable[[list[tuple], Any | None], None],
    stop_event: Any,
    debug: bool = False,
) -> None:
    """Read all devices with one selector until stop_event is set.

    Runs in the input thread. After SYN_DROPPED all events are discarded up to
    the next SYN_REPORT, then TriggerLogic.resync(union(active_keys)) is applied.
    """
    evdev = _load_evdev()
    selector = selectors.DefaultSelector()
    for device in devices:
        try:
            selector.register(device.fileno(), selectors.EVENT_READ, device)
        except (OSError, ValueError):
            continue
    syn_filter = SynDroppedFilter()
    try:
        while not stop_event.is_set():
            try:
                ready = selector.select(timeout=0.1)
            except InterruptedError:
                continue
            for key, _mask in ready:
                device = key.data
                try:
                    events = list(device.read())
                except BlockingIOError:
                    continue
                except OSError:
                    try:
                        selector.unregister(key.fd)
                    except Exception:
                        pass
                    continue
                for event in events:
                    if stop_event.is_set():
                        return
                    action = syn_filter.classify(int(event.type), int(event.code))
                    if action == "resync":
                        commands = trigger.resync(union_active_keys(devices))
                        if commands:
                            handle_commands(commands, event)
                        continue
                    if action != "pass":
                        continue
                    if int(event.type) != int(evdev.ecodes.EV_KEY):
                        continue
                    commands = trigger.feed(int(event.code), int(event.value), float(event.timestamp()))
                    if commands:
                        handle_commands(commands, event)
    finally:
        selector.close()


def list_devices_text(devices: Iterable[Any]) -> str:
    return "\n".join(f"{device.name}\t{device.path}\t{device.phys}" for device in devices)
