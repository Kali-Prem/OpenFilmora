"""Center Preview Player widget with non-blocking background playback, wall-clock sync, audio preview, and interactive transform."""
from __future__ import annotations

import os
import queue
import subprocess
import threading
import time
from datetime import datetime
from typing import Optional

from PySide6.QtCore import Qt, QRectF, QThread, Signal
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QLabel, QPushButton,
    QSizePolicy, QVBoxLayout, QWidget
)

from core.models import Clip, MediaType, Project, TrackType
from core.platform_utils import popen_kwargs, resolve_bin
from engine.compositor import FrameCompositor


def format_timecode(sec: float, fps: float = 30.0) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    f = int((sec - int(sec)) * fps)
    return f"{h:02d}:{m:02d}:{s:02d}:{f:02d}"


class ScrubThread(QThread):
    """Persistent background thread for lag-free playhead scrubbing (coalesces rapid mouse moves)."""
    frame_ready = Signal(float, QImage)

    def __init__(self, compositor: FrameCompositor, project: Project):
        super().__init__()
        self.compositor = compositor
        self.project = project
        self.preview_scale = 0.35
        self._cond = threading.Condition()
        self._pending_t: Optional[float] = None
        self._stop = False

    def request(self, t: float, preview_scale: float):
        with self._cond:
            self._pending_t = t
            self.preview_scale = preview_scale
            self._cond.notify()

    def stop_worker(self):
        with self._cond:
            self._stop = True
            self._cond.notify()

    def run(self):
        while True:
            with self._cond:
                while self._pending_t is None and not self._stop:
                    self._cond.wait()
                if self._stop:
                    return
                t = self._pending_t
                self._pending_t = None
                scale = self.preview_scale

            bgr = self.compositor.render_frame(self.project, t, scale)
            rgb = bgr[:, :, ::-1].copy()
            h, w, ch = rgb.shape
            qimg = QImage(rgb.data, w, h, ch * w, QImage.Format_RGB888).copy()
            self.frame_ready.emit(t, qimg)


