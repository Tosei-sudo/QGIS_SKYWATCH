"""
縮小表示で一段粗いピラミッドを読む (core/coarser_level.py; tsudo, 2026-12-18,
`rasterSpeed.coarserLevel`, 2 by default, 1 for GDAL's own choice).

Where: in the renderers MIKAGE draws with (速い描画's and 拡大時の補間's
FastMultiBand / FastGray / ZoomMultiBand / ZoomGray, qgis_io/fast_draw.py, and
画像補正's EnhanceRenderer). Asked for an area zoomed out between two pyramid
levels, the renderer colours fewer pixels — as many as the coarser level has
there, so GDAL reads that level — and each map pixel shows the one under its
centre (nearest). Zoomed out by a level's own factor, 等倍 and zoomed in are
drawn as before.

The levels an image has are listed when QGIS copies the renderer for a
drawing (clone(), in QGIS's main thread, from the layer's own provider): the
drawing's copy of the provider opens its file at its first read only, and
asked for its levels before that GDAL logs a NULL dataset for each.

Not used where the person chose a resampling of their own for zoomed-out
reads (the layer's 「縮小時」 with QGIS's early resampling): GDAL reads those
smoothed, nearest-enlarged pixels would undo it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
from qgis.core import QgsRasterDataProvider, QgsRasterInterface, QgsRectangle

from ..core import coarser_level as math
from ..core.coarser_level import COARSER_LEVEL

#: Levels up to this many times as coarse as a map pixel are read; 1 or less: never (`rasterSpeed.coarserLevel`).
LIMIT = COARSER_LEVEL
#: The attribute a renderer keeps its image's levels in (set by `carry`).
ATTRIBUTE = "_mikage_levels"


def set_limit(value: float) -> bool:
    """Levels up to `value` times as coarse as a map pixel, as the settings file says; whether it changed."""
    global LIMIT
    value = max(1.0, float(value))
    changed = value != LIMIT
    LIMIT = value
    return changed


def on() -> bool:
    return LIMIT > 1


def shown() -> str:
    """The setting in a few words (the settings dialog, the log)."""
    return f"縮小時のピラミッド 画面の {LIMIT:g} 倍まで粗い段" if on() else "縮小時のピラミッド GDAL のまま"


def levels_of(provider) -> tuple:
    """The pyramid levels the provider's image has (2, 4, 8 …; none for one read with a resampling of its own)."""
    if provider is None:
        return ()
    try:
        if not provider.capabilities() & QgsRasterInterface.Capability.Size:
            return ()
        if (provider.isProviderResamplingEnabled()
                and provider.zoomedOutResamplingMethod() != QgsRasterDataProvider.ResamplingMethod.Nearest):
            return ()
        return tuple(float(p.getLevel()) for p in provider.buildPyramidList() if p.getExists())
    except (AttributeError, RuntimeError, TypeError):  # (not a raster data provider; one gone with its layer)
        return ()


def carry(source, copy):
    """`copy` (a renderer just cloned from `source`) with the image's levels: `source`'s own, else its provider's."""
    levels = getattr(source, ATTRIBUTE, None)
    if levels is None:
        levels = levels_of(source.input()) if on() else ()
    setattr(copy, ATTRIBUTE, levels)
    return copy


@dataclass(frozen=True)
class Shrink:
    """A drawing zoomed out between two levels: the pixels to colour (`width` × `height`) and which each map pixel shows."""
    width: int
    height: int
    rows: np.ndarray
    columns: np.ndarray

    def enlarge(self, argb: np.ndarray) -> np.ndarray:
        """The map's pixels (rows × columns) from the coloured ones."""
        return math.enlarge(argb, self.width, self.rows, self.columns)


def shrunk(renderer, extent: QgsRectangle, width: int, height: int) -> Optional[Shrink]:
    """
    How to draw `extent` (width × height map pixels) from a coarser level; None to draw it as before: not zoomed out
    between two levels, the setting at 1, or levels not known (a renderer QGIS did not copy for a drawing).
    """
    levels = getattr(renderer, ATTRIBUTE, None)
    if not levels or not on() or width <= 0 or height <= 0 or extent is None or extent.isEmpty():
        return None
    provider = renderer.input()
    if provider is None:
        return None
    try:
        nx, ny = provider.xSize(), provider.ySize()
        whole = provider.extent()
    except RuntimeError:  # the provider is gone with its layer
        return None
    if nx <= 0 or ny <= 0 or whole.isEmpty():
        return None
    dx = extent.width() / width / (whole.width() / nx)
    dy = extent.height() / height / (whole.height() / ny)
    f = math.level(levels, dx, dy, LIMIT)
    if f is None:
        return None
    w, h = math.sizes(width, height, dx, dy, f)
    if w >= width and h >= height:
        return None
    return Shrink(w, h, math.picks(height, h), math.picks(width, w))
