"""Prepare procedure: YouTube file or local audio -> songs/<name>/ (procedure A)."""

from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import unquote, urlparse

import librosa
import numpy as np
import soundfile as sf

from .config import SLICE_PARAMS, resolve
from .slicing import build
from .songfile import NekonoError, audio_path, write_song

HOP_LENGTH = 512
TRIM_TOP_DB = 50
NORMAL_PEAK_DB = -1.0
PIANO_FRAME = 16384
PIANO_MIN_RATIO = 0.40
PIANO_THRESHOLD = 0.50


def _frame_piano_score(power: np.ndarray, sr: int) -> float:
    """Heuristic 0..1 score: tonal harmonic content in the piano range."""
    n_bins = len(power)
    bin_hz = sr / (2 * n_bins - 1)
    lo = max(1, int(60 / bin_hz))
    hi = min(n_bins - 1, int(np.ceil(4200 / bin_hz)))
    total = float(np.sum(power[1:]))
    if total <= 0:
        return 0.0
    range_energy = float(np.sum(power[lo : hi + 1]))
    range_ratio = min(1.0, range_energy / total)
    f_lo = max(1, int(100 / bin_hz))
    f_hi = min(n_bins - 1, int(np.ceil(3500 / bin_hz)))
    band = power[f_lo : f_hi + 1] + 1e-12
    flatness = float(np.exp(np.mean(np.log(band))) / np.mean(band)) if len(band) else 1.0
    max_power = float(np.max(power[lo : hi + 1])) if hi >= lo else 0.0
    avg = range_energy / max(1, hi - lo + 1)
    crest = max_power / avg if avg > 0 else 0.0
    tonal = max(0.0, min(1.0, (0.35 - flatness) / 0.28))
    crest_score = max(0.0, min(1.0, (math.log10(crest + 1.0) - 0.7) / 1.6))
    return 0.6 * tonal + 0.25 * range_ratio + 0.15 * crest_score


def detect_piano_region(mono: np.ndarray, sr: int) -> tuple[int, int, float, bool]:
    """Return (start, end, ratio, ok) for the piano part of a mono signal.

    Leading and trailing frames that do not look like piano (intro, speech, noise)
    are excluded. If too few non-silent frames look like piano, ok is False.
    """
    y = np.asarray(mono, dtype=np.float64)
    n = len(y)
    if n == 0:
        return 0, 0, 0.0, False
    global_rms = float(np.sqrt(np.mean(y * y)))
    if global_rms <= 0:
        return 0, n, 0.0, False
    gate = global_rms * (10.0 ** (-30.0 / 20.0))
    hop = PIANO_FRAME // 2
    window = np.hanning(PIANO_FRAME)
    starts: list[int] = []
    ends: list[int] = []
    scores: list[float] = []
    pos = 0
    while pos < n:
        chunk = y[pos : pos + PIANO_FRAME]
        if len(chunk) < PIANO_FRAME:
            chunk = np.concatenate([chunk, np.zeros(PIANO_FRAME - len(chunk))])
        rms = float(np.sqrt(np.mean(chunk * chunk)))
        starts.append(pos)
        ends.append(min(n, pos + PIANO_FRAME))
        if rms < gate:
            scores.append(0.0)
        else:
            spectrum = np.fft.rfft(chunk * window)
            power = (spectrum.real ** 2 + spectrum.imag ** 2).astype(np.float64)
            scores.append(_frame_piano_score(power, sr))
        if pos + PIANO_FRAME >= n:
            break
        pos += hop
    non_silent = [i for i, sc in enumerate(scores) if sc > 0.0]
    if not non_silent:
        return 0, n, 0.0, False
    active = [i for i in non_silent if scores[i] >= PIANO_THRESHOLD]
    if not active:
        return 0, n, 0.0, False
    ratio = len(active) / len(non_silent)
    ok = ratio >= PIANO_MIN_RATIO
    start = starts[active[0]]
    end = max(start + 1, ends[active[-1]])
    return start, end, ratio, ok


