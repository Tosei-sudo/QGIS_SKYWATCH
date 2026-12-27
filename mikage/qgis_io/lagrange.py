"""
拡大時の補間（Lagrange 4 点・6 点／最近傍）: where the map draws an image
zoomed in, its pixels are interpolated (core/lagrange.py) instead of shown as
blocks. tsudo, 2026-12-15, chose 4 点 and 6 点 to pick from; a person's
choice in 「地図の描画速度」, kept in the profile.

Where: in the renderer that colours the image (MIKAGE's: 画像補正's
EnhanceRenderer, and QGIS's multiband colour / single band gray renderers
wrapped as in 速い描画, qgis_io/fast_draw.py). Asked for an area at a map
pixel smaller than the image's, it colours the image's own pixels around
that area — a window on the image's pixel grid, so each is read whole and
in its place — and interpolates them onto the map's pixels from where their
centres are on the image. QGIS's own zoomed-in resampling (its resample
filter's bilinear and cubic) interpolates a block read at about the image's
size over the area asked, not on the image's grid: the image came out up to
half an image pixel off (5 screen pixels at ×10), moving as the map moved.

When: only zoomed in at least THRESHOLD (an image pixel at least that many
map pixels; the settings file's `rasterSpeed.zoomInFrom`, 1.5 by default:
tsudo, 2026-12-15, 「閾値はコンフィグで変えられる？ デフォは1.5でいいかな」);
zoomed out and less zoomed in the image is drawn as before (nearest, from
its overviews). Measured on 2026-12-15 (scripts/lagrange_bench.py, 1700 ×
1073 map, 8000² image, 4 cores): from ×4 on it is as fast or faster in
every way of drawing (QGIS's colouring of a 16-bit image: 67 → 25 ms, as it
colours only the image's pixels); from ×1.5 to ×3 the interpolation (12–20
ms in NumPy) costs more than colouring the map's pixels where that is light
(8-bit images, 速い描画, 画像補正: 5–15 ms more). tsudo chose ×1.5 with
those numbers.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Optional

import numpy as np
from qgis.core import QgsRasterInterface, QgsRectangle

from ..core import lagrange as math
from ..core.lagrange import LAGRANGE4, LAGRANGE6, METHODS, NEAREST, TAPS
from ..core.raster_speed import ZOOM_IN_FROM
from . import qsettings

KEY = "rasterSpeed/zoomIn"
DEFAULT = LAGRANGE4
#: Interpolated from an image pixel of this many map pixels on (both ways): `rasterSpeed.zoomInFrom` (set_threshold).
THRESHOLD = ZOOM_IN_FROM
LABELS = {
    NEAREST: "最近傍（画素のまま）",
    LAGRANGE4: "Lagrange 4 点（3 次）",
    LAGRANGE6: "Lagrange 6 点（5 次）",
}

_method: Optional[str] = None
_lock = threading.Lock()


def method() -> str:
    """The person's choice (read once from the profile; renderers ask at each drawing)."""
    global _method
    if _method is None:
        with _lock:
            chosen = qsettings.pref(KEY, DEFAULT)
            _method = chosen if chosen in METHODS else DEFAULT
    return _method


def set_method(value: str) -> None:
    global _method
    if value not in METHODS:
        raise ValueError(f"unknown interpolation: {value}")
    qsettings.set_pref(KEY, value)
    with _lock:
        _method = value


def forget() -> None:
    """Read the choice from the profile again (tests, another profile)."""
    global _method
    with _lock:
        _method = None


def set_threshold(value: float) -> bool:
    """Interpolate from `value` (≥ 1) on, as the settings file says; whether it changed."""
    global THRESHOLD
    value = max(1.0, float(value))
    changed = value != THRESHOLD
    THRESHOLD = value
    return changed


def shown() -> str:
    """The choice in a few words (the settings dialog, the log)."""
    chosen = method()
    return "拡大時の補間 " + LABELS[chosen] + ("" if chosen == NEAREST else f"（{THRESHOLD:g} 倍から）")


def taps(chosen: Optional[str] = None) -> int:
    """The image pixels a map pixel takes along each axis; 0 for nearest."""
    return TAPS.get(chosen or method(), 0)


@dataclass(frozen=True)
class Zoom:
    """A drawing zoomed in: the image's pixels to colour (`extent`, `width` × `height`) and how they make the map's."""
    extent: QgsRectangle
    width: int
    height: int
    x: math.Axis
    y: math.Axis

    def resample(self, argb: np.ndarray) -> np.ndarray:
        """The map's pixels (premultiplied ARGB32, rows × columns) from the image's coloured ones (the same)."""
        return math.resample(argb, self.x, self.y)  # (in one go: threads were no faster, the memory is the limit)


def zoomed(provider, extent: QgsRectangle, width: int, height: int, chosen: Optional[str] = None) -> Optional[Zoom]:
    """
    How to draw `extent` (width × height map pixels) of the provider's image interpolated; None to draw it as before:
    nearest chosen, not zoomed in THRESHOLD, an image without a pixel grid (a web map service), or none of it in the area.
    """
    n = taps(chosen)
    if not n:
        return None
    larger = enlargement(provider, extent, width, height)
    if larger is None or min(larger) < THRESHOLD * (1 - 1e-9):  # (×4 is ×4 though not exactly)
        return None
    return on_pixels(provider, extent, width, height, n)


def enlargement(provider, extent: QgsRectangle, width: int, height: int) -> Optional[tuple]:
    """How many map pixels a pixel of the image takes, across and down; None for an image without a pixel grid."""
    if provider is None or width <= 0 or height <= 0 or extent is None or extent.isEmpty():
        return None
    try:
        if not provider.capabilities() & QgsRasterInterface.Capability.Size:
            return None
        nx, ny = provider.xSize(), provider.ySize()
        whole = provider.extent()
    except RuntimeError:  # the provider is gone with its layer
        return None
    if nx <= 0 or ny <= 0 or whole.isEmpty():
        return None
    return whole.width() / nx / (extent.width() / width), whole.height() / ny / (extent.height() / height)


def on_pixels(provider, extent: QgsRectangle, width: int, height: int, n: int, finer: int = 1) -> Optional[Zoom]:
    """
    `extent` (width × height map pixels) interpolated from `n` pixels an axis of the provider's image (`enlargement` is
    not None); None when none of it is there. `finer`: of a picture with that many pixels a side for each of the image's
    (クリーニング's, qgis_io/cleaning.py).
    """
    nx, ny, whole = provider.xSize() * finer, provider.ySize() * finer, provider.extent()
    rx, ry = whole.width() / nx, whole.height() / ny
    dx, dy = extent.width() / width, extent.height() / height
    # Map pixel centres in the image's pixel numbering (pixel k's centre at k; rows from the top).
    x = math.axis((extent.xMinimum() + 0.5 * dx - whole.xMinimum()) / rx - 0.5, dx / rx, width, nx, n)
    y = math.axis((whole.yMaximum() - extent.yMaximum() + 0.5 * dy) / ry - 0.5, dy / ry, height, ny, n)
    if x is None or y is None:
        return None
    area = QgsRectangle(whole.xMinimum() + x.first * rx, whole.yMaximum() - (y.last + 1) * ry,
                        whole.xMinimum() + (x.last + 1) * rx, whole.yMaximum() - y.first * ry)
    return Zoom(area, x.count, y.count, x, y)
