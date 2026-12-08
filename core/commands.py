"""Undo/Redo command classes for timeline and clip editing."""
from __future__ import annotations

import copy
from typing import Callable, Dict, List, Optional
from PySide6.QtGui import QUndoCommand
from core.models import Clip, Marker, Project, Track


def snapshot_clip(c: Clip) -> dict:
    return copy.deepcopy(c.__dict__)


def restore_clip(c: Clip, state: dict) -> None:
    for k, v in state.items():
        setattr(c, k, copy.deepcopy(v))


class ClipsStateCommand(QUndoCommand):
    """Universal Undo/Redo command for effects, transitions, LUTs, AI tools, and inspector edits."""

    def __init__(
        self,
        description: str,
        clips: List[Clip],
        before_states: List[dict],
        after_states: List[dict],
        refresh_cb: Callable[[], None],
        project: Optional[Project] = None,
        markers_before: Optional[List[Marker]] = None,
        markers_after: Optional[List[Marker]] = None,
        merge_id: int = -1,
    ):
        super().__init__(description)
        self.clips = list(clips)
        self.before_states = before_states
        self.after_states = after_states
        self.refresh_cb = refresh_cb
        self.project = project
        self.markers_before = markers_before
        self.markers_after = markers_after
        self._merge_id = merge_id
        self._first_redo = True

    def id(self) -> int:
        return self._merge_id

    def mergeWith(self, other: QUndoCommand) -> bool:
        if not isinstance(other, ClipsStateCommand) or self._merge_id == -1 or other._merge_id != self._merge_id:
            return False
        if [c.id for c in self.clips] != [c.id for c in other.clips]:
            return False
        self.after_states = other.after_states
        return True

    def redo(self):
        if self._first_redo:
            self._first_redo = False
            # State already applied by caller; just refresh UI
            self.refresh_cb()
            return
        for c, st in zip(self.clips, self.after_states):
            restore_clip(c, st)
        if self.project is not None and self.markers_after is not None:
            self.project.markers = copy.deepcopy(self.markers_after)
        self.refresh_cb()

    def undo(self):
        for c, st in zip(self.clips, self.before_states):
            restore_clip(c, st)
        if self.project is not None and self.markers_before is not None:
            self.project.markers = copy.deepcopy(self.markers_before)
        self.refresh_cb()


class TimelineCommand(QUndoCommand):
    def __init__(self, description: str, refresh_cb: Callable[[], None]):
        super().__init__(description)
        self.refresh_cb = refresh_cb


class AddClipCommand(TimelineCommand):
    def __init__(self, track: Track, clip: Clip, refresh_cb: Callable[[], None]):
        super().__init__(f"Add {clip.name}", refresh_cb)
        self.track = track
        self.clip = clip

    def redo(self):
        if self.clip not in self.track.clips:
            self.track.clips.append(self.clip)
        self.refresh_cb()

    def undo(self):
        if self.clip in self.track.clips:
            self.track.clips.remove(self.clip)
        self.refresh_cb()


class DeleteClipCommand(TimelineCommand):
    def __init__(self, project: Project, track: Track, clip: Clip, ripple: bool, refresh_cb: Callable[[], None]):
        super().__init__(f"Delete {clip.name}", refresh_cb)
        self.project = project
        self.track = track
        self.clip = clip
        self.ripple = ripple
        self.shifted: list[tuple[Clip, float]] = []

    def redo(self):
        if self.clip in self.track.clips:
            self.track.clips.remove(self.clip)
        if self.ripple:
            self.shifted = []
            for c in self.track.clips:
                if c.start_time >= self.clip.end_time - 1e-4:
                    self.shifted.append((c, c.start_time))
                    c.start_time = max(0.0, c.start_time - self.clip.duration)
        self.refresh_cb()

    def undo(self):
        for c, old_t in self.shifted:
            c.start_time = old_t
        if self.clip not in self.track.clips:
            self.track.clips.append(self.clip)
        self.refresh_cb()


class MoveClipCommand(TimelineCommand):
    def __init__(
        self,
        clip: Clip,
        old_track: Track,
        new_track: Track,
        old_start: float,
        new_start: float,
        refresh_cb: Callable[[], None],
    ):
        super().__init__(f"Move {clip.name}", refresh_cb)
        self.clip = clip
        self.old_track = old_track
        self.new_track = new_track
        self.old_start = old_start
        self.new_start = new_start

    def redo(self):
        if self.old_track != self.new_track:
            if self.clip in self.old_track.clips:
                self.old_track.clips.remove(self.clip)
            if self.clip not in self.new_track.clips:
                self.new_track.clips.append(self.clip)
            self.clip.track_id = self.new_track.id
        self.clip.start_time = self.new_start
        self.refresh_cb()

    def undo(self):
        if self.old_track != self.new_track:
            if self.clip in self.new_track.clips:
                self.new_track.clips.remove(self.clip)
            if self.clip not in self.old_track.clips:
                self.old_track.clips.append(self.clip)
            self.clip.track_id = self.old_track.id
        self.clip.start_time = self.old_start
        self.refresh_cb()


class TrimClipCommand(TimelineCommand):
    def __init__(
        self,
        clip: Clip,
        old_start: float,
        old_in: float,
        old_dur: float,
        new_start: float,
        new_in: float,
        new_dur: float,
        refresh_cb: Callable[[], None],
    ):
        super().__init__(f"Trim {clip.name}", refresh_cb)
        self.clip = clip
        self.old_vals = (old_start, old_in, old_dur)
        self.new_vals = (new_start, new_in, new_dur)

    def redo(self):
        self.clip.start_time, self.clip.source_in, self.clip.duration = self.new_vals
        self.refresh_cb()

    def undo(self):
        self.clip.start_time, self.clip.source_in, self.clip.duration = self.old_vals
        self.refresh_cb()


class SplitClipCommand(TimelineCommand):
    def __init__(self, track: Track, clip: Clip, split_time: float, refresh_cb: Callable[[], None]):
        super().__init__(f"Split {clip.name}", refresh_cb)
        self.track = track
        self.clip = clip
        self.split_time = split_time
        self.old_duration = clip.duration
        self.right_clip: Optional[Clip] = None

    def redo(self):
        offset = self.split_time - self.clip.start_time
        if offset <= 0.05 or offset >= self.old_duration - 0.05:
            return
        self.clip.duration = offset
        right = copy.deepcopy(self.clip)
        import uuid
        right.id = str(uuid.uuid4())[:8]
        right.start_time = self.split_time
        right.source_in = self.clip.source_in + offset * self.clip.speed
        right.duration = self.old_duration - offset
        self.right_clip = right
        self.track.clips.append(right)
        self.refresh_cb()

    def undo(self):
        if self.right_clip and self.right_clip in self.track.clips:
            self.track.clips.remove(self.right_clip)
        self.clip.duration = self.old_duration
        self.refresh_cb()
