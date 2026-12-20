"""
The blocks of pixels MIKAGE's raster pieces give QGIS (速い描画 fast_draw, 画像補正 enhance_renderer, and through
them 座標系の置き直し warp_draw): made by QGIS's C++, never by Python (2026-12-21, 「応答なしになってそのまま落ちる」
after #553 and #555).

A QgsRasterBlock made in Python (`QgsRasterBlock(...)`) is one of sip's "derived" objects: given to QGIS as a Python
block()'s answer, sip keeps its Python wrapper alive as long as C++ holds the block. When that same block comes back
to Python through another C++ block() — QGIS's filters pass a block on unchanged (brightness and contrast, hue and
saturation, resampling, the projector in the layer's own CRS), and warp_draw's projector is Python over them — sip
takes it for a new object at an address it still has a wrapper for, marks that wrapper as stale and lets it go; the
block's own destructor later still tells that freed wrapper. Freed memory is written to: in the drawing threads,
objects of any kind then read as deleted ("invalid result from FastMultiBand.block()", a QgsRectangle, a
QgsRasterBlockFeedback), and QGIS crashes, or hangs on Python's error dialog opened from a drawing thread
(tests/test_qgis_raster_block.py). A block made by C++ has no wrapper kept: its wrapper goes as the block() that made
it returns, and the block can come back to Python any number of times.
"""
from __future__ import annotations

from qgis.core import Qgis, QgsMultiBandColorRenderer, QgsRasterBlock, QgsRectangle

#: A renderer without input: QGIS's own block() of it is a new, empty block made by C++ (and reads nothing).
_MAKER = QgsMultiBandColorRenderer(None, 1, 2, 3)
_NOWHERE = QgsRectangle()


def new_block(width: int, height: int, data_type=Qgis.DataType.ARGB32_Premultiplied) -> QgsRasterBlock:
    """
    A block of `width` × `height` pixels of `data_type` made by C++ (to fill with setData, and to give QGIS). Too
    large for QGIS: an empty one (QGIS draws nothing there).
    """
    block = QgsMultiBandColorRenderer.block(_MAKER, 1, _NOWHERE, 0, 0)
    block.reset(data_type, max(0, int(width)), max(0, int(height)))
    return block
