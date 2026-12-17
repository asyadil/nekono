import type { SliceParams } from "./config";
import type { Candidate, Slice } from "./slicing";

export const SONG_VERSION = 3;

export interface MidiNote {
  midi: number;
  time: number;
  duration: number;
  ticks?: number;
  velocity?: number;
}

export interface Song {
  version: 3;
  sr: number;
  meta: {
    source: string;
    created: string;
    params: SliceParams;
  };
  candidates: Candidate[];
  slices: Slice[];
  midiNotes?: MidiNote[];
}

export interface SongSummary {
  id: string;
  name: string;
  created: string;
  sliceCount: number;
  duration: number;
}

function isInt(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value);
}

export function validateSong(data: unknown): Song {
  if (!data || typeof data !== "object") throw new Error("song.json rusak: isi harus objek JSON");
  const song = data as Partial<Song>;
  if (song.version !== SONG_VERSION) throw new Error(`song.json rusak: versi tidak dikenal (${String(song.version)})`);
  if (!isInt(song.sr) || song.sr <= 0) throw new Error("song.json rusak: sr tidak valid");
  if (!song.meta || typeof song.meta !== "object" || !song.meta.params) throw new Error("song.json rusak: meta.params tidak ada");
  if (!Array.isArray(song.candidates)) throw new Error("song.json rusak: candidates harus daftar");
  if (!Array.isArray(song.slices)) throw new Error("song.json rusak: slices harus daftar");
  let lastT: number | null = null;
  song.candidates.forEach((cand, n) => {
    if (!cand || typeof cand !== "object") throw new Error(`song.json rusak: kandidat ${n} tidak valid`);
    if (!isInt(cand.t) || cand.t < 0) throw new Error(`song.json rusak: kandidat ${n}: t tidak valid`);
    if (typeof cand.strength !== "number") throw new Error(`song.json rusak: kandidat ${n}: strength tidak valid`);
    if (typeof cand.active !== "boolean" || typeof cand.manual !== "boolean") throw new Error(`song.json rusak: kandidat ${n}: flag tidak valid`);
    if (lastT !== null) {
      if (cand.t === lastT) throw new Error(`song.json rusak: t kandidat ganda (${cand.t})`);
      if (cand.t < lastT) throw new Error("song.json rusak: kandidat tidak urut naik");
    }
    lastT = cand.t;
  });
  song.slices.forEach((sl, n) => {
    if (!sl || typeof sl !== "object") throw new Error(`song.json rusak: slice ${n} tidak valid`);
    if (sl.i !== n) throw new Error(`song.json rusak: slice ${n}: i tidak valid`);
    for (const key of ["start", "end", "eff_end"] as const) {
      if (!isInt(sl[key])) throw new Error(`song.json rusak: slice ${n}: ${key} tidak valid`);
    }
    if (sl.kind !== "short" && sl.kind !== "long") throw new Error(`song.json rusak: slice ${n}: kind tidak valid`);
    if (sl.end <= sl.start || !(sl.start < sl.eff_end && sl.eff_end <= sl.end)) throw new Error(`song.json rusak: slice ${n}: rentang tidak valid`);
    if (n > 0 && song.slices![n - 1].end !== sl.start) throw new Error(`song.json rusak: slice ${n}: tidak bersambung`);
  });
  return song as Song;
}
