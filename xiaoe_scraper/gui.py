"""Desktop front end for the course downloader."""
from __future__ import annotations

import asyncio
import os
import queue
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from urllib.parse import urlsplit

from playwright.async_api import async_playwright

from .browser import find_browser
from .downloader import DEFAULT_CONCURRENCY, MAX_CONCURRENCY, XiaoeDownloader
from .extractor import XiaoeExtractor
from .hls import DEFAULT_SEGMENTS, MAX_SEGMENTS, TOTAL_CONNECTIONS


BG = '#f3f6fb'
INK = '#192a43'
MUTED = '#586b84'
BLUE = '#2459d3'
RED = '#b42336'
FONT = 'Microsoft YaHei UI' if sys.platform == 'win32' else 'TkDefaultFont'


def course_link(link: str) -> str:
    link = link.strip()
    url = urlsplit(link)
    if url.scheme not in ('http', 'https') or not url.hostname or any(c.isspace() for c in link):
        raise ValueError('请填写完整的课程链接，以 https:// 或 http:// 开头。')
    return link


def output_folder(folder: str) -> Path:
    folder = folder.strip().strip('"')
    if not folder:
        raise ValueError('请选择视频保存目录。')
    return Path(folder).expanduser()


async def open_course(link):
    # Reuse the same session as the downloader when a CDP browser is running.
    async with async_playwright() as pw:
        try:
            browser = await pw.chromium.connect_over_cdp('http://localhost:9222', timeout=3500)
        except Exception as exc:
            if 'ECONNREFUSED' not in str(exc):
                raise RuntimeError('无法连接调试浏览器，请确认端口 9222 没有被其他程序占用。') from exc
            name, executable = find_browser()
            profile = Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'xiaoe-scraper' / name
            subprocess.Popen([executable, '--remote-debugging-port=9222', f'--user-data-dir={profile}',
                              '--no-first-run', link or 'about:blank'])
            return name
        page = await browser.contexts[0].new_page()
        if link:
            await page.goto(link, wait_until='commit', timeout=15000)
        await page.bring_to_front()
        return '已连接的调试浏览器'


def browser_worker(link, events):
    try:
        name = asyncio.run(open_course(link))
        events.put(('log', f'请在{name}中登录并确认课程可以播放，然后点击「开始下载」。'))
    except Exception as exc:
        events.put(('log', f'打开浏览器失败：{exc}'))
    finally:
        events.put(('browser', None))


async def download(link, folder, events, concurrency, segments):
    def log(message):
        events.put(('log', message))

    def progress(done, total):
        events.put(('progress', (done, total)))

    if not shutil.which('ffmpeg'):
        raise RuntimeError('找不到 FFmpeg，请先安装并将其加入 PATH。')
    folder.mkdir(parents=True, exist_ok=True)
    try:
        items = await XiaoeExtractor(link, log=log).extract()
        log(f'已提取 {len(items)} 个视频，保存至 {folder.resolve()}')
        progress(0, len(items))
        downloader = XiaoeDownloader(items, folder, concurrency=concurrency, segments=segments, log=log, progress=progress)
        return await downloader.download_all()
    except Exception as exc:
        if 'ECONNREFUSED' in str(exc) or 'connect_over_cdp' in str(exc):
            raise RuntimeError('无法连接调试浏览器。请点击「启动浏览器」，登录课程后重试。') from exc
        raise


def worker(link, folder, events, concurrency=DEFAULT_CONCURRENCY, segments=DEFAULT_SEGMENTS):
    # All Playwright and FFmpeg work stays on this thread. Only Tk reads events.
    async def run():
        loop = asyncio.get_running_loop()
        task = asyncio.current_task()
        events.put(('ready', lambda: loop.call_soon_threadsafe(task.cancel)))
        return await download(link, folder, events, concurrency, segments)

    try:
        stats = asyncio.run(run())
        result = '部分失败' if stats['failed'] else '已完成'
    except asyncio.CancelledError:
        result = '已停止'
    except Exception as exc:
        events.put(('log', f'任务失败：{exc}'))
        result = '任务失败'
    events.put(('end', result))


