"""Multi-track interactive NLE Timeline widget with multi-clip selection, marquee box, drag-and-drop, and context menu."""
from __future__ import annotations

import copy
import json
import os
import uuid
from typing import Dict, List, Optional, Tuple

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPixmap, QPolygonF, QUndoCommand, QUndoStack
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea, QSlider, QVBoxLayout, QWidget
)

from core.commands import (
    AddClipCommand, ClipsStateCommand, DeleteClipCommand, SplitClipCommand,
    TrimClipCommand, snapshot_clip
)
from core.models import (
    Clip, EffectItem, Marker, MediaItem, MediaType, Project, TextSettings,
    Track, TrackType, TransitionItem
)
from core.presets import EFFECTS_CATALOG, TRANSITIONS_CATALOG
from engine.audio import get_waveform_peaks_async
from engine.media_probe import probe_media

HEADER_W = 155
RULER_H = 28
TRACK_H = 60
EDGE_GRAB_PX = 8

SUPPORTED_MIMES = (
    "application/x-openfilmora-media",
    "application/x-openfilmora-title",
    "application/x-openfilmora-effect",
    "application/x-openfilmora-transition",
    "application/x-openfilmora-lut",
)


class BatchMoveCommand(QUndoCommand):
    def __init__(self, moves: List[Tuple[Clip, Track, Track, float, float]], refresh_cb):
        super().__init__(f"Move {len(moves)} clip(s)")
        self.moves = moves
        self.refresh_cb = refresh_cb

    def redo(self):
        for c, old_tr, new_tr, _, new_t in self.moves:
            if old_tr != new_tr:
                if c in old_tr.clips:
                    old_tr.clips.remove(c)
                if c not in new_tr.clips:
                    new_tr.clips.append(c)
                c.track_id = new_tr.id
            c.start_time = new_t
        self.refresh_cb()

    def undo(self):
        for c, old_tr, new_tr, old_t, _ in self.moves:
            if old_tr != new_tr:
                if c in new_tr.clips:
                    new_tr.clips.remove(c)
                if c not in old_tr.clips:
                    old_tr.clips.append(c)
                c.track_id = old_tr.id
            c.start_time = old_t
        self.refresh_cb()


