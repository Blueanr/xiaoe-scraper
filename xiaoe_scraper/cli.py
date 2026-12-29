"""
CLI entry point for xiaoe-scraper.

Usage:
  python -m xiaoe_scraper extract URL [--password X] [--out items.json]
  python -m xiaoe_scraper download items.json --out ./videos/
  python -m xiaoe_scraper all URL --password X --out ./videos/
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from . import __version__
from .extractor import ExtractionError, XiaoeExtractor
from .downloader import DEFAULT_CONCURRENCY, MAX_CONCURRENCY, XiaoeDownloader
from .hls import DEFAULT_SEGMENTS, MAX_SEGMENTS


def main():
    parser = argparse.ArgumentParser(
        description=f"xiaoe-scraper v{__version__} — one-click course video scraper"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # ---- extract ----
    ext = sub.add_parser("extract", help="extract course metadata from Edge or Chrome")
    ext.add_argument("url", help="course / column page URL")
    ext.add_argument("--password", "-p", default="", help="password to unlock the course")
    ext.add_argument("--out", "-o", default="items.json", help="output JSON path")

    # ---- download ----
    dl = sub.add_parser("download", help="download videos from an items.json file")
    dl.add_argument("items_json", help="path to items.json")
    dl.add_argument("--out", "-o", default="./videos", help="output directory")

    # ---- all ----
    al = sub.add_parser("all", help="extract + download in one shot")
    al.add_argument("url", help="course page URL")
    al.add_argument("--password", "-p", default="", help="course password")
    al.add_argument("--out", "-o", default="./videos", help="output directory")
    for command in (ext, dl, al):
        command.add_argument("--cdp", default="http://localhost:9222", help="Edge or Chrome CDP endpoint")
    for command in (dl, al):
        command.add_argument('-j', '--concurrency', type=int, choices=range(1, MAX_CONCURRENCY + 1),
                             default=DEFAULT_CONCURRENCY, help='同时下载的视频数（默认 %(default)s）')
        command.add_argument('-s', '--segments', type=int, choices=range(1, MAX_SEGMENTS + 1),
                             default=DEFAULT_SEGMENTS, help='每个视频的并发分片数（默认 %(default)s，1 为 FFmpeg 直下）')

    args = parser.parse_args()

    commands = {"extract": _cmd_extract, "download": _cmd_download, "all": _cmd_all}
    try:
        asyncio.run(commands[args.command](args))
    except ExtractionError as exc:
        parser.exit(1, f"[extract] {exc}\n")


async def _cmd_extract(args):
    ext = XiaoeExtractor(args.url, password=args.password, cdp_url=args.cdp)
    items = await ext.extract()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved {len(items)} items to {out}")


async def _cmd_download(args):
    items = json.loads(Path(args.items_json).read_text(encoding="utf-8"))
    await _download(args, items)


async def _cmd_all(args):
    ext = XiaoeExtractor(args.url, password=args.password, cdp_url=args.cdp)
    items = await ext.extract()
    print(f"\n已提取 {len(items)} 个视频，开始下载至 {Path(args.out).resolve()}\n", flush=True)
    await _download(args, items)


async def _download(args, items):
    if not items:
        raise ExtractionError('课程列表为空，请重新提取。')
    dl = XiaoeDownloader(items, args.out, cdp_url=args.cdp, concurrency=args.concurrency, segments=args.segments)
    stats = await dl.download_all()
    if stats['failed']:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
