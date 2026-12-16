import type { Song, SongSummary } from "./songfile";
import { validateSong } from "./songfile";

export interface SongRecord {
  id: string;
  name: string;
  created: string;
  song: Song;
  left: Float32Array;
  right: Float32Array;
  backup?: Song;
}

const DB_NAME = "nekono";
const DB_VERSION = 1;
const STORE = "songs";

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, DB_VERSION);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(STORE)) db.createObjectStore(STORE, { keyPath: "id" });
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error ?? new Error("gagal membuka penyimpanan"));
  });
}

async function withStore<T>(mode: IDBTransactionMode, fn: (store: IDBObjectStore) => IDBRequest): Promise<T> {
  const db = await openDb();
  return new Promise<T>((resolve, reject) => {
    const tx = db.transaction(STORE, mode);
    const request = fn(tx.objectStore(STORE));
    request.onsuccess = () => resolve(request.result as T);
    request.onerror = () => reject(request.error ?? new Error("penyimpanan gagal"));
    tx.oncomplete = () => db.close();
    tx.onerror = () => reject(tx.error ?? new Error("penyimpanan gagal"));
  });
}

export async function listSongs(): Promise<SongSummary[]> {
  const records = await withStore<SongRecord[]>("readonly", (store) => store.getAll());
  return records
    .map((r) => ({
      id: r.id,
      name: r.name,
      created: r.created,
      sliceCount: r.song.slices.length,
      duration: (r.left.length || 0) / r.song.sr,
    }))
    .sort((a, b) => (a.created < b.created ? 1 : -1));
}

export async function getSong(id: string): Promise<SongRecord> {
  const record = await withStore<SongRecord | undefined>("readonly", (store) => store.get(id));
  if (!record) throw new Error("lagu tidak ditemukan");
  record.song = validateSong(record.song);
  return record;
}

export async function putSong(record: SongRecord): Promise<void> {
  await withStore<IDBValidKey>("readwrite", (store) => store.put(record));
}

export async function deleteSong(id: string): Promise<void> {
  await withStore<undefined>("readwrite", (store) => store.delete(id));
}

export async function updateSong(
  id: string,
  name: string,
  song: Song,
  options: { backup?: boolean } = {}
): Promise<SongRecord> {
  const record = await getSong(id);
  if (options.backup) record.backup = record.song;
  record.name = name;
  record.song = validateSong(song);
  record.created = new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
  await putSong(record);
  return record;
}

export function makeId(): string {
  const bytes = new Uint8Array(6);
  crypto.getRandomValues(bytes);
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}
