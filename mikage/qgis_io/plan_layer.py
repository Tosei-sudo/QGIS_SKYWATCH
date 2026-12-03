"""The plan's scenes as a memory layer, with its time set up for the temporal controller."""
from __future__ import annotations

from qgis.core import (
    QgsFeature, QgsField, QgsFields, QgsGeometry, QgsPointXY, QgsVectorLayer, QgsVectorLayerTemporalProperties,
)
from qgis.PyQt.QtCore import QDateTime, QMetaType, QTimeZone, QVariant

from ..core.plan.api import PlanLayer
from .geometry import clip_to_map, multipolygon_of

_META = {"date": "QDateTime", "string": "QString", "double": "Double", "integer": "Int"}
_VARIANT = {"date": "DateTime", "string": "String", "double": "Double", "integer": "Int"}


def make_field(name: str, kind: str) -> QgsField:
    """A field of a kind (`date`, `string`, `double`, `integer`): QMetaType from QGIS 3.38, QVariant before (and no QVariant types on Qt6)."""
    try:
        return QgsField(name, getattr(QMetaType.Type, _META[kind]))
    except TypeError:
        return QgsField(name, getattr(QVariant, _VARIANT[kind]))


def qdatetime(ms: float) -> QDateTime:
    """A moment as a QDateTime in UTC."""
    return QDateTime.fromMSecsSinceEpoch(int(ms), QTimeZone.utc())


def memory_layer(plan: PlanLayer, name: str, geometry: str = "MultiPolygon", clip_to=None) -> QgsVectorLayer:
    """
    A memory layer (WGS84) of a plan's features, its `time` field (when it
    has one) driving the temporal controller. `geometry`: `MultiPolygon`
    (each feature a list of rings) or `MultiLineString` (a list of lines).
    `clip_to`: a map's CRS, the features cut to what it can show (a local
    projection's reach, geometry.map_reach; those left with nothing not added).
    """
    lines = geometry == "MultiLineString"
    layer = QgsVectorLayer(f"{geometry}?crs=EPSG:4326", name, "memory")
    fields = QgsFields()
    for f in plan.fields:
        qf = make_field(f.name, f.kind)
        qf.setAlias(f.alias)
        fields.append(qf)
    provider = layer.dataProvider()
    provider.addAttributes(fields.toList())
    layer.updateFields()
    for i, f in enumerate(plan.fields):
        layer.setFieldAlias(i, f.alias)
    features = []
    for rings, attributes in plan.features:
        feature = QgsFeature(layer.fields())
        if clip_to is None:
            shape = QgsGeometry.fromMultiPolylineXY([[QgsPointXY(x, y) for x, y in part] for part in rings]) if lines else multipolygon_of(rings)
        else:
            # Part by part: a satellite's bands overlap one another (not a valid multipolygon to cut whole).
            parts = [clip_to_map(QgsGeometry.fromPolylineXY([QgsPointXY(x, y) for x, y in part]) if lines else multipolygon_of([part]), clip_to)
                     for part in rings]
            pieces = [piece for part in parts if part is not None for piece in part.asGeometryCollection()]
            if not pieces:
                continue
            shape = QgsGeometry.collectGeometry(pieces)
            shape.convertToMultiType()
        feature.setGeometry(shape)
        values = []
        for f in plan.fields:
            v = attributes.get(f.name)
            values.append(qdatetime(v) if f.kind == "date" and v is not None else v)
        feature.setAttributes(values)
        features.append(feature)
    provider.addFeatures(features)
    layer.updateExtents()
    if not any(f.name == "time" for f in plan.fields):
        return layer
    temporal = layer.temporalProperties()
    temporal.setIsActive(True)
    temporal.setMode(QgsVectorLayerTemporalProperties.TemporalMode.ModeFeatureDateTimeInstantFromField)
    temporal.setStartField("time")
    return layer
