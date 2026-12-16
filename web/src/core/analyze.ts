import type { PrepareParams } from "./config";
import { detectPianoRegion } from "./detect";
import { fft } from "./fft";
import type { Candidate } from "./slicing";

const N_FFT = 2048;
const HOP = 512;
const N_MELS = 128;
const TRIM_TOP_DB = 50;
const NORMAL_PEAK_DB = -1;

export interface DecodedAudio {
  left: Float32Array;
  right: Float32Array;
  sr: number;
}

function hzToMel(hz: number): number {
  const f = 200 / 3;
  return 2595 * Math.log10(1 + hz / 700) * (f / 200);
}

function melToHz(mel: number): number {
  const f = 200 / 3;
  return 700 * (Math.pow(10, mel / (2595 * (f / 200))) - 1);
}

function buildFilters(sr: number, nFft: number): { offset: Int32Array; weights: Float32Array[] } {
  const nBins = nFft / 2 + 1;
  const minMel = hzToMel(0);
  const maxMel = hzToMel(sr / 2);
  const bins = new Float64Array(N_MELS + 2);
  for (let m = 0; m < N_MELS + 2; m++) bins[m] = melToHz(minMel + ((maxMel - minMel) * m) / (N_MELS + 1));
  const enorm = 2 / (bins[N_MELS + 1] - bins[1]);
  const offset = new Int32Array(N_MELS);
  const weights: Float32Array[] = [];
  for (let m = 0; m < N_MELS; m++) {
    const lo = bins[m];
    const center = bins[m + 1];
    const hi = bins[m + 2];
    let first = -1;
    const w: number[] = [];
    for (let i = 0; i < nBins; i++) {
      const f = (i * sr) / nFft;
      let val = 0;
      if (f >= lo && f <= center) val = (f - lo) / Math.max(1e-9, center - lo);
      else if (f > center && f <= hi) val = (hi - f) / Math.max(1e-9, hi - center);
      if (val > 0) {
        if (first < 0) first = i;
        w.push(val * enorm);
      }
    }
    if (first < 0) first = 0;
    offset[m] = first;
    weights.push(Float32Array.from(w));
  }
  return { offset, weights };
}

function onsetEnvelope(mono: Float32Array, sr: number): Float64Array {
  const n = mono.length;
  const window = new Float64Array(N_FFT);
  for (let i = 0; i < N_FFT; i++) window[i] = 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / N_FFT);
  const nBins = N_FFT / 2 + 1;
  const pad = N_FFT / 2;
  const padded = new Float64Array(n + 2 * pad);
  padded.set(mono, pad);
  const nFrames = 1 + Math.floor((n + 2 * pad - N_FFT) / HOP);
  const re = new Float64Array(N_FFT);
  const im = new Float64Array(N_FFT);
  const power = new Float64Array(nFrames * nBins);
  for (let t = 0; t < nFrames; t++) {
    const start = t * HOP;
    for (let i = 0; i < N_FFT; i++) {
      re[i] = padded[start + i] * window[i];
      im[i] = 0;
    }
    fft(re, im);
    const base = t * nBins;
    for (let k = 0; k < nBins; k++) power[base + k] = re[k] * re[k] + im[k] * im[k];
  }

  const { offset, weights } = buildFilters(sr, N_FFT);
  const mel = new Float64Array(N_MELS * nFrames);
  for (let m = 0; m < N_MELS; m++) {
    const w = weights[m];
    const off = offset[m];
    for (let t = 0; t < nFrames; t++) {
      let sum = 0;
      const base = t * nBins + off;
      for (let k = 0; k < w.length; k++) sum += power[base + k] * w[k];
      mel[m * nFrames + t] = 10 * Math.log10(Math.max(1e-10, sum));
    }
  }

  const lag = 2;
  const maxSize = 3;
  const raw = new Float64Array(nFrames);
  for (let t = 0; t < nFrames; t++) {
    if (t < lag) continue;
    let sum = 0;
    for (let m = 0; m < N_MELS; m++) {
      const d = mel[m * nFrames + t] - mel[m * nFrames + t - lag];
      if (d > 0) sum += d;
    }
    raw[t] = sum / N_MELS;
  }
  const env = new Float64Array(nFrames);
  const half = Math.floor(maxSize / 2);
  for (let t = 0; t < nFrames; t++) {
    let best = 0;
    for (let k = t - half; k <= t + half; k++) {
      if (k >= 0 && k < nFrames && raw[k] > best) best = raw[k];
    }
    env[t] = best;
  }
  return env;
}

