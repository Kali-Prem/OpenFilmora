"""Dialogs for Export, Project Settings, and Screen Recording."""
from __future__ import annotations

from datetime import datetime
import os
from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressBar,
    QPushButton, QSpinBox, QVBoxLayout
)

from core.models import Project
from core.platform_utils import default_export_dir
from core.presets import ASPECT_RATIOS, EXPORT_PRESETS
from engine.exporter import ExportWorker
from engine.recorder import ScreenRecorder


class ProjectSettingsDialog(QDialog):
    def __init__(self, project: Project, parent=None):
        super().__init__(parent)
        self.project = project
        self.setWindowTitle("Project Settings")
        self.setMinimumWidth(380)

        v = QVBoxLayout(self)
        f = QFormLayout()

        self.cmb_aspect = QComboBox()
        self.cmb_aspect.addItems(list(ASPECT_RATIOS.keys()))
        self.sp_w = QSpinBox()
        self.sp_w.setRange(320, 7680)
        self.sp_w.setValue(project.width)
        self.sp_h = QSpinBox()
        self.sp_h.setRange(240, 4320)
        self.sp_h.setValue(project.height)
        self.cmb_fps = QComboBox()
        self.cmb_fps.addItems(["24", "25", "30", "50", "60"])
        self.cmb_fps.setCurrentText(str(int(project.fps)))

        self.cmb_aspect.currentTextChanged.connect(self._on_preset)

        f.addRow("Aspect Ratio Preset:", self.cmb_aspect)
        f.addRow("Width (px):", self.sp_w)
        f.addRow("Height (px):", self.sp_h)
        f.addRow("Frame Rate (FPS):", self.cmb_fps)
        v.addLayout(f)

        btns = QHBoxLayout()
        ok = QPushButton("Apply")
        cancel = QPushButton("Cancel")
        ok.clicked.connect(self._apply)
        cancel.clicked.connect(self.reject)
        btns.addWidget(ok)
        btns.addWidget(cancel)
        v.addLayout(btns)

    def _on_preset(self, key: str):
        w, h = ASPECT_RATIOS[key]
        self.sp_w.setValue(w)
        self.sp_h.setValue(h)

    def _apply(self):
        self.project.width = self.sp_w.value()
        self.project.height = self.sp_h.value()
        self.project.fps = float(self.cmb_fps.currentText())
        self.accept()


def _unique_export_path(path: str) -> str:
    """Return a non-overwriting file path by appending _1, _2, ... if path already exists."""
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    idx = 1
    while os.path.exists(f"{base}_{idx}{ext}"):
        idx += 1
    return f"{base}_{idx}{ext}"


