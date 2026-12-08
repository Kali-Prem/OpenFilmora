"""Audio waveform extraction (non-blocking async cache) and FFmpeg audio DSP filtergraph builder."""
from __future__ import annotations

import subprocess
import threading
from typing import Callable, Dict, List, Optional
import numpy as np

from core.models import Clip
from core.platform_utils import popen_kwargs, resolve_bin

EQ_FREQS = [31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000]

_WAVEFORM_CACHE: Dict[str, List[float]] = {}
_WAVEFORM_INFLIGHT: set[str] = set()
_WAVEFORM_LOCK = threading.Lock()


def get_waveform_peaks_async(path: str, on_ready: Optional[Callable[[], None]] = None, num_bins: int = 160) -> List[float]:
    """Return cached waveform peaks immediately; if missing, extract in background without blocking UI."""
    if not path:
        return []
    with _WAVEFORM_LOCK:
        if path in _WAVEFORM_CACHE:
            return _WAVEFORM_CACHE[path]
        if path in _WAVEFORM_INFLIGHT:
            return []
        _WAVEFORM_INFLIGHT.add(path)

    def _worker():
        peaks = extract_waveform_peaks(path, num_bins=num_bins)
        with _WAVEFORM_LOCK:
            _WAVEFORM_CACHE[path] = peaks
            _WAVEFORM_INFLIGHT.discard(path)
        if on_ready is not None:
            try:
                on_ready()
            except Exception:
                pass

    threading.Thread(target=_worker, daemon=True).start()
    return []


def extract_waveform_peaks(path: str, num_bins: int = 160) -> List[float]:
    """Extract normalized [0..1] audio amplitude peaks (skips video stream with -vn for 10x speed on 1GB+ files)."""
    if not path:
        return []
    cmd = [
        resolve_bin("ffmpeg"), "-v", "quiet", "-i", path,
        "-vn", "-sn", "-dn",
        "-ac", "1", "-ar", "4000", "-f", "s16le", "pipe:1"
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, timeout=30, **popen_kwargs())
        if res.returncode != 0 or not res.stdout:
            return []
        samples = np.frombuffer(res.stdout, dtype=np.int16).astype(np.float32)
        if len(samples) == 0:
            return []
        samples = np.abs(samples) / 32768.0
        chunk = max(1, len(samples) // num_bins)
        trimmed = samples[: chunk * num_bins]
        if len(trimmed) < chunk:
            return [float(np.max(samples))]
        bins = trimmed.reshape(-1, chunk)
        peaks = np.max(bins, axis=1)
        return [float(x) for x in peaks]
    except Exception:
        return []


def build_audio_filterchain(clip: Clip) -> str:
    """Build an FFmpeg -af filterchain for a clip's AudioSettings."""
    a = clip.audio
    filters = []

    filters.append(f"atrim=start={clip.source_in:.3f}:duration={clip.duration * clip.speed:.3f}")
    filters.append("asetpts=PTS-STARTPTS")

    if abs(clip.speed - 1.0) > 0.01:
        spd = max(0.5, min(2.0, clip.speed))
        filters.append(f"atempo={spd:.3f}")

    if a.muted or a.volume <= 0.001:
        filters.append("volume=0")
        return ",".join(filters)

    if abs(a.volume - 1.0) > 0.01:
        filters.append(f"volume={a.volume:.3f}")

    if a.denoise:
        nr = int(10 + a.denoise_strength * 40)
        filters.append(f"afftdn=nr={nr}:nf=-25")

    if a.compressor:
        filters.append("acompressor=threshold=-18dB:ratio=4:attack=20:release=250")

    if abs(a.pitch_semitones) > 0.05:
        factor = 2.0 ** (a.pitch_semitones / 12.0)
        filters.append(f"asetrate=48000*{factor:.4f},aresample=48000")

    for freq, gain in zip(EQ_FREQS, a.eq_bands):
        if abs(gain) > 0.2:
            filters.append(f"equalizer=f={freq}:t=q:w=1.4:g={gain:.1f}")

    if a.fade_in > 0.01:
        filters.append(f"afade=t=in:st=0:d={a.fade_in:.3f}")
    if a.fade_out > 0.01 and clip.duration > a.fade_out:
        st = max(0.0, clip.duration - a.fade_out)
        filters.append(f"afade=t=out:st={st:.3f}:d={a.fade_out:.3f}")

    return ",".join(filters)
