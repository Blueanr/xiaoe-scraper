"""Locate Google Chrome without installing or launching a browser."""
import os
import shutil
import sys
from pathlib import Path


def find_chrome() -> str:
    if sys.platform == 'win32':
        import winreg

        key = r'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe'
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, key) as entry:
                    value = winreg.QueryValueEx(entry, None)[0]
                path = Path(os.path.expandvars(value.strip('"')))
                if path.is_file():
                    return str(path)
            except OSError:
                continue
        for var in ('ProgramFiles', 'LOCALAPPDATA', 'ProgramFiles(x86)'):
            if var in os.environ:
                path = Path(os.environ[var]) / 'Google/Chrome/Application/chrome.exe'
                if path.is_file():
                    return str(path)
    elif sys.platform == 'darwin':
        path = Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
        if path.is_file():
            return str(path)
    chrome = shutil.which('chrome.exe' if sys.platform == 'win32' else 'google-chrome')
    if chrome:
        return chrome
    raise FileNotFoundError('未找到系统安装的 Google Chrome。')


if __name__ == '__main__':
    try:
        print(find_chrome())
    except FileNotFoundError as exc:
        sys.exit(str(exc))