class PlaybackThread(QThread):
    """Buffered Producer-Consumer background playback thread for smooth, glitch-free preview."""
    frame_ready = Signal(float, QImage)
    playback_ended = Signal()

    def __init__(self, compositor: FrameCompositor, project: Project, start_time: float, preview_scale: float, speed_mul: float = 1.0):
        super().__init__()
        self.compositor = compositor
        self.project = project
        self.start_time = start_time
        self.preview_scale = preview_scale
        self.speed_mul = speed_mul
        self._stop_flag = threading.Event()

    def stop_playback(self):
        self._stop_flag.set()

    def _fast_ffmpeg_stream_clip(self, timeline_time: float) -> Optional[Clip]:
        """Return single clean video clip if we can stream via multi-threaded FFmpeg pipe (10x faster for 1GB+ files)."""
        if abs(self.speed_mul - 1.0) > 0.01:
            return None
        active = []
        for tr in self.project.tracks:
            if tr.hidden:
                continue
            for c in tr.clips:
                if c.start_time <= timeline_time < c.end_time and c.media_type != MediaType.AUDIO:
                    active.append(c)
        if len(active) != 1:
            return None
        c = active[0]
        t, col = c.transform, c.color
        if (
            c.media_type != MediaType.VIDEO or not c.source_path or not os.path.exists(c.source_path)
            or c.effects or c.chroma_key.enabled or c.mask.shape != "none"
            or c.speed_ramp or c.keyframes or c.stabilized_transforms
            or c.transition_in or c.transition_out or c.reversed
            or abs(c.speed - 1.0) > 0.01 or col.lut_path
            or any(abs(x) > 0.1 for x in (col.brightness, col.contrast, col.saturation, col.exposure, col.temperature, col.tint))
            or abs(col.gamma - 1.0) > 0.01
            or any(abs(x - 1.0) > 0.01 for x in (t.scale_x, t.scale_y, t.opacity))
            or abs(t.pos_x) > 0.5 or abs(t.pos_y) > 0.5 or abs(t.rotation) > 0.1
            or t.flip_h or t.flip_v
        ):
            return None
        return c

    def run(self):
        import numpy as np
        fps = max(1.0, self.project.fps)
        frame_dur = 1.0 / fps
        total_dur = self.project.duration
        buf: queue.Queue = queue.Queue(maxsize=12)

        def _producer():
            cur_t = self.start_time
            step = frame_dur * self.speed_mul
            ff_proc: Optional[subprocess.Popen] = None
            ff_clip_id = ""
            pw = max(64, int(self.project.width * self.preview_scale)) & ~1
            ph = max(64, int(self.project.height * self.preview_scale)) & ~1
            frame_bytes = pw * ph * 3

            try:
                while not self._stop_flag.is_set():
                    if cur_t < 0.0 or cur_t >= total_dur:
                        try:
                            buf.put(None, timeout=0.2)
                        except queue.Full:
                            pass
                        return

                    fast_c = self._fast_ffmpeg_stream_clip(cur_t)
                    if fast_c is not None:
                        if ff_proc is None or ff_clip_id != fast_c.id:
                            if ff_proc is not None:
                                ff_proc.kill()
                            src_t = fast_c.effective_source_time(cur_t)
                            rem_t = max(0.1, fast_c.end_time - cur_t)
                            vf = (
                                f"scale={pw}:{ph}:force_original_aspect_ratio=decrease:flags=fast_bilinear,"
                                f"pad={pw}:{ph}:(ow-iw)/2:(oh-ih)/2:black,fps={fps}"
                            )
                            cmd = [
                                resolve_bin("ffmpeg"), "-loglevel", "quiet",
                                "-hwaccel", "auto", "-re",
                                "-ss", f"{src_t:.3f}", "-t", f"{rem_t:.3f}",
                                "-threads", "2", "-i", fast_c.source_path,
                                "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"
                            ]
                            ff_proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=frame_bytes * 2, **popen_kwargs())
                            ff_clip_id = fast_c.id

                        raw = ff_proc.stdout.read(frame_bytes)
                        if len(raw) == frame_bytes:
                            qimg = QImage(raw, pw, ph, pw * 3, QImage.Format_RGB888).copy()
                        else:
                            ff_proc.kill()
                            ff_proc = None
                            cur_t += step
                            continue
                    else:
                        if ff_proc is not None:
                            ff_proc.kill()
                            ff_proc = None
                        bgr = self.compositor.render_frame(self.project, cur_t, self.preview_scale)
                        rgb = bgr[:, :, ::-1].copy()
                        h, w, ch = rgb.shape
                        qimg = QImage(rgb.data, w, h, ch * w, QImage.Format_RGB888).copy()

                    while not self._stop_flag.is_set():
                        try:
                            buf.put((cur_t, qimg), timeout=0.05)
                            break
                        except queue.Full:
                            continue
                    cur_t += step
            finally:
                if ff_proc is not None:
                    try:
                        ff_proc.kill()
                    except Exception:
                        pass

        prod = threading.Thread(target=_producer, daemon=True)
        prod.start()

        # Pre-buffer up to 3 frames before starting wall-clock cadence
        while not self._stop_flag.is_set() and buf.qsize() < 3 and prod.is_alive():
            time.sleep(0.01)

        t0_wall = time.perf_counter()
        emitted = 0
        while not self._stop_flag.is_set():
            try:
                item = buf.get(timeout=0.05)
            except queue.Empty:
                if not prod.is_alive():
                    break
                continue
            if item is None:
                self.playback_ended.emit()
                break
            cur_t, qimg = item
            target_wall = t0_wall + emitted * (frame_dur / max(0.25, abs(self.speed_mul)))
            now = time.perf_counter()
            if target_wall > now:
                time.sleep(min(target_wall - now, 0.05))
            if self._stop_flag.is_set():
                break
            self.frame_ready.emit(cur_t, qimg)
            emitted += 1
        prod.join(timeout=0.3)


class PreviewCanvas(QWidget):
    """Direct QPainter QImage canvas (zero QPixmap overhead, native sharp aspect-ratio blitting)."""
    drag_delta = Signal(float, float)
    wheel_scale = Signal(float)

    def __init__(self, text: str = ""):
        super().__init__()
        self._placeholder = text
        self._qimg: Optional[QImage] = None
        self._dragging = False
        self._last_pos = None

    def set_frame(self, qimg: QImage):
        self._qimg = qimg
        self.update()

    def paintEvent(self, ev):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#0B0C10"))
        if self._qimg is None or self._qimg.isNull():
            p.setPen(QColor("#9AA0AE"))
            p.drawText(self.rect(), Qt.AlignCenter, self._placeholder)
            return
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        cw, ch = self.width(), self.height()
        iw, ih = self._qimg.width(), self._qimg.height()
        scale = min(cw / max(1, iw), ch / max(1, ih))
        dw, dh = iw * scale, ih * scale
        target = QRectF((cw - dw) * 0.5, (ch - dh) * 0.5, dw, dh)
        p.drawImage(target, self._qimg)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton:
            self._dragging = True
            self._last_pos = ev.position()

    def mouseMoveEvent(self, ev):
        if self._dragging and self._last_pos is not None:
            cur = ev.position()
            dx = cur.x() - self._last_pos.x()
            dy = cur.y() - self._last_pos.y()
            self._last_pos = cur
            self.drag_delta.emit(dx, dy)

    def mouseReleaseEvent(self, ev):
        self._dragging = False
        self._last_pos = None

    def wheelEvent(self, ev):
        delta = ev.angleDelta().y()
        if delta != 0:
            self.wheel_scale.emit(0.05 if delta > 0 else -0.05)


