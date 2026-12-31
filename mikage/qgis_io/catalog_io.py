"""
The image catalog in QGIS: footprints as geometries, the share of one
footprint another covers, opening an image of the catalog as a raster
layer (a COG through /vsicurl/, or a local path through `pathMappings`),
reading back what a layer opened from the catalog was, and the results as
a memory layer.

A layer opened from the catalog carries (as custom properties, saved in the
project) the catalog's image id `satobs/imageId` (used by the observations
and the imaging plan's follow-up), the catalog `satobs/catalog` and
`satobs/catalogUrl`, the feature `satobs/feature` (attributes and footprint,
for 「類似画像の検索」) and the satellite's view `satobs/sensorAzimuth` /
`satobs/sensorElevation` for other plugins; its metadata has the catalog's
rows. No token is put on a layer.

A record whose path is a folder has its images below it (`imagePatterns`,
core/catalog/images.py): each opens as its own layer with the record's id
(so the observations and AI results of the record are shared by its images;
「観測記録」 lists them as one image) and its path below the folder
`satobs/imageFile`, together in a group. A record opened as one image (its
file, or one of its folder's) is a layer named by the record's id.
"""
from __future__ import annotations

import json
import math
import os
import re
import sys
import threading
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Sequence

from qgis.core import (
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsDistanceArea, QgsFeature, QgsFields, QgsGeometry, QgsLayerMetadata, QgsLayerTreeGroup,
    QgsMapLayer, QgsPointXY, QgsProject, QgsRasterLayer, QgsRectangle, QgsVectorLayer, QgsVectorLayerTemporalProperties, QgsWkbTypes,
)

from ..core import audit
from ..core.catalog.api import CatalogConfig
from ..core.catalog.api import FolderImages, find_images, patterns_for
from ..core.catalog.api import OpenedImage, OpenedImages
from ..core.catalog.api import PathError, PathMapping, PathRewrite, resolve_path, rewrites_of
from ..core.catalog.api import CatalogRecord, catalog_info, record_of, sensor_view_of
from ..core.catalog.api import areas_of
from ..core.util import is_number, ms_of
from . import settings
from .closing import delete_later
from .prefs import images as image_prefs
from .obs_images import CATALOG_URL, IMAGE_FILE, IMAGE_ID, LEVEL, SATELLITE, SCENE_ID, file_name, image_layer, image_path
from . import image_group, local_copy_io
from .overviews_io import before_open, place_beside
from .pinned_layers import is_pinned, top_index
from .plan_layer import make_field, qdatetime

CATALOG = "satobs/catalog"
FEATURE = "satobs/feature"
SENSOR_AZIMUTH = "satobs/sensorAzimuth"
SENSOR_ELEVATION = "satobs/sensorElevation"
#: On a group of a record's images (add_record_layers): the record's id.
RECORD_GROUP = "satobs/recordGroup"

WGS84 = QgsCoordinateReferenceSystem("EPSG:4326")

#: What was found and opened beforehand for the opening going on in a thread (`.ahead`: open_ahead.Ahead), if any.
prepared = threading.local()

#: Decimals of the coordinates sent for a layer's geometry (about 1 cm).
_DECIMALS = 7


def _xy(p) -> list[float]:
    return [round(p.x(), _DECIMALS), round(p.y(), _DECIMALS)]


def layer_area(layer: Optional[QgsMapLayer], selected_only: bool = False) -> Optional[dict[str, Any]]:
    """
    A vector layer's geometry (its chosen features only, when asked) in WGS 84
    as an Esri shape to search the catalog over, as it is rather than its
    extent: polygons joined into one polygon `{"rings": …}`, lines into one
    polyline `{"paths": …}`, points as a multipoint `{"points": …}`. None
    without a vector layer or a feature with a geometry.
    """
    if layer is None or layer.type() != QgsMapLayer.LayerType.VectorLayer or not layer.isSpatial():
        return None
    kind = layer.geometryType()
    if kind not in (QgsWkbTypes.GeometryType.PolygonGeometry, QgsWkbTypes.GeometryType.LineGeometry, QgsWkbTypes.GeometryType.PointGeometry):
        return None
    transform = QgsCoordinateTransform(layer.crs(), WGS84, QgsProject.instance())
    features = layer.selectedFeatures() if selected_only else layer.getFeatures()
    geometries: list[QgsGeometry] = []
    for feature in features:
        g = QgsGeometry(feature.geometry())
        if g.isNull() or g.isEmpty():
            continue
        if QgsWkbTypes.isCurvedType(g.wkbType()):
            g.convertToStraightSegment()
        if layer.crs() != WGS84:
            try:
                g.transform(transform)
            except Exception:  # noqa: BLE001 (a feature outside the CRS's area: left out)
                continue
        if kind == QgsWkbTypes.GeometryType.PolygonGeometry and not g.isGeosValid():
            g = g.makeValid()
        geometries.append(g)
    return geometries_area(geometries, kind)


