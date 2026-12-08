"""Right Context-Sensitive Inspector Panel (Video, Color, Audio/EQ, Speed Ramp, Keyframes, Text)."""
from __future__ import annotations

import copy
from typing import Callable, Optional
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QUndoStack
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QListWidget, QPushButton,
    QScrollArea, QSlider, QSpinBox, QTabWidget, QTextEdit, QVBoxLayout, QWidget
)

from core.commands import ClipsStateCommand, snapshot_clip
from core.models import Clip, Keyframe, MediaType
from core.presets import SPEED_RAMP_PRESETS
from engine.audio import EQ_FREQS


class SliderSpinBox(QWidget):
    """Horizontal slider paired with a compact numeric spinbox on the right (Filmora-style)."""
    valueChanged = Signal(float)

    def __init__(self, lo: float, hi: float, step: float, val: float, decimals: int = 2, parent=None):
        super().__init__(parent)
        self._scale = int(round(1.0 / min(step, 1.0))) if step < 1.0 else 1
        if step == 0.05:
            self._scale = 20
        elif step == 0.01:
            self._scale = 100
        elif step == 0.1:
            self._scale = 10
        else:
            self._scale = 1

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(int(round(lo * self._scale)), int(round(hi * self._scale)))
        self.slider.setValue(int(round(val * self._scale)))

        self.spin = QDoubleSpinBox()
        self.spin.setRange(lo, hi)
        self.spin.setSingleStep(step)
        self.spin.setDecimals(decimals)
        self.spin.setValue(val)
        self.spin.setFixedWidth(74)

        lay.addWidget(self.slider, 1)
        lay.addWidget(self.spin)

        self.slider.valueChanged.connect(self._on_slider)
        self.spin.valueChanged.connect(self._on_spin)

    def _on_slider(self, iv: int):
        fv = iv / self._scale
        self.spin.blockSignals(True)
        self.spin.setValue(fv)
        self.spin.blockSignals(False)
        self.valueChanged.emit(fv)

    def _on_spin(self, fv: float):
        self.slider.blockSignals(True)
        self.slider.setValue(int(round(fv * self._scale)))
        self.slider.blockSignals(False)
        self.valueChanged.emit(fv)

    def value(self) -> float:
        return self.spin.value()

    def setValue(self, val: float):
        self.spin.blockSignals(True)
        self.slider.blockSignals(True)
        self.spin.setValue(val)
        self.slider.setValue(int(round(val * self._scale)))
        self.spin.blockSignals(False)
        self.slider.blockSignals(False)


