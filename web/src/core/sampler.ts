import type { PlayParams } from "./config";
import type { EngineCallbacks } from "./engine";
import type { Slice } from "./slicing";

/**
 * Prototype "sampler with MIDI-style control".
 *
 * Audio always comes from the original recording. Each slice keeps its natural
 * decay and gets a phase-aligned loop point in the tail so a held key can
 * sustain smoothly. Voices overlap instead of cutting each other, and release
 * uses a soft fade instead of a hard slice boundary.
 */
export interface SamplerNote {
  index: number;
  kind: "short" | "long";
  start: number;
  end: number;
  loopStart: number;
  loopEnd: number;
  canLoop: boolean;
}

interface LoopPoints {
  start: number;
  end: number;
}

/** Correlation between the audio after `end` and the audio at `start` (1 = same shape). */
function loopMatch(mono: Float32Array, start: number, end: number, window: number): number {
  let dot = 0;
  let ea = 0;
  let eb = 0;
  for (let k = 0; k < window; k++) {
    const a = mono[start + k];
    const b = mono[end + k];
    dot += a * b;
    ea += a * a;
    eb += b * b;
  }
  if (ea <= 1e-12 || eb <= 1e-12) return 0;
  return dot / Math.sqrt(ea * eb);
}

/**
 * Find loop points in the natural tail: pick a loop end near the decay point and
 * search a loop start whose waveform matches the audio right after the loop end.
 * This makes the jump at the loop boundary continuous instead of a click.
 */
function findLoop(mono: Float32Array, start: number, end: number, anchor: number, sr: number): LoopPoints | null {
  const target = 0.09 * sr;
  const minLength = Math.max(0.05 * sr, 256);
  const maxLength = 0.2 * sr;
  const tailRoom = Math.max(256, 0.02 * sr);
  const loopEnd = Math.floor(Math.min(anchor, end - tailRoom));
  if (loopEnd - start < minLength + 0.04 * sr) return null;
  const window = Math.min(256, end - loopEnd);
  if (window < 64) return null;
  const lowest = Math.max(start + Math.floor(0.04 * sr), loopEnd - maxLength);
  const highest = loopEnd - minLength;
  if (highest <= lowest) return null;
  let rms = 0;
  for (let k = 0; k < window; k++) rms += mono[loopEnd + k] * mono[loopEnd + k];
  rms = Math.sqrt(rms / window);
  if (rms <= 1e-6) return null;
  let bestScore = -Infinity;
  let bestStart = lowest;
  let nearLength = 0;
  let nearStart = lowest;
  for (let s = lowest; s <= highest; s++) {
    // The jump at the loop boundary must be small, and the wave shape must match.
    if (Math.abs(mono[s] - mono[loopEnd]) > 0.35 * rms) continue;
    const score = loopMatch(mono, s, loopEnd, window);
    if (score > bestScore) {
      bestScore = score;
      bestStart = s;
      nearLength = Math.abs(loopEnd - s - target);
      nearStart = s;
    } else if (score >= bestScore - 0.01) {
      const dist = Math.abs(loopEnd - s - target);
      if (dist < nearLength) {
        nearLength = dist;
        nearStart = s;
      }
    }
  }
  if (bestScore < 0.9) return null;
  const chosen = loopMatch(mono, nearStart, loopEnd, window) >= bestScore - 0.02 ? nearStart : bestStart;
  return { start: chosen, end: loopEnd };
}

/** Frame where the natural decay has fallen about 20 dB below the peak. */
function decayPoint(mono: Float32Array, start: number, end: number, sr: number): number {
  const frame = Math.max(1, Math.round(sr * 0.02));
  const frames = Math.floor((end - start) / frame);
  if (frames < 3) return end;
  const levels = new Float64Array(frames);
  let peakIndex = 0;
  for (let k = 0; k < frames; k++) {
    let sum = 0;
    const from = start + k * frame;
    for (let i = 0; i < frame; i++) sum += mono[from + i] * mono[from + i];
    levels[k] = Math.sqrt(sum / frame);
    if (levels[k] > levels[peakIndex]) peakIndex = k;
  }
  const gate = levels[peakIndex] * 0.1;
  for (let k = peakIndex + 1; k < frames; k++) {
    if (levels[k] <= gate) return start + k * frame;
  }
  return end;
}

