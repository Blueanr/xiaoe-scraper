"""Stage the media segments of a finite HLS playlist for FFmpeg."""
from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from time import monotonic
from urllib.parse import urljoin, urlsplit

import aiohttp
from yarl import URL


DEFAULT_SEGMENTS = 4
MAX_SEGMENTS = 8
TOTAL_CONNECTIONS = 12


@dataclass
class MediaPlaylist:
    text: str
    files: list[tuple[str, str]]  # (local filename, original URL), in playlist order


def _remote(base: str, uri: str) -> str | None:
    if not uri or '{$' in uri or '"' in uri or '\\' in uri or any(c.isspace() for c in uri):
        return None
    try:
        url = urljoin(base, uri)
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username is not None:
        return None
    return url


def media_playlist(base: str, text: str) -> MediaPlaylist | None:
    """Rewrite supported VOD media playlists, leaving other formats to FFmpeg."""
    lines = [line.strip() for line in text.lstrip('\ufeff').splitlines() if line.strip()]
    if not lines or lines[0] != '#EXTM3U' or '#EXT-X-ENDLIST' not in lines:
        return None
    files = []
    output = []
    segments = 0
    for line in lines:
        if line.startswith('#EXT-X-KEY:') and line != '#EXT-X-KEY:METHOD=NONE':
            # Keep key handling in FFmpeg. Relative references need the original base.
            uri = re.search(r'(?:[:,])URI="([^"]+)"', line)
            if not uri or line.count('URI=') != 1 or 'KEYFORMAT=' in line:
                return None
            remote = _remote(base, uri[1])
            if not remote:
                return None
            line = line[:uri.start(1)] + remote + line[uri.end(1):]
        elif line.startswith('#EXT-X-MAP:'):
            uri = re.fullmatch(r'#EXT-X-MAP:URI="([^"]+)"', line)
            remote = _remote(base, uri[1]) if uri else None
            if not remote:
                return None
            name = f'init{len(files)}.mp4'
            files.append((name, remote))
            line = f'#EXT-X-MAP:URI="{name}"'
        elif line.startswith('#EXT-X-'):
            # Avoid treating ranges, gaps, master playlists or live updates as full files.
            if line not in ('#EXT-X-ENDLIST', '#EXT-X-DISCONTINUITY', '#EXT-X-INDEPENDENT-SEGMENTS',
                            '#EXT-X-KEY:METHOD=NONE') and not line.startswith((
                '#EXT-X-VERSION:', '#EXT-X-TARGETDURATION:', '#EXT-X-MEDIA-SEQUENCE:', '#EXT-X-ALLOW-CACHE:',
                '#EXT-X-DISCONTINUITY-SEQUENCE:', '#EXT-X-PROGRAM-DATE-TIME:', '#EXT-X-PLAYLIST-TYPE:',
            )):
                return None
        elif not line.startswith('#'):
            remote = _remote(base, line)
            if not remote:
                return None
            suffix = Path(urlsplit(remote).path).suffix.lower()
            if suffix not in ('.ts', '.m4s', '.mp4', '.aac'):
                return None
            line = f'seg{len(files)}{suffix}'
            files.append((line, remote))
            segments += 1
        output.append(line)
    if segments < 2 or sum(line.startswith('#EXTINF:') for line in lines) != segments:
        return None
    return MediaPlaylist('\n'.join(output) + '\n', files)


async def _fetch(session: aiohttp.ClientSession, url: str, path: Path) -> int:
    for attempt in range(3):
        try:
            # Don't normalize percent escapes or reorder signed query parameters.
            async with session.get(URL(url, encoded=True)) as response:
                if response.status in (408, 500, 502, 503, 504):
                    raise aiohttp.ClientPayloadError(f'HTTP {response.status}')
                if response.status != 200 or response.content_type == 'text/html':
                    raise RuntimeError(f'分片请求异常（HTTP {response.status}），请检查播放权限或调低并发。')
                size = 0
                with path.open('wb') as stream:
                    async for block in response.content.iter_chunked(128 * 1024):
                        size += stream.write(block)
                if not size:
                    raise aiohttp.ClientPayloadError('empty response')
                return size
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            if attempt == 2:
                raise RuntimeError(f'分片重试后仍失败（{type(exc).__name__}）') from None
            await asyncio.sleep(0.5 * 2 ** attempt)


async def stage_playlist(session: aiohttp.ClientSession, playlist: MediaPlaylist, folder: Path,
                         concurrency: int, log: Callable[[str], None]) -> Path:
    """Write a local playlist only after every file has finished successfully."""
    pending = iter(playlist.files)
    total = len(playlist.files)
    done = size = 0
    started = last_report = monotonic()
    log(f'共 {total} 个分片，最多并行下载 {min(total, concurrency)} 个')

    async def worker():
        nonlocal done, size, last_report
        for filename, url in pending:
            received = await _fetch(session, url, folder / filename)
            size += received
            done += 1
            now = monotonic()
            if now - last_report >= 5 or done == total:
                rate = size / (1024 ** 2) / max(now - started, 0.001)
                log(f'分片 {done}/{total}，平均 {rate:.2f} MiB/s')
                last_report = now

    tasks = [asyncio.create_task(worker()) for _ in range(min(total, concurrency))]
    try:
        await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    manifest = folder / 'local.m3u8'
    manifest.write_text(playlist.text, encoding='utf-8')
    return manifest
