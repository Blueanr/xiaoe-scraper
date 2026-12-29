"""Locate an installed Edge or Chrome without downloading a browser."""
import os
import shutil
import sys
from pathlib import Path


def _locate(exe: str, windows_dir: str, mac_app: str, linux_command: str) -> str | None:
    if sys.platform == 'win32':
        import winreg

        key = rf'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}'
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
                path = Path(os.environ[var]) / windows_dir / 'Application' / exe
                if path.is_file():
                    return str(path)
    elif sys.platform == 'darwin':
        path = Path('/Applications') / f'{mac_app}.app' / 'Contents/MacOS' / mac_app
        if path.is_file():
            return str(path)
    return shutil.which(exe if sys.platform == 'win32' else linux_command)


def find_browser() -> tuple[str, str]:
    """Return the profile name and executable, preferring Microsoft Edge."""
    edge = _locate('msedge.exe', 'Microsoft/Edge', 'Microsoft Edge', 'microsoft-edge')
    if edge:
        return 'Edge', edge
    chrome = _locate('chrome.exe', 'Google/Chrome', 'Google Chrome', 'google-chrome')
    if chrome:
        return 'Chrome', chrome
    raise FileNotFoundError('未找到系统安装的 Microsoft Edge 或 Google Chrome。')


if __name__ == '__main__':
    try:
        print(*find_browser(), sep=': ')
    except FileNotFoundError as exc:
        sys.exit(str(exc))