class ExportDialog(QDialog):
    def __init__(self, project: Project, parent=None):
        super().__init__(parent)
        self.project = project
        self.worker: ExportWorker | None = None
        self.setWindowTitle("Export Video / Audio")
        self.setMinimumWidth(460)

        v = QVBoxLayout(self)
        f = QFormLayout()

        self.cmb_preset = QComboBox()
        self.cmb_preset.addItems(list(EXPORT_PRESETS.keys()))
        self.cmb_preset.currentTextChanged.connect(self._on_preset)

        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        default_out = _unique_export_path(os.path.join(default_export_dir(), f"export_{ts}.mp4"))
        self.ed_path = QLineEdit(default_out)
        btn_browse = QPushButton("Browse...")
        btn_browse.clicked.connect(self._browse)
        row_p = QHBoxLayout()
        row_p.addWidget(self.ed_path)
        row_p.addWidget(btn_browse)

        self.sp_w = QSpinBox()
        self.sp_w.setRange(320, 7680)
        self.sp_w.setValue(project.width)
        self.sp_h = QSpinBox()
        self.sp_h.setRange(240, 4320)
        self.sp_h.setValue(project.height)
        self.sp_fps = QSpinBox()
        self.sp_fps.setRange(10, 120)
        self.sp_fps.setValue(int(project.fps))
        self.sp_crf = QSpinBox()
        self.sp_crf.setRange(0, 51)
        self.sp_crf.setValue(20)

        self.cmb_speed = QComboBox()
        self.cmb_speed.addItems(["Ultra Fast (ultrafast)", "Fast (veryfast)", "Balanced (medium)"])
        self.chk_gpu = QCheckBox("Use Hardware GPU Acceleration (NVENC / AMF / QSV / VAAPI)")
        self.chk_gpu.setChecked(True)

        f.addRow("Format Preset:", self.cmb_preset)
        f.addRow("Output File:", row_p)
        f.addRow("Resolution W:", self.sp_w)
        f.addRow("Resolution H:", self.sp_h)
        f.addRow("FPS:", self.sp_fps)
        f.addRow("Quality (CRF):", self.sp_crf)
        f.addRow("Export Speed:", self.cmb_speed)
        f.addRow(self.chk_gpu)
        v.addLayout(f)

        self.pbar = QProgressBar()
        self.pbar.setValue(0)
        self.lbl_status = QLabel("Ready to export.")
        v.addWidget(self.pbar)
        v.addWidget(self.lbl_status)

        btns = QHBoxLayout()
        self.btn_export = QPushButton("Start Export")
        self.btn_export.setObjectName("ExportBtn")
        self.btn_cancel = QPushButton("Close")
        self.btn_export.clicked.connect(self._start_export)
        self.btn_cancel.clicked.connect(self._cancel_or_close)
        btns.addWidget(self.btn_export)
        btns.addWidget(self.btn_cancel)
        v.addLayout(btns)

    def _on_preset(self, name: str):
        info = EXPORT_PRESETS[name]
        base = os.path.splitext(self.ed_path.text())[0]
        self.ed_path.setText(f"{base}.{info['ext']}")
        if info["crf"] > 0:
            self.sp_crf.setValue(info["crf"])

    def _browse(self):
        ext = EXPORT_PRESETS[self.cmb_preset.currentText()]["ext"]
        p, _ = QFileDialog.getSaveFileName(self, "Export Output", self.ed_path.text(), f"*.{ext}")
        if p:
            self.ed_path.setText(p)

    def _start_export(self):
        info = EXPORT_PRESETS[self.cmb_preset.currentText()]
        out_path = self.ed_path.text().strip()
        if not out_path:
            return
        out_path = _unique_export_path(out_path)
        self.ed_path.setText(out_path)
        self.btn_export.setEnabled(False)
        self.btn_cancel.setText("Cancel")
        preset_map = {
            "Fast (veryfast)": "veryfast",
            "Ultra Fast (ultrafast)": "ultrafast",
            "Balanced (medium)": "medium",
        }
        self.worker = ExportWorker(
            project=self.project,
            out_path=out_path,
            width=self.sp_w.value(),
            height=self.sp_h.value(),
            fps=float(self.sp_fps.value()),
            vcodec=info["vcodec"],
            acodec=info["acodec"],
            crf=self.sp_crf.value(),
            audio_only=(info["vcodec"] == ""),
            preset=preset_map.get(self.cmb_speed.currentText(), "ultrafast"),
            use_gpu=self.chk_gpu.isChecked(),
        )
        self.worker.progress.connect(self._on_progress)
        self.worker.finished_ok.connect(self._on_done)
        self.worker.failed.connect(self._on_fail)
        self.worker.start()

    def _on_progress(self, pct: int, msg: str):
        self.pbar.setValue(pct)
        self.lbl_status.setText(msg)

    def _on_done(self, path: str):
        self.btn_export.setEnabled(True)
        self.btn_cancel.setText("Close")
        QMessageBox.information(self, "Export Complete", f"Saved to:\n{path}")

    def _on_fail(self, err: str):
        self.btn_export.setEnabled(True)
        self.btn_cancel.setText("Close")
        self.lbl_status.setText("Export stopped.")
        QMessageBox.warning(self, "Export", err)

    def _cancel_or_close(self):
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
        else:
            self.reject()


class ScreenRecordDialog(QDialog):
    recording_finished = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.recorder = ScreenRecorder()
        self.setWindowTitle("Screen & Audio Recorder")
        self.setMinimumWidth(380)

        v = QVBoxLayout(self)
        f = QFormLayout()
        self.ed_out = QLineEdit(os.path.join(default_export_dir(), "screen_recording.mp4"))
        self.sp_fps = QSpinBox()
        self.sp_fps.setRange(10, 60)
        self.sp_fps.setValue(30)
        self.chk_audio = QCheckBox("Record System/Mic Audio (PulseAudio)")
        self.chk_audio.setChecked(True)

        f.addRow("Save To:", self.ed_out)
        f.addRow("FPS:", self.sp_fps)
        f.addRow(self.chk_audio)
        v.addLayout(f)

        self.lbl_state = QLabel("Idle")
        v.addWidget(self.lbl_state)

        btns = QHBoxLayout()
        self.btn_rec = QPushButton("● Start Recording")
        self.btn_stop = QPushButton("■ Stop & Import")
        self.btn_stop.setEnabled(False)
        self.btn_rec.clicked.connect(self._start)
        self.btn_stop.clicked.connect(self._stop)
        btns.addWidget(self.btn_rec)
        btns.addWidget(self.btn_stop)
        v.addLayout(btns)

    def _start(self):
        out = self.ed_out.text().strip()
        if not out:
            return
        self.recorder.start(out, fps=self.sp_fps.value(), record_audio=self.chk_audio.isChecked())
        self.btn_rec.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.lbl_state.setText("Recording X11 screen...")

    def _stop(self):
        out = self.recorder.stop()
        self.btn_rec.setEnabled(True)
        self.btn_stop.setEnabled(False)
        self.lbl_state.setText("Saved: " + out)
        if out and os.path.exists(out):
            self.recording_finished.emit(out)
        self.accept()
