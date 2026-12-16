"""Local helper server for the web app: ``nekono serve``.

The browser cannot read YouTube's cookies or send the headers YouTube wants, so
the web page cannot use a logged-in account by itself. This command runs a
small HTTP server on 127.0.0.1 that the web app can call instead:

- ``GET  /api/health``  -> ``{"ok": true, ...}``
- ``POST /api/youtube`` -> ``{"url": "..."}`` -> audio bytes (yt-dlp)

It can also serve the built web app (``web/dist``) on the same address, so the
page and the helper share one origin: http://127.0.0.1:8765/
"""

from __future__ import annotations

import json
import mimetypes
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import __version__
from .songfile import NekonoError

DEFAULT_PORT = 8765
MAX_BODY_BYTES = 16 * 1024
MAX_DURATION_S = 900

_ALLOWED_ORIGINS = (
    re.compile(r"^https://asyadil\.github\.io$"),
    re.compile(r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$"),
    re.compile(r"^https?://tauri\.localhost$"),
    re.compile(r"^tauri://localhost$"),
)
_YOUTUBE_HOSTS = (
    "youtube.com",
    "youtu.be",
    "youtube-nocookie.com",
)


def is_allowed_origin(origin: str | None) -> bool:
    if not origin:
        return True
    return any(pattern.match(origin) for pattern in _ALLOWED_ORIGINS)


def is_youtube_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url.strip())
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    return any(host == item or host.endswith("." + item) for item in _YOUTUBE_HOSTS)


