"""Pure slice builder (procedure S1-S5). NumPy only; no I/O."""

from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

import numpy as np

from .config import SLICE_PARAMS


def effective_end(
    mono: np.ndarray,
    start: int,
    end: int,
    sr: int,
    tail_db: float,
    tail_floor_db: float,
) -> int:
    """S4: find the effective end of slice [start, end) in samples.

    The slice is split into non-overlapping 10 ms frames starting at ``start``.
    RMS is computed per frame in dBFS. The effective end is the end of the last
    frame at or above max(peak_dB - tail_db, tail_floor_db), and never earlier
    than the end of the peak frame.
    """
    start = int(start)
    end = int(end)
    if not (0 <= start < end <= len(mono)):
        raise ValueError("rentang slice di luar audio")
    frame = max(1, int(round(sr * 0.010)))
    segment = np.asarray(mono[start:end], dtype=np.float64)
    n = len(segment)
    frames = int(math.ceil(n / frame))
    rms = np.empty(frames, dtype=np.float64)
    for k in range(frames):
        chunk = segment[k * frame : min((k + 1) * frame, n)]
        rms[k] = math.sqrt(float(np.mean(chunk * chunk)))
    levels = 20.0 * np.log10(rms + 1e-9)
    peak_index = int(np.argmax(levels))
    peak_db = float(levels[peak_index])
    cutoff = max(peak_db - float(tail_db), float(tail_floor_db))
    qualifying = np.nonzero(levels >= cutoff)[0]
    last_index = int(qualifying[-1]) if qualifying.size else peak_index
    last_index = max(last_index, peak_index)
    return int(start + min((last_index + 1) * frame, n))


def _min_active(candidates: list[dict[str, Any]]) -> list[int]:
    return [i for i, cand in enumerate(candidates) if cand["active"]]


def build(
    candidates: Iterable[dict[str, Any]],
    mono: np.ndarray,
    sr: int,
    params: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build slices from candidates and audio (procedure S).

    Returns new ``(candidates, slices)``. Input objects are not modified.
    ``mono`` is the mono mix of the audio; its length is the end of the last slice.
    """
    if not isinstance(sr, int) or isinstance(sr, bool) or sr <= 0:
        raise ValueError("sr tidak valid")
    mono = np.asarray(mono)
    if mono.ndim != 1:
        raise ValueError("audio mono harus 1 dimensi")
    n_audio = len(mono)
    if n_audio == 0:
        raise ValueError("audio kosong")

    cands: list[dict[str, Any]] = []
    for raw in candidates:
        cands.append(
            {
                "t": int(raw["t"]),
                "strength": float(raw["strength"]),
                "active": bool(raw["active"]),
                "manual": bool(raw["manual"]),
            }
        )
    cands.sort(key=lambda c: c["t"])
    for prev, cur in zip(cands, cands[1:]):
        if prev["t"] == cur["t"]:
            raise ValueError("t kandidat harus unik")

    threshold = float(params["threshold"])
    min_slice_ms = float(params["min_slice_ms"])
    tail_db = float(params["tail_db"])
    tail_floor_db = float(params["tail_floor_db"])
    long_ms = float(params["long_ms"])
    long_k = float(params["long_k"])
    min_samples = int(round(min_slice_ms * sr / 1000.0))

    # S1: automatic activity from strength. Manual candidates are untouched.
    for cand in cands:
        if not cand["manual"]:
            cand["active"] = cand["strength"] >= threshold

    # S2: minimum distance between adjacent active candidates.
    pos = 0
    while True:
        active = _min_active(cands)
        if pos >= len(active) - 1:
            break
        left, right = active[pos], active[pos + 1]
        if cands[right]["t"] - cands[left]["t"] >= min_samples:
            pos += 1
            continue
        lman, rman = cands[left]["manual"], cands[right]["manual"]
        if lman and rman:
            pos += 1
            continue
        if lman:
            cands[right]["active"] = False
        elif rman:
            cands[left]["active"] = False
        else:
            lstr, rstr = cands[left]["strength"], cands[right]["strength"]
            # Weaker one loses; on a tie the later one loses.
            loser = right if lstr >= rstr else left
            cands[loser]["active"] = False
        pos = max(pos - 1, 0)

    # S3: active candidates become slice boundaries.
    active = _min_active(cands)
    if not active:
        raise ValueError("tidak ada batas aktif; turunkan threshold")
    for idx in active:
        if not (0 <= cands[idx]["t"] < n_audio):
            raise ValueError("kandidat aktif di luar audio")

    slices: list[dict[str, Any]] = []
    for k, idx in enumerate(active):
        start = cands[idx]["t"]
        end = cands[active[k + 1]]["t"] if k + 1 < len(active) else n_audio
        eff_end = effective_end(mono, start, end, sr, tail_db, tail_floor_db)
        slices.append(
            {
                "i": k,
                "start": start,
                "end": end,
                "eff_end": eff_end,
                "kind": "short",  # replaced by S5
            }
        )

    # S5: classify short/long with a song-relative threshold.
    lengths = [int(sl["eff_end"] - sl["start"]) for sl in slices]
    median_length = float(np.median(np.asarray(lengths, dtype=np.float64)))
    long_threshold = max(long_ms * sr / 1000.0, long_k * median_length)
    for sl, length in zip(slices, lengths):
        sl["kind"] = "long" if length >= long_threshold else "short"

    return cands, slices


def slice_params(params: dict[str, Any]) -> dict[str, Any]:
    """Pick the parameters that belong in song.json meta.params."""
    return {key: params[key] for key in SLICE_PARAMS}