def _find_tool(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    sibling = Path(sys.executable).with_name(name)
    if sibling.is_file() and os.access(sibling, os.X_OK):
        return str(sibling)
    return None


def _last_line(text: str) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return lines[-1] if lines else "tanpa pesan"


def _run_ffmpeg(
    ffmpeg: str,
    source: Path,
    target: Path,
    sr: int,
    start: float | None,
    end: float | None,
) -> None:
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    if start is not None:
        cmd += ["-ss", str(start)]
    if end is not None:
        cmd += ["-to", str(end)]
    cmd += ["-i", str(source), "-vn", "-ar", str(sr), "-ac", "2", str(target)]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True)
    except OSError as exc:
        raise NekonoError(f"ffmpeg gagal dijalankan: {exc}") from exc
    if result.returncode != 0:
        raise NekonoError(
            f"ffmpeg gagal (kode {result.returncode}): {_last_line(result.stderr)}"
        )


def _run_ytdlp(ytdlp: str, ffmpeg: str, url: str, tmpdir: Path) -> Path:
    target = tmpdir / "src.%(ext)s"
    cmd = [ytdlp, "-x", "--audio-format", "wav", "-o", str(target), url]
    env = dict(os.environ)
    ffmpeg_dir = str(Path(ffmpeg).parent)
    env["PATH"] = ffmpeg_dir + os.pathsep + env.get("PATH", "")
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, env=env)
    except OSError as exc:
        raise NekonoError(f"yt-dlp gagal dijalankan: {exc}") from exc
    if result.returncode != 0:
        raise NekonoError(
            f"yt-dlp gagal (kode {result.returncode}): {_last_line(result.stderr)}"
        )
    preferred = tmpdir / "src.wav"
    if preferred.is_file():
        return preferred
    parts = [
        p
        for p in tmpdir.glob("src.*")
        if p.is_file() and p.suffix not in (".part", ".ytdl")
    ]
    if not parts:
        raise NekonoError("yt-dlp selesai tetapi berkas audio tidak ditemukan")
    return max(parts, key=lambda p: p.stat().st_size)


def default_song_name(source: str) -> str:
    """Simple output folder name derived from a file name; URLs use 'song'."""
    if source.startswith(("http://", "https://")):
        parsed = urlparse(source)
        if parsed.netloc.endswith("youtu.be"):
            candidate = parsed.path.strip("/").split("/")[0]
        else:
            candidate = "song"
    else:
        candidate = Path(source).stem
    candidate = unquote(candidate)
    candidate = re.sub(r"[^0-9A-Za-z._-]+", "-", candidate).strip("._-")
    return candidate or "song"


def detect_onsets(
    mono: np.ndarray,
    sr: int,
    params: dict[str, Any],
    hpss: bool = False,
) -> list[dict[str, Any]]:
    """Compute onset candidates (procedure A, onset envelope -> candidates)."""
    y = np.asarray(mono, dtype=np.float32)
    if y.ndim != 1:
        raise ValueError("audio analisis harus mono")
    if len(y) == 0:
        return []
    if hpss:
        _, y = librosa.effects.hpss(y)
        y = y.astype(np.float32)

    envelope = librosa.onset.onset_strength(
        y=y, sr=sr, hop_length=HOP_LENGTH, lag=2, max_size=3
    )
    if envelope.size == 0 or float(np.max(envelope)) <= 0.0:
        return []

    peaks = librosa.util.peak_pick(
        envelope,
        pre_max=3,
        post_max=3,
        pre_avg=3,
        post_avg=3,
        delta=float(params["cand_delta"]),
        wait=2,
    )
    if len(peaks) == 0:
        return []

    percentile = float(np.percentile(envelope, 99))
    if percentile <= 0.0:
        return []

    backtracks = librosa.onset.onset_backtrack(peaks, envelope)
    preroll_s = float(params["preroll_ms"]) / 1000.0
    n_audio = len(y)
    merged: dict[int, float] = {}
    for peak_idx, back_idx in zip(peaks, backtracks):
        strength = min(1.0, float(envelope[peak_idx]) / percentile)
        t_s = float(back_idx) * HOP_LENGTH / float(sr) - preroll_s
        sample = int(round(max(0.0, t_s) * sr))
        sample = min(sample, n_audio - 1)
        if sample not in merged or strength > merged[sample]:
            merged[sample] = strength
    return [
        {"t": t, "strength": merged[t], "active": False, "manual": False}
        for t in sorted(merged)
    ]


