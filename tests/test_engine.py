"""A12-A17, A19: engine voices, envelopes, POLICY, and voice limit."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from nekono.config import resolve
from nekono.engine import Engine

NO_CONFIG = Path("/tmp/nekono-config-does-not-exist.toml")


def play_params(**overrides):
    values = [f"{key}={value}" for key, value in overrides.items()]
    return resolve("play", values, config_path=NO_CONFIG)


def make_audio(n: int, sr: int = 1000) -> np.ndarray:
    """A deterministic, slowly rising stereo source (both channels equal)."""
    t = np.arange(n, dtype=np.float64)
    left = 0.30 + 0.55 * (t / max(1, n - 1))
    stereo = np.stack([left, left], axis=1).astype(np.float32)
    return stereo


def sl(i: int, start: int, end: int, eff_end: int, kind: str) -> dict:
    return {"i": i, "start": start, "end": end, "eff_end": eff_end, "kind": kind}


def run_blocks(engine: Engine, count: int, commands: dict[int, list[tuple]] | None = None) -> np.ndarray:
    blocks = []
    for b in range(count):
        for cmd in (commands or {}).get(b, []):
            engine.push(cmd)
        blocks.append(engine.process(engine.blocksize).copy())
    return np.concatenate(blocks, axis=0)


def run_until_done(engine: Engine, max_blocks: int = 200) -> np.ndarray:
    blocks = []
    for _ in range(max_blocks):
        blocks.append(engine.process(engine.blocksize).copy())
        if not engine.has_active():
            break
    else:  # pragma: no cover
        raise AssertionError("voice tidak pernah selesai")
    return np.concatenate(blocks, axis=0)


def test_a12_quick_tap_short_plays_to_eff_end_with_tail_fade():
    sr, block = 1000, 50
    audio = make_audio(800)
    params = play_params(
        blocksize=block,
        fade_in_ms=0,
        tail_fade_ms=30,
        release_ms=120,
        min_hold_ms=120,
        xfade_ms=10,
        master_gain=1,
        policy="cut",
    )
    eff_end = 200
    engine = Engine(audio, [sl(0, 0, 300, eff_end, "short")], sr, params)
    engine.push(("start", 1, 0, 30))
    first = engine.process(block)
    engine.push(("up", 30))  # a key-up on a short slice is ignored
    blocks = [first.copy()]
    while engine.has_active():
        blocks.append(engine.process(block).copy())
    blocks.append(engine.process(block).copy())
    out = np.concatenate(blocks, axis=0)

    ages = np.arange(eff_end)
    env = np.ones(eff_end)
    env[-30:] = (eff_end - ages[-30:]) / 30.0
    expected = audio[:eff_end] * env[:, None]
    np.testing.assert_allclose(out[:eff_end], expected, atol=1e-6)
    np.testing.assert_array_equal(out[eff_end:], 0.0)
    # The key-up did not schedule a release on a short voice.
    assert engine.release == 120


def test_a13_quick_tap_long_lasts_min_hold_plus_release():
    sr, block = 1000, 50
    audio = make_audio(1500)
    params = play_params(
        blocksize=block,
        fade_in_ms=0,
        tail_fade_ms=30,
        release_ms=120,
        min_hold_ms=120,
        master_gain=1,
        policy="cut",
    )
    engine = Engine(audio, [sl(0, 0, 1000, 1000, "long")], sr, params)
    engine.push(("start", 1, 0, 30))
    engine.push(("up", 30))  # keydown and keyup at the same block boundary => age 0
    blocks = [engine.process(block).copy()]  # first block also drains start/up
    while engine.has_active():
        blocks.append(engine.process(block).copy())
    blocks.append(engine.process(block).copy())
    out = np.concatenate(blocks, axis=0)

    nonzero = np.flatnonzero(np.any(np.abs(out) > 1e-7, axis=1))
    duration = int(nonzero[-1]) + 1
    assert abs(duration - (120 + 120)) <= 2, duration
    ages = np.arange(120, 240)
    env = 1.0 - (ages - 120) / 120.0
    np.testing.assert_allclose(out[120:240, 0], audio[120:240, 0] * env, atol=1e-6)
    np.testing.assert_array_equal(out[240:], 0.0)


def test_a14_hold_long_plays_full_then_silence():
    sr, block = 1000, 50
    audio = make_audio(1500)
    params = play_params(
        blocksize=block,
        fade_in_ms=0,
        tail_fade_ms=30,
        release_ms=120,
        min_hold_ms=120,
        master_gain=1,
        policy="cut",
    )
    eff_end = 1000
    engine = Engine(audio, [sl(0, 0, 1000, eff_end, "long")], sr, params)
    engine.push(("start", 1, 0, 30))  # key stays held
    out = run_until_done(engine, max_blocks=40)
    out = np.concatenate([out, engine.process(block)], axis=0)

    ages = np.arange(eff_end)
    env = np.ones(eff_end)
    env[-30:] = (eff_end - ages[-30:]) / 30.0
    expected = audio[:eff_end] * env[:, None]
    np.testing.assert_allclose(out[:eff_end], expected, atol=1e-6)
    np.testing.assert_array_equal(out[eff_end:], 0.0)


def test_a15_chord_releases_long_only_after_last_owner():
    sr, block = 1000, 50
    audio = make_audio(1400)
    params = play_params(
        blocksize=block,
        fade_in_ms=0,
        tail_fade_ms=30,
        release_ms=120,
        min_hold_ms=120,
        master_gain=1,
        policy="cut",
    )
    eff_end = 1000
    engine = Engine(audio, [sl(0, 0, 1000, eff_end, "long")], sr, params)

    engine.push(("start", 1, 0, 30))
    engine.push(("join", 1, 31))
    engine.push(("join", 1, 32))
    b0 = engine.process(block).copy()
    assert engine._voices[0].owners == {30, 31, 32}

    engine.push(("up", 30))
    b1 = engine.process(block).copy()
    assert engine._voices[0].release_start is None

    engine.push(("up", 31))
    b2 = engine.process(block).copy()
    assert engine._voices[0].release_start is None
    assert engine._voices[0].owners == {32}

    engine.push(("up", 32))
    b3 = engine.process(block).copy()
    assert engine._voices[0].release_start == 150  # age at start of block 3
    rest = run_until_done(engine, max_blocks=40)
    out = np.concatenate([b0, b1, b2, b3, rest, engine.process(block)], axis=0)

    # No fade before the last owner releases at age 150.
    np.testing.assert_allclose(out[:150], audio[:150], atol=1e-6)
    ages = np.arange(150, 270)
    env = 1.0 - (ages - 150) / 120.0
    np.testing.assert_allclose(out[150:270, 0], audio[150:270, 0] * env, atol=1e-6)
    np.testing.assert_array_equal(out[270:], 0.0)


@pytest.mark.parametrize("policy", ["cut", "layer"])
def test_a16_cut_vs_layer(policy):
    sr, block = 1000, 50
    audio = make_audio(2000)
    params = play_params(
        blocksize=block,
        fade_in_ms=0,
        xfade_ms=20,
        tail_fade_ms=30,
        release_ms=120,
        min_hold_ms=120,
        master_gain=1,
        policy=policy,
    )
    slices = [
        sl(0, 0, 1000, 1000, "long"),      # A: 1000 ms
        sl(1, 1000, 1300, 1200, "short"),  # B: 200 ms
    ]
    engine = Engine(audio, slices, sr, params)
    commands = {
        0: [("start", 1, 0, 30)],          # hold A
        1: [("start", 2, 1, 40)],          # tap B
        2: [("up", 40)],
    }
    out = run_blocks(engine, 12, commands)  # 600 samples
    src_a = audio[:1000, 0]
    src_b = audio[1000:1200, 0]

    if policy == "cut":
        # Around sample 60: A is 10 samples into a 20-sample forced fade; B is at age 10.
        expected_60 = src_a[60] * 0.5 + src_b[10]
        assert out[60, 0] == pytest.approx(expected_60, abs=1e-6)
        # After the fade (age >= 70) only B remains.
        expected_100 = src_b[50]
        assert out[100, 0] == pytest.approx(expected_100, abs=1e-6)
        # After B ends, A is already gone.
        np.testing.assert_array_equal(out[300:], 0.0)
    else:
        # A (long, still held) keeps playing in full while B starts and ends.
        assert out[60, 0] == pytest.approx(src_a[60] + src_b[10], abs=1e-6)
        assert out[150, 0] == pytest.approx(src_a[150] + src_b[100], abs=1e-6)
        # B is done at global sample 250; A continues alone.
        assert out[300, 0] == pytest.approx(src_a[300], abs=1e-6)
        assert out[599, 0] == pytest.approx(src_a[599], abs=1e-6)


def test_a17_no_clicks_in_fade_region_and_eff_end():
    sr = 44100
    n = 20000
    audio = np.zeros((n, 2), dtype=np.float32)
    t = np.arange(8000) / sr
    wave = (0.8 * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)
    audio[:8000, 0] = wave
    audio[:8000, 1] = wave
    block = 256
    params = play_params(
        blocksize=block,
        fade_in_ms=0,
        xfade_ms=12,
        tail_fade_ms=30,
        release_ms=120,
        min_hold_ms=120,
        master_gain=1,
        policy="cut",
    )
    slices = [sl(0, 0, 8000, 8000, "long"), sl(1, 8000, 12000, 11000, "short")]
    engine = Engine(audio, slices, sr, params)
    commands = {
        0: [("start", 1, 0, 30)],
        10: [("start", 2, 1, 40)],  # cut at age 10*256 = 2560
    }
    out = run_blocks(engine, 16, commands)[:, 0]
    source_limit = 1.1 * float(np.max(np.abs(np.diff(audio[:8000, 0]))))
    xfade_start = 10 * block
    xfade_end = xfade_start + engine.xfade
    fade_region = out[xfade_start - 1 : xfade_end + 3]
    assert np.max(np.abs(np.diff(fade_region))) <= source_limit

    # Second engine: a long held voice ends at eff_end with the tail fade.
    audio2 = np.zeros((12000, 2), dtype=np.float32)
    full = (0.8 * np.sin(2.0 * np.pi * 220.0 * np.arange(9000) / sr)).astype(np.float32)
    audio2[:9000, 0] = full
    audio2[:9000, 1] = full
    engine2 = Engine(audio2, [sl(0, 0, 9000, 9000, "long")], sr, params)
    engine2.push(("start", 1, 0, 30))
    out2 = run_until_done(engine2, max_blocks=100)[:, 0]
    out2 = np.concatenate([out2, engine2.process(block)[:, 0]])
    tail_start = 9000 - engine2.tail_fade
    tail_and_end = out2[tail_start - 1 : 9000 + 3]
    source_limit2 = 1.1 * float(np.max(np.abs(np.diff(full))))
    assert np.max(np.abs(np.diff(tail_and_end))) <= source_limit2
    np.testing.assert_array_equal(out2[9000:], 0.0)


def test_a19_max_voices_with_layer_and_many_held_keys():
    sr, block = 1000, 20
    audio = make_audio(4000)
    params = play_params(
        blocksize=block,
        policy="layer",
        max_voices=3,
        xfade_ms=10,
        fade_in_ms=0,
        tail_fade_ms=30,
        release_ms=120,
        min_hold_ms=120,
        master_gain=1,
    )
    slices = [sl(i, i * 500, (i + 1) * 500, (i + 1) * 500, "long") for i in range(6)]
    engine = Engine(audio, slices, sr, params)
    max_seen = 0
    for i in range(6):
        engine.push(("start", i + 1, i, 30 + i))  # every key stays held
        engine.process(block)
        sustained = [
            v for v in engine._voices if not v.done and v.forced is None and v.release_start is None
        ]
        max_seen = max(max_seen, len(sustained))
        assert len(sustained) <= 3
        assert len(engine._voices) <= 3
    assert max_seen == 3
    # The three most recent long voices are the ones still sounding.
    assert sorted(v.slice_i for v in engine._voices if not v.done) == [3, 4, 5]
