"""
Where an AI result is recorded, without QGIS (the results a dashboard shows of an image not open in QGIS:
core/dash_inputs/obs_ai.py): the place, sizes and outline of an Esri geometry (longitude / latitude), and the area that
records one as wrong (誤検出), as qgis_io/ai_results_io.py (`place_of`, `ring_of`) and qgis_io/review_io.py find them with
QGIS's geometries (tests/test_qgis_ai_place.py compares the two).
"""
from __future__ import annotations

import math
from typing import Any, Callable, Optional, Sequence

from .ai.api import REJECT_POINT_M, min_area_rect, reject_margin
from .util import is_number

Ring = list[list[float]]
#: (longitude, latitude, length, width): sizes in m, None when it has none.
Place = tuple[float, float, Optional[float], Optional[float]]
#: WGS 84's ellipsoid: its equatorial radius (m) and eccentricity squared.
_A, _E2 = 6_378_137.0, 0.006_694_379_990_141_3


def _points(value: Any) -> Ring:
    return [[float(p[0]), float(p[1])] for p in value or [] if isinstance(p, (list, tuple)) and len(p) >= 2 and is_number(p[0]) and is_number(p[1])]


def _area(ring: Sequence[Sequence[float]]) -> float:
    n = len(ring)
    return sum(ring[i][0] * ring[(i + 1) % n][1] - ring[(i + 1) % n][0] * ring[i][1] for i in range(n)) / 2


def _box_ring(g: dict) -> Ring:
    w, s, e, n = (float(g[k]) for k in ("xmin", "ymin", "xmax", "ymax"))
    return [[w, s], [w, n], [e, n], [e, s], [w, s]]


def rings_of(esri: Any) -> list[Ring]:
    """The rings of a polygon (an extent as one), [] for any other geometry."""
    if not isinstance(esri, dict):
        return []
    if all(is_number(esri.get(k)) for k in ("xmin", "ymin", "xmax", "ymax")):
        return [_box_ring(esri)]
    return [r for r in (_points(x) for x in esri.get("rings") or []) if len(r) >= 4]


def _point_of(esri: Any) -> Optional[list[float]]:
    """A point (the first of several, the middle of a line's longest way along); None for a polygon or nothing."""
    if not isinstance(esri, dict):
        return None
    if is_number(esri.get("x")) and is_number(esri.get("y")):
        return [float(esri["x"]), float(esri["y"])]
    points = _points(esri.get("points"))
    if points:
        return points[0]
    paths = [p for p in (_points(x) for x in esri.get("paths") or []) if len(p) >= 2]
    legs = [(a, b, math.dist(a, b)) for p in paths for a, b in zip(p, p[1:])]
    left = sum(d for _a, _b, d in legs) / 2
    for a, b, d in legs:
        if d > 0 and left <= d:
            return [a[0] + (b[0] - a[0]) * left / d, a[1] + (b[1] - a[1]) * left / d]
        left -= d
    return paths[0][0] if paths else None


def moved(esri: Any, move: Callable[[float, float], Sequence[float]]) -> Any:
    """The geometry with each of its places moved (位置ずらし: `move(lon, lat)`)."""
    if not isinstance(esri, dict):
        return esri
    if rings_of(esri):
        return {"rings": [[list(move(x, y)) for x, y in r] for r in rings_of(esri)]}
    if is_number(esri.get("x")) and is_number(esri.get("y")):
        x, y = move(float(esri["x"]), float(esri["y"]))
        return {"x": x, "y": y}
    for key in ("points", "paths"):
        if key == "points" and _points(esri.get(key)):
            return {key: [list(move(x, y)) for x, y in _points(esri[key])]}
        if key == "paths" and esri.get(key):
            return {key: [[list(move(x, y)) for x, y in _points(p)] for p in esri[key]]}
    return esri


def _widest(rings: Sequence[Ring]) -> tuple[float, list[float]]:
    """The widest stretch of one part (its outline, its holes) along a line across its middle: (how wide, its middle)."""
    ys = [p[1] for p in rings[0]]
    middle = (min(ys) + max(ys)) / 2
    ys = [p[1] for r in rings for p in r]
    y = (max(v for v in ys if v <= middle) + min((v for v in ys if v > middle), default=max(ys))) / 2
    cuts = sorted(a[0] + (y - a[1]) * (b[0] - a[0]) / (b[1] - a[1]) for r in rings for a, b in zip(r, [*r[1:], r[0]]) if (a[1] > y) != (b[1] > y))
    return max(((b - a, [(a + b) / 2, y]) for a, b in zip(cuts[::2], cuts[1::2])), default=(0.0, []))


