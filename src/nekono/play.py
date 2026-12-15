"""Play assembly: live keyboard playback and offline scripted rendering."""

from __future__ import annotations

import json
import math
import os
import signal
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from .audio_io import load_audio, open_output_stream, output_samplerate, prepare_playback
from .config import resolve
from .engine import Engine
from .songfile import NekonoError, read_song
from .trigger import TriggerLogic


# ---------------------------------------------------------------------------
# Offline mode
# ---------------------------------------------------------------------------

def _load_events(path: str | os.PathLike[str]) -> list[dict[str, Any]]:
    script_path = Path(path)
    if not script_path.is_file():
        raise NekonoError(f"berkas skrip tidak ditemukan: {script_path}")
    try:
        raw = json.loads(script_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
        raise NekonoError(f"skrip event rusak: {script_path}: {exc}") from exc
    if not isinstance(raw, list):
        raise NekonoError("skrip event harus berupa daftar JSON")
    events: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise NekonoError(f"event {index} harus objek JSON")
        t = item.get("t")
        key = item.get("key")
        down = item.get("down")
        if isinstance(t, bool) or not isinstance(t, (int, float)) or not math.isfinite(float(t)) or t < 0:
            raise NekonoError(f"event {index}: t harus angka >= 0")
        if isinstance(key, bool) or not isinstance(key, int):
            raise NekonoError(f"event {index}: key harus kode tombol Linux (bulat)")
        if not isinstance(down, bool):
            raise NekonoError(f"event {index}: down harus true atau false")
        events.append({"t": float(t), "key": key, "down": down, "order": index})
    # Stable sort: events with the same time keep script order.
    events.sort(key=lambda item: (item["t"], item["order"]))
    return events


def render_offline(
    song_dir: str | os.PathLike[str],
    script_path: str | os.PathLike[str],
    render_path: str | os.PathLike[str],
    *,
    set_values: list[str] | tuple[str, ...] = (),
    config_path: str | os.PathLike[str] = "config.toml",
) -> np.ndarray:
    """Run a scripted event list through TriggerLogic and Engine, then write WAV."""
    directory = Path(song_dir)
    song = read_song(directory)
    if not song["slices"]:
        raise NekonoError("slices kosong; jalankan prepare atau edit terlebih dahulu")
    params = resolve("play", set_values, config_path=config_path)
    audio, sr = load_audio(directory, song)
    blocksize = int(params["blocksize"])
    events = _load_events(script_path)

    events_by_block: dict[int, list[dict[str, Any]]] = {}
    max_event_block = -1
    for event in events:
        block = int(math.floor(event["t"] * sr / blocksize))
        events_by_block.setdefault(block, []).append(event)
        max_event_block = max(max_event_block, block)

    trigger = TriggerLogic(len(song["slices"]), params)
    engine = Engine(audio, song["slices"], sr, params)

    chunks: list[np.ndarray] = []
    accepting = True

    def run_block(block_index: int) -> None:
        nonlocal accepting
        for event in events_by_block.get(block_index, []):
            if not accepting:
                continue
            value = 1 if event["down"] else 0
            commands = trigger.feed(int(event["key"]), value, event["t"])
            for cmd in commands:
                if cmd[0] == "quit":
                    accepting = False
                elif accepting:
                    engine.push(cmd)
        chunks.append(engine.process(blocksize).copy())

    # Phase 1: all blocks that contain scripted events (including silence gaps).
    for block in range(0, max_event_block + 1):
        run_block(block)
    # Phase 2: let every voice finish.
    while engine.has_active():
        chunks.append(engine.process(blocksize).copy())
    # Phase 3: deterministic 0.5 s tail of silence.
    tail_blocks = int(math.ceil(0.5 * sr / blocksize))
    for _ in range(tail_blocks):
        chunks.append(engine.process(blocksize).copy())

    rendered = (
        np.concatenate(chunks, axis=0).astype(np.float32, copy=False)
        if chunks
        else np.zeros((0, 2), dtype=np.float32)
    )
    out_path = Path(render_path)
    try:
        if out_path.parent and not out_path.parent.exists():
            out_path.parent.mkdir(parents=True, exist_ok=True)
        sf.write(out_path, rendered, sr, subtype="PCM_16", format="WAV")
    except Exception as exc:
        raise NekonoError(f"gagal menulis hasil render: {out_path}: {exc}") from exc
    return rendered


def _run_offline(args) -> int:
    script = args.script
    render = args.render
    if (script is None) != (render is None):
        raise NekonoError("mode offline butuh --script dan --render sekaligus")
    rendered = render_offline(args.song, script, render, set_values=list(args.set or []))
    print(f"Dirender: {render} ({len(rendered)} sample)")
    return 0


# ---------------------------------------------------------------------------
# Live mode
# ---------------------------------------------------------------------------

def _print_devices(args) -> int:
    from .inputdev import discover_keyboards

    devices, errors = discover_keyboards(args.device, args.exclude or [])
    try:
        if not devices:
            if errors:
                print("Tidak ada device keyboard yang bisa dibuka; periksa keanggotaan grup input.")
            else:
                print("Tidak ada device keyboard yang cocok.")
            return 0
        for device in devices:
            print(f"{device.name}\t{device.path}\t{device.phys}")
        return 0
    finally:
        for device in devices:
            try:
                device.close()
            except OSError:
                pass


def _format_command(cmd: tuple) -> str:
    return ":".join(str(part) for part in cmd)


def _run_live(args) -> int:
    from .inputdev import discover_keyboards, run_input_loop

    song_dir = Path(args.song)
    song = read_song(song_dir)
    if not song["slices"]:
        raise NekonoError("slices kosong; jalankan prepare atau edit terlebih dahulu")
    params = resolve("play", list(args.set or []))
    audio, sr = load_audio(song_dir, song)

    # Keyboard discovery comes before audio setup so a missing/blocked keyboard
    # always reports the input-group hint required by the spec.
    devices, errors = discover_keyboards(args.device, args.exclude or [])
    if not devices:
        detail = f" ({errors[0]})" if errors else ""
        raise NekonoError(
            "tidak ada device keyboard yang bisa dibuka; periksa keanggotaan grup input "
            f"(sudo usermod -aG input $USER, lalu login ulang){detail}"
        )

    quit_event = threading.Event()
    stream = None
    input_thread: threading.Thread | None = None
    previous_handlers: dict[int, Any] = {}
    debug = bool(args.debug)
    latency_log: deque[tuple[int, float]] = deque()

    try:
        device_sr = output_samplerate()
        audio_play, slices_play, _ratio = prepare_playback(audio, song["slices"], sr, device_sr)
        engine = Engine(audio_play, slices_play, device_sr, params)
        trigger = TriggerLogic(len(slices_play), params)
        pending_recv: dict[int, float] = {}

        def handle_commands(commands: list[tuple], event: Any | None) -> None:
            t_recv = time.monotonic()
            if event is not None:
                try:
                    t_event = float(event.timestamp())
                except Exception:
                    t_event = float("nan")
                key_text = str(getattr(event, "code", "-"))
            else:
                t_event = float("nan")
                key_text = "-"
            for cmd in commands:
                if cmd[0] == "quit":
                    quit_event.set()
                    continue
                if debug and cmd[0] == "start":
                    pending_recv[int(cmd[1])] = t_recv
                engine.push(cmd)
            if debug and commands:
                text = " ".join(_format_command(cmd) for cmd in commands)
                print(
                    f"trigger key={key_text} t_event={t_event:.6f} t_recv={t_recv:.6f} {text}",
                    flush=True,
                )

        def audio_callback(outdata, frames, time_info, status) -> None:
            # No print, no lock, no I/O here. Only mix and copy.
            out = engine.process(frames)
            np.copyto(outdata, out)
            if debug:
                dac_time = float(time_info.outputBufferDacTime)
                for vid, _key in engine.last_started:
                    recv = pending_recv.pop(vid, None)
                    if recv is not None:
                        latency_log.append((vid, (dac_time - recv) * 1000.0))

        stream = open_output_stream(audio_callback, device_sr, int(params["blocksize"]))

        def request_quit(signum, frame) -> None:
            quit_event.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                previous_handlers[sig] = signal.getsignal(sig)
                signal.signal(sig, request_quit)
            except (ValueError, OSError):
                pass

        try:
            stream.start()
        except Exception as exc:
            raise NekonoError(f"tidak bisa memulai output audio: {exc}") from exc

        input_thread = threading.Thread(
            target=run_input_loop,
            args=(devices, trigger, handle_commands, quit_event),
            kwargs={"debug": debug},
            name="nekono-input",
            daemon=True,
        )
        input_thread.start()

        n_slices = len(slices_play)

        def draw_status() -> None:
            pointer = int(trigger.pointer)
            if pointer < n_slices:
                status = f"{pointer}/{n_slices} {slices_play[pointer]['kind']}"
            else:
                status = f"{pointer}/{n_slices} selesai"
            sys.stdout.write("\r" + status + "   ")
            sys.stdout.flush()

        last_status = 0.0
        if not debug:
            draw_status()
            last_status = time.monotonic()

        while not quit_event.wait(0.1):
            now = time.monotonic()
            if debug:
                while latency_log:
                    vid, latency_ms = latency_log.popleft()
                    print(f"latency vid={vid} estimasi={latency_ms:.2f} ms", flush=True)
            elif now - last_status >= 0.1:
                draw_status()
                last_status = now

        if not debug:
            sys.stdout.write("\n")
            sys.stdout.flush()
    finally:
        quit_event.set()
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass
        if input_thread is not None:
            input_thread.join(timeout=1.0)
        for device in devices:
            try:
                device.close()
            except OSError:
                pass
        for sig, handler in previous_handlers.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass
        if debug:
            while latency_log:
                vid, latency_ms = latency_log.popleft()
                print(f"latency vid={vid} estimasi={latency_ms:.2f} ms", flush=True)
            try:
                print(f"clip={engine.clip_count}", flush=True)
            except NameError:
                pass
    return 0


def run_play(args) -> int:
    """Entry from the CLI for live and offline modes."""
    if args.list_devices:
        return _print_devices(args)
    if not args.song:
        raise NekonoError("folder lagu tidak diberikan")
    if args.script is not None or args.render is not None:
        return _run_offline(args)
    return _run_live(args)
