"""Built-in presets for Speed Ramping, Transitions, Effects, Titles, and Export."""
from typing import Dict, List, Any
from core.models import SpeedPoint

# Modeled directly after Filmora's configs/Speed/*.conf CurvedSpeed presets
SPEED_RAMP_PRESETS: Dict[str, List[SpeedPoint]] = {
    "None (Uniform)": [],
    "Hero Moment": [
        SpeedPoint(0, 1.0), SpeedPoint(5, 1.0), SpeedPoint(35, 5.5),
        SpeedPoint(45, 0.5), SpeedPoint(55, 0.5), SpeedPoint(65, 5.5),
        SpeedPoint(95, 1.0), SpeedPoint(100, 1.0),
    ],
    "Bullet Time": [
        SpeedPoint(0, 5.0), SpeedPoint(20, 5.0), SpeedPoint(35, 0.4),
        SpeedPoint(65, 0.4), SpeedPoint(80, 5.0), SpeedPoint(100, 5.0),
    ],
    "Montage": [
        SpeedPoint(0, 1.0), SpeedPoint(15, 4.0), SpeedPoint(35, 0.7),
        SpeedPoint(65, 4.5), SpeedPoint(85, 0.8), SpeedPoint(100, 1.0),
    ],
    "Jumper": [
        SpeedPoint(0, 0.8), SpeedPoint(25, 4.0), SpeedPoint(50, 0.4),
        SpeedPoint(75, 4.0), SpeedPoint(100, 0.8),
    ],
    "Flash In": [
        SpeedPoint(0, 6.0), SpeedPoint(30, 1.0), SpeedPoint(100, 1.0),
    ],
    "Flash Out": [
        SpeedPoint(0, 1.0), SpeedPoint(70, 1.0), SpeedPoint(100, 6.0),
    ],
}

TRANSITIONS_CATALOG: List[Dict[str, Any]] = [
    {"name": "Cross Dissolve", "category": "Basic", "desc": "Smooth opacity crossfade"},
    {"name": "Dip to Black", "category": "Basic", "desc": "Fade through black"},
    {"name": "Dip to White", "category": "Basic", "desc": "Fade through white"},
    {"name": "Wipe Left", "category": "Wipe", "desc": "Horizontal wipe from right to left"},
    {"name": "Wipe Right", "category": "Wipe", "desc": "Horizontal wipe from left to right"},
    {"name": "Wipe Up", "category": "Wipe", "desc": "Vertical wipe upward"},
    {"name": "Wipe Down", "category": "Wipe", "desc": "Vertical wipe downward"},
    {"name": "Slide Left", "category": "Slide", "desc": "Slide incoming frame from right"},
    {"name": "Slide Right", "category": "Slide", "desc": "Slide incoming frame from left"},
    {"name": "Zoom In", "category": "Zoom", "desc": "Dynamic zoom-in transition"},
    {"name": "Zoom Out", "category": "Zoom", "desc": "Dynamic zoom-out transition"},
    {"name": "Glitch", "category": "Stylized", "desc": "Digital RGB split glitch"},
    {"name": "Flash", "category": "Stylized", "desc": "Bright camera flash burst"},
]

EFFECTS_CATALOG: List[Dict[str, Any]] = [
    {"name": "Gaussian Blur", "category": "Blur", "params": {"radius": 11}},
    {"name": "Mosaic / Pixelate", "category": "Blur", "params": {"block_size": 16}},
    {"name": "Vignette", "category": "Cinematic", "params": {"strength": 0.6}},
    {"name": "Film Grain", "category": "Cinematic", "params": {"amount": 20}},
    {"name": "Sharpen", "category": "Enhance", "params": {"amount": 1.2}},
    {"name": "Black & White", "category": "Color", "params": {}},
    {"name": "Sepia Vintage", "category": "Color", "params": {}},
    {"name": "Cool Cinema", "category": "Color", "params": {}},
    {"name": "Warm Sunset", "category": "Color", "params": {}},
    {"name": "Chromatic Aberration", "category": "Glitch", "params": {"shift": 8}},
    {"name": "Mirror Horizontal", "category": "Distort", "params": {}},
    {"name": "Edge Glow", "category": "Stylized", "params": {"intensity": 0.8}},
    {"name": "Invert Colors", "category": "Color", "params": {}},
]

TITLE_TEMPLATES: List[Dict[str, Any]] = [
    {
        "name": "Cinematic Opener",
        "text": "YOUR TITLE HERE",
        "font_size": 84,
        "color": "#FFFFFF",
        "animation": "fade_in",
        "align": "center",
    },
    {
        "name": "Lower Third Clean",
        "text": "Speaker Name\nRole / Channel",
        "font_size": 44,
        "color": "#00E5FF",
        "bg_color": "#000000AA",
        "animation": "slide_left",
        "align": "left",
    },
    {
        "name": "YouTube Subscribe",
        "text": "LIKE & SUBSCRIBE",
        "font_size": 56,
        "color": "#FF3B30",
        "animation": "zoom_in",
        "align": "center",
    },
    {
        "name": "Subtitle Caption",
        "text": "Subtitle text goes here...",
        "font_size": 40,
        "color": "#FFE600",
        "outline_width": 4,
        "animation": "none",
        "align": "center",
    },
    {
        "name": "End Credits",
        "text": "Thanks for Watching!\nCreated with OpenFilmora",
        "font_size": 52,
        "color": "#FFFFFF",
        "animation": "slide_up",
        "align": "center",
    },
]

ASPECT_RATIOS: Dict[str, tuple[int, int]] = {
    "16:9 Widescreen (1920x1080)": (1920, 1080),
    "16:9 4K UHD (3840x2160)": (3840, 2160),
    "9:16 Portrait / Shorts (1080x1920)": (1080, 1920),
    "1:1 Instagram Square (1080x1080)": (1080, 1080),
    "4:5 Social Post (1080x1350)": (1080, 1350),
    "21:9 Cinema (2560x1080)": (2560, 1080),
}

EXPORT_PRESETS: Dict[str, Dict[str, Any]] = {
    "MP4 (H.264 High Quality)": {"ext": "mp4", "vcodec": "libx264", "acodec": "aac", "crf": 18},
    "MP4 (HEVC / H.265)": {"ext": "mp4", "vcodec": "libx265", "acodec": "aac", "crf": 22},
    "WebM (VP9)": {"ext": "webm", "vcodec": "libvpx-vp9", "acodec": "libopus", "crf": 26},
    "MKV (H.264)": {"ext": "mkv", "vcodec": "libx264", "acodec": "aac", "crf": 18},
    "Animated GIF": {"ext": "gif", "vcodec": "gif", "acodec": "", "crf": 0},
    "Audio Only (MP3 320k)": {"ext": "mp3", "vcodec": "", "acodec": "libmp3lame", "crf": 0},
    "Audio Only (WAV Lossless)": {"ext": "wav", "vcodec": "", "acodec": "pcm_s16le", "crf": 0},
}
