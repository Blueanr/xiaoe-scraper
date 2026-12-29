import asyncio
import queue
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from xiaoe_scraper.browser import find_browser
from xiaoe_scraper.gui import course_link, output_folder, worker


class BrowserTests(unittest.TestCase):
    @patch('xiaoe_scraper.browser._locate', return_value='msedge.exe')
    def test_prefer_edge(self, locate):
        self.assertEqual(find_browser(), ('Edge', 'msedge.exe'))
        self.assertEqual(locate.call_count, 1)
        self.assertEqual(locate.call_args.args[0], 'msedge.exe')

    def test_chrome_fallback(self):
        with patch('xiaoe_scraper.browser._locate', side_effect=[None, 'chrome.exe']):
            self.assertEqual(find_browser(), ('Chrome', 'chrome.exe'))

    def test_missing_browsers(self):
        with patch('xiaoe_scraper.browser._locate', return_value=None):
            with self.assertRaises(FileNotFoundError):
                find_browser()


class GuiTests(unittest.TestCase):
    def test_fields(self):
        self.assertEqual(course_link('  https://shop.example/course  '), 'https://shop.example/course')
        self.assertEqual(output_folder('"my videos/课程"'), Path('my videos/课程'))
        for link in ('', 'file:///test', 'https://', 'https://a b'):
            with self.assertRaises(ValueError):
                course_link(link)
        with self.assertRaises(ValueError):
            output_folder('  ')

    def test_stop_worker(self):
        async def wait(*_):
            await asyncio.Event().wait()

        with patch('xiaoe_scraper.gui.download', wait):
            events = queue.Queue()
            thread = threading.Thread(target=worker, args=('https://shop.example/', Path('.'), events), daemon=True)
            thread.start()
            kind, cancel = events.get(timeout=5)
            self.assertEqual(kind, 'ready')
            cancel()
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
            self.assertEqual(events.get_nowait(), ('end', '已停止'))
