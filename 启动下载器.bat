@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
    echo Missing .venv. Please install the project dependencies first.
    pause
    exit /b 1
)
start "" ".venv\Scripts\pythonw.exe" -m xiaoe_scraper.gui
