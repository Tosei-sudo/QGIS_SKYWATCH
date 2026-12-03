"""
関心地域の離れた部分 (tsudo 2026-12-03 「関心地域、マルチポリゴン対応できないかな」): an area of interest
(共有: core/named_areas.OrgArea, 自分: core/interests.Interest) is one polygon or several apart, its rings in one
list as Esri keeps them (outer rings and holes, told apart by how they lie in one another: core/shapes.polygons_of).

The forms' 「部分を足す」 (a polygon drawn added: `add_parts`, merged with the parts it overlaps so the shape
stays valid) and 「選択した地物から」 with several features chosen (`joined`) need GEOS for the merging; taking a
part away and the words for the shape are core/shapes (part_at, without_part, parts_text).
"""
from __future__ import annotations

from typing import Optional, Sequence

from qgis.core import QgsGeometry, QgsWkbTypes

from ..core.shapes import as_rings, polygons_of
from .geometry import rings_geometry


def area_geometry(rings: Optional[Sequence]) -> Optional[QgsGeometry]:
    """
    An area's rings (WGS 84; outer rings and holes in any turn) as a QGIS
    geometry, a multipolygon when it has several parts (made valid when it is
    not, e.g. a polygon drawn crossing itself); None without a ring.
    """
    rings = [r for r in (rings or []) if len(r) >= 3]
    if not rings:
        return None
    g = rings_geometry(rings)
    if not g.isGeosValid():
        g = g.makeValid()
    return g


def rings_of(geometry: Optional[QgsGeometry]) -> list:
    """The rings of a (multi)polygon geometry (WGS 84) as [[lon, lat], …] lists (what is not a polygon left out)."""
    if geometry is None or geometry.isNull() or geometry.isEmpty():
        return []
    pieces = geometry.asGeometryCollection() if QgsWkbTypes.flatType(geometry.wkbType()) == QgsWkbTypes.Type.GeometryCollection else [geometry]
    out = []
    for g in pieces:
        if g.type() != QgsWkbTypes.GeometryType.PolygonGeometry:
            continue
        for polygon in (g.asMultiPolygon() if g.isMultipart() else [g.asPolygon()]):
            out += [[[p.x(), p.y()] for p in ring] for ring in polygon if len(ring) >= 4]
    return out


def add_parts(rings: Optional[Sequence], more: Sequence) -> list:
    """
    The area's rings with the polygons of `more` (a ring, or rings) added as
    parts: a polygon apart from every part is added as it is, one overlapping
    or touching parts is merged with them into one part. The parts it does not
    reach keep their vertices as they were.
    """
    parts = [[[list(p[:2]) for p in r] for r in polygon] for polygon in polygons_of(rings or [])]
    for polygon in polygons_of(as_rings(more)):
        new = area_geometry(polygon)
        if new is None:
            continue
        reached = [i for i, part in enumerate(parts) if new.intersects(area_geometry(part))]
        if not reached:
            parts.append([[list(p[:2]) for p in r] for r in polygon])
            continue
        merged = QgsGeometry.unaryUnion([new] + [area_geometry(parts[i]) for i in reached])
        kept = [part for i, part in enumerate(parts) if i not in reached]
        parts = kept + polygons_of(rings_of(merged))
    return [r for part in parts for r in part]


def joined(shapes: Sequence[Sequence]) -> list:
    """Several shapes' rings (each a feature's) as one area's: each added in turn (add_parts)."""
    out: list = []
    for rings in shapes:
        out = add_parts(out, rings)
    return out