def geometries_area(geometries: Sequence[QgsGeometry], kind=None) -> Optional[dict[str, Any]]:
    """
    Geometries in WGS 84 as one Esri shape to search the catalog over (see
    `layer_area`): as `kind` (a QgsWkbTypes.GeometryType; None: the first
    geometry's), polygons joined into `{"rings": …}`, lines into
    `{"paths": …}`, points as `{"points": …}`; None for nothing to search over.
    """
    geometries = [g for g in geometries if g is not None and not g.isNull() and not g.isEmpty()]
    if not geometries:
        return None
    if kind is None:
        kind = geometries[0].type()
    if kind == QgsWkbTypes.GeometryType.PointGeometry:
        points = [_xy(v) for g in geometries for v in g.vertices()]
        return {"points": points} if points else None
    joined = QgsGeometry.unaryUnion(geometries) if len(geometries) > 1 else geometries[0]
    if joined.isNull() or joined.isEmpty():
        return None
    if kind == QgsWkbTypes.GeometryType.LineGeometry:
        lines = joined.asMultiPolyline() if joined.isMultipart() else [joined.asPolyline()]
        paths = [[_xy(p) for p in line] for line in lines if len(line) >= 2]
        return {"paths": paths} if paths else None
    # A union can give a collection (polygons with stray lines): only its polygons count.
    parts = []
    for part in joined.asGeometryCollection() if joined.isMultipart() else [joined]:
        if part.type() == QgsWkbTypes.GeometryType.PolygonGeometry:
            parts += part.asMultiPolygon() if part.isMultipart() else [part.asPolygon()]
    polygons = [[[_xy(p) for p in ring] for ring in polygon] for polygon in parts if polygon]
    areas = areas_of([], polygons)
    return {"rings": areas[0]["rings"]} if areas else None


def _signed_area(ring: Sequence[Sequence[float]]) -> float:
    return sum(ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1] for i in range(len(ring) - 1)) / 2


def footprint(geometry: Optional[dict[str, Any]]) -> Optional[QgsGeometry]:
    """
    An Esri polygon (WGS 84; outer rings clockwise, holes anticlockwise) as a QGIS geometry (a multipolygon); None
    without one. Outer rings that overlap (a record's footprint of several images or scenes) are one area, their
    union (tsudo 2026-12-09 「重なっている部分はユニオンとして、1つの大きなポリゴンとすること」: made valid as one
    multipolygon, the overlap became a hole).
    """
    if not isinstance(geometry, dict):
        return None
    rings = geometry.get("rings")
    if not rings:
        if all(is_number(geometry.get(k)) for k in ("xmin", "ymin", "xmax", "ymax")):
            x0, y0, x1, y1 = geometry["xmin"], geometry["ymin"], geometry["xmax"], geometry["ymax"]
            rings = [[[x0, y0], [x0, y1], [x1, y1], [x1, y0], [x0, y0]]]
        else:
            return None
    polygons: list[list[list[QgsPointXY]]] = []
    for ring in rings:
        if len(ring) < 3:
            continue
        points = [QgsPointXY(p[0], p[1]) for p in ring]
        if _signed_area(ring) <= 0 or not polygons:
            polygons.append([points])
        else:
            polygons[-1].append(points)
    if not polygons:
        return None
    parts = [p for polygon in polygons for p in _polygon_parts(QgsGeometry.fromPolygonXY(polygon))]
    if not parts:
        return None
    g = QgsGeometry.unaryUnion(parts) if len(parts) > 1 else parts[0]
    g = QgsGeometry.collectGeometry(_polygon_parts(g))
    if g.isNull() or g.isEmpty():
        return None
    if not g.isMultipart():
        g.convertToMultiType()
    return g


def _polygon_parts(g: QgsGeometry) -> list:
    """A geometry's polygons (made valid first; the stray lines and points a repair can leave out), each a geometry."""
    if g.isNull() or g.isEmpty():
        return []
    if not g.isGeosValid():
        g = g.makeValid()
    out = []
    for piece in g.asGeometryCollection() if g.isMultipart() else [g]:
        if piece.type() == QgsWkbTypes.GeometryType.PolygonGeometry and not piece.isEmpty():
            out += [QgsGeometry.fromPolygonXY(p) for p in (piece.asMultiPolygon() if piece.isMultipart() else [piece.asPolygon()])]
    return out


#: How much of the smaller footprint two must share to overlap (more than an edge's rounding).
OVERLAP_SHARE = 1e-6


def footprints_overlap(a: CatalogRecord, b: CatalogRecord) -> bool:
    """
    Whether two records' footprints share some area (結合ルール 「範囲が重なるシーンだけ」, core/image_join_rules.py):
    touching along an edge is not overlapping; a record without a footprint overlaps nothing.
    """
    ga, gb = footprint(a.geometry), footprint(b.geometry)
    if ga is None or gb is None or not ga.boundingBox().intersects(gb.boundingBox()):
        return False
    shared = ga.intersection(gb)
    if shared.isNull() or shared.isEmpty():
        return False
    return shared.area() > OVERLAP_SHARE * min(ga.area(), gb.area())


def union_rings(shapes: Sequence[Sequence]) -> list:
    """
    Footprints' rings (each footprint's, as an Esri polygon has them) as one area's: overlapping parts joined into one
    polygon, holes kept (footprint), as [[lon, lat], …] rings ([] without a polygon).
    """
    from .area_parts import rings_of

    geometries = [g for g in (footprint({"rings": [list(r) for r in rings]}) for rings in shapes if rings) if g is not None]
    if not geometries:
        return []
    return rings_of(QgsGeometry.unaryUnion(geometries) if len(geometries) > 1 else geometries[0])


def listed_record(record: CatalogRecord):
    """A record as an image of 観測記録 without its file (core listed_image), its footprint's overlapping parts joined."""
    import dataclasses

    from ..core.catalog.api import listed_image

    image = listed_image(record)
    if image is None or not image.rings:
        return image
    return dataclasses.replace(image, rings=union_rings([image.rings]) or None)


def _distance_area() -> QgsDistanceArea:
    d = QgsDistanceArea()
    d.setSourceCrs(WGS84, QgsProject.instance().transformContext())
    d.setEllipsoid("EPSG:7030")
    return d


