"""Standard .CUBE 3D LUT parser and vectorized trilinear interpolator."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Optional, Tuple
import numpy as np


class CubeLUT:
    def __init__(self, size: int, table: np.ndarray, domain_min: np.ndarray, domain_max: np.ndarray):
        self.size = size
        self.table = table  # shape (N, N, N, 3) float32 in [0, 1]
        self.domain_min = domain_min
        self.domain_max = domain_max

    @classmethod
    def from_file(cls, path: str) -> "CubeLUT":
        size = 0
        domain_min = np.array([0.0, 0.0, 0.0], dtype=np.float32)
        domain_max = np.array([1.0, 1.0, 1.0], dtype=np.float32)
        rows = []

        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or line.startswith("TITLE"):
                    continue
                if line.startswith("LUT_3D_SIZE"):
                    size = int(line.split()[1])
                    continue
                if line.startswith("DOMAIN_MIN"):
                    domain_min = np.array([float(x) for x in line.split()[1:4]], dtype=np.float32)
                    continue
                if line.startswith("DOMAIN_MAX"):
                    domain_max = np.array([float(x) for x in line.split()[1:4]], dtype=np.float32)
                    continue
                parts = line.split()
                if len(parts) == 3:
                    try:
                        rows.append([float(parts[0]), float(parts[1]), float(parts[2])])
                    except ValueError:
                        continue

        if size <= 1 or len(rows) != size ** 3:
            raise ValueError(f"Invalid .CUBE 3D LUT file: {path}")

        arr = np.array(rows, dtype=np.float32)
        # .CUBE order: R varies fastest, then G, then B -> reshape (B, G, R, 3)
        table = arr.reshape((size, size, size, 3))
        return cls(size=size, table=table, domain_min=domain_min, domain_max=domain_max)

    def apply_bgr(self, bgr_uint8: np.ndarray, intensity: float = 1.0) -> np.ndarray:
        """Apply 3D LUT to an OpenCV BGR uint8 image using trilinear interpolation."""
        if intensity <= 0.0:
            return bgr_uint8

        rgb = bgr_uint8[:, :, ::-1].astype(np.float32) / 255.0
        span = np.maximum(self.domain_max - self.domain_min, 1e-6)
        norm = np.clip((rgb - self.domain_min) / span, 0.0, 1.0)

        max_idx = self.size - 1
        coords = norm * max_idx
        r = coords[:, :, 0]
        g = coords[:, :, 1]
        b = coords[:, :, 2]

        r0 = np.floor(r).astype(np.int32)
        g0 = np.floor(g).astype(np.int32)
        b0 = np.floor(b).astype(np.int32)

        r1 = np.minimum(r0 + 1, max_idx)
        g1 = np.minimum(g0 + 1, max_idx)
        b1 = np.minimum(b0 + 1, max_idx)

        dr = (r - r0)[..., None]
        dg = (g - g0)[..., None]
        db = (b - b0)[..., None]

        # table indexed as [b, g, r]
        c000 = self.table[b0, g0, r0]
        c001 = self.table[b0, g0, r1]
        c010 = self.table[b0, g1, r0]
        c011 = self.table[b0, g1, r1]
        c100 = self.table[b1, g0, r0]
        c101 = self.table[b1, g0, r1]
        c110 = self.table[b1, g1, r0]
        c111 = self.table[b1, g1, r1]

        c00 = c000 * (1 - dr) + c001 * dr
        c01 = c010 * (1 - dr) + c011 * dr
        c10 = c100 * (1 - dr) + c101 * dr
        c11 = c110 * (1 - dr) + c111 * dr

        c0 = c00 * (1 - dg) + c01 * dg
        c1 = c10 * (1 - dg) + c11 * dg

        out_rgb = np.clip(c0 * (1 - db) + c1 * db, 0.0, 1.0)
        if intensity < 1.0:
            out_rgb = rgb * (1.0 - intensity) + out_rgb * intensity

        out_bgr = (out_rgb[:, :, ::-1] * 255.0).astype(np.uint8)
        return out_bgr


@lru_cache(maxsize=16)
def load_lut_cached(path: str) -> Optional[CubeLUT]:
    if not path or not Path(path).exists():
        return None
    try:
        return CubeLUT.from_file(path)
    except Exception:
        return None
