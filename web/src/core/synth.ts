import { SplendidGrandPiano } from "smplr";
import { PitchDetector } from "pitchy";
import type { PlayParams } from "./config";
import type { EngineCallbacks } from "./engine";
import type { Slice } from "./slicing";

export interface SynthNote {
  index: number;
  kind: "short" | "long";
  freq: number;
  midi: number;
  midis: number[];
  velocities: number[];
}

interface SynthVoice {
  vid: number;
  index: number;
  kind: "short" | "long";
  midi: number;
  midis: number[];
  owners: Set<string>;
  handles: ReturnType<ReturnType<typeof SplendidGrandPiano>["start"]>[];
  startedAt: number;
  released: boolean;
  forced: boolean;
  done: boolean;
  seq: number;
  timers: number[];
}

const detectors = new Map<number, PitchDetector<Float32Array>>();
function getDetector(size: number): PitchDetector<Float32Array> {
  if (!detectors.has(size)) {
    const d = PitchDetector.forFloat32Array(size);
    d.clarityThreshold = 0.6;
    d.minVolumeDecibels = -60;
    detectors.set(size, d);
  }
  return detectors.get(size)!;
}

function freqToMidi(freq: number): number {
  if (freq <= 0) return 69;
  const midi = 69 + 12 * Math.log2(freq / 440);
  const rounded = Math.round(midi);
  return Math.max(21, Math.min(108, rounded));
}

function detectPitch(mono: Float32Array, start: number, end: number, sr: number): number {
  const len = end - start;
  if (len < 256) return 0;
  const stableStart = Math.min(end - 256, start + Math.round(sr * 0.03));
  const stableLast = Math.min(end - 256, start + Math.round(sr * 0.22));
  const sizes = len < 2048 ? [1024, 2048] : [2048, 4096];
  const candidates: { freq: number; clarity: number }[] = [];
  for (const size of sizes) {
    const det = getDetector(size);
    const step = Math.max(256, Math.round(size / 4));
    for (let off = stableStart; off <= stableLast; off += step) {
      const frame = new Float32Array(size);
      for (let i = 0; i < size; i++) {
        const idx = off + i;
        frame[i] = idx < end ? mono[idx] : 0;
      }
      const [freq, clarity] = det.findPitch(frame, sr);
      if (freq > 0 && clarity >= 0.55) candidates.push({ freq, clarity });
    }
  }
  if (candidates.length === 0) return 0;
  const freqs = candidates.map((c) => c.freq).sort((a, b) => a - b);
  let median = freqs[Math.floor(freqs.length / 2)];
  if (freqs.length % 2 === 0) {
    median = (freqs[freqs.length / 2 - 1] + freqs[freqs.length / 2]) / 2;
  }
  const maxClarity = Math.max(...candidates.map((c) => c.clarity));
  const half = candidates.filter((c) => Math.abs(c.freq - median / 2) / Math.max(1, median / 2) < 0.08);
  if (half.length > 0 && Math.max(...half.map((c) => c.clarity)) >= maxClarity * 0.65) {
    median = median / 2;
  }
  return median;
}

