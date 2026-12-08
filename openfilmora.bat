@echo off
cd /d "%~dp0"
where python >nul 2>&1
if errorlevel 1 (
    echo [Error] Python 3 is not installed or not in PATH.
    pause
    exit /b 1
)
where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo [Warning] FFmpeg not found in PATH. Install FFmpeg or place ffmpeg.exe, ffprobe.exe, ffplay.exe in this folder.
)
python main.py %*
