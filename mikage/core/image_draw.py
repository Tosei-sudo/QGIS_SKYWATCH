"""
画像を MIKAGE が自分で描く: 回した地図をなめらかに (案 B)、ピラミッドのない大きな画像を途中から見せて速く (案 C) の計算.
tsudo, 2026-12-22: 「とにかく大事なのはいかに画像を軽く早く見やすく描画するか」 → 「A・B・C をすべて作る」.
qgis_io/image_draw.py draws; here is the arithmetic, without QGIS.

回した地図 (案 B). QGIS draws an image on a turned map on an upright grid of the map's pixels, then turns that
picture with SmoothPixmapTransform off (fixed in its source, qgsrasterlayerrenderer.cpp): each map pixel is one pixel
of the first picture, so lines break and edges are jagged. Here the first picture is turned smoothly, and taken on the
image's own pixels (or a pyramid level's) where a map pixel covers one or a little more (`grid`): they are mixed once.

ピラミッドのない大きな画像 (案 C). Zoomed out, GDAL reads such an image at its full size, and QGIS shows nothing until
all of it is there. Here a coarse picture is read first where that is cheap (`coarse_factor`), then the picture in
parts (`parts`), several at once, the middle of the map first, each put in its place as it comes. The parts are cut on
the image (its tiles or rows, the same wherever the map is: `Part.places`), and one read before is given to the reader
that read it (`next_part`): GDAL keeps in memory what each has read, so an area seen before is not read again.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Hashable, Mapping, Optional, Sequence

#: A map pixel of this many to this many pixels of the image (or of one of its pyramid levels): the upright picture is
#: taken on the image's. How near the ideal picture turned 30° (30 cm optical image, PSNR, 2026-12-22): 1/1.5 on the
#: map's 38.5 dB, on the image's 45.4, in the same time.
NEAR_FINER, NEAR_COARSER = 0.95, 1.75
#: The coarse picture's pixels: this many of the map's a side; and the most of the full picture's reading it may cost.
COARSE = 8
COARSE_COST = 0.35
#: A part's image pixels, from a disk of this PC and over the network (about 0.1 s of a slow link a band); its fewest
#: rows of the picture, and the most parts.
PART_PIXELS = 1 << 22
FAR_PART_PIXELS = 1 << 20
PART_ROWS = 8
MOST_PARTS = 160
#: A turned map's upright picture of more pixels than BANDED is drawn in bands of rows of about BAND_PIXELS (at least
#: BANDS), each only as wide as the map shows of it (at 30°–45° about half the picture is off the map).
BANDED = 3_000_000
BAND_PIXELS = 1_500_000
BANDS = 4


def grid(step: float, pixel: float, levels: Sequence[float] = ()) -> tuple[float, bool]:
    """
    The pixel size (map units) of the upright picture a turned map is drawn from: the image's own (`pixel`), or the
    coarsest pyramid level's, of which a map pixel (`step`) covers one or a little more, else the map's; and whether
    it is the image's.
    """
    if step > 0 and pixel > 0:
        sizes = [pixel * f for f in (1.0, *(float(v) for v in levels if v > 1))]
        near = [size for size in sizes if NEAR_FINER <= step / size <= NEAR_COARSER]
        if near:
            return max(near), True
    return step, False


def snapped(low: float, high: float, origin: float, size: float) -> tuple[float, int]:
    """`low`…`high` out to whole pixels of a grid of `size` through `origin`: where it starts, and how many pixels."""
    first = math.floor((low - origin) / size + 1e-6)
    last = math.ceil((high - origin) / size - 1e-6)
    return origin + first * size, max(0, last - first)


def share_read(step: float, block: float) -> float:
    """The share of the image's rows (or columns) read when one of every `step` is taken, in whole blocks of `block`."""
    return min(1.0, max(1.0, block) / step) if step > 1 else 1.0


def coarse_factor(step_x: float, step_y: float, block_x: float, block_y: float, width: int, height: int) -> Optional[int]:
    """
    How many map pixels a side the coarse picture's pixels stand for (COARSE), None when it is not worth it: the
    image is read in whole blocks, so one in tiles is read nearly whole for a coarse picture too (the parts then show
    as they come). `step_*`: image pixels to a map pixel; `block_*`: the size of the image's blocks (a strip: a row or
    a few of the whole width).
    """
    if width < 4 * COARSE or height < 4 * COARSE:
        return None
    full = share_read(step_x, block_x) * share_read(step_y, block_y)
    coarse = share_read(step_x * COARSE, block_x) * share_read(step_y * COARSE, block_y)
    return COARSE if coarse <= COARSE_COST * full else None


@dataclass(frozen=True)
class Part:
    """A part of the picture (its pixels), and the places of the image it is of (the same in every drawing)."""
    x: int
    y: int
    width: int
    height: int
    places: tuple = ()

    @property
    def box(self) -> tuple[int, int, int, int]:
        return self.x, self.y, self.width, self.height