def _find_tool(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    sibling = Path(sys.executable).with_name(name)
    if sibling.is_file():
        return str(sibling)
    return None


def _last_line(text: str) -> str:
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return lines[-1] if lines else "tanpa pesan"


def _guess_mime(suffix: str) -> str:
    suffix = suffix.lower()
    if suffix in (".m4a", ".mp4"):
        return "audio/mp4"
    if suffix == ".webm":
        return "audio/webm"
    if suffix in (".ogg", ".opus"):
        return "audio/ogg"
    if suffix == ".mp3":
        return "audio/mpeg"
    return "application/octet-stream"


def download_audio(
    url: str,
    cookies_from_browser: str | None = None,
    cookies_file: str | None = None,
) -> tuple[bytes, str, str, str]:
    """Download the best audio track of a YouTube link with yt-dlp.

    Returns ``(data, mime_type, title, author)``.
    """
    if not is_youtube_url(url):
        raise NekonoError("link YouTube tidak valid")
    ytdlp = _find_tool("yt-dlp")
    if not ytdlp:
        raise NekonoError("yt-dlp tidak ditemukan; pasang dengan: pip install -U yt-dlp")

    with tempfile.TemporaryDirectory(prefix="nekono-serve-") as tmp:
        tmpdir = Path(tmp)
        cmd = [
            ytdlp,
            "--no-playlist",
            "--no-progress",
            "--quiet",
            "-f",
            "bestaudio[ext=m4a]/bestaudio",
            "--write-info-json",
            "-o",
            str(tmpdir / "audio.%(ext)s"),
        ]
        if cookies_from_browser:
            cmd += ["--cookies-from-browser", cookies_from_browser]
        if cookies_file:
            cmd += ["--cookies", cookies_file]
        cmd.append(url)
        try:
            result = subprocess.run(cmd, capture_output=True, text=True)
        except OSError as exc:
            raise NekonoError(f"yt-dlp gagal dijalankan: {exc}") from exc
        if result.returncode != 0:
            stderr = result.stderr or ""
            if "Sign in to confirm" in stderr or "not a bot" in stderr:
                raise NekonoError(
                    "YouTube meminta verifikasi login. Jalankan nekono serve dengan "
                    "--cookies-from-browser chrome (login dulu ke YouTube di browser itu) "
                    "atau --cookies cookies.txt."
                )
            raise NekonoError(f"yt-dlp gagal (kode {result.returncode}): {_last_line(stderr)}")

        title = ""
        author = ""
        info_path = tmpdir / "audio.info.json"
        if info_path.is_file():
            try:
                info = json.loads(info_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                info = {}
            title = str(info.get("title") or "")
            author = str(info.get("uploader") or info.get("channel") or "")
            duration = info.get("duration")
            if isinstance(duration, (int, float)) and duration > MAX_DURATION_S:
                raise NekonoError("video terlalu panjang (maksimal 15 menit)")

        parts = [
            p
            for p in tmpdir.glob("audio.*")
            if p.is_file() and p.suffix not in (".json", ".part", ".ytdl")
        ]
        if not parts:
            raise NekonoError("yt-dlp selesai tetapi berkas audio tidak ditemukan")
        audio_path = max(parts, key=lambda p: p.stat().st_size)
        data = audio_path.read_bytes()
        mime = _guess_mime(audio_path.suffix)
        return data, mime, title or "YouTube", author


class _Handler(BaseHTTPRequestHandler):
    server_version = f"nekono/{__version__}"

    # Set by make_server().
    web_dir: Path | None = None
    cookies_from_browser: str | None = None
    cookies_file: str | None = None
    quiet: bool = False

    # ---- helpers ---------------------------------------------------------

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        if not self.quiet:
            sys.stderr.write("nekono serve: " + (fmt % args) + "\n")

    def _cors_headers(self) -> None:
        origin = self.headers.get("Origin")
        if origin and is_allowed_origin(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Access-Control-Expose-Headers", "X-Nekono-Title, X-Nekono-Author")
            self.send_header("Access-Control-Max-Age", "600")

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    # ---- routes ----------------------------------------------------------

    def do_OPTIONS(self) -> None:  # noqa: N802
        origin = self.headers.get("Origin")
        if not is_allowed_origin(origin):
            self._send_json(403, {"error": "origin tidak diizinkan"})
            return
        self.send_response(204)
        self._cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/api/") and not is_allowed_origin(self.headers.get("Origin")):
            self._send_json(403, {"error": "origin tidak diizinkan"})
            return
        if path == "/api/health":
            self._send_json(
                200,
                {
                    "ok": True,
                    "name": "nekono",
                    "version": __version__,
                    "cookies": bool(self.cookies_from_browser or self.cookies_file),
                },
            )
            return
        if path.startswith("/api/"):
            self._send_json(404, {"error": "endpoint tidak dikenal"})
            return
        self._serve_static(path)

    def do_POST(self) -> None:  # noqa: N802
        path = urllib.parse.urlparse(self.path).path
        if path != "/api/youtube":
            self._send_json(404, {"error": "endpoint tidak dikenal"})
            return
        origin = self.headers.get("Origin")
        if not is_allowed_origin(origin):
            self._send_json(403, {"error": "origin tidak diizinkan"})
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY_BYTES:
            self._send_json(400, {"error": "permintaan tidak valid"})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            self._send_json(400, {"error": "permintaan tidak valid"})
            return
        url = payload.get("url") if isinstance(payload, dict) else None
        if not isinstance(url, str) or not is_youtube_url(url):
            self._send_json(400, {"error": "link YouTube tidak valid"})
            return
        try:
            data, mime, title, author = download_audio(
                url,
                cookies_from_browser=self.cookies_from_browser,
                cookies_file=self.cookies_file,
            )
        except NekonoError as exc:
            self._send_json(502, {"error": str(exc)})
            return
        self.send_response(200)
        self._cors_headers()
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Nekono-Title", urllib.parse.quote(title))
        self.send_header("X-Nekono-Author", urllib.parse.quote(author))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _serve_static(self, path: str) -> None:
        web_dir = self.web_dir
        if web_dir is None:
            self._send_json(404, {"error": "tidak ada web app; jalankan dengan --web-dir web/dist"})
            return
        rel = urllib.parse.unquote(path).lstrip("/")
        target = (web_dir / rel).resolve() if rel else web_dir / "index.html"
        try:
            target.relative_to(web_dir)
        except ValueError:
            self._send_json(403, {"error": "akses ditolak"})
            return
        if target.is_dir():
            target = target / "index.html"
        if not target.is_file():
            if "." not in Path(rel).name:
                target = web_dir / "index.html"
            else:
                self._send_json(404, {"error": "berkas tidak ditemukan"})
                return
        if not target.is_file():
            self._send_json(404, {"error": "berkas tidak ditemukan"})
            return
        data = target.read_bytes()
        mime = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if target.suffix == ".js":
            mime = "text/javascript"
        self.send_response(200)
        self.send_header("Content-Type", f"{mime}; charset=utf-8" if mime.startswith("text/") or mime == "text/javascript" else mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)


def make_server(
    port: int = DEFAULT_PORT,
    web_dir: str | Path | None = None,
    cookies_from_browser: str | None = None,
    cookies_file: str | None = None,
    quiet: bool = False,
) -> ThreadingHTTPServer:
    web_path: Path | None = None
    if web_dir is not None:
        web_path = Path(web_dir).resolve()
        if not (web_path / "index.html").is_file():
            raise NekonoError(f"folder web tidak berisi index.html: {web_path}")

    handler = type(
        "NekonoHandler",
        (_Handler,),
        {
            "web_dir": web_path,
            "cookies_from_browser": cookies_from_browser,
            "cookies_file": cookies_file,
            "quiet": quiet,
        },
    )
    try:
        return ThreadingHTTPServer(("127.0.0.1", port), handler)
    except OSError as exc:
        raise NekonoError(f"tidak bisa membuka port {port}: {exc}") from exc


def run_serve(
    port: int = DEFAULT_PORT,
    web_dir: str | None = None,
    cookies_from_browser: str | None = None,
    cookies_file: str | None = None,
    quiet: bool = False,
) -> int:
    if web_dir is None:
        candidate = Path.cwd() / "web" / "dist"
        if (candidate / "index.html").is_file():
            web_dir = str(candidate)
    server = make_server(
        port=port,
        web_dir=web_dir,
        cookies_from_browser=cookies_from_browser,
        cookies_file=cookies_file,
        quiet=quiet,
    )
    base = f"http://127.0.0.1:{port}"
    print(f"nekono serve: helper lokal aktif di {base}")
    if web_dir is not None:
        print(f"nekono serve: buka {base}/ di browser untuk memakai web app + helper")
    else:
        print("nekono serve: web app tidak disajikan; pakai --web-dir web/dist untuk menyajikannya")
    if cookies_from_browser:
        print(f"nekono serve: memakai cookie login dari browser: {cookies_from_browser}")
    elif cookies_file:
        print(f"nekono serve: memakai berkas cookie: {cookies_file}")
    else:
        print("nekono serve: tanpa cookie login (tambahkan --cookies-from-browser chrome bila perlu)")
    print("nekono serve: tekan Ctrl+C untuk berhenti")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
