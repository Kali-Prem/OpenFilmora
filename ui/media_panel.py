"""Left Resource Panel: Media Bin, Titles, Transitions, Effects, LUTs, and AI Tools with full Drag-and-Drop."""
from __future__ import annotations

import json
import os
from pathlib import Path
from PySide6.QtCore import QItemSelectionModel, QMimeData, Qt, QSize, QTimer, Signal
from PySide6.QtGui import QColor, QDrag, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMenu, QMessageBox, QPushButton, QTabWidget, QVBoxLayout, QWidget
)

from core.models import Clip, EffectItem, MediaItem, MediaType, Project, TransitionItem
from core.presets import EFFECTS_CATALOG, TITLE_TEMPLATES, TRANSITIONS_CATALOG
from engine.compositor import FrameCompositor
from engine.media_probe import generate_proxy


def _make_sample_scene(w: int = 96, h: int = 54, phase: float = 0.0, alt: bool = False) -> "np.ndarray":
    import math
    import cv2
    import numpy as np
    x = np.linspace(0, 1, w, dtype=np.float32)[None, :]
    y = np.linspace(0, 1, h, dtype=np.float32)[:, None]
    shift = 0.5 + 0.5 * math.sin(phase * 2.0 * math.pi)
    bgr = np.zeros((h, w, 3), dtype=np.uint8)
    if alt:
        bgr[:, :, 0] = np.clip(x * 160 + 30, 0, 255).astype(np.uint8)
        bgr[:, :, 1] = np.clip((1.0 - y) * 140 + 60, 0, 255).astype(np.uint8)
        bgr[:, :, 2] = np.clip((1.0 - x) * 200 + 40, 0, 255).astype(np.uint8)
        cx = int(w * (0.25 + 0.5 * shift))
        cv2.circle(bgr, (cx, int(h * 0.5)), max(6, h // 5), (255, 220, 80), -1)
    else:
        bgr[:, :, 0] = np.clip((1.0 - x) * 210 + 30, 0, 255).astype(np.uint8)
        bgr[:, :, 1] = np.clip((1.0 - y) * 160 + 50, 0, 255).astype(np.uint8)
        bgr[:, :, 2] = np.clip(x * 220 + 25, 0, 255).astype(np.uint8)
        cx = int(w * (0.2 + 0.6 * shift))
        cy = int(h * (0.35 + 0.3 * math.cos(phase * 2.0 * math.pi)))
        cv2.circle(bgr, (cx, cy), max(6, h // 4), (40, 210, 255), -1)
        rx = int(w * (0.55 + 0.12 * math.sin(phase * 2.0 * math.pi)))
        cv2.rectangle(bgr, (rx, int(h * 0.22)), (min(w - 2, rx + int(w * 0.28)), int(h * 0.78)), (255, 255, 255), 2)
        cv2.line(bgr, (8, h - 8), (w - 8, 8), (0, 230, 180), 2)
    return bgr


def _bgr_to_pixmap(bgr) -> QPixmap:
    from PySide6.QtGui import QImage
    rgb = bgr[:, :, ::-1].copy()
    h, w, ch = rgb.shape
    qimg = QImage(rgb.data, w, h, ch * w, QImage.Format_RGB888)
    return QPixmap.fromImage(qimg)


def _bgr_to_icon(bgr) -> QIcon:
    return QIcon(_bgr_to_pixmap(bgr))


def _make_effect_icon(fx_dict: dict) -> QIcon:
    sample = _make_sample_scene()
    c = Clip(effects=[EffectItem(name=fx_dict["name"], params=fx_dict.get("params", {}))])
    out = FrameCompositor._apply_effects(sample, c)
    return _bgr_to_icon(out)


def _make_transition_icon(name: str) -> QIcon:
    import numpy as np
    w, h = 96, 54
    bg = _make_sample_scene(w, h, phase=0.2, alt=True)
    fg_bgr = _make_sample_scene(w, h, phase=0.2, alt=False)
    alpha = np.full((h, w, 1), 255, dtype=np.uint8)
    fg_bgra = np.concatenate([fg_bgr, alpha], axis=2)

    c = Clip(duration=1.0, transition_in=TransitionItem(name=name, duration=1.0))
    fg_tr = FrameCompositor._apply_transitions(fg_bgra, c, local_t=0.5)
    out = FrameCompositor._composite(bg, fg_tr, c, timeline_time=0.5)
    return _bgr_to_icon(out)


class AnimatedPreviewBox(QLabel):
    """Live looping video preview box for hovered/selected Effects and Transitions."""

    def __init__(self, mode: str, parent=None):
        super().__init__(parent)
        self.mode = mode  # "effect" or "transition"
        self.active_item = None
        self._phase = 0.0
        self.setFixedHeight(118)
        self.setAlignment(Qt.AlignCenter)
        self.setStyleSheet("background-color: #0B0C10; border: 1px solid #2A2E39; border-radius: 6px; color: #9AA0AE;")
        self.setText("Hover or select an item for live video preview")
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

    def set_item(self, item):
        self.active_item = item
        if not self._timer.isActive():
            self._timer.start(80)  # 12.5 fps low-CPU animated preview
        self._tick()

    def set_running(self, running: bool):
        if running and self.active_item is not None:
            if not self._timer.isActive():
                self._timer.start(80)
        else:
            self._timer.stop()

    def _tick(self):
        if self.active_item is None:
            return
        import numpy as np
        w, h = 224, 112
        self._phase = (self._phase + 0.035) % 1.0

        if self.mode == "effect":
            frame = _make_sample_scene(w, h, phase=self._phase, alt=False)
            c = Clip(effects=[EffectItem(name=self.active_item["name"], params=self.active_item.get("params", {}))])
            out = FrameCompositor._apply_effects(frame, c)
        else:
            bg = _make_sample_scene(w, h, phase=self._phase, alt=True)
            fg_bgr = _make_sample_scene(w, h, phase=self._phase, alt=False)
            alpha = np.full((h, w, 1), 255, dtype=np.uint8)
            fg_bgra = np.concatenate([fg_bgr, alpha], axis=2)
            # Loop transition from 0.0 -> 1.0 smoothly
            p = self._phase
            c = Clip(duration=1.0, transition_in=TransitionItem(name=self.active_item, duration=1.0))
            fg_tr = FrameCompositor._apply_transitions(fg_bgra, c, local_t=p)
            out = FrameCompositor._composite(bg, fg_tr, c, timeline_time=p)

        pix = _bgr_to_pixmap(out)
        self.setPixmap(pix.scaled(self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))


class DraggableResourceList(QListWidget):
    """QListWidget that preserves multi-selection on drag and initiates custom QMimeData drags."""

    def __init__(self, mime_type: str, serializer, parent=None):
        super().__init__(parent)
        self.mime_type = mime_type
        self.serializer = serializer
        self._drag_start_pos = None
        self._pending_single_item = None
        self.setDragEnabled(True)
        self.setDragDropMode(QListWidget.DragOnly)

    def mousePressEvent(self, ev):
        if ev.button() == Qt.LeftButton and not (ev.modifiers() & (Qt.ControlModifier | Qt.ShiftModifier)):
            it = self.itemAt(ev.position().toPoint())
            if it is not None:
                self._drag_start_pos = ev.position().toPoint()
                if it.isSelected() and len(self.selectedItems()) > 1:
                    self._pending_single_item = it
                else:
                    self._pending_single_item = None
                    self.setCurrentItem(it, QItemSelectionModel.ClearAndSelect)
                ev.accept()
                return
        self._drag_start_pos = None
        self._pending_single_item = None
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev):
        if self._drag_start_pos is not None and (ev.buttons() & Qt.LeftButton):
            from PySide6.QtWidgets import QApplication
            if (ev.position().toPoint() - self._drag_start_pos).manhattanLength() >= QApplication.startDragDistance():
                self._pending_single_item = None
                self._drag_start_pos = None
                self.startDrag(Qt.CopyAction)
                return
        super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev):
        if self._pending_single_item is not None and ev.button() == Qt.LeftButton:
            it = self._pending_single_item
            self._pending_single_item = None
            self._drag_start_pos = None
            self.setCurrentItem(it, QItemSelectionModel.ClearAndSelect)
            return
        self._pending_single_item = None
        self._drag_start_pos = None
        super().mouseReleaseEvent(ev)

    def startDrag(self, supportedActions):
        items = self.selectedItems()
        if not items:
            cur = self.currentItem()
            items = [cur] if cur else []
        if not items:
            return
        if self.mime_type == "application/x-openfilmora-media":
            ids = [it.data(Qt.UserRole).id for it in items if it.data(Qt.UserRole) is not None]
            if not ids:
                return
            payload = json.dumps(ids)
        else:
            data = items[0].data(Qt.UserRole)
            if data is None:
                return
            payload = self.serializer(data)
            if not payload:
                return
        mime = QMimeData()
        mime.setData(self.mime_type, payload.encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        if not items[0].icon().isNull():
            drag.setPixmap(items[0].icon().pixmap(64, 36))
        drag.exec(Qt.CopyAction)


class MediaPanel(QWidget):
    import_requested = Signal()
    files_dropped = Signal(list)                 # list[str] from OS file manager
    add_media_to_timeline = Signal(object)       # MediaItem
    add_title_to_timeline = Signal(dict)         # Title template dict
    apply_transition = Signal(str, bool)         # name, is_in
    apply_effect = Signal(dict)                  # effect dict
    apply_lut = Signal(str)                      # path to .cube
    run_ai_tool = Signal(str)                    # tool_id

    def __init__(self, project: Project, parent=None):
        super().__init__(parent)
        self.project = project
        self.setAcceptDrops(True)
        self._build_ui()

    def dragEnterEvent(self, ev):
        if ev.mimeData().hasUrls():
            ev.acceptProposedAction()

    def dropEvent(self, ev):
        if ev.mimeData().hasUrls():
            paths = [u.toLocalFile() for u in ev.mimeData().urls() if u.isLocalFile()]
            if paths:
                self.files_dropped.emit(paths)
            ev.acceptProposedAction()

    def _build_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        self.tabs.addTab(self._build_media_tab(), "Media")
        self.tabs.addTab(self._build_titles_tab(), "Titles")
        self.tabs.addTab(self._build_transitions_tab(), "Transitions")
        self.tabs.addTab(self._build_effects_tab(), "Effects")
        self.tabs.addTab(self._build_luts_tab(), "3D LUTs")
        self.tabs.addTab(self._build_ai_tab(), "AI Tools")
        self.tabs.currentChanged.connect(self._on_tab_changed)

    def _on_tab_changed(self, idx: int):
        self.trans_preview.set_running(idx == 2)
        self.fx_preview.set_running(idx == 3)

    def _build_media_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)

        top = QHBoxLayout()
        btn_imp = QPushButton("+ Import Media")
        btn_imp.clicked.connect(self.import_requested.emit)
        btn_matte = QPushButton("+ Color Matte")
        btn_matte.clicked.connect(self._add_color_matte)
        top.addWidget(btn_imp)
        top.addWidget(btn_matte)
        v.addLayout(top)

        self.media_search = QLineEdit()
        self.media_search.setPlaceholderText("Search media bin (or drag files here)...")
        self.media_search.textChanged.connect(self.refresh_media_bin)
        v.addWidget(self.media_search)

        self.media_list = DraggableResourceList(
            "application/x-openfilmora-media",
            lambda m: m.id,
        )
        self.media_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.media_list.setViewMode(QListWidget.IconMode)
        self.media_list.setFlow(QListWidget.LeftToRight)
        self.media_list.setWrapping(True)
        self.media_list.setResizeMode(QListWidget.Adjust)
        self.media_list.setMovement(QListWidget.Static)
        self.media_list.setWordWrap(True)
        self.media_list.setSpacing(4)
        self.media_list.setIconSize(QSize(72, 42))
        self.media_list.setGridSize(QSize(96, 80))
        self.media_list.itemDoubleClicked.connect(self._on_media_double_click)
        self.media_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.media_list.customContextMenuRequested.connect(self._on_media_context)
        v.addWidget(self.media_list)

        btn_add = QPushButton("Add Selected to Timeline (or Drag to Timeline)")
        btn_add.clicked.connect(self._on_add_selected_media)
        v.addWidget(btn_add)
        return w

    def _on_media_context(self, pos):
        it = self.media_list.itemAt(pos)
        if not it:
            return
        m: MediaItem = it.data(Qt.UserRole)
        menu = QMenu(self)
        a_add = menu.addAction("Add to Timeline")
        a_proxy = menu.addAction("Generate 540p Proxy (Smooth Playback)") if m.media_type == MediaType.VIDEO else None
        a_rm = menu.addAction("Remove from Media Bin")
        act = menu.exec(self.media_list.mapToGlobal(pos))
        if act == a_add:
            self.add_media_to_timeline.emit(m)
        elif a_proxy and act == a_proxy:
            p = generate_proxy(m.path, m.id)
            if p:
                m.proxy_path = p
                QMessageBox.information(self, "Proxy Ready", f"540p proxy generated for {m.name}.")
        elif act == a_rm:
            if m in self.project.media_bin:
                self.project.media_bin.remove(m)
                self.refresh_media_bin()

    def _build_titles_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("Drag or double-click a Title template:"))
        self.titles_list = DraggableResourceList(
            "application/x-openfilmora-title",
            lambda d: json.dumps(d),
        )
        for t in TITLE_TEMPLATES:
            item = QListWidgetItem(f"T  {t['name']}  ({t['animation']})")
            item.setData(Qt.UserRole, t)
            self.titles_list.addItem(item)
        self.titles_list.itemDoubleClicked.connect(
            lambda it: self.add_title_to_timeline.emit(it.data(Qt.UserRole))
        )
        v.addWidget(self.titles_list)
        return w

    def _build_transitions_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self.trans_preview = AnimatedPreviewBox("transition")
        v.addWidget(self.trans_preview)
        v.addWidget(QLabel("Hover to preview • Drag onto clip or click Apply:"))
        self.trans_list = DraggableResourceList(
            "application/x-openfilmora-transition",
            lambda name: name,
        )
        self.trans_list.setMouseTracking(True)
        self.trans_list.setIconSize(QSize(84, 48))
        for tr in TRANSITIONS_CATALOG:
            it = QListWidgetItem(f"{tr['name']}\n[{tr['category']}] {tr['desc']}")
            it.setData(Qt.UserRole, tr["name"])
            it.setIcon(_make_transition_icon(tr["name"]))
            self.trans_list.addItem(it)
        self.trans_list.itemEntered.connect(lambda it: self.trans_preview.set_item(it.data(Qt.UserRole)))
        self.trans_list.currentItemChanged.connect(
            lambda cur, _: self.trans_preview.set_item(cur.data(Qt.UserRole)) if cur else None
        )
        self.trans_list.itemDoubleClicked.connect(
            lambda it: self.apply_transition.emit(it.data(Qt.UserRole), True)
        )
        self.trans_preview.set_item(TRANSITIONS_CATALOG[0]["name"])
        self.trans_preview.set_running(False)
        v.addWidget(self.trans_list)

        btns = QHBoxLayout()
        b_in = QPushButton("Apply as Intro (In)")
        b_out = QPushButton("Apply as Outro (Out)")
        b_in.clicked.connect(lambda: self._emit_trans(True))
        b_out.clicked.connect(lambda: self._emit_trans(False))
        btns.addWidget(b_in)
        btns.addWidget(b_out)
        v.addLayout(btns)
        return w

    def _emit_trans(self, is_in: bool):
        it = self.trans_list.currentItem()
        if it:
            self.apply_transition.emit(it.data(Qt.UserRole), is_in)

    def _build_effects_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        self.fx_preview = AnimatedPreviewBox("effect")
        v.addWidget(self.fx_preview)
        v.addWidget(QLabel("Hover to preview • Drag onto clip or double-click:"))
        self.fx_list = DraggableResourceList(
            "application/x-openfilmora-effect",
            lambda d: json.dumps(d),
        )
        self.fx_list.setMouseTracking(True)
        self.fx_list.setIconSize(QSize(84, 48))
        for fx in EFFECTS_CATALOG:
            it = QListWidgetItem(f"{fx['name']}\n[{fx['category']}]")
            it.setData(Qt.UserRole, fx)
            it.setIcon(_make_effect_icon(fx))
            self.fx_list.addItem(it)
        self.fx_list.itemEntered.connect(lambda it: self.fx_preview.set_item(it.data(Qt.UserRole)))
        self.fx_list.currentItemChanged.connect(
            lambda cur, _: self.fx_preview.set_item(cur.data(Qt.UserRole)) if cur else None
        )
        self.fx_list.itemDoubleClicked.connect(
            lambda it: self.apply_effect.emit(it.data(Qt.UserRole))
        )
        self.fx_preview.set_item(EFFECTS_CATALOG[0])
        self.fx_preview.set_running(False)
        v.addWidget(self.fx_list)
        return w

    def _build_luts_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        btn_load = QPushButton("Browse .CUBE 3D LUT File...")
        btn_load.clicked.connect(self._browse_lut)
        v.addWidget(btn_load)

        self.lut_list = DraggableResourceList(
            "application/x-openfilmora-lut",
            lambda p: p,
        )
        default_lut_dirs = [
            Path("/home/kali-prem/YouTube TOols/filmora_extracted/app/16.1.11.23256/configs/ColorAnd3dLutPreset/CubeLUTFiles"),
        ]
        for d in default_lut_dirs:
            if d.exists():
                for f in sorted(d.glob("*.CUBE")) + sorted(d.glob("*.cube")):
                    it = QListWidgetItem(f.stem)
                    it.setData(Qt.UserRole, str(f))
                    self.lut_list.addItem(it)
        self.lut_list.itemDoubleClicked.connect(
            lambda it: self.apply_lut.emit(it.data(Qt.UserRole))
        )
        v.addWidget(self.lut_list)

        btn_clear = QPushButton("Clear LUT on Selected Clip")
        btn_clear.clicked.connect(lambda: self.apply_lut.emit(""))
        v.addWidget(btn_clear)
        return w

    def _browse_lut(self):
        path, _ = QFileDialog.getOpenFileName(self, "Select 3D LUT (.cube)", "", "CUBE LUT (*.cube *.CUBE)")
        if path:
            it = QListWidgetItem(Path(path).stem)
            it.setData(Qt.UserRole, path)
            self.lut_list.addItem(it)
            self.apply_lut.emit(path)

    def _build_ai_tab(self) -> QWidget:
        from PySide6.QtWidgets import QScrollArea
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("Local AI & Vision Tools (apply to selected clip(s)):"))

        tools = [
            ("scene_detect", "✂ AI Scene Detection (Auto Split Cuts)"),
            ("stabilize", "🎥 AI Video Stabilization (Optical Flow)"),
            ("auto_reframe", "📐 AI Auto Reframe (Center Subject)"),
            ("ai_auto_color", "🎨 AI Auto Color & Exposure Enhance"),
            ("ai_portrait_blur", "📷 AI Portrait Background Blur (Bokeh)"),
            ("ai_face_blur", "🛡 AI Auto Face Privacy Blur / Mosaic"),
            ("ai_video_denoise", "✨ AI Video Denoise (Low-Light Clean)"),
            ("chroma_green", "🟩 AI Smart Green Screen / Chroma Key"),
            ("ai_motion_track", "🎯 AI Motion Track (Follow Subject Keyframes)"),
            ("ai_highlights", "⭐ AI Smart Highlight Detector (Markers)"),
            ("beat_detect", "🎵 AI Beat Detection (Add Beat Markers)"),
            ("silence_detect", "🔇 AI Silence Detection (Auto-Cut Gaps)"),
            ("ai_loudness_norm", "🔊 AI Loudness Normalize (-14 LUFS)"),
            ("ai_speech_enhance", "🎙 AI Voice / Speech Clarity Enhance"),
        ]
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QWidget()
        iv = QVBoxLayout(inner)
        for tid, label in tools:
            btn = QPushButton(label)
            btn.setStyleSheet("text-align: left; padding: 7px 10px;")
            btn.clicked.connect(lambda checked=False, t=tid: self.run_ai_tool.emit(t))
            iv.addWidget(btn)
        iv.addStretch()
        scroll.setWidget(inner)
        v.addWidget(scroll)
        return w

    def _add_color_matte(self):
        from PySide6.QtWidgets import QColorDialog
        col = QColorDialog.getColor(QColor("#1E293B"), self, "Choose Color Matte")
        if col.isValid():
            item = MediaItem(
                name=f"Color ({col.name()})",
                media_type=MediaType.COLOR,
                duration=5.0,
                has_audio=False,
                color_hex=col.name(),
            )
            self.project.media_bin.insert(0, item)
            self.refresh_media_bin()
            self.add_media_to_timeline.emit(item)

    def refresh_media_bin(self):
        q = self.media_search.text().strip().lower()
        self.media_list.clear()
        for m in self.project.media_bin:
            if q and q not in m.name.lower():
                continue
            short_name = m.name if len(m.name) <= 13 else (m.name[:11] + "…")
            label = f"{short_name}\n{m.duration:.1f}s"
            it = QListWidgetItem(label)
            it.setToolTip(f"{m.name} ({m.media_type.value.upper()} • {m.duration:.1f}s)")
            it.setData(Qt.UserRole, m)
            if m.thumbnail_path and os.path.exists(m.thumbnail_path):
                it.setIcon(QIcon(m.thumbnail_path))
            elif m.media_type == MediaType.COLOR:
                px = QPixmap(64, 36)
                px.fill(QColor(m.color_hex))
                it.setIcon(QIcon(px))
            self.media_list.addItem(it)

    def _on_media_double_click(self, item: QListWidgetItem):
        m = item.data(Qt.UserRole)
        if m:
            self.add_media_to_timeline.emit(m)

    def _on_add_selected_media(self):
        items = self.media_list.selectedItems()
        if not items:
            cur = self.media_list.currentItem()
            items = [cur] if cur else []
        for it in items:
            m = it.data(Qt.UserRole)
            if m:
                self.add_media_to_timeline.emit(m)
