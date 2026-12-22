"""
縮小表示で一段粗いピラミッドを読む (tsudo, 2026-12-18: 案 2 of 「画像の描画を
さらに速くする 調査と案」, `rasterSpeed.coarserLevel`).

GDAL (3.8, QGIS 3.34's) reads an overview only when it is less than 1.2 times
as coarse as a map pixel (GDALBandGetBestOverviewLevel2; GDAL 3.9 and later
have GDAL_OVERVIEW_OVERSAMPLING_THRESHOLD for it): zoomed out between two
levels (1/1.5, 1/3 …) it reads the finer one, up to 2.8 times the map's
pixels, and QGIS (or MIKAGE) colours them all. Measured on 2026-12-18 (12000²
16-bit image with MIKAGE's .ovr, 1700 × 1073 map, 速い描画): reading the next
coarser level when it is at most twice as coarse as a map pixel, then
enlarging it to the map's size, 1/1.2 92 → 32 ms, 1/1.5 74 → 38, 1/2.5 75 →
50, 1/3 56 → 36, 1/5 38 → 23; near a level (1/1.8, 1/3.5, 1/7) as before.

Here only the arithmetic: which level, how many pixels to read, and which of
them each map pixel shows (qgis_io/coarser_level.py does the reading).
"""
from __future__ import annotations

from typing import Iterable, Optional

import numpy as np

from .raster_speed import COARSER_LEVEL  # noqa: F401 (levels up to this many times as coarse as a map pixel; 1: GDAL's)

#: GDAL reads an overview by itself up to this many times as coarse as a map pixel.
GDAL_PICKS = 1.2
#: A map pixel of up to this many image pixels is 等倍: the image itself is read (the warp of an image in another CRS is
#: read on pixels up to 0.5 % finer than the map's, warp_draw.SAME_SCALE: level 2 made it twice as coarse; 2026-12-22).
SAME = 1.03


def level(levels: Iterable[float], dx: float, dy: float, limit: float) -> Optional[float]:
    """
    The pyramid level to read where a map pixel is `dx` × `dy` image pixels: the coarsest less than `limit` times as
    coarse as a map pixel (on its finer axis, as GDAL counts), when GDAL would not read it by itself; None for GDAL's
    own choice (not zoomed out, no such level, or the level GDAL reads anyway).
    """
    d = min(dx, dy)
    if limit <= 1 or d <= SAME:
        return None
    under = [f for f in levels if 1 < f < limit * d * (1 - 1e-9)]
    if not under:
        return None
    f = max(under)
    return f if f >= GDAL_PICKS * d else None


def sizes(width: int, height: int, dx: float, dy: float, f: float) -> tuple[int, int]:
    """The pixels to read for a `width` × `height` map so that GDAL reads level `f` (at most the map's on each axis)."""
    return (max(1, min(width, round(width * dx / f))), max(1, min(height, round(height * dy / f))))


def picks(n_out: int, n_in: int) -> np.ndarray:
    """For each of `n_out` map pixels along an axis, the one of `n_in` read pixels its centre falls in."""
    return (np.arange(n_out, dtype=np.int64) * 2 + 1) * n_in // (2 * n_out)


def enlarge(pixels: np.ndarray, read_width: int, rows: np.ndarray, columns: np.ndarray) -> np.ndarray:
    """The read pixels (`read_width` wide, flat or not) as the map's (len(rows) × len(columns)): each the one under its centre."""
    return pixels.reshape(-1, read_width)[rows][:, columns]