def analyze_stereo(
    stereo: np.ndarray,
    sr: int,
    params: dict[str, Any],
    hpss: bool = False,
) -> tuple[list[dict[str, Any]], np.ndarray]:
    """Trim, reject non-piano, normalize, and detect candidates from stereo float audio.

    Returns ``(candidates, processed_stereo)``. The same trim indices are applied
    to stereo and mono. One gain normalizes the whole song to -1 dBFS.
    """
    audio = np.asarray(stereo, dtype=np.float32)
    if audio.ndim == 1:
        audio = np.repeat(audio[:, None], 2, axis=1)
    if audio.shape[1] != 2:
        audio = audio[:, :2]
    if len(audio) == 0:
        raise NekonoError("audio kosong")
    mono = np.mean(audio, axis=1, dtype=np.float32)
    if not np.any(np.abs(mono) > 0):
        raise NekonoError("audio hening; tidak ada nada untuk dianalisis")
    try:
        _, intervals = librosa.effects.trim(mono, top_db=TRIM_TOP_DB)
    except Exception as exc:  # librosa raises ParameterError for silent input
        raise NekonoError(f"gagal memangkas hening: {exc}") from exc
    start = max(0, min(int(intervals[0]), len(mono)))
    end = max(start, min(int(intervals[1]), len(mono)))
    if end <= start:
        raise NekonoError("audio hening; tidak ada nada untuk dianalisis")
    audio = np.array(audio[start:end], dtype=np.float32, copy=True)
    mono = np.mean(audio, axis=1, dtype=np.float32)

    # Drop leading/trailing non-piano parts (intro, speech, noise) and reject
    # recordings that mostly do not look like piano.
    p_start, p_end, ratio, ok = detect_piano_region(mono, sr)
    if not ok:
        raise NekonoError(
            f"audio ini sepertinya bukan piano (skor piano {ratio:.0%}); analisis dibatalkan"
        )
    if p_start > 0 or p_end < len(audio):
        audio = np.array(audio[p_start:p_end], dtype=np.float32, copy=True)
        mono = np.mean(audio, axis=1, dtype=np.float32)

    peak = float(np.max(np.abs(audio)))
    if peak <= 0.0:
        raise NekonoError("audio hening; tidak ada nada untuk dianalisis")
    gain = (10.0 ** (NORMAL_PEAK_DB / 20.0)) / peak
    audio = (audio * gain).astype(np.float32)
    mono = (mono * gain).astype(np.float32)

    candidates = detect_onsets(mono, sr, params, hpss=hpss)
    return candidates, audio


def _print_summary(slices: list[dict[str, Any]], sr: int, out: Callable[[str], Any]) -> None:
    kinds = {"short": 0, "long": 0}
    for sl in slices:
        kinds[sl["kind"]] += 1
    lengths = [(sl["eff_end"] - sl["start"]) / sr for sl in slices]
    out(f"Slice: {len(slices)} ({kinds['short']} short, {kinds['long']} long)")
    if lengths:
        out(
            "Durasi efektif min/rata/maks: "
            f"{min(lengths):.3f} / {sum(lengths) / len(lengths):.3f} / {max(lengths):.3f} s"
        )
    ranked = sorted(slices, key=lambda sl: (sl["eff_end"] - sl["start"]), reverse=True)
    out("10 slice terpanjang:")
    for sl in ranked[:10]:
        start_s = sl["start"] / sr
        length_s = (sl["eff_end"] - sl["start"]) / sr
        out(f"  {sl['i']:>4}  mulai {start_s:8.3f} s  panjang {length_s:7.3f} s  {sl['kind']}")


