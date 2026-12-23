"""
AI 検出の精度評価 in QGIS (core/ai/accuracy.py has the arithmetic): the
detections and the right answers (正解) as shapes in WGS 84, from a layer or
from the observation records (a record measured with its width as its
outline, any other as its point), and the pairs of them that lie on each
other enough to be a match: two polygons by their IoU, a point inside the
other's polygon, two points near each other. The area and IoU are reckoned
on an equidistant projection centred on each image's shapes (metres).
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from functools import lru_cache
from typing import Callable, Iterable, Optional, Sequence

from qgis.core import (
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsCoordinateTransformContext, QgsGeometry,
    QgsPointXY, QgsRectangle, QgsSpatialIndex, QgsWkbTypes,
)
from qgis.PyQt.QtCore import QDateTime

from ..core.ai.api import Labelled, Overlap
from ..core.obs.api import outline_of, unlooked
from ..core.util import text_of

WGS84 = QgsCoordinateReferenceSystem("EPSG:4326")
#: The fields a class is read from when none is chosen (an AI result's 種別 first), the score's, the image's.
CLASS_FIELDS = ("kind", "class")
SCORE_FIELDS = ("score",)
IMAGE_FIELD = "image_id"
#: Why a record is not a right answer (the log's words).
DELETED, GONE, UNSEEN, MANY, OUTSIDE = "削除済み", "消失", "不可", "数量 2 以上", "範囲外"
#: A record the AI alone says is there (core/obs/ai_origin.unlooked): an AI is not measured by an AI's word.
UNLOOKED = "点検で自動継続（人が個別に見ていない）"


@dataclass
class Shape:
    """A detection or a right answer: its id, class, score, image and geometry (WGS 84)."""
    key: str
    cls: str
    score: Optional[float]
    image: str
    geometry: QgsGeometry
    #: The thing's name (a record's 対象物), '' none.
    name: str = ""

    @property
    def is_point(self) -> bool:
        return self.geometry.type() == QgsWkbTypes.GeometryType.PointGeometry

    def item(self) -> Labelled:
        return Labelled(self.cls, self.score)

    def place(self) -> QgsPointXY:
        """A point on it (inside a polygon), WGS 84."""
        if self.is_point:
            g = self.geometry
            return g.asPoint() if not g.isMultipart() else g.asMultiPoint()[0]
        inside = self.geometry.pointOnSurface()
        if inside.isNull():
            inside = self.geometry.centroid()
        return inside.asPoint()


def plain(value):
    """A field's value, None for a null."""
    if value is None or (hasattr(value, "isNull") and not isinstance(value, QDateTime) and value.isNull()):
        return None
    return value


def number_of(value) -> Optional[float]:
    value = plain(value)
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if value == value else None
    try:
        return float(str(value).strip()) if value is not None and str(value).strip() else None
    except ValueError:
        return None


def first_field(names: Sequence[str], wanted: Sequence[str]) -> str:
    """The first of `wanted` a layer has (any case), '' none."""
    lower = {n.lower(): n for n in names}
    return next((lower[w.lower()] for w in wanted if w.lower() in lower), "")


@dataclass
class Read:
    shapes: list[Shape]
    #: Features left out, by why.
    skipped: Counter


