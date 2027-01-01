"""
The tiles a trainer outside MIKAGE (qgis_io/outside_trainers.py) is given: squares of an image as
large as the model's input, each object whole in one of them at least, its rectangle turned as it
lies; and which of them are held back to check on: by place, so the same ground is never trained on
in one image and checked on in another, and is the same one in every training.
"""
from __future__ import annotations

import math
import zlib
from typing import Optional, Sequence

import numpy as np

from ..annotation_boxes import min_area_rect

#: An object cut by a tile's edge is labelled there (what is seen of it) when this much of it is inside; else left blank.
KEEP_CUT = 0.4
#: The side (degrees) of the places held back together: about 1 km, several tiles at the usual pixels.
PLACE = 0.01
#: The fewest tiles some are held back from, and the most (a share) a choice by place may hold back.
FEWEST, MOST_HELD = 8, 0.4


def clipped(ring: np.ndarray, side: float) -> np.ndarray:
    """The part of a convex `ring` (n × 2) inside the square 0…`side` (empty when none is)."""
    points = [tuple(p) for p in np.asarray(ring, float)]
    for axis, limit, sign in ((0, 0.0, 1), (0, side, -1), (1, 0.0, 1), (1, side, -1)):
        out = []
        for i, b in enumerate(points):
            a = points[i - 1]
            ina, inb = sign * (a[axis] - limit) >= 0, sign * (b[axis] - limit) >= 0
            if ina != inb:
                t = (limit - a[axis]) / (b[axis] - a[axis])
                out.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
            if inb:
                out.append(b)
        points = out
        if not points:
            break
    return np.array(points, float).reshape(-1, 2)


def area(ring: np.ndarray) -> float:
    if len(ring) < 3:
        return 0.0
    x, y = ring[:, 0], ring[:, 1]
    return abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))) / 2


def rectangle(points: np.ndarray) -> Optional[np.ndarray]:
    """The smallest turned rectangle round `points`, its corners (4 × 2); None for what has no area."""
    shape = min_area_rect(points)
    if shape is None or shape.width <= 0:
        return None
    angle = math.radians(shape.angle)
    along = np.array([math.sin(angle), -math.cos(angle)]) * shape.length / 2
    across = np.array([math.cos(angle), math.sin(angle)]) * shape.width / 2
    centre = np.array([shape.cx, shape.cy])
    return np.array([centre + along - across, centre + along + across, centre - along + across, centre - along - across])


def in_tile(ring: np.ndarray, x0: int, y0: int, tile: int) -> tuple[Optional[np.ndarray], bool]:
    """
    An object's rectangle in the tile at (`x0`, `y0`): (its corners there, the part seen when cut, or
    None; whether a sliver of it, too little to label, is to be left blank).
    """
    here = ring - (x0, y0)
    if (here.min(axis=0) >= 0).all() and (here.max(axis=0) <= tile).all():
        return here, False
    seen = clipped(here, tile)
    part = area(seen)
    if part <= 0:
        return None, False
    if part < KEEP_CUT * area(ring):
        return None, True
    got = rectangle(seen)
    return (None, True) if got is None else (got.clip(0, tile), False)


def tile_starts(rings: Sequence[np.ndarray], tile: int, width: int, height: int) -> list[tuple[int, int]]:
    """
    The tiles (top left corners) to read of an image `width` × `height`: those of its grid with an
    object's centre in them, and for each object cut by all of these, one around it. They reach past the
    image only where it is smaller than a tile.
    """
    def start(v: float, length: int) -> int:
        return int(min(max(v, 0), max(length - tile, 0)))

    out: dict[tuple[int, int], None] = {}
    inside = []
    for ring in rings:
        cx, cy = ring.mean(axis=0)
        if 0 <= cx < width and 0 <= cy < height:
            inside.append(ring)
            out[(start(cx // tile * tile, width), start(cy // tile * tile, height))] = None
    for ring in inside:
        (x1, y1), (x2, y2) = ring.min(axis=0).clip(0), ring.max(axis=0).clip(None, (width, height))
        if not any(x <= x1 and y <= y1 and x2 <= x + tile and y2 <= y + tile for x, y in out):
            cx, cy = ring.mean(axis=0)
            out[(start(cx - tile / 2, width), start(cy - tile / 2, height))] = None
    return list(out)


def place_share(lon: float, lat: float) -> float:
    """Where a place falls in 0…1, the same in every training: a share s of the places is below s."""
    return zlib.crc32(f"{math.floor(lat / PLACE)}:{math.floor(lon / PLACE)}".encode()) / 2 ** 32


def text_share(text: str) -> float:
    """The same for a tile with no place on the map (by its image's name and where it is in it)."""
    return zlib.crc32(text.encode("utf-8")) / 2 ** 32


def _first(tiles: Sequence[tuple], keys: Sequence[float], tile: int, share: float) -> tuple[list[int], list[int]]:
    """(to train on, to check on): the tiles of the keys below `share` (the first key at least, never all of them)."""
    order = sorted(set(keys))
    if len(order) < 2:
        return list(range(len(tiles))), []
    limit = order[min(max(sum(k < share for k in order), 1), len(order) - 1)]
    check = [i for i, k in enumerate(keys) if k < limit]
    back: dict[object, list[tuple[int, int]]] = {}
    for i in check:
        back.setdefault(tiles[i][0], []).append(tiles[i][1:3])
    return [i for i, k in enumerate(keys) if k >= limit
            and not any(abs(tiles[i][1] - x) < tile and abs(tiles[i][2] - y) < tile for x, y in back.get(tiles[i][0], ()))], check


def held_back(tiles: Sequence[tuple[str, int, int, float]], tile: int, share: float) -> tuple[list[int], list[int]]:
    """
    Which tiles (image, x0, y0, its place_share) to train on and to check on, by index: those of the
    `share` of the places that come first. Where that takes too much (few places, most of the objects in
    one), single tiles instead, by where they are in their image. None are held back of too few tiles. A
    tile to train on that reaches into one to check on is left out of both.
    """
    if share <= 0 or len(tiles) < FEWEST:
        return list(range(len(tiles))), []
    train, check = _first(tiles, [t[3] for t in tiles], tile, share)
    if not check or len(check) > MOST_HELD * len(tiles) or len(train) < len(tiles) / 2:
        train, check = _first(tiles, [text_share(f"{t[0]}:{t[1]}:{t[2]}") for t in tiles], tile, share)
    return train, check


def label_line(cls: int, ring: np.ndarray, tile: int) -> str:
    """A row of YOLO's turned boxes: `class x1 y1 x2 y2 x3 y3 x4 y4`, in fractions of the tile."""
    return f"{cls} " + " ".join(f"{min(max(v / tile, 0.0), 1.0):.6f}" for v in np.asarray(ring, float).reshape(-1))
