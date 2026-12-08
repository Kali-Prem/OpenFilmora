"""Local Open-Source AI & Computer Vision Tools (Scene Detection, Stabilization, Auto Reframe, Beat Detection, Silence Detection)."""
from __future__ import annotations

import re
import subprocess
from typing import Callable, List, Optional, Tuple
import cv2
import numpy as np
from core.platform_utils import popen_kwargs, resolve_bin


def detect_scenes(
    video_path: str,
    threshold: float = 0.40,
    min_scene_sec: float = 0.8,
    start_sec: float = 0.0,
    duration_sec: Optional[float] = None,
    progress_cb: Optional[Callable[[int], bool]] = None,
) -> List[float]:
    """Detect scene cut timestamps (source-relative seconds) using HSV histogram & frame difference."""
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return []
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    start_f = max(0, int(start_sec * fps))
    end_f = min(total_frames, start_f + int(duration_sec * fps)) if duration_sec else total_frames
    if start_f > 0:
        cap.set(cv2.CAP_PROP_POS_FRAMES, start_f)

    cuts: List[float] = []
    prev_hist = None
    last_cut = start_sec
    idx = start_f
    step = max(1, int(fps // 6))  # sample ~6 fps for speed
    span = max(1, end_f - start_f)

    while idx < end_f:
        ok = cap.grab()
        if not ok:
            break
        if (idx - start_f) % step == 0:
            ok, frame = cap.retrieve()
            if not ok or frame is None:
                break
            small = cv2.resize(frame, (160, 90), interpolation=cv2.INTER_AREA)
            hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
            hist = cv2.calcHist([hsv], [0, 1], None, [16, 16], [0, 180, 0, 256])
            cv2.normalize(hist, hist)
            if prev_hist is not None:
                diff = cv2.compareHist(prev_hist, hist, cv2.HISTCMP_BHATTACHARYYA)
                t = idx / fps
                if diff >= threshold and (t - last_cut) >= min_scene_sec:
                    cuts.append(round(t, 3))
                    last_cut = t
            prev_hist = hist
            if progress_cb:
                cont = progress_cb(min(100, int((idx - start_f) * 100 / span)))
                if cont is False:
                    break
        idx += 1

    cap.release()
    if progress_cb:
        progress_cb(100)
    return cuts


def compute_stabilization(
    video_path: str,
    start_sec: float,
    duration_sec: float,
    smoothing_radius: int = 15,
    progress_cb: Optional[Callable[[int], bool]] = None,
) -> List[List[float]]:
    """Compute per-frame [dx, dy, da] stabilization compensation transforms."""
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return []
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    start_f = max(0, int(start_sec * fps))
    n_frames = max(2, int(duration_sec * fps))
    cap.set(cv2.CAP_PROP_POS_FRAMES, start_f)

    ok, prev = cap.read()
    if not ok or prev is None:
        cap.release()
        return []
    prev_gray = cv2.cvtColor(cv2.resize(prev, (320, 180)), cv2.COLOR_BGR2GRAY)
    transforms = [[0.0, 0.0, 0.0]]

    for i in range(1, n_frames):
        ok, curr = cap.read()
        if not ok or curr is None:
            break
        curr_gray = cv2.cvtColor(cv2.resize(curr, (320, 180)), cv2.COLOR_BGR2GRAY)
        pts = cv2.goodFeaturesToTrack(prev_gray, maxCorners=80, qualityLevel=0.01, minDistance=18)
        dx, dy, da = 0.0, 0.0, 0.0
        if pts is not None and len(pts) >= 6:
            curr_pts, status, _ = cv2.calcOpticalFlowPyrLK(prev_gray, curr_gray, pts, None)
            valid = status.ravel() == 1
            if np.sum(valid) >= 6:
                m, _ = cv2.estimateAffinePartial2D(pts[valid], curr_pts[valid])
                if m is not None:
                    dx = float(m[0, 2]) * (prev.shape[1] / 320.0)
                    dy = float(m[1, 2]) * (prev.shape[0] / 180.0)
                    da = float(np.arctan2(m[1, 0], m[0, 0]))
        transforms.append([dx, dy, da])
        prev_gray = curr_gray
        if progress_cb and i % 8 == 0:
            cont = progress_cb(min(100, int(i * 100 / n_frames)))
            if cont is False:
                break

    cap.release()
    if len(transforms) < 2:
        return []

    arr = np.array(transforms, dtype=np.float32)
    trajectory = np.cumsum(arr, axis=0)
    smoothed = np.copy(trajectory)
    k = max(3, min(smoothing_radius, len(transforms)))
    for col in range(3):
        kernel = np.ones(k) / k
        pad = np.pad(trajectory[:, col], (k // 2, k - 1 - k // 2), mode="edge")
        smoothed[:, col] = np.convolve(pad, kernel, mode="valid")

    diff = smoothed - trajectory
    if progress_cb:
        progress_cb(100)
    return [[float(r[0]), float(r[1]), float(r[2])] for r in diff]


def detect_beats(
    media_path: str,
    sensitivity: float = 1.35,
    min_gap_sec: float = 0.25,
    start_sec: float = 0.0,
    duration_sec: Optional[float] = None,
) -> List[float]:
    """Detect rhythmic audio beats/onsets (source-relative seconds) using energy flux."""
    cmd = [resolve_bin("ffmpeg"), "-v", "quiet"]
    if start_sec > 0:
        cmd += ["-ss", f"{start_sec:.3f}"]
    if duration_sec and duration_sec > 0:
        cmd += ["-t", f"{duration_sec:.3f}"]
    cmd += ["-i", media_path, "-ac", "1", "-ar", "11025", "-f", "s16le", "pipe:1"]

    try:
        res = subprocess.run(cmd, capture_output=True, timeout=20, **popen_kwargs())
        if res.returncode != 0 or not res.stdout:
            return []
        samples = np.frombuffer(res.stdout, dtype=np.int16).astype(np.float32) / 32768.0
        hop = 512
        sr = 11025
        if len(samples) < hop * 4:
            return []
        n_frames = len(samples) // hop
        frames = samples[: n_frames * hop].reshape(n_frames, hop)
        e = np.sum(frames * frames, axis=1)
        flux = np.maximum(0.0, np.diff(e, prepend=e[0]))
        win = 20
        beats = []
        last_t = -min_gap_sec
        for i in range(len(flux)):
            lo = max(0, i - win)
            hi = min(len(flux), i + win)
            local_mean = float(np.mean(flux[lo:hi])) + 1e-6
            if flux[i] > local_mean * sensitivity and flux[i] > 0.015:
                t = start_sec + (i * hop) / sr
                if t - last_t >= min_gap_sec:
                    beats.append(round(t, 3))
                    last_t = t
        return beats
    except Exception:
        return []


def detect_silence(
    media_path: str,
    noise_db: float = -35.0,
    min_dur: float = 0.5,
    start_sec: float = 0.0,
    duration_sec: Optional[float] = None,
) -> List[Tuple[float, float]]:
    """Return list of (start_sec, end_sec) silent intervals (source-relative) using FFmpeg silencedetect."""
    cmd = [resolve_bin("ffmpeg")]
    if start_sec > 0:
        cmd += ["-ss", f"{start_sec:.3f}"]
    if duration_sec and duration_sec > 0:
        cmd += ["-t", f"{duration_sec:.3f}"]
    cmd += [
        "-i", media_path,
        "-af", f"silencedetect=noise={noise_db}dB:d={min_dur}",
        "-f", "null", "-"
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=30, **popen_kwargs())
        text = res.stderr
        starts = [start_sec + float(x) for x in re.findall(r"silence_start:\s*([0-9.]+)", text)]
        ends = [start_sec + float(x) for x in re.findall(r"silence_end:\s*([0-9.]+)", text)]
        return list(zip(starts, ends))
    except Exception:
        return []


def compute_auto_reframe_offset(
    video_path: str,
    start_sec: float = 0.0,
    duration_sec: float = 2.0,
) -> Tuple[float, float]:
    """Compute subject center offset (-1..1) using Haar face detection + edge saliency across multiple frames."""
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return (0.0, 0.0)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0

    face_cascade = None
    try:
        xml_path = cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        fc = cv2.CascadeClassifier(xml_path)
        if not fc.empty():
            face_cascade = fc
    except Exception:
        pass

    face_centers = []
    edge_centers = []
    sample_times = [start_sec + duration_sec * r for r in (0.15, 0.35, 0.5, 0.7, 0.85)]

    for st in sample_times:
        cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(st * fps)))
        ok, frame = cap.read()
        if not ok or frame is None:
            continue
        small = cv2.resize(frame, (320, 180))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape

        if face_cascade is not None:
            faces = face_cascade.detectMultiScale(gray, 1.15, 4, minSize=(20, 20))
            if len(faces) > 0:
                # Largest face
                fx, fy, fw, fh = max(faces, key=lambda b: b[2] * b[3])
                face_centers.append(((fx + fw * 0.5) / w - 0.5) * 2.0)
                continue

        edges = cv2.Canny(gray, 50, 150)
        ys, xs = np.where(edges > 0)
        if len(xs) > 0:
            edge_centers.append((
                (float(np.mean(xs)) / w - 0.5) * 2.0,
                (float(np.mean(ys)) / h - 0.5) * 2.0,
            ))

    cap.release()
    if face_centers:
        return (float(np.median(face_centers)), 0.0)
    if edge_centers:
        cx = float(np.median([p[0] for p in edge_centers]))
        cy = float(np.median([p[1] for p in edge_centers]))
        return (cx, cy)
    return (0.0, 0.0)


def detect_highlights(
    video_path: str,
    start_sec: float = 0.0,
    duration_sec: Optional[float] = None,
    top_k: int = 5,
) -> List[float]:
    """Detect high-action / highlight timestamps (source-relative seconds) via motion energy."""
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return []
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    start_f = max(0, int(start_sec * fps))
    end_f = min(total_frames, start_f + int(duration_sec * fps)) if duration_sec else total_frames
    if start_f > 0:
        cap.set(cv2.CAP_PROP_POS_FRAMES, start_f)

    step = max(1, int(fps // 4))
    prev_gray = None
    scores: List[Tuple[float, float]] = []
    idx = start_f

    while idx < end_f:
        if not cap.grab():
            break
        if (idx - start_f) % step == 0:
            ok, frame = cap.retrieve()
            if not ok or frame is None:
                break
            gray = cv2.cvtColor(cv2.resize(frame, (160, 90)), cv2.COLOR_BGR2GRAY)
            if prev_gray is not None:
                diff = float(np.mean(cv2.absdiff(gray, prev_gray)))
                scores.append((diff, idx / fps))
            prev_gray = gray
        idx += 1
    cap.release()

    if not scores:
        return []
    scores.sort(key=lambda x: x[0], reverse=True)
    picked: List[float] = []
    for _, t in scores:
        if all(abs(t - p) >= 1.5 for p in picked):
            picked.append(round(t, 3))
            if len(picked) >= top_k:
                break
    return sorted(picked)


def measure_loudness_gain(media_path: str, target_lufs: float = -14.0) -> float:
    """Measure integrated LUFS via FFmpeg volumedetect/ebur128 and return linear volume multiplier."""
    cmd = [resolve_bin("ffmpeg"), "-i", media_path, "-af", "volumedetect", "-f", "null", "-"]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=25, **popen_kwargs())
        m = re.search(r"mean_volume:\s*([-0-9.]+)\s*dB", res.stderr)
        if not m:
            return 1.0
        mean_db = float(m.group(1))
        # Target roughly -16 dB mean_volume for -14 LUFS speech/video
        gain_db = max(-12.0, min(14.0, (target_lufs - 2.0) - mean_db))
        return round(10.0 ** (gain_db / 20.0), 2)
    except Exception:
        return 1.0


def track_subject_motion(
    video_path: str,
    start_sec: float,
    duration_sec: float,
    out_w: int,
    out_h: int,
    sample_fps: float = 4.0,
) -> List[Tuple[float, float, float]]:
    """Track dominant subject/face center across clip, returning [(local_t, pos_x, pos_y)]."""
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return []
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    step = max(1, int(fps / max(1.0, sample_fps)))
    start_f = max(0, int(start_sec * fps))
    n_frames = max(2, int(duration_sec * fps))
    cap.set(cv2.CAP_PROP_POS_FRAMES, start_f)

    face_cascade = None
    try:
        fc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        if not fc.empty():
            face_cascade = fc
    except Exception:
        pass

    pts_out: List[Tuple[float, float, float]] = []
    prev_gray = None
    for i in range(0, n_frames, step):
        cap.set(cv2.CAP_PROP_POS_FRAMES, start_f + i)
        ok, frame = cap.read()
        if not ok or frame is None:
            break
        small = cv2.resize(frame, (320, 180))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        cx_norm, cy_norm = 0.0, 0.0
        found = False
        if face_cascade is not None:
            faces = face_cascade.detectMultiScale(gray, 1.15, 4, minSize=(18, 18))
            if len(faces) > 0:
                fx, fy, fw, fh = max(faces, key=lambda b: b[2] * b[3])
                cx_norm = (fx + fw * 0.5) / 320.0 - 0.5
                cy_norm = (fy + fh * 0.5) / 180.0 - 0.5
                found = True
        if not found and prev_gray is not None:
            diff = cv2.absdiff(gray, prev_gray)
            _, thresh = cv2.threshold(diff, 20, 255, cv2.THRESH_BINARY)
            ys, xs = np.where(thresh > 0)
            if len(xs) > 25:
                cx_norm = float(np.mean(xs)) / 320.0 - 0.5
                cy_norm = float(np.mean(ys)) / 180.0 - 0.5
        prev_gray = gray
        pts_out.append((round(i / fps, 3), round(cx_norm * out_w, 1), round(cy_norm * out_h, 1)))

    cap.release()
    return pts_out