/** Build loop points for each slice from the full mono recording. */
export function buildSamplerNotes(mono: Float32Array, slices: readonly Slice[], sr: number): SamplerNote[] {
  return slices.map((sl) => {
    const start = Math.max(0, Math.min(mono.length - 1, sl.start));
    const end = Math.max(start + 1, Math.min(mono.length, sl.eff_end));
    const duration = end - start;
    let canLoop = false;
    let loopStart = start;
    let loopEnd = end;
    if (duration >= sr * 0.18) {
      const anchor = decayPoint(mono, start, end, sr);
      const loop = findLoop(mono, start, end, anchor, sr);
      if (loop) {
        loopStart = loop.start;
        loopEnd = loop.end;
        canLoop = true;
      }
    }
    return {
      index: sl.i,
      kind: sl.kind,
      start,
      end,
      loopStart: Math.round(loopStart),
      loopEnd: Math.round(loopEnd),
      canLoop,
    };
  });
}

interface SamplerVoice {
  vid: number;
  index: number;
  kind: "short" | "long";
  owners: Set<string>;
  source: AudioBufferSourceNode;
  gain: GainNode;
  startedAt: number;
  naturalEnd: number;
  released: boolean;
  forced: boolean;
  done: boolean;
  seq: number;
  timers: number[];
}

export class SamplerEngine {
  pointer = 0;
  enabled = true;
  private ctx: AudioContext;
  private master: GainNode;
  private params: PlayParams;
  private buffer: AudioBuffer | null = null;
  private sr = 44100;
  private notes: SamplerNote[] = [];
  private voices: SamplerVoice[] = [];
  private nextSeq = 0;
  private lastTrigger = -Infinity;
  private currentVid = 0;
  private pressed = new Set<string>();
  private callbacks: EngineCallbacks;

  constructor(ctx: AudioContext, params: PlayParams, callbacks: EngineCallbacks = {}) {
    this.ctx = ctx;
    this.params = { ...params };
    this.callbacks = callbacks;
    this.master = ctx.createGain();
    this.master.gain.value = params.master_gain;
    this.master.connect(ctx.destination);
  }

  setAudio(left: Float32Array, right: Float32Array, sr: number, notes: SamplerNote[]): void {
    const buffer = this.ctx.createBuffer(2, left.length, sr);
    buffer.getChannelData(0).set(left);
    buffer.getChannelData(1).set(right);
    this.buffer = buffer;
    this.sr = sr;
    this.notes = notes;
  }

  get sliceCount(): number {
    return this.notes.length;
  }

  reset(): void {
    this.stopAll();
    this.pointer = 0;
  }

  private keyDown(key: string): void {
    const now = this.ctx.currentTime;
    this.pressed.add(key);
    if (!this.enabled) return;
    if (now - this.lastTrigger < this.params.chord_window) {
      const voice = this.voices.find((v) => v.vid === this.currentVid && !v.done);
      if (voice) {
        voice.owners.add(key);
        this.callbacks.onStart?.(voice.index, key, voice.kind);
      }
      return;
    }
    if (this.pointer >= this.notes.length) {
      if (this.params.loop) this.pointer = 0;
      else return;
    }
    const index = this.pointer++;
    this.lastTrigger = now;
    this.currentVid++;
    this.startVoice(this.currentVid, index, key);
  }

  private startVoice(vid: number, index: number, key: string): void {
    const note = this.notes[index];
    const buffer = this.buffer;
    if (!note || !buffer) return;
    this.enforceVoiceLimit();
    const now = this.ctx.currentTime;
    const source = this.ctx.createBufferSource();
    source.buffer = buffer;
    if (note.canLoop) {
      source.loop = true;
      source.loopStart = note.loopStart / this.sr;
      source.loopEnd = note.loopEnd / this.sr;
    }
    const gain = this.ctx.createGain();
    source.connect(gain);
    gain.connect(this.master);

    const duration = (note.end - note.start) / this.sr;
    const fadeIn = Math.min(duration, this.params.fade_in_ms / 1000);
    gain.gain.setValueAtTime(0, now);
    if (fadeIn > 0) gain.gain.linearRampToValueAtTime(1, now + fadeIn);
    else gain.gain.setValueAtTime(1, now);
    if (!note.canLoop) {
      const tailFade = Math.min(Math.max(0, duration - fadeIn), 0.03);
      if (tailFade > 0) {
        gain.gain.setValueAtTime(1, now + duration - tailFade);
        gain.gain.linearRampToValueAtTime(0, now + duration);
      }
    }
    source.start(now, note.start / this.sr);

    const voice: SamplerVoice = {
      vid,
      index,
      kind: note.kind,
      owners: new Set([key]),
      source,
      gain,
      startedAt: now,
      naturalEnd: note.canLoop ? Infinity : now + duration,
      released: false,
      forced: false,
      done: false,
      seq: ++this.nextSeq,
      timers: [],
    };
    if (!note.canLoop) {
      const timer = window.setTimeout(() => this.finishVoice(voice), Math.ceil(duration * 1000) + 80);
      voice.timers.push(timer);
    }
    this.voices.push(voice);
    this.callbacks.onStart?.(index, key, note.kind);
  }

