import "./style.css";
import { analyzeStereo, decodeToStereo, mergeToMono } from "./core/analyze";
import { DEFAULTS_PLAY, DEFAULTS_PREPARE, loadSettings, pickSliceParams, type PrepareParams } from "./core/config";
import { makeDemoAudio } from "./core/demo";
import { applyEdit, type EditCommand } from "./core/edit";
import { PlayEngine, playSlicePreview } from "./core/engine";
import { SynthEngine } from "./core/synth";
import { buildSlices } from "./core/slicing";
import { parseMidiBlob } from "./core/midi";
import type { Song } from "./core/songfile";
import { deleteSong, getSong, listSongs, makeId, putSong, updateSong, type SongRecord } from "./core/storage";
import { downloadBlob, encodeWav } from "./core/wav";
import { fetchYouTubeAudio } from "./core/youtube";

const app = document.querySelector<HTMLDivElement>("#app")!;
const settings = loadSettings();

let view: "library" | "editor" = "library";
let currentRecord: SongRecord | null = null;
let currentMono: Float32Array | null = null;
let selectedSlice = 0;
let previewHandle: { stop: () => void } | null = null;
let previewPlaying = false;
let audioCtx: AudioContext | null = null;
let playCleanup: (() => void) | null = null;

function getAudioCtx(): AudioContext {
  if (!audioCtx) {
    const Ctor = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    audioCtx = new Ctor();
  }
  if (audioCtx.state === "suspended") void audioCtx.resume();
  return audioCtx;
}

function esc(text: string): string {
  return text.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]!);
}