class TimelineCanvas(QWidget):
    clips_selected = Signal(list)       # List[Clip]
    clip_selected = Signal(object)      # Primary Clip or None
    playhead_moved = Signal(float)      # time_sec
    timeline_mutated = Signal()
    media_imported = Signal()

    def __init__(self, project: Project, undo_stack: QUndoStack, parent=None):
        super().__init__(parent)
        self.project = project
        self.undo_stack = undo_stack
        self.px_per_sec: float = 40.0
        self.playhead: float = 0.0
        self.selected_clips: List[Clip] = []
        self.snap_enabled: bool = True
        self.ripple_enabled: bool = True
        self._clipboard_clips: List[Clip] = []
        self._thumb_cache: Dict[str, QPixmap] = {}

        self._drag_mode: str = ""
        self._drag_clip: Optional[Clip] = None
        self._drag_track: Optional[Track] = None
        self._drag_start_x: float = 0.0
        self._drag_start_pt: Optional[QPointF] = None
        self._orig_start: float = 0.0
        self._orig_in: float = 0.0
        self._orig_dur: float = 0.0
        self._orig_track: Optional[Track] = None
        self._batch_orig: List[Tuple[Clip, Track, float]] = []
        self._marquee_rect: Optional[QRectF] = None
        self._drop_preview_rect: Optional[QRectF] = None
        self._hover_junction: Optional[Tuple[Track, Clip, Clip, float, float]] = None  # (track, cA, cB, jx, jy)

        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self._update_size()

    @property
    def selected_clip(self) -> Optional[Clip]:
        return self.selected_clips[-1] if self.selected_clips else None

    @selected_clip.setter
    def selected_clip(self, clip: Optional[Clip]):
        self.selected_clips = [clip] if clip is not None else []

    def _emit_selection(self):
        self.clips_selected.emit(list(self.selected_clips))
        self.clip_selected.emit(self.selected_clip)

    def _update_size(self):
        vp_h = self.parentWidget().height() if self.parentWidget() else 250
        vp_w = self.parentWidget().width() if self.parentWidget() else 900
        w = max(vp_w, 900, int(HEADER_W + (self.project.duration + 20.0) * self.px_per_sec))
        h = max(vp_h, 250, RULER_H + len(self.project.tracks) * TRACK_H + 80)
        self.setMinimumSize(w, h)
        self.resize(w, h)

    def set_project(self, project: Project):
        self.project = project
        self.selected_clips = []
        self.playhead = 0.0
        self._thumb_cache.clear()
        self._update_size()
        self.update()
        self._emit_selection()

    def set_zoom(self, px_per_sec: float):
        self.px_per_sec = max(8.0, min(200.0, px_per_sec))
        self._update_size()
        self.update()

    def set_playhead(self, t: float):
        old_x = self._time_to_x(self.playhead)
        self.playhead = max(0.0, t)
        new_x = self._time_to_x(self.playhead)
        if abs(new_x - old_x) < 0.5:
            return
        h = self.height()
        self.update(int(old_x) - 9, 0, 18, h)
        self.update(int(new_x) - 9, 0, 18, h)

    def select_all(self):
        self.selected_clips = [c for tr in self.project.tracks for c in tr.clips]
        self._emit_selection()
        self.update()

    def _time_to_x(self, t: float) -> float:
        return HEADER_W + t * self.px_per_sec

    def _x_to_time(self, x: float) -> float:
        return max(0.0, (x - HEADER_W) / self.px_per_sec)

    def _track_at_y(self, y: float) -> Optional[Track]:
        if y < RULER_H:
            return None
        idx = int((y - RULER_H) // TRACK_H)
        if 0 <= idx < len(self.project.tracks):
            return self.project.tracks[idx]
        return None

    def _hit_clip(self, x: float, y: float) -> Tuple[Optional[Track], Optional[Clip], str]:
        tr = self._track_at_y(y)
        if not tr:
            return None, None, ""
        for c in reversed(tr.clips):
            x1 = self._time_to_x(c.start_time)
            x2 = self._time_to_x(c.end_time)
            if x1 - 2 <= x <= x2 + 2:
                if abs(x - x1) <= EDGE_GRAB_PX:
                    return tr, c, "trim_left"
                if abs(x - x2) <= EDGE_GRAB_PX:
                    return tr, c, "trim_right"
                return tr, c, "move"
        return tr, None, ""

    def _hit_junction(self, x: float, y: float) -> Optional[Tuple[Track, Clip, Clip, float, float]]:
        """Detect if mouse is hovering near the cut/junction between two adjacent clips."""
        tr = self._track_at_y(y)
        if not tr or tr.track_type != TrackType.VIDEO or tr.locked or len(tr.clips) < 2:
            return None
        idx = self.project.tracks.index(tr)
        jy = RULER_H + idx * TRACK_H + TRACK_H / 2.0
        if abs(y - jy) > TRACK_H * 0.45:
            return None
        ordered = sorted(tr.clips, key=lambda c: c.start_time)
        for i in range(len(ordered) - 1):
            ca, cb = ordered[i], ordered[i + 1]
            if abs(cb.start_time - ca.end_time) <= 0.35:
                jx = self._time_to_x((ca.end_time + cb.start_time) * 0.5)
                if abs(x - jx) <= 14.0:
                    return (tr, ca, cb, jx, jy)
        return None

    def _snap_time(self, t: float, ignore_clips: Optional[List[Clip]] = None) -> float:
        if not self.snap_enabled:
            return max(0.0, t)
        ignore_ids = {c.id for c in (ignore_clips or [])}
        thresh = 10.0 / self.px_per_sec
        candidates = [0.0, self.playhead]
        for tr in self.project.tracks:
            for c in tr.clips:
                if c.id in ignore_ids:
                    continue
                candidates.extend([c.start_time, c.end_time])
        for mk in self.project.markers:
            candidates.append(mk.time)
        best = t
        best_d = thresh
        for cand in candidates:
            d = abs(t - cand)
            if d < best_d:
                best_d = d
                best = cand
        return max(0.0, best)

    def _get_or_create_track(self, ttype: TrackType = TrackType.VIDEO, at_y: Optional[float] = None) -> Track:
        """Return unlocked track at y, or create a new universal 'Untitled N' track."""
        if at_y is not None:
            tr = self._track_at_y(at_y)
            if tr and not tr.locked:
                return tr
        count = len(self.project.tracks) + 1
        new_tr = Track(name=f"Untitled {count}", track_type=TrackType.VIDEO)
        if at_y is not None and at_y < RULER_H + TRACK_H:
            self.project.tracks.insert(0, new_tr)
        else:
            self.project.tracks.append(new_tr)
        self._update_size()
        return new_tr

    # ---- Drag and Drop from MediaPanel & OS File Manager ----
    def dragEnterEvent(self, ev):
        md = ev.mimeData()
        if md.hasUrls() or any(md.hasFormat(m) for m in SUPPORTED_MIMES):
            ev.acceptProposedAction()

    def dragMoveEvent(self, ev):
        md = ev.mimeData()
        x, y = ev.position().x(), ev.position().y()
        if x >= HEADER_W and y >= RULER_H:
            tr = self._track_at_y(y)
            idx = self.project.tracks.index(tr) if tr else len(self.project.tracks)
            t = self._snap_time(self._x_to_time(x))
            self._drop_preview_rect = QRectF(
                self._time_to_x(t), RULER_H + idx * TRACK_H + 4, 4.0 * self.px_per_sec, TRACK_H - 8
            )
            self.update()
        if md.hasUrls() or any(md.hasFormat(m) for m in SUPPORTED_MIMES):
            ev.acceptProposedAction()

    def dragLeaveEvent(self, ev):
        self._drop_preview_rect = None
        self.update()

    def dropEvent(self, ev):
        self._drop_preview_rect = None
        md = ev.mimeData()
        x, y = ev.position().x(), ev.position().y()
        drop_t = self._snap_time(self._x_to_time(x))
        target_tr = self._track_at_y(y)

        if md.hasFormat("application/x-openfilmora-media"):
            raw = bytes(md.data("application/x-openfilmora-media")).decode("utf-8")
            try:
                parsed = json.loads(raw)
                ids = parsed if isinstance(parsed, list) else [str(parsed)]
            except Exception:
                ids = [raw]
            cur_t = drop_t
            self.undo_stack.beginMacro(f"Add {len(ids)} Media Clip(s)")
            for mid in ids:
                item = next((m for m in self.project.media_bin if m.id == mid), None)
                if item:
                    self._drop_media_item(item, target_tr, cur_t, drop_y=y)
                    cur_t += item.duration
            self.undo_stack.endMacro()
            ev.acceptProposedAction()
            return

        if md.hasFormat("application/x-openfilmora-title"):
            tpl = json.loads(bytes(md.data("application/x-openfilmora-title")).decode("utf-8"))
            tr = self._get_or_create_track(TrackType.VIDEO, y)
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
                start_time=drop_t,
                duration=4.0,
                source_duration=4.0,
                has_audio=False,
                text=ts,
            )
            self.undo_stack.push(AddClipCommand(tr, clip, self.refresh))
            self.selected_clips = [clip]
            self._emit_selection()
            ev.acceptProposedAction()
            return

        if md.hasFormat("application/x-openfilmora-effect"):
            _, clip, _ = self._hit_clip(x, y)
            fx = json.loads(bytes(md.data("application/x-openfilmora-effect")).decode("utf-8"))
            if clip:
                targets = self.selected_clips if clip in self.selected_clips else [clip]
                before = [snapshot_clip(tc) for tc in targets]
                for tc in targets:
                    tc.effects.append(EffectItem(name=fx["name"], params=copy.deepcopy(fx.get("params", {}))))
                after = [snapshot_clip(tc) for tc in targets]
                self.undo_stack.push(ClipsStateCommand(f"Add {fx['name']}", targets, before, after, self.refresh))
                self.selected_clips = list(targets)
                self._emit_selection()
            else:
                # Dropped on empty space -> create an Adjustment/Effect Layer clip on its own track!
                tr = self._get_or_create_track(TrackType.VIDEO, y)
                adj = Clip(
                    name=f"FX: {fx['name']}",
                    media_type=MediaType.ADJUSTMENT,
                    track_id=tr.id,
                    start_time=drop_t,
                    duration=5.0,
                    source_duration=5.0,
                    has_audio=False,
                    effects=[EffectItem(name=fx["name"], params=copy.deepcopy(fx.get("params", {})))],
                )
                self.undo_stack.push(AddClipCommand(tr, adj, self.refresh))
                self.selected_clips = [adj]
                self._emit_selection()
            ev.acceptProposedAction()
            return

        if md.hasFormat("application/x-openfilmora-transition"):
            _, clip, _ = self._hit_clip(x, y)
            if clip:
                targets = self.selected_clips if clip in self.selected_clips else [clip]
                before = [snapshot_clip(tc) for tc in targets]
                name = bytes(md.data("application/x-openfilmora-transition")).decode("utf-8")
                mid_x = self._time_to_x(clip.start_time + clip.duration * 0.5)
                is_in = x <= mid_x
                for tc in targets:
                    tr_item = TransitionItem(name=name, duration=min(1.0, tc.duration * 0.4))
                    if is_in:
                        tc.transition_in = tr_item
                    else:
                        tc.transition_out = tr_item
                after = [snapshot_clip(tc) for tc in targets]
                self.undo_stack.push(ClipsStateCommand(f"Add {name}", targets, before, after, self.refresh))
                self.selected_clips = list(targets)
                self._emit_selection()
                ev.acceptProposedAction()
            return

        if md.hasFormat("application/x-openfilmora-lut"):
            _, clip, _ = self._hit_clip(x, y)
            lut_path = bytes(md.data("application/x-openfilmora-lut")).decode("utf-8")
            if clip:
                targets = self.selected_clips if clip in self.selected_clips else [clip]
                before = [snapshot_clip(tc) for tc in targets]
                for tc in targets:
                    tc.color.lut_path = lut_path
                after = [snapshot_clip(tc) for tc in targets]
                self.undo_stack.push(ClipsStateCommand("Apply 3D LUT", targets, before, after, self.refresh))
                self.selected_clips = list(targets)
                self._emit_selection()
            else:
                tr = self._get_or_create_track(TrackType.VIDEO, y)
                adj = Clip(
                    name=f"LUT: {os.path.basename(lut_path)}",
                    media_type=MediaType.ADJUSTMENT,
                    track_id=tr.id,
                    start_time=drop_t,
                    duration=5.0,
                    source_duration=5.0,
                    has_audio=False,
                )
                adj.color.lut_path = lut_path
                self.undo_stack.push(AddClipCommand(tr, adj, self.refresh))
                self.selected_clips = [adj]
                self._emit_selection()
            ev.acceptProposedAction()
            return

        if md.hasUrls():
            cur_t = drop_t
            for u in md.urls():
                if u.isLocalFile():
                    item = probe_media(u.toLocalFile())
                    self.project.media_bin.insert(0, item)
                    self._drop_media_item(item, target_tr, cur_t, drop_y=y)
                    cur_t += item.duration
            self.media_imported.emit()
            ev.acceptProposedAction()

    def _best_clip_duration(self, item: MediaItem, start_t: float) -> float:
        if item.media_type != MediaType.AUDIO:
            return item.duration
        vis_end = max(
            (c.end_time for tr in self.project.tracks for c in tr.clips if c.media_type != MediaType.AUDIO),
            default=0.0,
        )
        if vis_end > 0.5 and start_t < vis_end - 0.1:
            return min(item.duration, max(1.0, vis_end - start_t))
        return min(item.duration, 30.0)

    def _drop_media_item(self, item: MediaItem, target_tr: Optional[Track], drop_t: float, drop_y: Optional[float] = None):
        if target_tr and not target_tr.locked:
            tr = target_tr
        elif target_tr is None and drop_y is not None:
            tr = self._get_or_create_track(TrackType.VIDEO, drop_y)
        else:
            unlocked = [t for t in self.project.tracks if not t.locked]
            tr = unlocked[0] if unlocked else self._get_or_create_track()
        dur = self._best_clip_duration(item, drop_t)
        clip = Clip(
            media_id=item.id,
            name=item.name,
            media_type=item.media_type,
            source_path=item.path,
            proxy_path=item.proxy_path,
            track_id=tr.id,
            start_time=drop_t,
            source_in=0.0,
            duration=dur,
            source_duration=item.duration,
            has_audio=item.has_audio,
            color_hex=item.color_hex,
        )
        self.undo_stack.push(AddClipCommand(tr, clip, self.refresh))
        self.selected_clips = [clip]
        self._emit_selection()

    # ---- Mouse, Multi-Selection & Context Menu ----
    def mouseDoubleClickEvent(self, ev):
        x, y = ev.position().x(), ev.position().y()
        if x < HEADER_W and y >= RULER_H:
            tr = self._track_at_y(y)
            if tr:
                from PySide6.QtWidgets import QInputDialog
                new_name, ok = QInputDialog.getText(self, "Rename Track", "Track Name:", text=tr.name)
                if ok and new_name.strip():
                    tr.name = new_name.strip()
                    self.update()
            return
        super().mouseDoubleClickEvent(ev)

    def mousePressEvent(self, ev):
        x, y = ev.position().x(), ev.position().y()
        mods = ev.modifiers()

        if ev.button() == Qt.RightButton:
            tr, clip, _ = self._hit_clip(x, y)
            if clip:
                if clip not in self.selected_clips:
                    self.selected_clips = [clip]
                    self._emit_selection()
                    self.update()
                self._show_clip_context_menu(ev.globalPosition().toPoint(), tr, clip)
            return

        if ev.button() != Qt.LeftButton:
            return

        if x < HEADER_W and y >= RULER_H:
            idx = int((y - RULER_H) // TRACK_H)
            if 0 <= idx < len(self.project.tracks):
                tr = self.project.tracks[idx]
                ty = RULER_H + idx * TRACK_H
                if y - ty > 28:
                    if 8 <= x <= 44:
                        tr.muted = not tr.muted
                    elif 48 <= x <= 84:
                        tr.hidden = not tr.hidden
                        self.timeline_mutated.emit()
                    elif 88 <= x <= 126:
                        tr.locked = not tr.locked
                    self.update()
            return

        if y < RULER_H:
            self._drag_mode = "scrub"
            t = self._x_to_time(x)
            self.set_playhead(t)
            self.playhead_moved.emit(t)
            return

        # Check junction '+' button click before clip trim/drag
        junc = self._hit_junction(x, y)
        if junc and not (mods & (Qt.ControlModifier | Qt.ShiftModifier)):
            _, ca, cb, _, _ = junc
            self._show_junction_menu(ev.globalPosition().toPoint(), ca, cb)
            return

        tr, clip, mode = self._hit_clip(x, y)
        if clip:
            if mods & Qt.ControlModifier:
                if clip in self.selected_clips:
                    self.selected_clips.remove(clip)
                else:
                    self.selected_clips.append(clip)
                self._emit_selection()
                self.update()
                return
            elif mods & Qt.ShiftModifier and self.selected_clips:
                anchor = self.selected_clips[-1]
                lo_t = min(anchor.start_time, clip.start_time)
                hi_t = max(anchor.end_time, clip.end_time)
                for t_row in self.project.tracks:
                    for c in t_row.clips:
                        if c.end_time > lo_t and c.start_time < hi_t and c not in self.selected_clips:
                            self.selected_clips.append(c)
                self._emit_selection()
                self.update()
                return
            elif clip not in self.selected_clips:
                self.selected_clips = [clip]
                self._emit_selection()

            if tr and not tr.locked:
                self._drag_mode = mode
                self._drag_clip = clip
                self._drag_track = tr
                self._orig_track = tr
                self._drag_start_x = x
                self._orig_start = clip.start_time
                self._orig_in = clip.source_in
                self._orig_dur = clip.duration
                self._batch_orig = []
                for sc in self.selected_clips:
                    res = self.project.find_clip(sc.id)
                    if res:
                        self._batch_orig.append((sc, res[0], sc.start_time))
        else:
            # Empty area: start marquee box selection (or scrub if just a click)
            if not (mods & Qt.ControlModifier):
                self.selected_clips = []
                self._emit_selection()
            self._drag_mode = "marquee"
            self._drag_start_pt = QPointF(x, y)
            self._marquee_rect = QRectF(x, y, 1, 1)
        self.update()

    def _show_junction_menu(self, global_pos, ca: Clip, cb: Clip):
        menu = QMenu(self)
        m_tr = menu.addMenu("✦ Add Transition Here")
        for tr_info in TRANSITIONS_CATALOG:
            act = m_tr.addAction(f"{tr_info['name']} ({tr_info['category']})")
            act.setData(("transition", tr_info["name"]))

        m_fx = menu.addMenu("✨ Add Effect to Next Clip")
        for fx_info in EFFECTS_CATALOG:
            act = m_fx.addAction(f"{fx_info['name']} ({fx_info['category']})")
            act.setData(("effect", fx_info))

        menu.addSeparator()
        a_clr = menu.addAction("Remove Transition at Cut")

        chosen = menu.exec(global_pos)
        if not chosen:
            return
        if chosen == a_clr:
            before = [snapshot_clip(ca), snapshot_clip(cb)]
            ca.transition_out = None
            cb.transition_in = None
            after = [snapshot_clip(ca), snapshot_clip(cb)]
            self.undo_stack.push(ClipsStateCommand("Remove Transition", [ca, cb], before, after, self.refresh))
            return
        data = chosen.data()
        if not data:
            return
        kind, payload = data
        if kind == "transition":
            before = [snapshot_clip(ca), snapshot_clip(cb)]
            dur = min(0.8, ca.duration * 0.4, cb.duration * 0.4)
            ca.transition_out = TransitionItem(name=payload, duration=dur)
            cb.transition_in = TransitionItem(name=payload, duration=dur)
            after = [snapshot_clip(ca), snapshot_clip(cb)]
            self.undo_stack.push(ClipsStateCommand(f"Add {payload}", [ca, cb], before, after, self.refresh))
            self.selected_clips = [cb]
            self._emit_selection()
        elif kind == "effect":
            before = [snapshot_clip(cb)]
            cb.effects.append(EffectItem(name=payload["name"], params=copy.deepcopy(payload.get("params", {}))))
            after = [snapshot_clip(cb)]
            self.undo_stack.push(ClipsStateCommand(f"Add {payload['name']}", [cb], before, after, self.refresh))
            self.selected_clips = [cb]
            self._emit_selection()

    def _show_clip_context_menu(self, global_pos, tr: Track, clip: Clip):
        n = len(self.selected_clips)
        menu = QMenu(self)
        if n > 1:
            hdr = menu.addAction(f"✦ {n} Clips Selected")
            hdr.setEnabled(False)
            menu.addSeparator()

        a_split = menu.addAction("✂ Split at Playhead (Ctrl+B)")
        a_copy = menu.addAction(f"Copy {n} Clip(s) (Ctrl+C)")
        a_paste = menu.addAction("Paste at Playhead (Ctrl+V)")
        a_paste.setEnabled(len(self._clipboard_clips) > 0)
        a_dup = menu.addAction(f"Duplicate {n} Clip(s)")
        menu.addSeparator()
        a_detach = menu.addAction("🔊 Detach Audio (Selected)")
        a_mute = menu.addAction("🔇 Mute All Selected")
        a_unmute = menu.addAction("🔊 Unmute All Selected")
        menu.addSeparator()
        a_del = menu.addAction(f"🗑 Delete {n} Clip(s) (Del)")
        a_rdel = menu.addAction("⚡ Ripple Delete (Shift+Del)")

        act = menu.exec(global_pos)
        if act == a_split:
            for sc in list(self.selected_clips):
                res = self.project.find_clip(sc.id)
                if res and sc.start_time + 0.05 < self.playhead < sc.end_time - 0.05:
                    self.undo_stack.push(SplitClipCommand(res[0], sc, self.playhead, self.refresh))
        elif act == a_copy:
            self.copy_selected()
        elif act == a_paste:
            self.paste_at_playhead()
        elif act == a_dup:
            max_end = max(sc.end_time for sc in self.selected_clips)
            min_start = min(sc.start_time for sc in self.selected_clips)
            shift = max_end - min_start
            for sc in list(self.selected_clips):
                res = self.project.find_clip(sc.id)
                if res:
                    dup = copy.deepcopy(sc)
                    dup.id = str(uuid.uuid4())[:8]
                    dup.start_time = sc.start_time + shift
                    self.undo_stack.push(AddClipCommand(res[0], dup, self.refresh))
        elif act == a_detach:
            for sc in list(self.selected_clips):
                if sc.media_type == MediaType.VIDEO and sc.has_audio:
                    self._detach_audio(sc)
        elif act == a_mute:
            before = [snapshot_clip(sc) for sc in self.selected_clips]
            for sc in self.selected_clips:
                sc.audio.muted = True
            after = [snapshot_clip(sc) for sc in self.selected_clips]
            self.undo_stack.push(ClipsStateCommand("Mute Clips", self.selected_clips, before, after, self.refresh))
            self._emit_selection()
        elif act == a_unmute:
            before = [snapshot_clip(sc) for sc in self.selected_clips]
            for sc in self.selected_clips:
                sc.audio.muted = False
            after = [snapshot_clip(sc) for sc in self.selected_clips]
            self.undo_stack.push(ClipsStateCommand("Unmute Clips", self.selected_clips, before, after, self.refresh))
            self._emit_selection()
        elif act == a_del:
            self._delete_clips(self.ripple_enabled)
        elif act == a_rdel:
            self._delete_clips(True)

    def copy_selected(self):
        if self.selected_clips:
            self._clipboard_clips = [copy.deepcopy(c) for c in self.selected_clips]

    def paste_at_playhead(self):
        if not self._clipboard_clips:
            return
        min_t = min(c.start_time for c in self._clipboard_clips)
        new_sel = []
        for src in self._clipboard_clips:
            c = copy.deepcopy(src)
            c.id = str(uuid.uuid4())[:8]
            c.start_time = self.playhead + (src.start_time - min_t)
            want = TrackType.AUDIO if c.media_type == MediaType.AUDIO else TrackType.VIDEO
            compat = [t for t in reversed(self.project.tracks) if t.track_type == want and not t.locked]
            tr = compat[0] if compat else self.project.tracks[0]
            c.track_id = tr.id
            self.undo_stack.push(AddClipCommand(tr, c, self.refresh))
            new_sel.append(c)
        self.selected_clips = new_sel
        self._emit_selection()

    def _detach_audio(self, video_clip: Clip):
        res = self.project.find_clip(video_clip.id)
        if res:
            idx = self.project.tracks.index(res[0])
            if idx + 1 < len(self.project.tracks) and not self.project.tracks[idx + 1].locked:
                tr = self.project.tracks[idx + 1]
            else:
                tr = self._get_or_create_track()
        else:
            tr = self._get_or_create_track()
        ac = Clip(
            media_id=video_clip.media_id,
            name=f"{video_clip.name} (Audio)",
            media_type=MediaType.AUDIO,
            source_path=video_clip.source_path,
            track_id=tr.id,
            start_time=video_clip.start_time,
            source_in=video_clip.source_in,
            duration=video_clip.duration,
            source_duration=video_clip.source_duration,
            has_audio=True,
            speed=video_clip.speed,
            audio=copy.deepcopy(video_clip.audio),
        )
        video_clip.has_audio = False
        video_clip.audio.muted = True
        self.undo_stack.push(AddClipCommand(tr, ac, self.refresh))

    def _delete_clips(self, ripple: bool):
        targets = sorted(self.selected_clips, key=lambda c: c.start_time, reverse=True)
        if not targets:
            return
        self.selected_clips = []
        self._emit_selection()
        if len(targets) > 1:
            self.undo_stack.beginMacro(f"Delete {len(targets)} Clips")
        for c in targets:
            res = self.project.find_clip(c.id)
            if res:
                self.undo_stack.push(DeleteClipCommand(self.project, res[0], c, ripple, self.refresh))
        if len(targets) > 1:
            self.undo_stack.endMacro()

    def mouseMoveEvent(self, ev):
        x, y = ev.position().x(), ev.position().y()
        if not self._drag_mode:
            junc = self._hit_junction(x, y)
            if junc != self._hover_junction:
                self._hover_junction = junc
                self.update()
            if junc:
                self.setCursor(Qt.PointingHandCursor)
                return
            _, clip, mode = self._hit_clip(x, y)
            if mode in ("trim_left", "trim_right"):
                self.setCursor(Qt.SizeHorCursor)
            elif clip:
                self.setCursor(Qt.OpenHandCursor)
            else:
                self.setCursor(Qt.ArrowCursor)
            return

        if self._drag_mode == "scrub":
            t = self._x_to_time(x)
            self.set_playhead(t)
            self.playhead_moved.emit(t)
            return

        if self._drag_mode == "marquee" and self._drag_start_pt is not None:
            self._marquee_rect = QRectF(self._drag_start_pt, QPointF(x, y)).normalized()
            # Live select clips intersecting marquee
            sel = []
            for idx, tr in enumerate(self.project.tracks):
                ty = RULER_H + idx * TRACK_H
                for c in tr.clips:
                    cr = QRectF(self._time_to_x(c.start_time), ty + 4, max(6.0, c.duration * self.px_per_sec), TRACK_H - 8)
                    if cr.intersects(self._marquee_rect):
                        sel.append(c)
            self.selected_clips = sel
            self.update()
            return

        c = self._drag_clip
        if not c:
            return
        dt = (x - self._drag_start_x) / self.px_per_sec

        if self._drag_mode == "move":
            snapped_lead = self._snap_time(self._orig_start + dt, ignore_clips=self.selected_clips)
            actual_dt = snapped_lead - self._orig_start
            # Prevent any selected clip from going < 0
            if self._batch_orig:
                min_orig = min(ot for _, _, ot in self._batch_orig)
                if min_orig + actual_dt < 0.0:
                    actual_dt = -min_orig
                for sc, _, orig_t in self._batch_orig:
                    sc.start_time = max(0.0, orig_t + actual_dt)
            else:
                c.start_time = max(0.0, snapped_lead)

            # Vertical track move when single clip dragged (any unlocked track)
            if len(self.selected_clips) == 1:
                target_tr = self._track_at_y(y)
                if target_tr and not target_tr.locked and target_tr != self._drag_track:
                    if c in self._drag_track.clips:
                        self._drag_track.clips.remove(c)
                    target_tr.clips.append(c)
                    c.track_id = target_tr.id
                    self._drag_track = target_tr
        elif self._drag_mode == "trim_left":
            max_shift = self._orig_dur - 0.1
            shift = max(-self._orig_in, min(max_shift, dt))
            c.start_time = max(0.0, self._orig_start + shift)
            c.source_in = self._orig_in + shift
            c.duration = self._orig_dur - shift
        elif self._drag_mode == "trim_right":
            new_dur = max(0.1, self._orig_dur + dt)
            if c.media_type in (MediaType.VIDEO, MediaType.AUDIO):
                new_dur = min(new_dur, max(0.1, c.source_duration - c.source_in))
            c.duration = new_dur

        self._update_size()
        self.update()

    def mouseReleaseEvent(self, ev):
        if self._drag_mode == "marquee":
            if self._marquee_rect and self._marquee_rect.width() < 5 and self._marquee_rect.height() < 5:
                # Was a simple click -> move playhead
                t = self._x_to_time(ev.position().x())
                self.set_playhead(t)
                self.playhead_moved.emit(t)
            else:
                self._emit_selection()
            self._marquee_rect = None
            self._drag_mode = ""
            self.update()
            return

        if self._drag_mode == "move" and self._batch_orig:
            moves = []
            for sc, orig_tr, orig_t in self._batch_orig:
                res = self.project.find_clip(sc.id)
                cur_tr = res[0] if res else orig_tr
                cur_t = sc.start_time
                if abs(cur_t - orig_t) > 1e-4 or cur_tr != orig_tr:
                    # Revert before pushing command
                    sc.start_time = orig_t
                    if cur_tr != orig_tr:
                        if sc in cur_tr.clips:
                            cur_tr.clips.remove(sc)
                        if sc not in orig_tr.clips:
                            orig_tr.clips.append(sc)
                    moves.append((sc, orig_tr, cur_tr, orig_t, cur_t))
            if moves:
                self.undo_stack.push(BatchMoveCommand(moves, self.refresh))
        elif self._drag_mode in ("trim_left", "trim_right") and self._drag_clip:
            c = self._drag_clip
            ns, ni, nd = c.start_time, c.source_in, c.duration
            if abs(ns - self._orig_start) > 1e-4 or abs(nd - self._orig_dur) > 1e-4:
                c.start_time, c.source_in, c.duration = self._orig_start, self._orig_in, self._orig_dur
                cmd = TrimClipCommand(c, self._orig_start, self._orig_in, self._orig_dur, ns, ni, nd, self.refresh)
                self.undo_stack.push(cmd)

        self._drag_mode = ""
        self._drag_clip = None
        self._batch_orig = []
        self.setCursor(Qt.ArrowCursor)
        self.update()

    def refresh(self):
        self._update_size()
        self.update()
        self.timeline_mutated.emit()

    def _get_clip_thumb(self, c: Clip) -> Optional[QPixmap]:
        if not c.media_id:
            return None
        if c.media_id in self._thumb_cache:
            return self._thumb_cache[c.media_id]
        m = next((x for x in self.project.media_bin if x.id == c.media_id), None)
        if m and m.thumbnail_path and os.path.exists(m.thumbnail_path):
            px = QPixmap(m.thumbnail_path)
            if not px.isNull():
                self._thumb_cache[c.media_id] = px
                return px
        return None

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()

        p.fillRect(0, 0, w, h, QColor("#121419"))
        p.fillRect(HEADER_W, 0, w - HEADER_W, RULER_H, QColor("#1A1D24"))
        p.setPen(QPen(QColor("#323744"), 1))
        p.drawLine(0, RULER_H, w, RULER_H)

        sec_step = 5 if self.px_per_sec < 20 else (2 if self.px_per_sec < 40 else 1)
        p.setFont(QFont("Sans", 8))
        max_sec = int(self.project.duration + 20)
        for s in range(0, max_sec + 1, sec_step):
            x = self._time_to_x(s)
            p.setPen(QColor("#525866"))
            p.drawLine(int(x), RULER_H - 10, int(x), RULER_H)
            p.setPen(QColor("#9AA0AE"))
            mins, secs = divmod(s, 60)
            p.drawText(int(x) + 3, 14, f"{mins:02d}:{secs:02d}")

        for mk in self.project.markers:
            mx = self._time_to_x(mk.time)
            p.setBrush(QColor(mk.color))
            p.setPen(Qt.NoPen)
            poly = QPolygonF([
                QPointF(mx, RULER_H - 12), QPointF(mx + 6, RULER_H - 6),
                QPointF(mx, RULER_H), QPointF(mx - 6, RULER_H - 6),
            ])
            p.drawPolygon(poly)

        for idx, tr in enumerate(self.project.tracks):
            ty = RULER_H + idx * TRACK_H
            lane_col = QColor("#161920") if idx % 2 == 0 else QColor("#14171D")
            p.fillRect(HEADER_W, ty, w - HEADER_W, TRACK_H, lane_col)
            p.setPen(QColor("#232732"))
            p.drawLine(0, ty + TRACK_H, w, ty + TRACK_H)

            p.fillRect(0, ty, HEADER_W, TRACK_H, QColor("#1C1F27"))
            p.setPen(QColor("#E4E7EC"))
            p.setFont(QFont("Sans", 9, QFont.Bold))
            p.drawText(10, ty + 20, tr.name)

            p.setFont(QFont("Sans", 8, QFont.Bold))
            self._draw_pill(p, 8, ty + 30, 34, 20, "M", tr.muted, "#EF4444")
            self._draw_pill(p, 48, ty + 30, 34, 20, "Hide", tr.hidden, "#F59E0B")
            self._draw_pill(p, 88, ty + 30, 38, 20, "Lock", tr.locked, "#3B82F6")

            for c in tr.clips:
                self._draw_clip(p, c, ty)

        # Subtle hint below last track showing unlimited tracks can be dropped
        end_y = RULER_H + len(self.project.tracks) * TRACK_H
        if h - end_y > 32:
            p.setPen(QColor("#3E4554"))
            p.setFont(QFont("Sans", 9))
            p.drawText(
                QRectF(HEADER_W + 16, end_y + 10, w - HEADER_W - 32, 28),
                Qt.AlignLeft | Qt.AlignVCenter,
                "+ Drop Video, Audio, Title, Effect, or 3D LUT here to create a new track",
            )

        if self._drop_preview_rect is not None:
            p.setPen(QPen(QColor("#00D2B8"), 2, Qt.DashLine))
            p.setBrush(QColor(0, 210, 184, 50))
            p.drawRoundedRect(self._drop_preview_rect, 5, 5)

        if self._hover_junction is not None:
            _, _, _, jx, jy = self._hover_junction
            p.setBrush(QColor("#00D2B8"))
            p.setPen(QPen(QColor("#0F1216"), 2))
            p.drawEllipse(QPointF(jx, jy), 11, 11)
            p.setPen(QPen(QColor("#0F1216"), 2.2))
            p.drawLine(int(jx - 5), int(jy), int(jx + 5), int(jy))
            p.drawLine(int(jx), int(jy - 5), int(jx), int(jy + 5))

        if self._marquee_rect is not None:
            p.setPen(QPen(QColor("#00D2B8"), 1, Qt.DashLine))
            p.setBrush(QColor(0, 210, 184, 35))
            p.drawRect(self._marquee_rect)

        p.setPen(QPen(QColor("#2E3340"), 1))
        p.drawLine(HEADER_W, 0, HEADER_W, h)

        px = self._time_to_x(self.playhead)
        p.setPen(QPen(QColor("#00D2B8"), 2))
        p.drawLine(int(px), 0, int(px), h)
        p.setBrush(QColor("#00D2B8"))
        p.setPen(Qt.NoPen)
        p.drawRect(int(px) - 5, 0, 10, 12)

    @staticmethod
    def _draw_pill(p: QPainter, x: int, y: int, w: int, h: int, text: str, active: bool, active_hex: str):
        p.setBrush(QColor(active_hex) if active else QColor("#282C36"))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(x, y, w, h, 4, 4)
        p.setPen(QColor("#FFFFFF") if active else QColor("#9AA0AE"))
        p.drawText(QRectF(x, y, w, h), Qt.AlignCenter, text)

    def _draw_clip(self, p: QPainter, c: Clip, ty: int):
        x1 = self._time_to_x(c.start_time)
        cw = max(8.0, c.duration * self.px_per_sec)
        rect = QRectF(x1, ty + 4, cw, TRACK_H - 8)

        colors = {
            MediaType.VIDEO: "#2563EB",
            MediaType.AUDIO: "#059669",
            MediaType.TEXT: "#7C3AED",
            MediaType.IMAGE: "#D97706",
            MediaType.COLOR: "#475569",
            MediaType.ADJUSTMENT: "#DB2777",
        }
        base = QColor(colors.get(c.media_type, "#2563EB"))
        is_sel = c in self.selected_clips
        p.setPen(QPen(QColor("#00D2B8"), 2.5) if is_sel else QPen(base.darker(140), 1))
        p.setBrush(base if is_sel else base.darker(120))
        p.drawRoundedRect(rect, 5, 5)

        text_left = 6
        if c.media_type in (MediaType.VIDEO, MediaType.IMAGE) and cw > 56:
            thumb = self._get_clip_thumb(c)
            if thumb:
                th = int(rect.height() - 6)
                tw = int(th * 16 / 9)
                p.drawPixmap(int(x1 + 4), int(rect.top() + 3), tw, th, thumb)
                text_left = tw + 10

        if c.has_audio and c.source_path and c.media_type in (MediaType.VIDEO, MediaType.AUDIO):
            peaks = get_waveform_peaks_async(c.source_path, on_ready=self.update, num_bins=160)
            if peaks:
                p.setPen(QPen(QColor(255, 255, 255, 110), 1))
                mid_y = rect.bottom() - 14
                n = len(peaks)
                step_x = cw / max(1, n)
                for i, pk in enumerate(peaks):
                    lx = x1 + i * step_x
                    if lx > x1 + cw - 2:
                        break
                    amp = pk * 16.0
                    p.drawLine(int(lx), int(mid_y - amp), int(lx), int(mid_y + amp))

        p.setPen(QColor("#FFFFFF"))
        p.setFont(QFont("Sans", 8, QFont.Bold))
        badges = []
        if abs(c.speed - 1.0) > 0.01:
            badges.append(f"{c.speed:.1f}x")
        if c.speed_ramp:
            badges.append("RAMP")
        if c.effects:
            badges.append(f"FX:{len(c.effects)}")
        if c.color.lut_path:
            badges.append("LUT")
        if c.transition_in or c.transition_out:
            badges.append("TR")
        title = c.name + (f" [{' '.join(badges)}]" if badges else "")
        p.drawText(rect.adjusted(text_left, 3, -6, -4), Qt.AlignTop | Qt.AlignLeft, title)


class TimelineWidget(QWidget):
    clips_selected = Signal(list)
    clip_selected = Signal(object)
    playhead_moved = Signal(float)
    timeline_changed = Signal()
    media_imported = Signal()

    def __init__(self, project: Project, undo_stack: QUndoStack, parent=None):
        super().__init__(parent)
        self.project = project
        self.undo_stack = undo_stack
        self._build_ui()

    def _build_ui(self):
        v = QVBoxLayout(self)
        v.setContentsMargins(4, 4, 4, 4)

        tb = QHBoxLayout()
        btn_split = QPushButton("✂ Split (Ctrl+B)")
        btn_del = QPushButton("🗑 Delete")
        btn_rdel = QPushButton("⚡ Ripple Delete")
        btn_marker = QPushButton("🔖 Marker (M)")
        btn_add_tr = QPushButton("+ Add Track")

        self.btn_snap = QPushButton("🧲 Snap")
        self.btn_snap.setCheckable(True)
        self.btn_snap.setChecked(True)

        self.btn_ripple = QPushButton("Ripple")
        self.btn_ripple.setCheckable(True)
        self.btn_ripple.setChecked(True)

        btn_split.clicked.connect(self.split_selected)
        btn_del.clicked.connect(lambda: self.delete_selected())
        btn_rdel.clicked.connect(lambda: self.delete_selected(True))
        btn_marker.clicked.connect(self.add_marker)
        btn_add_tr.clicked.connect(lambda: self.add_track(TrackType.VIDEO))
        self.btn_snap.toggled.connect(lambda on: setattr(self.canvas, "snap_enabled", on))
        self.btn_ripple.toggled.connect(lambda on: setattr(self.canvas, "ripple_enabled", on))

        for b in (btn_split, btn_del, btn_rdel, btn_marker, btn_add_tr, self.btn_snap, self.btn_ripple):
            tb.addWidget(b)

        tb.addStretch()
        tb.addWidget(QLabel("Zoom:"))
        self.zoom_slider = QSlider(Qt.Horizontal)
        self.zoom_slider.setRange(10, 180)
        self.zoom_slider.setValue(40)
        self.zoom_slider.setFixedWidth(130)
        self.zoom_slider.valueChanged.connect(lambda val: self.canvas.set_zoom(float(val)))
        tb.addWidget(self.zoom_slider)
        v.addLayout(tb)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(False)
        self.canvas = TimelineCanvas(self.project, self.undo_stack)
        self.canvas.clips_selected.connect(self.clips_selected.emit)
        self.canvas.clip_selected.connect(self.clip_selected.emit)
        self.canvas.playhead_moved.connect(self.playhead_moved.emit)
        self.canvas.timeline_mutated.connect(self.timeline_changed.emit)
        self.canvas.media_imported.connect(self.media_imported.emit)
        self.scroll.setWidget(self.canvas)
        v.addWidget(self.scroll)

    def resizeEvent(self, ev):
        super().resizeEvent(ev)
        self.canvas._update_size()

    def wheelEvent(self, ev):
        if ev.modifiers() & Qt.ControlModifier:
            delta = 8 if ev.angleDelta().y() > 0 else -8
            self.zoom_slider.setValue(max(10, min(180, self.zoom_slider.value() + delta)))
            ev.accept()
        else:
            super().wheelEvent(ev)

    def set_project(self, project: Project):
        self.project = project
        self.canvas.set_project(project)

    def split_selected(self):
        t = self.canvas.playhead
        if self.canvas.selected_clips:
            did = False
            for c in list(self.canvas.selected_clips):
                res = self.project.find_clip(c.id)
                if res and c.start_time + 0.05 < t < c.end_time - 0.05:
                    self.undo_stack.push(SplitClipCommand(res[0], c, t, self.canvas.refresh))
                    did = True
            if did:
                return
        for tr in self.project.tracks:
            if tr.locked:
                continue
            for clip in list(tr.clips):
                if clip.start_time + 0.05 < t < clip.end_time - 0.05:
                    self.undo_stack.push(SplitClipCommand(tr, clip, t, self.canvas.refresh))
                    return

    def delete_selected(self, ripple: Optional[bool] = None):
        use_ripple = self.btn_ripple.isChecked() if ripple is None else ripple
        self.canvas._delete_clips(use_ripple)

    def add_marker(self):
        self.project.markers.append(Marker(time=self.canvas.playhead, label="Marker"))
        self.canvas.update()

    def add_track(self, ttype: TrackType = TrackType.VIDEO):
        count = len(self.project.tracks) + 1
        tr = Track(name=f"Untitled {count}", track_type=TrackType.VIDEO)
        self.project.tracks.append(tr)
        self.canvas.refresh()
