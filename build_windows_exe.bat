@echo off
cd /d "%~dp0"

set PY=python
where python >nul 2>&1 || set PY=py

echo Using Python: %PY%
%PY% --version || (
    echo [Error] Python 3 not found. Install Python 3 from python.org and check "Add to PATH".
    pause
    exit /b 1
)

echo Installing dependencies and PyInstaller...
%PY% -m pip install -r requirements.txt pyinstaller || (
    echo [Error] pip install failed.
    pause
    exit /b 1
)

echo Building standalone single-file OpenFilmora.exe for Windows...
%PY% -m PyInstaller --noconfirm --onefile --windowed --name "OpenFilmora" --add-data "core;core" --add-data "engine;engine" --add-data "ui;ui" main.py || (
    echo [Error] PyInstaller build failed.
    pause
    exit /b 1
)

echo.
echo [SUCCESS] Built: "%~dp0dist\OpenFilmora.exe"
pause