function fmtTime(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}:${s.toString().padStart(2, "0")}`;
}

function fmtDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("id-ID", { day: "numeric", month: "short", year: "numeric" });
}

function sanitizeName(name: string): string {
  const stem = name.replace(/\.[^.]+$/, "");
  const cleaned = stem.replace(/[^\p{L}\p{N}._-]+/gu, "-").replace(/^[._-]+|[._-]+$/g, "");
  return cleaned || "song";
}

let toastTimer = 0;
function toast(text: string): void {
  let node = document.querySelector<HTMLDivElement>(".toast");
  if (!node) {
    node = document.createElement("div");
    node.className = "toast";
    document.body.appendChild(node);
  }
  node.textContent = text;
  node.classList.add("show");
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => node?.classList.remove("show"), 2600);
}

function topbar(): string {
  return `
    <header class="topbar">
      <div class="brand">
        <span class="brand-cookie">n</span>
        <span>nekono<small>Neko Piano</small></span>
      </div>
      <div class="topbar-actions">
        <span class="chip" title="Semua audio diproses di perangkat Anda">100% lokal di browser</span>
      </div>
    </header>`;
}

// ---------------------------------------------------------------------------
// Library
// ---------------------------------------------------------------------------

async function renderLibrary(): Promise<void> {
  view = "library";
  currentRecord = null;
  currentMono = null;
  const songs = await listSongs();
  app.innerHTML = `
    ${topbar()}
    <main class="content">
      <div class="view-head">
        <div>
          <h1>Pustaka lagu</h1>
          <p>Unggah rekaman piano solo atau tempel link YouTube, potong menjadi slice, lalu setiap tombol keyboard memutar slice berikutnya.</p>
        </div>
      </div>

      <section class="dropzone" id="dropzone">
        <h2>Tambahkan lagu</h2>
        <p>Tarik berkas audio ke sini, atau pilih dari perangkat. Format yang didukung browser: MP3, WAV, OGG, FLAC, M4A.</p>
        <div class="dropzone-actions">
          <button class="btn btn-primary" id="pick-file">Pilih berkas audio</button>
          <button class="btn" id="pick-midi">Impor MIDI (akord)</button>
          <button class="btn" id="pick-midi-melody">Impor MIDI (melodi saja)</button>
          <button class="btn" id="demo-song">Coba lagu contoh</button>
        </div>
        <input type="file" id="file-input" accept="audio/*,.mp3,.wav,.ogg,.flac,.m4a,.aac" class="hidden" />
        <input type="file" id="midi-input" accept=".mid,.midi,audio/midi,audio/x-midi" class="hidden" />
        <input type="file" id="midi-melody-input" accept=".mid,.midi,audio/midi,audio/x-midi" class="hidden" />
      </section>

      <section class="yt-panel">
        <label class="yt-label" for="yt-url">Atau tempel link YouTube</label>
        <div class="yt-row">
          <input id="yt-url" type="url" inputmode="url" autocomplete="off" spellcheck="false" placeholder="https://www.youtube.com/watch?v=..." />
          <button class="btn btn-primary" id="yt-fetch">Ambil dari YouTube</button>
        </div>
        <p class="yt-note">Kalau helper lokal <code>nekono serve</code> berjalan di komputer ini, audio diambil lewat helper itu (bisa memakai akun YouTube yang login di browser). Tanpa helper, audio diambil di browser lewat API internal YouTube + proksi publik cors.dev. Intro/outro non-piano dipotong otomatis dan audio yang bukan piano ditolak. Maksimal 15 menit.</p>
        <p class="yt-status" id="yt-status"></p>
      </section>

      <h2 class="section-title"><span>Lagu Anda</span><span>${songs.length} lagu</span></h2>
      <div id="song-list">
        ${
          songs.length === 0
            ? `<div class="empty">Belum ada lagu. Tambahkan berkas audio atau coba lagu contoh untuk mulai.</div>`
            : `<div class="song-grid">${songs.map(songCard).join("")}</div>`
        }
      </div>
    </main>`;

  const dropzone = document.getElementById("dropzone")!;
  const fileInput = document.getElementById("file-input") as HTMLInputElement;
  document.getElementById("pick-file")!.addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", () => {
    const file = fileInput.files?.[0];
    if (file) openPrepareDialog(file);
    fileInput.value = "";
  });
  const midiInput = document.getElementById("midi-input") as HTMLInputElement;
  document.getElementById("pick-midi")!.addEventListener("click", () => midiInput.click());
  midiInput.addEventListener("change", () => {
    const file = midiInput.files?.[0];
    if (file) void importMidiFile(file, false);
    midiInput.value = "";
  });
  const midiMelodyInput = document.getElementById("midi-melody-input") as HTMLInputElement;
  document.getElementById("pick-midi-melody")!.addEventListener("click", () => midiMelodyInput.click());
  midiMelodyInput.addEventListener("change", () => {
    const file = midiMelodyInput.files?.[0];
    if (file) void importMidiFile(file, true);
    midiMelodyInput.value = "";
  });
  document.getElementById("demo-song")!.addEventListener("click", () => void prepareDemo());
  setupYouTubeInput();
  dropzone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropzone.classList.add("drag");
  });
  dropzone.addEventListener("dragleave", () => dropzone.classList.remove("drag"));
  dropzone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropzone.classList.remove("drag");
    const file = e.dataTransfer?.files?.[0];
    if (file) openPrepareDialog(file);
  });

  document.querySelectorAll<HTMLElement>("[data-action]").forEach((node) => {
    node.addEventListener("click", () => void handleCardAction(node));
  });
}

function songCard(song: { id: string; name: string; created: string; sliceCount: number; duration: number }): string {
  return `
    <article class="song-card">
      <div class="song-card-head">
        <div class="song-mark">${esc(song.name.slice(0, 2).toUpperCase())}</div>
        <div>
          <h3 class="song-name">${esc(song.name)}</h3>
          <p class="song-meta">${song.sliceCount} slice · ${fmtTime(song.duration)} · ${fmtDate(song.created)}</p>
        </div>
      </div>
      <div class="song-card-actions">
        <button class="btn btn-primary btn-sm" data-action="play" data-id="${song.id}">Mainkan</button>
        <button class="btn btn-sm" data-action="edit" data-id="${song.id}">Sunting</button>
        <button class="btn btn-ghost btn-sm icon-btn" data-action="delete" data-id="${song.id}" title="Hapus lagu" aria-label="Hapus lagu">✕</button>
      </div>
    </article>`;
}

async function handleCardAction(node: HTMLElement): Promise<void> {
  const id = node.dataset.id!;
  const action = node.dataset.action;
  try {
    if (action === "play") await openPlay(id);
    else if (action === "edit") await openEditor(id);
    else if (action === "delete") {
      const record = await getSong(id);
      if (!confirm(`Hapus "${record.name}" dari pustaka?`)) return;
      await deleteSong(id);
      toast("Lagu dihapus");
      await renderLibrary();
    }
  } catch (err) {
    toast(err instanceof Error ? err.message : "Terjadi kesalahan");
  }
}

// ---------------------------------------------------------------------------
// Prepare
// ---------------------------------------------------------------------------

function setupYouTubeInput(): void {
  const input = document.getElementById("yt-url") as HTMLInputElement | null;
  const button = document.getElementById("yt-fetch") as HTMLButtonElement | null;
  const status = document.getElementById("yt-status");
  if (!input || !button || !status) return;
  let busy = false;
  const start = async () => {
    const link = input.value.trim();
    if (busy) return;
    if (!link) {
      input.focus();
      status.className = "yt-status err";
      status.textContent = "Tempel link YouTube terlebih dahulu.";
      return;
    }
    busy = true;
    button.disabled = true;
    status.className = "yt-status";
    status.textContent = "Menyiapkan…";
    try {
      const audio = await fetchYouTubeAudio(link, (message, fraction) => {
        status.textContent = fraction === null ? message : `${message} ${Math.round(fraction * 100)}%`;
      });
      status.textContent = `Selesai: ${audio.title}${audio.author ? ` — ${audio.author}` : ""}`;
      const file = new File([audio.blob], audio.fileName, { type: audio.blob.type });
      openPrepareDialog(file, `YouTube: https://www.youtube.com/watch?v=${audio.videoId}`);
    } catch (err) {
      status.className = "yt-status err";
      status.textContent = err instanceof Error ? err.message : "Gagal mengambil audio YouTube";
    } finally {
      busy = false;
      button.disabled = false;
    }
  };
  button.addEventListener("click", () => void start());
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      void start();
    }
  });
}