function peakPick(env: Float64Array, delta: number, preMax: number, postMax: number, preAvg: number, postAvg: number, wait: number): number[] {
  const peaks: number[] = [];
  const n = env.length;
  let lastPeak = -Infinity;
  for (let i = 0; i < n; i++) {
    const v = env[i];
    if (v <= 0) continue;
    let isMax = true;
    let maxSum = 0;
    let maxCount = 0;
    for (let k = i - preMax; k <= i + postMax; k++) {
      if (k < 0 || k >= n) continue;
      if (env[k] > v) {
        isMax = false;
        break;
      }
      if (k >= i - preAvg && k <= i + postAvg) {
        maxSum += env[k];
        maxCount++;
      }
    }
    if (!isMax || maxCount === 0) continue;
    if (v <= maxSum / maxCount + delta) continue;
    if (i < lastPeak + wait) continue;
    peaks.push(i);
    lastPeak = i;
  }
  return peaks;
}

function backtrack(peaks: number[], env: Float64Array): number[] {
  return peaks.map((peak) => {
    let i = peak;
    while (i > 0 && env[i - 1] <= env[i]) i--;
    return i;
  });
}

function percentile(values: Float64Array, p: number): number {
  const sorted = Array.from(values).sort((a, b) => a - b);
  if (sorted.length === 0) return 0;
  const idx = (p / 100) * (sorted.length - 1);
  const lo = Math.floor(idx);
  const hi = Math.ceil(idx);
  if (lo === hi) return sorted[lo];
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (idx - lo);
}

/** Onset candidates (procedure A, onset envelope -> candidates). */
export function detectOnsets(mono: Float32Array, sr: number, params: PrepareParams): Candidate[] {
  if (mono.length === 0) return [];
  const env = onsetEnvelope(mono, sr);
  let maxEnv = 0;
  for (let i = 0; i < env.length; i++) if (env[i] > maxEnv) maxEnv = env[i];
  if (env.length === 0 || maxEnv <= 0) return [];
  const peaks = peakPick(env, params.cand_delta, 3, 3, 3, 3, 2);
  if (peaks.length === 0) return [];
  const p99 = percentile(env, 99);
  if (p99 <= 0) return [];
  const backs = backtrack(peaks, env);
  const preroll = params.preroll_ms / 1000;
  const merged = new Map<number, number>();
  for (let k = 0; k < peaks.length; k++) {
    const strength = Math.min(1, env[peaks[k]] / p99);
    let tSec = (backs[k] * HOP) / sr - preroll;
    if (tSec < 0) tSec = 0;
    let sample = Math.round(tSec * sr);
    sample = Math.min(sample, mono.length - 1);
    const prev = merged.get(sample);
    if (prev === undefined || strength > prev) merged.set(sample, strength);
  }
  return Array.from(merged.keys())
    .sort((a, b) => a - b)
    .map((t) => ({ t, strength: merged.get(t)!, active: false, manual: false }));
}

function trimSilence(left: Float32Array, right: Float32Array): { start: number; end: number } {
  const n = left.length;
  const frameLength = 2048;
  const hop = 512;
  const mono = new Float32Array(n);
  for (let i = 0; i < n; i++) mono[i] = (left[i] + right[i]) * 0.5;
  const nFrames = 1 + Math.floor(Math.max(0, n - frameLength) / hop);
  if (nFrames <= 1) return { start: 0, end: n };
  const rms = new Float64Array(nFrames);
  let maxRms = 0;
  for (let t = 0; t < nFrames; t++) {
    let sum = 0;
    const base = t * hop;
    for (let i = 0; i < frameLength; i++) sum += mono[base + i] * mono[base + i];
    rms[t] = Math.sqrt(sum / frameLength);
    if (rms[t] > maxRms) maxRms = rms[t];
  }
  const refDb = 20 * Math.log10(maxRms + 1e-12) - TRIM_TOP_DB;
  let first = -1;
  let last = -1;
  for (let t = 0; t < nFrames; t++) {
    if (20 * Math.log10(rms[t] + 1e-12) > refDb + 1e-12) {
      if (first < 0) first = t;
      last = t;
    }
  }
  if (first < 0) return { start: 0, end: n };
  const start = Math.min(n, first * hop);
  const end = Math.min(n, (last + 1) * hop);
  return { start, end: Math.max(start, end) };
}

