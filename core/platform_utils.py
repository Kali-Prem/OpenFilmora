"""Cross-platform OS helpers for Windows and Linux."""
import os
import shutil
import sys
from functools import lru_cache
from typing import Any, Dict


def is_windows() -> bool:
    return sys.platform.startswith("win")


def popen_kwargs() -> Dict[str, Any]:
    """Suppress flashing console windows when spawning FFmpeg/FFplay on Windows."""
    if is_windows():
        return {"creationflags": 0x08000000}  # subprocess.CREATE_NO_WINDOW
    return {}


@lru_cache(maxsize=8)
def resolve_bin(name: str) -> str:
    """Locate ffmpeg / ffprobe / ffplay across PyInstaller bundle, app folder, PATH, and common Windows dirs."""
    exe_name = f"{name}.exe" if (is_windows() and not name.lower().endswith(".exe")) else name

    # 1. PyInstaller _MEIPASS bundle directory
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cand = os.path.join(meipass, exe_name)
        if os.path.isfile(cand):
            return cand

    # 2. Next to executable or project root
    for base in (os.path.dirname(sys.executable), os.path.dirname(os.path.dirname(os.path.abspath(__file__)))):
        for sub in ("", "bin", "ffmpeg"):
            cand = os.path.join(base, sub, exe_name) if sub else os.path.join(base, exe_name)
            if os.path.isfile(cand):
                return cand

    # 3. System PATH
    found = shutil.which(exe_name) or shutil.which(name)
    if found:
        return found

    # 4. Common Windows install locations
    if is_windows():
        local_app = os.environ.get("LOCALAPPDATA", "")
        for d in (
            r"C:\ffmpeg\bin",
            r"C:\Program Files\ffmpeg\bin",
            os.path.join(local_app, "Microsoft", "WinGet", "Links"),
        ):
            cand = os.path.join(d, exe_name)
            if os.path.isfile(cand):
                return cand

    return name


def default_export_dir() -> str:
    """Return an existing Desktop/Videos folder (handles Windows OneDrive Desktop)."""
    home = os.path.expanduser("~")
    for cand in (
        os.path.join(home, "Desktop"),
        os.path.join(home, "OneDrive", "Desktop"),
        os.path.join(home, "Videos"),
        home,
    ):
        if os.path.isdir(cand):
            return cand
    return home
