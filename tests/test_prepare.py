"""A1-A4: prepare analysis and procedure S on synthetic fixtures."""

from __future__ import annotations

import librosa
import numpy as np
import pytest

from nekono.config import resolve
from nekono.prepare import analyze_stereo
from nekono.slicing import build
from tests.fixtures import gen


def _prepare_fixture(stereo: np.ndarray, **overrides):
    params = resolve("prepare")
    params.update(overrides)
    sr = int(params["sr"])
    # Trim shift of the raw fixture, for converting known original times to
    # times inside the trimmed analysis audio.
    raw_mono = np.mean(stereo, axis=1, dtype=np.float32)
    _, idx = librosa.effects.trim(raw_mono, top_db=50)
    shift_s = float(idx[0]) / sr
    candidates, processed = analyze_stereo(stereo, sr, params)
    mono = np.mean(processed, axis=1, dtype=np.float32)
    candidates, slices = build(candidates, mono, sr, params)
    return candidates, slices, processed, sr, shift_s


def _closest_distance_s(starts_s: list[float], expected_s: float) -> float:
    return min(abs(value - expected_s) for value in starts_s)


def test_a1_plucks_at_known_times():
    pluck_times = [0.5, 1.2, 1.9, 2.6, 3.3, 4.0]
    stereo = gen.song_plucks(pluck_times=pluck_times)
    _, slices, _, sr, shift = _prepare_fixture(stereo)
    starts_s = [sl["start"] / sr for sl in slices]
    for t in pluck_times:
        expected = t - shift
        assert _closest_distance_s(starts_s, expected) <= 0.030, (t, expected, starts_s)
    # No extra active boundaries on the default threshold.
    assert len(slices) == len(pluck_times)
    # Candidates are sorted, unique, and active flags are derived by S1.
    t_values = [sl["start"] for sl in slices]
    assert t_values == sorted(set(t_values))


def test_a2_long_note_between_plucks_is_long():
    pluck_times = [0.4, 1.0, 1.6, 5.1, 5.7, 6.3]
    long_time = 2.2
    stereo = gen.song_long_between_plucks()
    _, slices, _, sr, shift = _prepare_fixture(stereo)
    starts_s = [sl["start"] / sr for sl in slices]

    long_index = int(np.argmin([abs(s - (long_time - shift)) for s in starts_s]))
    assert abs(starts_s[long_index] - (long_time - shift)) <= 0.030
    long_slice = slices[long_index]
    assert long_slice["kind"] == "long"
    assert 2.2 <= (long_slice["eff_end"] - long_slice["start"]) / sr <= 2.7

    for t in pluck_times:
        index = int(np.argmin([abs(s - (t - shift)) for s in starts_s]))
        assert abs(starts_s[index] - (t - shift)) <= 0.030, (t, starts_s)
        assert slices[index]["kind"] == "short", (t, slices[index])


def test_a3_slow_song_has_no_long_slices():
    stereo = gen.song_slow()
    _, slices, _, sr, _ = _prepare_fixture(stereo)
    assert len(slices) == 8
    lengths = [(sl["eff_end"] - sl["start"]) / sr for sl in slices]
    assert all(0.8 <= length <= 1.1 for length in lengths), lengths
    assert all(sl["kind"] == "short" for sl in slices)
    assert not any(sl["kind"] == "long" for sl in slices)


def test_a4_noise_prefix_does_not_become_first_boundary():
    first_note_s = 0.30 + 0.90  # noise prefix plus first pluck offset
    stereo = gen.song_noise_prefix()
    candidates, slices, _, sr, _ = _prepare_fixture(stereo)
    first_start_s = slices[0]["start"] / sr
    assert abs(first_start_s - first_note_s) <= 0.030, first_start_s
    # The noise region is present in the analysis audio, but it has no active boundary.
    assert len(slices) == 8
    early_active = [c for c in candidates if c["t"] / sr < 0.6 and c["active"]]
    assert early_active == []


def test_manual_boundaries_survive_distance_rule():
    """S2: manual candidate wins against a close automatic candidate."""
    sr = 1000
    audio = np.ones(sr * 2, dtype=np.float32) * 0.1
    candidates = [
        {"t": 200, "strength": 1.0, "active": True, "manual": True},
        {"t": 250, "strength": 1.0, "active": True, "manual": False},
    ]
    params = resolve("prepare", ["min_slice_ms=80"])
    out, slices = build(candidates, audio, sr, params)
    assert out[0]["active"] is True and out[1]["active"] is False
    assert [sl["start"] for sl in slices] == [200]


@pytest.mark.parametrize("threshold", [0.0, 0.2, 1.0])
def test_s1_threshold_accepts_manual_candidates(threshold):
    sr = 1000
    audio = np.ones(sr, dtype=np.float32) * 0.1
    candidates = [
        {"t": 100, "strength": 0.4, "active": True, "manual": True},
        {"t": 400, "strength": 0.2, "active": False, "manual": False},
    ]
    params = resolve("prepare", [f"threshold={threshold}"])
    out, _ = build(candidates, audio, sr, params)
    assert out[0]["active"] is True
    assert out[1]["active"] == (0.2 >= threshold)
