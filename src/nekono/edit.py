"""Edit commands for an existing song folder (procedure B). No librosa import."""

from __future__ import annotations

import copy
import math
import os
from pathlib import Path
from typing import Any, Iterable

import numpy as np
import soundfile as sf

from .config import SLICE_PARAMS, resolve_edit
from .slicing import build
from .songfile import (
    NekonoError,
    audio_path,
    backup_song,
    read_song,
    song_dir_of,
    write_song,
)


def load_audio(song_dir: Path, song: dict[str, Any]) -> np.ndarray:
    path = audio_path(song_dir)
    if not path.is_file():
        raise NekonoError(f"audio.wav tidak ditemukan: {path}")
    try:
        audio, sr = sf.read(path, dtype="float32", always_2d=True)
    except Exception as exc:
        raise NekonoError(f"audio.wav tidak bisa dibaca: {exc}") from exc
    if sr != song["sr"]:
        raise NekonoError(f"samplerate audio.wav ({sr}) tidak sama dengan song.json ({song['sr']})")
    if audio.shape[1] == 1:
        audio = np.repeat(audio, 2, axis=1)
    if audio.shape[1] != 2:
        audio = audio[:, :2]
    return audio.astype(np.float32, copy=False)


def write_wave_png(
    song_dir: str | os.PathLike[str],
    song: dict[str, Any],
    audio: np.ndarray | None = None,
) -> Path:
    """Write wave.png: waveform, active boundary lines, and long-slice markers."""
    directory = song_dir_of(song_dir)
    if audio is None:
        audio = load_audio(directory, song)
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as exc:
        raise NekonoError("matplotlib tidak tersedia; pasang extra plot (pip install .[plot])") from exc

    sr = int(song["sr"])
    mono = np.mean(audio, axis=1, dtype=np.float32)
    n = len(mono)
    fig, ax = plt.subplots(figsize=(12, 3.5), dpi=120)
    if n:
        points = 4000
        edges = np.linspace(0, n, min(points, n) + 1, dtype=np.int64)
        starts = edges[:-1]
        mask = edges[1:] > starts
        starts = starts[mask]
        upper = np.maximum.reduceat(mono, starts)
        lower = np.minimum.reduceat(mono, starts)
        t = starts / sr
        ax.fill_between(t, lower, upper, color="#3b6ea5", linewidth=0)
    for sl in song["slices"]:
        if sl["kind"] == "long":
            ax.axvspan(sl["start"] / sr, sl["eff_end"] / sr, color="#f0a020", alpha=0.20)
        ax.axvline(sl["start"] / sr, color="#d04030", linewidth=0.7, alpha=0.8)
    ax.set_xlim(0, n / sr if n else 1)
    ax.set_ylim(-1.05, 1.05)
    ax.set_xlabel("detik")
    ax.set_ylabel("amplitudo")
    ax.set_title(f"waveform, batas aktif (merah), slice long (oranye) - {len(song['slices'])} slice")
    fig.tight_layout()
    out = directory / "wave.png"
    try:
        fig.savefig(out)
    except OSError as exc:
        raise NekonoError(f"gagal menulis wave.png: {exc}") from exc
    finally:
        plt.close(fig)
    return out


def _print_list(song: dict[str, Any]) -> None:
    sr = int(song["sr"])
    print("  i   mulai_s  efektif_s  kind")
    for sl in song["slices"]:
        print(
            f"{sl['i']:>3}  {sl['start'] / sr:8.3f}  "
            f"{(sl['eff_end'] - sl['start']) / sr:9.3f}  {sl['kind']}"
        )


