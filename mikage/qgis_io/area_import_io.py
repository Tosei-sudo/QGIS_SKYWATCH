"""
共有の関心地域の取り込み in QGIS (core/area_import.py): a vector file's layers (a GeoPackage or a KML may
hold several), a layer's features as rows (their polygons' rings and points in WGS 84, curves made
straight, a broken polygon made valid) and the parts of one area merged where they overlap.
"""
from __future__ import annotations

import os
from typing import Any, Optional

from qgis.core import QgsFeatureRequest, QgsGeometry, QgsProviderRegistry, QgsVectorLayer, QgsWkbTypes
from qgis.PyQt.QtCore import QDate, QDateTime, QTime, QVariant

from ..core.area_import import MAX_FEATURES, SourceRow
from .area_parts import joined, rings_of
from .geometry import to_wgs84

#: The files the dialog offers (any OGR vector opens; these are the usual ones).
FILE_FILTER = ("ベクターのファイル (*.shp *.geojson *.json *.kml *.kmz *.gpkg *.gml *.fgb *.gpx *.tab *.sqlite);;"
               "Shapefile (*.shp);;GeoJSON (*.geojson *.json);;KML (*.kml *.kmz);;GeoPackage (*.gpkg);;すべて (*)")


def plain_value(value: Any) -> Any:
    """A cell of a layer's attribute table as the import reads it: a date as 2026-12-28 (with its time when it has one), None when empty."""
    if isinstance(value, QVariant):
        value = None if value.isNull() else value.value()
    if isinstance(value, QDateTime):
        return value.toString("yyyy-MM-dd HH:mm:ss") if value.isValid() else None
    if isinstance(value, QDate):
        return value.toString("yyyy-MM-dd") if value.isValid() else None
    if isinstance(value, QTime):
        return value.toString("HH:mm:ss") if value.isValid() else None
    if isinstance(value, (list, dict)):
        return str(value)
    return value


def file_layers(path: str) -> list[tuple[str, QgsVectorLayer]]:
    """The layers with shapes of a vector file (name, layer), in the file's order; [] when it cannot be read."""
    out: list[tuple[str, QgsVectorLayer]] = []
    base = os.path.splitext(os.path.basename(path))[0]
    try:
        details = QgsProviderRegistry.instance().querySublayers(path)
    except Exception:  # noqa: BLE001 (an old QGIS or a file it cannot list: opened as one layer below)
        details = []
    for d in details:
        if d.providerKey() != "ogr":
            continue
        layer = QgsVectorLayer(d.uri(), d.name() or base, "ogr")
        if layer.isValid() and layer.isSpatial():
            out.append((d.name() or base, layer))
    if not out:
        layer = QgsVectorLayer(path, base, "ogr")
        if layer.isValid() and layer.isSpatial():
            out.append((base, layer))
    return out


def layer_rows(layer: QgsVectorLayer, selected_only: bool = False, limit: int = MAX_FEATURES) -> tuple[list[str], list[SourceRow], int]:
    """
    The layer's attribute names, its features as rows (numbered 1 on, in the
    layer's order; at most `limit`) and how many it has.
    """
    columns = [f.name() for f in layer.fields()]
    transform = to_wgs84(layer.crs()) if layer.isSpatial() else None
    total = layer.selectedFeatureCount() if selected_only else layer.featureCount()
    features = layer.getSelectedFeatures() if selected_only else layer.getFeatures(QgsFeatureRequest())
    out: list[SourceRow] = []
    for n, f in enumerate(features, 1):
        if n > limit:
            break
        row = SourceRow(n, {c: plain_value(f.attribute(c)) for c in columns})
        _shape(row, f.geometry() if layer.isSpatial() else None, transform)
        out.append(row)
    return columns, out, max(total, len(out))


def _shape(row: SourceRow, geometry: Optional[QgsGeometry], transform) -> None:
    if geometry is None or geometry.isNull() or geometry.isEmpty():
        return
    g = QgsGeometry(geometry)
    if QgsWkbTypes.isCurvedType(g.wkbType()):
        g.convertToStraightSegment()
    if transform is not None and transform.isValid() and not transform.isShortCircuited():
        try:
            g.transform(transform)
        except Exception:  # noqa: BLE001 (outside the CRS's area: no shape)
            return
    kind = g.type()
    if kind == QgsWkbTypes.GeometryType.PolygonGeometry:
        if not g.isGeosValid():
            g = g.makeValid()
        row.rings = rings_of(g)
    elif kind == QgsWkbTypes.GeometryType.PointGeometry:
        points = g.asMultiPoint() if g.isMultipart() else [g.asPoint()]
        row.points = [(p.x(), p.y()) for p in points]
    elif kind == QgsWkbTypes.GeometryType.LineGeometry:
        row.line = True


def join(shapes: list) -> list:
    """One area's rings of several features' (overlapping ones merged: qgis_io/area_parts.joined)."""
    return joined(shapes)


__all__ = ["FILE_FILTER", "file_layers", "join", "layer_rows"]