class PreviewPlayer(QWidget):
    time_changed = Signal(float)
    clip_transformed = Signal()

    def __init__(self, project: Project, parent=None):
        super().__init__(parent)
        self.project = project
        self.compositor = FrameCompositor()
        self.current_time: float = 0.0
        self.is_playing: bool = False
        self.preview_scale: float = 0.5
        self.selected_clip: Optional[Clip] = None
        self._play_thread: Optional[PlaybackThread] = None
        self._scrub_thread = ScrubThread(self.compositor, self.project)
        self._scrub_thread.frame_ready.connect(self._on_scrub_frame)
        self._scrub_thread.start()
        self._audio_procs: dict[str, subprocess.Popen] = {}
        self._muted: bool = False

        self._build_ui()

    def _build_ui(self):
        v = QVBoxLayout(self)
        v.setContentsMargins(4, 4, 4, 4)

        self.canvas = PreviewCanvas("Import media and drag onto timeline to preview")
        self.canvas.setStyleSheet("border: 1px solid #262933; border-radius: 4px;")
        self.canvas.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.canvas.setMinimumSize(360, 220)
        self.canvas.drag_delta.connect(self._on_canvas_drag)
        self.canvas.wheel_scale.connect(self._on_canvas_wheel)
        v.addWidget(self.canvas, 1)

        bar = QHBoxLayout()

        self.lbl_time = QLabel("00:00:00:00 / 00:00:10:00")
        self.lbl_time.setStyleSheet("font-family: monospace; font-weight: 600; color: #00D2B8;")
        bar.addWidget(self.lbl_time)

        bar.addStretch()

        self.btn_start = QPushButton("|<")
        self.btn_prev = QPushButton("<")
        self.btn_play = QPushButton("▶ Play")
        self.btn_play.setMinimumWidth(82)
        self.btn_next = QPushButton(">")
        self.btn_stop = QPushButton("■")

        self.btn_start.clicked.connect(lambda: self.seek(0.0))
        self.btn_prev.clicked.connect(lambda: self.seek(max(0.0, self.current_time - 1.0 / self.project.fps)))
        self.btn_play.clicked.connect(self.toggle_play)
        self.btn_next.clicked.connect(lambda: self.seek(self.current_time + 1.0 / self.project.fps))
        self.btn_stop.clicked.connect(self.stop)

        for b in (self.btn_start, self.btn_prev, self.btn_play, self.btn_next, self.btn_stop):
            bar.addWidget(b)

        bar.addStretch()

        self.btn_mute = QPushButton("🔊")
        self.btn_mute.setCheckable(True)
        self.btn_mute.toggled.connect(self._toggle_mute)
        bar.addWidget(self.btn_mute)

        self.cmb_qual = QComboBox()
        self.cmb_qual.addItems(["Preview: Best (540p HD)", "Preview: 720p HD", "Preview: Full (1080p+)", "Preview: 1/4 Fast"])
        self.cmb_qual.currentIndexChanged.connect(self._on_qual_changed)
        bar.addWidget(self.cmb_qual)

        self.btn_snap = QPushButton("📷 Snapshot")
        self.btn_snap.clicked.connect(self.take_snapshot)
        bar.addWidget(self.btn_snap)

        v.addLayout(bar)

    def _toggle_mute(self, muted: bool):
        self._muted = muted
        self.btn_mute.setText("🔇" if muted else "🔊")
        if muted:
            self._stop_audio()

    def _on_qual_changed(self, idx: int):
        self.preview_scale = [0.5, 0.67, 1.0, 0.25][idx]
        if self._play_thread and self._play_thread.isRunning():
            self._play_thread.preview_scale = self.preview_scale
        self.render_current()

    def _on_canvas_drag(self, dx: float, dy: float):
        if not self.selected_clip:
            return
        scale_factor = self.project.width / max(1, self.canvas.width())
        self.selected_clip.transform.pos_x += dx * scale_factor
        self.selected_clip.transform.pos_y += dy * scale_factor
        self.render_current()
        self.clip_transformed.emit()

    def _on_canvas_wheel(self, ds: float):
        if not self.selected_clip:
            return
        ns = max(0.05, min(5.0, self.selected_clip.transform.scale_x + ds))
        self.selected_clip.transform.scale_x = ns
        self.selected_clip.transform.scale_y = ns
        self.render_current()
        self.clip_transformed.emit()

    def set_project(self, project: Project):
        self.pause()
        self.project = project
        self._scrub_thread.project = project
        self.compositor.release()
        self.seek(0.0)

    def toggle_play(self):
        if self.is_playing:
            self.pause()
        else:
            self.play()

    def play(self, speed_mul: float = 1.0):
        self.pause()
        self.is_playing = True
        self.btn_play.setText("⏸ Pause")
        self._start_audio(self.current_time)

        self._play_thread = PlaybackThread(
            self.compositor, self.project, self.current_time, self.preview_scale, speed_mul
        )
        self._play_thread.frame_ready.connect(self._on_bg_frame)
        self._play_thread.playback_ended.connect(self._on_playback_ended)
        self._play_thread.start()

    def pause(self):
        self.is_playing = False
        self.btn_play.setText("▶ Play")
        self._stop_audio()
        if self._play_thread and self._play_thread.isRunning():
            self._play_thread.stop_playback()
            self._play_thread.wait(500)
        self._play_thread = None

    def stop(self):
        self.pause()
        self.seek(0.0)

    def _on_playback_ended(self):
        self.pause()
        self.seek(0.0)

    def _on_bg_frame(self, t: float, qimg: QImage):
        if not self.is_playing:
            return
        self.current_time = t
        self._sync_audio(t)
        self.time_changed.emit(t)
        self._display_qimage(qimg)

    def _on_scrub_frame(self, t: float, qimg: QImage):
        if not self.is_playing:
            self._display_qimage(qimg)

    def seek_scrub(self, time_sec: float):
        """Non-blocking seek for smooth, lag-free playhead scrubbing."""
        if self.is_playing:
            self.pause()
        self.current_time = max(0.0, time_sec)
        self.time_changed.emit(self.current_time)
        self.lbl_time.setText(
            f"{format_timecode(self.current_time, self.project.fps)} / "
            f"{format_timecode(self.project.duration, self.project.fps)}"
        )
        self._scrub_thread.request(self.current_time, self.preview_scale)

    def seek(self, time_sec: float):
        was_playing = self.is_playing
        if was_playing:
            self.pause()
        self.current_time = max(0.0, time_sec)
        self.time_changed.emit(self.current_time)
        self.render_current()
        if was_playing:
            self.play()

    def render_current(self):
        bgr = self.compositor.render_frame(self.project, self.current_time, self.preview_scale)
        rgb = bgr[:, :, ::-1].copy()
        h, w, ch = rgb.shape
        qimg = QImage(rgb.data, w, h, ch * w, QImage.Format_RGB888)
        self._display_qimage(qimg)

    def _display_qimage(self, qimg: QImage):
        self.lbl_time.setText(
            f"{format_timecode(self.current_time, self.project.fps)} / "
            f"{format_timecode(self.project.duration, self.project.fps)}"
        )
        self.canvas.set_frame(qimg)

    def _start_audio(self, timeline_time: float):
        self._stop_audio()
        self._sync_audio(timeline_time)

    def _sync_audio(self, timeline_time: float):
        if self._muted:
            self._stop_audio()
            return

        active_clips: dict[str, Clip] = {}
        for tr in self.project.tracks:
            if tr.muted:
                continue
            for c in tr.clips:
                if (
                    c.start_time <= timeline_time < c.end_time
                    and c.has_audio
                    and not c.audio.muted
                    and c.source_path
                    and os.path.exists(c.source_path)
                ):
                    active_clips[c.id] = c

        # Stop audio processes for clips no longer active
        for cid in list(self._audio_procs.keys()):
            proc = self._audio_procs[cid]
            if cid not in active_clips or proc.poll() is not None:
                if proc.poll() is None:
                    try:
                        proc.terminate()
                    except Exception:
                        pass
                del self._audio_procs[cid]

        # Start audio processes for newly entered active clips
        for cid, c in active_clips.items():
            if cid in self._audio_procs:
                continue
            src_t = c.effective_source_time(timeline_time)
            rem_dur = max(0.1, c.end_time - timeline_time)
            vol = max(0, min(200, int(c.audio.volume * 100)))
            cmd = [
                resolve_bin("ffplay"), "-nodisp", "-autoexit", "-loglevel", "quiet",
                "-vn", "-ss", f"{src_t:.3f}", "-t", f"{rem_dur:.3f}",
                "-volume", str(vol), c.source_path
            ]
            try:
                self._audio_procs[cid] = subprocess.Popen(
                    cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **popen_kwargs()
                )
            except Exception:
                pass

    def _stop_audio(self):
        for proc in self._audio_procs.values():
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=0.3)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
        self._audio_procs.clear()

    def take_snapshot(self):
        bgr = self.compositor.render_frame(self.project, self.current_time, 1.0)
        default_name = f"snapshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        path, _ = QFileDialog.getSaveFileName(self, "Save Snapshot", default_name, "PNG Image (*.png)")
        if path:
            import cv2
            cv2.imwrite(path, bgr)