function openPrepareDialog(file: File, sourceLabel: string = file.name): void {
  const name = sanitizeName(file.name);
  const backdrop = document.createElement("div");
  backdrop.className = "modal-backdrop";
  backdrop.innerHTML = `
    <form class="modal" id="prepare-form">
      <h2>Analisis lagu</h2>
      <p class="sub">${esc(file.name)} · ${(file.size / 1024 / 1024).toFixed(1)} MB</p>
      <div class="field-grid">
        <div class="field">
          <label for="p-name">Nama lagu</label>
          <input id="p-name" value="${esc(name)}" required />
        </div>
        <div class="field">
          <label for="p-threshold">Threshold</label>
          <input id="p-threshold" type="number" step="0.01" min="0" max="1" value="${DEFAULTS_PREPARE.threshold}" />
          <span class="hint">Lebih kecil = lebih banyak slice.</span>
        </div>
        <div class="field">
          <label for="p-start">Mulai (detik, opsional)</label>
          <input id="p-start" type="number" step="0.1" min="0" placeholder="0" />
        </div>
        <div class="field">
          <label for="p-end">Selesai (detik, opsional)</label>
          <input id="p-end" type="number" step="0.1" min="0" placeholder="akhir" />
        </div>
        <div class="field">
          <label for="p-min">Panjang slice minimum (ms)</label>
          <input id="p-min" type="number" step="10" min="10" value="${DEFAULTS_PREPARE.min_slice_ms}" />
        </div>
        <div class="field">
          <label for="p-long">Ambang slice panjang (ms)</label>
          <input id="p-long" type="number" step="10" min="0" value="${DEFAULTS_PREPARE.long_ms}" />
        </div>
      </div>
      <div id="p-status"></div>
      <div class="modal-actions">
        <button type="button" class="btn btn-ghost" id="p-cancel">Batal</button>
        <button type="submit" class="btn btn-primary" id="p-submit">Analisis</button>
      </div>
    </form>`;
  document.body.appendChild(backdrop);

  const close = () => backdrop.remove();
  backdrop.addEventListener("click", (e) => {
    if (e.target === backdrop) close();
  });
  document.getElementById("p-cancel")!.addEventListener("click", close);
  const form = document.getElementById("prepare-form") as HTMLFormElement;
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const submit = document.getElementById("p-submit") as HTMLButtonElement;
    const status = document.getElementById("p-status")!;
    submit.disabled = true;
    status.innerHTML = `<p class="sub" style="margin:14px 0 0">Menganalisis audio…</p><div class="progress"><span></span></div>`;
    try {
      const startVal = (document.getElementById("p-start") as HTMLInputElement).value;
      const endVal = (document.getElementById("p-end") as HTMLInputElement).value;
      const params: PrepareParams = {
        ...DEFAULTS_PREPARE,
        threshold: Number((document.getElementById("p-threshold") as HTMLInputElement).value),
        min_slice_ms: Number((document.getElementById("p-min") as HTMLInputElement).value),
        long_ms: Number((document.getElementById("p-long") as HTMLInputElement).value),
      };
      const nameInput = (document.getElementById("p-name") as HTMLInputElement).value.trim() || "song";
      const id = await prepareFromBlob(file, nameInput, params, startVal === "" ? null : Number(startVal), endVal === "" ? null : Number(endVal), sourceLabel);
      close();
      toast("Lagu selesai dianalisis");
      await openEditor(id);
    } catch (err) {
      status.innerHTML = `<p class="error-text">${esc(err instanceof Error ? err.message : "Gagal menganalisis audio")}</p>`;
      submit.disabled = false;
    }
  });
}

async function prepareFromBlob(
  blob: Blob,
  name: string,
  params: PrepareParams,
  start: number | null,
  end: number | null,
  sourceLabel: string
): Promise<string> {
  const decoded = await decodeToStereo(blob, params.sr);
  let { left, right, sr } = decoded;
  if (start !== null || end !== null) {
    const s = Math.max(0, Math.floor((start ?? 0) * sr));
    const e = Math.min(left.length, Math.ceil((end ?? left.length / sr) * sr));
    if (e <= s) throw new Error("potongan waktu tidak valid");
    left = left.slice(s, e);
    right = right.slice(s, e);
  }
  const analyzed = analyzeStereo(left, right, sr, params);
  const mono = mergeToMono(analyzed.left, analyzed.right);
  const built = buildSlices(analyzed.candidates, mono, sr, params);
  const song: Song = {
    version: 3,
    sr,
    meta: {
      source: sourceLabel,
      created: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
      params: pickSliceParams(params),
    },
    candidates: built.candidates,
    slices: built.slices,
  };
  const id = makeId();
  const now = new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
  await putSong({ id, name, created: now, song, left: analyzed.left, right: analyzed.right });
  return id;
}

async function prepareDemo(): Promise<void> {
  const btn = document.getElementById("demo-song") as HTMLButtonElement | null;
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Menyiapkan lagu contoh…";
  }
  try {
    const params: PrepareParams = { ...DEFAULTS_PREPARE };
    const { left, right } = makeDemoAudio(params.sr);
    const analyzed = analyzeStereo(left, right, params.sr, params);
    const mono = mergeToMono(analyzed.left, analyzed.right);
    const built = buildSlices(analyzed.candidates, mono, params.sr, params);
    const song: Song = {
      version: 3,
      sr: params.sr,
      meta: {
        source: "Neko Demo (disintesis di browser)",
        created: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
        params: pickSliceParams(params),
      },
      candidates: built.candidates,
      slices: built.slices,
    };
    const id = makeId();
    await putSong({
      id,
      name: "Neko Demo",
      created: song.meta.created,
      song,
      left: analyzed.left,
      right: analyzed.right,
    });
    await openEditor(id);
  } catch (err) {
    toast(err instanceof Error ? err.message : "Gagal membuat lagu contoh");
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Coba lagu contoh";
    }
  }
}

