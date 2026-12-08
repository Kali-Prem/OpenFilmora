"""Cross-platform OS helpers for Windows and Linux."""
import sys
from typing import Any, Dict


def is_windows() -> bool:
    return sys.platform.startswith("win")


def popen_kwargs() -> Dict[str, Any]:
    """Suppress flashing console windows when spawning FFmpeg/FFplay on Windows."""
    if is_windows():
        return {"creationflags": 0x08000000}  # subprocess.CREATE_NO_WINDOW
    return {}
