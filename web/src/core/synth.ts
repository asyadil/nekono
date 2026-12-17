import type { PlayParams } from "./config";
import type { EngineCallbacks } from "./engine";
import type { Slice } from "./slicing";

export interface SynthNote {
  index: number;
  kind: "short" | "long";
  freq: number;
}

interface SynthVoice {
  vid: number;
  index: number;
  kind: "short" | "long";
  freq: number;
  owners: Set<string>;
  oscillators: OscillatorNode[];
  gain: GainNode;
  startedAt: number;
  released: boolean;
  forced: boolean;
  done: boolean;
  seq: number;
  timers: number[];
}

/** Detect a fundamental frequency from a slice of the original recording. */
function detectPitch(mono: Float32Array, start: number, end: number, sr: number): number {
  const len = end - start;
  if (len < 256) return 0;
  const N = Math.min(len, Math.floor(sr * 0.12));
  const minLag = Math.max(1, Math.floor(sr / 4200));
  const maxLag = Math.min(N - 1, Math.floor(sr / 27.5));
  let e0 = 0;
  for (let i = 0; i < N; i++) e0 += mono[start + i] * mono[start + i];
  if (e0 <= 1e-8) return 0;
  let bestLag = -1;
  let bestCorr = 0;
  for (let lag = minLag; lag <= maxLag; lag++) {
    let corr = 0;
    let elag = 0;
    for (let i = 0; i < N - lag; i++) {
      corr += mono[start + i] * mono[start + i + lag];
      elag += mono[start + i + lag] * mono[start + i + lag];
    }
    const denom = Math.sqrt(e0 * elag);
    const norm = denom > 0 ? corr / denom : 0;
    if (norm > bestCorr) {
      bestCorr = norm;
      bestLag = lag;
    }
  }
  if (bestLag < 0 || bestCorr < 0.55) return 0;
  const c0 = bestCorr;
  let cPrev = 0;
  let cNext = 0;
  if (bestLag > minLag) {
    let p = 0, e = 0;
    for (let i = 0; i < N - (bestLag - 1); i++) {
      p += mono[start + i] * mono[start + i + (bestLag - 1)];
      e += mono[start + i + (bestLag - 1)] * mono[start + i + (bestLag - 1)];
    }
    cPrev = e > 0 ? p / Math.sqrt(e0 * e) : 0;
  }
  if (bestLag < maxLag) {
    let p = 0, e = 0;
    for (let i = 0; i < N - (bestLag + 1); i++) {
      p += mono[start + i] * mono[start + i + (bestLag + 1)];
      e += mono[start + i + (bestLag + 1)] * mono[start + i + (bestLag + 1)];
    }
    cNext = e > 0 ? p / Math.sqrt(e0 * e) : 0;
  }
  const denom2 = 2 * (2 * c0 - cPrev - cNext);
  const shift = denom2 > 0 ? (cNext - cPrev) / denom2 : 0;
  const period = bestLag + shift;
  if (period <= 0) return 0;
  return sr / period;
}

function snapToSemitone(freq: number): number {
  if (freq <= 0) return 0;
  const a4 = 440;
  const semitones = 12 * Math.log2(freq / a4);
  const rounded = Math.round(semitones);
  return a4 * Math.pow(2, rounded / 12);
}

export function buildSynthNotes(mono: Float32Array, slices: readonly Slice[], sr: number): SynthNote[] {
  return slices.map((sl) => {
    const start = Math.max(0, Math.min(mono.length - 1, sl.start));
    const end = Math.max(start + 1, Math.min(mono.length, sl.eff_end));
    const raw = detectPitch(mono, start, end, sr);
    const freq = snapToSemitone(raw > 0 ? raw : 0);
    return {
      index: sl.i,
      kind: sl.kind,
      freq: freq > 0 ? freq : 440,
    };
  });
}

const PARTIALS = [1, 2, 3, 4, 5, 6];
const AMPS = [1, 0.42, 0.22, 0.12, 0.07, 0.04];

export class SynthEngine {
  pointer = 0;
  enabled = true;
  private ctx: AudioContext;
  private master: GainNode;
  private params: PlayParams;
  private notes: SynthNote[] = [];
  private voices: SynthVoice[] = [];
  private nextSeq = 0;
  private lastTrigger = -Infinity;
  private currentVid = 0;
  private pressed = new Set<string>();
  private callbacks: EngineCallbacks;

