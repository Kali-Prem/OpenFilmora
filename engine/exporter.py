"""Ultra-Fast WYSIWYG Video & Audio Exporter:
Tier 1: Native C FFmpeg Filtergraph + GPU Hardware Encoding (VAAPI/NVENC)
Tier 2: Multi-Core Parallel ProcessPool Compositor + GPU Hardware Encoding
"""
from __future__ import annotations

import concurrent.futures
import multiprocessing
import os
import re
import subprocess
import tempfile
from functools import lru_cache
from typing import List, Optional, Tuple
from PySide6.QtCore import QThread, Signal

from core.models import Clip, MediaType, Project, TrackType
from core.platform_utils import is_windows, popen_kwargs, resolve_bin
from engine.audio import build_audio_filterchain
from engine.compositor import FrameCompositor


@lru_cache(maxsize=1)
def detect_gpu_encoder() -> Optional[str]:
    """Probe working GPU H.264 encoder on Windows (NVENC/AMF/QSV) or Linux (NVENC/VAAPI)."""
    candidates = ("h264_nvenc", "h264_amf", "h264_qsv") if is_windows() else ("h264_nvenc", "h264_vaapi")
    ff = resolve_bin("ffmpeg")
    for enc in candidates:
        try:
            if enc == "h264_vaapi":
                if not os.path.exists("/dev/dri/renderD128"):
                    continue
                cmd = [
                    ff, "-y", "-f", "lavfi", "-i", "testsrc=duration=0.1:size=320x180:rate=30",
                    "-vaapi_device", "/dev/dri/renderD128", "-vf", "format=nv12,hwupload",
                    "-c:v", "h264_vaapi", "-f", "null", "-"
                ]
            else:
                cmd = [
                    ff, "-y", "-f", "lavfi", "-i", "testsrc=duration=0.1:size=320x180:rate=30",
                    "-c:v", enc, "-f", "null", "-"
                ]
            res = subprocess.run(cmd, capture_output=True, timeout=5, **popen_kwargs())
            if res.returncode == 0:
                return enc
        except Exception:
            continue
    return None


def _render_chunk_worker(args: Tuple) -> str:
    """Top-level multiprocessing worker to render a time chunk [start_f, end_f) to a temp MP4."""
    (
        project_dict, start_f, end_f, width, height, fps,
        preset, crf, gpu_enc, out_chunk_path
    ) = args
    # Reconstruct lightweight Project from dict
    import json
    tmp_proj = os.path.join(tempfile.gettempdir(), f"of_chunk_{os.getpid()}_{start_f}.ofp")
    with open(tmp_proj, "w", encoding="utf-8") as f:
        json.dump(project_dict, f)
    project = Project.load(tmp_proj)
    try:
        os.remove(tmp_proj)
    except Exception:
        pass
    project.width = width
    project.height = height

    cmd = [
        "ffmpeg", "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "bgr24",
        "-s", f"{width}x{height}", "-r", f"{fps}", "-i", "pipe:0",
    ]
    if gpu_enc == "h264_vaapi":
        cmd += [
            "-vaapi_device", "/dev/dri/renderD128",
            "-vf", "format=nv12,hwupload",
            "-c:v", "h264_vaapi", "-qp", str(max(14, crf)),
        ]
    elif gpu_enc == "h264_nvenc":
        cmd += ["-c:v", "h264_nvenc", "-preset", "p1", "-cq", str(crf), "-pix_fmt", "yuv420p"]
    else:
        cmd += ["-threads", "2", "-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p"]
    cmd.append(out_chunk_path)

    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    compositor = FrameCompositor(for_export=True)
    try:
        for i in range(start_f, end_f):
            frame = compositor.render_frame(project, i / fps, preview_scale=1.0)
            proc.stdin.write(frame.tobytes())
    finally:
        compositor.release()
    proc.stdin.close()
    proc.wait()
    return out_chunk_path


FFMPEG_NATIVE_EFFECTS = {
    "Gaussian Blur", "Sharpen", "Black & White", "Sepia Vintage", "Vignette", "Invert Colors"
}


