<div align="center">

# OpenFilmora

**An open-source, GPU-accelerated Non-Linear Video Editor (NLE) built natively for Linux.**

*by **Prem Kumar** ([@Kali-Prem](https://github.com/Kali-Prem))*

<br/>

<img src="screenshot.png" alt="OpenFilmora Studio Preview" width="100%" />

</div>

**OpenFilmora** is a free, open-source desktop video editor built for **Linux and Windows**—designed as a fast, lightweight, watermark-free alternative to commercial video editors like Wondershare Filmora. Powered by a modern dark-studio **Qt 6 (PySide6)** interface and **FFmpeg / OpenCV**, OpenFilmora brings multi-track timeline editing, real-time compositing, `.CUBE` 3D LUT color grading, 14 local offline AI & computer-vision tools, and hardware-accelerated **VAAPI / NVENC** export to both Linux and Windows users with zero subscriptions or cloud lock-in.

---

## Key Features

### Multi-Track Timeline & Editing
- **Unlimited Universal Tracks**: Start with `Untitled 1–4` tracks and add unlimited tracks (`+ Add Track` or drag-and-drop below existing tracks). Double-click any track name to rename it; place Video, Audio, Images, Titles, or Adjustment Layers on any track.
- **Multi-Selection & Batch Operations**: Select multiple clips via marquee box drag, `Ctrl+Click`, `Shift+Click`, or `Ctrl+A` to move, copy/paste, mute, delete, or apply effects, transitions, LUTs, and Inspector edits in batch.
- **Smart Editing Tools**:
  - **Ripple Delete** enabled by default (automatically closes gaps when deleting clips).
  - **Magnetic Snapping**, edge trimming, **Split at Playhead** (`Ctrl+B`), **Detach Audio**, and timeline **Markers** (`M`).
  - **Quick Junction `+` Menu**: Hover between adjacent video clips to add transitions or effects in one click.
  - **Smart Audio Auto-Fit**: Long audio tracks automatically fit to the end of your video edit (with full `source_duration` preserved for trimming).
- **Full Undo / Redo (`Ctrl+Z` / `Ctrl+Y`)**: Covers timeline edits, AI tools, effects, transitions, LUTs, markers, and Inspector adjustments.

### Media Bin & Live Previews
- **Horizontal Wrapping Grid**: Newest imports appear at the top; supports `Ctrl+Click` / `Shift+Click` multi-file drag-and-drop directly onto the timeline, plus drag-and-drop from your Linux file manager.
- **Low-CPU Real-Time Preview**: Direct `QPainter` QImage rendering with buffered playback, non-blocking async scrubbing (`ScrubThread`), multi-track `ffplay` audio sync, interactive canvas drag-to-move / wheel-to-scale, and selectable preview quality (`540p HD`, `720p`, `1080p+`, `1/4 Fast`).
- **Animated Video Previews**: Hover over any Effect or Transition to see a live looping video preview.

### Effects, Color, Audio & Speed
- **13 Video Effects** + **Adjustment Layers**: Gaussian Blur, Mosaic/Pixelate, Vignette, Film Grain, Sharpen, Black & White, Sepia Vintage, Cool Cinema, Warm Sunset, Chromatic Aberration, Mirror Horizontal, Edge Glow, Invert Colors.
- **13 Transitions**: Cross Dissolve, Dip to Black/White, Wipes (Left/Right/Up/Down), Slides, Zoom In/Out, Glitch, Flash.
- **Color Grading & 3D LUTs**: Brightness, Contrast, Saturation, Exposure, Gamma, Temperature, Tint, plus standard `.CUBE` 3D LUT trilinear interpolation.
- **Chroma Key & Masks**: Green/custom-color screen removal with tolerance, edge feather, and spill suppression; Rectangle, Circle, Linear, and Vignette masks.
- **Titles & Keyframes**: Animated title templates (`fade_in`, `slide_up`, `slide_left`, `typewriter`, `zoom_in`) and keyframe interpolation (`linear`, `ease_in`, `ease_out`, `ease_in_out`).
- **Speed & Speed Ramping**: Uniform speed (`0.1x–10.0x`), reverse playback, and curved speed ramp presets (*Hero Moment*, *Bullet Time*, *Montage*, *Jumper*, *Flash In*, *Flash Out*).
- **Audio DSP**: Volume, Fade In/Out, Pitch Shift, AI Denoise, Compressor, and 10-Band Equalizer.

### 14 Local Open-Source AI Tools
1. **AI Scene Detection** — Automatically splits clips at detected scene cuts.
2. **AI Video Stabilization** — Optical-flow Lucas-Kanade motion stabilization.
3. **AI Auto Reframe** — Multi-frame face & edge-saliency subject centering.
4. **AI Auto Color & Exposure Enhance** — LAB-space CLAHE contrast & luminance boost.
5. **AI Portrait Background Blur (Bokeh)** — Face-aware soft foreground mask with background blur.
6. **AI Auto Face Privacy Blur / Mosaic** — Automatic face detection and pixelation.
7. **AI Video Denoise** — Bilateral edge-preserving noise reduction.
8. **AI Smart Green Screen / Chroma Key** — One-click green-screen removal.
9. **AI Motion Track** — Generates `pos_x`/`pos_y` tracking keyframes following the subject.
10. **AI Smart Highlight Detector** — Places Highlight markers at peak action moments.
11. **AI Beat Detection** — Detects rhythmic audio onsets and places Beat markers.
12. **AI Silence Detection** — Detects silent gaps and auto-splits/ripple-removes them.
13. **AI Loudness Normalize (-14 LUFS)** — Measures volume via FFmpeg and normalizes gain.
14. **AI Voice / Speech Clarity Enhance** — Applies vocal EQ curve, denoise, and compressor.

### Fast Hardware-Accelerated Export & Screen Recorder
- **Full GPU VAAPI Pipeline** (`-hwaccel vaapi`, `scale_vaapi`, `h264_vaapi`) and NVIDIA NVENC support for faster-than-real-time, low-CPU exports.
- **Formats**: MP4 (`H.264` / `HEVC`), WebM (`VP9`), MKV, Animated GIF, MP3 (`320k`), WAV (Lossless), with automatic unique timestamped filenames to prevent overwriting.
- **Built-in Linux Screen & Audio Recorder**: Captures X11 display + PulseAudio directly into the Media Bin and timeline.

---

## Project Structure

```text
openfilmora/
├── main.py                  # Application entry point
├── openfilmora.sh           # Linux launcher script
├── requirements.txt         # Python dependencies
├── core/
│   ├── models.py            # Project (.ofp), Track, Clip, Keyframe, Effect, Audio, Text models
│   ├── commands.py          # QUndoCommand implementations (timeline & batch state undo/redo)
│   └── presets.py           # Effects, Transitions, Title templates, Speed Ramps, Export presets
├── engine/
│   ├── media_probe.py       # ffprobe metadata, thumbnails, and 720p proxy generation
│   ├── compositor.py        # Multi-track frame compositor (LUTs, masks, chroma, effects, text)
│   ├── lut.py               # .CUBE 3D LUT parser & trilinear NumPy interpolator
│   ├── audio.py             # Async waveform extraction & FFmpeg audio DSP filtergraphs
│   ├── ai_tools.py          # OpenCV/FFmpeg/NumPy local AI & computer vision tools
│   ├── exporter.py          # GPU VAAPI + native FFmpeg + compositor export pipeline
│   └── recorder.py          # Linux X11 + PulseAudio screen recorder
└── ui/
    ├── theme.py             # Dark studio QSS stylesheet
    ├── main_window.py       # Main studio window, menus, shortcuts, AI & edit orchestration
    ├── media_panel.py       # Media Bin, Titles, Transitions, Effects, 3D LUTs, AI Tools
    ├── preview_player.py    # Buffered playback, async scrubbing, multi-track ffplay audio
    ├── inspector_panel.py   # Batch-capable Video, Color, Audio/EQ, Speed, Text, Keyframe inspector
    ├── timeline_widget.py   # Multi-track timeline with marquee select, junction '+', waveforms
    └── dialogs.py           # Export, Project Settings, and Screen Recorder dialogs
```

---

## Installation & Quick Start

### Windows (1-Click Direct Download)
Download the standalone Windows `.exe` directly (no Python installation required):

[![Download OpenFilmora for Windows](https://img.shields.io/badge/Download%20for%20Windows-OpenFilmora.exe-00D2B8?style=for-the-badge&logo=windows)](https://github.com/Kali-Prem/OpenFilmora/releases/latest/download/OpenFilmora.exe)

- **Direct Link**: [`OpenFilmora.exe` (Latest Release)](https://github.com/Kali-Prem/OpenFilmora/releases/latest/download/OpenFilmora.exe)
- **Or run from source on Windows**:
  ```bat
  pip install -r requirements.txt
  openfilmora.bat
  ```

### Linux (Debian / Ubuntu / Kali)
1. Ensure `ffmpeg`, `ffprobe`, and `ffplay` are installed:
   ```bash
   sudo apt update && sudo apt install -y ffmpeg python3 python3-pip
   ```
2. Install Python dependencies and run:
   ```bash
   pip install -r requirements.txt
   chmod +x openfilmora.sh
   ./openfilmora.sh
   ```

---

## Keyboard Shortcuts

| Shortcut | Action |
|---|---|
| `Space` | Play / Pause |
| `Left` / `Right` | Step Back / Forward 1 Frame |
| `J` / `K` / `L` | Shuttle Reverse / Pause / 2x Forward |
| `Ctrl+B` | Split Clip at Playhead |
| `Del` / `Shift+Del` | Ripple Delete / Force Ripple Delete |
| `Ctrl+A` | Select All Clips on Timeline |
| `Ctrl+C` / `Ctrl+V` | Copy / Paste Clip(s) at Playhead |
| `Ctrl+Z` / `Ctrl+Y` | Undo / Redo |
| `M` | Add Timeline Marker |
| `Ctrl+Wheel` (Timeline) | Zoom Timeline In / Out |
| `Ctrl+I` | Import Media |
| `Ctrl+E` | Export Video / Audio |
| `Ctrl+S` / `Ctrl+O` | Save / Open Project (`.ofp`) |

---

## Author & License

- **Author**: Prem Kumar ([GitHub: @Kali-Prem](https://github.com/Kali-Prem))
- **License**: Released under the **Apache License 2.0** (see [LICENSE](LICENSE) and [NOTICE](NOTICE)). Any redistribution or fork must preserve original attribution to **Prem Kumar (@Kali-Prem)** and mark any modified files.

---

<div align="center">

### If you find OpenFilmora useful, please consider giving this repository a star!

[![Star on GitHub](https://img.shields.io/badge/★%20Star%20This%20Repo-Kali--Prem%2FOpenFilmora-181717?style=for-the-badge&logo=github)](https://github.com/Kali-Prem)

*Made with passion for the Linux community by **Prem Kumar (@Kali-Prem)***

</div>