def overlap_measure(reference: Optional[QgsGeometry]) -> Callable[[CatalogRecord], Optional[float]]:
    """The share of `reference` (geodesic area) each record's footprint covers; None when it cannot be measured."""
    if reference is None or reference.isEmpty():
        return lambda record: None
    measure = _distance_area()
    own = measure.measureArea(reference)

    def overlap_of(record: CatalogRecord) -> Optional[float]:
        g = footprint(record.geometry)
        if g is None or not own > 0:
            return None
        try:
            return min(1.0, measure.measureArea(reference.intersection(g)) / own)
        except Exception:  # noqa: BLE001 (a footprint GEOS cannot intersect is not measured)
            return None

    return overlap_of


class Cancelled(Exception):
    """The person did not choose the folder of a local path (or none of a folder's images)."""


#: Asked which of a record's images to open (the record, their paths below its folder, whether more were left out): the chosen ones, None to open none.
ChooseImages = Callable[[CatalogRecord, list[str], bool], Optional[list[str]]]


@dataclass(frozen=True)
class RecordImages:
    """
    Where a record's images are: `place` (a URL or a path here) is the image
    itself, or, with `files`, the folder they are in (`files` their paths
    below it, `more` when some were left out).
    """
    place: str
    is_url: bool
    files: list[str] = field(default_factory=list)
    more: bool = False
    #: The path the catalog gives (for messages).
    given: str = ""


def scan_folder(folder: str, patterns: Sequence[str], find: Callable[..., FolderImages] = find_images,
                wait_before_dialog: float = 0.3) -> FolderImages:
    """
    The images of a folder, looked for off the main thread (a share with many
    sub-folders takes long): QGIS keeps answering, and after a moment a
    progress window offers to cancel (Cancelled). The look itself is bounded
    (core/catalog/images.py, #76).
    """
    from qgis.PyQt.QtCore import QCoreApplication, QEventLoop, Qt
    from qgis.PyQt.QtWidgets import QProgressDialog

    result: dict = {}
    stop = threading.Event()

    def run() -> None:
        try:
            result["found"] = find(folder, patterns, cancelled=stop.is_set)
        except Exception as error:  # noqa: BLE001 (raised again on the main thread)
            result["error"] = error

    worker = threading.Thread(target=run, name="satobs-folder-scan", daemon=True)
    worker.start()
    worker.join(wait_before_dialog)
    dialog = None
    try:
        while worker.is_alive():
            if dialog is None:
                dialog = QProgressDialog(f"フォルダ「{folder}」の画像を検索中…", "取消", 0, 0)
                dialog.setWindowTitle("画像の場所")
                dialog.setWindowModality(Qt.WindowModality.ApplicationModal)
                dialog.setMinimumDuration(0)
                dialog.show()
            QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 50)
            if dialog.wasCanceled():
                # The look stops at its next folder; nothing waits for it.
                stop.set()
                raise Cancelled()
            worker.join(0.05)
    finally:
        if dialog is not None:
            dialog.close()
            delete_later(dialog)
    if "error" in result:
        raise result["error"]
    found = result["found"]
    if found.stopped == "取消":
        raise Cancelled()
    return found


def locate_record(record: CatalogRecord, catalog: CatalogConfig, mappings: Sequence[PathMapping | PathRewrite],
                  choose_folder: Callable[[PathMapping], Optional[str]], names=None,
                  scan: Callable[[str, Sequence[str]], FolderImages] = scan_folder) -> RecordImages:
    """
    Where a record's images are: a URL, a local path as it is, under a
    mapping's URL, or in the folder chosen for its prefix (asked through
    `choose_folder` the first time). A local folder's images are the files
    below it matching the catalog's `imagePatterns` for the record's sensor
    (or for another name of it in `names`, the satellite name tables).
    Before all that, where the rewrites of `pathMappings` (`pattern` / `to`)
    take the path: the first place that is there (a folder: with images)
    wins (with `overviewsBeside`, its images' .ovr go beside them:
    overviews_io.place_beside); when none is, the path goes on as written.
    `scan` looks through a folder (scan_folder: with a progress window after
    a moment).
    Raises PathError with the reason, Cancelled when no folder was chosen.
    """
    source = record.source
    if source is None:
        raise PathError(f"{record.id or '画像'} の画像の場所が不明", code="E501")
    tried: list[str] = []
    for rewrite, target in rewrites_of(mappings, source.value):
        if not os.path.exists(target):
            tried.append(f"{target} なし")
            continue
        try:
            found = _local_images(record, catalog, target, target, names, scan)
        except PathError:
            tried.append(f"{target} に画像なし")
            continue
        if rewrite.overviews_beside:
            # Its images' .ovr go beside them (`overviewsBeside`), for whoever opens them there.
            place_beside(target)
        # Its images copied to this PC wherever they are, or never (`localCopy`).
        local_copy_io.mark_place(target, rewrite.local_copy)
        return found
    try:
        return _as_written(record, catalog, mappings, choose_folder, names, scan)
    except PathError as e:
        if not tried:
            raise
        raise _also_tried(e, tried) from None


def _also_tried(error: PathError, tried: list[str]) -> PathError:
    """The error with where the rewrites of `pathMappings` were looked for too (the person's own folders: on the screen)."""
    return PathError(f"{error.message}（読み替え先も: {'、'.join(tried)}）", code=error.code, detail=error.detail)