def _inside_point(rings: Sequence[Ring]) -> list[float]:
    """A point inside a polygon: the middle of the widest stretch of its parts (as GEOS's point on surface)."""
    parts = _parts(rings)
    holes = [r for r in rings if not any(r is p for p in parts)]
    wide, place = max(_widest([part, *(h for h in holes if holds({"rings": [part]}, *h[0], 0))]) for part in parts)
    if wide > 0:
        return place
    first = parts[0]
    return [sum(p[0] for p in first) / len(first), sum(p[1] for p in first) / len(first)]


def _metres(lat: float) -> tuple[float, float]:
    """How many metres a degree of longitude and of latitude are at a latitude (on the ellipsoid)."""
    phi = math.radians(max(-89.9, min(89.9, lat)))
    w = 1 - _E2 * math.sin(phi) ** 2
    return math.radians(1) * _A * math.cos(phi) / math.sqrt(w), math.radians(1) * _A * (1 - _E2) / w ** 1.5


def _parts(rings: Sequence[Ring]) -> list[Ring]:
    """The outer rings of a polygon: those wound as its largest one."""
    largest = max(rings, key=lambda r: abs(_area(r)))
    return [r for r in rings if (_area(r) > 0) == (_area(largest) > 0)]


def place_of(esri: Any) -> Optional[Place]:
    """
    Where a result of this geometry is recorded: a point as it is, a polygon's point inside it with the long and short
    sides of its smallest turned rectangle, a line's middle; None without a geometry.
    """
    rings = rings_of(esri)
    if not rings:
        p = _point_of(esri)
        return (p[0], p[1], None, None) if p is not None else None
    lon, lat = _inside_point(rings)
    kx, ky = _metres(lat)
    box = min_area_rect([((x - lon) * kx, (y - lat) * ky) for r in _parts(rings) for x, y in r])
    sizes = (round(box.length, 1), round(box.width, 1)) if box is not None and box.width > 0 else (None, None)
    return lon, lat, *sizes


def ring_of(esri: Any, most: int = 2000) -> Optional[Ring]:
    """The outline of a polygon for matching (継続): its largest part's outer ring (its box of more than `most` points); None for others."""
    rings = rings_of(esri)
    if not rings:
        return None
    ring = max(rings, key=lambda r: abs(_area(r)))
    if len(ring) <= most:
        return ring
    xs, ys = [p[0] for p in ring], [p[1] for p in ring]
    return _box_ring({"xmin": min(xs), "ymin": min(ys), "xmax": max(xs), "ymax": max(ys)})


def rejection_ring(esri: Any, length: Optional[float] = None) -> Optional[Ring]:
    """
    The outline (closed) of the 誤検出 area that records a result as wrong: the box around it a little larger than it, around
    a point one as large as its `length`; None without a place.
    """
    points = [p for r in rings_of(esri) for p in r]
    if not points:
        p = _point_of(esri)
        if p is None:
            return None
        points = [p] if is_number(esri.get("x")) or esri.get("points") else [q for path in esri.get("paths") or [] for q in _points(path)]
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    lon, lat = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    kx, ky = _metres(lat)
    wide, high = (max(xs) - min(xs)) * kx, (max(ys) - min(ys)) * ky
    if wide < 1e-6 and high < 1e-6:
        wide = high = length if length and length > 0 else REJECT_POINT_M
    margin = reject_margin(max(wide, high))
    dx, dy = (wide / 2 + margin) / kx, (high / 2 + margin) / ky
    return _box_ring({"xmin": lon - dx, "ymin": lat - dy, "xmax": lon + dx, "ymax": lat + dy})


def holds(esri: Any, lon: float, lat: float, near_m: float) -> bool:
    """Whether a place is in a polygon, or within `near_m` m each way of a point."""
    rings = rings_of(esri)
    if rings:
        inside = False
        for r in rings:
            for a, b in zip(r, [*r[1:], r[0]]):
                if (a[1] > lat) != (b[1] > lat) and lon < (b[0] - a[0]) * (lat - a[1]) / (b[1] - a[1]) + a[0]:
                    inside = not inside
        return inside
    p = _point_of(esri)
    if p is None:
        return False
    kx, ky = _metres(lat)
    return abs(p[0] - lon) * kx <= near_m and abs(p[1] - lat) * ky <= near_m


__all__ = ["Place", "Ring", "holds", "moved", "place_of", "rejection_ring", "ring_of", "rings_of"]
