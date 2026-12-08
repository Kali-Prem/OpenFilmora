"""Main Studio Window for OpenFilmora."""
from __future__ import annotations

import copy
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence, QUndoStack
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
    QProgressDialog, QPushButton, QSplitter, QVBoxLayout, QWidget
)

from core.commands import AddClipCommand, ClipsStateCommand, SplitClipCommand, snapshot_clip
from core.models import (
    Clip, EffectItem, Keyframe, Marker, MediaItem, MediaType, Project,
    TextSettings, Track, TrackType, TransitionItem
)
from engine.ai_tools import (
    compute_auto_reframe_offset, compute_stabilization,
    detect_beats, detect_highlights, detect_scenes, detect_silence,
    measure_loudness_gain, track_subject_motion
)
from engine.media_probe import probe_media
from ui.dialogs import ExportDialog, ProjectSettingsDialog, ScreenRecordDialog
from ui.inspector_panel import InspectorPanel
from ui.media_panel import MediaPanel
from ui.preview_player import PreviewPlayer
from ui.timeline_widget import TimelineWidget


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.project = Project()
        self.undo_stack = QUndoStack(self)
        self.setWindowTitle("OpenFilmora — Open-Source Linux Video Editor")
        self.resize(1440, 900)
        self._build_ui()
        self._build_menus()
        self._connect_signals()

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(6, 4, 6, 6)
        root.setSpacing(6)

        # Top Action Bar
        topbar = QHBoxLayout()
        lbl_logo = QLabel("◆ OpenFilmora Studio")
        lbl_logo.setStyleSheet("font-size: 15px; font-weight: 800; color: #00D2B8; padding-right: 8px;")
        topbar.addWidget(lbl_logo)

        self.btn_github = QPushButton("★ Star @Kali-Prem")
        self.btn_github.setToolTip("Star OpenFilmora by Prem Kumar (@Kali-Prem) on GitHub")
        self.btn_github.setStyleSheet(
            "QPushButton { background-color: #1F242D; border: 1px solid #3A4150; color: #FBBF24; "
            "font-weight: 600; padding: 4px 10px; border-radius: 5px; }"
            "QPushButton:hover { border-color: #FBBF24; background-color: #2A303C; }"
        )
        self.btn_github.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl("https://github.com/Kali-Prem"))
        )
        topbar.addWidget(self.btn_github)

        self.btn_undo = QPushButton("↶ Undo")
        self.btn_redo = QPushButton("↷ Redo")
        self.btn_import = QPushButton("📁 Import")
        self.btn_record = QPushButton("⏺ Record")
        self.btn_settings = QPushButton("⚙ 1920x1080 @ 30fps")
        self.btn_export = QPushButton("Export")
        self.btn_export.setObjectName("ExportBtn")

        self.btn_undo.clicked.connect(self.undo_stack.undo)
        self.btn_redo.clicked.connect(self.undo_stack.redo)
        self.btn_import.clicked.connect(self.import_media)
        self.btn_record.clicked.connect(self.open_recorder)
        self.btn_settings.clicked.connect(self.open_project_settings)
        self.btn_export.clicked.connect(self.open_export)

        for b in (self.btn_undo, self.btn_redo, self.btn_import, self.btn_record):
            topbar.addWidget(b)
        topbar.addStretch()
        topbar.addWidget(self.btn_settings)
        topbar.addWidget(self.btn_export)
        root.addLayout(topbar)

        # Main Vertical Splitter: Top Workspace / Bottom Timeline
        vsplit = QSplitter(Qt.Vertical)

        # Top Horizontal Splitter: Media | Preview | Inspector
        hsplit = QSplitter(Qt.Horizontal)
        self.media_panel = MediaPanel(self.project)
        self.preview_player = PreviewPlayer(self.project)
        self.inspector_panel = InspectorPanel(lambda: self.timeline.canvas.playhead, self.undo_stack)

        hsplit.addWidget(self.media_panel)
        hsplit.addWidget(self.preview_player)
        hsplit.addWidget(self.inspector_panel)
        hsplit.setSizes([330, 680, 380])

        self.timeline = TimelineWidget(self.project, self.undo_stack)
        vsplit.addWidget(hsplit)
        vsplit.addWidget(self.timeline)
        vsplit.setSizes([520, 330])

        root.addWidget(vsplit, 1)

    def _build_menus(self):
        mb = self.menuBar()
        m_file = mb.addMenu("&File")
        self._act(m_file, "New Project", "Ctrl+N", self.new_project)
        self._act(m_file, "Open Project (.ofp)...", "Ctrl+O", self.open_project)
        self._act(m_file, "Save Project", "Ctrl+S", self.save_project)
        self._act(m_file, "Save Project As...", "Ctrl+Shift+S", self.save_project_as)
        m_file.addSeparator()
        self._act(m_file, "Import Media...", "Ctrl+I", self.import_media)
        self._act(m_file, "Export Video...", "Ctrl+E", self.open_export)
        m_file.addSeparator()
        self._act(m_file, "Quit", "Ctrl+Q", self.close)

        m_edit = mb.addMenu("&Edit")
        u_act = self.undo_stack.createUndoAction(self, "Undo")
        u_act.setShortcut(QKeySequence.Undo)
        r_act = self.undo_stack.createRedoAction(self, "Redo")
        r_act.setShortcut(QKeySequence.Redo)
        m_edit.addAction(u_act)
        m_edit.addAction(r_act)
        m_edit.addSeparator()
        self._act(m_edit, "Select All Clips", "Ctrl+A", self.timeline.canvas.select_all)
        self._act(m_edit, "Copy Clip(s)", "Ctrl+C", self.timeline.canvas.copy_selected)
        self._act(m_edit, "Paste Clip at Playhead", "Ctrl+V", self.timeline.canvas.paste_at_playhead)
        self._act(m_edit, "Split at Playhead", "Ctrl+B", self.timeline.split_selected)
        self._act(m_edit, "Delete Selected Clip", "Delete", lambda: self.timeline.delete_selected())
        self._act(m_edit, "Ripple Delete Clip", "Shift+Delete", lambda: self.timeline.delete_selected(True))
        self._act(m_edit, "Add Marker", "M", self.timeline.add_marker)

        m_play = mb.addMenu("&Playback")
        self._act(m_play, "Play / Pause", "Space", self.preview_player.toggle_play)
        self._act(m_play, "Step Back 1 Frame", "Left", lambda: self.preview_player.seek(max(0.0, self.preview_player.current_time - 1.0 / self.project.fps)))
        self._act(m_play, "Step Forward 1 Frame", "Right", lambda: self.preview_player.seek(self.preview_player.current_time + 1.0 / self.project.fps))
        self._act(m_play, "Shuttle Forward (2x)", "L", lambda: self.preview_player.play(2.0))
        self._act(m_play, "Shuttle Pause", "K", self.preview_player.pause)
        self._act(m_play, "Shuttle Reverse (1x)", "J", lambda: self.preview_player.play(-1.0))

        m_tools = mb.addMenu("&Tools")
        self._act(m_tools, "Screen & Audio Recorder...", "", self.open_recorder)
        self._act(m_tools, "Project Settings...", "", self.open_project_settings)
        m_tools.addSeparator()
        self._act(m_tools, "AI Scene Detection (Selected Clip)", "", lambda: self._run_ai_tool("scene_detect"))
        self._act(m_tools, "AI Video Stabilization (Selected Clip)", "", lambda: self._run_ai_tool("stabilize"))
        self._act(m_tools, "AI Beat Detection (Selected Clip)", "", lambda: self._run_ai_tool("beat_detect"))

    @staticmethod
    def _act(menu, text: str, shortcut: str, cb) -> QAction:
        a = QAction(text, menu)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        a.triggered.connect(cb)
        menu.addAction(a)
        return a

    def _connect_signals(self):
        self.media_panel.import_requested.connect(self.import_media)
        self.media_panel.files_dropped.connect(self._import_paths)
        self.media_panel.add_media_to_timeline.connect(self._add_media_to_timeline)
        self.media_panel.add_title_to_timeline.connect(self._add_title_to_timeline)
        self.media_panel.apply_transition.connect(self._apply_transition)
        self.media_panel.apply_effect.connect(self._apply_effect)
        self.media_panel.apply_lut.connect(self._apply_lut)
        self.media_panel.run_ai_tool.connect(self._run_ai_tool)

        self.timeline.playhead_moved.connect(self.preview_player.seek_scrub)
        self.preview_player.time_changed.connect(self.timeline.canvas.set_playhead)
        self.preview_player.clip_transformed.connect(
            lambda: self.inspector_panel.set_clip(self.timeline.canvas.selected_clip)
        )
        self.timeline.clips_selected.connect(self._on_clips_selected)
        self.timeline.timeline_changed.connect(self.preview_player.render_current)
        self.timeline.media_imported.connect(self.media_panel.refresh_media_bin)
        self.inspector_panel.clip_modified.connect(self._on_clip_modified)
        self.undo_stack.indexChanged.connect(self._on_undo_redo)

    def _on_undo_redo(self, _idx: int):
        self.inspector_panel.set_clips(self.timeline.canvas.selected_clips)
        self.timeline.canvas.refresh()
        self.preview_player.render_current()

    def _on_clips_selected(self, clips: list):
        self.preview_player.selected_clip = clips[-1] if clips else None
        self.inspector_panel.set_clips(clips)

    def _on_clip_modified(self):
        self.timeline.canvas.refresh()
        self.preview_player.render_current()

    def import_media(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Import Video, Audio, or Images",
            "",
            "Media Files (*.mp4 *.mkv *.mov *.avi *.webm *.mp3 *.wav *.aac *.flac *.ogg *.png *.jpg *.jpeg *.webp);;All Files (*)",
        )
        if paths:
            self._import_paths(paths)

    def _import_paths(self, paths: list):
        for p in paths:
            item = probe_media(p)
            self.project.media_bin.insert(0, item)
        self.media_panel.refresh_media_bin()

    def closeEvent(self, ev):
        self.preview_player.pause()
        self.preview_player._scrub_thread.stop_worker()
        self.preview_player._scrub_thread.wait(500)
        self.preview_player.compositor.release()
        super().closeEvent(ev)

    def _target_track(self, mtype: MediaType) -> Track:
        unlocked = [t for t in self.project.tracks if not t.locked]
        return unlocked[0] if unlocked else self.project.tracks[0]

    def _add_media_to_timeline(self, item: MediaItem):
        tr = self._target_track(item.media_type)
        start = self.timeline.canvas.playhead
        dur = self.timeline.canvas._best_clip_duration(item, start)
        clip = Clip(
            media_id=item.id,
            name=item.name,
            media_type=item.media_type,
            source_path=item.path,
            proxy_path=item.proxy_path,
            track_id=tr.id,
            start_time=start,
            source_in=0.0,
            duration=dur,
            source_duration=item.duration,
            has_audio=item.has_audio,
            color_hex=item.color_hex,
        )
        self.undo_stack.push(AddClipCommand(tr, clip, self._after_add))
        self.timeline.canvas.set_playhead(clip.end_time)

    def _add_title_to_timeline(self, tpl: dict):
        # Prefer top video track (overlay)
        v_tracks = [t for t in self.project.tracks if t.track_type == TrackType.VIDEO and not t.locked]
        tr = v_tracks[0] if v_tracks else self.project.tracks[0]
        ts = TextSettings(
            text=tpl.get("text", "Title"),
            font_size=tpl.get("font_size", 64),
            color=tpl.get("color", "#FFFFFF"),
            bg_color=tpl.get("bg_color", ""),
            outline_width=tpl.get("outline_width", 3),
            animation=tpl.get("animation", "none"),
            align=tpl.get("align", "center"),
        )
        clip = Clip(
            name=tpl.get("name", "Title"),
            media_type=MediaType.TEXT,
            track_id=tr.id,
            start_time=self.timeline.canvas.playhead,
            duration=4.0,
            source_duration=4.0,
            has_audio=False,
            text=ts,
        )
        self.undo_stack.push(AddClipCommand(tr, clip, self._after_add))
        self.timeline.canvas.set_playhead(clip.end_time)

    def _after_add(self):
        self.timeline.canvas.refresh()
        self.preview_player.render_current()

    def _apply_transition(self, name: str, is_in: bool):
        clips = self.timeline.canvas.selected_clips
        if not clips:
            QMessageBox.information(self, "Transition", "Select one or more clips on the timeline first.")
            return
        before = [snapshot_clip(c) for c in clips]
        for c in clips:
            tr = TransitionItem(name=name, duration=min(1.0, c.duration * 0.4))
            if is_in:
                c.transition_in = tr
            else:
                c.transition_out = tr
        after = [snapshot_clip(c) for c in clips]
        self.undo_stack.push(ClipsStateCommand(f"Add Transition: {name}", clips, before, after, self._on_clip_modified))
        self.inspector_panel.set_clips(clips)

    def _apply_effect(self, fx_dict: dict):
        clips = self.timeline.canvas.selected_clips
        if not clips:
            QMessageBox.information(self, "Effect", "Select one or more clips on the timeline first.")
            return
        before = [snapshot_clip(c) for c in clips]
        for c in clips:
            c.effects.append(EffectItem(name=fx_dict["name"], params=copy.deepcopy(fx_dict.get("params", {}))))
        after = [snapshot_clip(c) for c in clips]
        self.undo_stack.push(ClipsStateCommand(f"Add Effect: {fx_dict['name']}", clips, before, after, self._on_clip_modified))
        self.inspector_panel.set_clips(clips)

    def _apply_lut(self, lut_path: str):
        clips = self.timeline.canvas.selected_clips
        if not clips:
            QMessageBox.information(self, "3D LUT", "Select one or more clips on the timeline first.")
            return
        before = [snapshot_clip(c) for c in clips]
        for c in clips:
            c.color.lut_path = lut_path
        after = [snapshot_clip(c) for c in clips]
        self.undo_stack.push(ClipsStateCommand("Apply 3D LUT", clips, before, after, self._on_clip_modified))
        self.inspector_panel.set_clips(clips)

    def _run_ai_tool(self, tool_id: str):
        clips = self.timeline.canvas.selected_clips
        if not clips:
            QMessageBox.information(self, "AI Tools", "Select one or more clips on the timeline first.")
            return
        c = clips[-1]

        if tool_id == "chroma_green":
            before = [snapshot_clip(sc) for sc in clips]
            for sc in clips:
                sc.chroma_key.enabled = True
                sc.chroma_key.key_color = "#00FF00"
            after = [snapshot_clip(sc) for sc in clips]
            self.undo_stack.push(ClipsStateCommand("AI Green Screen", clips, before, after, self._on_clip_modified))
            self.inspector_panel.set_clips(clips)
            return

        if tool_id in ("ai_auto_color", "ai_portrait_blur", "ai_face_blur", "ai_video_denoise"):
            name_map = {
                "ai_auto_color": "AI Auto Color",
                "ai_portrait_blur": "AI Portrait Blur",
                "ai_face_blur": "AI Face Blur",
                "ai_video_denoise": "AI Video Denoise",
            }
            fx_name = name_map[tool_id]
            before = [snapshot_clip(sc) for sc in clips]
            for sc in clips:
                if not any(e.name == fx_name for e in sc.effects):
                    sc.effects.append(EffectItem(name=fx_name))
            after = [snapshot_clip(sc) for sc in clips]
            self.undo_stack.push(ClipsStateCommand(fx_name, clips, before, after, self._on_clip_modified))
            self.inspector_panel.set_clips(clips)
            return

        if tool_id == "ai_speech_enhance":
            before = [snapshot_clip(sc) for sc in clips]
            for sc in clips:
                sc.audio.denoise = True
                sc.audio.denoise_strength = 0.7
                sc.audio.compressor = True
                sc.audio.eq_bands = [-4.0, -3.0, -1.0, -2.0, 0.0, 2.0, 4.0, 4.0, 2.0, 0.0]
            after = [snapshot_clip(sc) for sc in clips]
            self.undo_stack.push(ClipsStateCommand("AI Speech Enhance", clips, before, after, self._on_clip_modified))
            self.inspector_panel.set_clips(clips)
            QMessageBox.information(self, "AI Speech Enhance", f"Applied Voice Clarity EQ + Denoise + Compressor to {len(clips)} clip(s).")
            return

        if tool_id == "ai_loudness_norm":
            before = [snapshot_clip(sc) for sc in clips]
            for sc in clips:
                if sc.source_path:
                    sc.audio.volume = measure_loudness_gain(sc.source_path, -14.0)
                    sc.audio.compressor = True
            after = [snapshot_clip(sc) for sc in clips]
            self.undo_stack.push(ClipsStateCommand("AI Loudness Normalize", clips, before, after, self._on_clip_modified))
            self.inspector_panel.set_clips(clips)
            QMessageBox.information(self, "AI Loudness Normalize", f"Normalized audio volume to -14 LUFS target on {len(clips)} clip(s).")
            return

        if tool_id == "ai_highlights":
            if c.media_type != MediaType.VIDEO or not c.source_path:
                return
            mk_before = copy.deepcopy(self.project.markers)
            hl = detect_highlights(c.source_path, start_sec=c.source_in, duration_sec=c.duration, top_k=5)
            added = 0
            for t_src in hl:
                tl_t = c.start_time + (t_src - c.source_in)
                self.project.markers.append(Marker(time=tl_t, label="Highlight", color="#F59E0B"))
                added += 1
            mk_after = copy.deepcopy(self.project.markers)
            self.undo_stack.push(ClipsStateCommand("AI Highlights", [], [], [], self._on_clip_modified, self.project, mk_before, mk_after))
            QMessageBox.information(self, "AI Smart Highlights", f"Added {added} Highlight markers to timeline.")
            return

        if tool_id == "ai_motion_track":
            if c.media_type != MediaType.VIDEO or not c.source_path:
                return
            pts = track_subject_motion(c.source_path, c.source_in, c.duration, self.project.width, self.project.height)
            if pts:
                before = [snapshot_clip(c)]
                c.keyframes["pos_x"] = [Keyframe(time=lt, value=px) for lt, px, _ in pts]
                c.keyframes["pos_y"] = [Keyframe(time=lt, value=py) for lt, _, py in pts]
                after = [snapshot_clip(c)]
                self.undo_stack.push(ClipsStateCommand("AI Motion Track", [c], before, after, self._on_clip_modified))
                self.inspector_panel.set_clips(clips)
                QMessageBox.information(self, "AI Motion Track", f"Generated {len(pts)} motion-tracking keyframes.")
            return

        if tool_id == "auto_reframe":
            before = [snapshot_clip(sc) for sc in clips]
            changed = False
            for sc in clips:
                if sc.media_type != MediaType.VIDEO or not sc.source_path:
                    continue
                cx, cy = compute_auto_reframe_offset(sc.source_path, sc.source_in, sc.duration)
                sc.transform.scale_x = sc.transform.scale_y = 1.35
                sc.transform.pos_x = -cx * self.project.width * 0.2
                sc.transform.pos_y = -cy * self.project.height * 0.1
                changed = True
            if changed:
                after = [snapshot_clip(sc) for sc in clips]
                self.undo_stack.push(ClipsStateCommand("AI Auto Reframe", clips, before, after, self._on_clip_modified))
                self.inspector_panel.set_clips(clips)
            return

        if tool_id == "beat_detect":
            if not c.source_path:
                return
            mk_before = copy.deepcopy(self.project.markers)
            beats = detect_beats(c.source_path, start_sec=c.source_in, duration_sec=c.duration)
            added = 0
            for b in beats:
                if c.source_in <= b <= c.source_in + c.duration:
                    t_pos = c.start_time + (b - c.source_in)
                    self.project.markers.append(Marker(time=t_pos, label="Beat", color="#00D2B8"))
                    added += 1
            mk_after = copy.deepcopy(self.project.markers)
            self.undo_stack.push(ClipsStateCommand("AI Beat Detection", [], [], [], self._on_clip_modified, self.project, mk_before, mk_after))
            QMessageBox.information(self, "AI Beat Detection", f"Added {added} beat markers to timeline.")
            return

        if tool_id == "silence_detect":
            if not c.source_path:
                return
            silences = detect_silence(c.source_path, start_sec=c.source_in, duration_sec=c.duration)
            if not silences:
                QMessageBox.information(self, "AI Silence Detection", "No silent segments found.")
                return
            preview_txt = "\n".join(f"{s:.2f}s - {e:.2f}s" for s, e in silences[:10])
            ans = QMessageBox.question(
                self,
                "AI Silence Detection",
                f"Detected {len(silences)} silent gap(s):\n{preview_txt}\n\nAuto-split and remove silent gaps (Ripple)?",
            )
            if ans == QMessageBox.Yes:
                res = self.project.find_clip(c.id)
                if res:
                    tr, _ = res
                    from core.commands import DeleteClipCommand
                    self.undo_stack.beginMacro("AI Silence Auto-Cut")
                    for s_src, e_src in sorted(silences, reverse=True):
                        tl_s = c.start_time + (s_src - c.source_in)
                        tl_e = c.start_time + (e_src - c.source_in)
                        if c.start_time + 0.1 < tl_s < tl_e < c.end_time - 0.1:
                            cmd_e = SplitClipCommand(tr, c, tl_e, self._on_clip_modified)
                            self.undo_stack.push(cmd_e)
                            cmd_s = SplitClipCommand(tr, c, tl_s, self._on_clip_modified)
                            self.undo_stack.push(cmd_s)
                            if cmd_s.right_clip:
                                self.undo_stack.push(DeleteClipCommand(self.project, tr, cmd_s.right_clip, True, self._on_clip_modified))
                    self.undo_stack.endMacro()
                    self._on_clip_modified()
            return

        if tool_id == "scene_detect":
            if c.media_type != MediaType.VIDEO or not c.source_path:
                return
            res = self.project.find_clip(c.id)
            if not res:
                return
            tr, _ = res
            from PySide6.QtWidgets import QApplication
            dlg = QProgressDialog("Detecting scene cuts...", "Cancel", 0, 100, self)
            dlg.setWindowModality(Qt.WindowModal)
            def _sc_prog(val):
                dlg.setValue(val)
                QApplication.processEvents()
                return not dlg.wasCanceled()
            cuts = detect_scenes(
                c.source_path, start_sec=c.source_in, duration_sec=c.duration, progress_cb=_sc_prog
            )
            dlg.close()
            split_count = 0
            target_clip = c
            self.undo_stack.beginMacro("AI Scene Detection")
            for cut_t in sorted(cuts):
                tl_cut = c.start_time + (cut_t - c.source_in)
                if target_clip.start_time + 0.2 < tl_cut < target_clip.end_time - 0.2:
                    cmd = SplitClipCommand(tr, target_clip, tl_cut, self._on_clip_modified)
                    self.undo_stack.push(cmd)
                    if cmd.right_clip:
                        target_clip = cmd.right_clip
                        split_count += 1
            self.undo_stack.endMacro()
            QMessageBox.information(self, "AI Scene Detection", f"Split clip at {split_count} detected scene cuts.")
            return

        if tool_id == "stabilize":
            if c.media_type != MediaType.VIDEO or not c.source_path:
                return
            from PySide6.QtWidgets import QApplication
            dlg = QProgressDialog("Computing optical-flow stabilization...", "Cancel", 0, 100, self)
            dlg.setWindowModality(Qt.WindowModal)
            def _st_prog(val):
                dlg.setValue(val)
                QApplication.processEvents()
                return not dlg.wasCanceled()
            transforms = compute_stabilization(c.source_path, c.source_in, c.duration, progress_cb=_st_prog)
            dlg.close()
            if transforms:
                before = [snapshot_clip(c)]
                c.stabilized_transforms = transforms
                c.transform.scale_x = c.transform.scale_y = max(c.transform.scale_x, 1.08)
                after = [snapshot_clip(c)]
                self.undo_stack.push(ClipsStateCommand("AI Stabilization", [c], before, after, self._on_clip_modified))
                self.inspector_panel.set_clips(clips)
                QMessageBox.information(self, "AI Stabilization", f"Stabilized {len(transforms)} frames.")

    def open_project_settings(self):
        dlg = ProjectSettingsDialog(self.project, self)
        if dlg.exec():
            self.btn_settings.setText(f"⚙ {self.project.width}x{self.project.height} @ {int(self.project.fps)}fps")
            self.preview_player.render_current()

    def open_export(self):
        dlg = ExportDialog(self.project, self)
        dlg.exec()

    def open_recorder(self):
        dlg = ScreenRecordDialog(self)
        dlg.recording_finished.connect(self._on_recorded_file)
        dlg.exec()

    def _on_recorded_file(self, path: str):
        item = probe_media(path)
        self.project.media_bin.insert(0, item)
        self.media_panel.refresh_media_bin()
        self._add_media_to_timeline(item)

    def new_project(self):
        self.project = Project()
        self.undo_stack.clear()
        self.media_panel.project = self.project
        self.media_panel.refresh_media_bin()
        self.preview_player.set_project(self.project)
        self.timeline.set_project(self.project)
        self.inspector_panel.set_clip(None)

    def save_project(self):
        if self.project.file_path:
            self.project.save(self.project.file_path)
        else:
            self.save_project_as()

    def save_project_as(self):
        p, _ = QFileDialog.getSaveFileName(self, "Save OpenFilmora Project", "project.ofp", "OpenFilmora Project (*.ofp)")
        if p:
            self.project.save(p)

    def open_project(self):
        p, _ = QFileDialog.getOpenFileName(self, "Open OpenFilmora Project", "", "OpenFilmora Project (*.ofp)")
        if p:
            self.project = Project.load(p)
            self.undo_stack.clear()
            self.media_panel.project = self.project
            self.media_panel.refresh_media_bin()
            self.preview_player.set_project(self.project)
            self.timeline.set_project(self.project)
            self.inspector_panel.set_clip(None)
            self.btn_settings.setText(f"⚙ {self.project.width}x{self.project.height} @ {int(self.project.fps)}fps")
