"""
周囲の先描き: パン中も範囲外の画像と背景地図が見えるようにする (tsudo,
2026-12-22: 「キャンバスをパンしたとき、範囲外はまず白くて、離したら描画
されるじゃん？ これパンしたときから表示されるようにできない？」, 「画像と
背景地図で作る」): the arithmetic, without QGIS (qgis_io/surround.py draws).

QGIS draws the eight neighbours of the map in advance by itself
(QgsMapCanvas's preview jobs), but never an image in 3.34: its raster drawing
asks the wrong set of flags whether a provider may be drawn in advance
(qgsrasterlayerrenderer.cpp: providerCapabilities() against
QgsRasterInterface::Prefetch), and it does nothing while the map is turned.

Here the map and what is around it (REACH × REACH screens) are drawn once
behind the map, coarser than the screen, after each drawing of the map.
`Pace` says how coarse, from how long the last ones took: a share or a tile
server that is slow gets fewer pixels, then none for a while.
"""
from __future__ import annotations

import math
import time
from typing import Callable, Optional, Sequence

#: The area drawn, in screens a side: a drag from one edge of the map to the other uncovers one screen.
REACH = 3.0
#: Screen pixels to one of the picture's: usually, and where the drawing is slow.
FINE = 2.0
COARSE = 3.0
#: The most pixels of a picture (24 MB of memory): a large screen's is coarser.
MOST_PIXELS = 6_000_000
#: The most image pixels one image may cost (one without a pyramid is read at its full size): more, it is left out.
MOST_READ = 20_000_000
#: A picture that took longer (ms) is drawn coarser from the next one; one still longer when coarse, not for REST seconds.
SLOW_MS = 800.0
TOO_SLOW_MS = 3000.0
REST = 60.0
#: Quicker than this when coarse, the next is fine again.
QUICK_MS = 200.0
#: GDAL reads a pyramid level up to this many times as coarse as asked for.
LEVEL_SLACK = 1.2


def size_of(width: int, height: int, ratio: float, coarse: float) -> tuple[int, int, float]:
    """
    The picture's pixels (wide, high) and how many map units a side of the
    map each stands for, as screen pixels (logical ones) to one of the
    picture's: a map of `width` × `height` logical pixels on a screen of
    `ratio` device pixels to one.
    """
    ratio = max(1.0, ratio)
    pixels = (width * REACH * ratio / coarse) * (height * REACH * ratio / coarse)
    if pixels > MOST_PIXELS:
        coarse *= math.sqrt(pixels / MOST_PIXELS)
    step = coarse / ratio
    return max(1, round(width * REACH / step)), max(1, round(height * REACH / step)), step


def pixels_read(pixels: float, drawn: float, levels: Sequence[float]) -> float:
    """
    The image pixels GDAL reads for an area of `pixels` image pixels drawn on `drawn` picture pixels, with the
    pyramid `levels` the image has (2, 4, 8 …).
    """
    if pixels <= 0 or drawn <= 0:
        return 0.0
    wanted = math.sqrt(pixels / drawn) * LEVEL_SLACK
    level = max([float(v) for v in levels if 1 < v <= wanted], default=1.0)
    return pixels / (level * level)


class Pace:
    """How coarse the next picture is, from how long the last ones took; None while it rests (too slow even coarse)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._coarse = FINE
        self._until = 0.0

    def coarse(self) -> Optional[float]:
        return None if self._clock() < self._until else self._coarse

    def took(self, ms: float, finished: bool = True) -> None:
        """A picture took `ms` (`finished` false: it was called off after so long, so that would have been longer)."""
        if ms > TOO_SLOW_MS and self._coarse >= COARSE:
            self._until = self._clock() + REST
        elif ms > SLOW_MS:
            self._coarse = COARSE
        elif finished and ms < QUICK_MS:
            self._coarse = FINE

    def again(self) -> None:
        """Other layers: as at first."""
        self._coarse = FINE
        self._until = 0.0
