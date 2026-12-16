/**
 * YouTube link support without our own server.
 *
 * 0. If the local helper (`nekono serve` on http://127.0.0.1:8765) is running, the audio
 *    is fetched from it (yt-dlp, optionally with the browser's YouTube login cookies).
 * 1. Otherwise InnerTube (YouTube's internal player API) is called from a hidden sandboxed
 *    iframe. The sandbox has no `allow-same-origin`, so the request carries `Origin: null`,
 *    which youtube.com answers with `200` and `Access-Control-Allow-Origin: null`. The body
 *    is sent as `text/plain`, so the browser sends a simple request without a CORS preflight.
 * 2. googlevideo.com (the media CDN) never sends CORS headers to web pages. The audio bytes
 *    are fetched in <= 1 MB ranges through the free public proxy proxy.cors.dev (6 MiB and
 *    30 s limit per request), then joined into one file for the normal analysis pipeline.
 */

const INNERTUBE_URL = "https://www.youtube.com/youtubei/v1/player?prettyPrint=false";
const PROXY_PREFIX = "https://proxy.cors.dev/";
const CHUNK_BYTES = 1_000_000;
const MAX_DURATION_S = 900;
const MAX_AUDIO_BYTES = 25 * 1024 * 1024;
const PREFERRED_ITAGS = [140, 139, 251, 249];
const CLIENT = { clientName: "ANDROID_VR", clientVersion: "1.62.27", hl: "id", gl: "ID" };

export interface PlayerFormat {
  itag: number;
  mimeType?: string;
  bitrate?: number;
  contentLength?: string;
  url?: string;
}

export interface PlayerResponse {
  playabilityStatus?: { status?: string; reason?: string };
  videoDetails?: { videoId?: string; title?: string; author?: string; lengthSeconds?: string };
  streamingData?: { adaptiveFormats?: PlayerFormat[] };
}

export interface AudioStream {
  itag: number;
  mimeType: string;
  url: string;
  contentLength: number;
}

export interface YouTubeAudio {
  videoId: string;
  title: string;
  author: string;
  stream: AudioStream;
  blob: Blob;
  fileName: string;
}

