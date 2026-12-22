"""
縮小・拡大した画像をなめらかに描く (tsudo, 2026-12-22: 案 A of 「画像の描画をさらに軽く速く見やすくする（再検証）」,
`rasterSpeed.smooth`): the arithmetic of qgis_io/smooth_read.py, one axis at a time.

QGIS shows, for each map pixel, the one image pixel under its centre: zoomed out between two pyramid levels, thin lines
break and edges are jagged. Here the pixels of the pyramid level that fits are read once as they are, and each map pixel
is made of all those it covers (GDAL's cubic, wider as the map is zoomed out). Drawn at a level's own scale (等倍,
1/2, 1/4 …) every map pixel is one pixel of the level, shown as it is: nothing is mixed there.

How near the ideal picture (every pixel of the image averaged) on a 30 cm optical image, PSNR on 2026-12-22: 1/1.2
31.0 → 49.5 dB, 1/1.5 31.7 → 51.0, 1/3 31.6 → 42.9, ×1.25 34.3 → 48.2.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable, Optional

import numpy as np

#: A level up to this many times as coarse as a map pixel is read (GDAL's own rule too: hardly any detail is lost) …
FITS = 1.2
#: … and up to this many times where the finer one would take more than AT_ONCE pixels a band (a 4K map): still nearer
#: the ideal picture than one image pixel a map pixel (1/1.5: 36.8 dB for 31.7), and read in a third of the time.
FITS_LARGE = 1.55
AT_ONCE = 8_000_000
#: The same for an image GDAL warps as it is read (in another CRS than the map's).
AT_ONCE_WARPED = 4_500_000
#: A map pixel covering more than this many of the best level's pixels each way (no pyramid, or a level missing) is not
#: drawn so: reading them all would take long.
MOST = 3.5
#: The image's pixels are shown as they are where the map's drift from them by less than this over the whole drawing.
DRIFT = 0.5


def level(factors: Iterable[float], d: float, pixels: float, at_once: float = AT_ONCE) -> Optional[int]:
    """
    Which of an image's levels to read (`factors`: how many times as coarse as the image each is, the image itself
    first, 1.0) where a map pixel is `d` image pixels (on its finer axis) and the map `pixels`: its position, None when
    even the best one has more than MOST pixels to a map pixel. `at_once`: the pixels a band read without a thought.
    """
    order = sorted(enumerate(factors), key=lambda k: k[1])
    best = order[0]
    for k in order[1:]:
        # (What the level before takes, a band.)
        fits = FITS if pixels * (d / best[1]) ** 2 <= at_once else FITS_LARGE
        if k[1] <= fits * d * (1 + 1e-9):
            best = k
    return best[0] if d <= MOST * best[1] else None


@dataclass(frozen=True)
class Axis:
    """
    One axis of a drawing on a level's pixels: the map's pixels `first`..`last` (last excluded) are on the image, made
    from the level's pixels `low`..`high` (excluded); map pixel k covers `start + (k - first) * step` and `step` more,
    in the level's pixels.
    """
    first: int
    last: int
    low: int
    high: int
    start: float
    step: float
    #: Whether each map pixel is one of the level's (`low` the first map pixel's).
    same: bool

    @property
    def count(self) -> int:
        return self.last - self.first

    def picks(self) -> np.ndarray:
        """For each map pixel on the image, the level's pixel under its centre (counted from `low`)."""
        if self.same:
            return np.arange(self.count)
        at = np.floor(self.start + (np.arange(self.count) + 0.5) * self.step).astype(np.int64)
        return np.clip(at, self.low, self.high - 1) - self.low


def axis(start: float, step: float, count: int, size: int, same: bool) -> Optional[Axis]:
    """
    `count` map pixels of `step` level pixels each from `start` (the first one's edge, in the level's pixels), on a level
    of `size` pixels; `same`: shown as they are; None when none is on the image.
    """
    first = max(0, math.ceil(-start / step - 0.5 - 1e-6))
    last = min(count, math.floor((size - start) / step - 0.5 + 1e-6) + 1)
    if last <= first:
        return None
    if same:
        low = min(max(0, math.floor(start + (first + 0.5) * step + 1e-6)), size - 1)
        last = min(last, first + size - low)
        return Axis(first, last, low, low + last - first, float(low), 1.0, True)
    begin = start + first * step
    margin = math.ceil(2 * max(1.0, step)) + 1  # (what the cubic takes on each side)
    low = max(0, math.floor(begin) - margin)
    high = min(size, math.ceil(begin + (last - first) * step) + margin)
    return Axis(first, last, low, high, begin, step, False)


def same_scale(step_x: float, step_y: float, width: int, height: int) -> bool:
    """Whether a map of width × height pixels shows the level's pixels one to one."""
    return abs(step_x - 1) * width < DRIFT and abs(step_y - 1) * height < DRIFT


def inside(a: Axis) -> tuple:
    """The map pixels (counted from a.first) wholly on the image: the first, the last (excluded); the others, at most one
    at each end, reach over the image's edge and show the pixel under their centre."""
    begin = max(0, math.ceil(-a.start / a.step - 1e-6)) if a.low == 0 else 0
    end = min(a.count, math.floor((a.high - a.start) / a.step + 1e-6))
    return begin, max(begin, end)


def box(a: Axis, begin: int, end: int) -> tuple:
    """(where in the pixels read, how many of them) map pixels `begin`..`end` (counted from a.first, inside) are made from."""
    n = a.high - a.low
    at = max(0.0, a.start - a.low + begin * a.step)
    wide = min((end - begin) * a.step, n - at)
    if math.floor(at + 0.5) + math.floor(wide + 0.5) > n:
        at -= 1e-6  # (GDAL checks the two rounded: a half and a half at the end would reach a pixel past it)
    return at, wide


def cuts(rows: int, columns: int, parts: int, fewest: int = 60_000) -> list:
    """The rows cut for `parts` threads (each at least `fewest` pixels): their edges."""
    n = max(1, min(parts, rows * columns // fewest))
    return [round(i * rows / n) for i in range(n + 1)]