def _runs(length: int, step: float, offset: float, size: float, side: float) -> list[tuple[int, int, int]]:
    """
    A side of the picture (`length` pixels, `step` image pixels each, the first at the image's `offset`) cut where
    groups of `size` image pixels begin: (first pixel, how many, the group's number). A picture pixel is of the group
    its centre is in, as GDAL picks it; those off the image (`side` pixels), of the group beside them: a part of its
    own at the image's edge, a pixel wide, would read the whole strip once more.
    """
    out = []
    last = max(0, math.ceil(side / size) - 1)
    at, group = 0, min(last, max(0, math.floor((offset + 0.5 * step) / size)))
    while at < length:
        end = length if group >= last else min(length, max(at + 1, math.ceil(((group + 1) * size - offset) / step - 0.5 - 1e-6)))
        out.append((at, end - at, group))
        at = end
        group = min(last, max(group + 1, math.floor((offset + (at + 0.5) * step) / size)))
    return out


def _group(block: float, about: float) -> float:
    """Whole blocks of about `about` image pixels."""
    return block * max(1, round(about / block))


def parts(width: int, height: int, step: tuple[float, float], offset: tuple[float, float], image: tuple[int, int],
          block: tuple[float, float], screen: tuple[float, float], needed=None, pixels: float = PART_PIXELS) -> list[Part]:
    """
    A picture of `width` × `height` pixels in parts of about `pixels` image pixels, those in its middle first; larger
    where a map of `screen` pixels would have more than MOST_PARTS. `step`: image pixels to one of the picture,
    `offset`: the image pixel its corner is at, `image`: the image's size, `block`: its tiles' or strips' size.
    `needed(first row, rows)`: the columns of the picture wanted there (first, past the last), None for all: a turned
    map shows less than its upright picture.
    """
    if width <= 0 or height <= 0:
        return []
    bx, by = max(1.0, block[0]), max(1.0, block[1])
    strips = bx >= image[0]  # (each part the whole width)
    if strips:
        gx, gy = float(max(image[0], 1)), _group(by, pixels / max(image[0], 1))
    else:
        side = math.sqrt(pixels)
        gx, gy = _group(bx, side), _group(by, side)
    seen = min(image[0], screen[0] * step[0]), min(image[1], screen[1] * step[1])
    nx = ny = 1
    while gy * ny < image[1] and (gy * ny / step[1] < PART_ROWS or seen[0] / (gx * nx) * seen[1] / (gy * ny) > MOST_PARTS):
        ny *= 2
        if not strips and seen[0] / (gx * nx) * seen[1] / (gy * ny) > MOST_PARTS:
            nx *= 2
    out = []
    for y, rows, j in _runs(height, step[1], offset[1], gy * ny, image[1]):
        low, high = needed(y, rows) if needed is not None else (0, width)
        low, high = max(0, low), min(width, high)
        for x, columns, i in _runs(width, step[0], offset[0], gx * nx, image[0]):
            first, last = max(x, low), min(x + columns, high)
            if last > first:
                places = tuple((i * nx + a, j * ny + b) for a in range(nx) for b in range(ny))
                out.append(Part(first, y, last - first, rows, places))
    return from_the_middle(out, width, height)


def bands(width: int, height: int, needed) -> list[Part]:
    """A turned map's upright picture in bands of rows (`needed`: as for `parts`), top down; [] to draw it whole."""
    if width * height <= BANDED:
        return []
    count = min(height, max(BANDS, round(width * height / BAND_PIXELS)))
    cuts = [round(i * height / count) for i in range(count + 1)]
    out = []
    for y, end in zip(cuts[:-1], cuts[1:]):
        low, high = needed(y, end - y)
        low, high = max(0, low), min(width, high)
        if high > low:
            out.append(Part(low, y, high - low, end - y))
    return out


def from_the_middle(found: Sequence[Part], width: int, height: int) -> list[Part]:
    """The parts in the order they are read: those in the middle of the picture first (what is looked at)."""
    def away(part: Part) -> float:
        dx = max(part.x - width / 2, width / 2 - part.x - part.width, 0)
        dy = max(part.y - height / 2, height / 2 - part.y - part.height, 0)
        return dx * dx + dy * dy
    return sorted(found, key=away)


def reader_of(part: Part, read_by: Mapping[Hashable, int], readers) -> Optional[int]:
    """Which of the `readers` there are has read the part before (`read_by`: place → reader); None: none of them."""
    return next((read_by[place] for place in part.places if read_by.get(place) in readers), None)


def next_part(left: list, reader: int, read_by: Mapping[Hashable, int], readers) -> Optional[Part]:
    """
    The part a free reader takes next (removed from `left`): the first it has read before, else the first none of the
    `readers` there are has; None when those left are the others' (they have them in memory).
    """
    fresh = None
    for i, part in enumerate(left):
        owner = reader_of(part, read_by, readers)
        if owner == reader:
            return left.pop(i)
        if owner is None and fresh is None:
            fresh = i
    return left.pop(fresh) if fresh is not None else None


def columns_in(corners: Sequence[tuple[float, float]], top: float, rows: float) -> tuple[int, int]:
    """The columns (first, past the last) of the rows `top`…`top + rows` that a convex outline (`corners`, in order) covers."""
    bottom = top + rows
    xs = [x for x, y in corners if top <= y <= bottom]
    for (x1, y1), (x2, y2) in zip(corners, [*corners[1:], corners[0]]):
        for edge in (top, bottom):
            if (y1 - edge) * (y2 - edge) < 0:
                xs.append(x1 + (x2 - x1) * (edge - y1) / (y2 - y1))
    if not xs:
        return 0, 0
    return math.floor(min(xs)), math.ceil(max(xs))
