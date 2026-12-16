"""Command line entry point: nekono prepare | edit | play | serve."""

from __future__ import annotations

import argparse
import sys
from typing import Sequence

from .songfile import NekonoError, read_song


def _split_edit_tokens(tokens: list[str]) -> tuple[list[str], list[str], str | None]:
    """Pull --set/--render out of edit's free-form arguments (accepted anywhere)."""
    set_values: list[str] = []
    render: str | None = None
    rest: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--set":
            if i + 1 >= len(tokens):
                raise NekonoError("opsi --set butuh nilai key=value")
            set_values.append(tokens[i + 1])
            i += 2
        elif tok.startswith("--set="):
            set_values.append(tok.split("=", 1)[1])
            i += 1
        elif tok == "--render":
            if i + 1 >= len(tokens):
                raise NekonoError("opsi --render butuh nama berkas")
            render = tokens[i + 1]
            i += 2
        elif tok.startswith("--render="):
            render = tok.split("=", 1)[1]
            i += 1
        else:
            rest.append(tok)
            i += 1
    return rest, set_values, render


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="nekono",
        description="Neko Piano: setiap tombol keyboard memutar slice piano berikutnya.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_prep = sub.add_parser("prepare", help="analisis lagu menjadi slice")
    p_prep.add_argument("source", help="link YouTube atau berkas audio piano solo")
    p_prep.add_argument("--out", help="folder keluaran (default: songs/<nama>)")
    p_prep.add_argument("--start", type=float, default=None, help="detik awal sumber")
    p_prep.add_argument("--end", type=float, default=None, help="detik akhir sumber")
    p_prep.add_argument("--hpss", action="store_true", help="hitung onset dari komponen perkusif")
    p_prep.add_argument("--plot", action="store_true", help="tulis wave.png")
    p_prep.add_argument("--keep-source", action="store_true", help="jangan hapus berkas sementara")
    p_prep.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="timpa parameter")

    p_edit = sub.add_parser("edit", help="sunting batas slice pada lagu yang sudah ada")
    p_edit.add_argument("song", help="folder lagu (mis. songs/<nama>)")
    p_edit.add_argument("edit_args", nargs=argparse.REMAINDER, help="perintah edit")

    p_play = sub.add_parser("play", help="putar lagu dengan tombol keyboard")
    p_play.add_argument("song", nargs="?", help="folder lagu (mis. songs/<nama>)")
    p_play.add_argument("--list-devices", action="store_true", help="cetak device keyboard lalu keluar")
    p_play.add_argument("--device", default=None, metavar="SUBSTR", help="hanya device yang namanya memuat SUBSTR")
    p_play.add_argument("--exclude", action="append", default=[], metavar="SUBSTR", help="buang device yang namanya memuat SUBSTR")
    p_play.add_argument("--debug", action="store_true", help="log tiap trigger dan estimasi latensi")
    p_play.add_argument("--script", default=None, metavar="EVENTS_JSON", help="mode offline: berkas skrip event")
    p_play.add_argument("--render", default=None, metavar="OUT_WAV", help="mode offline: tulis hasil ke WAV")
    p_play.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="timpa parameter")

    p_serve = sub.add_parser("serve", help="jalankan helper lokal untuk web app (YouTube + login)")
    p_serve.add_argument("--port", type=int, default=8765, help="port lokal (default: 8765)")
    p_serve.add_argument("--web-dir", default=None, help="folder web app yang disajikan (default: web/dist bila ada)")
    p_serve.add_argument("--cookies-from-browser", default=None, metavar="BROWSER", help="pakai cookie login YouTube dari browser (chrome, firefox, edge, brave, ...)")
    p_serve.add_argument("--cookies", default=None, metavar="FILE", help="pakai berkas cookies.txt (format Netscape)")
    p_serve.add_argument("--quiet", action="store_true", help="jangan cetak log permintaan")
    return parser


def _cmd_prepare(args: argparse.Namespace) -> int:
    from .prepare import prepare_song

    prepare_song(
        args.source,
        args.out,
        start=args.start,
        end=args.end,
        hpss=args.hpss,
        plot=args.plot,
        keep_source=args.keep_source,
        set_values=args.set,
    )
    return 0


def _cmd_edit(args: argparse.Namespace) -> int:
    from .edit import run_edit

    rest, set_values, render = _split_edit_tokens(list(args.edit_args))
    if render is not None and (not rest or rest[0].lower() != "preview"):
        raise NekonoError("opsi --render hanya dipakai dengan perintah preview")
    return run_edit(args.song, rest, set_values=set_values, render=render)


def _cmd_play(args: argparse.Namespace) -> int:
    from .play import run_play

    return run_play(args)


def _cmd_serve(args: argparse.Namespace) -> int:
    from .serve import run_serve

    return run_serve(
        port=args.port,
        web_dir=args.web_dir,
        cookies_from_browser=args.cookies_from_browser,
        cookies_file=args.cookies,
        quiet=args.quiet,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            return _cmd_prepare(args)
        if args.command == "edit":
            return _cmd_edit(args)
        if args.command == "play":
            return _cmd_play(args)
        if args.command == "serve":
            return _cmd_serve(args)
        parser.error(f"perintah tidak dikenal: {args.command}")
    except NekonoError as exc:
        print(f"nekono: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("nekono: dibatalkan", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