class ExportWorker(QThread):
    progress = Signal(int, str)
    finished_ok = Signal(str)
    failed = Signal(str)

    def __init__(
        self,
        project: Project,
        out_path: str,
        width: int,
        height: int,
        fps: float,
        vcodec: str,
        acodec: str,
        crf: int,
        audio_only: bool = False,
        preset: str = "ultrafast",
        use_gpu: bool = True,
    ):
        super().__init__()
        self.project = project
        self.out_path = out_path
        self.width = width
        self.height = height
        self.fps = fps
        self.vcodec = vcodec
        self.acodec = acodec
        self.crf = crf
        self.audio_only = audio_only
        self.preset = preset
        self.use_gpu = use_gpu
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def _collect_audio_clips(self) -> List[Clip]:
        clips: List[Clip] = []
        for tr in self.project.tracks:
            if tr.muted:
                continue
            for c in tr.clips:
                if c.audio.muted or not c.source_path or not os.path.exists(c.source_path):
                    continue
                if c.media_type == MediaType.AUDIO or (c.has_audio and c.media_type == MediaType.VIDEO):
                    clips.append(c)
        return clips

    def _timeline_end(self) -> float:
        end = 0.0
        for tr in self.project.tracks:
            for c in tr.clips:
                if c.end_time > end:
                    end = c.end_time
        return end

    @staticmethod
    def _clip_needs_python_compositor(c: Clip) -> bool:
        t = c.transform
        col = c.color
        if c.media_type != MediaType.VIDEO:
            return True
        if any(fx.enabled and fx.name not in FFMPEG_NATIVE_EFFECTS for fx in c.effects):
            return True
        return bool(
            c.chroma_key.enabled
            or c.mask.shape != "none"
            or c.speed_ramp
            or c.keyframes
            or c.stabilized_transforms
            or c.transition_in is not None
            or c.transition_out is not None
            or c.reversed
            or abs(col.temperature) > 0.5 or abs(col.tint) > 0.5 or abs(col.exposure) > 0.5
            or abs(t.scale_x - 1.0) > 0.01 or abs(t.scale_y - 1.0) > 0.01
            or abs(t.pos_x) > 0.5 or abs(t.pos_y) > 0.5 or abs(t.rotation) > 0.1
            or abs(t.opacity - 1.0) > 0.01
            or t.crop_left > 0.001 or t.crop_right > 0.001 or t.crop_top > 0.001 or t.crop_bottom > 0.001
        )

    def _can_use_native_ffmpeg(self) -> Optional[Tuple[List[Clip], List[Clip]]]:
        """Check if main visual track + optional static Title overlays can run 100% in native C FFmpeg + GPU."""
        if self.audio_only or self.vcodec == "gif":
            return None
        active_v_tracks = [
            t for t in self.project.tracks
            if not t.hidden and any(c.media_type != MediaType.AUDIO for c in t.clips)
        ]
        if not active_v_tracks:
            return None

        # Bottom-most active visual track is main track; upper tracks can have static TEXT overlays
        main_tr = active_v_tracks[-1]
        clips = sorted([c for c in main_tr.clips if c.media_type != MediaType.AUDIO], key=lambda c: c.start_time)
        if not clips:
            return None
        cur_t = 0.0
        for c in clips:
            if abs(c.start_time - cur_t) > 0.08:
                return None
            if not c.source_path or not os.path.exists(c.source_path):
                return None
            if self._clip_needs_python_compositor(c):
                return None
            cur_t = c.end_time

        overlays: List[Clip] = []
        for otr in reversed(active_v_tracks[:-1]):
            for oc in sorted(otr.clips, key=lambda x: x.start_time):
                if oc.media_type == MediaType.TEXT and oc.text.animation == "none" and not oc.keyframes:
                    overlays.append(oc)
                else:
                    return None
        return (clips, overlays)

    def _build_native_clip_vf(self, c: Clip) -> List[str]:
        vf = []
        if abs(c.speed - 1.0) > 0.01:
            vf.append(f"setpts=(PTS-STARTPTS)/{c.speed:.4f}")
        else:
            vf.append("setpts=PTS-STARTPTS")
        vf.append(
            f"scale={self.width}:{self.height}:force_original_aspect_ratio=decrease,"
            f"pad={self.width}:{self.height}:(ow-iw)/2:(oh-ih)/2:black,fps={self.fps}"
        )
        if c.transform.flip_h:
            vf.append("hflip")
        if c.transform.flip_v:
            vf.append("vflip")

        col = c.color
        if any(abs(x) > 0.1 for x in (col.brightness, col.contrast, col.saturation)) or abs(col.gamma - 1.0) > 0.01:
            b = max(-1.0, min(1.0, col.brightness / 100.0))
            ct = max(-2.0, min(2.0, (100.0 + col.contrast) / 100.0))
            sat = max(0.0, min(3.0, (100.0 + col.saturation) / 100.0))
            gm = max(0.2, min(3.0, col.gamma))
            vf.append(f"eq=brightness={b:.3f}:contrast={ct:.3f}:saturation={sat:.3f}:gamma={gm:.3f}")

        if col.lut_path and os.path.exists(col.lut_path):
            esc = col.lut_path.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
            vf.append(f"lut3d=file='{esc}'")

        for fx in c.effects:
            if not fx.enabled:
                continue
            if fx.name == "Gaussian Blur":
                r = max(1, int(fx.params.get("radius", 11)) // 2)
                vf.append(f"gblur=sigma={r}")
            elif fx.name == "Sharpen":
                vf.append("unsharp=5:5:1.0:5:5:0.0")
            elif fx.name == "Black & White":
                vf.append("hue=s=0")
            elif fx.name == "Sepia Vintage":
                vf.append("colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131")
            elif fx.name == "Vignette":
                vf.append("vignette=PI/4")
            elif fx.name == "Invert Colors":
                vf.append("negate")
        return vf

    def _active_gpu_encoder(self) -> Optional[str]:
        if self.use_gpu and self.vcodec == "libx264":
            return detect_gpu_encoder()
        return None

    def _can_use_full_gpu_vaapi(self, clips: List[Clip], overlays: List[Clip]) -> bool:
        if overlays or self._active_gpu_encoder() != "h264_vaapi":
            return False
        for c in clips:
            if c.effects or c.color.lut_path or c.transform.flip_h or c.transform.flip_v:
                return False
            if abs(c.speed - 1.0) > 0.01 or abs(c.color.gamma - 1.0) > 0.01:
                return False
            if any(abs(x) > 0.1 for x in (c.color.brightness, c.color.contrast, c.color.saturation)):
                return False
        return True

    def _run_native_ffmpeg(
        self, clips: List[Clip], overlays: List[Clip], temp_audio: Optional[str], total_dur: float
    ) -> bool:
        gpu_enc = self._active_gpu_encoder()
        full_gpu = self._can_use_full_gpu_vaapi(clips, overlays)
        label = "Full GPU VAAPI (Low CPU)" if full_gpu else (f"GPU ({gpu_enc})" if gpu_enc else f"FFmpeg ({self.preset})")
        self.progress.emit(10, f"Fast exporting via {label}...")

        cmd = [resolve_bin("ffmpeg"), "-y", "-progress", "pipe:1", "-nostats", "-threads", "2"]
        filter_parts = []
        v_inputs = []
        temp_pngs: List[str] = []

        if full_gpu:
            cmd += ["-vaapi_device", "/dev/dri/renderD128"]
            for idx, c in enumerate(clips):
                cmd += [
                    "-hwaccel", "vaapi", "-hwaccel_output_format", "vaapi",
                    "-ss", f"{c.source_in:.3f}", "-t", f"{c.duration:.3f}", "-i", c.source_path,
                ]
                filter_parts.append(f"[{idx}:v]scale_vaapi=w={self.width}:h={self.height}[v{idx}]")
                v_inputs.append(f"[v{idx}]")
        else:
            for idx, c in enumerate(clips):
                cmd += ["-ss", f"{c.source_in:.3f}", "-t", f"{c.duration * c.speed:.3f}", "-i", c.source_path]
                vf_list = self._build_native_clip_vf(c)
                filter_parts.append(f"[{idx}:v]{','.join(vf_list)}[v{idx}]")
                v_inputs.append(f"[v{idx}]")

        if len(v_inputs) == 1:
            v_map = "[v0]"
        else:
            filter_parts.append(f"{''.join(v_inputs)}concat=n={len(v_inputs)}:v=1:a=0[vout]")
            v_map = "[vout]"

        next_idx = len(clips)
        if overlays:
            import cv2
            comp = FrameCompositor(for_export=True)
            for oi, oc in enumerate(overlays):
                bgra = comp._render_text_clip(oc, 0.0, self.width, self.height, 1.0)
                png_path = os.path.join(tempfile.gettempdir(), f"of_ov_{os.getpid()}_{oi}.png")
                cv2.imwrite(png_path, bgra)
                temp_pngs.append(png_path)
                cmd += ["-i", png_path]
                out_lbl = f"[vov{oi}]"
                filter_parts.append(
                    f"{v_map}[{next_idx}:v]overlay=0:0:enable='between(t,{oc.start_time:.3f},{oc.end_time:.3f})'{out_lbl}"
                )
                v_map = out_lbl
                next_idx += 1
            comp.release()

        if full_gpu:
            pass  # Already in VAAPI hardware surface
        elif gpu_enc == "h264_vaapi":
            filter_parts.append(f"{v_map}format=nv12,hwupload[vgpu]")
            v_map = "[vgpu]"
            cmd += ["-vaapi_device", "/dev/dri/renderD128"]
        else:
            filter_parts.append(f"{v_map}format=yuv420p[vfin]")
            v_map = "[vfin]"

        audio_idx = None
        if temp_audio and os.path.exists(temp_audio):
            audio_idx = next_idx
            cmd += ["-i", temp_audio]

        cmd += ["-filter_complex", ";".join(filter_parts), "-map", v_map]
        if audio_idx is not None:
            cmd += ["-map", f"{audio_idx}:a", "-c:a", self.acodec, "-b:a", "192k", "-shortest"]

        if gpu_enc == "h264_vaapi":
            cmd += ["-c:v", "h264_vaapi", "-qp", str(max(14, self.crf))]
        elif gpu_enc == "h264_nvenc":
            cmd += ["-c:v", "h264_nvenc", "-preset", "p1", "-cq", str(self.crf)]
        elif gpu_enc == "h264_amf":
            cmd += ["-c:v", "h264_amf", "-quality", "speed", "-qp_i", str(self.crf), "-qp_p", str(self.crf)]
        elif gpu_enc == "h264_qsv":
            cmd += ["-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", str(self.crf)]
        else:
            cmd += self._video_encode_args()
        cmd.append(self.out_path)

        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **popen_kwargs())
        total_us = max(1.0, total_dur * 1_000_000.0)
        try:
            for line in proc.stdout:
                if self._cancelled:
                    proc.kill()
                    self.failed.emit("Export cancelled.")
                    return True
                m = re.match(r"out_time_us=(\d+)", line.strip())
                if m:
                    pct = min(98, 10 + int(int(m.group(1)) * 88 / total_us))
                    self.progress.emit(pct, f"Encoding ({label})... {pct}%")
            ret = proc.wait()
            if ret != 0:
                return False
            self.progress.emit(100, "Export complete!")
            self.finished_ok.emit(self.out_path)
            return True
        except Exception:
            return False
        finally:
            for tp in temp_pngs:
                try:
                    os.remove(tp)
                except Exception:
                    pass

    def _video_encode_args(self) -> List[str]:
        args = ["-threads", "2", "-c:v", self.vcodec, "-pix_fmt", "yuv420p"]
        if self.vcodec in ("libx264", "libx265"):
            args += ["-preset", self.preset, "-crf", str(self.crf)]
        elif self.vcodec == "libvpx-vp9":
            args += ["-crf", str(self.crf), "-b:v", "0", "-deadline", "realtime", "-cpu-used", "4"]
        return args

    def run(self):
        total_dur = self._timeline_end()
        if total_dur <= 0.05:
            self.failed.emit("Timeline is empty. Add clips before exporting.")
            return

        audio_clips = self._collect_audio_clips()
        temp_audio = None

        try:
            if audio_clips and self.acodec:
                self.progress.emit(2, "Mixing audio tracks...")
                temp_audio = os.path.join(tempfile.gettempdir(), f"openfilmora_mix_{os.getpid()}.wav")
                if not self._mix_audio(audio_clips, total_dur, temp_audio):
                    temp_audio = None

            if self._cancelled:
                self.failed.emit("Export cancelled.")
                return

            if self.audio_only:
                if not temp_audio or not os.path.exists(temp_audio):
                    self.failed.emit("No audio clips found on timeline.")
                    return
                self.progress.emit(60, f"Encoding {os.path.basename(self.out_path)}...")
                cmd = [resolve_bin("ffmpeg"), "-y", "-i", temp_audio, "-c:a", self.acodec]
                if self.acodec == "libmp3lame":
                    cmd += ["-b:a", "320k"]
                cmd.append(self.out_path)
                res = subprocess.run(cmd, capture_output=True, text=True, **popen_kwargs())
                if res.returncode != 0:
                    self.failed.emit(f"Audio export failed: {res.stderr[-300:]}")
                    return
                self.progress.emit(100, "Done")
                self.finished_ok.emit(self.out_path)
                return

            # Tier 1: Native C FFmpeg + GPU Hardware Encoding (now including Title overlays!)
            fast_res = self._can_use_native_ffmpeg()
            if fast_res is not None:
                fast_clips, fast_overlays = fast_res
                if self._run_native_ffmpeg(fast_clips, fast_overlays, temp_audio, total_dur):
                    return

            # Tier 2: Single-Process Low-CPU Compositor + GPU VAAPI Encoding (never pegs 4-8 CPU cores)
            total_frames = max(1, int(total_dur * self.fps))
            gpu_enc = self._active_gpu_encoder()
            self._run_single_compositor(total_frames, gpu_enc, temp_audio)

        except Exception as e:
            self.failed.emit(str(e))
        finally:
            if temp_audio and os.path.exists(temp_audio):
                try:
                    os.remove(temp_audio)
                except Exception:
                    pass

    def _run_parallel_compositor(
        self, total_frames: int, n_workers: int, gpu_enc: Optional[str], temp_audio: Optional[str]
    ) -> bool:
        self.progress.emit(8, f"Parallel {n_workers}-core rendering...")
        proj_dict = self.project.to_dict()
        chunk_size = max(1, (total_frames + n_workers - 1) // n_workers)
        tasks = []
        chunk_files = []
        tmp_dir = tempfile.gettempdir()
        pid = os.getpid()

        for idx in range(n_workers):
            sf = idx * chunk_size
            ef = min(total_frames, (idx + 1) * chunk_size)
            if sf >= ef:
                break
            cpath = os.path.join(tmp_dir, f"of_part_{pid}_{idx}.mp4")
            chunk_files.append(cpath)
            tasks.append((
                proj_dict, sf, ef, self.width, self.height, self.fps,
                self.preset, self.crf, gpu_enc, cpath
            ))

        try:
            done_cnt = 0
            mp_ctx = multiprocessing.get_context("fork")
            with concurrent.futures.ProcessPoolExecutor(max_workers=len(tasks), mp_context=mp_ctx) as pool:
                futs = [pool.submit(_render_chunk_worker, t) for t in tasks]
                for fut in concurrent.futures.as_completed(futs):
                    if self._cancelled:
                        pool.shutdown(wait=False, cancel_futures=True)
                        self.failed.emit("Export cancelled.")
                        return True
                    fut.result()
                    done_cnt += 1
                    pct = 10 + int(done_cnt * 82 / len(tasks))
                    self.progress.emit(pct, f"Rendered {done_cnt}/{len(tasks)} parallel chunks...")

            concat_list = os.path.join(tmp_dir, f"of_concat_{pid}.txt")
            with open(concat_list, "w", encoding="utf-8") as f:
                for cf in chunk_files:
                    f.write(f"file '{cf}'\n")

            self.progress.emit(95, "Finalizing MP4...")
            cmd = ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", concat_list]
            if temp_audio and os.path.exists(temp_audio):
                cmd += ["-i", temp_audio, "-c:v", "copy", "-c:a", self.acodec, "-b:a", "192k", "-shortest"]
            else:
                cmd += ["-c:v", "copy"]
            cmd.append(self.out_path)
            res = subprocess.run(cmd, capture_output=True, text=True)
            try:
                os.remove(concat_list)
            except Exception:
                pass
            if res.returncode != 0:
                return False
            self.progress.emit(100, "Export complete!")
            self.finished_ok.emit(self.out_path)
            return True
        except Exception:
            return False
        finally:
            for cf in chunk_files:
                if os.path.exists(cf):
                    try:
                        os.remove(cf)
                    except Exception:
                        pass

    def _run_single_compositor(self, total_frames: int, gpu_enc: Optional[str], temp_audio: Optional[str]):
        cmd = [
            resolve_bin("ffmpeg"), "-y",
            "-f", "rawvideo", "-vcodec", "rawvideo", "-pix_fmt", "bgr24",
            "-s", f"{self.width}x{self.height}", "-r", f"{self.fps}", "-i", "pipe:0",
        ]
        if temp_audio and os.path.exists(temp_audio):
            cmd += ["-i", temp_audio, "-c:a", self.acodec, "-b:a", "192k", "-shortest"]

        if self.vcodec == "gif":
            cmd += ["-vf", "fps=15,scale=640:-1:flags=lanczos", self.out_path]
        elif gpu_enc == "h264_vaapi":
            cmd += ["-vaapi_device", "/dev/dri/renderD128", "-vf", "format=nv12,hwupload", "-c:v", "h264_vaapi", "-qp", str(max(14, self.crf)), self.out_path]
        elif gpu_enc == "h264_nvenc":
            cmd += ["-c:v", "h264_nvenc", "-preset", "p1", "-cq", str(self.crf), "-pix_fmt", "yuv420p", self.out_path]
        elif gpu_enc == "h264_amf":
            cmd += ["-c:v", "h264_amf", "-quality", "speed", "-pix_fmt", "yuv420p", self.out_path]
        elif gpu_enc == "h264_qsv":
            cmd += ["-c:v", "h264_qsv", "-preset", "veryfast", "-pix_fmt", "yuv420p", self.out_path]
        else:
            cmd += self._video_encode_args() + [self.out_path]

        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, **popen_kwargs())
        compositor = FrameCompositor(for_export=True)
        orig_w, orig_h = self.project.width, self.project.height
        self.project.width, self.project.height = self.width, self.height
        try:
            for i in range(total_frames):
                if self._cancelled:
                    proc.kill()
                    self.failed.emit("Export cancelled.")
                    return
                frame = compositor.render_frame(self.project, i / self.fps, preview_scale=1.0)
                proc.stdin.write(frame.tobytes())
                if i % 5 == 0 or i == total_frames - 1:
                    pct = 5 + int((i + 1) * 90 / total_frames)
                    self.progress.emit(pct, f"Rendering frame {i + 1}/{total_frames}...")
        finally:
            self.project.width, self.project.height = orig_w, orig_h
            compositor.release()

        proc.stdin.close()
        stderr_out = proc.stderr.read().decode("utf-8", errors="ignore")
        ret = proc.wait()
        if ret != 0:
            self.failed.emit(f"FFmpeg error:\n{stderr_out[-400:]}")
            return
        self.progress.emit(100, "Export complete!")
        self.finished_ok.emit(self.out_path)

    def _mix_audio(self, clips: List[Clip], total_dur: float, out_wav: str) -> bool:
        cmd = [resolve_bin("ffmpeg"), "-y"]
        filter_parts = []
        mix_inputs = []
        for idx, c in enumerate(clips):
            cmd += ["-i", c.source_path]
            chain = build_audio_filterchain(c)
            delay_ms = max(0, int(c.start_time * 1000))
            filter_parts.append(f"[{idx}:a]{chain},adelay={delay_ms}|{delay_ms}[a{idx}]")
            mix_inputs.append(f"[a{idx}]")

        if len(mix_inputs) == 1:
            filter_parts.append(f"{mix_inputs[0]}apad=whole_dur={total_dur:.3f}[aout]")
        else:
            joined = "".join(mix_inputs)
            filter_parts.append(
                f"{joined}amix=inputs={len(mix_inputs)}:duration=longest:normalize=0,apad=whole_dur={total_dur:.3f}[aout]"
            )

        cmd += [
            "-threads", "2", "-filter_complex", ";".join(filter_parts),
            "-map", "[aout]", "-t", f"{total_dur:.3f}",
            "-ar", str(self.project.sample_rate), "-ac", "2", out_wav
        ]
        res = subprocess.run(cmd, capture_output=True, **popen_kwargs())
        return res.returncode == 0
