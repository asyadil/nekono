"""Audio output and resampling helpers. sounddevice is imported lazily."""

from __future__ import annotations

from math import gcd
from pathlib import Path
from typing import Any, Callable, Iterable

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from .songfile import NekonoError, audio_path


def resample_audio(audio: np.ndarray, src_sr: int, dst_sr: int) -> tuple[np.ndarray, float]:
    """Resample stereo float audio once with scipy.signal.resample_poly.

    Returns ``(resampled_audio, ratio)`` where ``ratio = dst_sr / src_sr``.
    """
    data = np.ascontiguousarray(audio, dtype=np.float32)
    if data.ndim != 2 or data.shape[1] != 2:
        raise ValueError("audio harus berbentuk (N, 2)")
    if src_sr <= 0 or dst_sr <= 0:
        raise ValueError("samplerate harus > 0")
    if src_sr == dst_sr:
        return data, 1.0
    divisor = gcd(int(src_sr), int(dst_sr))
    up = int(dst_sr) // divisor
    down = int(src_sr) // divisor
    resampled = resample_poly(data, up, down, axis=0)
    return np.ascontiguousarray(resampled, dtype=np.float32), float(dst_sr) / float(src_sr)


def scale_slices(
    slices: Iterable[dict[str, Any]],
    ratio: float,
    new_length: int | None = None,
) -> list[dict[str, Any]]:
    """Scale all slice offsets by the resample ratio.

    If ``new_length`` is given, the last slice's ``end`` is set to it so the
    scaled slices still cover the whole resampled audio.
    """
    scaled: list[dict[str, Any]] = []
    for sl in slices:
        item = dict(sl)
        for key in ("start", "end", "eff_end"):
            item[key] = int(round(int(sl[key]) * ratio))
        if item["start"] < 0:
            item["start"] = 0
        if new_length is not None:
            item["start"] = min(item["start"], max(0, new_length - 1))
            item["end"] = min(max(item["end"], item["start"] + 1), new_length)
            item["eff_end"] = min(max(item["eff_end"], item["start"] + 1), item["end"])
        scaled.append(item)
    if new_length is not None and scaled:
        scaled[-1]["end"] = int(new_length)
        scaled[-1]["eff_end"] = min(scaled[-1]["eff_end"], scaled[-1]["end"])
    return scaled


def prepare_playback(
    audio: np.ndarray,
    slices: Iterable[dict[str, Any]],
    sr: int,
    device_sr: int,
) -> tuple[np.ndarray, list[dict[str, Any]], float]:
    """Resample once and scale slice offsets when the output device rate differs."""
    resampled, ratio = resample_audio(audio, sr, device_sr)
    scaled = scale_slices(slices, ratio, new_length=len(resampled))
    return resampled, scaled, ratio


def load_audio(song_dir: str | Path, song: dict[str, Any]) -> tuple[np.ndarray, int]:
    """Read audio.wav as float32 (N, 2) and make sure its rate matches song.json."""
    path = audio_path(song_dir)
    if not path.is_file():
        raise NekonoError(f"audio.wav tidak ditemukan: {path}")
    try:
        audio, sr = sf.read(path, dtype="float32", always_2d=True)
    except Exception as exc:
        raise NekonoError(f"audio.wav tidak bisa dibaca: {exc}") from exc
    if int(sr) != int(song["sr"]):
        raise NekonoError(f"samplerate audio.wav ({sr}) tidak sama dengan song.json ({song['sr']})")
    if audio.shape[1] == 1:
        audio = np.repeat(audio, 2, axis=1)
    if audio.shape[1] != 2:
        audio = audio[:, :2]
    return np.ascontiguousarray(audio, dtype=np.float32), int(sr)


def output_samplerate() -> int:
    """Default output device samplerate, via sounddevice."""
    try:
        import sounddevice as sd

        info = sd.query_devices(kind="output")
        return int(round(float(info["default_samplerate"])))
    except NekonoError:
        raise
    except Exception as exc:
        raise NekonoError(f"tidak bisa membaca device output audio: {exc}") from exc


def open_output_stream(
    callback: Callable,
    samplerate: int,
    blocksize: int,
):
    """Open the default low-latency stereo float32 output stream."""
    try:
        import sounddevice as sd

        return sd.OutputStream(
            samplerate=samplerate,
            channels=2,
            dtype="float32",
            blocksize=blocksize,
            latency="low",
            callback=callback,
        )
    except NekonoError:
        raise
    except Exception as exc:
        raise NekonoError(f"tidak bisa membuka output audio: {exc}") from exc
