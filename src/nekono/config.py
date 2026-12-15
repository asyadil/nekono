"""Configuration: code defaults < config.toml < --set key=value."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any, Iterable

from .songfile import NekonoError

DEFAULTS_PREPARE: dict[str, Any] = {
    "sr": 44100,
    "cand_delta": 0.03,
    "threshold": 0.20,
    "preroll_ms": 10,
    "min_slice_ms": 80,
    "tail_db": 45,
    "tail_floor_db": -60,
    "long_ms": 350,
    "long_k": 2.0,
}

DEFAULTS_PLAY: dict[str, Any] = {
    "chord_window": 0.040,
    "fade_in_ms": 3,
    "xfade_ms": 12,
    "release_ms": 120,
    "tail_fade_ms": 30,
    "min_hold_ms": 120,
    "policy": "cut",
    "max_voices": 8,
    "blocksize": 256,
    "master_gain": 0.8,
    "loop": False,
}

DEFAULTS: dict[str, dict[str, Any]] = {
    "prepare": DEFAULTS_PREPARE,
    "play": DEFAULTS_PLAY,
}

# Parameters stored in song.json meta.params (used by build/edit).
SLICE_PARAMS = (
    "threshold",
    "min_slice_ms",
    "tail_db",
    "tail_floor_db",
    "long_ms",
    "long_k",
)


def _convert(stage: str, key: str, raw: Any) -> Any:
    default = DEFAULTS[stage][key]
    if isinstance(default, bool):
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, str):
            text = raw.strip().lower()
            if text in ("true", "1", "yes", "on"):
                return True
            if text in ("false", "0", "no", "off"):
                return False
        raise NekonoError(f"nilai {stage}.{key} harus true atau false")
    if isinstance(default, int):
        if isinstance(raw, bool):
            raise NekonoError(f"nilai {stage}.{key} harus bilangan bulat")
        try:
            value = int(raw)
        except (TypeError, ValueError) as exc:
            raise NekonoError(f"nilai {stage}.{key} harus bilangan bulat") from exc
        if isinstance(raw, float) and raw != value:
            raise NekonoError(f"nilai {stage}.{key} harus bilangan bulat")
        return value
    if isinstance(default, float):
        if isinstance(raw, bool):
            raise NekonoError(f"nilai {stage}.{key} harus angka")
        try:
            return float(raw)
        except (TypeError, ValueError) as exc:
            raise NekonoError(f"nilai {stage}.{key} harus angka") from exc
    return str(raw)


def _validate(stage: str, params: dict[str, Any]) -> None:
    for key, value in list(params.items()):
        default = DEFAULTS[stage][key]
        if isinstance(default, bool):
            if not isinstance(value, bool):
                raise NekonoError(f"nilai {stage}.{key} harus true atau false")
        elif isinstance(default, int):
            if isinstance(value, bool) or not isinstance(value, int):
                raise NekonoError(f"nilai {stage}.{key} harus bilangan bulat")
        elif isinstance(default, float):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise NekonoError(f"nilai {stage}.{key} harus angka")
            params[key] = float(value)
        elif not isinstance(value, str):
            raise NekonoError(f"nilai {stage}.{key} harus teks")

    if stage == "prepare":
        if params["sr"] <= 0:
            raise NekonoError("nilai prepare.sr harus > 0")
        if params["cand_delta"] < 0:
            raise NekonoError("nilai prepare.cand_delta harus >= 0")
        if params["preroll_ms"] < 0:
            raise NekonoError("nilai prepare.preroll_ms harus >= 0")
        if params["min_slice_ms"] <= 0:
            raise NekonoError("nilai prepare.min_slice_ms harus > 0")
        if params["tail_db"] < 0:
            raise NekonoError("nilai prepare.tail_db harus >= 0")
        if params["long_ms"] < 0 or params["long_k"] < 0:
            raise NekonoError("nilai prepare.long_ms dan long_k harus >= 0")
    else:
        if params["policy"] not in ("cut", "layer"):
            raise NekonoError("nilai play.policy harus cut atau layer")
        if params["max_voices"] < 1:
            raise NekonoError("nilai play.max_voices harus >= 1")
        if params["blocksize"] < 1:
            raise NekonoError("nilai play.blocksize harus >= 1")
        for key in (
            "chord_window",
            "fade_in_ms",
            "xfade_ms",
            "release_ms",
            "tail_fade_ms",
            "min_hold_ms",
            "master_gain",
        ):
            if params[key] < 0:
                raise NekonoError(f"nilai play.{key} harus >= 0")
        if params["master_gain"] > 1:
            raise NekonoError("nilai play.master_gain harus <= 1")


def parse_set_value(stage: str, text: str) -> tuple[str, Any]:
    """Parse one key=value string and convert it to the parameter's type."""
    if "=" not in text:
        raise NekonoError(f"format --set harus key=value: {text!r}")
    key, raw = text.split("=", 1)
    key = key.strip().lower()
    if key not in DEFAULTS[stage]:
        raise NekonoError(f"parameter tidak dikenal untuk tahap {stage}: {key}")
    return key, _convert(stage, key, raw.strip())