def _as_written(record: CatalogRecord, catalog: CatalogConfig, mappings: Sequence[PathMapping | PathRewrite],
                choose_folder: Callable[[PathMapping], Optional[str]], names, scan) -> RecordImages:
    """Where a record's images are by its path as the catalog writes it (see locate_record)."""
    source = record.source
    if source.kind == "url":
        url = source.value if not source.value.startswith("//") else "https:" + source.value
    else:
        url = _resolved(source.value, mappings, choose_folder).value
    is_url = url.lower().startswith(("http://", "https://"))
    if is_url:
        if re.split(r"[?#]", url)[0].endswith("/"):
            raise PathError(f"{record.id or '画像'} の場所がフォルダの URL で、一覧不可（管理者に連絡: pathMappings）", detail=url)
        return RecordImages(url, True, given=source.value)
    return _local_images(record, catalog, url, source.value, names, scan)


def _resolved(path: str, mappings: Sequence[PathMapping | PathRewrite], choose_folder: Callable[[PathMapping], Optional[str]]):
    """resolve_path, the folder of its prefix asked through `choose_folder` (and kept) when none was chosen on this computer yet."""
    resolved = resolve_path(path, mappings, image_prefs.path_folder)
    if resolved.kind == "folder":
        folder = choose_folder(resolved.mapping)
        if not folder:
            raise Cancelled()
        image_prefs.set_path_folder(resolved.mapping.prefix, folder)
        resolved = resolve_path(path, mappings, image_prefs.path_folder)
    return resolved


def local_path(path: str, mappings: Sequence[PathMapping | PathRewrite]) -> str:
    """
    Where a file's path written in a table (判読の練習's IMAGE_SOURCE) leads on this computer, as a catalog's
    paths do: the first rewrite of `pathMappings` that is there, else its prefix's URL or the folder chosen for it
    here (not asked for), else the path as written (a URL as it is).
    """
    if not path or re.match(r"^https?://", path, re.IGNORECASE):
        return path
    for _, target in rewrites_of(mappings, path):
        if os.path.exists(target):
            return target
    try:
        resolved = resolve_path(path, mappings, image_prefs.path_folder)
    except PathError:
        return path
    return resolved.value if resolved.kind in ("file", "url") and resolved.value else path


@dataclass(frozen=True)
class RecordFolder:
    """
    Where 「フォルダを開く」 takes a record: `folder` here, and `file` the image
    in it to show selected (None when the record's path is the folder itself).
    """
    folder: str
    file: Optional[str] = None
    #: Found through a rewrite of `pathMappings` (`pattern` / `to`).
    rewritten: bool = False


def record_folder(record: CatalogRecord, mappings: Sequence[PathMapping | PathRewrite],
                  choose_folder: Callable[[PathMapping], Optional[str]]) -> RecordFolder:
    """
    The folder of a record's image on this computer (「フォルダを開く」): where
    the first rewrite of `pathMappings` (`pattern` / `to`) takes its path when
    that is there, else the path as written (under the folder chosen for its
    prefix, asked through `choose_folder` the first time, as 「開く」). A path
    that is a folder is that folder; a file, the folder it is in. Nothing is
    looked through: a rewritten folder only has to be there (「開く」 also
    wants images in it). `//host/…` (a URL to 「開く」 when no rewrite takes
    it) is a share here. Raises PathError (an image at a URL, nothing there),
    Cancelled (no folder chosen).
    """
    source = record.source
    if source is None:
        raise PathError(f"{record.id or '画像'} の画像の場所が不明", code="E501")
    tried: list[str] = []
    for _, target in rewrites_of(mappings, source.value):
        if os.path.exists(target):
            return _folder_of(target, True)
        tried.append(f"{target} なし")
    try:
        if source.kind == "url":
            if source.value.startswith("//") and os.path.exists(source.value):
                return _folder_of(source.value, False)
            raise PathError(f"{record.id or '画像'} の画像は URL（{source.value}）。開けるフォルダなし", code="")
        resolved = _resolved(source.value, mappings, choose_folder)
        if resolved.kind == "url":
            raise PathError(f"{record.id or '画像'} の画像は URL（{resolved.value}）。開けるフォルダなし", code="", detail="pathMappings の url")
        return _folder_of(resolved.value, False)
    except PathError as e:
        if not tried:
            raise
        raise _also_tried(e, tried) from None


def _folder_of(path: str, rewritten: bool) -> RecordFolder:
    if os.path.isdir(path):
        return RecordFolder(path, None, rewritten)
    return RecordFolder(os.path.dirname(path.rstrip("/\\")) or path, path, rewritten)


def _local_images(record: CatalogRecord, catalog: CatalogConfig, path: str, given: str, names, scan=scan_folder) -> RecordImages:
    """The image at `path` here, or the images below it when it is a folder (PathError when it has none)."""
    if not os.path.isdir(path):
        return RecordImages(path, False, given=given)
    patterns = patterns_for(catalog.image_patterns, record.sensor, names)
    found = scan(path, patterns)
    if not found.files:
        why = [f"{' / '.join(patterns)} に一致するファイルなし。imagePatterns を確認"]
        if found.stopped:
            why.append(found.stopped)
        if found.unreadable:
            why.append(f"読み込み不可のフォルダ {found.unreadable} 件")
        raise PathError(f"{record.id or '画像'} のフォルダに画像なし（管理者に連絡: imagePatterns）", detail=f"{path}：{'・'.join(why)}")
    return RecordImages(path, False, found.files, found.more, given=given)