  constructor(ctx: AudioContext, params: PlayParams, callbacks: EngineCallbacks = {}) {
    this.ctx = ctx;
    this.params = { ...params, policy: "layer", max_voices: Math.max(params.max_voices, 24) };
    this.callbacks = callbacks;
    this.master = ctx.createGain();
    this.master.gain.value = params.master_gain;
    this.master.connect(ctx.destination);
  }

  setNotes(notes: SynthNote[]): void {
    this.stopAll();
    this.notes = notes;
  }

  setSource(mono: Float32Array, slices: readonly Slice[], sr: number): void {
    const notes = buildSynthNotes(mono, slices, sr);
    this.setNotes(notes);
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
    if (!note) return;
    this.applyPolicy();
    this.enforceVoiceLimit();
    const now = this.ctx.currentTime;
    const gain = this.ctx.createGain();
    gain.connect(this.master);
    gain.gain.setValueAtTime(0, now);
    gain.gain.linearRampToValueAtTime(1, now + 0.012);
    const oscillators: OscillatorNode[] = [];
    for (let p=0; p < PARTIALS.length; p++) {
      const f = note.freq * PARTIALS[p] * (1 + 0.0007 * PARTIALS[p] * PARTIALS[p]);
      if (f > this.ctx.sampleRate / 2.2) continue;
      const osc = this.ctx.createOscillator();
      osc.type = "sine";
      osc.frequency.value = f;
      const og = this.ctx.createGain();
      og.gain.value = AMPS[p] * 0.18;
      osc.connect(og);
      og.connect(gain);
      osc.start(now);
      oscillators.push(osc);
    }
    const voice: SynthVoice = {
      vid,
      index,
      kind: note.kind,
      freq: note.freq,
      owners: new Set([key]),
      oscillators,
      gain,
      startedAt: now,
      released: false,
      forced: false,
      done: false,
      seq: ++this.nextSeq,
      timers: [],
    };
    this.voices.push(voice);
    this.callbacks.onStart?.(index, key, note.kind);
  }

  private finishVoice(voice: SynthVoice): void {
    if (voice.done) return;
    voice.done = true;
    for (const t of voice.timers) window.clearTimeout(t);
    for (const osc of voice.oscillators) {
      try {
        osc.stop();
      } catch {
        // already stopped
      }
      osc.disconnect();
    }
    voice.gain.disconnect();
    this.voices = this.voices.filter((v) => v !== voice);
  }

  private fadeOut(voice: SynthVoice, seconds: number): void {
    if (voice.done || voice.forced) return;
    const now = this.ctx.currentTime;
    const fade = Math.max(0.03, seconds);
    const param = voice.gain.gain;
    try {
      param.cancelAndHoldAtTime(now);
    } catch {
      param.cancelScheduledValues(now);
      param.setValueAtTime(param.value, now);
    }
    param.linearRampToValueAtTime(0, now + fade);
    voice.forced = true;
    for (const osc of voice.oscillators) {
      try {
        osc.stop(now + fade + 0.02);
      } catch {
        // ignore
      }
    }
    const timer = window.setTimeout(() => this.finishVoice(voice), fade * 1000 + 60);
    voice.timers.push(timer);
  }

  private releaseVoice(voice: SynthVoice, delay: number): void {
    if (voice.done || voice.released || voice.forced) return;
    const now = this.ctx.currentTime;
    const at = now + Math.max(0, delay);
    const release = Math.max(0.2, this.params.release_ms / 1000);
    const param = voice.gain.gain;
    try {
      param.cancelScheduledValues(at);
      param.setValueAtTime(1, at);
    } catch {
      // ignore
    }
    if (release <= 0) param.setValueAtTime(0, at);
    else param.linearRampToValueAtTime(0, at + release);
    voice.released = true;
    voice.forced = true;
    const stopAt = at + release;
    for (const osc of voice.oscillators) {      try {
        osc.stop(stopAt + 0.02);
      } catch {
        // ignore
      }
    }
    const timer = window.setTimeout(() => this.finishVoice(voice), Math.max(0, stopAt - now) * 1000 + 60);
    voice.timers.push(timer);
  }

  private applyPolicy(): void {
    for (const voice of this.voices) {
      if (voice.done) continue;
      if (this.params.policy === "layer" && voice.kind === "long" && voice.owners.size > 0 && !voice.forced) continue;
      if (!voice.forced) this.fadeOut(voice, Math.min(Math.max(0.03, this.params.xfade_ms / 1000), 0.08));
    }
  }

  private enforceVoiceLimit(): void {
    const active = this.voices.filter((v) => !v.done && !v.forced && !(v.kind === "long" && v.owners.size > 0));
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
          const minHold = Math.max(0.2, this.params.min_hold_ms / 1000);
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