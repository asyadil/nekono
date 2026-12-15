"""A5-A7 and procedure B edit commands."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from nekono.config import SLICE_PARAMS, resolve
from nekono.edit import run_edit
from nekono.prepare import analyze_stereo
from nekono.slicing import build
from nekono.songfile import NekonoError, read_song, write_song
from tests.fixtures import gen

ROOT = Path(__file__).resolve().parents[1]


def make_song_dir(folder: Path) -> Path:
    """Prepare a real song folder from the synthetic pluck fixture (no ffmpeg)."""
    folder.mkdir(parents=True, exist_ok=True)
    sr = 44100
    params = resolve("prepare")
    candidates, processed = analyze_stereo(gen.song_plucks(), sr, params)
    sf.write(folder / "audio.wav", processed, sr, subtype="PCM_16")
    reread, read_sr = sf.read(folder / "audio.wav", dtype="float32", always_2d=True)
    assert read_sr == sr
    mono = np.mean(reread, axis=1, dtype=np.float32)
    candidates, slices = build(candidates, mono, sr, params)
    song = {
        "version": 3,
        "sr": sr,
        "meta": {
            "source": "fixture",
            "created": "2026-12-15T10:00:00Z",
            "params": {key: params[key] for key in SLICE_PARAMS},
        },
        "candidates": candidates,
        "slices": slices,
    }
    write_song(folder, song)
    return folder


def candidate_at(song: dict, t: int) -> dict | None:
    return next((c for c in song["candidates"] if c["t"] == t), None)


def env() -> dict[str, str]:
    out = dict(os.environ)
    out["PYTHONPATH"] = str(ROOT / "src") + os.pathsep + out.get("PYTHONPATH", "")
    return out


def test_a5_merge_then_threshold_up_and_down(tmp_path):
    song_dir = make_song_dir(tmp_path / "songs" / "uji")
    original = read_song(song_dir)
    original_text = (song_dir / "song.json").read_text(encoding="utf-8")
    n0 = len(original["slices"])
    merged_t = original["slices"][1]["start"]

    assert run_edit(song_dir, ["merge", "0"]) == 0
    merged = read_song(song_dir)
    assert len(merged["slices"]) == n0 - 1
    cand = candidate_at(merged, merged_t)
    assert cand == {"t": merged_t, "strength": cand["strength"], "active": False, "manual": True}
    assert all(sl["start"] != merged_t for sl in merged["slices"])
    assert (song_dir / "song.json.bak").read_text(encoding="utf-8") == original_text

    # Threshold goes up: automatic candidates below 0.9 become inactive; merged stays inactive.
    assert run_edit(song_dir, ["threshold", "0.9"]) == 0
    high = read_song(song_dir)
    assert high["meta"]["params"]["threshold"] == 0.9
    cand = candidate_at(high, merged_t)
    assert cand["active"] is False and cand["manual"] is True
    assert all(sl["start"] != merged_t for sl in high["slices"])
    for c in high["candidates"]:
        if not c["manual"]:
            assert c["active"] == (c["strength"] >= 0.9)

    # Threshold goes down to 0: every automatic candidate returns, merged still stays off.
    assert run_edit(song_dir, ["threshold", "0.0"]) == 0
    low = read_song(song_dir)
    cand = candidate_at(low, merged_t)
    assert cand["active"] is False and cand["manual"] is True
    assert all(sl["start"] != merged_t for sl in low["slices"])
    # At threshold 0 every automatic candidate (including weak ones) returns.
    assert len(low["candidates"]) > n0
    assert len(low["slices"]) == sum(1 for c in low["candidates"] if c["active"])
    for c in low["candidates"]:
        if not c["manual"]:
            assert c["active"] is True


def test_a6_split_then_threshold_up(tmp_path):
    song_dir = make_song_dir(tmp_path / "songs" / "uji")
    original = read_song(song_dir)
    n0 = len(original["slices"])
    sl = original["slices"][0]
    t_sample = int(sl["start"]) + (int(sl["end"]) - int(sl["start"])) // 2
    t_seconds = t_sample / original["sr"]

    assert run_edit(song_dir, ["split", "0", f"{t_seconds:.12f}"]) == 0
    split_song = read_song(song_dir)
    assert len(split_song["slices"]) == n0 + 1
    cand = candidate_at(split_song, t_sample)
    assert cand == {"t": t_sample, "strength": 1.0, "active": True, "manual": True}
    assert any(sl["start"] == t_sample for sl in split_song["slices"])

    assert run_edit(song_dir, ["threshold", "1.0"]) == 0
    high = read_song(song_dir)
    cand = candidate_at(high, t_sample)
    assert cand["active"] is True and cand["manual"] is True
    assert any(sl["start"] == t_sample for sl in high["slices"])
    for c in high["candidates"]:
        if not c["manual"]:
            assert c["active"] == (c["strength"] >= 1.0)


def test_a7_edit_does_not_import_librosa_and_creates_bak(tmp_path):
    song_dir = make_song_dir(tmp_path / "songs" / "uji")
    original_text = (song_dir / "song.json").read_text(encoding="utf-8")
    code = (
        "import sys\n"
        "from nekono.cli import main\n"
        "rc = main(['edit', sys.argv[1], 'threshold', '0.5'])\n"
        "print('LIBROSA_IMPORTED' if 'librosa' in sys.modules else 'CLEAN')\n"
        "raise SystemExit(rc)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code, str(song_dir)],
        capture_output=True,
        text=True,
        env=env(),
        cwd=tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert "CLEAN" in result.stdout
    assert "LIBROSA_IMPORTED" not in result.stdout
    bak = song_dir / "song.json.bak"
    assert bak.is_file()
    assert bak.read_text(encoding="utf-8") == original_text
    changed = read_song(song_dir)
    assert changed["meta"]["params"]["threshold"] == 0.5
    assert (song_dir / "song.json").read_text(encoding="utf-8") != original_text


def test_merge_without_next_slice_is_error_and_changes_nothing(tmp_path):
    song_dir = make_song_dir(tmp_path / "songs" / "uji")
    before = (song_dir / "song.json").read_text(encoding="utf-8")
    n = len(read_song(song_dir)["slices"])
    for bad_i in (n - 1, -1, n):
        with pytest.raises(NekonoError):
            run_edit(song_dir, ["merge", str(bad_i)])
    assert (song_dir / "song.json").read_text(encoding="utf-8") == before
    assert not (song_dir / "song.json.bak").exists()


def test_split_boundaries_and_edge_cases(tmp_path):
    sr = 44100
    min_samples = int(round(80 * sr / 1000.0))
    song_dir = make_song_dir(tmp_path / "songs" / "uji")
    before = (song_dir / "song.json").read_text(encoding="utf-8")
    sl = read_song(song_dir)["slices"][0]

    # Too close to the left edge, too close to the right edge, and outside the slice.
    for bad_t in (
        (sl["start"] + min_samples - 1) / sr,
        (sl["end"] - min_samples + 1) / sr,
        (sl["start"] - 1) / sr,
        (sl["end"] + 1) / sr,
    ):
        with pytest.raises(NekonoError):
            run_edit(song_dir, ["split", "0", f"{bad_t:.12f}"])
        assert (song_dir / "song.json").read_text(encoding="utf-8") == before
        assert not (song_dir / "song.json.bak").exists()

    with pytest.raises(NekonoError):
        run_edit(song_dir, ["split", "99", "0.3"])
    with pytest.raises(NekonoError):
        run_edit(song_dir, ["split", "0", "bukan-angka"])

    # Exactly MIN_SLICE_MS from the left edge and from the right edge is allowed.
    left_t = int(sl["start"]) + min_samples
    assert run_edit(song_dir, ["split", "0", f"{left_t / sr:.12f}"]) == 0
    after_left = read_song(song_dir)
    assert candidate_at(after_left, left_t)["manual"] is True
    slices = after_left["slices"]
    right_slice = next(s for s in slices if s["start"] == left_t)
    right_t = int(right_slice["end"]) - min_samples
    # Only try the right edge on a slice that is long enough for both cuts.
    if right_t >= int(right_slice["start"]) + min_samples:
        assert run_edit(song_dir, ["split", str(right_slice["i"]), f"{right_t / sr:.12f}"]) == 0
        assert candidate_at(read_song(song_dir), right_t)["active"] is True


def test_split_reactivates_an_existing_inactive_candidate(tmp_path):
    song_dir = make_song_dir(tmp_path / "songs" / "uji")
    original = read_song(song_dir)
    merged_t = original["slices"][1]["start"]
    assert run_edit(song_dir, ["merge", "0"]) == 0
    n_after_merge = len(read_song(song_dir)["candidates"])
    assert run_edit(song_dir, ["split", "0", f"{merged_t / original['sr']:.12f}"]) == 0
    restored = read_song(song_dir)
    assert len(restored["candidates"]) == n_after_merge  # no duplicate candidate
    cand = candidate_at(restored, merged_t)
    assert cand["active"] is True and cand["manual"] is True and cand["strength"] == 1.0
    assert len(restored["slices"]) == len(original["slices"])


def test_nudge_moves_boundary_marks_manual_and_enforces_distance(tmp_path):
    song_dir = make_song_dir(tmp_path / "songs" / "uji")
    sr = 44100
    min_samples = int(round(80 * sr / 1000.0))
    original = read_song(song_dir)
    t0 = original["slices"][0]["start"]
    t1 = original["slices"][1]["start"]
    n = len(original["slices"])

    assert run_edit(song_dir, ["nudge", "1", "+20"]) == 0
    moved = read_song(song_dir)
    expected_t = t1 + int(round(20 * sr / 1000.0))
    cand = candidate_at(moved, expected_t)
    assert cand is not None
    assert cand["manual"] is True and cand["active"] is True
    assert any(sl["start"] == expected_t for sl in moved["slices"])
    assert len(moved["slices"]) == n
    # The backup holds the state before this nudge.
    assert (song_dir / "song.json.bak").read_text(encoding="utf-8") == json.dumps(
        original, ensure_ascii=False, indent=2
    ) + "\n"

    # Try to move slice 1 back to within ~40 ms of slice 0: must fail, files untouched.
    before_text = (song_dir / "song.json").read_text(encoding="utf-8")
    before_bak = (song_dir / "song.json.bak").read_text(encoding="utf-8")
    gap = expected_t - t0
    delta_ms = -((gap - int(round(40 * sr / 1000.0))) / sr * 1000.0)
    with pytest.raises(NekonoError):
        run_edit(song_dir, ["nudge", "1", f"{delta_ms:.6f}"])
    assert (song_dir / "song.json").read_text(encoding="utf-8") == before_text
    assert (song_dir / "song.json.bak").read_text(encoding="utf-8") == before_bak

    # A negative nudge that keeps at least MIN_SLICE_MS is fine.
    assert run_edit(song_dir, ["nudge", "1", "-10"]) == 0
    back = read_song(song_dir)
    second_t = expected_t - int(round(10 * sr / 1000.0))
    assert candidate_at(back, second_t)["manual"] is True
    assert any(sl["start"] == second_t for sl in back["slices"])
    assert second_t - t0 >= min_samples

    # Nudging outside the audio or with a bad index is an error.
    with pytest.raises(NekonoError):
        run_edit(song_dir, ["nudge", "0", "-100000"])
    with pytest.raises(NekonoError):
        run_edit(song_dir, ["nudge", "99", "10"])
    with pytest.raises(NekonoError):
        run_edit(song_dir, ["nudge", "0", "abc"])


def test_nudge_absorbs_inactive_candidate_at_destination(tmp_path):
    song_dir = make_song_dir(tmp_path / "songs" / "uji")
    original = read_song(song_dir)
    sr = original["sr"]
    t0 = original["slices"][0]["start"]
    t1 = original["slices"][1]["start"]
    # Add an inactive manual candidate 10 ms before t1 (does not form a boundary).
    extra_t = t1 - int(round(10 * sr / 1000.0))
    song = read_song(song_dir)
    song["candidates"].append({"t": extra_t, "strength": 0.0, "active": False, "manual": True})
    song["candidates"].sort(key=lambda c: c["t"])
    write_song(song_dir, song)

    assert run_edit(song_dir, ["nudge", "1", "-10"]) == 0
    moved = read_song(song_dir)
    matches = [c for c in moved["candidates"] if c["t"] == extra_t]
    assert len(matches) == 1
    assert matches[0]["manual"] is True and matches[0]["active"] is True
    assert any(sl["start"] == extra_t for sl in moved["slices"])
    assert sum(1 for c in moved["candidates"] if c["t"] == t1) == 0


def test_threshold_with_no_active_boundary_is_error_and_writes_nothing(tmp_path):
    song_dir = make_song_dir(tmp_path / "songs" / "uji")
    before = (song_dir / "song.json").read_text(encoding="utf-8")
    with pytest.raises(NekonoError, match="tidak ada batas aktif"):
        run_edit(song_dir, ["threshold", "1.5"])
    assert (song_dir / "song.json").read_text(encoding="utf-8") == before
    assert not (song_dir / "song.json.bak").exists()


def test_backup_is_one_level(tmp_path):
    song_dir = make_song_dir(tmp_path / "songs" / "uji")
    initial = (song_dir / "song.json").read_text(encoding="utf-8")
    assert run_edit(song_dir, ["merge", "0"]) == 0
    after_merge = (song_dir / "song.json").read_text(encoding="utf-8")
    assert (song_dir / "song.json.bak").read_text(encoding="utf-8") == initial
    assert run_edit(song_dir, ["threshold", "0.4"]) == 0
    assert (song_dir / "song.json.bak").read_text(encoding="utf-8") == after_merge
    assert (song_dir / "song.json").read_text(encoding="utf-8") != after_merge


def test_cli_edit_options_anywhere_and_read_only_override_not_saved(tmp_path):
    song_dir = make_song_dir(tmp_path / "songs" / "uji")
    cfg = tmp_path / "config.toml"
    cfg.write_text("[prepare]\nthreshold = 0.9\n", encoding="utf-8")

    def run(args):
        return subprocess.run(
            [sys.executable, "-m", "nekono.cli", "edit", str(song_dir), *args],
            capture_output=True,
            text=True,
            env=env(),
            cwd=tmp_path,
        )

    before = (song_dir / "song.json").read_text(encoding="utf-8")
    # Read-only list with --set uses the override in memory and does not write.
    listed = run(["list", "--set", "threshold=0.0"])
    assert listed.returncode == 0, listed.stderr
    assert (song_dir / "song.json").read_text(encoding="utf-8") == before
    assert not (song_dir / "song.json.bak").exists()
    # config.toml must not affect edit: threshold without --set stays 0.20.
    unchanged = run(["threshold", "0.20"])
    assert unchanged.returncode == 0, unchanged.stderr
    assert read_song(song_dir)["meta"]["params"]["threshold"] == 0.20
    # --set before the command is accepted and persisted for modifying commands.
    modified = run(["--set", "tail_db=40", "threshold", "0.3"])
    assert modified.returncode == 0, modified.stderr
    song = read_song(song_dir)
    assert song["meta"]["params"]["threshold"] == 0.3
    assert song["meta"]["params"]["tail_db"] == 40

    bad = run(["list", "--set", "sr=48000"])
    assert bad.returncode == 1
    assert bad.stderr.startswith("nekono: ")