def _cmd_preview(song: dict[str, Any], audio: np.ndarray, tokens: list[str]) -> int:
    """Play slices from index i with no gap, or write them to a WAV file."""
    render: str | None = None
    positional: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--render":
            if i + 1 >= len(tokens):
                raise NekonoError("opsi --render butuh nama berkas")
            render = tokens[i + 1]
            i += 2
        elif tok.startswith("--render="):
            render = tok.split("=", 1)[1]
            i += 1
        else:
            positional.append(tok)
            i += 1
    if len(positional) > 1:
        raise NekonoError("pemakaian: nekono edit <folder> preview [i] [--render out.wav]")
    try:
        start_index = int(positional[0]) if positional else 0
    except ValueError as exc:
        raise NekonoError("indeks preview harus bilangan bulat") from exc
    slices = song["slices"]
    if not slices:
        raise NekonoError("slices kosong; jalankan prepare atau edit terlebih dahulu")
    if not (0 <= start_index < len(slices)):
        raise NekonoError(f"indeks preview di luar jangkauan: {start_index} (N={len(slices)})")
    pieces = [audio[sl["start"] : sl["eff_end"]] for sl in slices[start_index:]]
    joined = np.concatenate(pieces, axis=0) if pieces else np.zeros((0, 2), dtype=np.float32)
    if render is not None:
        out = Path(render)
        try:
            sf.write(out, joined, int(song["sr"]), subtype="PCM_16", format="WAV")
        except Exception as exc:
            raise NekonoError(f"gagal menulis hasil preview: {out}: {exc}") from exc
        print(f"Preview ditulis ke: {out}")
        return 0
    try:
        import sounddevice as sd

        sd.play(joined, int(song["sr"]), blocking=True)
    except Exception as exc:
        raise NekonoError(f"tidak bisa memutar preview: {exc}") from exc
    return 0


def _parse_int(token: str, what: str) -> int:
    try:
        return int(token)
    except ValueError as exc:
        raise NekonoError(f"{what} harus bilangan bulat: {token!r}") from exc


def _parse_finite(token: str, what: str) -> float:
    try:
        value = float(token)
    except ValueError as exc:
        raise NekonoError(f"{what} harus angka: {token!r}") from exc
    if not math.isfinite(value):
        raise NekonoError(f"{what} harus angka berhingga: {token!r}")
    return value


def _find_candidate(candidates: list[dict[str, Any]], t: int) -> dict[str, Any] | None:
    for cand in candidates:
        if cand["t"] == t:
            return cand
    return None


