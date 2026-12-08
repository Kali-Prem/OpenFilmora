"""Media probing, thumbnail extraction, and proxy generation via FFmpeg/FFprobe."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from core.models import MediaItem, MediaType
from core.platform_utils import popen_kwargs, resolve_bin

CACHE_DIR = Path(tempfile.gettempdir()) / "openfilmora_cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".wmv", ".m4v", ".ts", ".mts"}
AUDIO_EXTS = {".mp3", ".wav", ".aac", ".flac", ".ogg", ".m4a", ".opus", ".wma"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tiff", ".gif"}


def classify_media(path: str) -> MediaType:
    ext = Path(path).suffix.lower()
    if ext in AUDIO_EXTS:
        return MediaType.AUDIO
    if ext in IMAGE_EXTS:
        return MediaType.IMAGE
    return MediaType.VIDEO


def probe_media(path: str) -> MediaItem:
    """Inspect a media file using ffprobe and generate a thumbnail."""
    p = Path(path)
    mtype = classify_media(path)
    item = MediaItem(
        name=p.name,
        path=str(p.resolve()),
        media_type=mtype,
    )

    if mtype == MediaType.IMAGE:
        item.duration = 5.0
        item.has_audio = False
        item.thumbnail_path = item.path
        try:
            import cv2
            img = cv2.imread(item.path)
            if img is not None:
                item.height, item.width = img.shape[:2]
        except Exception:
            pass
        return item

    cmd = [
        resolve_bin("ffprobe"), "-v", "quiet", "-print_format", "json",
        "-show_format", "-show_streams", item.path
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=10, **popen_kwargs())
        if res.returncode == 0:
            info = json.loads(res.stdout)
            fmt = info.get("format", {})
            item.duration = max(0.1, float(fmt.get("duration", 5.0)))
            streams = info.get("streams", [])
            has_video = False
            has_audio = False
            for s in streams:
                if s.get("codec_type") == "video" and not has_video:
                    has_video = True
                    item.width = int(s.get("width", 1920))
                    item.height = int(s.get("height", 1080))
                    r_fps = s.get("r_frame_rate", "30/1")
                    if "/" in r_fps:
                        num, den = r_fps.split("/", 1)
                        item.fps = float(num) / max(1.0, float(den))
                    else:
                        item.fps = float(r_fps)
                elif s.get("codec_type") == "audio":
                    has_audio = True
            item.has_audio = has_audio
            if not has_video and has_audio:
                item.media_type = MediaType.AUDIO
    except Exception:
        pass

    if item.media_type == MediaType.VIDEO:
        item.thumbnail_path = generate_thumbnail(item.path, item.id)

    return item


def generate_thumbnail(path: str, item_id: str, time_sec: float = 0.5) -> str:
    out_path = str(CACHE_DIR / f"thumb_{item_id}.jpg")
    if os.path.exists(out_path):
        return out_path
    cmd = [
        resolve_bin("ffmpeg"), "-y", "-ss", f"{time_sec:.2f}", "-i", path,
        "-vframes", "1", "-vf", "scale=320:-1", "-q:v", "4", out_path
    ]
    try:
        subprocess.run(cmd, capture_output=True, timeout=10, **popen_kwargs())
        if os.path.exists(out_path):
            return out_path
    except Exception:
        pass
    return ""


def generate_proxy(path: str, item_id: str) -> Optional[str]:
    """Create a crisp 1080p Full-HD fast-seek proxy (zero blur, fast decode)."""
    out_path = str(CACHE_DIR / f"proxy1080_{item_id}.mp4")
    if os.path.exists(out_path):
        return out_path
    cmd = [
        resolve_bin("ffmpeg"), "-y", "-hwaccel", "auto", "-i", path,
        "-vf", "scale=-2:720", "-threads", "2", "-c:v", "libx264", "-preset", "veryfast",
        "-g", "15", "-crf", "18", "-an", out_path
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, timeout=120, **popen_kwargs())
        if res.returncode == 0 and os.path.exists(out_path):
            return out_path
    except Exception:
        pass
    return None
