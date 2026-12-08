"""Multi-track real-time video/image/text compositor for OpenFilmora."""
from __future__ import annotations

import os
os.environ.setdefault("OPENCV_FFMPEG_LOGLEVEL", "-8")
os.environ.setdefault("OPENCV_LOG_LEVEL", "SILENT")

import threading
from collections import OrderedDict
from typing import Dict, Optional, Tuple
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from core.models import Clip, MediaType, Project, TrackType
from engine.lut import load_lut_cached

_VIGNETTE_CACHE: Dict[Tuple[int, int, float], np.ndarray] = {}
_FACE_CASCADE = None


def _get_face_cascade():
    global _FACE_CASCADE
    if _FACE_CASCADE is None:
        try:
            fc = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
            if not fc.empty():
                _FACE_CASCADE = fc
        except Exception:
            pass
    return _FACE_CASCADE


class FrameCompositor:
    """Thread-safe, fast multi-track video/image/text compositor for OpenFilmora."""

    def __init__(self, for_export: bool = False):
        self._caps: Dict[str, cv2.VideoCapture] = {}
        self._img_cache: Dict[str, np.ndarray] = {}
        self._frame_cache: OrderedDict[Tuple[str, int, int, int], np.ndarray] = OrderedDict()
        self._text_cache: Dict[str, np.ndarray] = {}
        self._font_cache: Dict[Tuple[str, int], ImageFont.FreeTypeFont] = {}
        self._for_export = for_export
        self._lock = threading.Lock()

    def release(self):
        with self._lock:
            for cap in self._caps.values():
                cap.release()
            self._caps.clear()
            self._img_cache.clear()
            self._frame_cache.clear()
            self._text_cache.clear()
            self._font_cache.clear()

    def _get_video_frame(self, path: str, time_sec: float, target_w: int, target_h: int) -> Optional[np.ndarray]:
        if not path:
            return None
        cap = self._caps.get(path)
        if cap is None or not cap.isOpened():
            cap = cv2.VideoCapture(path)
            if not cap.isOpened():
                return None
            self._caps[path] = cap

        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        target_frame = max(0, int(round(time_sec * fps)))
        cache_key = (path, target_frame, target_w, target_h)
        if cache_key in self._frame_cache:
            self._frame_cache.move_to_end(cache_key)
            return self._frame_cache[cache_key].copy()

        cur_frame = int(cap.get(cv2.CAP_PROP_POS_FRAMES))
        # Sequential read or forward grab avoids H.264 keyframe seek glitches
        if target_frame == cur_frame:
            pass
        elif 0 < (target_frame - cur_frame) <= 30:
            for _ in range(target_frame - cur_frame):
                cap.grab()
        else:
            cap.set(cv2.CAP_PROP_POS_FRAMES, target_frame)

        ok, frame = cap.read()
        if not ok or frame is None:
            return None

        # Early downscale for preview speed (avoids running color/effects on 4K frames during preview)
        ih, iw = frame.shape[:2]
        if iw > target_w * 1.15 or ih > target_h * 1.15:
            ratio = min(target_w / max(1, iw), target_h / max(1, ih))
            nw = max(2, int(iw * ratio))
            nh = max(2, int(ih * ratio))
            frame = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_LINEAR)

        if not self._for_export:
            self._frame_cache[cache_key] = frame
            if len(self._frame_cache) > 48:
                self._frame_cache.popitem(last=False)
            return frame.copy()
        return frame

    def _get_image(self, path: str) -> Optional[np.ndarray]:
        if path in self._img_cache:
            return self._img_cache[path].copy()
        img = cv2.imread(path, cv2.IMREAD_UNCHANGED)
        if img is not None:
            if len(self._img_cache) > 32:
                self._img_cache.clear()
            self._img_cache[path] = img
            return img.copy()
        return None

    def render_frame(self, project: Project, timeline_time: float, preview_scale: float = 1.0) -> np.ndarray:
        with self._lock:
            out_w = max(64, int(project.width * preview_scale))
            out_h = max(64, int(project.height * preview_scale))
            canvas = np.zeros((out_h, out_w, 3), dtype=np.uint8)

            # Render all visible tracks bottom-up regardless of track label
            video_tracks = [t for t in project.tracks if not t.hidden]
            for track in reversed(video_tracks):
                for clip in track.clips:
                    if clip.media_type == MediaType.AUDIO:
                        continue
                    if clip.start_time <= timeline_time < clip.end_time:
                        if clip.media_type == MediaType.ADJUSTMENT:
                            canvas = self._apply_color(canvas, clip)
                            canvas = self._apply_effects(canvas, clip)
                            continue
                        fg_bgra = self._render_clip_frame(clip, timeline_time, out_w, out_h, preview_scale)
                        if fg_bgra is not None:
                            canvas = self._composite(canvas, fg_bgra, clip, timeline_time)
            return canvas

    def _render_clip_frame(
        self, clip: Clip, timeline_time: float, out_w: int, out_h: int, scale: float
    ) -> Optional[np.ndarray]:
        local_t = timeline_time - clip.start_time

        if clip.media_type == MediaType.COLOR:
            hex_c = clip.color_hex.lstrip("#")
            r, g, b = int(hex_c[0:2], 16), int(hex_c[2:4], 16), int(hex_c[4:6], 16)
            bgra = np.zeros((out_h, out_w, 4), dtype=np.uint8)
            bgra[:, :] = (b, g, r, 255)
        elif clip.media_type == MediaType.TEXT:
            bgra = self._render_text_clip(clip, local_t, out_w, out_h, scale)
        elif clip.media_type == MediaType.IMAGE:
            raw = self._get_image(clip.source_path)
            if raw is None:
                return None
            bgra = self._to_bgra(raw)
        elif clip.media_type == MediaType.VIDEO:
            src_t = clip.effective_source_time(timeline_time)
            read_path = (
                clip.proxy_path
                if (not self._for_export and clip.proxy_path and os.path.exists(clip.proxy_path))
                else clip.source_path
            )
            raw = self._get_video_frame(read_path, src_t, out_w, out_h)
            if raw is None:
                return None
            bgra = self._to_bgra(raw)
        else:
            return None

        # 1. Stabilization transform if computed
        if clip.stabilized_transforms:
            fps = 30.0
            idx = min(len(clip.stabilized_transforms) - 1, max(0, int(local_t * fps)))
            dx, dy, da = clip.stabilized_transforms[idx]
            h, w = bgra.shape[:2]
            m = cv2.getRotationMatrix2D((w / 2, h / 2), da * 180.0 / np.pi, 1.0)
            m[0, 2] += dx * scale
            m[1, 2] += dy * scale
            bgra = cv2.warpAffine(bgra, m, (w, h), borderMode=cv2.BORDER_REPLICATE)

        # 2. Crop & Flip
        t = clip.transform
        h, w = bgra.shape[:2]
        x1 = int(w * max(0.0, min(0.45, t.crop_left)))
        x2 = int(w * (1.0 - max(0.0, min(0.45, t.crop_right))))
        y1 = int(h * max(0.0, min(0.45, t.crop_top)))
        y2 = int(h * (1.0 - max(0.0, min(0.45, t.crop_bottom))))
        if x2 > x1 + 4 and y2 > y1 + 4:
            bgra = bgra[y1:y2, x1:x2]
        if t.flip_h:
            bgra = cv2.flip(bgra, 1)
        if t.flip_v:
            bgra = cv2.flip(bgra, 0)

        # 3. Color Grading & 3D LUT (on BGR channels)
        bgr = bgra[:, :, :3]
        bgr = self._apply_color(bgr, clip)
        bgr = self._apply_effects(bgr, clip)
        bgra[:, :, :3] = bgr

        # 4. Chroma Key
        if clip.chroma_key.enabled:
            bgra = self._apply_chroma_key(bgra, clip)

        # 5. Fit to canvas + Transform (Scale, Position, Rotation)
        bgra = self._fit_and_transform(bgra, clip, timeline_time, out_w, out_h, scale)

        # 6. Mask
        if clip.mask.shape != "none":
            bgra = self._apply_mask(bgra, clip)

        # 7. Transitions (In / Out)
        bgra = self._apply_transitions(bgra, clip, local_t)

        return bgra

    @staticmethod
    def _to_bgra(img: np.ndarray) -> np.ndarray:
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGRA)
        elif img.shape[2] == 3:
            alpha = np.full((img.shape[0], img.shape[1], 1), 255, dtype=np.uint8)
            img = np.concatenate([img, alpha], axis=2)
        return img

    def _render_text_clip(
        self, clip: Clip, local_t: float, out_w: int, out_h: int, scale: float
    ) -> np.ndarray:
        ts = clip.text
        if ts.animation == "none":
            ckey = f"{clip.id}_{ts.text}_{ts.font_size}_{ts.color}_{ts.bg_color}_{ts.outline_width}_{ts.align}_{ts.shadow}_{out_w}x{out_h}"
            if ckey in self._text_cache:
                return self._text_cache[ckey].copy()

        img = Image.new("RGBA", (out_w, out_h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)

        text_str = ts.text
        anim_alpha = 1.0
        offset_x, offset_y = 0, 0
        zoom = 1.0
        anim_dur = min(0.8, clip.duration * 0.4)
        p = min(1.0, local_t / max(0.05, anim_dur))

        if ts.animation == "fade_in":
            anim_alpha = p
        elif ts.animation == "slide_up":
            offset_y = int((1.0 - p) * out_h * 0.25)
            anim_alpha = p
        elif ts.animation == "slide_left":
            offset_x = int((1.0 - p) * out_w * 0.25)
            anim_alpha = p
        elif ts.animation == "typewriter":
            chars = max(1, int(len(text_str) * p))
            text_str = text_str[:chars]
        elif ts.animation == "zoom_in":
            zoom = 0.5 + 0.5 * p
            anim_alpha = p

        font_px = max(12, int(ts.font_size * scale * zoom))
        win_dir = os.environ.get("WINDIR", "C:/Windows")
        if ts.bold:
            candidates = (
                f"{win_dir}/Fonts/segoeuib.ttf",
                f"{win_dir}/Fonts/arialbd.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            )
        else:
            candidates = (
                f"{win_dir}/Fonts/segoeui.ttf",
                f"{win_dir}/Fonts/arial.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            )
        fp = candidates[0]
        font = self._font_cache.get((fp, font_px))
        if font is None:
            for cand in candidates:
                try:
                    font = ImageFont.truetype(cand, font_px)
                    self._font_cache[(fp, font_px)] = font
                    break
                except Exception:
                    continue
        if font is None:
            font = ImageFont.load_default()

        bbox = draw.multiline_textbbox((0, 0), text_str, font=font, align=ts.align)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        if ts.align == "left":
            tx = int(out_w * 0.08) + offset_x
        elif ts.align == "right":
            tx = int(out_w * 0.92 - tw) + offset_x
        else:
            tx = (out_w - tw) // 2 + offset_x
        ty = (out_h - th) // 2 + offset_y

        if ts.bg_color:
            bg = self._parse_rgba(ts.bg_color)
            pad = int(16 * scale)
            draw.rounded_rectangle(
                [tx - pad, ty - pad, tx + tw + pad, ty + th + pad],
                radius=int(10 * scale),
                fill=bg,
            )

        fg = self._parse_rgba(ts.color, anim_alpha)
        outline = self._parse_rgba(ts.outline_color, anim_alpha)
        ow = max(0, int(ts.outline_width * scale))

        if ts.shadow:
            draw.multiline_text(
                (tx + int(4 * scale), ty + int(4 * scale)),
                text_str, font=font, fill=(0, 0, 0, int(160 * anim_alpha)), align=ts.align
            )

        draw.multiline_text(
            (tx, ty), text_str, font=font, fill=fg, align=ts.align,
            stroke_width=ow, stroke_fill=outline if ow > 0 else None
        )

        rgba = np.array(img)
        bgra = cv2.cvtColor(rgba, cv2.COLOR_RGBA2BGRA)
        if ts.animation == "none":
            if len(self._text_cache) > 24:
                self._text_cache.clear()
            self._text_cache[ckey] = bgra
            return bgra.copy()
        return bgra

    @staticmethod
    def _parse_rgba(hex_str: str, alpha_mul: float = 1.0) -> Tuple[int, int, int, int]:
        h = hex_str.strip().lstrip("#")
        if len(h) == 6:
            r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
            a = 255
        elif len(h) == 8:
            r, g, b, a = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), int(h[6:8], 16)
        else:
            r, g, b, a = 255, 255, 255, 255
        return (r, g, b, int(a * alpha_mul))

    @staticmethod
    def _apply_color(bgr: np.ndarray, clip: Clip) -> np.ndarray:
        c = clip.color
        needs_float = any([
            c.brightness != 0, c.contrast != 0, c.saturation != 0,
            c.temperature != 0, c.tint != 0, c.exposure != 0, abs(c.gamma - 1.0) > 0.01
        ])
        if needs_float:
            img = bgr.astype(np.float32) / 255.0
            if c.exposure != 0:
                img *= (2.0 ** (c.exposure / 50.0))
            if c.brightness != 0:
                img += c.brightness / 200.0
            if c.contrast != 0:
                factor = (100.0 + c.contrast) / 100.0
                img = (img - 0.5) * factor + 0.5
            if abs(c.gamma - 1.0) > 0.01:
                img = np.power(np.clip(img, 0.0, 1.0), 1.0 / max(0.1, c.gamma))
            if c.temperature != 0:
                t = c.temperature / 300.0
                img[:, :, 2] += t   # R
                img[:, :, 0] -= t   # B
            if c.tint != 0:
                img[:, :, 1] += c.tint / 300.0
            img = np.clip(img, 0.0, 1.0)
            if c.saturation != 0:
                hsv = cv2.cvtColor((img * 255).astype(np.uint8), cv2.COLOR_BGR2HSV).astype(np.float32)
                hsv[:, :, 1] = np.clip(hsv[:, :, 1] * (1.0 + c.saturation / 100.0), 0, 255)
                bgr = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)
            else:
                bgr = (img * 255).astype(np.uint8)

        if c.lut_path:
            lut = load_lut_cached(c.lut_path)
            if lut is not None:
                bgr = lut.apply_bgr(bgr, c.lut_intensity)
        return bgr

    @staticmethod
    def _apply_effects(bgr: np.ndarray, clip: Clip) -> np.ndarray:
        for fx in clip.effects:
            if not fx.enabled:
                continue
            name = fx.name
            if name == "Gaussian Blur":
                k = int(fx.params.get("radius", 11)) | 1
                bgr = cv2.GaussianBlur(bgr, (k, k), 0)
            elif name == "Mosaic / Pixelate":
                bs = max(2, int(fx.params.get("block_size", 16)))
                h, w = bgr.shape[:2]
                small = cv2.resize(bgr, (max(1, w // bs), max(1, h // bs)), interpolation=cv2.INTER_LINEAR)
                bgr = cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST)
            elif name == "Vignette":
                h, w = bgr.shape[:2]
                strength = round(float(fx.params.get("strength", 0.6)), 2)
                vkey = (h, w, strength)
                mask = _VIGNETTE_CACHE.get(vkey)
                if mask is None:
                    Y, X = np.ogrid[:h, :w]
                    dist = np.sqrt(((X - w / 2) / (w / 2)) ** 2 + ((Y - h / 2) / (h / 2)) ** 2)
                    mask = np.clip(1.0 - strength * (dist ** 2) * 0.6, 0.0, 1.0).astype(np.float32)[..., None]
                    if len(_VIGNETTE_CACHE) > 8:
                        _VIGNETTE_CACHE.clear()
                    _VIGNETTE_CACHE[vkey] = mask
                bgr = (bgr.astype(np.float32) * mask).astype(np.uint8)
            elif name == "Film Grain":
                amt = int(fx.params.get("amount", 20))
                noise = np.random.randint(-amt, amt + 1, bgr.shape, dtype=np.int16)
                bgr = np.clip(bgr.astype(np.int16) + noise, 0, 255).astype(np.uint8)
            elif name == "Sharpen":
                amt = float(fx.params.get("amount", 1.2))
                blur = cv2.GaussianBlur(bgr, (0, 0), 2.0)
                bgr = cv2.addWeighted(bgr, 1.0 + amt, blur, -amt, 0)
            elif name == "Black & White":
                gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
                bgr = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
            elif name == "Sepia Vintage":
                kernel = np.array([[0.272, 0.534, 0.131],
                                   [0.349, 0.686, 0.168],
                                   [0.393, 0.769, 0.189]], dtype=np.float32)
                bgr = np.clip(bgr.astype(np.float32) @ kernel.T, 0, 255).astype(np.uint8)
            elif name == "Cool Cinema":
                f = bgr.astype(np.float32)
                f[:, :, 0] = np.clip(f[:, :, 0] * 1.15, 0, 255)
                f[:, :, 2] = np.clip(f[:, :, 2] * 0.88, 0, 255)
                bgr = f.astype(np.uint8)
            elif name == "Warm Sunset":
                f = bgr.astype(np.float32)
                f[:, :, 2] = np.clip(f[:, :, 2] * 1.18, 0, 255)
                f[:, :, 1] = np.clip(f[:, :, 1] * 1.04, 0, 255)
                f[:, :, 0] = np.clip(f[:, :, 0] * 0.82, 0, 255)
                bgr = f.astype(np.uint8)
            elif name == "Chromatic Aberration":
                s = int(fx.params.get("shift", 8))
                out = bgr.copy()
                out[:, s:, 2] = bgr[:, :-s, 2] if s > 0 else bgr[:, :, 2]
                out[:, :-s, 0] = bgr[:, s:, 0] if s > 0 else bgr[:, :, 0]
                bgr = out
            elif name == "Mirror Horizontal":
                w = bgr.shape[1]
                half = bgr[:, :w // 2]
                bgr[:, w - half.shape[1]:] = cv2.flip(half, 1)
            elif name == "Edge Glow":
                edges = cv2.Canny(bgr, 80, 180)
                edges_bgr = cv2.cvtColor(edges, cv2.COLOR_GRAY2BGR)
                edges_bgr[:, :, 0] = edges  # cyan-ish glow
                edges_bgr[:, :, 1] = edges
                bgr = cv2.addWeighted(bgr, 0.85, edges_bgr, float(fx.params.get("intensity", 0.8)), 0)
            elif name == "Invert Colors":
                bgr = 255 - bgr
            elif name == "AI Auto Color":
                lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
                l, a, b_ch = cv2.split(lab)
                clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
                l2 = clahe.apply(l)
                bgr = cv2.cvtColor(cv2.merge([l2, a, b_ch]), cv2.COLOR_LAB2BGR)
            elif name == "AI Video Denoise":
                bgr = cv2.bilateralFilter(bgr, 5, 35, 35)
            elif name == "AI Portrait Blur":
                h, w = bgr.shape[:2]
                blurred = cv2.GaussianBlur(bgr, (25, 25), 0)
                mask = np.zeros((h, w), dtype=np.float32)
                fc = _get_face_cascade()
                cx, cy, rx, ry = w // 2, int(h * 0.48), int(w * 0.25), int(h * 0.42)
                if fc is not None:
                    small = cv2.resize(bgr, (min(w, 320), min(h, 180)))
                    faces = fc.detectMultiScale(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), 1.15, 4)
                    if len(faces) > 0:
                        fx, fy, fw, fh = max(faces, key=lambda b: b[2] * b[3])
                        sx, sy = w / small.shape[1], h / small.shape[0]
                        cx = int((fx + fw * 0.5) * sx)
                        cy = int((fy + fh * 0.7) * sy)
                        rx = max(20, int(fw * sx * 1.4))
                        ry = max(30, int(fh * sy * 2.2))
                cv2.ellipse(mask, (cx, cy), (rx, ry), 0, 0, 360, 1.0, -1)
                mask = cv2.GaussianBlur(mask, (31, 31), 0)[..., None]
                bgr = (bgr.astype(np.float32) * mask + blurred.astype(np.float32) * (1.0 - mask)).astype(np.uint8)
            elif name == "AI Face Blur":
                fc = _get_face_cascade()
                if fc is not None:
                    h, w = bgr.shape[:2]
                    small = cv2.resize(bgr, (min(w, 320), min(h, 180)))
                    faces = fc.detectMultiScale(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), 1.15, 4)
                    sx, sy = w / small.shape[1], h / small.shape[0]
                    for fx, fy, fw, fh in faces:
                        x1, y1 = max(0, int(fx * sx)), max(0, int(fy * sy))
                        x2, y2 = min(w, int((fx + fw) * sx)), min(h, int((fy + fh) * sy))
                        if x2 > x1 + 4 and y2 > y1 + 4:
                            roi = bgr[y1:y2, x1:x2]
                            sm = cv2.resize(roi, (max(2, (x2 - x1) // 12), max(2, (y2 - y1) // 12)), interpolation=cv2.INTER_LINEAR)
                            bgr[y1:y2, x1:x2] = cv2.resize(sm, (x2 - x1, y2 - y1), interpolation=cv2.INTER_NEAREST)
        return bgr

    @staticmethod
    def _apply_chroma_key(bgra: np.ndarray, clip: Clip) -> np.ndarray:
        ck = clip.chroma_key
        hex_c = ck.key_color.lstrip("#")
        kr, kg, kb = int(hex_c[0:2], 16), int(hex_c[2:4], 16), int(hex_c[4:6], 16)
        bgr = bgra[:, :, :3].astype(np.float32)
        target = np.array([kb, kg, kr], dtype=np.float32)
        dist = np.linalg.norm(bgr - target, axis=2)
        tol = ck.tolerance * 2.5
        feather = max(1.0, ck.edge_feather * 2.5)
        alpha = np.clip((dist - tol) / feather, 0.0, 1.0)
        if ck.spill_suppression > 0 and kg > kr and kg > kb:
            # Suppress green spill near edges
            spill = np.clip((1.0 - alpha) * ck.spill_suppression, 0.0, 1.0)
            bgr[:, :, 1] = bgr[:, :, 1] * (1.0 - spill) + np.minimum(bgr[:, :, 0], bgr[:, :, 2]) * spill
            bgra[:, :, :3] = np.clip(bgr, 0, 255).astype(np.uint8)
        bgra[:, :, 3] = (bgra[:, :, 3].astype(np.float32) * alpha).astype(np.uint8)
        return bgra

    @staticmethod
    def _apply_mask(bgra: np.ndarray, clip: Clip) -> np.ndarray:
        mk = clip.mask
        h, w = bgra.shape[:2]
        Y, X = np.ogrid[:h, :w]
        nx = X / max(1.0, float(w))
        ny = Y / max(1.0, float(h))
        feather = max(0.005, mk.feather)

        if mk.shape == "rectangle":
            dx = np.abs(nx - mk.center_x) / max(0.01, mk.width / 2.0)
            dy = np.abs(ny - mk.center_y) / max(0.01, mk.height / 2.0)
            d = np.maximum(dx, dy)
            m = np.clip(1.0 - (d - 1.0) / feather, 0.0, 1.0)
        elif mk.shape == "circle":
            dx = (nx - mk.center_x) / max(0.01, mk.width / 2.0)
            dy = (ny - mk.center_y) / max(0.01, mk.height / 2.0)
            d = np.sqrt(dx * dx + dy * dy)
            m = np.clip(1.0 - (d - 1.0) / feather, 0.0, 1.0)
        elif mk.shape == "linear":
            m = np.clip((ny - (mk.center_y - feather)) / (2 * feather), 0.0, 1.0)
            m = np.broadcast_to(m, (h, w)).copy()
        elif mk.shape == "vignette":
            dx = (nx - 0.5) * 2.0
            dy = (ny - 0.5) * 2.0
            d = np.sqrt(dx * dx + dy * dy)
            m = np.clip(1.0 - (d - 0.6) / max(0.1, feather * 4.0), 0.0, 1.0)
        else:
            return bgra

        if mk.invert:
            m = 1.0 - m
        bgra[:, :, 3] = (bgra[:, :, 3].astype(np.float32) * m).astype(np.uint8)
        return bgra

    @staticmethod
    def _fit_and_transform(
        bgra: np.ndarray, clip: Clip, timeline_time: float, out_w: int, out_h: int, scale: float
    ) -> np.ndarray:
        ih, iw = bgra.shape[:2]
        # Fit preserving aspect ratio
        fit_ratio = min(out_w / max(1, iw), out_h / max(1, ih))
        sx = clip.get_animated_value("scale_x", clip.transform.scale_x, timeline_time)
        sy = clip.get_animated_value("scale_y", clip.transform.scale_y, timeline_time)
        px = clip.get_animated_value("pos_x", clip.transform.pos_x, timeline_time) * scale
        py = clip.get_animated_value("pos_y", clip.transform.pos_y, timeline_time) * scale
        rot = clip.get_animated_value("rotation", clip.transform.rotation, timeline_time)

        nw = max(2, int(iw * fit_ratio * sx))
        nh = max(2, int(ih * fit_ratio * sy))
        if (nw, nh) != (iw, ih):
            bgra = cv2.resize(bgra, (nw, nh), interpolation=cv2.INTER_LINEAR)

        canvas = np.zeros((out_h, out_w, 4), dtype=np.uint8)
        if abs(rot) < 0.01 and abs(px) < 0.5 and abs(py) < 0.5 and nw <= out_w and nh <= out_h:
            x0 = (out_w - nw) // 2
            y0 = (out_h - nh) // 2
            canvas[y0:y0 + nh, x0:x0 + nw] = bgra
            return canvas

        M = cv2.getRotationMatrix2D((nw / 2.0, nh / 2.0), -rot, 1.0)
        M[0, 2] += (out_w / 2.0 - nw / 2.0) + px
        M[1, 2] += (out_h / 2.0 - nh / 2.0) + py
        return cv2.warpAffine(bgra, M, (out_w, out_h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))

    @staticmethod
    def _apply_transitions(bgra: np.ndarray, clip: Clip, local_t: float) -> np.ndarray:
        h, w = bgra.shape[:2]
        for is_in, tr in ((True, clip.transition_in), (False, clip.transition_out)):
            if tr is None or tr.duration <= 0:
                continue
            if is_in and local_t < tr.duration:
                p = max(0.0, min(1.0, local_t / tr.duration))
            elif (not is_in) and local_t > (clip.duration - tr.duration):
                p = max(0.0, min(1.0, (clip.duration - local_t) / tr.duration))
            else:
                continue

            name = tr.name
            if name == "Cross Dissolve":
                bgra[:, :, 3] = (bgra[:, :, 3].astype(np.float32) * p).astype(np.uint8)
            elif name == "Dip to Black":
                bgra[:, :, :3] = (bgra[:, :, :3].astype(np.float32) * p).astype(np.uint8)
            elif name == "Dip to White":
                f = bgra[:, :, :3].astype(np.float32)
                bgra[:, :, :3] = (f * p + 255.0 * (1.0 - p)).astype(np.uint8)
            elif name == "Wipe Left":
                cut = int(w * (1.0 - p))
                bgra[:, :cut, 3] = 0
            elif name == "Wipe Right":
                cut = int(w * p)
                bgra[:, cut:, 3] = 0
            elif name == "Wipe Up":
                cut = int(h * (1.0 - p))
                bgra[:cut, :, 3] = 0
            elif name == "Wipe Down":
                cut = int(h * p)
                bgra[cut:, :, 3] = 0
            elif name == "Slide Left":
                dx = int(w * (1.0 - p))
                out = np.zeros_like(bgra)
                if dx < w:
                    out[:, dx:] = bgra[:, :w - dx]
                bgra = out
            elif name == "Slide Right":
                dx = int(w * (1.0 - p))
                out = np.zeros_like(bgra)
                if dx < w:
                    out[:, :w - dx] = bgra[:, dx:]
                bgra = out
            elif name == "Zoom In":
                z = max(0.1, p)
                M = cv2.getRotationMatrix2D((w / 2, h / 2), 0, z)
                bgra = cv2.warpAffine(bgra, M, (w, h))
                bgra[:, :, 3] = (bgra[:, :, 3].astype(np.float32) * p).astype(np.uint8)
            elif name == "Zoom Out":
                z = 2.0 - p
                M = cv2.getRotationMatrix2D((w / 2, h / 2), 0, z)
                bgra = cv2.warpAffine(bgra, M, (w, h))
                bgra[:, :, 3] = (bgra[:, :, 3].astype(np.float32) * p).astype(np.uint8)
            elif name == "Glitch":
                shift = int((1.0 - p) * 35)
                if shift > 0:
                    bgra[:, shift:, 2] = bgra[:, :-shift, 2]
                    bgra[:, :-shift, 0] = bgra[:, shift:, 0]
                bgra[:, :, 3] = (bgra[:, :, 3].astype(np.float32) * p).astype(np.uint8)
            elif name == "Flash":
                flash = (1.0 - p) * 200.0
                bgra[:, :, :3] = np.clip(bgra[:, :, :3].astype(np.float32) + flash, 0, 255).astype(np.uint8)
        return bgra

    @staticmethod
    def _composite(bg: np.ndarray, fg_bgra: np.ndarray, clip: Clip, timeline_time: float) -> np.ndarray:
        op = clip.get_animated_value("opacity", clip.transform.opacity, timeline_time)
        alpha = (fg_bgra[:, :, 3:4].astype(np.float32) / 255.0) * max(0.0, min(1.0, op))
        fg = fg_bgra[:, :, :3].astype(np.float32)
        bg_f = bg.astype(np.float32)

        mode = clip.transform.blend_mode
        if mode == "multiply":
            blended = (bg_f * fg) / 255.0
        elif mode == "screen":
            blended = 255.0 - ((255.0 - bg_f) * (255.0 - fg)) / 255.0
        elif mode == "overlay":
            low = 2.0 * bg_f * fg / 255.0
            high = 255.0 - 2.0 * (255.0 - bg_f) * (255.0 - fg) / 255.0
            blended = np.where(bg_f < 128.0, low, high)
        elif mode == "add":
            blended = np.minimum(255.0, bg_f + fg)
        else:
            blended = fg

        out = bg_f * (1.0 - alpha) + blended * alpha
        return np.clip(out, 0, 255).astype(np.uint8)