class InspectorPanel(QWidget):
    clip_modified = Signal()

    def __init__(self, get_playhead_cb: Callable[[], float], undo_stack: Optional[QUndoStack] = None, parent=None):
        super().__init__(parent)
        self.clips: list[Clip] = []
        self.clip: Optional[Clip] = None
        self.get_playhead = get_playhead_cb
        self.undo_stack = undo_stack
        self._updating = False
        self._build_ui()

    def _commit_edit(self, desc: str, before: list[dict], merge_id: int = -1):
        if self.undo_stack is not None and self.clips:
            after = [snapshot_clip(c) for c in self.clips]
            self.undo_stack.push(
                ClipsStateCommand(desc, self.clips, before, after, self.clip_modified.emit, merge_id=merge_id)
            )
        else:
            self.clip_modified.emit()

    def _build_ui(self):
        v = QVBoxLayout(self)
        v.setContentsMargins(4, 4, 4, 4)

        self.lbl_header = QLabel("No Clip Selected")
        self.lbl_header.setStyleSheet("font-weight: 700; color: #00D2B8; padding: 4px;")
        v.addWidget(self.lbl_header)

        self.tabs = QTabWidget()
        v.addWidget(self.tabs)

        self.tabs.addTab(self._scroll(self._build_video_tab()), "Video")
        self.tabs.addTab(self._scroll(self._build_color_tab()), "Color")
        self.tabs.addTab(self._scroll(self._build_audio_tab()), "Audio")
        self.tabs.addTab(self._scroll(self._build_speed_tab()), "Speed")
        self.tabs.addTab(self._scroll(self._build_text_tab()), "Text")
        self.tabs.addTab(self._scroll(self._build_keyframe_tab()), "Keyframes")
        self.setEnabled(False)

    @staticmethod
    def _scroll(widget: QWidget) -> QScrollArea:
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setWidget(widget)
        return sa

    def _build_video_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)

        # Transform
        g_tr = QGroupBox("Transform & Blend")
        f = QFormLayout(g_tr)
        self.sp_scale = self._dspin(0.05, 5.0, 0.05, 1.0, self._apply_video)
        self.sp_px = self._dspin(-2000, 2000, 5, 0.0, self._apply_video)
        self.sp_py = self._dspin(-2000, 2000, 5, 0.0, self._apply_video)
        self.sp_rot = self._dspin(-360, 360, 1, 0.0, self._apply_video)
        self.sp_op = self._dspin(0.0, 1.0, 0.05, 1.0, self._apply_video)
        self.cmb_blend = QComboBox()
        self.cmb_blend.addItems(["normal", "multiply", "screen", "overlay", "add"])
        self.cmb_blend.currentTextChanged.connect(self._apply_video)
        self.chk_fliph = QCheckBox("Flip Horizontal")
        self.chk_flipv = QCheckBox("Flip Vertical")
        self.chk_fliph.toggled.connect(self._apply_video)
        self.chk_flipv.toggled.connect(self._apply_video)

        f.addRow("Scale:", self.sp_scale)
        f.addRow("Position X:", self.sp_px)
        f.addRow("Position Y:", self.sp_py)
        f.addRow("Rotation (°):", self.sp_rot)
        f.addRow("Opacity:", self.sp_op)
        f.addRow("Blend Mode:", self.cmb_blend)
        f.addRow(self.chk_fliph, self.chk_flipv)
        v.addWidget(g_tr)

        # Chroma Key
        g_ck = QGroupBox("Chroma Key (Green Screen)")
        fck = QFormLayout(g_ck)
        self.chk_ck = QCheckBox("Enable Chroma Key")
        self.chk_ck.toggled.connect(self._apply_video)
        self.btn_ck_color = QPushButton("#00FF00")
        self.btn_ck_color.clicked.connect(self._pick_ck_color)
        self.sp_ck_tol = self._dspin(1, 100, 1, 35, self._apply_video)
        self.sp_ck_fea = self._dspin(0, 50, 1, 5, self._apply_video)
        fck.addRow(self.chk_ck)
        fck.addRow("Key Color:", self.btn_ck_color)
        fck.addRow("Tolerance:", self.sp_ck_tol)
        fck.addRow("Edge Feather:", self.sp_ck_fea)
        v.addWidget(g_ck)

        # Mask
        g_mk = QGroupBox("Mask")
        fmk = QFormLayout(g_mk)
        self.cmb_mask = QComboBox()
        self.cmb_mask.addItems(["none", "rectangle", "circle", "linear", "vignette"])
        self.cmb_mask.currentTextChanged.connect(self._apply_video)
        self.sp_mk_w = self._dspin(0.05, 1.0, 0.05, 0.6, self._apply_video)
        self.sp_mk_h = self._dspin(0.05, 1.0, 0.05, 0.6, self._apply_video)
        self.sp_mk_fea = self._dspin(0.0, 0.5, 0.01, 0.05, self._apply_video)
        self.chk_mk_inv = QCheckBox("Invert Mask")
        self.chk_mk_inv.toggled.connect(self._apply_video)
        fmk.addRow("Shape:", self.cmb_mask)
        fmk.addRow("Width:", self.sp_mk_w)
        fmk.addRow("Height:", self.sp_mk_h)
        fmk.addRow("Feather:", self.sp_mk_fea)
        fmk.addRow(self.chk_mk_inv)
        v.addWidget(g_mk)

        # Applied Effects
        g_fx = QGroupBox("Applied Effects")
        vfx = QVBoxLayout(g_fx)
        self.fx_list = QListWidget()
        self.fx_list.setMaximumHeight(110)
        btn_rm_fx = QPushButton("Remove Selected Effect")
        btn_rm_fx.clicked.connect(self._remove_effect)
        vfx.addWidget(self.fx_list)
        vfx.addWidget(btn_rm_fx)
        v.addWidget(g_fx)

        v.addStretch()
        return w

    def _build_color_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        g = QGroupBox("Color Grading & 3D LUT")
        f = QFormLayout(g)

        self.sp_bright = self._dspin(-100, 100, 2, 0, self._apply_color)
        self.sp_cont = self._dspin(-100, 100, 2, 0, self._apply_color)
        self.sp_sat = self._dspin(-100, 100, 2, 0, self._apply_color)
        self.sp_exp = self._dspin(-100, 100, 2, 0, self._apply_color)
        self.sp_gamma = self._dspin(0.2, 3.0, 0.05, 1.0, self._apply_color)
        self.sp_temp = self._dspin(-100, 100, 2, 0, self._apply_color)
        self.sp_tint = self._dspin(-100, 100, 2, 0, self._apply_color)
        self.lbl_lut = QLabel("None")
        self.sp_lut_int = self._dspin(0.0, 1.0, 0.05, 1.0, self._apply_color)

        f.addRow("Brightness:", self.sp_bright)
        f.addRow("Contrast:", self.sp_cont)
        f.addRow("Saturation:", self.sp_sat)
        f.addRow("Exposure:", self.sp_exp)
        f.addRow("Gamma:", self.sp_gamma)
        f.addRow("Temperature:", self.sp_temp)
        f.addRow("Tint:", self.sp_tint)
        f.addRow("Active LUT:", self.lbl_lut)
        f.addRow("LUT Strength:", self.sp_lut_int)

        btn_reset = QPushButton("Reset Color")
        btn_reset.clicked.connect(self._reset_color)
        v.addWidget(g)
        v.addWidget(btn_reset)
        v.addStretch()
        return w

    def _build_audio_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        g = QGroupBox("Audio Mix & DSP")
        f = QFormLayout(g)
        self.sp_vol = self._dspin(0.0, 3.0, 0.1, 1.0, self._apply_audio)
        self.chk_mute = QCheckBox("Mute Clip Audio")
        self.chk_mute.toggled.connect(self._apply_audio)
        self.sp_fin = self._dspin(0.0, 10.0, 0.1, 0.0, self._apply_audio)
        self.sp_fout = self._dspin(0.0, 10.0, 0.1, 0.0, self._apply_audio)
        self.sp_pitch = self._dspin(-12.0, 12.0, 0.5, 0.0, self._apply_audio)
        self.chk_denoise = QCheckBox("AI Audio Denoise")
        self.chk_denoise.toggled.connect(self._apply_audio)
        self.chk_comp = QCheckBox("Auto Compressor")
        self.chk_comp.toggled.connect(self._apply_audio)

        f.addRow("Volume (1.0=100%):", self.sp_vol)
        f.addRow(self.chk_mute)
        f.addRow("Fade In (s):", self.sp_fin)
        f.addRow("Fade Out (s):", self.sp_fout)
        f.addRow("Pitch (semitones):", self.sp_pitch)
        f.addRow(self.chk_denoise, self.chk_comp)
        v.addWidget(g)

        g_eq = QGroupBox("10-Band Equalizer (-12 to +12 dB)")
        feq = QFormLayout(g_eq)
        self.eq_sliders = []
        for freq in EQ_FREQS:
            sl = self._dspin(-12, 12, 1, 0, self._apply_audio, decimals=0)
            self.eq_sliders.append(sl)
            feq.addRow(f"{freq} Hz:", sl)
        v.addWidget(g_eq)
        v.addStretch()
        return w

    def _build_speed_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        g = QGroupBox("Speed & Speed Ramping")
        f = QFormLayout(g)
        self.sp_speed = self._dspin(0.1, 10.0, 0.1, 1.0, self._apply_speed)
        self.chk_rev = QCheckBox("Reverse Playback")
        self.chk_rev.toggled.connect(self._apply_speed)
        self.cmb_ramp = QComboBox()
        self.cmb_ramp.addItems(list(SPEED_RAMP_PRESETS.keys()))
        self.cmb_ramp.currentTextChanged.connect(self._apply_speed_ramp)

        f.addRow("Uniform Speed (x):", self.sp_speed)
        f.addRow(self.chk_rev)
        f.addRow("Speed Ramp Curve:", self.cmb_ramp)
        v.addWidget(g)
        v.addStretch()
        return w

    def _build_text_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        g = QGroupBox("Title / Text Properties")
        f = QFormLayout(g)
        self.txt_edit = QTextEdit()
        self.txt_edit.setMaximumHeight(80)
        self.txt_edit.textChanged.connect(self._apply_text)
        self.sp_fsize = self._dspin(12, 300, 1, 64, self._apply_text, decimals=0)
        self.btn_txt_color = QPushButton("#FFFFFF")
        self.btn_txt_color.clicked.connect(self._pick_txt_color)
        self.cmb_txt_anim = QComboBox()
        self.cmb_txt_anim.addItems(["none", "fade_in", "slide_up", "slide_left", "typewriter", "zoom_in"])
        self.cmb_txt_anim.currentTextChanged.connect(self._apply_text)
        self.cmb_txt_align = QComboBox()
        self.cmb_txt_align.addItems(["center", "left", "right"])
        self.cmb_txt_align.currentTextChanged.connect(self._apply_text)
        self.chk_txt_shadow = QCheckBox("Drop Shadow")
        self.chk_txt_shadow.toggled.connect(self._apply_text)

        f.addRow("Text:", self.txt_edit)
        f.addRow("Font Size:", self.sp_fsize)
        f.addRow("Color:", self.btn_txt_color)
        f.addRow("Animation:", self.cmb_txt_anim)
        f.addRow("Alignment:", self.cmb_txt_align)
        f.addRow(self.chk_txt_shadow)
        v.addWidget(g)
        v.addStretch()
        return w

    def _build_keyframe_tab(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.addWidget(QLabel("Add Keyframes at current Playhead:"))
        for prop, label in [
            ("opacity", "Opacity"),
            ("scale_x", "Scale X"),
            ("scale_y", "Scale Y"),
            ("pos_x", "Position X"),
            ("pos_y", "Position Y"),
            ("rotation", "Rotation"),
        ]:
            row = QHBoxLayout()
            b_add = QPushButton(f"+ Keyframe {label}")
            b_clr = QPushButton("Clear")
            b_add.clicked.connect(lambda c=False, p=prop: self._add_keyframe(p))
            b_clr.clicked.connect(lambda c=False, p=prop: self._clear_keyframes(p))
            row.addWidget(b_add)
            row.addWidget(b_clr)
            v.addLayout(row)
        self.lbl_kf_info = QLabel("")
        v.addWidget(self.lbl_kf_info)
        v.addStretch()
        return w

    @staticmethod
    def _dspin(lo: float, hi: float, step: float, val: float, cb, decimals: int = 2) -> SliderSpinBox:
        s = SliderSpinBox(lo, hi, step, val, decimals=decimals)
        s.valueChanged.connect(cb)
        return s

    def set_clips(self, clips: list[Clip]):
        self.clips = list(clips)
        self.set_clip(self.clips[-1] if self.clips else None)
        if len(self.clips) > 1:
            self.lbl_header.setText(f"{len(self.clips)} Clips Selected (Batch Edit)")

    def set_clip(self, clip: Optional[Clip]):
        self.clip = clip
        if clip is None:
            self.clips = []
            self.setEnabled(False)
            self.lbl_header.setText("No Clip Selected")
            return
        if clip not in self.clips:
            self.clips = [clip]
        self.setEnabled(True)
        self.lbl_header.setText(f"Clip: {clip.name} ({clip.media_type.value})")
        self._updating = True
        try:
            t = clip.transform
            self.sp_scale.setValue(t.scale_x)
            self.sp_px.setValue(t.pos_x)
            self.sp_py.setValue(t.pos_y)
            self.sp_rot.setValue(t.rotation)
            self.sp_op.setValue(t.opacity)
            self.cmb_blend.setCurrentText(t.blend_mode)
            self.chk_fliph.setChecked(t.flip_h)
            self.chk_flipv.setChecked(t.flip_v)

            ck = clip.chroma_key
            self.chk_ck.setChecked(ck.enabled)
            self.btn_ck_color.setText(ck.key_color)
            self.sp_ck_tol.setValue(ck.tolerance)
            self.sp_ck_fea.setValue(ck.edge_feather)

            mk = clip.mask
            self.cmb_mask.setCurrentText(mk.shape)
            self.sp_mk_w.setValue(mk.width)
            self.sp_mk_h.setValue(mk.height)
            self.sp_mk_fea.setValue(mk.feather)
            self.chk_mk_inv.setChecked(mk.invert)

            self.fx_list.clear()
            for fx in clip.effects:
                self.fx_list.addItem(fx.name)

            c = clip.color
            self.sp_bright.setValue(c.brightness)
            self.sp_cont.setValue(c.contrast)
            self.sp_sat.setValue(c.saturation)
            self.sp_exp.setValue(c.exposure)
            self.sp_gamma.setValue(c.gamma)
            self.sp_temp.setValue(c.temperature)
            self.sp_tint.setValue(c.tint)
            self.lbl_lut.setText(c.lut_path.split("/")[-1] if c.lut_path else "None")
            self.sp_lut_int.setValue(c.lut_intensity)

            a = clip.audio
            self.sp_vol.setValue(a.volume)
            self.chk_mute.setChecked(a.muted)
            self.sp_fin.setValue(a.fade_in)
            self.sp_fout.setValue(a.fade_out)
            self.sp_pitch.setValue(a.pitch_semitones)
            self.chk_denoise.setChecked(a.denoise)
            self.chk_comp.setChecked(a.compressor)
            for sl, val in zip(self.eq_sliders, a.eq_bands):
                sl.setValue(int(val))

            self.sp_speed.setValue(clip.speed)
            self.chk_rev.setChecked(clip.reversed)

            ts = clip.text
            self.txt_edit.setPlainText(ts.text)
            self.sp_fsize.setValue(ts.font_size)
            self.btn_txt_color.setText(ts.color)
            self.cmb_txt_anim.setCurrentText(ts.animation)
            self.cmb_txt_align.setCurrentText(ts.align)
            self.chk_txt_shadow.setChecked(ts.shadow)
            self._update_kf_label()
        finally:
            self._updating = False

    def _apply_video(self, *args):
        if self._updating or not self.clips:
            return
        before = [snapshot_clip(c) for c in self.clips]
        for c in self.clips:
            t = c.transform
            t.scale_x = t.scale_y = self.sp_scale.value()
            t.pos_x = self.sp_px.value()
            t.pos_y = self.sp_py.value()
            t.rotation = self.sp_rot.value()
            t.opacity = self.sp_op.value()
            t.blend_mode = self.cmb_blend.currentText()
            t.flip_h = self.chk_fliph.isChecked()
            t.flip_v = self.chk_flipv.isChecked()

            ck = c.chroma_key
            ck.enabled = self.chk_ck.isChecked()
            ck.tolerance = self.sp_ck_tol.value()
            ck.edge_feather = self.sp_ck_fea.value()

            mk = c.mask
            mk.shape = self.cmb_mask.currentText()
            mk.width = self.sp_mk_w.value()
            mk.height = self.sp_mk_h.value()
            mk.feather = self.sp_mk_fea.value()
            mk.invert = self.chk_mk_inv.isChecked()
        self._commit_edit("Edit Video Properties", before, merge_id=101)

    def _pick_ck_color(self):
        if not self.clips:
            return
        col = QColorDialog.getColor(QColor(self.clip.chroma_key.key_color), self)
        if col.isValid():
            before = [snapshot_clip(c) for c in self.clips]
            for c in self.clips:
                c.chroma_key.key_color = col.name()
            self.btn_ck_color.setText(col.name())
            self._commit_edit("Change Chroma Key Color", before)

    def _remove_effect(self):
        if not self.clip:
            return
        row = self.fx_list.currentRow()
        if 0 <= row < len(self.clip.effects):
            before = [snapshot_clip(c) for c in self.clips]
            fx_name = self.clip.effects[row].name
            for c in self.clips:
                c.effects = [e for e in c.effects if e.name != fx_name]
            self.set_clips(self.clips)
            self._commit_edit(f"Remove {fx_name}", before)

    def _apply_color(self, *args):
        if self._updating or not self.clips:
            return
        before = [snapshot_clip(c) for c in self.clips]
        for c in self.clips:
            col = c.color
            col.brightness = self.sp_bright.value()
            col.contrast = self.sp_cont.value()
            col.saturation = self.sp_sat.value()
            col.exposure = self.sp_exp.value()
            col.gamma = self.sp_gamma.value()
            col.temperature = self.sp_temp.value()
            col.tint = self.sp_tint.value()
            col.lut_intensity = self.sp_lut_int.value()
        self._commit_edit("Edit Color Grading", before, merge_id=102)

    def _reset_color(self):
        if not self.clips:
            return
        from core.models import ColorSettings
        before = [snapshot_clip(c) for c in self.clips]
        for c in self.clips:
            c.color = ColorSettings()
        self.set_clips(self.clips)
        self._commit_edit("Reset Color", before)

    def _apply_audio(self, *args):
        if self._updating or not self.clips:
            return
        before = [snapshot_clip(c) for c in self.clips]
        for c in self.clips:
            a = c.audio
            a.volume = self.sp_vol.value()
            a.muted = self.chk_mute.isChecked()
            a.fade_in = self.sp_fin.value()
            a.fade_out = self.sp_fout.value()
            a.pitch_semitones = self.sp_pitch.value()
            a.denoise = self.chk_denoise.isChecked()
            a.compressor = self.chk_comp.isChecked()
            a.eq_bands = [float(sl.value()) for sl in self.eq_sliders]
        self._commit_edit("Edit Audio Properties", before, merge_id=103)

    def _apply_speed(self, *args):
        if self._updating or not self.clips:
            return
        before = [snapshot_clip(c) for c in self.clips]
        new_spd = self.sp_speed.value()
        rev = self.chk_rev.isChecked()
        for c in self.clips:
            old_spd = c.speed
            c.speed = new_spd
            c.reversed = rev
            if not c.speed_ramp and old_spd > 0:
                c.duration = max(0.1, c.duration * (old_spd / new_spd))
        self._commit_edit("Edit Speed", before, merge_id=104)

    def _apply_speed_ramp(self, name: str):
        if self._updating or not self.clips:
            return
        before = [snapshot_clip(c) for c in self.clips]
        for c in self.clips:
            c.speed_ramp = copy.deepcopy(SPEED_RAMP_PRESETS.get(name, []))
        self._commit_edit(f"Speed Ramp: {name}", before)

    def _apply_text(self, *args):
        if self._updating or not self.clips:
            return
        before = [snapshot_clip(c) for c in self.clips]
        for c in self.clips:
            ts = c.text
            ts.text = self.txt_edit.toPlainText()
            ts.font_size = int(self.sp_fsize.value())
            ts.animation = self.cmb_txt_anim.currentText()
            ts.align = self.cmb_txt_align.currentText()
            ts.shadow = self.chk_txt_shadow.isChecked()
        self._commit_edit("Edit Text", before, merge_id=105)

    def _pick_txt_color(self):
        if not self.clips:
            return
        col = QColorDialog.getColor(QColor(self.clip.text.color), self)
        if col.isValid():
            before = [snapshot_clip(c) for c in self.clips]
            for c in self.clips:
                c.text.color = col.name()
            self.btn_txt_color.setText(col.name())
            self._commit_edit("Change Text Color", before)

    def _add_keyframe(self, prop: str):
        if not self.clip:
            return
        local_t = max(0.0, self.get_playhead() - self.clip.start_time)
        val = getattr(self.clip.transform, prop, 1.0)
        kfs = self.clip.keyframes.setdefault(prop, [])
        kfs = [k for k in kfs if abs(k.time - local_t) > 0.03]
        kfs.append(Keyframe(time=local_t, value=float(val)))
        self.clip.keyframes[prop] = kfs
        self._update_kf_label()
        self.clip_modified.emit()

    def _clear_keyframes(self, prop: str):
        if not self.clip:
            return
        self.clip.keyframes.pop(prop, None)
        self._update_kf_label()
        self.clip_modified.emit()

    def _update_kf_label(self):
        if not self.clip:
            return
        parts = [f"{k}: {len(v)} pts" for k, v in self.clip.keyframes.items() if v]
        self.lbl_kf_info.setText("Active Keyframes: " + (", ".join(parts) if parts else "None"))
