"""Synthetic audio fixtures for Neko Piano tests."""

from __future__ import annotations

import numpy as np

SR = 44100


def pluck(
    freq: float,
    dur: float = 0.6,
    amp: float = 0.5,
    decay: float = 6.0,
    sr: int = SR,
) -> np.ndarray:
    """A decaying sine tone: a pluck."""
    n = int(round(dur * sr))
    t = np.arange(n, dtype=np.float64) / sr
    env = np.exp(-decay * t)
    # A short linear attack avoids a click at t=0 while keeping a clear onset.
    attack = min(n, max(1, int(round(0.004 * sr))))
    env[:attack] *= np.linspace(0.0, 1.0, attack, endpoint=False)
    # Fade the tail so the end of the pluck is not an artificial onset.
    release = min(n, max(1, int(round(0.015 * sr))))
    env[-release:] *= np.linspace(1.0, 0.0, release, endpoint=False)
    return (amp * env * np.sin(2.0 * np.pi * freq * t)).astype(np.float32)


def tone(
    freq: float,
    dur: float,
    amp: float = 0.4,
    sr: int = SR,
    fade: float = 0.004,
) -> np.ndarray:
    """A sustained sine tone with short fade-in and fade-out."""
    n = int(round(dur * sr))
    t = np.arange(n, dtype=np.float64) / sr
    out = amp * np.sin(2.0 * np.pi * freq * t)
    edge = min(n // 2, max(1, int(round(fade * sr))))
    if edge > 0:
        out[:edge] *= np.linspace(0.0, 1.0, edge, endpoint=False)
        out[-edge:] *= np.linspace(1.0, 0.0, edge, endpoint=False)
    return out.astype(np.float32)


def chord(
    freqs: tuple[float, ...] | list[float],
    dur: float = 0.8,
    amp: float = 0.18,
    decay: float = 3.0,
    sr: int = SR,
) -> np.ndarray:
    """Several sine partials started together."""
    n = int(round(dur * sr))
    t = np.arange(n, dtype=np.float64) / sr
    env = np.exp(-decay * t)
    out = np.zeros(n, dtype=np.float64)
    for freq in freqs:
        out += np.sin(2.0 * np.pi * freq * t)
    return (amp * env * out).astype(np.float32)


def mix_events(
    events: list[tuple[float, np.ndarray]],
    dur: float,
    sr: int = SR,
    noise_prefix: float = 0.0,
    noise_db: float = -45.0,
    seed: int = 0,
) -> np.ndarray:
    """Mix (start_seconds, mono_signal) events into a stereo float32 song.

    ``noise_prefix`` adds white noise at ``noise_db`` dBFS before the events
    (the total length grows by the prefix).
    """
    prefix_n = int(round(noise_prefix * sr))
    total = prefix_n + int(round(dur * sr))
    mono = np.zeros(total, dtype=np.float64)
    for start_s, sig in events:
        start = prefix_n + int(round(start_s * sr))
        end = min(total, start + len(sig))
        if start < 0 or start >= total:
            continue
        mono[start:end] += sig[: end - start]
    if noise_prefix > 0:
        rng = np.random.default_rng(seed)
        noise = rng.standard_normal(prefix_n)
        rms_target = 10.0 ** (noise_db / 20.0)
        noise *= rms_target / np.sqrt(np.mean(noise * noise))
        mono[:prefix_n] = noise
    # Keep a little headroom so the fixture never clips.
    peak = float(np.max(np.abs(mono))) if len(mono) else 0.0
    if peak > 0.95:
        mono *= 0.95 / peak
    stereo = np.repeat(mono.astype(np.float32)[:, None], 2, axis=1)
    return stereo


def song_plucks(
    sr: int = SR,
    pluck_times: list[float] | None = None,
    dur: float | None = None,
) -> np.ndarray:
    """Plucks at known times (A1)."""
    times = pluck_times or [0.50, 1.20, 1.90, 2.60, 3.30, 4.00]
    events = [
        (t, pluck(220.0 * (1.0 + 0.12 * i), dur=0.5, amp=0.45, sr=sr))
        for i, t in enumerate(times)
    ]
    total = dur or (max(times) + 0.8)
    return mix_events(events, total, sr=sr)


def song_long_between_plucks(sr: int = SR) -> np.ndarray:
    """Plucks around one 2.4 s sustained note (A2)."""
    events: list[tuple[float, np.ndarray]] = []
    for i, t in enumerate([0.40, 1.00, 1.60]):
        events.append((t, pluck(220.0 + 40.0 * i, dur=0.5, decay=6.5, sr=sr)))
    events.append((2.20, tone(330.0, 2.40, amp=0.35, sr=sr)))
    for i, t in enumerate([5.10, 5.70, 6.30]):
        events.append((t, pluck(260.0 + 35.0 * i, dur=0.5, decay=6.5, sr=sr)))
    return mix_events(events, 7.20, sr=sr)


def song_slow(sr: int = SR) -> np.ndarray:
    """Slow song: every slice is about one second (A3)."""
    events = []
    for i in range(8):
        t = 0.40 + 1.0 * i
        events.append((t, pluck(220.0 + 20.0 * i, dur=0.95, decay=4.2, sr=sr, amp=0.42)))
    return mix_events(events, 8.80, sr=sr)


def song_noise_prefix(sr: int = SR) -> np.ndarray:
    """0.3 s of -45 dBFS noise before the first pluck (A4).

    Eight equal plucks at 0.65 s spacing keep the 99th-percentile onset
    envelope close to the pluck peaks, so the low noise bump stays below the
    default strength threshold.
    """
    events = [
        (t, pluck(440.0, dur=0.5, decay=6.0, sr=sr, amp=0.45))
        for t in (0.90 + 0.65 * i for i in range(8))
    ]
    return mix_events(events, 6.40, sr=sr, noise_prefix=0.30, noise_db=-45.0)

def song_chord_then_plucks(sr: int = SR) -> np.ndarray:
    """A three-note chord followed by plucks."""
    events: list[tuple[float, np.ndarray]] = [
        (0.40, chord((261.63, 329.63, 392.0), dur=1.4, amp=0.20, decay=2.5, sr=sr)),
        (2.00, pluck(220.0, dur=0.5, sr=sr)),
        (2.60, pluck(277.0, dur=0.5, sr=sr)),
        (3.20, pluck(330.0, dur=0.5, sr=sr)),
    ]
    return mix_events(events, 4.00, sr=sr)