class App:
    def __init__(self, root):
        self.root = root
        root.title('小鹅通课程下载器')
        root.configure(bg=BG)
        root.minsize(640, 550)
        root.geometry('780x630')
        root.columnconfigure(0, weight=1)
        root.rowconfigure(2, weight=1)
        root.protocol('WM_DELETE_WINDOW', self.close)
        self.events = queue.Queue()
        self.running = self.closing = False
        self.cancel = None
        self.link = tk.StringVar()
        self.folder = tk.StringVar(value=str(Path.cwd() / 'videos'))
        self.status = tk.StringVar(value='等待开始')
        self.count = tk.StringVar()

        header = tk.Frame(root, bg=BG)
        header.grid(row=0, column=0, sticky='ew', padx=26, pady=(22, 16))
        tk.Label(header, text='小鹅通课程下载器', bg=BG, fg=INK,
                 font=(FONT, 17, 'bold')).pack(side='left')
        self.browser = self.button(header, '启动浏览器', self.open_browser)
        self.browser.pack(side='right')

        form = tk.Frame(root, bg='white', padx=20, pady=18)
        form.grid(row=1, column=0, sticky='ew', padx=26)
        form.columnconfigure(1, weight=1)
        self.url_entry = self.field(form, 0, '课程链接', self.link)
        self.path_entry = self.field(form, 1, '输出路径', self.folder)
        self.paste_btn = self.button(form, '粘贴链接', self.paste)
        self.paste_btn.grid(row=0, column=2, padx=(12, 0))
        self.browse_btn = self.button(form, '选择目录', self.browse)
        self.browse_btn.grid(row=1, column=2, padx=(12, 0))
        tk.Label(form, text='并发下载', font=(FONT, 10, 'bold'), bg='white', fg=INK).grid(
            row=2, column=0, sticky='w', pady=8)
        options = tk.Frame(form, bg='white')
        options.grid(row=2, column=1, columnspan=2, sticky='w')
        self.jobs = ttk.Combobox(options, state='readonly', width=4, font=(FONT, 11),
                                 values=list(range(1, MAX_CONCURRENCY + 1)))
        self.jobs.set(DEFAULT_CONCURRENCY)
        self.jobs.pack(side='left')
        tk.Label(options, text='个视频，每个视频', bg='white', fg=MUTED,
                 font=(FONT, 10)).pack(side='left', padx=10)
        self.segments = ttk.Combobox(options, state='readonly', width=4, font=(FONT, 11),
                                     values=list(range(1, MAX_SEGMENTS + 1)))
        self.segments.set(DEFAULT_SEGMENTS)
        self.segments.pack(side='left')
        tk.Label(options, text=f'个分片（总计最多 {TOTAL_CONNECTIONS} 个）', bg='white', fg=MUTED,
                 font=(FONT, 10)).pack(side='left', padx=10)
        self.start_btn = self.button(form, '开始下载', self.start, BLUE, 'white')
        self.start_btn.grid(row=3, column=0, columnspan=3, sticky='ew', pady=(12, 0))
        self.fields = [self.url_entry, self.path_entry, self.paste_btn, self.browse_btn, self.browser]

        panel = tk.Frame(root, bg='white', padx=20, pady=16)
        panel.grid(row=2, column=0, sticky='nsew', padx=26, pady=(16, 22))
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(2, weight=1)
        self.state_label = tk.Label(panel, textvariable=self.status, bg='white', fg=INK,
                                    font=(FONT, 11, 'bold'))
        self.state_label.grid(row=0, column=0, sticky='w')
        tk.Label(panel, textvariable=self.count, bg='white', fg=MUTED, font=(FONT, 10)).grid(row=0, column=1)
        self.bar = ttk.Progressbar(panel, mode='determinate')
        self.bar.grid(row=1, column=0, columnspan=2, sticky='ew', pady=(10, 12))
        self.log = tk.Text(panel, wrap='word', height=5, width=1, bg='#f6f8fc', fg=INK,
                           borderwidth=0, padx=12, pady=8, font=(FONT, 10), spacing3=4, state='disabled')
        self.log.grid(row=2, column=0, columnspan=2, sticky='nsew')
        scroll = ttk.Scrollbar(panel, command=self.log.yview)
        scroll.grid(row=2, column=2, sticky='ns')
        self.log.configure(yscrollcommand=scroll.set)
        self.button(panel, '打开输出目录', self.open_folder).grid(row=3, column=0, sticky='w', pady=(12, 0))
        self.button(panel, '清空日志', self.clear).grid(row=3, column=1, columnspan=2, sticky='e', pady=(12, 0))
        self.write('点击「启动浏览器」登录课程。默认使用 Edge，已连接调试浏览器时可直接开始。')
        self.url_entry.focus_set()
        root.after(100, self.drain)

    @staticmethod
    def button(parent, text, command, bg='#eaf0fd', fg=BLUE):
        return tk.Button(parent, text=text, command=command, bg=bg, fg=fg, relief='flat',
                         activebackground='#d6e3ff', activeforeground=INK, cursor='hand2',
                         font=(FONT, 10, 'bold'), padx=14, pady=7, borderwidth=0)

    @staticmethod
    def field(parent, row, label, variable):
        tk.Label(parent, text=label, font=(FONT, 10, 'bold'), bg='white', fg=INK).grid(
            row=row, column=0, padx=(0, 14), sticky='w')
        entry = tk.Entry(parent, textvariable=variable, font=(FONT, 11), relief='flat',
                         fg=INK, highlightthickness=1, highlightbackground='#cbd5e5', highlightcolor=BLUE)
        entry.grid(row=row, column=1, sticky='ew', ipady=7, pady=6)
        return entry

    def write(self, text):
        self.log.configure(state='normal')
        self.log.insert('end', f'{datetime.now():%H:%M:%S}   {text}\n')
        self.log.see('end')
        self.log.configure(state='disabled')

    def clear(self):
        self.log.configure(state='normal')
        self.log.delete('1.0', 'end')
        self.log.configure(state='disabled')

    def paste(self):
        try:
            self.link.set(self.root.clipboard_get().strip())
        except tk.TclError:
            self.write('剪贴板中没有文本，请先复制课程链接。')

    def browse(self):
        path = filedialog.askdirectory(parent=self.root, title='选择视频保存目录', initialdir=self.folder.get())
        if path:
            self.folder.set(str(Path(path)))

    def open_folder(self):
        try:
            path = output_folder(self.folder.get())
            path.mkdir(parents=True, exist_ok=True)
            if sys.platform == 'win32':
                os.startfile(path)
            else:
                subprocess.Popen(['open' if sys.platform == 'darwin' else 'xdg-open', str(path.resolve())])
        except (ValueError, OSError) as exc:
            self.write(f'打开目录失败：{exc}')

    def open_browser(self):
        try:
            link = self.link.get().strip()
            if link:
                course_link(link)
            self.browser.configure(state='disabled')
            self.start_btn.configure(state='disabled')
            threading.Thread(target=browser_worker, args=(link, self.events), daemon=True).start()
        except ValueError as exc:
            self.write(str(exc))

    def start(self):
        if self.running:
            return
        try:
            link = course_link(self.link.get())
            folder = output_folder(self.folder.get())
        except ValueError as exc:
            self.write(str(exc))
            return
        self.running = True
        concurrency = int(self.jobs.get())
        segments = int(self.segments.get())
        self.jobs.configure(state='disabled')
        self.segments.configure(state='disabled')
        for field in self.fields:
            field.configure(state='disabled')
        self.start_btn.configure(text='停止下载', bg=RED, command=self.stop, state='disabled')
        self.state_label.configure(fg=BLUE)
        self.status.set('正在提取课程目录…')
        self.count.set('')
        self.bar.configure(mode='indeterminate', value=0)
        self.bar.start(15)
        threading.Thread(target=worker, args=(link, folder, self.events, concurrency, segments), daemon=True).start()

    def stop(self):
        if self.cancel:
            try:
                self.cancel()
            except RuntimeError:  # Worker already finished; its final event is queued.
                pass
            self.cancel = None
            self.status.set('正在停止…')
            self.start_btn.configure(state='disabled')

    def close(self):
        if not self.running:
            self.root.destroy()
        elif messagebox.askyesno('退出', '停止当前任务并退出？已下载完成的视频会保留。', parent=self.root):
            self.closing = True
            self.stop()

    def drain(self):
        while not self.events.empty():
            kind, data = self.events.get_nowait()
            if kind == 'log':
                self.write(data)
            elif kind == 'browser':
                self.browser.configure(state='normal')
                self.start_btn.configure(state='normal')
            elif kind == 'ready':
                self.cancel = data
                self.start_btn.configure(state='normal')
                if self.closing:
                    self.stop()
            elif kind == 'progress':
                done, total = data
                if self.cancel:
                    self.status.set('正在下载')
                self.count.set(f'已处理 {done} / {total} 个视频')
                self.bar.stop()
                self.bar.configure(mode='determinate', maximum=total, value=done)
            elif kind == 'end':
                self.running = False
                self.cancel = None
                if self.closing:
                    self.root.destroy()
                    return
                if str(self.bar['mode']) == 'indeterminate':
                    self.bar.stop()
                    self.bar.configure(mode='determinate', value=0)
                self.status.set(data)
                self.state_label.configure(fg=RED if '失败' in data else INK)
                if data == '已停止':
                    self.write('已停止，已完成的视频会保留。')
                self.start_btn.configure(text='开始下载', bg=BLUE, command=self.start, state='normal')
                self.jobs.configure(state='readonly')
                self.segments.configure(state='readonly')
                for field in self.fields:
                    field.configure(state='normal')
        self.root.after(100, self.drain)


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == '__main__':
    main()
