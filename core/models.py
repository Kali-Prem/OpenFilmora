"""Core data models for OpenFilmora NLE projects, tracks, clips, and effects."""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field, asdict
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional


class MediaType(str, Enum):
    VIDEO = "video"
    AUDIO = "audio"
    IMAGE = "image"
    TEXT = "text"
    COLOR = "color"
    ADJUSTMENT = "adjustment"


class TrackType(str, Enum):
    VIDEO = "video"
    AUDIO = "audio"


@dataclass
class Keyframe:
    """Represents a keyframe value at a normalized or clip-relative time (seconds)."""
    time: float
    value: float
    easing: str = "linear"  # linear, ease_in, ease_out, ease_in_out


@dataclass
class SpeedPoint:
    """Speed ramp control point, modeled after Filmora's CurvedSpeed schema."""
    source_normal_pos: float  # 0.0 to 100.0 (%)
    speed_ratio: float        # 0.1 to 10.0
    is_freeze_frame: bool = False


@dataclass
class TransformSettings:
    scale_x: float = 1.0
    scale_y: float = 1.0
    pos_x: float = 0.0        # pixels offset from center
    pos_y: float = 0.0
    rotation: float = 0.0     # degrees
    opacity: float = 1.0      # 0.0 to 1.0
    flip_h: bool = False
    flip_v: bool = False
    blend_mode: str = "normal"  # normal, multiply, screen, overlay, add
    crop_left: float = 0.0    # 0.0 to 0.5
    crop_right: float = 0.0
    crop_top: float = 0.0
    crop_bottom: float = 0.0


@dataclass
class ColorSettings:
    brightness: float = 0.0   # -100 to 100
    contrast: float = 0.0     # -100 to 100
    saturation: float = 0.0   # -100 to 100
    temperature: float = 0.0  # -100 to 100
    tint: float = 0.0         # -100 to 100
    exposure: float = 0.0     # -100 to 100
    gamma: float = 1.0        # 0.2 to 3.0
    lut_path: str = ""        # path to .cube file
    lut_intensity: float = 1.0


@dataclass
class ChromaKeySettings:
    enabled: bool = False
    key_color: str = "#00FF00"
    tolerance: float = 35.0   # 0 to 100
    edge_feather: float = 5.0 # 0 to 50
    spill_suppression: float = 0.2


@dataclass
class MaskSettings:
    shape: str = "none"       # none, rectangle, circle, linear, vignette
    center_x: float = 0.5     # 0.0 to 1.0
    center_y: float = 0.5
    width: float = 0.6
    height: float = 0.6
    feather: float = 0.05
    invert: bool = False


@dataclass
class AudioSettings:
    volume: float = 1.0       # 0.0 to 3.0 (1.0 = 100%)
    muted: bool = False
    fade_in: float = 0.0      # seconds
    fade_out: float = 0.0     # seconds
    pitch_semitones: float = 0.0
    denoise: bool = False
    denoise_strength: float = 0.5
    compressor: bool = False
    ducking: bool = False
    eq_bands: List[float] = field(default_factory=lambda: [0.0] * 10)  # 10-band EQ (-12 to +12 dB)


@dataclass
class TextSettings:
    text: str = "Title Text"
    font_family: str = "Sans"
    font_size: int = 64
    color: str = "#FFFFFF"
    bg_color: str = ""
    outline_color: str = "#000000"
    outline_width: int = 3
    shadow: bool = True
    bold: bool = True
    italic: bool = False
    align: str = "center"     # left, center, right
    animation: str = "none"   # none, fade_in, slide_up, slide_left, typewriter, zoom_in


@dataclass
class EffectItem:
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    name: str = ""
    params: Dict[str, Any] = field(default_factory=dict)
    enabled: bool = True


@dataclass
class TransitionItem:
    name: str = "Cross Dissolve"
    duration: float = 1.0     # seconds


@dataclass
class MediaItem:
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    name: str = ""
    path: str = ""
    media_type: MediaType = MediaType.VIDEO
    duration: float = 5.0
    width: int = 1920
    height: int = 1080
    fps: float = 30.0
    has_audio: bool = True
    proxy_path: str = ""
    thumbnail_path: str = ""
    color_hex: str = "#1E1E2E"


