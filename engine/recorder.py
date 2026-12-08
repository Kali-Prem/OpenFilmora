"""Cross-platform Screen & Audio Recorder using FFmpeg (Windows gdigrab + dshow, Linux x11grab + pulse)."""
from __future__ import annotations

import os
import re
import subprocess
from typing import Optional

from core.platform_utils import is_windows, popen_kwargs, resolve_bin


def _detect_windows_audio_device() -> Optional[str]:
    """Find first available DirectShow audio input device on Windows."""
    try:
        res = subprocess.run(
            [resolve_bin("ffmpeg"), "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
            capture_output=True, text=True, timeout=5, **popen_kwargs()
        )
        in_audio = False
        for line in res.stderr.splitlines():
            if "(audio)" in line:
                m = re.search(r'"([^"]+)"', line)
                if m:
                    return m.group(1)
            if "DirectShow audio devices" in line:
                in_audio = True
            elif in_audio:
                m = re.search(r'"([^"]+)"', line)
                if m:
                    return m.group(1)
    except Exception:
        pass
    return None


class ScreenRecorder:
    def __init__(self):
        self._proc: Optional[subprocess.Popen] = None
        self.output_path: str = ""

    @property
    def is_recording(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self, out_path: str, fps: int = 30, record_audio: bool = True, region: Optional[tuple[int, int, int, int]] = None) -> None:
        if self.is_recording:
            return
        self.output_path = out_path
        cmd = [resolve_bin("ffmpeg"), "-y"]

        if is_windows():
            cmd += ["-f", "gdigrab", "-framerate", str(fps)]
            if region:
                x, y, w, h = region
                cmd += ["-offset_x", str(x), "-offset_y", str(y), "-video_size", f"{w}x{h}"]
            cmd += ["-i", "desktop"]
            if record_audio:
                dev = _detect_windows_audio_device()
                if dev:
                    cmd += ["-f", "dshow", "-i", f"audio={dev}", "-c:a", "aac", "-b:a", "192k"]
        else:
            display = os.environ.get("DISPLAY", ":0")
            cmd += ["-f", "x11grab", "-framerate", str(fps)]
            if region:
                x, y, w, h = region
                cmd += ["-video_size", f"{w}x{h}", "-i", f"{display}+{x},{y}"]
            else:
                cmd += ["-i", display]
            if record_audio:
                cmd += ["-f", "pulse", "-i", "default", "-c:a", "aac", "-b:a", "192k"]

        cmd += ["-threads", "2", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", out_path]
        self._proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **popen_kwargs()
        )

    def stop(self) -> str:
        if self._proc and self._proc.poll() is None:
            try:
                self._proc.stdin.write(b"q")
                self._proc.stdin.flush()
                self._proc.wait(timeout=5)
            except Exception:
                self._proc.terminate()
                self._proc.wait(timeout=3)
        self._proc = None
        return self.output_path
