import { fft } from "./fft";

const FRAME = 16384;

export interface PianoRegion {
  start: number;
  end: number;
  ratio: number;
  ok: boolean;
  trimmed: boolean;
}

function frameScore(power: Float64Array, sr: number, nBins: number): number {
  const binHz = sr / (2 * nBins - 1);
  const lo = Math.max(1, Math.floor(60 / binHz));
  const hi = Math.min(nBins - 1, Math.ceil(4200 / binHz));
  let total = 0;
  let rangeEnergy = 0;
  for (let k = 1; k < nBins; k++) {
    const p = power[k];
    total += p;
    if (k >= lo && k <= hi) rangeEnergy += p;
  }
  if (total <= 0) return 0;
  const rangeRatio = Math.min(1, rangeEnergy / total);

  const fLo = Math.max(1, Math.floor(100 / binHz));
  const fHi = Math.min(nBins - 1, Math.ceil(3500 / binHz));
  let logSum = 0;
  let linSum = 0;
  let count = 0;
  for (let k = fLo; k <= fHi; k++) {
    const p = power[k] + 1e-12;
    logSum += Math.log(p);
    linSum += p;
    count++;
  }
  const flatness = count > 0 ? Math.exp(logSum / count) / (linSum / count) : 1;

  let maxPower = 0;
  for (let k = lo; k <= hi; k++) if (power[k] > maxPower) maxPower = power[k];
  const avg = rangeEnergy / Math.max(1, hi - lo + 1);
  const crest = avg > 0 ? maxPower / avg : 0;

  const tonal = Math.max(0, Math.min(1, (0.35 - flatness) / 0.28));
  const crestScore = Math.max(0, Math.min(1, (Math.log10(crest + 1) - 0.7) / 1.6));
  return 0.6 * tonal + 0.25 * rangeRatio + 0.15 * crestScore;
}

/**
 * Heuristic check: find the leading and trailing non-piano region (intro, speech,
 * noise) and reject audio that mostly does not look like piano.
 */
export function detectPianoRegion(mono: Float32Array, sr: number, minRatio = 0.4): PianoRegion {
  const n = mono.length;
  if (n === 0) return { start: 0, end: 0, ratio: 0, ok: false, trimmed: false };
  const hop = Math.floor(FRAME / 2);
  const nBins = FRAME / 2 + 1;
  const window = new Float64Array(FRAME);
  for (let i = 0; i < FRAME; i++) window[i] = 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / FRAME);
  const re = new Float64Array(FRAME);
  const im = new Float64Array(FRAME);
  const power = new Float64Array(nBins);

  let globalRms = 0;
  for (let i = 0; i < n; i += 4) globalRms += mono[i] * mono[i];
  globalRms = Math.sqrt(globalRms / Math.max(1, Math.ceil(n / 4)));
  if (globalRms <= 0) return { start: 0, end: n, ratio: 0, ok: false, trimmed: false };
  const silenceGate = globalRms * Math.pow(10, -30 / 20);

  const starts: number[] = [];
  const ends: number[] = [];
  const scores: number[] = [];
  for (let pos = 0; pos + FRAME <= n || (pos === 0 && n < FRAME); pos += hop) {
    const len = Math.min(FRAME, n - pos);
    let sum = 0;
    for (let i = 0; i < FRAME; i++) {
      const v = i < len ? mono[pos + i] : 0;
      sum += v * v;
      re[i] = v * window[i];
      im[i] = 0;
    }
    const rms = Math.sqrt(sum / FRAME);
    if (rms < silenceGate) {
      starts.push(pos);
      ends.push(Math.min(n, pos + FRAME));
      scores.push(0);
      if (pos + FRAME > n) break;
      continue;
    }
    fft(re, im);
    for (let k = 0; k < nBins; k++) power[k] = re[k] * re[k] + im[k] * im[k];
    starts.push(pos);
    ends.push(Math.min(n, pos + FRAME));
    scores.push(frameScore(power, sr, nBins));
    if (pos + FRAME > n) break;
  }
  if (scores.length === 0) return { start: 0, end: n, ratio: 0, ok: false, trimmed: false };

  const nonSilent: number[] = [];
  for (let i = 0; i < scores.length; i++) if (scores[i] > 0) nonSilent.push(i);
  if (nonSilent.length === 0) return { start: 0, end: n, ratio: 0, ok: false, trimmed: false };

  const PIANO_THRESHOLD = 0.5;
  let activeCount = 0;
  let firstActive = -1;
  let lastActive = -1;
  for (const i of nonSilent) {
    if (scores[i] >= PIANO_THRESHOLD) {
      activeCount++;
      if (firstActive < 0) firstActive = i;
      lastActive = i;
    }
  }
  if (firstActive < 0) return { start: 0, end: n, ratio: 0, ok: false, trimmed: false };
  const ratio = activeCount / nonSilent.length;
  const ok = ratio >= minRatio;
  const start = starts[firstActive];
  const end = ends[lastActive];
  const trimmed = start > 0 || end < n;
  return { start, end: Math.max(start + 1, end), ratio, ok, trimmed };
}