def layer_shapes(features: Iterable, crs: QgsCoordinateReferenceSystem, transform_context: QgsCoordinateTransformContext,
                 class_field: str = "", score_field: str = "", image_field: str = "", image: str = "",
                 kind_of: Optional[Callable[[str, object], str]] = None,
                 cancelled: Callable[[], bool] = lambda: False, id_field: str = "") -> Read:
    """
    A layer's features as shapes: polygons and points (lines and empty
    geometries left out), in WGS 84; the class, score and image from the
    fields named ('' none: the image `image`), the id from `id_field` (else
    the feature id). `kind_of(class, feature)`: the class as it is compared
    (an AI class as its 種別).
    """
    to_wgs84 = QgsCoordinateTransform(crs, WGS84, transform_context) if crs.isValid() and crs != WGS84 else None
    out: list[Shape] = []
    skipped: Counter = Counter()
    for f in features:
        if cancelled():
            break
        g = QgsGeometry(f.geometry()) if f.hasGeometry() else None
        if g is None or g.isEmpty():
            skipped["位置なし"] += 1
            continue
        kind = g.type()
        if kind not in (QgsWkbTypes.GeometryType.PolygonGeometry, QgsWkbTypes.GeometryType.PointGeometry):
            skipped["線"] += 1
            continue
        if to_wgs84 is not None:
            try:
                g.transform(to_wgs84)
            except Exception:  # noqa: BLE001 (outside the CRS's area)
                skipped["座標変換できない"] += 1
                continue
        if kind == QgsWkbTypes.GeometryType.PolygonGeometry and not g.isGeosValid():
            g = g.makeValid()
            if g.type() != QgsWkbTypes.GeometryType.PolygonGeometry:
                g = g.convertGeometryCollectionToSubclass(QgsWkbTypes.GeometryType.PolygonGeometry)
            if g.isNull() or g.isEmpty():
                skipped["形が壊れている"] += 1
                continue
        cls = text_of(plain(f[class_field])) if class_field else ""
        if kind_of is not None and cls:
            cls = kind_of(cls, f)
        score = number_of(f[score_field]) if score_field else None
        where = text_of(plain(f[image_field])) if image_field else image
        key = text_of(plain(f[id_field])) if id_field else ""
        out.append(Shape(key or str(f.id()), cls, score, where, g))
    return Read(out, skipped)


def record_shapes(records: Iterable) -> tuple[Read, list[Shape]]:
    """
    The observation records as right answers: a living record of a thing seen
    (not 消失・不可, one thing: 数量 2 or more is a group not placed one by
    one), as its outline when measured with a width, else its point. And those
    that are neither right nor missing (点検で自動継続, nobody looked at each):
    what is detected there is not judged.
    """
    out: list[Shape] = []
    unsure: list[Shape] = []
    skipped: Counter = Counter()
    for o in records:
        if o.deleted_at is not None:
            skipped[DELETED] += 1
        elif o.unseen:
            skipped[UNSEEN] += 1
        elif not o.present:
            skipped[GONE] += 1
        elif (o.quantity or 1) >= 2:
            skipped[MANY] += 1
        else:
            ring = outline_of(o.lon, o.lat, o.length, o.width, o.heading)
            g = (QgsGeometry.fromPolygonXY([[QgsPointXY(x, y) for x, y in ring + ring[:1]]]) if ring
                 else QgsGeometry.fromPointXY(QgsPointXY(o.lon, o.lat)))
            shape = Shape(o.id, o.kind, None, o.image_id, g, o.object_name)
            if unlooked(o.ai):
                skipped[UNLOOKED] += 1
                unsure.append(shape)
            else:
                out.append(shape)
    return Read(out, skipped), unsure


def unseen_areas(areas: Iterable) -> list[tuple[str, QgsGeometry]]:
    """The 不可範囲 (living): (image id, polygon WGS 84)."""
    out = []
    for a in areas:
        if a.deleted_at is not None or not a.unseen or len(a.ring) < 3:
            continue
        g = QgsGeometry.fromPolygonXY([[QgsPointXY(p[0], p[1]) for p in a.ring]])
        if not g.isGeosValid():
            g = g.makeValid()
        if not g.isEmpty():
            out.append((a.image_id, g))
    return out


def inside_any(shape: Shape, areas: Sequence[tuple[str, QgsGeometry]]) -> bool:
    """Whether a shape's place is in one of its image's areas."""
    point = QgsGeometry.fromPointXY(shape.place())
    return any(image == shape.image and g.contains(point) for image, g in areas)


def in_extent(shape: Shape, extent: Optional[QgsRectangle]) -> bool:
    return extent is None or extent.contains(shape.place())