def prepare_song(
    source: str,
    out: str | os.PathLike[str] | None = None,
    *,
    start: float | None = None,
    end: float | None = None,
    hpss: bool = False,
    plot: bool = False,
    keep_source: bool = False,
    set_values: Iterable[str] = (),
    config_path: str | os.PathLike[str] = "config.toml",
    progress: Callable[[str], Any] = print,
) -> tuple[dict[str, Any], Path]:
    """Run procedure A. Returns ``(song, output_folder)``."""
    params = resolve("prepare", set_values, config_path=config_path)
    sr = int(params["sr"])
    is_url = source.startswith(("http://", "https://"))
    if out is None:
        out_dir = Path("songs") / default_song_name(source)
    else:
        out_dir = Path(out)

    ytdlp = None
    local_source: Path | None = None
    if is_url:
        ytdlp = _find_tool("yt-dlp")
        if ytdlp is None:
            raise NekonoError("yt-dlp tidak ditemukan; pasang yt-dlp lalu coba lagi")
    else:
        local_source = Path(source)
        if not local_source.is_file():
            raise NekonoError(f"file audio tidak ditemukan: {source}")
    ffmpeg = _find_tool("ffmpeg")
    if ffmpeg is None:
        raise NekonoError("ffmpeg tidak ditemukan; pasang ffmpeg lalu coba lagi")

    tmpdir = Path(tempfile.mkdtemp(prefix="nekono-"))
    try:
        if is_url:
            assert ytdlp is not None
            progress(f"Mengunduh audio dengan yt-dlp: {source}")
            input_audio = _run_ytdlp(ytdlp, ffmpeg, source, tmpdir)
        else:
            assert local_source is not None
            input_audio = local_source

        converted = tmpdir / "in.wav"
        _run_ffmpeg(ffmpeg, input_audio, converted, sr, start, end)
        try:
            stereo, file_sr = sf.read(converted, dtype="float32", always_2d=True)
        except Exception as exc:
            raise NekonoError(f"audio hasil konversi tidak bisa dibaca: {exc}") from exc
        if file_sr != sr:
            raise NekonoError(f"ffmpeg menghasilkan samplerate {file_sr}, bukan {sr}")
        if stereo.shape[1] != 2:
            raise NekonoError("ffmpeg tidak menghasilkan audio stereo")

        candidates, processed = analyze_stereo(stereo, sr, params, hpss=hpss)

        out_dir.mkdir(parents=True, exist_ok=True)
        wav_path = audio_path(out_dir)
        try:
            sf.write(wav_path, processed, sr, subtype="PCM_16", format="WAV")
            reread, read_sr = sf.read(wav_path, dtype="float32", always_2d=True)
        except Exception as exc:
            raise NekonoError(f"gagal menulis audio.wav: {exc}") from exc
        if read_sr != sr:
            raise NekonoError("audio.wav terbaca dengan samplerate yang salah")

        mono_mix = np.mean(reread, axis=1, dtype=np.float32)
        try:
            final_candidates, slices = build(candidates, mono_mix, sr, params)
        except ValueError as exc:
            raise NekonoError(str(exc)) from exc

        song = {
            "version": 3,
            "sr": sr,
            "meta": {
                "source": source,
                "created": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "params": {key: params[key] for key in SLICE_PARAMS},
            },
            "candidates": final_candidates,
            "slices": slices,
        }
        write_song(out_dir, song)

        if plot:
            from .edit import write_wave_png

            write_wave_png(out_dir, song, reread)

        progress(f"Lagu disimpan di: {out_dir}")
        _print_summary(slices, sr, progress)
        if keep_source:
            progress(f"Sumber sementara disimpan di: {tmpdir}")
        return song, out_dir
    finally:
        if not keep_source:
            shutil.rmtree(tmpdir, ignore_errors=True)