def apply_overrides(stage: str, params: dict[str, Any], values: Iterable[str]) -> dict[str, Any]:
    out = dict(params)
    for text in values:
        key, value = parse_set_value(stage, text)
        out[key] = value
    _validate(stage, out)
    return out


def load_config_file(path: str | Path = "config.toml") -> dict[str, dict[str, Any]]:
    """Load [prepare] and [play] tables from config.toml. Missing file means empty."""
    config_path = Path(path)
    if not config_path.exists():
        return {}
    try:
        with config_path.open("rb") as handle:
            raw = tomllib.load(handle)
    except (tomllib.TOMLDecodeError, OSError) as exc:
        raise NekonoError(f"config.toml rusak: {config_path}: {exc}") from exc

    result: dict[str, dict[str, Any]] = {}
    for section, value in raw.items():
        if section not in DEFAULTS:
            raise NekonoError(f"bagian tidak dikenal di config.toml: {section}")
        if not isinstance(value, dict):
            raise NekonoError(f"bagian {section} di config.toml harus tabel")
        converted: dict[str, Any] = {}
        for key, item in value.items():
            name = key.lower()
            if name not in DEFAULTS[section]:
                raise NekonoError(f"parameter tidak dikenal di config.toml: {section}.{name}")
            converted[name] = _convert(section, name, item)
        result[section] = converted
    return result


def resolve(
    stage: str,
    set_values: Iterable[str] = (),
    config_path: str | Path = "config.toml",
    base: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve parameters for one stage.

    With ``base`` (edit mode), the song's meta.params are the starting point and
    config.toml is not read. Without it: code defaults, then config.toml, then --set.
    """
    params: dict[str, Any] = dict(DEFAULTS[stage])
    if base is None:
        loaded = load_config_file(config_path).get(stage, {})
        params.update(loaded)
    else:
        for key in DEFAULTS[stage]:
            if key in base:
                params[key] = _convert(stage, key, base[key])
    params = apply_overrides(stage, params, set_values)
    _validate(stage, params)
    return params


def resolve_edit(set_values: Iterable[str], meta_params: dict[str, Any]) -> dict[str, Any]:
    """Edit starts from song.json meta.params; --set may only override slice parameters."""
    params: dict[str, Any] = dict(DEFAULTS_PREPARE)
    for key in SLICE_PARAMS:
        if key in meta_params:
            params[key] = _convert("prepare", key, meta_params[key])
    for text in set_values:
        key, value = parse_set_value("prepare", text)
        if key not in SLICE_PARAMS:
            raise NekonoError(f"parameter tidak bisa diubah lewat edit: {key}")
        params[key] = value
    _validate("prepare", params)
    return {key: params[key] for key in SLICE_PARAMS}