@lru_cache(maxsize=64)
def _aeqd(lat: float, lon: float) -> QgsCoordinateReferenceSystem:
    return QgsCoordinateReferenceSystem.fromProj(f"+proj=aeqd +lat_0={lat} +lon_0={lon} +datum=WGS84 +units=m +no_defs")


def local_crs(shapes: Sequence[Shape]) -> QgsCoordinateReferenceSystem:
    """An equidistant projection at the middle of the shapes (to 0.01°)."""
    boxes = [s.geometry.boundingBox() for s in shapes]
    lon = (min(b.xMinimum() for b in boxes) + max(b.xMaximum() for b in boxes)) / 2
    lat = (min(b.yMinimum() for b in boxes) + max(b.yMaximum() for b in boxes)) / 2
    return _aeqd(round(lat, 2), round(lon, 2))


def iou_of(a: QgsGeometry, b: QgsGeometry, area_a: float, area_b: float) -> float:
    """Two polygons' intersection over their union (0 when they do not overlap)."""
    common = a.intersection(b)
    inter = common.area() if common is not None and not common.isEmpty() else 0.0
    union = area_a + area_b - inter
    return inter / union if union > 0 else 0.0


def pairs_of(dets: Sequence[Shape], truths: Sequence[Shape], iou_min: float, near_m: float, by_image: bool,
             transform_context: QgsCoordinateTransformContext, cancelled: Callable[[], bool] = lambda: False) -> list[Overlap]:
    """
    The detections and right answers that lie on each other enough: two
    polygons with an IoU of `iou_min` or more, a point inside the other's
    polygon, two points within `near_m` metres; only of the same image when
    `by_image`. Indexes are of `dets` and `truths`.
    """
    groups: dict[str, tuple[list[int], list[int]]] = {}
    for i, d in enumerate(dets):
        groups.setdefault(d.image if by_image else "", ([], []))[0].append(i)
    for j, t in enumerate(truths):
        key = t.image if by_image else ""
        if key in groups:
            groups[key][1].append(j)
    out: list[Overlap] = []
    for di, ti in groups.values():
        if not di or not ti or cancelled():
            continue
        crs = local_crs([dets[i] for i in di] + [truths[j] for j in ti])
        to_local = QgsCoordinateTransform(WGS84, crs, transform_context)
        local_d = {i: _local(dets[i].geometry, to_local) for i in di}
        local_t = {j: _local(truths[j].geometry, to_local) for j in ti}
        area_t = {j: g.area() for j, g in local_t.items() if g is not None}
        index = QgsSpatialIndex()
        for j, g in local_t.items():
            if g is not None:
                index.addFeature(j, g.boundingBox())
        for i in di:
            if cancelled():
                break
            g = local_d[i]
            if g is None:
                continue
            d_point = g.type() == QgsWkbTypes.GeometryType.PointGeometry
            box = g.boundingBox()
            box.grow(max(near_m, 0.0))
            area_d = g.area()
            centre = g if d_point else g.centroid()
            for j in index.intersects(box):
                t = local_t[j]
                t_point = t.type() == QgsWkbTypes.GeometryType.PointGeometry
                distance = centre.distance(t if t_point else t.centroid())
                if d_point and t_point:
                    if distance <= near_m:
                        out.append(Overlap(i, j, None, distance))
                elif d_point or t_point:
                    polygon, point = (t, g) if d_point else (g, t)
                    if polygon.intersects(point):
                        out.append(Overlap(i, j, None, distance))
                elif g.boundingBox().intersects(t.boundingBox()):
                    iou = iou_of(g, t, area_d, area_t[j])
                    if iou > 0 and iou >= iou_min:
                        out.append(Overlap(i, j, iou, distance))
    return out


def _local(g: QgsGeometry, to_local: QgsCoordinateTransform) -> Optional[QgsGeometry]:
    out = QgsGeometry(g)
    try:
        out.transform(to_local)
    except Exception:  # noqa: BLE001 (outside the projection's area)
        return None
    return out