  private finishVoice(voice: SamplerVoice): void {
    if (voice.done) return;
    voice.done = true;
    for (const timer of voice.timers) window.clearTimeout(timer);
    try {
      voice.source.stop();
    } catch {
      // already stopped
    }
    voice.gain.disconnect();
    voice.source.disconnect();
    this.voices = this.voices.filter((v) => v !== voice);
  }

  private fadeOut(voice: SamplerVoice, seconds: number): void {
    if (voice.done || voice.forced) return;
    const now = this.ctx.currentTime;
    const fade = Math.max(0.005, Math.min(seconds, Math.max(0.005, voice.naturalEnd - now)));
    const param = voice.gain.gain;
    try {
      param.cancelAndHoldAtTime(now);
    } catch {
      param.cancelScheduledValues(now);
      param.setValueAtTime(param.value, now);
    }
    param.linearRampToValueAtTime(0, now + fade);
    voice.forced = true;
    try {
      voice.source.stop(now + fade + 0.02);
    } catch {
      // ignore
    }
    const timer = window.setTimeout(() => this.finishVoice(voice), fade * 1000 + 60);
    voice.timers.push(timer);
  }

  private releaseVoice(voice: SamplerVoice, delay: number): void {
    if (voice.done || voice.released || voice.forced) return;
    const now = this.ctx.currentTime;
    const at = now + Math.max(0, delay);
    if (Number.isFinite(voice.naturalEnd) && at >= voice.naturalEnd) return;
    const release = this.params.release_ms / 1000;
    const param = voice.gain.gain;
    try {
      param.cancelScheduledValues(at);
      param.setValueAtTime(1, at);
    } catch {
      // ignore scheduling edge cases
    }
    if (release <= 0) param.setValueAtTime(0, at);
    else param.linearRampToValueAtTime(0, at + release);
    voice.released = true;
    voice.forced = true;
    const stopAt = at + release;
    try {
      voice.source.stop(stopAt + 0.02);
    } catch {
      // ignore
    }
    const timer = window.setTimeout(() => this.finishVoice(voice), Math.max(0, stopAt - now) * 1000 + 60);
    voice.timers.push(timer);
  }

  private enforceVoiceLimit(): void {
    const active = this.voices.filter((v) => !v.done && !v.forced);
    const limit = Math.max(1, this.params.max_voices);
    if (active.length < limit) return;
    active.sort((a, b) => a.seq - b.seq);
    const removeCount = active.length - limit + 1;
    for (const voice of active.slice(0, removeCount)) {
      this.fadeOut(voice, this.params.xfade_ms / 1000);
    }
  }

  private keyUp(key: string): void {
    this.pressed.delete(key);
    this.callbacks.onReleaseKey?.(key);
    const now = this.ctx.currentTime;
    const minHold = this.params.min_hold_ms / 1000;
    for (const voice of this.voices) {
      if (voice.done || voice.forced || !voice.owners.has(key)) continue;
      voice.owners.delete(key);
      if (voice.owners.size > 0) continue;
      const elapsed = now - voice.startedAt;
      this.releaseVoice(voice, Math.max(0, minHold - elapsed));
    }
  }

  stopAll(): void {
    for (const voice of [...this.voices]) this.fadeOut(voice, this.params.release_ms / 1000);
  }

  feed(key: string, kind: "down" | "up"): void {
    if (kind === "down") this.keyDown(key);
    else this.keyUp(key);
  }

  toggleEnabled(): boolean {
    this.enabled = !this.enabled;
    this.pressed.clear();
    this.stopAll();
    return this.enabled;
  }
}