async function importMidiFile(file: File, melodyOnly: boolean = false): Promise<void> {
  try {
    const parsed = await parseMidiBlob(file, sanitizeName(file.name));
    let notes = parsed.notes;
    if (melodyOnly) {
      const hasTicks = notes.some((n) => typeof n.ticks === "number");
      const sorted = [...notes].sort((a, b) =>
        hasTicks && typeof a.ticks === "number" && typeof b.ticks === "number"
          ? a.ticks - b.ticks || a.midi - b.midi
          : a.time - b.time || a.midi - b.midi
      );
      const groups: { key: number; notes: typeof notes }[] = [];
      for (const n of sorted) {
        const key = hasTicks && typeof n.ticks === "number" ? n.ticks : Math.round(n.time * 1000);
        const last = groups[groups.length - 1];
        const lastKey = last ? last.key : null;
        if (lastKey === null || key !== lastKey) {
          groups.push({ key, notes: [n] });
        } else {
          last!.notes.push(n);
        }
      }
      notes = groups.map((g) => g.notes.reduce((best, n) => (n.midi > best.midi ? n : best), g.notes[0]));
    }
    if (notes.length === 0) throw new Error("MIDI tidak berisi nada");
    const sr = DEFAULTS_PREPARE.sr;
    const n = Math.max(1, Math.ceil(parsed.duration * sr));
    const left = new Float32Array(n);
    const right = new Float32Array(n);
    const song: Song = {
      version: 3,
      sr,
      meta: {
        source: `MIDI: ${file.name}`,
        created: new Date().toISOString().replace(/\.\d{3}Z$/, "Z"),
        params: pickSliceParams(DEFAULTS_PREPARE),
      },
      candidates: [],
      slices: [],
      midiNotes: notes,
    };
    const id = makeId();
    const now = new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
    await putSong({ id, name: sanitizeName(file.name), created: now, song, left, right });
    toast(`MIDI diimpor: ${notes.length} nada`);
    await openEditor(id);
  } catch (err) {
    toast(err instanceof Error ? err.message : "Gagal mengimpor MIDI");
  }
}

// ---------------------------------------------------------------------------
// Editor
// ---------------------------------------------------------------------------

function stopPreview(): void {
  if (previewHandle) {
    previewHandle.stop();
    previewHandle = null;
  }
  previewPlaying = false;
  const btn = document.getElementById("btn-preview");
  if (btn) btn.textContent = "Putar pratinjau";
}

async function openEditor(id: string): Promise<void> {
  stopPreview();
  const record = await getSong(id);
  currentRecord = record;
  currentMono = mergeToMono(record.left, record.right);
  selectedSlice = 0;
  view = "editor";
  renderEditor();
}

