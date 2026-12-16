import type { PlayParams } from "./config";

interface Voice {
  vid: number;
  sliceIndex: number;
  kind: "short" | "long";
  owners: Set<string>;
  source: AudioBufferSourceNode;
  gain: GainNode;
  startedAt: number;
  duration: number;
  released: boolean;
  forced: boolean;
  done: boolean;
  seq: number;
  stopTimer: number;
}

export interface EngineCallbacks {
  onStart?: (sliceIndex: number, keyLabel: string, kind: "short" | "long") => void;
  onReleaseKey?: (keyLabel: string) => void;
}

/** WebAudio voice engine with fade-in, tail fade, crossfade on cut, and long-slice release. */
export class PlayEngine {
  private ctx: AudioContext;
  private master: GainNode;
  private params: PlayParams;
  private buffers: AudioBuffer[] = [];
  private voices: Voice[] = [];
  private nextSeq = 0;
  pointer = 0;
  enabled = true;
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

  setBuffers(buffers: AudioBuffer[]): void {
    this.buffers = buffers;
  }

  setParams(params: PlayParams): void {
    this.params = { ...params };
    this.master.gain.value = params.master_gain;
  }

  get sliceCount(): number {
    return this.buffers.length;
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
        this.callbacks.onStart?.(voice.sliceIndex, key, voice.kind);
      }
      return;
    }
    if (this.pointer >= this.buffers.length) {
      if (this.params.loop) this.pointer = 0;
      else return;
    }
    const sliceIndex = this.pointer;
    this.pointer++;
    this.lastTrigger = now;
    this.currentVid++;
    this.startVoice(this.currentVid, sliceIndex, key);
  }

  private startVoice(vid: number, sliceIndex: number, key: string): void {
    const buffer = this.buffers[sliceIndex];
    if (!buffer) return;
    this.applyPolicy();
    this.enforceVoiceLimit();
    const now = this.ctx.currentTime;
    const source = this.ctx.createBufferSource();
    source.buffer = buffer;
    const gain = this.ctx.createGain();
    source.connect(gain);
    gain.connect(this.master);
    const duration = buffer.duration;
    const fadeIn = Math.min(duration, this.params.fade_in_ms / 1000);
    const tailFade = Math.min(Math.max(0, duration - fadeIn), this.params.tail_fade_ms / 1000);
    gain.gain.setValueAtTime(0, now);
    if (fadeIn > 0) gain.gain.linearRampToValueAtTime(1, now + fadeIn);
    else gain.gain.setValueAtTime(1, now);
    if (tailFade > 0) {
      const startTail = now + duration - tailFade;
      gain.gain.setValueAtTime(1, startTail);
      gain.gain.linearRampToValueAtTime(0, now + duration);
    }
    source.start(now);
    const seq = ++this.nextSeq;
    const kind: "short" | "long" = buffer.duration >= 0.35 ? "long" : "short";
    const stopTimer = window.setTimeout(() => {
      this.finishVoice(voice);
    }, Math.ceil(duration * 1000) + 60);
    const voice: Voice = {
      vid,
      sliceIndex,
      kind,
      owners: new Set([key]),
      source,
      gain,
      startedAt: now,
      duration,
      released: false,
      forced: false,
      done: false,
      seq,
      stopTimer,
    };
    this.voices.push(voice);
    this.callbacks.onStart?.(sliceIndex, key, kind);
  }

  private finishVoice(voice: Voice): void {
    if (voice.done) return;
    voice.done = true;
    clearTimeout(voice.stopTimer);
    try {
      voice.source.stop();
    } catch {
      // already stopped
    }
    voice.gain.disconnect();
    voice.source.disconnect();
    this.voices = this.voices.filter((v) => v !== voice);
  }

  private fadeOut(voice: Voice, seconds: number): void {
    const now = this.ctx.currentTime;
    const param = voice.gain.gain;
    const doneAt = now + Math.max(0, seconds);
    try {
      param.cancelAndHoldAtTime(now);
    } catch {
      param.cancelScheduledValues(now);
    }
    if (seconds <= 0) param.setValueAtTime(0, now);
    else param.linearRampToValueAtTime(0, doneAt);
    voice.forced = true;
    window.setTimeout(() => this.finishVoice(voice), Math.max(0, seconds) * 1000 + 40);
  }

  private applyPolicy(): void {
    for (const voice of this.voices) {
      if (voice.done) continue;
      if (this.params.policy === "layer" && voice.kind === "long" && voice.owners.size > 0 && !voice.forced) continue;
      if (!voice.forced) this.fadeOut(voice, Math.min(this.params.xfade_ms / 1000, Math.max(0, voice.duration - (this.ctx.currentTime - voice.startedAt))));
    }
  }

  private enforceVoiceLimit(): void {
    const sustained = this.voices.filter((v) => !v.done && !v.forced && !v.released);
    if (sustained.length < this.params.max_voices) return;
    sustained.sort((a, b) => a.seq - b.seq);
    const removeCount = sustained.length - this.params.max_voices + 1;
    for (const voice of sustained.slice(0, removeCount)) this.fadeOut(voice, this.params.xfade_ms / 1000);
  }

  private keyUp(key: string): void {
    this.pressed.delete(key);
    this.callbacks.onReleaseKey?.(key);
    for (const voice of this.voices) {
      if (voice.done || voice.forced) continue;
      if (!voice.owners.has(key)) continue;
      voice.owners.delete(key);
      if (voice.kind === "long" && voice.owners.size === 0 && !voice.released) {
        voice.released = true;
        const now = this.ctx.currentTime;
        const elapsed = now - voice.startedAt;
        const minHold = this.params.min_hold_ms / 1000;
        const release = this.params.release_ms / 1000;
        const releaseAt = voice.startedAt + Math.max(elapsed, Math.min(minHold, voice.duration));
        const param = voice.gain.gain;
        try {
          param.cancelScheduledValues(releaseAt);
          param.setValueAtTime(1, releaseAt);
        } catch {
          // ignore scheduling edge cases
        }
        if (release <= 0) param.setValueAtTime(0, releaseAt);
        else param.linearRampToValueAtTime(0, releaseAt + release);
        const stopAt = Math.min(releaseAt + release, voice.startedAt + voice.duration);
        window.setTimeout(() => this.finishVoice(voice), Math.max(0, stopAt - now) * 1000 + 60);
      }
    }
  }

  stopAll(): void {
    for (const voice of [...this.voices]) this.fadeOut(voice, this.params.release_ms / 1000);
  }

  /** Feed one key event. `kind` is "down" or "up". */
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

export function playSlicePreview(ctx: AudioContext, buffers: AudioBuffer[], startIndex = 0, onEnd?: () => void): { stop: () => void } {
  let current = startIndex;
  let stopped = false;
  const gain = ctx.createGain();
  gain.gain.value = 1;
  gain.connect(ctx.destination);
  let source: AudioBufferSourceNode | null = null;
  const next = () => {
    if (stopped || current >= buffers.length) {
      stopped = true;
      gain.disconnect();
      onEnd?.();
      return;
    }
    source = ctx.createBufferSource();
    source.buffer = buffers[current++];
    source.connect(gain);
    source.onended = () => {
      if (!stopped) next();
    };
    source.start();
  };
  next();
  return {
    stop: () => {
      if (stopped) return;
      stopped = true;
      try {
        source?.stop();
      } catch {
        // already stopped
      }
      gain.disconnect();
      onEnd?.();
    },
  };
}
