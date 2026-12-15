"""Offline --script --render and edit preview --render."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

from nekono.audio_io import load_audio
from tests.fixtures import gen

ROOT = Path(__file__).resolve().parents[1]


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    return env


def _manual_song(folder: Path, sr: int = 1000) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    audio = gen.mix_events([(0.05, gen.pluck(300.0, dur=1.2, decay=2.0, amp=0.5, sr=sr))], 1.8, sr=sr)
    sf.write(folder / "audio.wav", audio, sr, subtype="PCM_16")
    n = 1800
    slices = [
        {"i": 0, "start": 0, "end": 900, "eff_end": 800, "kind": "long"},
        {"i": 1, "start": 900, "end": n, "eff_end": 1680, "kind": "long"},
    ]
    song = {
        "version": 3,
        "sr": sr,
        "meta": {
            "source": "manual",
            "created": "2026-12-15T10:00:00Z",
            "params": {
                "threshold": 0.20,
                "min_slice_ms": 80,
                "tail_db": 45,
                "tail_floor_db": -60,
                "long_ms": 350,
                "long_k": 2.0,
            },
        },
        "candidates": [{"t": 0, "strength": 1.0, "active": True, "manual": True}],
        "slices": slices,
    }
    (folder / "song.json").write_text(json.dumps(song), encoding="utf-8")
    return song


def _run_cli(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "nekono.cli", *args],
        capture_output=True,
        text=True,
        env=_env(),
        cwd=cwd,
    )


def test_offline_script_render_is_deterministic(tmp_path):
    song_dir = tmp_path / "songs" / "uji"
    _manual_song(song_dir)
    events = [
        {"t": 0.10, "key": 30, "down": True},
        {"t": 0.10, "key": 30, "down": False},
        {"t": 0.20, "key": 44, "down": True},
        {"t": 0.25, "key": 44, "down": False},
    ]
    script = tmp_path / "events.json"
    script.write_text(json.dumps(events), encoding="utf-8")
    out1 = tmp_path / "out1.wav"
    out2 = tmp_path / "out2.wav"
    for out in (out1, out2):
        result = _run_cli(
            ["play", str(song_dir), "--script", str(script), "--render", str(out), "--set", "policy=cut"],
            tmp_path,
        )
        assert result.returncode == 0, result.stderr
        assert out.is_file()
    data1, sr1 = sf.read(out1, dtype="float32")
    data2, sr2 = sf.read(out2, dtype="float32")
    assert sr1 == sr2 == 1000
    np.testing.assert_array_equal(data1, data2)
    assert data1.shape[1] == 2
    # First voice: quick tap long from t=0.10, applied at the start of block 0
    # (0.10 * 1000 / 256 = 0). It lasts min_hold + release = 240 samples.
    nonzero = np.flatnonzero(np.any(np.abs(data1) > 1e-4, axis=1))
    assert int(nonzero[0]) <= 5
    assert int(nonzero[-1]) + 1 <= 240
    # Deterministic 0.5 s tail is present at the end.
    total_blocks = len(data1) // 256
    assert total_blocks >= 3
    assert np.all(data1[-500:] == 0.0)


def test_offline_requires_script_and_render_together(tmp_path):
    song_dir = tmp_path / "songs" / "uji"
    _manual_song(song_dir)
    script = tmp_path / "events.json"
    script.write_text("[]", encoding="utf-8")
    result = _run_cli(["play", str(song_dir), "--script", str(script)], tmp_path)
    assert result.returncode == 1
    assert result.stderr.startswith("nekono: ")


def test_edit_preview_render_concatenates_slices(tmp_path):
    song_dir = tmp_path / "songs" / "uji"
    song = _manual_song(song_dir)
    result = _run_cli(
        ["edit", str(song_dir), "preview", "0", "--render", str(tmp_path / "preview.wav")],
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    audio, sr = load_audio(song_dir, song)
    expected = np.concatenate([audio[sl["start"] : sl["eff_end"]] for sl in song["slices"]], axis=0)
    got, got_sr = sf.read(tmp_path / "preview.wav", dtype="float32")
    assert got_sr == sr
    assert got.shape == expected.shape
    np.testing.assert_allclose(got, expected, atol=1e-4)
    assert not (song_dir / "song.json.bak").exists()