@dataclass
class Clip:
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    media_id: str = ""
    name: str = ""
    media_type: MediaType = MediaType.VIDEO
    source_path: str = ""
    proxy_path: str = ""
    track_id: str = ""
    start_time: float = 0.0       # position on timeline (seconds)
    source_in: float = 0.0        # trim in-point in source media (seconds)
    duration: float = 5.0         # duration on timeline (seconds)
    source_duration: float = 5.0  # total duration of source media
    has_audio: bool = True
    linked_clip_id: str = ""      # for linked A/V or detached audio
    speed: float = 1.0
    reversed: bool = False
    speed_ramp: List[SpeedPoint] = field(default_factory=list)
    transform: TransformSettings = field(default_factory=TransformSettings)
    color: ColorSettings = field(default_factory=ColorSettings)
    chroma_key: ChromaKeySettings = field(default_factory=ChromaKeySettings)
    mask: MaskSettings = field(default_factory=MaskSettings)
    audio: AudioSettings = field(default_factory=AudioSettings)
    text: TextSettings = field(default_factory=TextSettings)
    effects: List[EffectItem] = field(default_factory=list)
    transition_in: Optional[TransitionItem] = None
    transition_out: Optional[TransitionItem] = None
    keyframes: Dict[str, List[Keyframe]] = field(default_factory=dict)  # prop -> [Keyframe]
    stabilized_transforms: List[List[float]] = field(default_factory=list)
    color_hex: str = "#2D7FF9"

    @property
    def end_time(self) -> float:
        return self.start_time + self.duration

    def effective_source_time(self, timeline_time: float) -> float:
        """Map timeline time to source media time considering speed, reverse, and speed ramps."""
        local_t = max(0.0, min(self.duration, timeline_time - self.start_time))
        if self.duration <= 0:
            return self.source_in

        if self.speed_ramp and len(self.speed_ramp) >= 2:
            # Integrate piecewise linear speed curve
            norm_t = local_t / self.duration * 100.0
            pts = sorted(self.speed_ramp, key=lambda p: p.source_normal_pos)
            # Sample integration
            steps = 50
            dt = norm_t / steps
            accum = 0.0
            for i in range(steps):
                p_pos = (i + 0.5) * dt
                spd = self._interp_speed(pts, p_pos)
                accum += (dt / 100.0) * self.duration * spd
            src_offset = accum
        else:
            src_offset = local_t * self.speed

        if self.reversed:
            t = (self.source_in + self.duration * self.speed) - src_offset
        else:
            t = self.source_in + src_offset
        return max(0.0, min(self.source_duration - 0.001, t))

    @staticmethod
    def _interp_speed(pts: List[SpeedPoint], pos: float) -> float:
        if pos <= pts[0].source_normal_pos:
            return 0.0 if pts[0].is_freeze_frame else pts[0].speed_ratio
        if pos >= pts[-1].source_normal_pos:
            return 0.0 if pts[-1].is_freeze_frame else pts[-1].speed_ratio
        for i in range(len(pts) - 1):
            a, b = pts[i], pts[i + 1]
            if a.source_normal_pos <= pos <= b.source_normal_pos:
                if a.is_freeze_frame:
                    return 0.0
                span = b.source_normal_pos - a.source_normal_pos
                if span <= 1e-6:
                    return a.speed_ratio
                alpha = (pos - a.source_normal_pos) / span
                return a.speed_ratio + alpha * (b.speed_ratio - a.speed_ratio)
        return 1.0

    def get_animated_value(self, prop: str, default: float, timeline_time: float) -> float:
        kfs = self.keyframes.get(prop)
        if not kfs:
            return default
        local_t = timeline_time - self.start_time
        kfs_sorted = sorted(kfs, key=lambda k: k.time)
        if local_t <= kfs_sorted[0].time:
            return kfs_sorted[0].value
        if local_t >= kfs_sorted[-1].time:
            return kfs_sorted[-1].value
        for i in range(len(kfs_sorted) - 1):
            k1, k2 = kfs_sorted[i], kfs_sorted[i + 1]
            if k1.time <= local_t <= k2.time:
                span = k2.time - k1.time
                if span <= 1e-6:
                    return k1.value
                t = (local_t - k1.time) / span
                if k1.easing == "ease_in":
                    t = t * t
                elif k1.easing == "ease_out":
                    t = 1.0 - (1.0 - t) ** 2
                elif k1.easing == "ease_in_out":
                    t = 3 * t * t - 2 * t * t * t
                return k1.value + t * (k2.value - k1.value)
        return default