/** Trim silence and non-piano intro/outro, reject non-piano audio, normalize, detect onsets. */
export function analyzeStereo(
  left: Float32Array,
  right: Float32Array,
  sr: number,
  params: PrepareParams
): { candidates: Candidate[]; left: Float32Array; right: Float32Array } {
  if (left.length === 0) throw new Error("audio kosong");
  let any = false;
  for (let i = 0; i < left.length; i++) {
    if (Math.abs(left[i]) > 0 || Math.abs(right[i]) > 0) {
      any = true;
      break;
    }
  }
  if (!any) throw new Error("audio hening; tidak ada nada untuk dianalisis");

  const { start, end } = trimSilence(left, right);
  if (end <= start) throw new Error("audio hening; tidak ada nada untuk dianalisis");

  const trimmedMono = new Float32Array(end - start);
  for (let i = 0; i < trimmedMono.length; i++) trimmedMono[i] = (left[start + i] + right[start + i]) * 0.5;
  const region = detectPianoRegion(trimmedMono, sr);
  if (!region.ok) {
    throw new Error("audio ini sepertinya bukan piano; analisis dibatalkan");
  }
  const from = start + region.start;
  const to = start + region.end;
  const n = to - from;
  const outL = new Float32Array(n);
  const outR = new Float32Array(n);
  let peak = 0;
  for (let i = 0; i < n; i++) {
    const l = left[from + i];
    const r = right[from + i];
    outL[i] = l;
    outR[i] = r;
    const a = Math.max(Math.abs(l), Math.abs(r));
    if (a > peak) peak = a;
  }
  if (peak <= 0) throw new Error("audio hening; tidak ada nada untuk dianalisis");
  const gain = Math.pow(10, NORMAL_PEAK_DB / 20) / peak;
  const mono = new Float32Array(n);
  for (let i = 0; i < n; i++) {
    outL[i] *= gain;
    outR[i] *= gain;
    mono[i] = (outL[i] + outR[i]) * 0.5;
  }
  const candidates = detectOnsets(mono, sr, params);
  return { candidates, left: outL, right: outR };
}

/** Decode any browser-supported audio file, resampling to `sr` stereo. */
export async function decodeToStereo(file: Blob, sr: number): Promise<DecodedAudio> {
  const ctx = new AudioContext();
  let buffer: AudioBuffer;
  try {
    const raw = await file.arrayBuffer();
    buffer = await ctx.decodeAudioData(raw);
  } catch {
    throw new Error("berkas audio tidak bisa dibaca");
  } finally {
    void ctx.close();
  }
  if (buffer.sampleRate !== sr) {
    const length = Math.ceil(buffer.duration * sr);
    const off = new OfflineAudioContext(2, length, sr);
    const source = off.createBufferSource();
    source.buffer = buffer;
    source.connect(off.destination);
    source.start(0);
    buffer = await off.startRendering();
  }
  let left: Float32Array;
  let right: Float32Array;
  if (buffer.numberOfChannels >= 2) {
    left = buffer.getChannelData(0).slice();
    right = buffer.getChannelData(1).slice();
  } else {
    left = buffer.getChannelData(0).slice();
    right = left.slice();
  }
  return { left, right, sr };
}

export function mergeToMono(left: Float32Array, right: Float32Array): Float32Array {
  const n = Math.min(left.length, right.length);
  const mono = new Float32Array(n);
  for (let i = 0; i < n; i++) mono[i] = (left[i] + right[i]) * 0.5;
  return mono;
}
