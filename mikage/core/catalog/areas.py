"""
The areas a catalog search is over, as Esri shapes (WGS 84): points as one
multipoint, every ring of the polygons in one polygon, outer rings clockwise
and holes anticlockwise (as Esri polygons have them).
"""
from __future__ import annotations

from typing import Any, Sequence


def _signed_area(ring: Sequence[Sequence[float]]) -> float:
    return sum(ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1] for i in range(len(ring) - 1)) / 2


def _oriented(ring: Sequence[Sequence[float]], clockwise: bool) -> list[list[float]]:
    out = [[p[0], p[1]] for p in ring]
    if out and out[0] != out[-1]:
        out.append(list(out[0]))
    return out[::-1] if (_signed_area(out) < 0) != clockwise else out


def areas_of(points: Sequence[Sequence[float]], polygons: Sequence[Sequence[Sequence[Sequence[float]]]]) -> list[dict[str, Any]]:
    """
    Points and polygons (each its rings, outer first; longitude / latitude) as
    search areas: `{"kind": "points", "points": …}` for the points,
    `{"kind": "polygon", "rings": …}` for the polygons (search_catalog takes either).
    """
    rings = [_oriented(ring, i == 0) for polygon in polygons for i, ring in enumerate(polygon) if len(ring) >= 3]
    pts = [[p[0], p[1]] for p in points]
    return ([{"kind": "points", "points": pts}] if pts else []) + ([{"kind": "polygon", "rings": rings}] if rings else [])