/** Accepts a full YouTube URL (watch, youtu.be, shorts, embed, live, music) or a bare 11-char id. */
export function parseYouTubeId(input: string): string | null {
  const text = input.trim();
  if (/^[A-Za-z0-9_-]{11}$/.test(text)) return text;
  let url: URL;
  try {
    url = new URL(/^[a-z][a-z0-9+.-]*:\/\//i.test(text) ? text : `https://${text}`);
  } catch {
    return null;
  }
  const host = url.hostname.toLowerCase().replace(/^(www|m|music)\./, "");
  if (host === "youtu.be") {
    const id = url.pathname.slice(1).split("/")[0];
    return /^[A-Za-z0-9_-]{11}$/.test(id) ? id : null;
  }
  if (host === "youtube.com" || host === "youtube-nocookie.com") {
    const v = url.searchParams.get("v");
    if (v && /^[A-Za-z0-9_-]{11}$/.test(v)) return v;
    const match = url.pathname.match(/^\/(?:shorts|embed|live|v)\/([A-Za-z0-9_-]{11})/);
    if (match) return match[1];
  }
  return null;
}

/** Validate an InnerTube player response and pick the best audio-only stream. */
export function resolvePlayerResponse(player: PlayerResponse, videoId: string): { title: string; author: string; durationS: number; stream: AudioStream } {
  const status = player.playabilityStatus?.status;
  if (status !== "OK") {
    const reason = player.playabilityStatus?.reason || "";
    if (status === "LOGIN_REQUIRED" || /bot|login|masuk|sign in/i.test(reason)) {
      throw new Error("YouTube meminta verifikasi (bukan bot) untuk video ini. Coba lagi nanti, coba video lain, atau unduh audionya lalu unggah sebagai berkas lokal.");
    }
    throw new Error(`video YouTube tidak bisa diputar${reason ? `: ${reason}` : ""}`);
  }
  const details = player.videoDetails || {};
  const durationS = Number(details.lengthSeconds || 0);
  if (durationS > MAX_DURATION_S) throw new Error("video terlalu panjang (maksimal 15 menit)");
  const formats = (player.streamingData?.adaptiveFormats || [])
    .filter((f) => typeof f.url === "string" && f.url !== "" && /^audio\//i.test(String(f.mimeType || "")))
    .map((f) => ({
      itag: f.itag,
      mimeType: String(f.mimeType || "audio/mp4"),
      bitrate: Number(f.bitrate || 0),
      url: f.url as string,
      contentLength: Number(f.contentLength || 0),
    }))
    .filter((f) => Number.isFinite(f.contentLength) && f.contentLength > 0 && f.contentLength <= MAX_AUDIO_BYTES);
  if (formats.length === 0) throw new Error("audio video ini tidak tersedia (mungkin video dibatasi atau live)");
  let chosen: (typeof formats)[number] | undefined;
  for (const itag of PREFERRED_ITAGS) {
    chosen = formats.find((f) => f.itag === itag);
    if (chosen) break;
  }
  if (!chosen) chosen = [...formats].sort((a, b) => b.bitrate - a.bitrate)[0];
  return {
    title: String(details.title || `YouTube ${videoId}`),
    author: String(details.author || ""),
    durationS,
    stream: { itag: chosen.itag, mimeType: chosen.mimeType, url: chosen.url, contentLength: chosen.contentLength },
  };
}

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function fetchRange(url: string, start: number, end: number, attempts = 4): Promise<Uint8Array> {
  const want = end - start + 1;
  let lastError: unknown = null;
  for (let attempt = 0; attempt < attempts; attempt++) {
    try {
      const res = await fetch(PROXY_PREFIX + url, {
        headers: { Range: `bytes=${start}-${end}` },
        signal: AbortSignal.timeout(60_000),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const buf = new Uint8Array(await res.arrayBuffer());
      if (buf.length !== want) throw new Error(`ukuran bagian ${buf.length} dari ${want} bita`);
      return buf;
    } catch (err) {
      lastError = err;
      if (attempt < attempts - 1) await delay(700 * (attempt + 1));
    }
  }
  const detail = lastError instanceof Error ? lastError.message : "jaringan";
  throw new Error(`gagal mengunduh audio YouTube (${detail}); coba lagi atau pakai berkas lokal`);
}

/** Download every byte of an audio stream in small ranges and join them into one Blob. */
export async function downloadAudioStream(stream: AudioStream, onProgress?: (fraction: number) => void): Promise<Blob> {
  const total = stream.contentLength;
  if (!(total > 0)) throw new Error("ukuran audio YouTube tidak diketahui");
  if (total > MAX_AUDIO_BYTES) throw new Error("audio YouTube terlalu besar");
  const out = new Uint8Array(total);
  let offset = 0;
  while (offset < total) {
    const end = Math.min(total, offset + CHUNK_BYTES) - 1;
    const part = await fetchRange(stream.url, offset, end);
    out.set(part, offset);
    offset = end + 1;
    onProgress?.(offset / total);
  }
  return new Blob([out], { type: stream.mimeType.split(";")[0].trim() || "application/octet-stream" });
}

// ---------------------------------------------------------------------------
// InnerTube bridge (hidden sandboxed iframe, opaque origin -> Origin: null)
// ---------------------------------------------------------------------------

const BRIDGE_HTML = `<!doctype html><html><body><script>
window.addEventListener("message", function (e) {
  var d = e.data;
  if (!d || d.__nekono !== 1) return;
  fetch(${JSON.stringify(INNERTUBE_URL)}, { method: "POST", body: JSON.stringify(d.body) })
    .then(function (r) {
      return r.text().then(function (text) {
        parent.postMessage({ __nekono: 1, id: d.id, status: r.status, text: text }, "*");
      });
    })
    .catch(function (err) {
      parent.postMessage({ __nekono: 1, id: d.id, error: String(err) }, "*");
    });
});
</script></body></html>`;

interface BridgeReply {
  status: number;
  text: string;
}

let bridgeFrame: HTMLIFrameElement | null = null;
let bridgeReady: Promise<void> | null = null;
let bridgeSeq = 0;
const bridgePending = new Map<string, { resolve: (r: BridgeReply) => void; reject: (e: Error) => void; timer: number }>();

function onBridgeMessage(e: MessageEvent): void {
  const d = e.data as { __nekono?: number; id?: string; status?: number; text?: string; error?: string } | null;
  if (!d || d.__nekono !== 1 || !d.id || e.source !== bridgeFrame?.contentWindow) return;
  const pending = bridgePending.get(d.id);
  if (!pending) return;
  bridgePending.delete(d.id);
  window.clearTimeout(pending.timer);
  if (typeof d.status === "number") pending.resolve({ status: d.status, text: d.text ?? "" });
  else pending.reject(new Error(d.error || "permintaan YouTube gagal"));
}

function ensureBridge(): Promise<void> {
  if (bridgeReady) return bridgeReady;
  bridgeReady = new Promise<void>((resolve, reject) => {
    const frame = document.createElement("iframe");
    // No allow-same-origin -> opaque origin -> requests carry "Origin: null".
    frame.setAttribute("sandbox", "allow-scripts");
    frame.setAttribute("aria-hidden", "true");
    frame.setAttribute("tabindex", "-1");
    frame.style.cssText = "position:fixed;left:0;top:0;width:0;height:0;border:0;visibility:hidden;pointer-events:none";
    frame.srcdoc = BRIDGE_HTML;
    frame.onload = () => resolve();
    frame.onerror = () => {
      bridgeReady = null;
      reject(new Error("gagal menyiapkan jembatan YouTube"));
    };
    window.addEventListener("message", onBridgeMessage);
    document.body.appendChild(frame);
    bridgeFrame = frame;
  });
  return bridgeReady;
}

async function innertubePlayer(videoId: string): Promise<PlayerResponse> {
  await ensureBridge();
  const body = {
    context: { client: CLIENT },
    videoId,
    contentCheckOk: true,
    racyCheckOk: true,
  };
  const id = `yt${++bridgeSeq}`;
  const reply = await new Promise<BridgeReply>((resolve, reject) => {
    const timer = window.setTimeout(() => {
      bridgePending.delete(id);
      reject(new Error("permintaan ke YouTube habis waktu"));
    }, 30_000);
    bridgePending.set(id, { resolve, reject, timer });
    bridgeFrame!.contentWindow!.postMessage({ __nekono: 1, id, body }, "*");
  });
  if (reply.status < 200 || reply.status >= 300) throw new Error(`YouTube menolak permintaan (kode ${reply.status})`);
  try {
    return JSON.parse(reply.text) as PlayerResponse;
  } catch {
    throw new Error("jawaban YouTube tidak bisa dibaca");
  }
}

function safeFileName(title: string): string {
  const cleaned = title.replace(/[\\/:*?"<>|]+/g, " ").replace(/\s+/g, " ").trim();
  return (cleaned || "youtube").slice(0, 80);
}

// ---------------------------------------------------------------------------
// Optional local helper (`nekono serve` on http://127.0.0.1:8765)
// ---------------------------------------------------------------------------

const LOCAL_HELPER = "http://127.0.0.1:8765";

function helperFetch(input: string, init: RequestInit = {}): Promise<Response> {
  // Chrome 142+ asks for Local Network Access permission. targetAddressSpace lets the
  // request opt in (and skip the mixed-content check); other browsers ignore it.
  const opts = { ...init, targetAddressSpace: "loopback" } as RequestInit;
  return fetch(input, opts);
}

async function helperAvailable(): Promise<boolean> {
  try {
    const res = await helperFetch(`${LOCAL_HELPER}/api/health`, {
      // Give the user time to answer Chrome's Local Network Access prompt.
      signal: AbortSignal.timeout(20_000),
      cache: "no-store",
    });
    if (!res.ok) return false;
    const data = (await res.json()) as { ok?: boolean; name?: string };
    return data.ok === true && data.name === "nekono";
  } catch {
    return false;
  }
}

function decodeHeader(value: string | null): string {
  if (!value) return "";
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

async function fetchFromLocalHelper(
  videoId: string,
  onProgress?: (message: string, fraction: number | null) => void,
): Promise<YouTubeAudio | null> {
  onProgress?.("Menghubungi helper lokal (izinkan bila browser bertanya)…", null);
  if (!(await helperAvailable())) return null;
  onProgress?.("Mengambil audio lewat helper lokal…", null);
  const res = await helperFetch(`${LOCAL_HELPER}/api/youtube`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ url: `https://www.youtube.com/watch?v=${videoId}` }),
    signal: AbortSignal.timeout(180_000),
  });
  if (!res.ok) {
    let message = `helper lokal gagal (kode ${res.status})`;
    try {
      const data = (await res.json()) as { error?: string };
      if (data.error) message = data.error;
    } catch {
      // keep the generic message
    }
    throw new Error(message);
  }
  const blob = await res.blob();
  const title = decodeHeader(res.headers.get("X-Nekono-Title")) || `YouTube ${videoId}`;
  const author = decodeHeader(res.headers.get("X-Nekono-Author"));
  const ext = /mp4/i.test(blob.type) ? "m4a" : /webm/i.test(blob.type) ? "webm" : /ogg/i.test(blob.type) ? "ogg" : "audio";
  return {
    videoId,
    title,
    author,
    stream: {
      itag: 0,
      mimeType: blob.type || "application/octet-stream",
      url: `${LOCAL_HELPER}/api/youtube`,
      contentLength: blob.size,
    },
    blob,
    fileName: `${safeFileName(title)}.${ext}`,
  };
}

// ---------------------------------------------------------------------------
// Permission popup (shown once per browser, remembered in localStorage)
// ---------------------------------------------------------------------------

const YT_SOURCE_KEY = "nekono.yt.source";
type YtSource = "helper" | "browser";

function isMobileDevice(): boolean {
  const ua = navigator.userAgent || "";
  return /Android|iPhone|iPad|iPod|Mobile/i.test(ua) || (/Macintosh/i.test(ua) && navigator.maxTouchPoints > 1);
}

function loadYtSource(): YtSource | null {
  try {
    const value = localStorage.getItem(YT_SOURCE_KEY);
    return value === "helper" || value === "browser" ? value : null;
  } catch {
    return null;
  }
}

function saveYtSource(source: YtSource): void {
  try {
    localStorage.setItem(YT_SOURCE_KEY, source);
  } catch {
    // storage can be blocked; the choice still applies to this fetch
  }
}

function clearYtSource(): void {
  try {
    localStorage.removeItem(YT_SOURCE_KEY);
  } catch {
    // ignore
  }
}

/** Small row under the YouTube status that shows the saved source and lets the user change it. */
function renderPermRow(): void {
  const status = document.getElementById("yt-status");
  if (!status) return;
  let row = document.getElementById("yt-perm");
  if (!row) {
    row = document.createElement("p");
    row.id = "yt-perm";
    row.className = "yt-perm";
    status.insertAdjacentElement("afterend", row);
  }
  const saved = loadYtSource();
  row.style.display = saved ? "" : "none";
  row.innerHTML = saved
    ? `<span>Sumber: ${saved === "helper" ? "helper lokal" : "mode browser (proksi cors.dev)"}</span><button type="button" class="btn btn-ghost btn-sm" id="yt-perm-reset">Ubah izin</button>`
    : "";
  row.querySelector<HTMLButtonElement>("#yt-perm-reset")?.addEventListener("click", () => {
    clearYtSource();
    renderPermRow();
    const st = document.getElementById("yt-status");
    if (st) {
      st.className = "yt-status";
      st.textContent = "Izin diatur ulang. Klik Ambil dari YouTube untuk memilih lagi.";
    }
  });
}

/** Ask for permission / explain where the audio comes from. */
function askYouTubeSource(mobile: boolean): Promise<YtSource | null> {
  return new Promise((resolve) => {
    const backdrop = document.createElement("div");
    backdrop.className = "modal-backdrop";
    backdrop.innerHTML = mobile
      ? `
      <div class="modal" role="dialog" aria-modal="true" aria-labelledby="perm-title">
        <h2 id="perm-title">Ambil audio dari YouTube</h2>
        <p class="sub">Di ponsel, audio diambil langsung oleh browser.</p>
        <div class="perm-copy">
          <p>Nekono memakai API internal YouTube untuk mengambil info video, lalu mengunduh audionya lewat proksi publik <strong>cors.dev</strong>. Artinya link video dan audio lewat server pihak ketiga.</p>
          <p>Helper lokal yang bisa memakai akun YouTube yang login hanya berjalan di komputer, bukan di ponsel.</p>
          <p>Klik <strong>Lanjutkan</strong> untuk memberi izin dan mulai mengambil audio.</p>
        </div>
        <div class="modal-actions">
          <button type="button" class="btn btn-ghost" id="perm-cancel">Batal</button>
          <button type="button" class="btn btn-primary" id="perm-continue">Lanjutkan</button>
        </div>
      </div>`
      : `
      <div class="modal" role="dialog" aria-modal="true" aria-labelledby="perm-title">
        <h2 id="perm-title">Izinkan helper lokal?</h2>
        <p class="sub">Nekono bisa memakai helper di komputer ini agar pengambilan audio YouTube lebih lancar.</p>
        <div class="perm-copy">
          <p><strong>Dengan helper lokal</strong> (<code>nekono serve</code>): audio diambil helper di latar belakang, bisa memakai akun YouTube yang sedang login di browser, dan <strong>tidak membuka tab baru</strong>.</p>
          <p>Saat pertama kali dipakai, browser mungkin menampilkan izin <strong>Local Network Access</strong> (akses ke perangkat di jaringan lokal). Pilih <strong>Izinkan</strong> agar Nekono bisa terhubung ke helper di <code>127.0.0.1</code>.</p>
          <p><strong>Tanpa helper</strong>: audio diambil di browser lewat API internal YouTube + proksi publik <strong>cors.dev</strong>, jadi link video dan audio lewat pihak ketiga.</p>
        </div>
        <div class="modal-actions">
          <button type="button" class="btn btn-ghost" id="perm-cancel">Batal</button>
          <button type="button" class="btn" id="perm-browser">Tanpa helper</button>
          <button type="button" class="btn btn-primary" id="perm-helper">Izinkan helper</button>
        </div>
      </div>`;
    document.body.appendChild(backdrop);
    const done = (choice: YtSource | null) => {
      document.removeEventListener("keydown", onKey);
      backdrop.remove();
      resolve(choice);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") done(null);
    };
    document.addEventListener("keydown", onKey);
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) done(null);
    });
    backdrop.querySelector<HTMLButtonElement>("#perm-cancel")!.addEventListener("click", () => done(null));
    if (mobile) {
      backdrop.querySelector<HTMLButtonElement>("#perm-continue")!.addEventListener("click", () => done("browser"));
    } else {
      backdrop.querySelector<HTMLButtonElement>("#perm-browser")!.addEventListener("click", () => done("browser"));
      backdrop.querySelector<HTMLButtonElement>("#perm-helper")!.addEventListener("click", () => done("helper"));
    }
  });
}

async function resolveYtSource(explicit?: boolean): Promise<YtSource> {
  if (explicit === false) return "browser";
  if (explicit === true) return "helper";
  const mobile = isMobileDevice();
  const saved = loadYtSource();
  if (saved) return mobile && saved === "helper" ? "browser" : saved;
  const choice = await askYouTubeSource(mobile);
  if (!choice) throw new Error("Dibatalkan.");
  saveYtSource(choice);
  renderPermRow();
  return choice;
}

/** Full flow: link -> permission popup -> player info -> audio bytes. */
export async function fetchYouTubeAudio(
  link: string,
  onProgress?: (message: string, fraction: number | null) => void,
  options: { useHelper?: boolean } = {},
): Promise<YouTubeAudio> {
  const videoId = parseYouTubeId(link);
  if (!videoId) throw new Error("link YouTube tidak valid");
  const source = await resolveYtSource(options.useHelper);
  if (source === "helper") {
    const local = await fetchFromLocalHelper(videoId, onProgress);
    if (local) return local;
    clearYtSource();
    renderPermRow();
    onProgress?.("Helper lokal tidak bisa dihubungi (belum aktif atau diblokir browser), memakai mode browser…", null);
  }
  onProgress?.("Mengambil info video…", null);
  const player = await innertubePlayer(videoId);
  let resolved = resolvePlayerResponse(player, videoId);
  onProgress?.("Mengunduh audio…", 0);
  let blob: Blob;
  try {
    blob = await downloadAudioStream(resolved.stream, (fraction) => onProgress?.("Mengunduh audio…", fraction));
  } catch (firstError) {
    // The proxy can hiccup; take a fresh stream URL and try the download once more.
    onProgress?.("Koneksi terganggu, mencoba ulang…", 0);
    const retryPlayer = await innertubePlayer(videoId);
    resolved = resolvePlayerResponse(retryPlayer, videoId);
    try {
      blob = await downloadAudioStream(resolved.stream, (fraction) => onProgress?.("Mengunduh audio…", fraction));
    } catch {
      throw firstError;
    }
  }
  const ext = /mp4/i.test(resolved.stream.mimeType) ? "m4a" : "webm";
  return {
    videoId,
    title: resolved.title,
    author: resolved.author,
    stream: resolved.stream,
    blob,
    fileName: `${safeFileName(resolved.title)}.${ext}`,
  };
}