def open_record(record: CatalogRecord, catalog: CatalogConfig, mappings: Sequence[PathMapping | PathRewrite],
                choose_folder: Callable[[PathMapping], Optional[str]],
                choose_images: Optional[ChooseImages] = None,
                problems: Optional[list[str]] = None, names=None) -> list[QgsRasterLayer]:
    """
    The images of a record as raster layers (not yet in the project; see
    add_record_layers): one for an image, or those of a folder's images
    chosen through `choose_images` (all without it). A URL is read through
    /vsicurl/ with the authentication chosen for its server. Raises
    PathError with the reason when none can be opened (the reasons of those
    that cannot, beside others that can, go to `problems`), Cancelled when no
    folder or image was chosen.
    """
    ahead = getattr(prepared, "ahead", None)
    where = (ahead.place(record) if ahead is not None else None) or locate_record(record, catalog, mappings, choose_folder, names)
    files = where.files
    if choose_images is not None and (len(files) > 1 or where.more):
        chosen = ahead.choice(record) if ahead is not None else None
        if chosen is None:
            chosen = choose_images(record, list(files), where.more)
        if not chosen:
            raise Cancelled()
        files = [f for f in files if f in set(chosen)]
    return open_located(record, catalog, where, files, problems)


def open_joined(join: Any, records: Sequence[CatalogRecord], catalog: CatalogConfig, mappings: Sequence[PathMapping | PathRewrite],
                choose_folder: Callable[[PathMapping], Optional[str]], choose_images: Optional[ChooseImages] = None,
                problems: Optional[list[str]] = None, names=None) -> list[QgsRasterLayer]:
    """
    A joined image's scenes (結合画像, core/image_joins.py) as raster layers, each scene's as open_record opens it,
    marked as the joined image's (mark_scene). Those of a scene that cannot be opened beside others that can: the
    reason in `problems`; PathError when none can, Cancelled when a choice was cancelled.
    """
    by_id = {(r.id or "").strip(): r for r in records}
    layers: list = []
    failed: list[str] = []
    for scene in join.scenes:
        record = by_id.get(scene)
        if record is None:
            failed.append(f"{scene} が画像カタログになし")
            continue
        try:
            opened = open_record(record, catalog, mappings, choose_folder, choose_images, problems, names)
        except PathError as error:
            failed.append(str(error))
            continue
        for layer in opened:
            mark_scene(layer, join.id, record.id)
        layers += opened
    if not layers:
        raise PathError(f"{join.id} の結合画像の読み込みに失敗（{' / '.join(failed[:3])}）", code="E503")
    if failed and problems is not None:
        problems.append(f"{join.id} の結合画像のうち読み込みに失敗したシーンあり（{' / '.join(failed[:3])}）")
    return layers


def mark_scene(layer: QgsMapLayer, join_id: str, scene: str) -> None:
    """
    A scene's layer made a joined image's: the joined image's id as its image id (one image in 観測記録), its scene's
    own id, and its file named after its scene (IMAGE_FILE 「scene id/file」: the records' pixels are that file's).
    """
    file = str(layer.customProperty(IMAGE_FILE) or "") or file_name(layer)
    layer.setCustomProperty(IMAGE_ID, join_id)
    layer.setCustomProperty(SCENE_ID, scene)
    layer.setCustomProperty(IMAGE_FILE, f"{scene}/{file}")
    if layer.name() != scene:
        layer.setName(f"{scene} {layer.name()}")


def record_files(record: CatalogRecord, catalog: CatalogConfig, mappings: Sequence[PathMapping | PathRewrite], names=None,
                 cancelled: Optional[Callable[[], bool]] = None) -> RecordImages:
    """
    Where a record's images are, for a worker thread (新着画像のカードの「画像ファイル」):
    no window, a folder not chosen yet for its path's prefix is a PathError.
    """
    def no_folder(mapping: PathMapping) -> Optional[str]:
        raise PathError(f"{mapping.prefix} の画像のフォルダが未選択。「開く」で選択")

    return locate_record(record, catalog, mappings, no_folder, names,
                         scan=lambda folder, patterns: find_images(folder, patterns, cancelled=cancelled))


def open_located(record: CatalogRecord, catalog: CatalogConfig, where: RecordImages, files: Optional[Sequence[str]] = None,
                 problems: Optional[list[str]] = None, keep: bool = True) -> list[QgsRasterLayer]:
    """
    The images of a record found already (locate_record) as raster layers:
    the image itself, or `files` of its folder (all when None). See open_record.
    `keep`: the image kept in 開いた画像の履歴 (not for layers a script makes, plugin.api.catalog).
    """
    if not where.files:
        url = where.place
        name = record.id or url.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
        layer = layer_at(url, name, record, where.is_url)
        if not layer.isValid():
            raise PathError(f"{record.id or name} の画像の読み込みに失敗", code="E503", detail=url if where.is_url else where.given)
        remember(layer, record, catalog)
        if keep:
            keep_opened(record, catalog, where, [])
        return [layer]
    files = list(where.files) if files is None else list(files)
    layers, failed = [], []
    for rel in files:
        # One image: named as the record (its image id, as 観測記録 calls it); several: by their paths, in the record's group.
        name = rel if len(files) > 1 or not record.id else record.id
        layer = layer_at(path_in(where, rel), name, record)
        if not layer.isValid():
            failed.append(rel)
            continue
        remember(layer, record, catalog, rel)
        layers.append(layer)
    if layers and keep:
        keep_opened(record, catalog, where, [f for f in files if f not in failed])
    if failed:
        error = PathError(f"{record.id or '画像'} の画像の読み込みに失敗（{'、'.join(failed[:5])}{' ほか' if len(failed) > 5 else ''}）",
                          code="E503", detail=where.place)
        if not layers:
            raise error
        if problems is not None:
            problems.append(str(error))
    return layers


