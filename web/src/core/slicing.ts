import type { PrepareParams } from "./config";

export interface Candidate {
  t: number;
  strength: number;
  active: boolean;
  manual: boolean;
}

export interface Slice {
  i: number;
  start: number;
  end: number;
  eff_end: number;
  kind: "short" | "long";
}

/** S4: effective end of slice [start, end) in samples, using 10 ms RMS frames. */
export function effectiveEnd(mono: Float32Array, start: number, end: number, sr: number, tailDb: number, tailFloorDb: number): number {
  start = Math.trunc(start);
  end = Math.trunc(end);
  if (!(start >= 0 && start < end && end <= mono.length)) throw new Error("rentang slice di luar audio");
  const frame = Math.max(1, Math.round(sr * 0.01));
  const n = end - start;
  const frames = Math.ceil(n / frame);
  const levels = new Float64Array(frames);
  for (let k = 0; k < frames; k++) {
    const from = start + k * frame;
    const to = Math.min(from + frame, end);
    let sum = 0;
    for (let i = from; i < to; i++) sum += mono[i] * mono[i];
    const rms = Math.sqrt(sum / (to - from));
    levels[k] = 20 * Math.log10(rms + 1e-9);
  }
  let peakIndex = 0;
  for (let k = 1; k < frames; k++) if (levels[k] > levels[peakIndex]) peakIndex = k;
  const peakDb = levels[peakIndex];
  const cutoff = Math.max(peakDb - tailDb, tailFloorDb);
  let lastIndex = peakIndex;
  for (let k = 0; k < frames; k++) if (levels[k] >= cutoff) lastIndex = k;
  if (lastIndex < peakIndex) lastIndex = peakIndex;
  return Math.trunc(start + Math.min((lastIndex + 1) * frame, n));
}

/** Procedure S: build slices from candidates and mono audio. */
export function buildSlices(
  inputCandidates: readonly Candidate[],
  mono: Float32Array,
  sr: number,
  params: PrepareParams
): { candidates: Candidate[]; slices: Slice[] } {
  if (!Number.isInteger(sr) || sr <= 0) throw new Error("sr tidak valid");
  const nAudio = mono.length;
  if (nAudio === 0) throw new Error("audio kosong");

  const cands: Candidate[] = inputCandidates
    .map((c) => ({ t: Math.trunc(c.t), strength: Number(c.strength), active: Boolean(c.active), manual: Boolean(c.manual) }))
    .sort((a, b) => a.t - b.t);
  for (let i = 1; i < cands.length; i++) {
    if (cands[i].t === cands[i - 1].t) throw new Error("t kandidat harus unik");
  }

  const minSamples = Math.round((params.min_slice_ms * sr) / 1000);

  // S1: automatic activity from strength. Manual candidates stay untouched.
  for (const cand of cands) {
    if (!cand.manual) cand.active = cand.strength >= params.threshold;
  }

  // S2: minimum distance between adjacent active candidates.
  let pos = 0;
  for (;;) {
    const active: number[] = [];
    for (let i = 0; i < cands.length; i++) if (cands[i].active) active.push(i);
    if (pos >= active.length - 1) break;
    const left = active[pos];
    const right = active[pos + 1];
    if (cands[right].t - cands[left].t >= minSamples) {
      pos++;
      continue;
    }
    const lman = cands[left].manual;
    const rman = cands[right].manual;
    if (lman && rman) {
      pos++;
      continue;
    }
    if (lman) cands[right].active = false;
    else if (rman) cands[left].active = false;
    else {
      const loser = cands[left].strength >= cands[right].strength ? right : left;
      cands[loser].active = false;
    }
    pos = Math.max(pos - 1, 0);
  }

  // S3: active candidates become slice boundaries.
  const active: number[] = [];
  for (let i = 0; i < cands.length; i++) if (cands[i].active) active.push(i);
  if (active.length === 0) throw new Error("tidak ada batas aktif; turunkan threshold");
  for (const idx of active) {
    if (!(cands[idx].t >= 0 && cands[idx].t < nAudio)) throw new Error("kandidat aktif di luar audio");
  }

  const slices: Slice[] = [];
  for (let k = 0; k < active.length; k++) {
    const start = cands[active[k]].t;
    const end = k + 1 < active.length ? cands[active[k + 1]].t : nAudio;
    const eff = effectiveEnd(mono, start, end, sr, params.tail_db, params.tail_floor_db);
    slices.push({ i: k, start, end, eff_end: eff, kind: "short" });
  }

  // S5: classify short/long with a song-relative threshold.
  const lengths = slices.map((s) => s.eff_end - s.start).sort((a, b) => a - b);
  const mid = Math.floor(lengths.length / 2);
  const median = lengths.length % 2 === 1 ? lengths[mid] : (lengths[mid - 1] + lengths[mid]) / 2;
  const longThreshold = Math.max((params.long_ms * sr) / 1000, params.long_k * median);
  for (const sl of slices) sl.kind = sl.eff_end - sl.start >= longThreshold ? "long" : "short";

  return { candidates: cands, slices };
}