@dataclass
class Track:
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    name: str = "Video 1"
    track_type: TrackType = TrackType.VIDEO
    muted: bool = False
    hidden: bool = False
    locked: bool = False
    clips: List[Clip] = field(default_factory=list)


@dataclass
class Marker:
    id: str = field(default_factory=lambda: str(uuid.uuid4())[:8])
    time: float = 0.0
    label: str = "Marker"
    color: str = "#FFB020"


@dataclass
class Project:
    name: str = "Untitled Project"
    width: int = 1920
    height: int = 1080
    fps: float = 30.0
    sample_rate: int = 48000
    media_bin: List[MediaItem] = field(default_factory=list)
    tracks: List[Track] = field(default_factory=list)
    markers: List[Marker] = field(default_factory=list)
    file_path: str = ""

    def __post_init__(self):
        if not self.tracks:
            self.tracks = [
                Track(id="t1", name="Untitled 1", track_type=TrackType.VIDEO),
                Track(id="t2", name="Untitled 2", track_type=TrackType.VIDEO),
                Track(id="t3", name="Untitled 3", track_type=TrackType.VIDEO),
                Track(id="t4", name="Untitled 4", track_type=TrackType.VIDEO),
            ]

    @property
    def duration(self) -> float:
        max_t = 0.0
        for tr in self.tracks:
            for c in tr.clips:
                if c.end_time > max_t:
                    max_t = c.end_time
        return max(10.0, max_t)

    def find_clip(self, clip_id: str) -> Optional[tuple[Track, Clip]]:
        for tr in self.tracks:
            for c in tr.clips:
                if c.id == clip_id:
                    return tr, c
        return None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def save(self, path: str) -> None:
        self.file_path = path
        Path(path).write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: str) -> "Project":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        proj = cls(
            name=data.get("name", "Untitled"),
            width=data.get("width", 1920),
            height=data.get("height", 1080),
            fps=data.get("fps", 30.0),
            sample_rate=data.get("sample_rate", 48000),
            file_path=path,
        )
        proj.media_bin = [
            MediaItem(
                **{**m, "media_type": MediaType(m["media_type"])}
            )
            for m in data.get("media_bin", [])
        ]
        proj.markers = [Marker(**mk) for mk in data.get("markers", [])]
        tracks = []
        for tr in data.get("tracks", []):
            clips = []
            for c in tr.get("clips", []):
                c_copy = dict(c)
                c_copy["media_type"] = MediaType(c_copy["media_type"])
                c_copy["transform"] = TransformSettings(**c_copy.get("transform", {}))
                c_copy["color"] = ColorSettings(**c_copy.get("color", {}))
                c_copy["chroma_key"] = ChromaKeySettings(**c_copy.get("chroma_key", {}))
                c_copy["mask"] = MaskSettings(**c_copy.get("mask", {}))
                c_copy["audio"] = AudioSettings(**c_copy.get("audio", {}))
                c_copy["text"] = TextSettings(**c_copy.get("text", {}))
                c_copy["effects"] = [EffectItem(**e) for e in c_copy.get("effects", [])]
                c_copy["speed_ramp"] = [SpeedPoint(**sp) for sp in c_copy.get("speed_ramp", [])]
                if c_copy.get("transition_in"):
                    c_copy["transition_in"] = TransitionItem(**c_copy["transition_in"])
                if c_copy.get("transition_out"):
                    c_copy["transition_out"] = TransitionItem(**c_copy["transition_out"])
                kfs = {}
                for prop, klist in c_copy.get("keyframes", {}).items():
                    kfs[prop] = [Keyframe(**k) for k in klist]
                c_copy["keyframes"] = kfs
                clips.append(Clip(**c_copy))
            tracks.append(
                Track(
                    id=tr["id"],
                    name=tr["name"],
                    track_type=TrackType(tr["track_type"]),
                    muted=tr.get("muted", False),
                    hidden=tr.get("hidden", False),
                    locked=tr.get("locked", False),
                    clips=clips,
                )
            )
        if tracks:
            proj.tracks = tracks
        return proj