def path_in(where: RecordImages, rel: str) -> str:
    """The path of one of a folder's images (`rel` below it, as RecordImages.files)."""
    return os.path.join(where.place, *rel.split("/"))


def layer_at(path: str, name: str, record: CatalogRecord, is_url: bool = False) -> QgsRasterLayer:
    """
    A record's image at `path` (or URL) as a raster layer, valid or not: as opened beforehand in a thread
    (open_ahead.py), else opened here and now; its copy on this PC when there is one.
    """
    ahead = getattr(prepared, "ahead", None)
    made = ahead.take(path) if ahead is not None else None
    if made is not None:
        made.setName(name)
        return made
    copy = None if is_url else _copy_of(path)
    if not is_url and not copy:
        before_open(path)
    layer = image_layer(copy or path, name, image_id=record.id or None, time=ms_of(record.acquired),
                        authcfg=settings.auth_for(path) if is_url else None)
    if copy and layer.isValid():
        layer.setCustomProperty(local_copy_io.ORIGINAL, path)
    return layer


def _copy_of(path: str) -> Optional[str]:
    """The COG (localCopy.cog) or copy (localCopy) of an image on this PC made before, opened instead of the image, else None."""
    from . import cog_io

    try:
        return cog_io.cog_of(path) or (local_copy_io.copy_of(path) if local_copy_io.wanted(path) else None)
    except OSError:
        return None


_opened: Optional[OpenedImages] = None


def opened_images() -> OpenedImages:
    """開いた画像の履歴 of this computer (core/catalog/opened.py), read once."""
    global _opened
    path = settings.opened_images_path()
    if _opened is None or _opened.path != path:
        _opened = OpenedImages(path)
    return _opened


def keep_opened(record: CatalogRecord, catalog: CatalogConfig, where: RecordImages, files: Sequence[str]) -> None:
    """Keeps an image opened in 開いた画像の履歴 (one with an image id only; never stops the opening)."""
    if not record.id:
        return
    try:
        opened_images().add(OpenedImage(
            image_id=record.id, catalog_url=catalog.url, catalog_label=catalog.label, place=where.place, is_url=where.is_url,
            given=where.given or "", files=list(where.files), opened=list(files), feature=record.feature(),
            acquired=ms_of(record.acquired), sensor=record.sensor or ""))
    except Exception:  # noqa: BLE001 (the list is a convenience)
        pass


def located_again(entry: OpenedImage) -> RecordImages:
    """Where an image of 開いた画像の履歴 was found (its folder's files as they were then)."""
    return RecordImages(entry.place, entry.is_url, list(entry.files), False, given=entry.given)


def add_record_layers(layers: Sequence[QgsMapLayer], record: CatalogRecord, project: Optional[QgsProject] = None) -> None:
    """
    Adds a record's layers to the project at the top of the layer tree (just
    below the pinned ones): one as it is, several in a group of the record's
    id. Always at the top level, not in the group chosen in the layer list
    (tsudo 2026-11-23: an image opened from 観測記録 while a group was chosen
    went into that group). The (first) layer is then the one chosen in the
    layer list, as QGIS does for a layer it adds itself: the 観測記録 dock
    follows it to the image just opened. Several: their group is chosen
    after it (tsudo 2026-12-08, image_group: 画像補正 and 位置ずらし take
    all of them).
    """
    project = project or QgsProject.instance()
    if layers:
        # (A layer reading its copy on this PC, localCopy: the image on the share.)
        audit.record("open", "image", record.id or layers[0].name(), count=len(layers),
                     detail={"files": [image_path(layer) or layer.source() for layer in layers]})
    root = project.layerTreeRoot()
    if len(layers) <= 1:
        for layer in layers:
            project.addMapLayer(layer, False)
            root.insertLayer(top_index(root), layer)
    else:
        group = root.insertGroup(top_index(root), record.id or layers[0].name())
        group.setCustomProperty(RECORD_GROUP, record.id or "")
        for layer in layers:
            project.addMapLayer(layer, False)
            group.addLayer(layer)
    if layers and project is QgsProject.instance():
        _choose(layers)


def already_open(layers: Sequence[QgsMapLayer], project: Optional[QgsProject] = None) -> tuple[list, list]:
    """
    The layers just made for a catalog image split into (new, open): a file
    of that image already open is chosen again instead of being added twice
    (操作性点検 3, tsudo 2026-11-23: the same image opened again became one
    image of 「2 ファイル」 in 観測記録). `open` holds the project's layers of
    those files (moved by 位置ずらし, a complex SAR image converted: the same
    file); a folder record opened again with other files adds those.
    """
    project = project or QgsProject.instance()

    def key(layer: QgsMapLayer) -> tuple[str, str]:
        return str(layer.customProperty(IMAGE_ID) or ""), image_path(layer)

    there = {key(layer): layer for layer in project.mapLayers().values() if layer.customProperty(IMAGE_ID)}
    new, found = [], []
    for layer in layers:
        same = there.get(key(layer)) if layer.customProperty(IMAGE_ID) else None
        (found if same is not None else new).append(same if same is not None else layer)
    return new, found


def add_or_choose(layers: Sequence[QgsMapLayer], record: CatalogRecord, project: Optional[QgsProject] = None) -> tuple[list, list]:
    """
    add_record_layers for the files not open yet; an image whose files are all
    open already is chosen instead (操作性点検 3: the catalog's 開く, 最近開いた
    画像, 新着・通知 and イベント open an image this way). (added, open).
    """
    new, there = already_open(layers, project)
    if there and not new:
        choose_open(there)
    add_record_layers(new, record, project)
    tell_opened(new)
    return new, there


