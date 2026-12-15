"""A20: resampling from 44100 to 48000."""

from __future__ import annotations

import numpy as np

from nekono.audio_io import prepare_playback, resample_audio, scale_slices


def test_a20_resample_44100_to_48000_scales_duration_and_offsets():
    sr, device_sr = 44100, 48000
    n = sr * 2  # 2 seconds
    rng = np.random.default_rng(1)
    audio = (0.1 * rng.standard_normal((n, 2))).astype(np.float32)
    slices = [
        {"i": 0, "start": 1234, "end": 22050, "eff_end": 20000, "kind": "short"},
        {"i": 1, "start": 22050, "end": n, "eff_end": n - 500, "kind": "long"},
    ]
    resampled, scaled, ratio = prepare_playback(audio, slices, sr, device_sr)
    assert ratio == device_sr / sr
    expected_length = n * device_sr / sr
    assert abs(len(resampled) - expected_length) <= 1.0
    assert resampled.dtype == np.float32
    assert resampled.shape[1] == 2
    assert len(resampled) == 96000
    for original, new in zip(slices, scaled):
        for key in ("start", "eff_end"):
            assert abs(new[key] - original[key] * ratio) <= 1.0, (key, original, new)
        assert new["end"] == scaled[scaled.index(new) + 1]["start"] if new is not scaled[-1] else new["end"] == len(resampled)
        assert new["start"] < new["eff_end"] <= new["end"]
    assert scaled[-1]["end"] == len(resampled)
    assert scaled[1]["start"] == scaled[0]["end"]


def test_a20_same_rate_is_identity():
    sr = 44100
    audio = np.zeros((sr, 2), dtype=np.float32)
    out, ratio = resample_audio(audio, sr, sr)
    assert ratio == 1.0
    assert out is not None and len(out) == sr
    assert scale_slices(
        [{"i": 0, "start": 10, "end": sr, "eff_end": 100, "kind": "short"}], ratio, new_length=len(out)
    )[0]["start"] == 10
