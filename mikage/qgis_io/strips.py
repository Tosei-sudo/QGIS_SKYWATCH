"""
ピラミッドのない大きな画像を横長の帯に分けて描く (tsudo, 2026-12-22: 「最近終了させようとすると、応答なしになって
強制終了させるしかなくなる」).

QGIS cannot stop a read of an image once it has begun: the cancellation of GDAL's RasterIO is switched off in its
source (QgsGdalProviderBase::gdalRasterIO, `if ( false && feedback )`), and its renderers read every band before they
look whether the drawing was called off. The map asks for the whole screen at once, so an image without a pyramid is
read at its full size, all bands, whatever happens meanwhile. As the map is panned and zoomed the drawings called off
go on reading behind it, and as QGIS closes it waits for all of them, without a limit, its window standing still
(QgsMapCanvas::cancelJobs, then QgsApplication::exitQgis). Measured on 2026-12-22 (QGIS 3.34.4, two of four
12000² × 3 bands images placed by GCPs, 4 cores, closed as the map was drawn): about 50 s until QGIS had gone, about 1 s drawn so.

Here MIKAGE's projector (warp_draw.WarpProjector, the last of the layer's pipe) asks for such a drawing in strips of
rows, each reading about AT_ONCE image pixels a band, and stops between two once the drawing is called off. The strips
are what QGIS itself does with a map larger than 2000 pixels (QgsRasterIterator's tiles): the renderer, the filters and
the resampling are asked the same way. An image with a pyramid, or zoomed in, reads less than AT_ONCE: drawn at once as
before. The statistics 画像補正 takes for DRA and the 16-bit stretch are read the same way (enhance_renderer._coarse).
"""
from __future__ import annotations

import math

import numpy as np
from qgis.core import Qgis, QgsRasterDataProvider

from ..core.surround import pixels_read
from . import coarser_level, raster_block

#: The image pixels a band one strip reads (0.1–0.3 s from a disk): a drawing that reads fewer is not cut.
AT_ONCE = 8_000_000
#: The fewest rows of a strip (each costs a pass through the renderer and the filters, about 1 ms).
FEWEST_ROWS = 8


def levels_of(provider) -> tuple:
    """The pyramid levels of a large image (asked for as QGIS copies the layer's pipe, in its main thread)."""
    if not isinstance(provider, QgsRasterDataProvider) or provider.xSize() * provider.ySize() <= AT_ONCE:
        return ()
    return coarser_level.levels_of(provider)


def rows_at_once(provider, area, width: int, height: int, levels=()) -> int:
    """
    How many of the `height` rows to draw at once: `area` is what is drawn (width × height map pixels) in the image's
    own CRS, None when it cannot be told (then all).
    """
    if area is None or width <= 0 or height <= FEWEST_ROWS or not isinstance(provider, QgsRasterDataProvider):
        return height
    whole = provider.extent()
    size = float(provider.xSize()) * provider.ySize()
    if size <= AT_ONCE or whole.isEmpty() or area.isEmpty():
        return height
    seen = area.intersect(whole)
    if seen.isEmpty():
        return height
    pixels = size * (seen.width() * seen.height()) / (whole.width() * whole.height())
    drawn = width * height * (seen.width() * seen.height()) / (area.width() * area.height())
    strips = math.ceil(pixels_read(pixels, drawn, levels) / AT_ONCE)
    return height if strips <= 1 else max(FEWEST_ROWS, math.ceil(height / strips))


def cut(extent, height: int, rows: int):
    """`extent` (of `height` rows) in strips of `rows`, the top one first: (its first row, how many, its extent)."""
    step = extent.height() / height
    for y in range(0, height, rows):
        n = min(rows, height - y)
        part = type(extent)(extent)
        part.setYMaximum(extent.yMaximum() - y * step)
        if y + n < height:
            part.setYMinimum(extent.yMaximum() - (y + n) * step)
        yield y, n, part


def called_off(feedback) -> bool:
    return feedback is not None and feedback.isCanceled()


def drawn(block, extent, width: int, height: int, rows: int, feedback):
    """
    `extent` drawn by `block(extent, width, rows)` strip by strip, the first at the top; None when a strip is not of
    colours (the caller then draws it at once). Called off: what there is by then (QGIS throws it away).
    """
    out = np.zeros((height, width), dtype=np.uint32)
    for y, n, part in cut(extent, height, rows):
        if called_off(feedback):
            break
        made = block(part, width, n)
        if made is None or made.isEmpty():
            continue  # (off the image: transparent)
        if made.dataType() != Qgis.DataType.ARGB32_Premultiplied or made.width() != width or made.height() != n:
            return None
        out[y:y + n] = np.frombuffer(bytes(made.data()), dtype=np.uint32, count=width * n).reshape(n, width)
    whole = raster_block.new_block(width, height)
    whole.setData(out.tobytes())
    return whole
