"""A21: config priority, exit codes, and the M1 CLI flow."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from nekono.config import resolve
from nekono.songfile import NekonoError
from tests.fixtures import gen

ROOT = Path(__file__).resolve().parents[1]


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + env.get("PYTHONPATH", "")
    return env


def _free_song(song_dir: Path, slices=None, version: int = 3) -> None:
    song_dir.mkdir(parents=True, exist_ok=True)
    data = {
        "version": version,
        "sr": 44100,
        "meta": {
            "source": "test",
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
        "candidates": [],
        "slices": slices or [],
    }
    (song_dir / "song.json").write_text(json.dumps(data), encoding="utf-8")


def test_a21_config_priority(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    defaults = resolve("prepare")
    assert defaults["threshold"] == 0.20
    assert resolve("play")["policy"] == "cut"
    (tmp_path / "config.toml").write_text(
        "[prepare]\nthreshold = 0.33\nmin_slice_ms = 120\n\n[play]\npolicy = \"layer\"\nloop = true\n",
        encoding="utf-8",
    )
    configured = resolve("prepare")
    assert configured["threshold"] == 0.33
    assert configured["min_slice_ms"] == 120
    overridden = resolve("prepare", ["threshold=0.44", "min_slice_ms=90"])
    assert overridden["threshold"] == 0.44
    assert overridden["min_slice_ms"] == 90
    play = resolve("play", ["loop=false"])
    assert play["policy"] == "layer"
    assert play["loop"] is False


def test_a21_unknown_keys_and_bad_values_are_errors(tmp_path):
    with pytest.raises(NekonoError):
        resolve("prepare", ["tidak_ada=1"], config_path=tmp_path / "none.toml")
    with pytest.raises(NekonoError):
        resolve("play", ["loop=mungkin"], config_path=tmp_path / "none.toml")
    with pytest.raises(NekonoError):
        resolve("play", ["policy=acak"], config_path=tmp_path / "none.toml")


def test_a21_missing_song_exits_1(tmp_path):
    missing = tmp_path / "tidak-ada"
    result = subprocess.run(
        [sys.executable, "-m", "nekono.cli", "edit", str(missing), "list"],
        capture_output=True,
        text=True,
        env=_env(),
    )
    assert result.returncode == 1
    lines = result.stderr.strip().splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("nekono: ")


def test_a21_empty_slices_and_unknown_version_exit_1(tmp_path):
    song_dir = tmp_path / "songs" / "kosong"
    _free_song(song_dir, slices=[])
    result = subprocess.run(
        [sys.executable, "-m", "nekono.cli", "play", str(song_dir)],
        capture_output=True,
        text=True,
        env=_env(),
    )
    assert result.returncode == 1
    assert result.stderr.strip().startswith("nekono: slices kosong")

    bad_dir = tmp_path / "songs" / "versi"
    _free_song(bad_dir, version=99)
    result = subprocess.run(
        [sys.executable, "-m", "nekono.cli", "edit", str(bad_dir), "list"],
        capture_output=True,
        text=True,
        env=_env(),
    )
    assert result.returncode == 1
    assert "versi" in result.stderr
    assert result.stderr.startswith("nekono: ")


def test_a21_argparse_errors_exit_2():
    result = subprocess.run(
        [sys.executable, "-m", "nekono.cli", "prepare"],
        capture_output=True,
        text=True,
        env=_env(),
    )
    assert result.returncode == 2


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg is not installed")
def test_m1_prepare_edit_list_plot_end_to_end(tmp_path):
    pytest.importorskip("matplotlib")
    source_wav = tmp_path / "masukan.wav"
    sf.write(source_wav, gen.song_long_between_plucks(), 44100, subtype="PCM_16")
    out_dir = tmp_path / "songs" / "uji"
    env = _env()
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "nekono.cli",
            "prepare",
            str(source_wav),
            "--out",
            str(out_dir),
            "--plot",
            "--set",
            "threshold=0.20",
        ],
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert (out_dir / "audio.wav").is_file()
    assert (out_dir / "song.json").is_file()
    assert (out_dir / "wave.png").is_file()
    song = json.loads((out_dir / "song.json").read_text(encoding="utf-8"))
    assert song["version"] == 3
    assert set(song["meta"]["params"]) == {
        "threshold",
        "min_slice_ms",
        "tail_db",
        "tail_floor_db",
        "long_ms",
        "long_k",
    }
    assert "Slice:" in result.stdout
    assert "10 slice terpanjang" in result.stdout

    audio, sr = sf.read(out_dir / "audio.wav", dtype="float32")
    assert sr == 44100
    assert audio.ndim == 2 and audio.shape[1] == 2
    peak_db = 20 * np.log10(np.max(np.abs(audio)))
    assert abs(peak_db - (-1.0)) < 0.1

    listed = subprocess.run(
        [sys.executable, "-m", "nekono.cli", "edit", str(out_dir), "list"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert listed.returncode == 0, listed.stderr
    assert "kind" in listed.stdout
    assert "long" in listed.stdout

    # list is read-only: no backup yet.
    assert not (out_dir / "song.json.bak").exists()
    plotted = subprocess.run(
        [sys.executable, "-m", "nekono.cli", "edit", str(out_dir), "plot"],
        capture_output=True,
        text=True,
        env=env,
    )
    assert plotted.returncode == 0, plotted.stderr
    assert (out_dir / "wave.png").is_file()
    assert not (out_dir / "song.json.bak").exists()
