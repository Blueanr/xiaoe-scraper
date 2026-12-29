import asyncio
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from aiohttp import web
from aiohttp.test_utils import TestServer

from xiaoe_scraper.downloader import XiaoeDownloader
from xiaoe_scraper.hls import MAX_SEGMENTS, media_playlist


PLAYLIST = '''#EXTM3U
#EXT-X-TARGETDURATION:2
#EXT-X-MEDIA-SEQUENCE:12
#EXTINF:2,
first.ts?sig=x%2Fy+z
#EXTINF:2,
second.ts
#EXT-X-DISCONTINUITY
#EXTINF:2,
third.ts
#EXT-X-ENDLIST
'''


class PlaylistTests(unittest.TestCase):
    def test_segment_bounds(self):
        for invalid in (0, MAX_SEGMENTS + 1, 1.5):
            with self.assertRaises(ValueError):
                XiaoeDownloader([], '.', segments=invalid)

    def test_map_and_relative_addresses(self):
        base = 'https://example.org/lessons/main.m3u8?token=abc'
        text = PLAYLIST.replace('.ts', '.m4s').replace(
            '#EXT-X-MEDIA-SEQUENCE:12', '#EXT-X-MEDIA-SEQUENCE:12\n#EXT-X-MAP:URI="../init.mp4"')
        playlist = media_playlist(base, text)
        self.assertEqual(playlist.files[0], ('init0.mp4', 'https://example.org/init.mp4'))
        self.assertEqual(playlist.files[1], ('seg1.m4s', 'https://example.org/lessons/first.m4s?sig=x%2Fy+z'))
        self.assertIn('#EXT-X-MAP:URI="init0.mp4"', playlist.text)
        self.assertIn('#EXT-X-MEDIA-SEQUENCE:12', playlist.text)
        self.assertIn('#EXT-X-DISCONTINUITY', playlist.text)

    def test_unsupported_playlists_use_direct_mode(self):
        for text in ('', '#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=300\nlow.m3u8',
                     PLAYLIST.replace('#EXT-X-ENDLIST', ''),
                     PLAYLIST.replace('second.ts', '#EXT-X-BYTERANGE:200@10\nsecond.ts'),
                     PLAYLIST.replace('second.ts', 'file:///tmp/example.ts')):
            self.assertIsNone(media_playlist('https://example.org/main.m3u8', text))


class SegmentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.dl = XiaoeDownloader([{'name': 'test', 'video_url': 'page'}], self.folder,
                                  segments=2, log=lambda _: None)

    async def test_parallel_requests_and_ordered_merge(self):
        waiting = asyncio.Event()
        arrivals = []
        requests = []

        async def handler(request):
            requests.append(request.raw_path)
            if request.path == '/first.ts':
                await waiting.wait()
            elif request.path == '/second.ts':
                waiting.set()
            arrivals.append(request.path)
            return web.Response(body=request.path.encode())

        app = web.Application()
        app.router.add_get('/{file}', handler)
        merged = []

        async def merge(manifest, out, log, **kwargs):
            path = Path(manifest)
            merged.extend((path.parent / line).read_text() for line in path.read_text().splitlines()
                          if not line.startswith('#'))
            return True

        async with TestServer(app) as server:
            source = (str(server.make_url('/main.m3u8')), PLAYLIST)
            with patch.object(self.dl, '_get_playlist', return_value=source), patch.object(self.dl, '_ffmpeg', merge):
                stats = await asyncio.wait_for(self.dl._download_items(None), 5)
        self.assertIn('/first.ts?sig=x%2Fy+z', requests)
        self.assertLess(arrivals.index('/second.ts'), arrivals.index('/first.ts'))
        self.assertEqual(merged, ['/first.ts', '/second.ts', '/third.ts'])
        self.assertEqual(stats['success'], 1)
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_segment_failure_cancels_siblings_and_cleans_files(self):
        ready = asyncio.Event()
        stopped = asyncio.Event()

        async def fetch(session, url, path):
            if 'first.ts' in url:
                await ready.wait()
                raise RuntimeError('test failure')
            path.write_bytes(b'partial')
            ready.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        source = ('https://example.org/test.m3u8', PLAYLIST)
        with patch.object(self.dl, '_get_playlist', return_value=source), \
                patch('xiaoe_scraper.hls._fetch', fetch), patch.object(self.dl, '_ffmpeg') as merge:
            stats = await asyncio.wait_for(self.dl._download_items(None), 5)
        self.assertTrue(stopped.is_set())
        merge.assert_not_called()
        self.assertEqual(stats['failed'], 1)
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_retry_only_transient_failures(self):
        requests = []

        async def handler(request):
            requests.append(request.path)
            if request.path == '/first.ts' and requests.count(request.path) == 1:
                return web.Response(status=503)
            if request.path == '/third.ts':
                return web.Response(status=403)
            return web.Response(body=b'segment')

        app = web.Application()
        app.router.add_get('/{file}', handler)
        async with TestServer(app) as server:
            source = (str(server.make_url('/main.m3u8')), PLAYLIST.replace('third.ts', 'last.ts'))
            with patch.object(self.dl, '_get_playlist', return_value=source), \
                    patch.object(self.dl, '_ffmpeg', return_value=True):
                stats = await self.dl._download_items(None)
            self.assertEqual(stats['success'], 1)
            self.assertEqual(requests.count('/first.ts'), 2)
            self.assertEqual(requests.count('/second.ts'), 1)
            with patch.object(self.dl, '_get_playlist', return_value=(source[0], PLAYLIST)), \
                    patch.object(self.dl, '_ffmpeg') as merge:
                stats = await self.dl._download_items(None)
            self.assertEqual(stats['failed'], 1)
            self.assertEqual(requests.count('/third.ts'), 1)
            merge.assert_not_called()
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_stop_removes_inflight_files(self):
        ready = asyncio.Event()
        stopped = []

        async def fetch(session, url, path):
            path.write_bytes(b'partial')
            if len(list(path.parent.glob('*.ts'))) == 2:
                ready.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.append(path)

        source = ('https://example.org/test.m3u8', PLAYLIST)
        with patch.object(self.dl, '_get_playlist', return_value=source), \
                patch('xiaoe_scraper.hls._fetch', fetch), patch.object(self.dl, '_ffmpeg') as merge:
            task = asyncio.create_task(self.dl._download_items(None))
            await asyncio.wait_for(ready.wait(), 5)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertEqual(len(stopped), 2)
        merge.assert_not_called()
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_direct_mode_does_not_stage_segments(self):
        self.dl.segments = 1
        url = 'https://example.org/test.m3u8'
        with patch.object(self.dl, '_get_playlist', return_value=(url, PLAYLIST)), \
                patch.object(self.dl, '_ffmpeg', new_callable=AsyncMock) as merge:
            await self.dl._download_items(None)
        self.assertEqual(merge.await_args.args[0], url)
