"""QGIS geometries to and from the core's plain WGS84 shapes, and places (WGS84) on a map in whatever CRS it has."""
from __future__ import annotations

import math
from typing import Optional, Sequence

from qgis.core import (
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsCsException, QgsGeometry, QgsPointXY, QgsProject, QgsRectangle,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QCoreApplication

from ..core.shapes import Shape, polygons_of

WGS84 = QgsCoordinateReferenceSystem("EPSG:4326")

#: How far (degrees of longitude) either side of its middle a map in a local projection (UTM, 平面直角座標系…) is drawn
#: on. A transverse Mercator has no answer 90° from its meridian near the equator (QgsCsException) and well before
#: that stretches what is there across the map (a day's ground tracks drawn as stripes over Japan on UTM 54N).
LOCAL_REACH = 75.0
#: Points across a box read one by one when it cannot be transformed whole (a side per this many).
_SAMPLES = 24


def to_wgs84(crs: QgsCoordinateReferenceSystem) -> QgsCoordinateTransform:
    return QgsCoordinateTransform(crs, WGS84, QgsProject.instance())


def from_wgs84(crs: QgsCoordinateReferenceSystem) -> QgsCoordinateTransform:
    return QgsCoordinateTransform(WGS84, crs, QgsProject.instance())


def _finite(box: QgsRectangle) -> bool:
    return not box.isNull() and all(math.isfinite(v) for v in (box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum()))


_reaches: dict = {}


def map_reach(crs: QgsCoordinateReferenceSystem) -> Optional[QgsGeometry]:
    """
    For a map in a local projection (projected, used over less than half the
    world: UTM, 平面直角座標系, a national grid), the part of the world
    (WGS84) it is drawn on: LOCAL_REACH° of longitude either side of the
    middle of its area of use, in two boxes when that crosses the
    antimeridian. None for a geographic or world-wide CRS, or one that does
    not say where it is used: drawn whole, as before.
    """
    if crs is None or not crs.isValid() or crs.isGeographic():
        return None
    key = crs.authid() or crs.toWkt()
    if key in _reaches:
        return _reaches[key]
    bounds = crs.bounds()
    reach = None
    if not bounds.isNull() and _finite(bounds):
        west, east = bounds.xMinimum(), bounds.xMaximum()
        # An area of use across the antimeridian comes as west > east (155 … -170).
        width = east - west if east >= west else east + 360 - west
        if 0 <= width < 180:
            mid = west + width / 2
            mid = (mid + 180) % 360 - 180
            lo, hi = mid - LOCAL_REACH, mid + LOCAL_REACH
            boxes = [(max(-180.0, lo), min(180.0, hi))]
            if lo < -180:
                boxes.append((lo + 360, 180.0))
            if hi > 180:
                boxes.append((-180.0, hi - 360))
            reach = QgsGeometry.fromMultiPolygonXY([[[QgsPointXY(a, -90), QgsPointXY(b, -90), QgsPointXY(b, 90), QgsPointXY(a, 90),
                                                      QgsPointXY(a, -90)]] for a, b in boxes])
    _reaches[key] = reach
    return reach


def clip_to_map(geometry: QgsGeometry, crs: QgsCoordinateReferenceSystem) -> Optional[QgsGeometry]:
    """
    A geometry (WGS84) cut to what a map in `crs` is drawn on (map_reach):
    as it is for a map drawn whole; None when none of it is left.
    """
    if geometry is None or geometry.isNull() or geometry.isEmpty():
        return None
    reach = map_reach(crs)
    if reach is None:
        return geometry
    if not reach.intersects(geometry):
        return None
    if reach.contains(geometry):
        return geometry
    out = geometry.intersection(reach)
    if out.isNull() or out.isEmpty():
        return None
    kind = geometry.type()
    if out.type() != kind:
        # A polygon touching the edge can leave a line or a point beside it: only the parts of its own kind.
        parts = [g for g in out.asGeometryCollection() if g.type() == kind and not g.isEmpty()]
        if not parts:
            return None
        out = QgsGeometry.collectGeometry(parts)
    return out


def map_point(crs: QgsCoordinateReferenceSystem, lon: float, lat: float) -> Optional[QgsPointXY]:
    """A place (WGS84) on a map in `crs`; None where that map cannot show it (past its reach, or no answer there)."""
    reach = map_reach(crs)
    if reach is not None and not reach.intersects(QgsGeometry.fromPointXY(QgsPointXY(lon, lat))):
        return None
    try:
        p = from_wgs84(crs).transform(QgsPointXY(lon, lat))
    except QgsCsException:
        return None
    return p if math.isfinite(p.x()) and math.isfinite(p.y()) else None


def place_of(crs: QgsCoordinateReferenceSystem, point: QgsPointXY) -> Optional[QgsPointXY]:
    """A point of a map in `crs` (a click) as a place in WGS84; None off the earth the map shows (a wide UTM view's corner)."""
    try:
        p = to_wgs84(crs).transform(point)
    except QgsCsException:
        return None
    return p if math.isfinite(p.x()) and math.isfinite(p.y()) and abs(p.x()) <= 180 and abs(p.y()) <= 90 else None


def shows_nothing(canvas) -> bool:
    """
    Whether a map canvas shows nothing yet (a new project with no layer): its view has no extent and a pixel is a degree,
    so a click at the top left was 「南緯 20 度・東経 138 度」 of a map that is blank.
    """
    return canvas.extent().isNull()


def clicked_place(canvas, point: QgsPointXY) -> Optional[QgsPointXY]:
    """A click on a map canvas as a place in WGS84; None (`no_click_text`) off the earth it shows, or when it shows nothing yet."""
    return None if shows_nothing(canvas) else place_of(canvas.mapSettings().destinationCrs(), point)


def drawn_box(crs: QgsCoordinateReferenceSystem, extent: QgsRectangle) -> Optional[QgsRectangle]:
    """
    A rectangle drawn on a map in `crs` as a box in WGS84: the part of it on the earth, None when none of it is
    (a map zoomed far out: its corners were infinite, or 「東経 250 度」, in what was saved).
    """
    drawn = QgsGeometry.fromRect(extent)
    try:
        drawn.transform(to_wgs84(crs))
        box = drawn.boundingBox()
    except QgsCsException:
        box = None
    if box is None or not _finite(box):
        box = _sampled(to_wgs84(crs), extent)
    box = box.intersect(QgsRectangle(-180, -90, 180, 90)) if box is not None else None
    return box if box is not None and box.width() > 0 and box.height() > 0 else None


def _sampled(transform: QgsCoordinateTransform, box: QgsRectangle) -> Optional[QgsRectangle]:
    """The box around the points across `box` that `transform` can carry, one by one; None when it carries none."""
    out: Optional[QgsRectangle] = None
    for i in range(_SAMPLES + 1):
        for j in range(_SAMPLES + 1):
            x = box.xMinimum() + box.width() * i / _SAMPLES
            y = box.yMinimum() + box.height() * j / _SAMPLES
            try:
                p = transform.transform(QgsPointXY(x, y))
            except QgsCsException:
                continue
            if not (math.isfinite(p.x()) and math.isfinite(p.y())):
                continue
            if out is None:
                out = QgsRectangle(p.x(), p.y(), p.x(), p.y())
            else:
                out.combineExtentWith(p.x(), p.y())
    return out


def map_box(crs: QgsCoordinateReferenceSystem, box: Optional[QgsRectangle]) -> Optional[QgsRectangle]:
    """
    A box (WGS84) on a map in `crs`, to move the map to: of the part of it
    the map can show (map_reach); None when it can show none of it.
    """
    if box is None or box.isNull() or not _finite(box):
        return None
    reach = map_reach(crs)
    transform = from_wgs84(crs)
    if reach is not None:
        part = QgsGeometry.fromRect(box) if box.width() > 0 and box.height() > 0 else QgsGeometry.fromPointXY(box.center())
        part = part.intersection(reach)
        if part.isNull() or part.isEmpty():
            return None
        # Its outline carried point by point (a box's corners alone miss how a UTM map bends it).
        part = part.densifyByDistance(1.0) if part.type() == QgsWkbTypes.GeometryType.PolygonGeometry else part
        try:
            part.transform(transform)
        except QgsCsException:
            return _sampled(transform, part.boundingBox())
        out = part.boundingBox()
        return out if _finite(out) else None
    try:
        out = transform.transformBoundingBox(box)
        if _finite(out):
            return out
    except QgsCsException:
        pass
    return _sampled(transform, box)


def view_box(canvas) -> QgsRectangle:
    """
    What a map canvas shows, as a box in WGS84: of the points of the view its
    CRS can carry back when not all of them (a wide UTM view); a null box
    before it shows anything (a new canvas, an empty project).
    """
    extent = canvas.extent()
    crs = canvas.mapSettings().destinationCrs()
    if extent.isNull() or not _finite(extent):
        return QgsRectangle()
    transform = to_wgs84(crs)
    try:
        out = transform.transformBoundingBox(extent)
        if _finite(out):
            return out
    except QgsCsException:
        pass
    return _sampled(transform, extent) or QgsRectangle()


def fit_map(canvas, box: Optional[QgsRectangle]) -> bool:
    """Moves the map to a box (WGS84); False (the map left where it is) when its CRS cannot show any of it."""
    out = map_box(canvas.mapSettings().destinationCrs(), box)
    if out is None:
        return False
    canvas.setExtent(out)
    return True


def centre_map(canvas, lon: float, lat: float) -> bool:
    """Centres the map on a place (WGS84); False (the map left where it is) when its CRS cannot show it."""
    p = map_point(canvas.mapSettings().destinationCrs(), lon, lat)
    if p is None:
        return False
    canvas.setCenter(p)
    return True


def crs_name(crs: QgsCoordinateReferenceSystem) -> str:
    """A CRS as people know it (「WGS 84 / UTM zone 54N」), else its code."""
    return crs.description() or crs.authid() or "?"


def no_place_text(crs: QgsCoordinateReferenceSystem) -> str:
    """What is said of a click on a map in `crs` that is no place on the earth (place_of None)."""
    if crs.isGeographic():  # (beyond 180° or 90° on a map zoomed far out: not its projection's doing)
        return QCoreApplication.translate("MapPlace", "地図の範囲外の場所。地図の中で指定")
    return QCoreApplication.translate("MapPlace", "地図の投影法（{crs}）では位置の読み込み不可の場所").format(crs=crs_name(crs))


def no_click_text(canvas) -> str:
    """What is said of a click on a map canvas that is no place (clicked_place None)."""
    if shows_nothing(canvas):
        return QCoreApplication.translate("MapPlace", "地図に表示中のものなし（画像かレイヤーを開くと指定可能）")
    return no_place_text(canvas.mapSettings().destinationCrs())


def shape_of(geometry: QgsGeometry, transform: Optional[QgsCoordinateTransform]) -> Optional[Shape]:
    """A feature's geometry as a Shape in WGS84 (curves made straight); None when empty, or not on the earth in its CRS."""
    if geometry is None or geometry.isNull() or geometry.isEmpty():
        return None
    g = QgsGeometry(geometry)
    if QgsWkbTypes.isCurvedType(g.wkbType()):
        g.convertToStraightSegment()
    if transform is not None and transform.isValid() and not transform.isShortCircuited():
        try:
            g.transform(transform)
        except QgsCsException:
            return None
    vertices = [(v.x(), v.y()) for v in g.vertices()]
    if not vertices or not all(math.isfinite(x) and math.isfinite(y) for x, y in vertices):
        return None
    polygons = []
    interior = None
    if g.type() == QgsWkbTypes.GeometryType.PolygonGeometry:
        parts = g.asMultiPolygon() if g.isMultipart() else [g.asPolygon()]
        polygons = [[[(p.x(), p.y()) for p in ring] for ring in rings] for rings in parts if rings]
        if len(polygons) == 1:
            p = g.pointOnSurface()
            if not p.isNull():
                interior = (p.asPoint().x(), p.asPoint().y())
    return Shape(vertices, polygons, interior)


def polygon_of(rings: Sequence[Sequence[tuple]]) -> QgsGeometry:
    """A polygon (WGS84) from its rings."""
    return QgsGeometry.fromPolygonXY([[QgsPointXY(x, y) for x, y in ring] for ring in rings])


def multipolygon_of(polygons: Sequence[Sequence[tuple]]) -> QgsGeometry:
    """A multipolygon (WGS84) of single-ring polygons."""
    return QgsGeometry.fromMultiPolygonXY([[[QgsPointXY(x, y) for x, y in ring]] for ring in polygons])


def rings_geometry(rings: Sequence[Sequence[Sequence[float]]]) -> QgsGeometry:
    """
    A polygon (WGS84) of an area's rings as the core keeps them (a request's:
    outer rings and holes in one list, model.polygons_of): a polygon with its
    holes, or a multipolygon when it has several parts.
    """
    polygons = [[[QgsPointXY(p[0], p[1]) for p in ring] for ring in polygon] for polygon in polygons_of(rings)]
    if len(polygons) == 1:
        return QgsGeometry.fromPolygonXY(polygons[0])
    return QgsGeometry.fromMultiPolygonXY(polygons)


def shape_rings(shape: Optional[Shape]) -> list:
    """Every ring of a Shape's polygons (all parts, holes too) as one list of [longitude, latitude] rings."""
    if shape is None:
        return []
    return [[list(p) for p in ring] for polygon in shape.polygons for ring in polygon]


def line_of(coords: Sequence[tuple]) -> QgsGeometry:
    return QgsGeometry.fromPolylineXY([QgsPointXY(x, y) for x, y in coords])
