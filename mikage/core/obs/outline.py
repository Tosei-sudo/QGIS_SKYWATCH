"""
平面図の輪郭を自分で描く (tsudo 2026-12-24: 「分類体系の平面図、輪郭を自分で四角やらペンやらで、書きたい」): what is drawn by hand made
the corners an outline keeps (core/obs/parts.py Plan.outline: one closed line, whole plan units).

A line drawn with ペン has a point wherever the pointer was: it is thinned to the corners that carry its shape
(`corners_of`), few enough to be moved one by one afterwards and to leave room for the parts in the table's text
(PLAN_LIMIT). What is drawn is put on the outline there is (描き直す・足す・削る) in qgis_io/outline_io.py (GEOS).
"""
from __future__ import annotations

import math
from typing import Iterable, Optional, Sequence

Point = tuple[float, float]

#: The most corners of what is drawn.
MOST_CORNERS = 60
#: The corners of a circle.
CIRCLE_CORNERS = 24


def area(points: Sequence[Point]) -> float:
    """What a closed line goes round (plan units squared; a line crossing itself: what is left of it)."""
    return abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(points, [*points[1:], *points[:1]]))) / 2


def _off(p: Point, a: Point, b: Point) -> float:
    """How far a point is from the piece of line a–b."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    t = 0.0 if length == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length))
    return math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dy)


def _thinned(points: Sequence[Point], tolerance: float) -> list[Point]:
    """An open line without the points nearer than `tolerance` to the line without them (Douglas–Peucker; its ends stay)."""
    keep = {0, len(points) - 1}
    todo = [(0, len(points) - 1)]
    while todo:
        a, b = todo.pop()
        far, at = max(((_off(points[i], points[a], points[b]), i) for i in range(a + 1, b)), default=(0.0, -1))
        if far > tolerance:
            keep.add(at)
            todo += [(a, at), (at, b)]
    return [points[i] for i in sorted(keep)]


def simplified(points: Sequence[Point], tolerance: float) -> list[Point]:
    """
    A closed line's corners: its points without those that say nothing of its shape. Where it was begun is not a corner
    for that: the two points kept from the first are the one farthest from its middle and the one farthest from that.
    """
    points = list(points)
    if len(points) <= 3:
        return points
    middle = (sum(p[0] for p in points) / len(points), sum(p[1] for p in points) / len(points))
    first = max(range(len(points)), key=lambda i: math.dist(points[i], middle))
    ring = points[first:] + points[:first]
    other = max(range(len(ring)), key=lambda i: math.dist(ring[i], ring[0]))
    out = _thinned(ring[:other + 1], tolerance)[:-1] + _thinned([*ring[other:], ring[0]], tolerance)[:-1]
    # Two corners where the hand rounded one: the one that says less goes.
    while len(out) > 4:
        n = len(out)
        side, i = min((math.dist(out[i], out[(i + 1) % n]), i) for i in range(n))
        if side >= 2 * tolerance:
            break
        out.pop(min((i, (i + 1) % n), key=lambda k: area([out[k - 1], out[k], out[(k + 1) % n]])))
    return out


def tidy(points: Iterable[Point]) -> list[Point]:
    """A closed line's corners as an outline keeps them: whole units, none twice, none on the straight line between its
    neighbours."""
    out: list[Point] = [(float(round(x)), float(round(y))) for x, y in points]
    before = -1
    while len(out) != before and len(out) >= 3:
        before = len(out)
        kept: list[Point] = []
        for i, p in enumerate(out):
            a, b = kept[-1] if kept else out[-1], out[(i + 1) % len(out)]
            if p != b and (p[0] - a[0]) * (b[1] - p[1]) != (p[1] - a[1]) * (b[0] - p[0]):
                kept.append(p)
        out = kept
    return out if len(out) >= 3 and area(out) > 0 else []


def corners_of(points: Sequence[Point], tolerance: float, most: int = MOST_CORNERS) -> list[Point]:
    """The corners of a closed line drawn by hand (`tolerance`: how far the hand shook, plan units): at most `most`, a longer
    line said more roughly; [] when it goes round nothing."""
    out = tidy(simplified(points, tolerance))
    while len(out) > most:
        tolerance *= 1.3
        out = tidy(simplified(points, tolerance))
    return out


def circle(cx: float, cy: float, radius: float, corners: int = CIRCLE_CORNERS) -> list[Point]:
    """A circle's corners."""
    return [(cx + radius * math.cos(2 * math.pi * i / corners), cy + radius * math.sin(2 * math.pi * i / corners)) for i in range(corners)]


def box(a: Point, b: Point) -> list[Point]:
    """The four corners of a box from one corner to the opposite one."""
    (x0, x1), (y0, y1) = sorted((a[0], b[0])), sorted((a[1], b[1]))
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def aligned(p: Point, others: Iterable[Point], within: float) -> Point:
    """A point put in line with the corners near its column or its row (each of x and y by itself), as a person means it."""
    def near(v: float, values: list[float]) -> float:
        best: Optional[float] = min(values, key=lambda w: abs(w - v), default=None)
        return best if best is not None and abs(best - v) <= within else v

    others = list(others)
    return near(p[0], [o[0] for o in others]), near(p[1], [o[1] for o in others])
