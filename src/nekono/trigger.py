"""Keyboard trigger logic (Linux input key codes as integers). No evdev import."""

from __future__ import annotations

from typing import Any

# Linux input key codes (include/uapi/linux/input-event-codes.h).
KEY_SCROLLLOCK = 70
KEY_HOME = 102
KEY_PAGEUP = 104
KEY_END = 107
KEY_PAGEDOWN = 109

KEY_LEFTCTRL = 29
KEY_RIGHTCTRL = 97
KEY_LEFTSHIFT = 42
KEY_RIGHTSHIFT = 54
KEY_LEFTALT = 56
KEY_RIGHTALT = 100
KEY_LEFTMETA = 125
KEY_RIGHTMETA = 126
KEY_CAPSLOCK = 58

CONTROL_KEYS = frozenset({KEY_SCROLLLOCK, KEY_HOME, KEY_PAGEUP, KEY_PAGEDOWN, KEY_END})
MODIFIER_KEYS = frozenset(
    {
        KEY_LEFTCTRL,
        KEY_RIGHTCTRL,
        KEY_LEFTSHIFT,
        KEY_RIGHTSHIFT,
        KEY_LEFTALT,
        KEY_RIGHTALT,
        KEY_LEFTMETA,
        KEY_RIGHTMETA,
        KEY_CAPSLOCK,
    }
)

VALUE_UP = 0
VALUE_DOWN = 1
VALUE_REPEAT = 2


class TriggerLogic:
    """Turn key events into engine commands.

    ``feed`` takes ``value``: 1 = keydown, 0 = keyup, 2 = auto-repeat.
    ``t`` is the kernel event timestamp in seconds.
    """

    def __init__(self, n_slices: int, params: dict[str, Any]):
        self.n_slices = max(0, int(n_slices))
        self.chord_window = float(params.get("chord_window", 0.040))
        self.loop = bool(params.get("loop", False))

        self.pointer = 0
        self.enabled = True
        self.last_trigger = float("-inf")
        self.current_vid = 0
        self.pressed: set[int] = set()

    def feed(self, key: int, value: int, t: float) -> list[tuple]:
        key = int(key)
        if key in MODIFIER_KEYS:
            return []
        if value == VALUE_REPEAT:
            return []

        if key in CONTROL_KEYS:
            # Control keys act on keydown only and never enter ``pressed``.
            if value != VALUE_DOWN:
                return []
            if key == KEY_SCROLLLOCK:
                self.enabled = not self.enabled
                self.pressed.clear()
                return [("stop_all",)]
            if key == KEY_HOME:
                self.pointer = 0
                return []
            if key == KEY_PAGEUP:
                self.pointer = max(0, self.pointer - 1)
                return []
            if key == KEY_PAGEDOWN:
                self.pointer = min(self.n_slices, self.pointer + 1)
                return []
            if key == KEY_END:
                return [("quit",)]
            return []

        if value == VALUE_UP:
            self.pressed.discard(key)
            return [("up", key)]
        if value != VALUE_DOWN:
            return []

        self.pressed.add(key)
        if not self.enabled:
            return []
        if t - self.last_trigger < self.chord_window:
            return [("join", self.current_vid, key)]
        if self.pointer >= self.n_slices:
            if self.loop:
                self.pointer = 0
            else:
                return []
        self.current_vid += 1
        self.last_trigger = t
        command = ("start", self.current_vid, self.pointer, key)
        self.pointer += 1
        return [command]

    def resync(self, active_keys: set[int]) -> list[tuple]:
        """Release pressed keys that are no longer held after SYN_DROPPED."""
        current = {int(key) for key in active_keys}
        missing = sorted(self.pressed - current)
        commands = [("up", key) for key in missing]
        self.pressed &= current
        return commands
