import asyncio
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch

from playwright.async_api import async_playwright

from xiaoe_scraper.browser import find_browser
from xiaoe_scraper.downloader import MAX_CONCURRENCY, XiaoeDownloader, is_playlist
from xiaoe_scraper.extractor import XiaoeExtractor, video_url


class VideoTests(unittest.TestCase):
    def test_concurrency_bounds(self):
        for invalid in (0, -1, MAX_CONCURRENCY + 1, 1.5):
            with self.assertRaises(ValueError):
                XiaoeDownloader([], '.', concurrency=invalid)

    def test_playlist_ignores_segments_and_query_strings(self):
        self.assertTrue(is_playlist('https://cdn.example/main.m3u8?token=123'))
        self.assertFalse(is_playlist('https://cdn.example/main.m3u8_148.ts'))
        self.assertFalse(is_playlist('https://cdn.example/log?src=main.m3u8'))

    def test_column_links_use_current_shop(self):
        self.assertEqual(
            video_url('https://shop.example/p/course/column/p_123?share=abc#tab', 'v_1'),
            'https://shop.example/p/course/video/v_1?product_id=p_123',
        )


class DownloadTests(unittest.IsolatedAsyncioTestCase):
    async def test_bounded_parallel_downloads_keep_numbering_and_progress(self):
        items = [dict(name=f'lesson{i}', video_url=str(i)) for i in range(1, 7)]
        progress = []
        active = set()
        peak = 0
        two_started = asyncio.Event()

        async def fetch(url, output, log):
            nonlocal peak
            active.add(url)
            peak = max(peak, len(active))
            if len(active) == 2:
                two_started.set()
            await two_started.wait()
            await asyncio.sleep(0)
            active.remove(url)
            if url == '3':
                raise OSError('test failure')
            output.write_text(url)
            return True

        with TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / '02_lesson2.mp4').write_text('existing')
            dl = XiaoeDownloader(items, folder, concurrency=2, log=lambda _: None,
                                 progress=lambda done, total: progress.append((done, total)))
            with patch.object(dl, '_get_playlist', side_effect=lambda ctx, url: (url, '')) as playlists, \
                    patch.object(dl, '_ffmpeg', fetch):
                stats = await asyncio.wait_for(dl._download_items(None), timeout=3)
            self.assertEqual(peak, 2)
            self.assertEqual(stats, {'success': 4, 'failed': 1, 'skipped': 1})
            self.assertEqual(playlists.await_count, 5)
            self.assertEqual(progress, [(i, 6) for i in range(1, 7)])
            self.assertEqual((folder / '02_lesson2.mp4').read_text(), 'existing')
            for i in (1, 4, 5, 6):
                self.assertEqual((folder / f'{i:02d}_lesson{i}.mp4').read_text(), str(i))

    async def test_stop_cancels_all_workers_and_leaves_queue_untouched(self):
        started, stopped = [], []
        ready = asyncio.Event()

        async def fetch(url, output, log):
            started.append(url)
            if len(started) == 3:
                ready.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.append(url)

        with TemporaryDirectory() as directory:
            items = [dict(name='lesson', video_url=str(i)) for i in range(8)]
            dl = XiaoeDownloader(items, directory, concurrency=3, log=lambda _: None)
            with patch.object(dl, '_get_playlist', side_effect=lambda ctx, url: (url, '')), \
                    patch.object(dl, '_ffmpeg', fetch):
                task = asyncio.create_task(dl._download_items(None))
                await asyncio.wait_for(ready.wait(), timeout=3)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            self.assertEqual(started, ['0', '1', '2'])
            self.assertCountEqual(stopped, started)

    async def test_failed_download_does_not_leave_completed_file(self):
        with TemporaryDirectory() as directory, patch('asyncio.create_subprocess_exec') as run:
            output = Path(directory) / 'lesson.mp4'
            partial = output.with_suffix('.part.mp4')
            partial.write_bytes(b'incomplete')
            run.return_value.returncode = 1
            run.return_value.communicate = AsyncMock(return_value=(None, b'error'))
            self.assertFalse(await XiaoeDownloader._ffmpeg('https://cdn.example/main.m3u8', output, lambda _: None))
            self.assertFalse(output.exists())
            self.assertFalse(partial.exists())

    async def test_cancel_stops_ffmpeg_and_removes_partial(self):
        with TemporaryDirectory() as directory, patch('asyncio.create_subprocess_exec') as run:
            output = Path(directory) / 'lesson.mp4'
            partial = output.with_suffix('.part.mp4')
            partial.write_bytes(b'incomplete')
            process = run.return_value
            process.returncode = None
            process.kill = Mock()
            process.communicate = AsyncMock(side_effect=[asyncio.CancelledError(), (None, b'')])
            with self.assertRaises(asyncio.CancelledError):
                await XiaoeDownloader._ffmpeg('https://cdn.example/main.m3u8', output)
            process.kill.assert_called_once()
            self.assertFalse(output.exists())
            self.assertFalse(partial.exists())


class CatalogTests(unittest.IsolatedAsyncioTestCase):
    async def test_ecourse_expands_chapters_and_filters_nonvideo_and_duplicates(self):
        url = 'https://shop.example/p/course/ecourse/course_1'
        async with async_playwright() as pw:
            _, executable = find_browser()
            browser = await pw.chromium.launch(executable_path=executable)
            page = await browser.new_page()
            await page.route('**/*', lambda route: route.fulfill(content_type='text/html', body='''
                <div class="catalog_box">
                  <div class="chapter_box"><button class="chapter_info">Open</button></div>
                  <div class="chapter_box"><button class="chapter_info">Open</button></div>
                </div>
                <script>
                const video = {resource_type: 3, resource_id: 'v_1', resource_title: 'Lesson',
                               course_id: 'course_1', sub_course_id: 'sub_1', unlock_state: 1};
                const data = [[video, {...video, resource_type: 51, resource_id: 'd_1'}],
                              [video, {...video, resource_id: 'v_2', unlock_state: 0}]];
                document.querySelector('.catalog_box').__vue__ = {catalogListTotal: 2};
                document.querySelectorAll('.chapter_box').forEach((el, i) => {
                    el.__vue__ = {chapterItem: {section_num: 2}, isShowSecitonsList: i === 1,
                                  chapterChildren: i === 1 ? data[i] : []};
                    el.querySelector('button').onclick = () => {
                        setTimeout(() => el.__vue__.chapterChildren = data[i], 20);
                    };
                });
                </script>
            '''))
            await page.goto(url)
            items = await XiaoeExtractor(url)._extract_ecourse(page)
            self.assertEqual(items, [{
                'id': 'v_1', 'name': 'Lesson',
                'video_url': 'https://shop.example/p/course/video/v_1?product_id=course_1&course_id=course_1&sub_course_id=sub_1',
            }])
            await browser.close()
