"""
External AI results in QGIS: one image's results read from a source
(`aiResultSources`), their Esri geometries (points, multipoints, lines or
polygons) as QGIS geometries, drawn as a memory layer per source, and the
point an observation is recorded at (a polygon's point inside it, with its
long side as the length). A result drawn moved with its image (位置ずらし,
ai_shift_io) has a QGIS geometry in place of its Esri one.
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any, Callable, Optional, Sequence

from qgis.core import (
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature, QgsFields, QgsGeometry, QgsLayerTreeGroup, QgsLineSymbol, QgsMapLayer,
    QgsMarkerSymbol, QgsPalLayerSettings, QgsPointXY, QgsProject, QgsSingleSymbolRenderer, QgsFillSymbol, QgsTextFormat, QgsVectorLayer,
    QgsVectorLayerSimpleLabeling, QgsWkbTypes,
)
from qgis.PyQt.QtCore import QTimer
from qgis.PyQt.QtGui import QColor

from ..core.ai_results import AiResult, AiResultSource, image_where, kind_for, result_of
from ..core.esri import EsriClient
from ..core.util import is_number
from .catalog_io import footprint
from .pinned_layers import top_index
from .plan_layer import make_field, qdatetime

#: On the layers this makes: the image id they show (so they are replaced when another image is shown).
RESULTS_OF = "satobs/aiResultsOf"
#: Each feature's row in the dock's list.
ROW = "row"
COLOR = "#f97316"

WGS84 = QgsCoordinateReferenceSystem("EPSG:4326")


def fetch(client: EsriClient, source: AiResultSource, image_id: str, token: Optional[str] = None,
          cancelled: Optional[Callable[[], bool]] = None) -> list[AiResult]:
    """The results of one image in a source (use inside a task)."""
    info = client.layer(source.url, token)
    where = image_where(source, image_id, info.field_types.get(source.fields["imageId"]))
    features = client.query_all(source.url, where, token, limit=source.max_results, cancelled=cancelled, cut=True)
    return [result_of(source, f, info.object_id_field) for f in features]


def geometry_of(esri: Optional[dict[str, Any]]) -> Optional[QgsGeometry]:
    """An Esri geometry (WGS 84) as a QGIS one (a QGIS one, of the plugin's own detection, as a copy); None without one."""
    if isinstance(esri, QgsGeometry):
        return QgsGeometry(esri)
    if not isinstance(esri, dict):
        return None
    if is_number(esri.get("x")) and is_number(esri.get("y")):
        return QgsGeometry.fromPointXY(QgsPointXY(esri["x"], esri["y"]))
    points = esri.get("points")
    if isinstance(points, list) and points:
        return QgsGeometry.fromMultiPointXY([QgsPointXY(p[0], p[1]) for p in points if len(p) >= 2])
    paths = esri.get("paths")
    if isinstance(paths, list) and paths:
        return QgsGeometry.fromMultiPolylineXY([[QgsPointXY(p[0], p[1]) for p in path] for path in paths if len(path) >= 2])
    return footprint(esri)


def family_of(results: Sequence[AiResult]) -> str:
    """The layer type that holds a source's results: polygons, lines or points (the most common geometry)."""
    counts = {"MultiPolygon": 0, "MultiLineString": 0, "MultiPoint": 0}
    kinds = {QgsWkbTypes.GeometryType.PolygonGeometry: "MultiPolygon", QgsWkbTypes.GeometryType.LineGeometry: "MultiLineString",
             QgsWkbTypes.GeometryType.PointGeometry: "MultiPoint"}
    for r in results:
        if isinstance(r.geometry, QgsGeometry):
            # (Drawn moved with its image: ai_shift_io.)
            if not r.geometry.isEmpty() and r.geometry.type() in kinds:
                counts[kinds[r.geometry.type()]] += 1
            continue
        g = r.geometry if isinstance(r.geometry, dict) else {}
        if "rings" in g or "xmin" in g:
            counts["MultiPolygon"] += 1
        elif "paths" in g:
            counts["MultiLineString"] += 1
        elif g:
            counts["MultiPoint"] += 1
    return max(counts, key=lambda k: counts[k]) if any(counts.values()) else "MultiPoint"


def _local_crs(point: QgsPointXY) -> QgsCoordinateReferenceSystem:
    """
    An equidistant projection centred near the point (to 0.1°): made from its
    PROJ text, a CRS took ~4 ms, once per result listed (2026-12-15, tsudo
    「最近カクカクするのが増えた」). Within 0.1° of the centre, lengths of a few
    km are off by less than a millionth.
    """
    return _aeqd(round(point.y(), 1), round(point.x(), 1))


@lru_cache(maxsize=256)
def _aeqd(lat: float, lon: float) -> QgsCoordinateReferenceSystem:
    return QgsCoordinateReferenceSystem.fromProj(f"+proj=aeqd +lat_0={lat} +lon_0={lon} +datum=WGS84 +units=m +no_defs")


def place_of(result: AiResult) -> Optional[tuple[float, float, Optional[float], Optional[float]]]:
    """
    Where a result is recorded: a point as it is, a polygon's point inside it
    (and the long and short sides of its smallest rotated rectangle, m), a
    line's middle; None without a geometry. (lon, lat, length, width)
    """
    return measured(geometry_of(result.geometry))


def measured(g: Optional[QgsGeometry]) -> Optional[tuple[float, float, Optional[float], Optional[float]]]:
    """place_of a geometry (WGS 84): (lon, lat, length, width), None without one."""
    if g is None or g.isEmpty():
        return None
    kind = g.type()
    if kind == QgsWkbTypes.GeometryType.PointGeometry:
        p = g.asPoint() if not g.isMultipart() else g.asMultiPoint()[0]
        return p.x(), p.y(), None, None
    if kind == QgsWkbTypes.GeometryType.LineGeometry:
        p = g.interpolate(g.length() / 2).asPoint()
        return p.x(), p.y(), None, None
    inside = g.pointOnSurface()
    if inside.isNull():
        inside = g.centroid()
    p = inside.asPoint()
    length = width = None
    try:
        local = QgsGeometry(g)
        local.transform(QgsCoordinateTransform(WGS84, _local_crs(p), QgsProject.instance()))
        box = local.orientedMinimumBoundingBox()
        # (geometry, area, angle, width, height)
        if box and len(box) >= 5 and box[3] and box[4]:
            length = round(max(box[3], box[4]), 1)
            width = round(min(box[3], box[4]), 1)
    except Exception:  # noqa: BLE001 (a polygon that cannot be measured is recorded without a length)
        length = width = None
    return p.x(), p.y(), length, width


def ring_of(result: AiResult, most: int = 2000) -> Optional[list[list[float]]]:
    """
    A polygon result's outline for matching (継続): the outer ring (lon, lat) of
    its largest part, simplified to at most `most` points (its rotated
    rectangle when it cannot be); None for a point or a line.
    """
    g = geometry_of(result.geometry)
    if g is None or g.isEmpty() or g.type() != QgsWkbTypes.GeometryType.PolygonGeometry:
        return None
    parts = g.asMultiPolygon() if g.isMultipart() else [g.asPolygon()]
    rings = [p[0] for p in parts if p and len(p[0]) >= 4]
    if not rings:
        return None
    ring = max(rings, key=lambda r: abs(QgsGeometry.fromPolygonXY([r]).area()))
    if len(ring) > most:
        box = QgsGeometry.fromPolygonXY([ring]).orientedMinimumBoundingBox()
        if not box or box[0].isEmpty():
            return None
        ring = box[0].asPolygon()[0]
    return [[p.x(), p.y()] for p in ring]


def results_layer(results: Sequence[AiResult], rows: Sequence[int], source: AiResultSource, image_id: str,
                  imported: set[str]) -> QgsVectorLayer:
    """One source's results as a memory layer (WGS 84), labelled with their class and score; `row` is the list's row."""
    family = family_of(results)
    layer = QgsVectorLayer(f"{family}?crs=EPSG:4326", f"{'AI検出結果' if source.detections else '外部 AI 結果'} {source.label}（{image_id}）", "memory")
    fields = QgsFields()
    for name, kind in ((ROW, "integer"), ("source", "string"), ("result_id", "string"), ("class", "string"), ("score", "double"),
                       ("kind", "string"), ("name", "string"), ("model", "string"), ("detected_at", "date"), ("imported", "integer")):
        fields.append(make_field(name, kind))
    provider = layer.dataProvider()
    provider.addAttributes(fields.toList())
    layer.updateFields()
    features = []
    for r, row in zip(results, rows):
        f = QgsFeature(layer.fields())
        g = geometry_of(r.geometry)
        if g is not None and not g.isEmpty():
            g.convertToMultiType()
            if QgsWkbTypes.geometryType(g.wkbType()) == QgsWkbTypes.geometryType(layer.wkbType()):
                f.setGeometry(g)
        f.setAttributes([row, r.source, r.key, r.cls or None, r.score, kind_for(r, source) or None, r.name or None, r.model or None,
                         qdatetime(r.detected_at) if r.detected_at is not None else None, 1 if r.tag in imported else 0])
        features.append(f)
    provider.addFeatures(features)
    layer.updateExtents()
    layer.setCustomProperty(RESULTS_OF, image_id)
    _style(layer, family)
    return layer


def add_above(layer: QgsVectorLayer, image: Optional[QgsMapLayer], project: Optional[QgsProject] = None) -> None:
    """
    Adds a results layer to the project just above its image's layer, in the
    image's group (a record's several files), so 「前の画像を閉じる」 leaves
    the group empty and takes it out with the image (tsudo 2026-11-26), and
    not into the group of the image chosen before. An image still being added
    (the dock follows it as the project adds it, before it is in the layer
    tree): a moment later, once it is there. Without an image, where QGIS
    adds a layer (above the one chosen in the layer list).
    """
    project = project or QgsProject.instance()
    if image is None:
        project.addMapLayer(layer)
        return
    project.addMapLayer(layer, False)
    if not _put_above(layer, image, project):
        QTimer.singleShot(0, lambda: _put_later(layer, image, project))


def _put_above(layer: QgsVectorLayer, image: QgsMapLayer, project: QgsProject) -> bool:
    node = project.layerTreeRoot().findLayer(image.id())
    parent = node.parent() if node is not None else None
    if not isinstance(parent, QgsLayerTreeGroup):
        return False
    index = next((i for i, child in enumerate(parent.children()) if child is node), 0)
    parent.insertLayer(index, layer)
    return True


def _put_later(layer: QgsVectorLayer, image: QgsMapLayer, project: QgsProject) -> None:
    """The results layer put in the layer tree once its image is (at the top when the image is not there)."""
    try:
        root = project.layerTreeRoot()
        if project.mapLayer(layer.id()) is None or root.findLayer(layer.id()) is not None:
            return
        if project.mapLayer(image.id()) is None or not _put_above(layer, image, project):
            root.insertLayer(top_index(root), layer)
    except RuntimeError:
        # The layer or the image deleted meanwhile (the project cleared).
        pass


def _style(layer: QgsVectorLayer, family: str) -> None:
    if family == "MultiPolygon":
        symbol = QgsFillSymbol.createSimple({"color": "0,0,0,0", "outline_color": COLOR, "outline_width": "0.6"})
    elif family == "MultiLineString":
        symbol = QgsLineSymbol.createSimple({"line_color": COLOR, "line_width": "0.6"})
    else:
        symbol = QgsMarkerSymbol.createSimple({"name": "circle", "color": "0,0,0,0", "outline_color": COLOR, "outline_width": "0.6", "size": "4"})
    layer.setRenderer(QgsSingleSymbolRenderer(symbol))
    label = QgsPalLayerSettings()
    label.fieldName = "concat(coalesce(\"class\", ''), ' ', coalesce(format_number(\"score\", 2), ''))"
    label.isExpression = True
    text = QgsTextFormat()
    text.setColor(QColor(COLOR))
    text.setSize(8)
    buffer = text.buffer()
    buffer.setEnabled(True)
    buffer.setSize(0.8)
    buffer.setColor(QColor("white"))
    text.setBuffer(buffer)
    label.setFormat(text)
    layer.setLabeling(QgsVectorLayerSimpleLabeling(label))
    layer.setLabelsEnabled(True)


def mark_imported(layer: QgsVectorLayer, rows: set[int]) -> None:
    """Marks features (by list row) recorded as observations."""
    index = layer.fields().indexOf("imported")
    row_index = layer.fields().indexOf(ROW)
    if index < 0 or row_index < 0:
        return
    changes = {f.id(): {index: 1} for f in layer.getFeatures() if f[row_index] in rows and f[index] != 1}
    if changes:
        layer.dataProvider().changeAttributeValues(changes)
        layer.triggerRepaint()

