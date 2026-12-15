"""A8-A11, A18: TriggerLogic and ScrollLock stop_all; SYN_DROPPED filter."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from nekono.config import resolve
from nekono.engine import Engine
from nekono.inputdev import SynDroppedFilter, matches_device
from nekono.trigger import TriggerLogic

NO_CONFIG = Path("/tmp/nekono-config-does-not-exist.toml")

SCROLL = 70
HOME = 102
PAGEUP = 104
END = 107
PAGEDOWN = 109
MODIFIERS = [29, 97, 42, 54, 56, 100, 125, 126, 58]


def params(**overrides):
    values = [f"{key}={value}" for key, value in overrides.items()]
    out = resolve("play", values, config_path=NO_CONFIG)
    out.setdefault("chord_window", 0.040)
    return out


def test_a8_twenty_presses_100ms_apart_give_twenty_starts():
    logic = TriggerLogic(20, params(chord_window=0.040))
    starts = []
    for i in range(20):
        t = 10.0 + 0.100 * i
        commands = logic.feed(30, 1, t)
        assert commands == [("start", i + 1, i, 30)]
        starts.extend(commands)
        assert logic.feed(30, 0, t + 0.050) == [("up", 30)]
    assert len([c for c in starts if c[0] == "start"]) == 20
    assert logic.pointer == 20
    assert logic.current_vid == 20
    assert logic.pressed == set()


def test_a9_five_keys_within_30ms_give_one_start_and_four_joins():
    logic = TriggerLogic(5, params(chord_window=0.040))
    commands = []
    # 0, 7, 14, 21, 28 ms after the first key: all inside the 40 ms chord window.
    for n in range(5):
        commands.append(logic.feed(30 + n, 1, 1.000 + 0.007 * n))
    assert commands[0] == [("start", 1, 0, 30)]
    assert commands[1:] == [
        [("join", 1, 31)],
        [("join", 1, 32)],
        [("join", 1, 33)],
        [("join", 1, 34)],
    ]
    assert logic.pointer == 1
    assert logic.current_vid == 1
    assert logic.pressed == {30, 31, 32, 33, 34}


def test_chord_window_boundary_is_exclusive():
    logic = TriggerLogic(5, params(chord_window=0.040))
    assert logic.feed(30, 1, 2.000) == [("start", 1, 0, 30)]
    assert logic.feed(31, 1, 2.039) == [("join", 1, 31)]
    assert logic.feed(32, 1, 2.040) == [("start", 2, 1, 32)]


def test_a10_repeat_modifiers_control_keys_and_loop():
    logic = TriggerLogic(5, params(chord_window=0.040))
    # Modifiers are ignored completely and never enter pressed.
    for key in MODIFIERS:
        for value in (1, 2, 0):
            assert logic.feed(key, value, 0.100) == []
    assert logic.pressed == set()
    assert logic.pointer == 0 and logic.enabled is True and logic.current_vid == 0

    # Auto-repeat does nothing.
    assert logic.feed(30, 1, 2.000) == [("start", 1, 0, 30)]
    assert logic.feed(30, 2, 2.100) == []
    assert logic.feed(30, 2, 2.200) == []
    assert logic.pointer == 1 and logic.current_vid == 1
    assert logic.pressed == {30}
    assert logic.feed(30, 0, 2.250) == [("up", 30)]
    assert logic.pressed == set()

    # Home / PageUp / PageDown act on keydown only and never enter pressed.
    assert logic.feed(HOME, 1, 2.300) == []
    assert logic.pointer == 0
    assert logic.feed(PAGEUP, 1, 2.301) == []
    assert logic.pointer == 0  # already at the start
    for expected in (1, 2, 3, 4, 5, 5):
        assert logic.feed(PAGEDOWN, 1, 2.302) == []
        assert logic.pointer == expected
    assert logic.feed(PAGEUP, 1, 2.303) == []
    assert logic.pointer == 4
    for key in (HOME, PAGEUP, PAGEDOWN, SCROLL, END):
        assert logic.feed(key, 0, 2.304) == []
        assert key not in logic.pressed
    assert logic.pointer == 4

    # ScrollLock toggles enabled, clears pressed, and always stops all voices.
    assert logic.feed(HOME, 1, 2.305) == []
    assert logic.feed(31, 1, 2.400) == [("start", 2, 0, 31)]
    assert logic.pressed == {31}
    assert logic.feed(SCROLL, 1, 2.500) == [("stop_all",)]
    assert logic.enabled is False
    assert logic.pressed == set()
    # While disabled, keys still enter pressed but never trigger.
    assert logic.feed(50, 1, 2.600) == []
    assert logic.pressed == {50}
    assert logic.feed(50, 0, 2.650) == [("up", 50)]
    assert logic.pointer == 1 and logic.current_vid == 2
    assert logic.feed(SCROLL, 1, 2.700) == [("stop_all",)]
    assert logic.enabled is True
    assert logic.feed(51, 1, 2.800) == [("start", 3, 1, 51)]
    # End emits quit on keydown; keyup is ignored.
    assert logic.feed(END, 1, 2.900) == [("quit",)]
    assert logic.feed(END, 0, 2.950) == []

    # Loop: off stops at N; on wraps to 0.
    for loop_value, start_expected in ((False, []), (True, [("start", 3, 0, 40)])):
        loop_logic = TriggerLogic(2, params(chord_window=0.040, loop=str(loop_value).lower()))
        assert loop_logic.feed(30, 1, 1.0) == [("start", 1, 0, 30)]
        assert loop_logic.feed(31, 1, 1.1) == [("start", 2, 1, 31)]
        assert loop_logic.feed(40, 1, 2.0) == start_expected
        assert loop_logic.pointer == (1 if loop_value else 2)
        assert loop_logic.current_vid == (3 if loop_value else 2)


def test_a11_resync_releases_only_missing_keys():
    logic = TriggerLogic(5, params(chord_window=0.040))
    assert logic.feed(30, 1, 1.0) == [("start", 1, 0, 30)]
    assert logic.feed(31, 1, 1.1) == [("start", 2, 1, 31)]
    assert logic.feed(32, 1, 1.2) == [("start", 3, 2, 32)]
    assert logic.pressed == {30, 31, 32}

    assert logic.resync({31, 33}) == [("up", 30), ("up", 32)]
    assert logic.pressed == {31}
    assert logic.pointer == 3

    # A second resync with nothing missing emits nothing.
    assert logic.resync({31, 30, 40}) == []
    assert logic.pressed == {31}
    assert logic.resync(set()) == [("up", 31)]
    assert logic.pressed == set()


def test_a18_scrolllock_while_held_leaves_no_stuck_voice():
    sr, block = 1000, 50
    n = 1200
    left = np.full(n, 0.4, dtype=np.float32)
    audio = np.stack([left, left], axis=1)
    engine_params = params(
        blocksize=block,
        chord_window=0.040,
        fade_in_ms=0,
        xfade_ms=12,
        release_ms=120,
        tail_fade_ms=30,
        min_hold_ms=120,
        master_gain=1,
        policy="cut",
    )
    slices = [{"i": 0, "start": 0, "end": 1000, "eff_end": 800, "kind": "long"}]
    logic = TriggerLogic(1, engine_params)
    engine = Engine(audio, slices, sr, engine_params)

    def apply(cmds):
        for cmd in cmds:
            if cmd[0] != "quit":
                engine.push(cmd)

    apply(logic.feed(30, 1, 0.000))
    out = [engine.process(block).copy()]
    # ScrollLock while key 30 is still held, then release key 30.
    apply(logic.feed(SCROLL, 1, 0.050))
    apply(logic.feed(30, 0, 0.055))
    assert logic.enabled is False and logic.pressed == set()
    out.append(engine.process(block).copy())
    # A normal key while disabled must not start anything.
    apply(logic.feed(40, 1, 0.100))
    apply(logic.feed(40, 0, 0.150))

    for _ in range(40):
        if not engine.has_active():
            break
        out.append(engine.process(block).copy())
    out.append(engine.process(block).copy())
    assert not engine.has_active()
    rendered = np.concatenate(out, axis=0)
    # release_ms=120 starting no later than age 120 => done before eff_end=800.
    nonzero = np.flatnonzero(np.any(np.abs(rendered) > 1e-7, axis=1))
    assert int(nonzero[-1]) + 1 <= 800
    assert np.all(rendered[800:] == 0.0)
    assert logic.pointer == 1 and logic.current_vid == 1

    # Re-enabling with ScrollLock must allow a fresh trigger, and key 30 is not stuck.
    apply(logic.feed(SCROLL, 1, 0.800))
    assert logic.enabled is True
    apply(logic.feed(HOME, 1, 0.900))
    assert logic.pointer == 0
    apply(logic.feed(41, 1, 1.000))
    engine.process(block)
    assert engine.has_active()


def test_syn_dropped_filter_and_device_name_filter():
    flt = SynDroppedFilter()
    assert flt.classify(1, 30) == "pass"
    assert flt.classify(0, 0) == "sync"  # ordinary SYN_REPORT
    assert flt.classify(0, 3) == "drop"  # SYN_DROPPED
    assert flt.dropping is True
    assert flt.classify(1, 31) == "drop"  # key event while dropping
    assert flt.classify(0, 0) == "resync"  # next SYN_REPORT
    assert flt.dropping is False
    assert flt.classify(1, 31) == "pass"
    assert flt.classify(0, 3) == "drop"
    assert flt.classify(0, 3) == "drop"
    assert flt.classify(0, 0) == "resync"
    assert flt.dropping is False

    assert matches_device("AT Translated Set 2 keyboard", None, []) is True
    assert matches_device("AT Translated Set 2 keyboard", "keyboard", []) is True
    assert matches_device("AT Translated Set 2 keyboard", "mouse", []) is False
    assert matches_device("AT Translated Set 2 keyboard", None, ["virtual"]) is True
    assert matches_device("Virtual Keyboard", None, ["Virtual"]) is False
    assert matches_device("Virtual Keyboard", "Key", ["Virtual"]) is False
