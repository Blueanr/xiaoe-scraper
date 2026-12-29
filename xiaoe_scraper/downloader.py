"""
Video downloader — captures m3u8 URLs from the browser
and downloads via ffmpeg immediately (before signed URLs expire).
"""
from __future__ import annotations

import asyncio
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urlsplit

import aiohttp
from playwright.async_api import async_playwright, BrowserContext, Error as PlaywrightError, TimeoutError as PlaywrightTimeout

from .hls import DEFAULT_SEGMENTS, MAX_SEGMENTS, TOTAL_CONNECTIONS, media_playlist, stage_playlist

if sys.platform == "win32" and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DEFAULT_CONCURRENCY = 3
MAX_CONCURRENCY = 6


def is_playlist(url: str) -> bool:
    # Segment names can also contain '.m3u8', e.g. main.m3u8_148.ts.
    return urlsplit(url).path.lower().endswith('.m3u8')


def sanitize_filename(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|]', "-", name)
    return re.sub(r"\s+", " ", name).strip()


class XiaoeDownloader:
    """Download a list of course videos via CDP + ffmpeg."""

    def __init__(
        self,
        items: list[dict],
        output_dir: str | Path,
        cdp_url: str = "http://localhost:9222",
        concurrency: int = DEFAULT_CONCURRENCY,
        log: Callable[[str], None] = print,
        progress: Callable[[int, int], None] | None = None,
        segments: int = DEFAULT_SEGMENTS,
    ):
        self.items = items
        self.output_dir = Path(output_dir)
        self.cdp_url = cdp_url
        if not isinstance(concurrency, int) or not 1 <= concurrency <= MAX_CONCURRENCY:
            raise ValueError(f'并发数必须是 1 到 {MAX_CONCURRENCY} 之间的整数。')
        self.concurrency = concurrency
        if not isinstance(segments, int) or not 1 <= segments <= MAX_SEGMENTS:
            raise ValueError(f'分片并发数必须是 1 到 {MAX_SEGMENTS} 之间的整数。')
        self.segments = segments
        self.log = log
        self.progress = progress

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------

    async def download_all(self) -> dict:
        """Download every video.  Returns {success, failed, skipped}."""
        self.output_dir.mkdir(parents=True, exist_ok=True)

        async with async_playwright() as pw:
            browser = await pw.chromium.connect_over_cdp(self.cdp_url)
            ctx = browser.contexts[0] if browser.contexts else await browser.new_context()
            return await self._download_items(ctx)

    async def _download_items(self, ctx: BrowserContext) -> dict:
        stats = {'success': 0, 'failed': 0, 'skipped': 0}
        total = len(self.items)
        if not total:
            return stats
        started = monotonic()
        slots = min(self.concurrency, total)
        self.log(f'共 {total} 个视频，同时下载最多 {slots} 个视频，每个视频最多 {self.segments} 个并发分片。')
        # Workers share one event loop. Only open one player at a time in the
        # signed-in browser; release the lock before starting each FFmpeg job.
        player = asyncio.Lock()
        pending = enumerate(self.items, start=1)

        async def worker(session):
            for index, item in pending:
                result = await self._download_one(ctx, player, session, index, item)
                stats[result] += 1
                if self.progress:
                    self.progress(sum(stats.values()), total)

        async with aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(limit=TOTAL_CONNECTIONS),
            timeout=aiohttp.ClientTimeout(total=90, sock_connect=10, sock_read=30),
            cookie_jar=aiohttp.DummyCookieJar(),
        ) as session:
            tasks = [asyncio.create_task(worker(session)) for _ in range(slots)]
            try:
                await asyncio.gather(*tasks)
            finally:
                # Drain every worker before disconnecting the shared CDP session.
                for task in tasks:
                    if not task.done():
                        task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

        self.log(f"下载结束：成功 {stats['success']}，失败 {stats['failed']}，"
                 f"跳过 {stats['skipped']}，耗时 {monotonic() - started:.1f} 秒")
        return stats

    async def _download_one(self, ctx: BrowserContext, player: asyncio.Lock, session: aiohttp.ClientSession,
                            index: int, item: dict) -> str:
        name = item.get('name') or f'video_{index}'
        label = f'[{index}/{len(self.items)}] {name}'
        try:
            out = self.output_dir / f'{index:02d}_{sanitize_filename(name)}.mp4'
            if out.is_file() and out.stat().st_size:
                self.log(f'{label}（已存在，跳过）')
                return 'skipped'
            if not item.get('video_url'):
                raise ValueError('清单缺少 video_url，请重新提取课程目录。')
            async with player:
                self.log(f'{label} 正在获取播放列表…')
                url, text = await self._get_playlist(ctx, item['video_url'])

            def log(message):
                self.log(f'{label} {message}')

            playlist = media_playlist(url, text) if self.segments > 1 else None
            if playlist is None:
                log('使用 FFmpeg 直接下载' if self.segments == 1 else '该播放列表不支持分片并发，使用 FFmpeg 直接下载')
                ok = await self._ffmpeg(url, out, log)
            else:
                started = monotonic()
                with TemporaryDirectory(dir=self.output_dir, prefix='.hls-') as folder:
                    manifest = await stage_playlist(session, playlist, Path(folder), self.segments, log)
                    log('分片已下载，正在封装 MP4…')
                    ok = await self._ffmpeg(str(manifest.resolve()), out, log, started=started)
            return 'success' if ok else 'failed'
        except PlaywrightTimeout:
            self.log(f'{label} 未加载播放列表，请检查网络并确认当前账号能播放此视频。')
        except Exception as exc:
            self.log(f'{label} 下载失败：{exc}')
        return 'failed'

    # ------------------------------------------------------------------
    # internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    async def _get_playlist(ctx: BrowserContext, url: str) -> tuple[str, str]:
        page = await ctx.new_page()
        try:
            async with page.expect_response(
                lambda response: response.ok and response.request.method == 'GET' and is_playlist(response.url),
                timeout=30000,
            ) as playlist:
                await page.goto(url, wait_until='domcontentloaded', timeout=30000)
            response = await playlist.value
            try:
                text = await asyncio.wait_for(response.text(), timeout=10)
            except (PlaywrightError, asyncio.TimeoutError, UnicodeError):
                text = ''  # FFmpeg can still fetch the original playlist directly.
            return response.url, text
        finally:
            await page.close()

    @staticmethod
    async def _ffmpeg(m3u8_url: str, output_path: Path, log=print, *, started=None) -> bool:
        partial = output_path.with_suffix('.part.mp4')
        if started is None:
            started = monotonic()
        protocols = 'http,https,tcp,tls,crypto,httpproxy'
        if Path(m3u8_url).is_absolute():
            protocols += ',file'
        cmd = [
            "ffmpeg", "-y", "-nostdin", "-loglevel", "error",
            "-protocol_whitelist", protocols,
            "-i", m3u8_url,
            "-c", "copy",
            "-bsf:a", "aac_adtstoasc",
            str(partial),
        ]
        try:
            process = await asyncio.create_subprocess_exec(
                *cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
            try:
                _, stderr = await asyncio.wait_for(process.communicate(), timeout=3600)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                if process.returncode is None:
                    process.kill()
                await process.communicate()
                raise
            if process.returncode == 0 and partial.stat().st_size:
                partial.replace(output_path)
                size_mb = output_path.stat().st_size / (1024 * 1024)
                elapsed = max(monotonic() - started, 0.001)
                log(f'下载完成：{size_mb:.1f} MiB，耗时 {elapsed:.1f} 秒，平均 {size_mb / elapsed:.2f} MiB/s')
                return True
            error = stderr.decode('utf-8', errors='replace')
            err_lines = re.sub(r'https?://\S+', '[URL]', error).strip().split("\n")[-3:]
            log(f"下载失败：{' | '.join(err_lines)}")
            return False
        except asyncio.TimeoutError:
            log("下载失败：超时（超过 1 小时）")
            return False
        except Exception as exc:
            log(f"下载失败：{exc}")
            return False
        finally:
            partial.unlink(missing_ok=True)