def run_edit(
    song_path: str | os.PathLike[str],
    command: list[str],
    set_values: Iterable[str] = (),
    render: str | None = None,
) -> int:
    """Execute one edit command.

    ``command`` excludes the song path and --set flags. Candidate-changing
    commands run procedure S, back up song.json to song.json.bak, and write the
    new song.json. Read-only commands with --set only use an in-memory view.
    """
    song_dir = song_dir_of(song_path)
    stored_song = read_song(song_dir)
    set_values = list(set_values)
    params = resolve_edit(set_values, stored_song["meta"]["params"])
    sr = int(stored_song["sr"])
    audio: np.ndarray | None = None

    def get_audio() -> np.ndarray:
        nonlocal audio
        if audio is None:
            audio = load_audio(song_dir, stored_song)
        return audio

    if not command:
        raise NekonoError("perintah edit tidak diberikan")
    name = command[0].lower()

    def derived() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        mono = np.mean(get_audio(), axis=1, dtype=np.float32)
        try:
            return build(stored_song["candidates"], mono, sr, params)
        except ValueError as exc:
            raise NekonoError(str(exc)) from exc

    def effective_song() -> dict[str, Any]:
        if not set_values:
            return stored_song
        cands, slices = derived()
        view = copy.deepcopy(stored_song)
        view["candidates"] = cands
        view["slices"] = slices
        view["meta"]["params"] = {key: params[key] for key in SLICE_PARAMS}
        return view

    # ---- read-only commands -------------------------------------------------
    if name == "list":
        if len(command) != 1:
            raise NekonoError("pemakaian: nekono edit <folder> list")
        _print_list(effective_song())
        return 0
    if name == "plot":
        if len(command) != 1:
            raise NekonoError("pemakaian: nekono edit <folder> plot")
        view = effective_song()
        out = write_wave_png(song_dir, view, get_audio())
        print(f"Grafik disimpan di: {out}")
        return 0
    if name == "preview":
        tokens = list(command[1:])
        if render is not None:
            tokens += ["--render", render]
        return _cmd_preview(effective_song(), get_audio(), tokens)

    # ---- modifying commands -------------------------------------------------
    if name not in ("merge", "split", "nudge", "threshold"):
        raise NekonoError(f"perintah edit tidak dikenal: {name}")

    base_cands, base_slices = derived()
    candidates = [dict(cand) for cand in base_cands]
    slices = [dict(sl) for sl in base_slices]
    min_samples = int(round(float(params["min_slice_ms"]) * sr / 1000.0))
    min_seconds = float(params["min_slice_ms"]) / 1000.0

    if name == "merge":
        if len(command) != 2:
            raise NekonoError("pemakaian: nekono edit <folder> merge i")
        i = _parse_int(command[1], "indeks merge")
        if i < 0 or i + 1 >= len(slices):
            raise NekonoError(f"slice i+1 tidak ada untuk merge: i={i}, jumlah slice={len(slices)}")
        boundary_t = int(slices[i + 1]["start"])
        cand = _find_candidate(candidates, boundary_t)
        if cand is None:
            raise NekonoError(f"kandidat batas slice {i + 1} tidak ditemukan")
        cand["active"] = False
        cand["manual"] = True
        message = (
            f"Slice {i} dan {i + 1} digabung; batas {boundary_t / sr:.3f} s dinonaktifkan (manual)."
        )

    elif name == "split":
        if len(command) != 3:
            raise NekonoError("pemakaian: nekono edit <folder> split i T")
        i = _parse_int(command[1], "indeks split")
        t_seconds = _parse_finite(command[2], "waktu split T")
        if i < 0 or i >= len(slices):
            raise NekonoError(f"indeks slice di luar jangkauan untuk split: {i}")
        sl = slices[i]
        t_sample = int(round(t_seconds * sr))
        lo = int(sl["start"]) + min_samples
        hi = int(sl["end"]) - min_samples
        if t_sample < lo or t_sample > hi:
            raise NekonoError(
                f"posisi split harus di dalam slice {i} dan >= {params['min_slice_ms']:g} ms "
                f"dari kedua tepinya"
            )
        existing = _find_candidate(candidates, t_sample)
        if existing is not None:
            existing["strength"] = 1.0
            existing["active"] = True
            existing["manual"] = True
        else:
            candidates.append(
                {"t": t_sample, "strength": 1.0, "active": True, "manual": True}
            )
        candidates.sort(key=lambda c: c["t"])
        message = f"Slice {i} dipisah di {t_sample / sr:.3f} s (manual)."

    elif name == "nudge":
        if len(command) != 3:
            raise NekonoError("pemakaian: nekono edit <folder> nudge i +MS|-MS")
        i = _parse_int(command[1], "indeks nudge")
        delta_ms = _parse_finite(command[2], "geseran nudge (ms)")
        if i < 0 or i >= len(slices):
            raise NekonoError(f"indeks slice di luar jangkauan untuk nudge: {i}")
        old_t = int(slices[i]["start"])
        cand = _find_candidate(candidates, old_t)
        if cand is None:
            raise NekonoError(f"kandidat batas slice {i} tidak ditemukan")
        n_audio = len(get_audio())
        new_t = old_t + int(round(delta_ms * sr / 1000.0))
        if new_t < 0 or new_t >= n_audio:
            raise NekonoError("hasil nudge berada di luar audio")
        for other in candidates:
            if other is cand or not other["active"]:
                continue
            if abs(new_t - other["t"]) < min_samples:
                raise NekonoError(
                    f"nudge terlalu dekat dengan kandidat aktif lain; jarak minimum {min_seconds:g} s"
                )
        # Keep t unique: an inactive candidate at the destination is absorbed.
        candidates = [c for c in candidates if c is cand or c["t"] != new_t]
        cand["t"] = new_t
        cand["manual"] = True
        cand["active"] = True
        candidates.sort(key=lambda c: c["t"])
        message = f"Batas slice {i} digeser {delta_ms:+g} ms ke {new_t / sr:.3f} s (manual)."

    else:  # threshold
        if len(command) != 2:
            raise NekonoError("pemakaian: nekono edit <folder> threshold X")
        new_threshold = _parse_finite(command[1], "threshold")
        params["threshold"] = new_threshold
        message = f"Threshold diset ke {new_threshold:g}."

    # Rebuild with procedure S before touching any file.
    mono = np.mean(get_audio(), axis=1, dtype=np.float32)
    try:
        final_candidates, final_slices = build(candidates, mono, sr, params)
    except ValueError as exc:
        raise NekonoError(str(exc)) from exc

    new_song = copy.deepcopy(stored_song)
    new_song["candidates"] = final_candidates
    new_song["slices"] = final_slices
    new_song["meta"]["params"] = {key: params[key] for key in SLICE_PARAMS}

    # Backup is made only after the new state is known to be valid.
    backup_song(song_dir)
    write_song(song_dir, new_song)
    print(f"{message} Jumlah slice: {len(final_slices)}. Cadangan: song.json.bak")
    return 0
