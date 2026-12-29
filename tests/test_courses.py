import asyncio
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, Mock, patch

from playwright.async_api import async_playwright

from xiaoe_scraper.browser import find_browser
from xiaoe_scraper.downloader import XiaoeDownloader, is_playlist
from xiaoe_scraper.extractor import XiaoeExtractor, video_url


class VideoTests(unittest.TestCase):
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
