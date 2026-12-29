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
from urllib.parse import urlsplit

from playwright.async_api import async_playwright, BrowserContext, TimeoutError as PlaywrightTimeout

if sys.platform == "win32" and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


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
        concurrency: int = 1,
        log: Callable[[str], None] = print,
        progress: Callable[[int, int], None] | None = None,
    ):
        self.items = items
        self.output_dir = Path(output_dir)
        self.cdp_url = cdp_url
        self.concurrency = concurrency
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
            stats = {"success": 0, "failed": 0, "skipped": 0}

            for i, item in enumerate(self.items):
                name = item.get("name", f"video_{i + 1}")
                title = sanitize_filename(name)
                fname = f"{i + 1:02d}_{title}.mp4"
                out = self.output_dir / fname

                label = f"[{i + 1}/{len(self.items)}] {name}"
                try:
                    if out.is_file() and out.stat().st_size:
                        self.log(f"{label}（已存在，跳过）")
                        stats['skipped'] += 1
                        continue
                    self.log(label)
                    if not item.get('video_url'):
                        raise ValueError('清单缺少 video_url，请重新提取课程目录。')
                    playlist = await self._get_playlist(ctx, item['video_url'])
                    ok = await self._ffmpeg(playlist, out, self.log)
                    stats['success' if ok else 'failed'] += 1
                except PlaywrightTimeout:
                    self.log('下载失败：未加载播放列表，请检查网络并确认当前账号能在 Chrome 中播放此视频。')
                    stats['failed'] += 1
                except Exception as exc:
                    self.log(f"{label} 下载失败：{exc}")
                    stats["failed"] += 1
                finally:
                    if self.progress:
                        self.progress(sum(stats.values()), len(self.items))

            self.log(
                f"下载结束：成功 {stats['success']}，失败 {stats['failed']}，跳过 {stats['skipped']}"
            )
            return stats

    # ------------------------------------------------------------------
    # internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    async def _get_playlist(ctx: BrowserContext, url: str) -> str:
        page = await ctx.new_page()
        try:
            async with page.expect_response(
                lambda response: response.ok and response.request.method == 'GET' and is_playlist(response.url),
                timeout=30000,
            ) as playlist:
                await page.goto(url, wait_until='domcontentloaded', timeout=30000)
            return (await playlist.value).url
        finally:
            await page.close()

    @staticmethod
    async def _ffmpeg(m3u8_url: str, output_path: Path, log=print) -> bool:
        partial = output_path.with_suffix('.part.mp4')
        cmd = [
            "ffmpeg", "-y", "-nostdin", "-loglevel", "error",
            "-protocol_whitelist",
            "file,http,https,tcp,tls,crypto,httpproxy",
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
                log(f"下载完成：{size_mb:.1f} MB")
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