function renderEditor(): void {
  if (!currentRecord) return;
  const record = currentRecord;
  const song = record.song;
  const sr = song.sr;
  const selected = song.slices.length ? song.slices[Math.min(selectedSlice, song.slices.length - 1)] : undefined;
  app.innerHTML = `
    ${topbar()}
    <main class="content">
      <button class="btn btn-ghost btn-sm back-btn" id="back-lib">← Pustaka</button>
      <div class="view-head" style="margin-bottom:18px">
        <div>
          <h1>${esc(record.name)}</h1>
          <p>${song.slices.length} slice · ${fmtTime(record.left.length / sr)} · ${sr} Hz</p>
        </div>
        <div class="editor-bar" style="margin:0">
          ${
            (currentRecord?.song.midiNotes?.length ?? 0) > 0
              ? `<button class="btn btn-primary" id="play-sampler" title="Mainkan nada MIDI dengan piano">Mainkan MIDI</button>`
              : `<button class="btn btn-primary" id="play-now">Mainkan dengan keyboard</button>
                 <button class="btn" id="play-sampler" title="Prototipe: ekor nada alami dan nada bisa ditahan">Coba sampler baru</button>`
          }
        </div>
      </div>

      <div class="wave-wrap">
        <canvas id="wave"></canvas>
        <div class="wave-legend">
          <span><span class="legend-dot" style="background:#ff66aa"></span>batas slice</span>
          <span><span class="legend-dot" style="background:rgba(255,209,102,0.55)"></span>slice panjang</span>
          <span><span class="legend-dot" style="background:rgba(141,123,255,0.6)"></span>bagian yang diputar</span>
          <span>klik grafik untuk memilih slice</span>
        </div>
      </div>

      <p class="status-line" id="edit-status">${
        selected
          ? `Slice terpilih: #${selected.i} · mulai ${(selected.start / sr).toFixed(3)} s · durasi ${((selected.eff_end - selected.start) / sr).toFixed(3)} s · ${selected.kind}`
          : "Tidak ada slice"
      }</p>

      <div class="editor-body">
        <div class="slice-list" id="slice-list">
          ${song.slices
            .map(
              (sl) => `
            <button class="slice-row ${sl.i === selectedSlice ? "selected" : ""}" data-slice="${sl.i}">
              <span class="slice-index">#${sl.i}</span>
              <span class="slice-time">${(sl.start / sr).toFixed(3)} s</span>
              <span class="slice-time">${((sl.eff_end - sl.start) / sr).toFixed(3)} s</span>
              <span class="badge badge-${sl.kind}">${sl.kind}</span>
            </button>`
            )
            .join("")}
        </div>

        <div class="tools">
          <div class="tool-card">
            <h3>Sunting slice terpilih</h3>
            <div class="tool-row">
              <button class="btn btn-sm" id="btn-merge">Gabung dengan berikutnya</button>
              <button class="btn btn-sm" id="btn-preview">Putar pratinjau</button>
            </div>
            <div class="tool-row">
              <input type="number" id="split-time" step="0.01" min="0" placeholder="detik"
                value="${selected ? ((selected.start + selected.end) / 2 / sr).toFixed(3) : ""}" />
              <button class="btn btn-sm" id="btn-split">Pisah di waktu ini</button>
            </div>
            <div class="tool-row">
              <input type="number" id="nudge-ms" step="1" value="10" />
              <button class="btn btn-sm" id="btn-nudge-minus">− Geser awal</button>
              <button class="btn btn-sm" id="btn-nudge-plus">+ Geser awal</button>
            </div>
            <p class="tool-note">Gabung dan pisah bersifat manual, jadi tidak hilang saat threshold diubah.</p>
          </div>

          <div class="tool-card">
            <h3>Threshold</h3>
            <div class="tool-row">
              <input type="number" id="threshold-input" step="0.01" min="0" max="1" value="${song.meta.params.threshold}" />
              <button class="btn btn-sm" id="btn-threshold">Hitung ulang</button>
            </div>
            <p class="tool-note">Threshold hanya menghitung ulang batas otomatis; batas manual tetap.</p>
          </div>

          <div class="tool-card">
            <h3>Ekspor pratinjau</h3>
            <div class="tool-row">
              <button class="btn btn-sm" id="btn-download-preview">Unduh WAV mulai slice ini</button>
            </div>
            <p class="tool-note">Semua slice dari slice terpilih digabung tanpa jeda.</p>
          </div>
        </div>
      </div>
    </main>`;

  document.getElementById("back-lib")!.addEventListener("click", () => {
    stopPreview();
    void renderLibrary();
  });
  const playNow = document.getElementById("play-now");
  if (playNow) {
    playNow.addEventListener("click", () => {
      stopPreview();
      if (currentRecord) void openPlay(currentRecord.id);
    });
  }
  const playSampler = document.getElementById("play-sampler");
  if (playSampler) {
    playSampler.addEventListener("click", () => {
      stopPreview();
      if (currentRecord) void openPlay(currentRecord.id, "sampler");
    });
  }

  const canvas = document.getElementById("wave") as HTMLCanvasElement;
  drawWave(canvas, record);
  canvas.addEventListener("click", (e) => {
    if (record.song.slices.length === 0) return;
    const rect = canvas.getBoundingClientRect();
    const x = (e.clientX - rect.left) / rect.width;
    const t = x * record.left.length;
    let best = 0;
    for (let i = 0; i < record.song.slices.length; i++) {
      if (record.song.slices[i].start <= t) best = i;
    }
    selectSlice(best);
  });
  window.addEventListener("resize", () => {
    if (view === "editor" && currentRecord) drawWave(document.getElementById("wave") as HTMLCanvasElement, currentRecord);
  });

  document.querySelectorAll<HTMLButtonElement>(".slice-row").forEach((row) => {
    row.addEventListener("click", () => selectSlice(Number(row.dataset.slice)));
  });

  document.getElementById("btn-merge")!.addEventListener("click", () => void runEditCmd({ type: "merge", i: selectedSlice }));
  document.getElementById("btn-split")!.addEventListener("click", () => {
    const t = Number((document.getElementById("split-time") as HTMLInputElement).value);
    void runEditCmd({ type: "split", i: selectedSlice, t });
  });
  document.getElementById("btn-nudge-minus")!.addEventListener("click", () => {
    const ms = Number((document.getElementById("nudge-ms") as HTMLInputElement).value);
    void runEditCmd({ type: "nudge", i: selectedSlice, ms: -ms });
  });
  document.getElementById("btn-nudge-plus")!.addEventListener("click", () => {
    const ms = Number((document.getElementById("nudge-ms") as HTMLInputElement).value);
    void runEditCmd({ type: "nudge", i: selectedSlice, ms });
  });
  document.getElementById("btn-threshold")!.addEventListener("click", () => {
    const value = Number((document.getElementById("threshold-input") as HTMLInputElement).value);
    void runEditCmd({ type: "threshold", value });
  });
  document.getElementById("btn-preview")!.addEventListener("click", () => togglePreview());
  document.getElementById("btn-download-preview")!.addEventListener("click", () => downloadPreview());
}

function selectSlice(i: number): void {
  if (!currentRecord) return;
  const slices = currentRecord.song.slices;
  if (i < 0 || i >= slices.length) return;
  stopPreview();
  selectedSlice = i;
  renderEditor();
  const row = document.querySelector<HTMLElement>(`.slice-row[data-slice="${i}"]`);
  row?.scrollIntoView({ block: "nearest" });
}

function drawWave(canvas: HTMLCanvasElement, record: SongRecord): void {
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const width = canvas.clientWidth || 800;
  const height = canvas.clientHeight || 180;
  canvas.width = Math.round(width * dpr);
  canvas.height = Math.round(height * dpr);
  const ctx = canvas.getContext("2d")!;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, width, height);

  const { left, right } = record;
  const song = record.song;
  const n = left.length;
  const mid = height / 2;

  for (const sl of song.slices) {
    if (sl.kind !== "long") continue;
    const x0 = (sl.start / n) * width;
    const x1 = (sl.eff_end / n) * width;
    ctx.fillStyle = "rgba(255, 209, 102, 0.09)";
    ctx.fillRect(x0, 0, Math.max(1, x1 - x0), height);
  }
  const sel = song.slices[selectedSlice];
  if (sel) {
    const x0 = (sel.start / n) * width;
    const x1 = (sel.end / n) * width;
    ctx.fillStyle = "rgba(255, 102, 170, 0.14)";
    ctx.fillRect(x0, 0, Math.max(1, x1 - x0), height);
  }

  const cols = Math.max(1, Math.min(Math.floor(width), 1600));
  const step = n / cols;
  const px = width / cols;
  for (let c = 0; c < cols; c++) {
    const from = Math.floor(c * step);
    const to = Math.min(n, Math.max(from + 1, Math.floor((c + 1) * step)));
    let max = 0;
    let min = 0;
    for (let i = from; i < to; i += Math.max(1, Math.floor((to - from) / 64))) {
      const v = (left[i] + right[i]) * 0.5;
      if (v > max) max = v;
      if (v < min) min = v;
    }
    const y0 = mid - max * (mid - 6);
    const y1 = mid - min * (mid - 6);
    ctx.fillStyle = "rgba(190, 170, 240, 0.75)";
    ctx.fillRect(c * px, y0, Math.max(1, px - 0.4), Math.max(1, y1 - y0));
  }

  if (sel) {
    const xe = (sel.eff_end / n) * width;
    const x1 = (sel.end / n) * width;
    if (x1 > xe) {
      ctx.fillStyle = "rgba(20, 18, 24, 0.55)";
      ctx.fillRect(xe, 0, x1 - xe, height);
    }
  }

  ctx.lineWidth = 1;
  for (const sl of song.slices) {
    const x = Math.round((sl.start / n) * width) + 0.5;
    ctx.strokeStyle = sl.i === selectedSlice ? "#ff66aa" : "rgba(255, 102, 170, 0.55)";
    ctx.beginPath();
    ctx.moveTo(x, 0);
    ctx.lineTo(x, height);
    ctx.stroke();
  }
}

async function runEditCmd(command: EditCommand): Promise<void> {
  if (!currentRecord || !currentMono) return;
  stopPreview();
  const record = currentRecord;
  const status = document.getElementById("edit-status")!;
  try {
    const result = applyEdit(record.song, currentMono, command);
    const updated = await updateSong(record.id, record.name, result.song, { backup: true });
    currentRecord = updated;
    selectedSlice = Math.min(selectedSlice, updated.song.slices.length - 1);
    renderEditor();
    const s = document.getElementById("edit-status")!;
    s.classList.add("ok");
    s.textContent = `${result.message} Jumlah slice: ${updated.song.slices.length}.`;
  } catch (err) {
    status.classList.add("err");
    status.textContent = err instanceof Error ? err.message : "Perintah edit gagal";
  }
}

function togglePreview(): void {
  if (!currentRecord) return;
  if (previewPlaying) {
    stopPreview();
    return;
  }
  const ctx = getAudioCtx();
  const song = currentRecord.song;
  const sr = song.sr;
  const buffers = song.slices.slice(selectedSlice).map((sl) => {
    const len = Math.max(1, sl.eff_end - sl.start);
    const buffer = ctx.createBuffer(2, len, sr);
    buffer.getChannelData(0).set(currentRecord!.left.subarray(sl.start, sl.eff_end));
    buffer.getChannelData(1).set(currentRecord!.right.subarray(sl.start, sl.eff_end));
    return buffer;
  });
  if (buffers.length === 0) return;
  const btn = document.getElementById("btn-preview");
  previewPlaying = true;
  if (btn) btn.textContent = "Hentikan pratinjau";
  previewHandle = playSlicePreview(ctx, buffers, 0, () => {
    previewPlaying = false;
    previewHandle = null;
    const b = document.getElementById("btn-preview");
    if (b) b.textContent = "Putar pratinjau";
  });
}

function downloadPreview(): void {
  if (!currentRecord) return;
  const record = currentRecord;
  const sr = record.song.sr;
  const pieces = record.song.slices.slice(selectedSlice);
  const total = pieces.reduce((sum, sl) => sum + (sl.eff_end - sl.start), 0);
  const left = new Float32Array(total);
  const right = new Float32Array(total);
  let offset = 0;
  for (const sl of pieces) {
    const len = sl.eff_end - sl.start;
    left.set(record.left.subarray(sl.start, sl.eff_end), offset);
    right.set(record.right.subarray(sl.start, sl.eff_end), offset);
    offset += len;
  }
  downloadBlob(encodeWav(left, right, sr), `${sanitizeName(record.name)}-preview.wav`);
}

// ---------------------------------------------------------------------------
// Play
// ---------------------------------------------------------------------------

const WHITE_KEYS = 14;
const BLACK_AFTER = new Set([0, 1, 3, 4, 5, 7, 8, 10, 11, 12]);

function isTouchDevice(): boolean {
  return window.matchMedia("(pointer: coarse)").matches || navigator.maxTouchPoints > 0;
}

async function openPlay(id: string, mode: "slice" | "sampler" = "slice"): Promise<void> {
  stopPreview();
  const record = await getSong(id);
  const song = record.song;
  const midiNotes = song.midiNotes ?? [];
  const slices =
    song.slices.length > 0
      ? song.slices
      : midiNotes.map((n, i) => ({
          i,
          start: 0,
          end: 1,
          eff_end: 1,
          kind: (n.duration >= 0.35 ? "long" : "short") as "short" | "long",
        }));
  if (slices.length === 0) {
    toast("Lagu ini belum punya slice");
    return;
  }
  if (playCleanup) {
    playCleanup();
    playCleanup = null;
  }

  const ctx = getAudioCtx();
  const touch = isTouchDevice();
  const unit = mode === "sampler" ? "nada" : "slice";

  const screen = document.createElement("div");
  screen.className = "play-screen";
  screen.innerHTML = `
    <div class="play-top">
      <div style="display:flex;align-items:center;gap:12px;min-width:0">
        <button class="btn btn-ghost btn-sm icon-btn" id="play-back" title="Kembali" aria-label="Kembali">←</button>
        <div class="play-title">
          <strong>${esc(record.name)}${mode === "sampler" ? " · sampler" : ""}</strong>
          <span id="play-progress">0 / ${slices.length} ${unit}</span>
        </div>
      </div>
      <div class="play-top-actions">
        <button class="btn btn-sm" id="play-restart">Mulai ulang</button>
      </div>
    </div>
    <div class="play-center">
      <div class="cookie" id="cookie">
        <span class="cookie-count" id="cookie-count">0</span>
        <span class="cookie-kind" id="cookie-kind">siap</span>
      </div>
      <p class="play-hint" id="play-hint"></p>
    </div>
    <div class="piano ${touch ? "has-touch" : ""}" id="piano">
      <div class="piano-inner" id="piano-inner"></div>
    </div>`;
  document.body.appendChild(screen);

  const piano = screen.querySelector<HTMLDivElement>("#piano")!;
  piano.classList.toggle("has-touch", touch);
  const pianoInner = screen.querySelector<HTMLDivElement>("#piano-inner")!;

  const whiteEls: HTMLDivElement[] = [];
  const blackEls: HTMLDivElement[] = [];
  for (let i = 0; i < WHITE_KEYS; i++) {
    const key = document.createElement("div");
    key.className = "key-white";
    key.dataset.index = String(i);
    pianoInner.appendChild(key);
    whiteEls.push(key);
  }
  const whiteWidth = 100 / WHITE_KEYS;
  const blackWidth = whiteWidth * 0.58;
  for (let i = 0; i < WHITE_KEYS - 1; i++) {
    if (!BLACK_AFTER.has(i)) continue;
    const key = document.createElement("div");
    key.className = "key-black";
    key.dataset.index = String(i);
    key.style.width = `${blackWidth}%`;
    key.style.left = `calc(${(i + 1) * whiteWidth}% - ${blackWidth / 2}%)`;
    pianoInner.appendChild(key);
    blackEls.push(key);
  }

  const countEl = screen.querySelector<HTMLSpanElement>("#cookie-count")!;
  const kindEl = screen.querySelector<HTMLSpanElement>("#cookie-kind")!;
  const progressEl = screen.querySelector<HTMLSpanElement>("#play-progress")!;
  const cookie = screen.querySelector<HTMLDivElement>("#cookie")!;
  const hintEl = screen.querySelector<HTMLParagraphElement>("#play-hint")!;

  const flashTimers = new Map<string, number>();
  const flashKey = (key: string, down: boolean) => {
    let idx = 0;
    for (let i = 0; i < key.length; i++) idx = (idx * 31 + key.charCodeAt(i)) % WHITE_KEYS;
    const useBlack = BLACK_AFTER.has(idx) && (key.charCodeAt(0) % 2 === 0);
    const el = useBlack ? blackEls[Math.min(blackEls.length - 1, Math.floor(idx / 2))] : whiteEls[idx];
    if (!el) return;
    if (down) {
      el.classList.add("active");
      const prev = flashTimers.get(key);
      if (prev) window.clearTimeout(prev);
    } else {
      const prev = flashTimers.get(key);
      if (prev) window.clearTimeout(prev);
      flashTimers.set(
        key,
        window.setTimeout(() => el.classList.remove("active"), 110)
      );
    }
  };

  const callbacks = {
    onStart: (sliceIndex: number, keyLabel: string, kind?: "short" | "long") => {
      const sl = slices[sliceIndex];
      countEl.textContent = String(sliceIndex + 1);
      kindEl.textContent = (kind ?? sl?.kind) === "long" ? "long" : "short";
      progressEl.textContent = `${sliceIndex + 1} / ${slices.length} ${unit}`;
      cookie.classList.remove("bump");
      void cookie.offsetWidth;
      cookie.classList.add("bump");
      flashKey(keyLabel, true);
    },
    onReleaseKey: (keyLabel: string) => flashKey(keyLabel, false),
  };

  let engine: PlayEngine | SynthEngine;
  if (mode === "sampler") {
    const synth = new SynthEngine(ctx, { ...DEFAULTS_PLAY, ...settings.play }, callbacks);
    if (midiNotes.length > 0) {
      synth.setMidiNotes(midiNotes);
    } else {
      synth.setSource(mergeToMono(record.left, record.right), slices, song.sr);
    }
    hintEl.textContent = "Memuat suara piano…";
    await synth.ready;
    engine = synth;
  } else {
    const sliceEngine = new PlayEngine(ctx, { ...DEFAULTS_PLAY, ...settings.play }, callbacks);
    const buffers: AudioBuffer[] = slices.map((sl) => {
      const len = Math.max(1, sl.eff_end - sl.start);
      const buffer = ctx.createBuffer(2, len, song.sr);
      buffer.getChannelData(0).set(record.left.subarray(sl.start, sl.eff_end));
      buffer.getChannelData(1).set(record.right.subarray(sl.start, sl.eff_end));
      return buffer;
    });
    sliceEngine.setBuffers(buffers);
    engine = sliceEngine;
  }

  const setHint = () => {
    if (!engine.enabled) {
      hintEl.innerHTML = "Trigger dijeda. Tekan <kbd>ScrollLock</kbd> untuk melanjutkan.";
      return;
    }
    if (touch) {
      hintEl.innerHTML =
        mode === "sampler"
          ? "Ketuk tuts piano di bawah untuk memicu nada. Tahan untuk menahan nada."
          : "Ketuk tuts piano di bawah untuk memicu slice. Tahan untuk slice panjang.";
    } else {
      hintEl.style.display = "none";
    }
  };
  setHint();

  const cleanupFns: (() => void)[] = [];

  if (touch) {
    const activePointers = new Map<number, HTMLDivElement>();
    const pointerDown = (e: PointerEvent) => {
      const target = (e.target as HTMLElement).closest<HTMLDivElement>(".key-white, .key-black");
      if (!target) return;
      e.preventDefault();
      const keyLabel = `t${target.dataset.index}-${e.pointerId}`;
      activePointers.set(e.pointerId, target);
      target.classList.add("active");
      engine.feed(keyLabel, "down");
    };
    const pointerUp = (e: PointerEvent) => {
      const target = activePointers.get(e.pointerId);
      if (!target) return;
      activePointers.delete(e.pointerId);
      target.classList.remove("active");
      engine.feed(`t${target.dataset.index}-${e.pointerId}`, "up");
    };
    pianoInner.addEventListener("pointerdown", pointerDown);
    window.addEventListener("pointerup", pointerUp);
    window.addEventListener("pointercancel", pointerUp);
    cleanupFns.push(() => {
      pianoInner.removeEventListener("pointerdown", pointerDown);
      window.removeEventListener("pointerup", pointerUp);
      window.removeEventListener("pointercancel", pointerUp);
    });
  } else {
    const MODIFIERS = new Set(["ShiftLeft", "ShiftRight", "ControlLeft", "ControlRight", "AltLeft", "AltRight", "MetaLeft", "MetaRight", "CapsLock", "ContextMenu", "Tab"]);
    const keydown = (e: KeyboardEvent) => {
      if (MODIFIERS.has(e.code)) return;
      if (e.code === "ScrollLock") {
        if (e.repeat) return;
        e.preventDefault();
        engine.toggleEnabled();
        setHint();
        return;
      }
      if (e.code === "Home") {
        e.preventDefault();
        engine.pointer = 0;
        progressEl.textContent = `0 / ${slices.length} ${unit}`;
        return;
      }
      if (e.code === "PageUp") {
        e.preventDefault();
        engine.pointer = Math.max(0, engine.pointer - 1);
        return;
      }
      if (e.code === "PageDown") {
        e.preventDefault();
        engine.pointer = Math.min(slices.length, engine.pointer + 1);
        return;
      }
      if (e.code === "End" || e.code === "Escape") {
        e.preventDefault();
        close();
        return;
      }
      if (e.repeat) return;
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      e.preventDefault();
      engine.feed(e.code, "down");
    };
    const keyup = (e: KeyboardEvent) => {
      if (MODIFIERS.has(e.code)) return;
      engine.feed(e.code, "up");
    };
    window.addEventListener("keydown", keydown);
    window.addEventListener("keyup", keyup);
    cleanupFns.push(() => {
      window.removeEventListener("keydown", keydown);
      window.removeEventListener("keyup", keyup);
    });
  }

  const close = () => {
    cleanup();
    screen.remove();
  };
  const cleanup = () => {
    engine.stopAll();
    for (const fn of cleanupFns) fn();
    for (const t of flashTimers.values()) window.clearTimeout(t);
    playCleanup = null;
  };
  playCleanup = cleanup;

  screen.querySelector("#play-back")!.addEventListener("click", close);
  screen.querySelector("#play-restart")!.addEventListener("click", () => {
    engine.reset();
    countEl.textContent = "0";
    kindEl.textContent = "siap";
    progressEl.textContent = `0 / ${slices.length} ${unit}`;
    cookie.classList.remove("bump");
  });

  void ctx.resume();
}

// ---------------------------------------------------------------------------
// Boot
// ---------------------------------------------------------------------------

window.addEventListener("beforeunload", () => {
  playCleanup?.();
  stopPreview();
});

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("./sw.js").catch(() => {
      // offline cache is optional
    });
  });
}

void renderLibrary();
