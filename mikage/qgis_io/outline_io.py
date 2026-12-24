"""
平面図の輪郭に描いたものを重ねる (描き直す・足す・削る, tsudo 2026-12-24; core/obs/outline.py, ui/plan_outline.py): what was drawn
put on the outline there is, by GEOS.

An outline is one closed line without a hole, as the tables, the dashboards and the settings files read it: what would
make another shape (two apart, a hole) is not done, and why is returned for the editor to say.
"""
from __future__ import annotations

from typing import Optional, Sequence

from qgis.core import QgsGeometry, QgsPointXY

from ..core.obs.api import plan_area, plan_tidy

Point = tuple[float, float]

#: How what is drawn is put on the outline.
NEW, ADD, CUT = "new", "add", "cut"
#: Why it is not: nothing drawn round, apart from the outline, cut in two, a hole in it, nothing left, nothing changed.
OPEN, APART, SPLIT, HOLE, NOTHING, SAME = "open", "apart", "split", "hole", "nothing", "same"
#: A piece or a hole smaller than this (of the outline's area) is the hand's, not meant: dropped, filled.
SLIVER = 0.002


def _polygon(ring: Sequence[Point]) -> QgsGeometry:
    return QgsGeometry.fromPolygonXY([[QgsPointXY(x, y) for x, y in [*ring, ring[0]]]])


def _polygons(g: Optional[QgsGeometry]) -> list[list[list[Point]]]:
    """A geometry's polygons (each its outer ring, then its holes), the largest first; what is not one left out."""
    if g is None or g.isNull() or g.isEmpty():
        return []
    out = []
    for piece in g.asGeometryCollection() if g.isMultipart() else [g]:
        rings = piece.asPolygon() if not piece.isMultipart() else []
        if rings:
            out.append([[(p.x(), p.y()) for p in r[:-1]] for r in rings])
    return sorted(out, key=lambda rings: -plan_area(rings[0]))


def enclosed(points: Sequence[Point]) -> list[Point]:
    """
    What a line drawn by hand goes round, once closed from its end to its beginning: the line round it all, where it
    crosses itself (an end drawn past the beginning) without its tails; [] when it goes round nothing.
    """
    points = [p for i, p in enumerate(points) if i == 0 or p != points[i - 1]]
    if len(points) < 3:
        return []
    line = QgsGeometry.fromPolylineXY([QgsPointXY(x, y) for x, y in [*points, points[0]]])
    faces = QgsGeometry.polygonize([QgsGeometry.unaryUnion([line])])
    if faces.isNull() or faces.isEmpty():
        return []
    found = _polygons(QgsGeometry.unaryUnion(faces.asGeometryCollection()))
    return found[0][0] if found else []


def drawn_on(outline: Sequence[Point], shape: Sequence[Point], how: str) -> tuple[list[Point], str]:
    """The outline with a shape drawn (its corners) put on it, and why it is as it was ('' when it is not)."""
    was = list(outline)
    new = plan_tidy(enclosed(shape))
    if not new:
        return was, OPEN
    if len(was) < 3:
        return (was, NOTHING) if how == CUT else (new, "")
    if how == NEW:
        return new, ""
    old = _polygon(enclosed(was) or was)
    drawn = _polygon(new)
    found = _polygons(QgsGeometry.unaryUnion([old, drawn]) if how == ADD else old.difference(drawn))
    least = SLIVER * plan_area(was)
    found = [[rings[0], *(r for r in rings[1:] if plan_area(r) > least)] for rings in found if plan_area(rings[0]) > least]
    if not found:
        return was, NOTHING
    if len(found) > 1:
        return was, APART if how == ADD else SPLIT
    if len(found[0]) > 1:
        return was, HOLE
    out = plan_tidy(found[0][0])
    if not out:
        return was, NOTHING
    if abs(plan_area(out) - old.area()) < 1:
        return was, SAME
    return out, ""