#: Told of each image MIKAGE opened (tell_opened): 外部ソフトとの連携 (external_auto.py).
opened_listeners: list[Callable[[Sequence[QgsMapLayer]], None]] = []


def tell_opened(layers: Sequence[QgsMapLayer]) -> None:
    """An image's new layers, just added to the project, said to `opened_listeners` (never stops the opening)."""
    for listener in list(opened_listeners) if layers else []:
        try:
            listener(layers)
        except Exception:  # noqa: BLE001 (as a slot's error: told, the image still opens)
            sys.excepthook(*sys.exc_info())


def choose_open(layers: Sequence[QgsMapLayer]) -> None:
    """An image already open chosen again (as add_record_layers chooses one just added: its group when it has one)."""
    if layers:
        _choose(layers)


def _choose(layers: Sequence[QgsMapLayer]) -> None:
    """
    An image's layers chosen in QGIS's layer list: the first, then the group
    that stands for them when they are in one of their own (image_group.choose).
    QGIS chooses a layer it adds to the list itself; one added with
    addMapLayer(layer, False) and put in the tree by hand is not (since
    2026-11-23 the image opened stayed unchosen, and the 観測記録 dock stayed
    on the image before).
    """
    try:
        from qgis.utils import iface
    except ImportError:
        return
    image_group.choose(iface, layers)


def layers_extent(layers: Sequence[QgsMapLayer], crs: QgsCoordinateReferenceSystem,
                  project: Optional[QgsProject] = None) -> Optional[QgsRectangle]:
    """
    The box around the layers' extents in `crs` (the map's, for 「開いた画像へ
    移動」): each from its own CRS (one without a CRS as it is, the way QGIS
    draws it). None when none has an extent that can be shown there.
    """
    project = project or QgsProject.instance()
    box: Optional[QgsRectangle] = None
    for layer in layers:
        extent = QgsRectangle(layer.extent())
        if extent.isNull() or not extent.isFinite():
            continue
        if layer.crs().isValid() and crs.isValid() and layer.crs() != crs:
            try:
                extent = QgsCoordinateTransform(layer.crs(), crs, project).transformBoundingBox(extent)
            except Exception:  # noqa: BLE001 (QgsCsException: outside what the map's CRS can show)
                continue
            if extent.isNull() or not extent.isFinite():
                continue
        if box is None:
            box = extent
        else:
            box.combineExtentWith(extent)
    return box


def close_layers(layer_ids: Sequence[str], project: Optional[QgsProject] = None) -> int:
    """
    Takes images opened from the catalog out of the project (「前の画像を
    閉じる」): the layers still there, their images' AI results with them
    (tsudo 2026-11-26 「AI 結果レイヤーがある場合は、それも」: results_of_closed),
    and the groups those were in once that left them empty (「グループレイヤー
    も」: a record's group, one the image was put in by hand, the groups
    above those once empty; never a pinned one, nor one where anything else
    is left). How many image layers went.
    """
    project = project or QgsProject.instance()
    root = project.layerTreeRoot()
    there = [i for i in dict.fromkeys(layer_ids) if project.mapLayer(i) is not None]
    if not there:
        return 0
    going = there + results_of_closed(there, project)
    groups: list[QgsLayerTreeGroup] = []
    for layer_id in going:
        node = root.findLayer(layer_id)
        parent = node.parent() if node is not None else None
        if isinstance(parent, QgsLayerTreeGroup) and parent is not root and not any(parent is g for g in groups):
            groups.append(parent)
    project.removeMapLayers(going)
    drop_emptied(groups, root)
    return len(there)


def image_id_of(layer: QgsMapLayer) -> str:
    """The id an image layer goes by (observed_image's: the catalog's, else the file name), as its AI results name it."""
    return str(layer.customProperty(IMAGE_ID) or "") or file_name(layer)


def images_closed(layer_ids: Sequence[str], project: Optional[QgsProject] = None) -> set[str]:
    """The ids of the images of these layers that no other image layer left open shows (all of their layers go)."""
    project = project or QgsProject.instance()
    closing = set(layer_ids)
    layers = list(project.mapLayers().values())
    images = {image_id_of(layer) for layer in layers if layer.id() in closing} - {""}
    if images:
        images -= {image_id_of(layer) for layer in layers if isinstance(layer, QgsRasterLayer) and layer.id() not in closing}
    return images


def results_of_closed(layer_ids: Sequence[str], project: Optional[QgsProject] = None, detections: bool = True) -> list[str]:
    """
    The AI results that go with images closed (「前の画像を閉じる」): the
    layers 観測記録 draws for them (external AI results, fetched
    again when the image opens again) and, with `detections`, the plugin's
    「物体検出（AI）」 layers of those images only. Not while another layer of
    the same image stays open, not a layer with changes not saved yet, not
    one with results of other images too; other AI layers (AI 抽出, 分類,
    変化抽出) are not results of the dock's and stay.
    """
    from .ai_results_io import RESULTS_OF
    from .detection_results import image_ids_of, is_detection_layer

    project = project or QgsProject.instance()
    closing = set(layer_ids)
    images = images_closed(layer_ids, project)
    if not images:
        return []
    out = []
    for layer in project.mapLayers().values():
        if layer.id() in closing or not isinstance(layer, QgsVectorLayer):
            continue
        if layer.isEditable() and layer.isModified():
            continue
        of = layer.customProperty(RESULTS_OF)
        if of is not None:
            if str(of) in images:
                out.append(layer.id())
        elif detections and is_detection_layer(layer):
            ids = image_ids_of(layer)
            if ids and set(ids) <= images:
                out.append(layer.id())
    return out


