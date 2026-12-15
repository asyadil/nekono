"""Read and write song.json (version 3)."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

SONG_VERSION = 3
SLICE_KINDS = ("short", "long")


class NekonoError(Exception):
    """An expected error. The CLI prints it as one line and exits with code 1."""


class SongError(NekonoError):
    """song.json is missing, broken, or has an unknown version."""


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def song_dir_of(path: str | os.PathLike[str]) -> Path:
    return Path(path)


def song_json_path(song_dir: str | os.PathLike[str]) -> Path:
    return song_dir_of(song_dir) / "song.json"


def audio_path(song_dir: str | os.PathLike[str]) -> Path:
    return song_dir_of(song_dir) / "audio.wav"


def validate_song(data: Any, path: str | os.PathLike[str] = "song.json") -> dict:
    """Validate the required structure of song.json and return it."""
    if not isinstance(data, dict):
        raise SongError(f"song.json rusak: {path}: isi harus objek JSON")
    version = data.get("version")
    if version != SONG_VERSION:
        raise SongError(f"song.json rusak: {path}: versi tidak dikenal ({version!r})")
    sr = data.get("sr")
    if not _is_int(sr) or sr <= 0:
        raise SongError(f"song.json rusak: {path}: sr tidak valid")
    meta = data.get("meta")
    if not isinstance(meta, dict) or not isinstance(meta.get("params"), dict):
        raise SongError(f"song.json rusak: {path}: meta.params tidak ada")
    candidates = data.get("candidates")
    if not isinstance(candidates, list):
        raise SongError(f"song.json rusak: {path}: candidates harus daftar")
    last_t = None
    for n, cand in enumerate(candidates):
        if not isinstance(cand, dict):
            raise SongError(f"song.json rusak: {path}: kandidat {n} tidak valid")
        t = cand.get("t")
        strength = cand.get("strength")
        active = cand.get("active")
        manual = cand.get("manual")
        if not _is_int(t) or t < 0:
            raise SongError(f"song.json rusak: {path}: kandidat {n}: t tidak valid")
        if isinstance(strength, bool) or not isinstance(strength, (int, float)):
            raise SongError(f"song.json rusak: {path}: kandidat {n}: strength tidak valid")
        if not isinstance(active, bool) or not isinstance(manual, bool):
            raise SongError(f"song.json rusak: {path}: kandidat {n}: flag tidak valid")
        if last_t is not None:
            if t == last_t:
                raise SongError(f"song.json rusak: {path}: t kandidat ganda ({t})")
            if t < last_t:
                raise SongError(f"song.json rusak: {path}: kandidat tidak urut naik")
        last_t = t
    slices = data.get("slices")
    if not isinstance(slices, list):
        raise SongError(f"song.json rusak: {path}: slices harus daftar")
    for n, sl in enumerate(slices):
        if not isinstance(sl, dict):
            raise SongError(f"song.json rusak: {path}: slice {n} tidak valid")
        if not _is_int(sl.get("i")) or sl.get("i") != n:
            raise SongError(f"song.json rusak: {path}: slice {n}: i tidak valid")
        for key in ("start", "end", "eff_end"):
            if not _is_int(sl.get(key)):
                raise SongError(f"song.json rusak: {path}: slice {n}: {key} tidak valid")
        if sl.get("kind") not in SLICE_KINDS:
            raise SongError(f"song.json rusak: {path}: slice {n}: kind tidak valid")
        if sl["end"] <= sl["start"] or not (sl["start"] < sl["eff_end"] <= sl["end"]):
            raise SongError(f"song.json rusak: {path}: slice {n}: rentang tidak valid")
        if n > 0 and slices[n - 1].get("end") != sl["start"]:
            raise SongError(f"song.json rusak: {path}: slice {n}: tidak bersambung")
    return data


def read_song(song_dir: str | os.PathLike[str]) -> dict:
    """Read and validate <song_dir>/song.json."""
    directory = song_dir_of(song_dir)
    path = song_json_path(directory)
    if not directory.is_dir():
        raise NekonoError(f"folder lagu tidak ditemukan: {directory}")
    if not path.is_file():
        raise NekonoError(f"song.json tidak ditemukan: {path}")
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise SongError(f"song.json rusak: {path}: {exc}") from exc
    except OSError as exc:
        raise SongError(f"song.json tidak bisa dibaca: {path}: {exc}") from exc
    return validate_song(data, path)


def write_song(song_dir: str | os.PathLike[str], song: dict) -> None:
    """Write song.json atomically (temp file in the same folder, then replace)."""
    directory = song_dir_of(song_dir)
    path = song_json_path(directory)
    validate_song(song, path)
    tmp = directory / "song.json.tmp"
    try:
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(song, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(tmp, path)
    except OSError as exc:
        raise NekonoError(f"song.json tidak bisa ditulis: {path}: {exc}") from exc
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def backup_song(song_dir: str | os.PathLike[str]) -> Path:
    """Copy song.json to song.json.bak (one undo level)."""
    directory = song_dir_of(song_dir)
    source = song_json_path(directory)
    target = directory / "song.json.bak"
    try:
        shutil.copy2(source, target)
    except OSError as exc:
        raise NekonoError(f"gagal membuat cadangan: {target}: {exc}") from exc
    return target
