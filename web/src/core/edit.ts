import { SLICE_PARAMS, pickSliceParams, type PrepareParams } from "./config";
import { buildSlices, type Candidate, type Slice } from "./slicing";
import type { Song } from "./songfile";

export type EditCommand =
  | { type: "merge"; i: number }
  | { type: "split"; i: number; t: number }
  | { type: "nudge"; i: number; ms: number }
  | { type: "threshold"; value: number };

function findCandidate(candidates: Candidate[], t: number): Candidate | undefined {
  return candidates.find((c) => c.t === t);
}

function sliceParamsFromSong(song: Song): PrepareParams {
  const stored = song.meta.params;
  return {
    sr: song.sr,
    cand_delta: 0.03,
    preroll_ms: 10,
    threshold: stored.threshold,
    min_slice_ms: stored.min_slice_ms,
    tail_db: stored.tail_db,
    tail_floor_db: stored.tail_floor_db,
    long_ms: stored.long_ms,
    long_k: stored.long_k,
  };
}

/** Apply one edit command and return the new song. Does not modify the input. */
export function applyEdit(song: Song, mono: Float32Array, command: EditCommand): { song: Song; message: string } {
  const params = sliceParamsFromSong(song);
  if (command.type === "threshold") {
    if (!Number.isFinite(command.value)) throw new Error("threshold harus angka");
    params.threshold = command.value;
  }
  const sr = song.sr;
  const base = buildSlices(song.candidates, mono, sr, params);
  let candidates: Candidate[] = base.candidates.map((c) => ({ ...c }));
  const slices: Slice[] = base.slices.map((s) => ({ ...s }));
  const minSamples = Math.round((params.min_slice_ms * sr) / 1000);
  const minSeconds = params.min_slice_ms / 1000;
  let message = "";

  if (command.type === "merge") {
    const i = command.i;
    if (i < 0 || i + 1 >= slices.length) throw new Error(`slice i+1 tidak ada untuk merge: i=${i}, jumlah slice=${slices.length}`);
    const boundaryT = slices[i + 1].start;
    const cand = findCandidate(candidates, boundaryT);
    if (!cand) throw new Error(`kandidat batas slice ${i + 1} tidak ditemukan`);
    cand.active = false;
    cand.manual = true;
    message = `Slice ${i} dan ${i + 1} digabung; batas ${(boundaryT / sr).toFixed(3)} s dinonaktifkan (manual).`;
  } else if (command.type === "split") {
    const i = command.i;
    if (i < 0 || i >= slices.length) throw new Error(`indeks slice di luar jangkauan untuk split: ${i}`);
    if (!Number.isFinite(command.t)) throw new Error("waktu split harus angka");
    const sl = slices[i];
    const tSample = Math.round(command.t * sr);
    const lo = sl.start + minSamples;
    const hi = sl.end - minSamples;
    if (tSample < lo || tSample > hi) {
      throw new Error(`posisi split harus di dalam slice ${i} dan >= ${params.min_slice_ms} ms dari kedua tepinya`);
    }
    const existing = findCandidate(candidates, tSample);
    if (existing) {
      existing.strength = 1;
      existing.active = true;
      existing.manual = true;
    } else {
      candidates.push({ t: tSample, strength: 1, active: true, manual: true });
      candidates.sort((a, b) => a.t - b.t);
    }
    message = `Slice ${i} dipisah di ${(tSample / sr).toFixed(3)} s (manual).`;
  } else if (command.type === "nudge") {
    const i = command.i;
    if (i < 0 || i >= slices.length) throw new Error(`indeks slice di luar jangkauan untuk nudge: ${i}`);
    if (!Number.isFinite(command.ms)) throw new Error("geseran nudge harus angka");
    const oldT = slices[i].start;
    const cand = findCandidate(candidates, oldT);
    if (!cand) throw new Error(`kandidat batas slice ${i} tidak ditemukan`);
    const nAudio = mono.length;
    const newT = oldT + Math.round((command.ms * sr) / 1000);
    if (newT < 0 || newT >= nAudio) throw new Error("hasil nudge berada di luar audio");
    for (const other of candidates) {
      if (other === cand || !other.active) continue;
      if (Math.abs(newT - other.t) < minSamples) {
        throw new Error(`nudge terlalu dekat dengan kandidat aktif lain; jarak minimum ${minSeconds} s`);
      }
    }
    candidates = candidates.filter((c) => c === cand || c.t !== newT);
    cand.t = newT;
    cand.manual = true;
    cand.active = true;
    candidates.sort((a, b) => a.t - b.t);
    message = `Batas slice ${i} digeser ${command.ms > 0 ? "+" : ""}${command.ms} ms ke ${(newT / sr).toFixed(3)} s (manual).`;
  }

  const finalState = buildSlices(candidates, mono, sr, params);
  const newSong: Song = {
    ...song,
    meta: { ...song.meta, params: pickSliceParams(params) },
    candidates: finalState.candidates,
    slices: finalState.slices,
  };
  return { song: newSong, message };
}

export function sliceParamsOf(song: Song): Record<(typeof SLICE_PARAMS)[number], number> {
  const out = {} as Record<(typeof SLICE_PARAMS)[number], number>;
  for (const key of SLICE_PARAMS) out[key] = song.meta.params[key];
  return out;
}