def drop_emptied(groups: Sequence[QgsLayerTreeGroup], root: QgsLayerTreeGroup) -> None:
    """
    Takes out the groups left empty (their layers just removed), and then the
    groups above them left empty; a pinned group (「一番上に固定」) stays.
    """
    gone: list[QgsLayerTreeGroup] = []
    for group in groups:
        while group is not root and not any(group is g for g in gone) and not group.children() and not is_pinned(group):
            parent = group.parent()
            if parent is None:
                break
            gone.append(group)
            parent.removeChildNode(group)
            if not isinstance(parent, QgsLayerTreeGroup):
                break
            group = parent


def remember(layer: QgsMapLayer, record: CatalogRecord, catalog: CatalogConfig, file: Optional[str] = None) -> None:
    """Puts what the catalog says of an image on its layer (custom properties and metadata; `file` the image's path below the record's folder)."""
    if record.id:
        layer.setCustomProperty(IMAGE_ID, record.id)
    if file:
        layer.setCustomProperty(IMAGE_FILE, file)
    if (record.sensor or "").strip():
        # The records' 衛星名 (obs_images.image_satellite).
        layer.setCustomProperty(SATELLITE, record.sensor.strip())
    if record.level:
        # The records' 機密区分 and the screen's (obs_images.image_level).
        layer.setCustomProperty(LEVEL, record.level)
    layer.setCustomProperty(CATALOG, catalog.label)
    layer.setCustomProperty(CATALOG_URL, catalog.url)
    layer.setCustomProperty(FEATURE, json.dumps(record.feature(), ensure_ascii=False))
    view = sensor_view_of(record, catalog)
    if view:
        layer.setCustomProperty(SENSOR_AZIMUTH, view["azimuth"])
        layer.setCustomProperty(SENSOR_ELEVATION, view["elevation"])
    metadata = layer.metadata() if hasattr(layer, "metadata") else QgsLayerMetadata()
    metadata.setTitle(f"{record.id} {file}".strip() if file else record.id or layer.name())
    metadata.setAbstract("\n".join(f"{k}: {v}" for k, v in catalog_info(record, catalog)))
    metadata.addKeywords("画像カタログ", [catalog.label])
    layer.setMetadata(metadata)


def record_of_layer(layer: QgsMapLayer, catalogs: Sequence[CatalogConfig]) -> Optional[tuple[CatalogRecord, CatalogConfig]]:
    """The catalog record a layer was opened from, with its catalog (the settings file's of the same URL); None for other layers."""
    text = layer.customProperty(FEATURE)
    url = layer.customProperty(CATALOG_URL)
    if not text or not url:
        return None
    catalog = next((c for c in catalogs if c.url == url), None)
    if catalog is None:
        return None
    try:
        feature = json.loads(text)
    except (TypeError, ValueError):
        return None
    return record_of(feature, catalog), catalog


def _kind_of(values: list[Any], field_type: Optional[str]) -> str:
    if field_type in ("esriFieldTypeDate", "esriFieldTypeTimestampOffset"):
        return "date"
    present = [v for v in values if v is not None and v != ""]
    if present and all(isinstance(v, bool) or (isinstance(v, int) and abs(v) < 2 ** 31) for v in present):
        return "integer"
    if present and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in present):
        return "double"
    return "string"


def results_layer(records: Sequence[CatalogRecord], catalog: CatalogConfig, types: dict[str, str], name: str) -> QgsVectorLayer:
    """
    The listed images as a memory layer (WGS 84): their footprints with every
    attribute, the acquisition time driving the temporal controller.
    """
    layer = QgsVectorLayer("MultiPolygon?crs=EPSG:4326", name, "memory")
    names: list[str] = []
    for r in records:
        for k in r.attributes:
            if k not in names:
                names.append(k)
    kinds = {n: _kind_of([r.attributes.get(n) for r in records], types.get(n)) for n in names}
    acquired = catalog.fields.get("acquired")
    if acquired and acquired in kinds and kinds[acquired] != "date":
        # Text or numbers of times: kept as they are, with the time beside them for the controller.
        names.append("acquired_time")
        kinds["acquired_time"] = "date"
    fields = QgsFields()
    for n in names:
        fields.append(make_field(n, kinds[n]))
    provider = layer.dataProvider()
    provider.addAttributes(fields.toList())
    layer.updateFields()
    features = []
    for r in records:
        feature = QgsFeature(layer.fields())
        g = footprint(r.geometry)
        if g is not None:
            feature.setGeometry(g)
        values = []
        for n in names:
            v = r.acquired if n == "acquired_time" else r.attributes.get(n)
            if kinds[n] == "date":
                t = ms_of(v)
                values.append(qdatetime(t) if t is not None else None)
            elif kinds[n] == "string":
                values.append(None if v is None else str(v))
            else:
                values.append(None if v is None or (isinstance(v, float) and math.isnan(v)) else v)
        feature.setAttributes(values)
        features.append(feature)
    provider.addFeatures(features)
    layer.updateExtents()
    time_field = "acquired_time" if "acquired_time" in kinds else acquired if acquired in kinds else None
    if time_field:
        temporal = layer.temporalProperties()
        temporal.setIsActive(True)
        temporal.setMode(QgsVectorLayerTemporalProperties.TemporalMode.ModeFeatureDateTimeInstantFromField)
        temporal.setStartField(time_field)
    return layer