export function buildSynthNotes(mono: Float32Array, slices: readonly Slice[], sr: number): SynthNote[] {
  return slices.map((sl) => {
    const start = Math.max(0, Math.min(mono.length - 1, sl.start));
    const end = Math.max(start + 1, Math.min(mono.length, sl.eff_end));
    const raw = detectPitch(mono, start, end, sr);
    const midi = raw > 0 ? freqToMidi(raw) : 69;
    const freq = 440 * Math.pow(2, (midi - 69) / 12);
    return {
      index: sl.i,
      kind: sl.kind,
      freq,
      midi,
      midis: [midi],
      velocities: [1],
    };
  });
}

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
  private instrument: ReturnType<typeof SplendidGrandPiano> | null = null;
  private readyPromise: Promise<void> = Promise.resolve();

  constructor(ctx: AudioContext, params: PlayParams, callbacks: EngineCallbacks = {}) {
    this.ctx = ctx;
    this.params = { ...params };
    this.callbacks = callbacks;
    this.master = ctx.createGain();
    this.master.gain.value = params.master_gain;
    this.master.connect(ctx.destination);
  }

  get ready(): Promise<void> {
    return this.readyPromise;
  }

  setNotes(notes: SynthNote[]): void {
    this.stopAll();
    this.notes = notes;
  }

  private loadInstrument(midiNotes: number[]): void {
    try {
      this.instrument = SplendidGrandPiano(this.ctx, {
        notesToLoad: { notes: midiNotes.length ? midiNotes : [69], fallback: "nearest" },
        volume: 100,
        destination: this.master,
      });
      this.readyPromise = this.instrument.ready.catch(() => undefined);
    } catch {
      this.instrument = null;
      this.readyPromise = Promise.resolve();
    }
  }

  setSource(mono: Float32Array, slices: readonly Slice[], sr: number): void {
    const notes = buildSynthNotes(mono, slices, sr);
    this.setNotes(notes);
    this.loadInstrument([...new Set(notes.map((n) => n.midi))]);
  }

  setMidiNotes(notes: { midi: number; time: number; duration: number; ticks?: number; velocity?: number }[]): void {
    this.stopAll();
    const hasTicks = notes.some((n) => typeof n.ticks === "number");
    const sorted = [...notes].sort((a, b) => {
      if (hasTicks && typeof a.ticks === "number" && typeof b.ticks === "number") {
        if (a.ticks !== b.ticks) return a.ticks - b.ticks;
      } else if (a.time !== b.time) {
        return a.time - b.time;
      }
      return a.midi - b.midi;
    });
    const groups: { time: number; ticks?: number; midis: number[]; velocities: number[]; duration: number }[] = [];
    for (const n of sorted) {
      const last = groups[groups.length - 1];
      const sameTick =
        hasTicks &&
        typeof n.ticks === "number" &&
        typeof last?.ticks === "number" &&
        n.ticks === last.ticks;
      const sameTime = !hasTicks && !!last && Math.abs(n.time - last.time) <= 0.001;
      if (!last || !(sameTick || sameTime)) {
        groups.push({ time: n.time, ticks: n.ticks, midis: [n.midi], velocities: [n.velocity ?? 0.8], duration: n.duration });
      } else {
        if (!last.midis.includes(n.midi)) {
          last.midis.push(n.midi);
          last.velocities.push(n.velocity ?? 0.8);
        }
        last.duration = Math.max(last.duration, n.duration);
      }
    }
    const synthNotes = groups.map((g, i) => {
      const midi = Math.max(...g.midis);
      return {
        index: i,
        kind: (g.duration >= 0.35 ? "long" : "short") as "short" | "long",
        freq: 440 * Math.pow(2, (midi - 69) / 12),
        midi,
        midis: g.midis,
        velocities: g.velocities,
      };
    });
    this.notes = synthNotes;
    this.loadInstrument([...new Set(synthNotes.flatMap((n) => n.midis))]);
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
    const now = this.ctx.currentTime;
    const handles: ReturnType<ReturnType<typeof SplendidGrandPiano>["start"]>[] = [];
    if (this.instrument) {
      note.midis.forEach((m, idx) => {
        const v = Math.round((note.velocities[idx] ?? 0.8) * 127);
        try {
          handles.push(this.instrument!.start({ note: m, velocity: Math.max(1, Math.min(127, v)) }));
        } catch {
          // ignore
        }
      });
    }
    const voice: SynthVoice = {
      vid,
      index,
      kind: note.kind,
      midi: note.midi,
      midis: note.midis,
      owners: new Set([key]),
      handles,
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
    this.voices = this.voices.filter((v) => v !== voice);
  }

  private releaseVoice(voice: SynthVoice, delay: number): void {
    if (voice.done || voice.released || voice.forced) return;
    const now = this.ctx.currentTime;
    const at = now + Math.max(0, delay);
    const minHold = Math.max(0, this.params.min_hold_ms / 1000);
    const elapsed = now - voice.startedAt;
    const stopAt = elapsed >= minHold ? at : voice.startedAt + minHold;
    voice.released = true;
    voice.forced = true;
    for (const h of voice.handles) {
      try {
        h.stop(Math.max(this.ctx.currentTime, stopAt));
      } catch {
        try {
          h.stop();
        } catch {
          // ignore
        }
      }
    }
    const timer = window.setTimeout(() => this.finishVoice(voice), Math.max(0, stopAt - now) * 1000 + 120);
    voice.timers.push(timer);
  }

  private keyUp(key: string): void {
    this.pressed.delete(key);
    this.callbacks.onReleaseKey?.(key);
    const now = this.ctx.currentTime;
    const minHold = Math.max(0, this.params.min_hold_ms / 1000);
    for (const voice of this.voices) {
      if (voice.done || voice.forced || !voice.owners.has(key)) continue;
      voice.owners.delete(key);
      if (voice.owners.size > 0) continue;
      const elapsed = now - voice.startedAt;
      this.releaseVoice(voice, Math.max(0, minHold - elapsed));
    }
  }

  stopAll(): void {
    for (const voice of [...this.voices]) {
      for (const h of voice.handles) {
        try {
          h.stop();
        } catch {
          // ignore
        }
      }
      this.finishVoice(voice);
    }
    if (this.instrument) {
      try {
        this.instrument.stop();
      } catch {
        // ignore
      }
    }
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
