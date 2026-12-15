"""Polyphonic voice engine. No sounddevice import; all timing is in samples."""

from __future__ import annotations

from dataclasses import dataclass, field
from queue import Empty, SimpleQueue
from typing import Any, Iterable

import numpy as np


def _ms_to_samples(ms: float, sr: int) -> int:
    return max(0, int(round(float(ms) * sr / 1000.0)))


@dataclass
class Voice:
    vid: int
    key: int
    slice_i: int
    start: int
    eff_end: int
    kind: str
    seq: int
    owners: set[int] = field(default_factory=set)
    age: int = 0
    release_start: int | None = None
    forced: tuple[int, int] | None = None
    done: bool = False


class Engine:
    """Mix voices into a preallocated block buffer.

    Commands come from other threads through ``push`` (SimpleQueue). ``process``
    is called by one thread only (the audio callback or the offline renderer).
    """

    def __init__(self, audio: np.ndarray, slices: Iterable[dict[str, Any]], sr: int, params: dict[str, Any]):
        if not isinstance(sr, int) or isinstance(sr, bool) or sr <= 0:
            raise ValueError("sr tidak valid")
        self.audio = np.ascontiguousarray(audio, dtype=np.float32)
        if self.audio.ndim != 2 or self.audio.shape[1] != 2:
            raise ValueError("audio harus float32 berbentuk (N, 2)")
        self.slices = [dict(sl) for sl in slices]
        self.sr = sr
        self.params = dict(params)

        self.policy = str(params.get("policy", "cut"))
        if self.policy not in ("cut", "layer"):
            raise ValueError("policy harus cut atau layer")
        self.max_voices = max(1, int(params.get("max_voices", 8)))
        self.master_gain = float(params.get("master_gain", 0.8))
        self.blocksize = max(1, int(params.get("blocksize", 256)))

        self.fade_in = _ms_to_samples(params.get("fade_in_ms", 3), sr)
        self.xfade = _ms_to_samples(params.get("xfade_ms", 12), sr)
        self.release = _ms_to_samples(params.get("release_ms", 120), sr)
        self.tail_fade = _ms_to_samples(params.get("tail_fade_ms", 30), sr)
        self.min_hold = _ms_to_samples(params.get("min_hold_ms", 120), sr)

        self._queue: SimpleQueue = SimpleQueue()
        # Output buffer is allocated exactly once, in the constructor.
        self._buf = np.zeros((self.blocksize, 2), dtype=np.float32)
        self._voices: list[Voice] = []
        self._next_seq = 0
        self.clip_count = 0
        self.last_started: list[tuple[int, int]] = []

    # ---- commands (any thread) -------------------------------------------
    def push(self, cmd: tuple) -> None:
        """Queue one command. Safe from another thread."""
        self._queue.put(cmd)

    # ---- audio thread -----------------------------------------------------
    def has_active(self) -> bool:
        return any(not voice.done for voice in self._voices)

    def process(self, frames: int) -> np.ndarray:
        """Apply queued commands, then render and return the next block."""
        if frames < 0 or frames > self.blocksize:
            raise ValueError("frames di luar ukuran buffer")
        self.last_started = []
        self._drain_queue()

        buf = self._buf
        buf.fill(0.0)

        for voice in self._voices:
            if not voice.done:
                self._render_voice(voice, frames, buf)
        if self._voices:
            self._voices = [voice for voice in self._voices if not voice.done]

        if self.master_gain != 1.0:
            np.multiply(buf, self.master_gain, out=buf)
        clipped = int(np.count_nonzero((buf > 1.0) | (buf < -1.0)))
        if clipped:
            self.clip_count += clipped
            np.clip(buf, -1.0, 1.0, out=buf)
        return buf if frames == self.blocksize else buf[:frames]

    def _drain_queue(self) -> None:
        while True:
            try:
                cmd = self._queue.get_nowait()
            except Empty:
                return
            self._apply_command(cmd)

    def _apply_command(self, cmd: tuple) -> None:
        if not cmd:
            return
        op = cmd[0]
        if op == "start":
            _, vid, slice_i, key = cmd
            if not (0 <= int(slice_i) < len(self.slices)):
                return
            self._apply_policy()
            self._enforce_voice_limit()
            sl = self.slices[int(slice_i)]
            self._next_seq += 1
            voice = Voice(
                vid=int(vid),
                key=int(key),
                slice_i=int(slice_i),
                start=int(sl["start"]),
                eff_end=int(sl["eff_end"]),
                kind=str(sl["kind"]),
                seq=self._next_seq,
                owners={int(key)},
            )
            self._voices.append(voice)
            self.last_started.append((int(vid), int(key)))
        elif op == "join":
            _, vid, key = cmd
            for voice in self._voices:
                if voice.vid == int(vid) and not voice.done:
                    voice.owners.add(int(key))
                    break
        elif op == "up":
            _, key = cmd
            key = int(key)
            for voice in self._voices:
                if voice.done:
                    continue
                voice.owners.discard(key)
                if voice.kind == "long" and not voice.owners and voice.release_start is None:
                    voice.release_start = max(voice.age, self.min_hold)
        elif op == "stop_all":
            for voice in self._voices:
                if not voice.done:
                    self._force(voice, self.release)
        # "quit" is handled by the caller, not by the engine.

    def _apply_policy(self) -> None:
        for voice in self._voices:
            if voice.done:
                continue
            if self.policy == "layer" and voice.kind == "long" and voice.owners:
                continue
            self._force(voice, self.xfade)

    def _enforce_voice_limit(self) -> None:
        """Before adding a new voice, fade the oldest sustained voices if at the cap."""
        sustained = [
            voice
            for voice in self._voices
            if not voice.done and voice.forced is None and voice.release_start is None
        ]
        if len(sustained) < self.max_voices:
            return
        sustained.sort(key=lambda voice: voice.seq)
        remove_count = len(sustained) - self.max_voices + 1
        for voice in sustained[:remove_count]:
            self._force(voice, self.xfade)

    def _force(self, voice: Voice, length: int) -> None:
        self._set_forced(voice, voice.age, length)

    @staticmethod
    def _set_forced(voice: Voice, start_age: int, length: int) -> None:
        new_end = start_age + length
        if voice.forced is None:
            voice.forced = (start_age, length)
        else:
            old_start, old_length = voice.forced
            if new_end < old_start + old_length:
                voice.forced = (start_age, length)

    def _render_voice(self, voice: Voice, frames: int, buf: np.ndarray) -> None:
        length = voice.eff_end - voice.start
        a0 = voice.age
        n = min(frames, length - a0)
        if n <= 0:
            voice.done = True
            return

        ages = a0 + np.arange(n, dtype=np.int64)
        termination = np.ones(n, dtype=np.float64)

        # release_env: linear fade after release_start.
        if voice.release_start is not None:
            if self.release <= 0:
                termination[ages >= voice.release_start] = 0.0
            else:
                offset = ages - voice.release_start
                mask = offset >= 0
                if np.any(mask):
                    np.minimum(
                        termination,
                        np.where(mask, np.maximum(0.0, 1.0 - offset / self.release), 1.0),
                        out=termination,
                    )

        # tail_env: linear fade that ends exactly at eff_end - start.
        if self.tail_fade > 0:
            tail = (length - ages) / float(self.tail_fade)
            np.minimum(termination, np.minimum(1.0, np.maximum(0.0, tail)), out=termination)

        # forced_env: linear fade starting at forced.start_age for forced.length.
        if voice.forced is not None:
            start_age, fade_len = voice.forced
            if fade_len <= 0:
                termination[ages >= start_age] = 0.0
            else:
                offset = ages - start_age
                mask = offset >= 0
                if np.any(mask):
                    np.minimum(
                        termination,
                        np.where(mask, np.maximum(0.0, 1.0 - offset / float(fade_len)), 1.0),
                        out=termination,
                    )

        # The voice ends when a fade-out envelope reaches zero, or at eff_end.
        zero_positions = np.flatnonzero(termination <= 0.0)
        n_eff = int(zero_positions[0]) if zero_positions.size else n
        if n_eff > 0:
            env = termination[:n_eff]
            if self.fade_in > 0:
                env = env * np.minimum(1.0, (a0 + np.arange(n_eff, dtype=np.int64)) / float(self.fade_in))
            segment = self.audio[voice.start + a0 : voice.start + a0 + n_eff]
            buf[:n_eff] += segment * env.astype(np.float32)[:, None]

        if zero_positions.size or a0 + n >= length:
            voice.age = a0 + n_eff
            voice.done = True
        else:
            voice.age = a0 + n
