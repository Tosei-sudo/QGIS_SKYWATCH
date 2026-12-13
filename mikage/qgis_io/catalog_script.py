"""
画像カタログのスクリプト用 API (`plugin.api.catalog`; tsudo 2026-12-11: 「AI用ポリゴンエクスポートツール、大量の
画像をまず開くのが大変だから、スクリプト化したい」 → 「QGIS内で、まず画像カタログに対するAPIを作ろう。そのあとの
つなぎこみは色々やれるようにこっちでやるよ」): the image catalogs for the Python console and Processing scripts,
without the dock's screen.

- `search(...)`: the conditions as arguments (CatalogSearch's names), every page read (or `limit`), every catalog
  at once when none is named (as 「すべてのカタログ」: a group's versions of an image as one).
- `records_by_ids(ids)`: images by their ids, each from the first catalog that has it (a group's version with files
  first, as 「画像 ID で開く」).
- `images(records)`: the images as 観測記録 knows them (a joined image's scenes as one image), each with where its
  files are on this computer (`pathMappings`, a folder's `imagePatterns`); no window: an image whose place cannot be
  found (a folder not chosen here yet for its prefix) has its `problem`.
- `raster_info(...)`: what GDAL reads of a file's head (size, bands, its CRS and how it places itself, footprint),
  no pixels read and nothing added to the map.
- `layers(images)`: raster layers of the images not added to the project, marked as the catalog marks the images it
  opens (画像 ID, IMAGE_FILE, catalog, feature…): Processing tools (観測記録をピクセル座標で書き出す) take them.

What asks the servers or looks through folders runs in a task: called on the main thread (the Python console) it
waits for it with QGIS still answering, and gives the result (CatalogScriptError when it failed or was cancelled in
the status bar); with `then` it gives the task at once and calls `then(result)` (or `failed(message)`) on the main
thread when it is done. Off the main thread (inside a Processing algorithm, a task of the script's own) it runs there.
"""
from __future__ import annotations

import math
import os
import re
from datetime import datetime
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Sequence, Union

from osgeo import gdal

from qgis.core import (
    Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry, QgsMapLayer, QgsMessageLog, QgsProject,
    QgsRectangle, QgsReferencedGeometry, QgsReferencedRectangle, QgsVectorLayer, QgsWkbTypes,
)
from qgis.PyQt.QtCore import QEventLoop

from ..core.catalog.api import (
    ALL_LABEL, SENSOR_SEPARATOR, CatalogConfig, CatalogLayerInfo, CatalogRecord, CatalogSearch, PathError, areas_of,
    catalog_entries, lookup_order, merge_records, read_catalog_layer, records_by_ids, search_catalog, sort_records, unmet,
)
from ..core.shapes import as_rings, polygons_of
from . import tasks
from .catalog_io import WGS84, RecordImages, geometries_area, layer_area, mark_scene, open_located, record_files
from .image_joins_io import head_of, keeper_of, units_of
from .network import on_main_thread
from .tasks import LOG_TAG, run_task

#: What a catalog can be named by: its label, its group's name, its URL, the CatalogConfig, or several of them.
CatalogChoice = Union[None, str, CatalogConfig, Sequence[Union[str, CatalogConfig]]]
#: The conditions `search` takes (CatalogSearch's fields).
CONDITIONS = tuple(CatalogSearch.__dataclass_fields__)
_PERIODS = ("acquired_from", "acquired_to", "registered_from", "registered_to", "system_registered_from", "system_registered_to")
#: How a period's bound may be written (core/catalog/query: a local day, or a day and a time).
_WHEN_FORMATS = ("%Y-%m-%d", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S")


def _when(text: str) -> bool:
    """Whether a period's bound is a day or a day and a time as the catalog's search reads them."""
    for f in _WHEN_FORMATS:
        try:
            datetime.strptime(text, f)
        except ValueError:
            continue
        return len(text) in (10, 16, 19)
    return False


class CatalogScriptError(RuntimeError):
    """A search, a lookup or a look for files that failed or was cancelled (its reason in Japanese, as the screens say it)."""


class Found(list):
    """
    What a search or a lookup read (a list of CatalogRecord, newest first for a search, in the order asked for a
    lookup), with `notes` (a catalog left out or failing among several, a service that gave only part) and `missing`
    (the ids not found, records_by_ids).
    """

    def __init__(self, records=(), notes: Sequence[str] = (), missing: Sequence[str] = ()):
        super().__init__(records)
        self.notes = list(notes)
        self.missing = list(missing)


@dataclass
class CatalogFile:
    """One file of an image: where it is opened here, and its name as 観測記録 keeps it (IMAGE_FILE)."""
    #: A path on this computer (or a share), or a URL.
    path: str
    #: As the records' IMAGE_FILE says: the path below the record's folder, a joined image's 「scene id/…」, else the file's name.
    file: str
    is_url: bool = False
    #: The scene (its catalog's image id) of a joined image's file; "" for an image of its own.
    scene: str = ""
    record: Optional[CatalogRecord] = field(default=None, repr=False)


@dataclass
class CatalogImage:
    """
    One image as 観測記録 knows it (its records' 画像 ID): a catalog record, or a joined image's scenes (結合画像), with
    its files found here. `problem`: why none of its files can be opened ("" when they can); `notes`: those of a
    joined image's scenes that cannot, beside others that can.
    """
    image_id: str
    record: CatalogRecord = field(repr=False)
    catalog: Optional[CatalogConfig] = field(default=None, repr=False)
    files: list[CatalogFile] = field(default_factory=list)
    #: The catalog records it is of (a joined image's scenes in order; else the record).
    scenes: list[CatalogRecord] = field(default_factory=list, repr=False)
    joined: bool = False
    problem: str = ""
    notes: list[str] = field(default_factory=list)
    #: Where each record's files were found (for `layers`).
    located: list[tuple] = field(default_factory=list, repr=False)

    @property
    def ok(self) -> bool:
        return bool(self.files) and not self.problem

    @property
    def paths(self) -> list[str]:
        return [f.path for f in self.files]


@dataclass
class RasterInfo:
    """What GDAL reads of an image file's head (no pixels): its size, bands, CRS and how the file places itself."""
    path: str
    #: The image (its 画像 ID) and the file's IMAGE_FILE, when it came from an image of the catalog.
    image_id: str = ""
    file: str = ""
    width: int = 0
    height: int = 0
    bands: int = 0
    #: GDAL's name of the first band's type (Byte, UInt16, CInt16…).
    data_type: str = ""
    #: The file's CRS (WKT; a file placed by GCPs: theirs; by RPC: WGS 84) and its EPSG code when it has one ("EPSG:32654").
    crs: str = ""
    crs_authid: str = ""
    #: How the file places itself: "geotransform", "gcps", "rpc", or "" (its pixels only).
    placed_by: str = ""
    geotransform: Optional[tuple] = None
    gcps: int = 0
    rpc: bool = False
    #: Its corners in WGS 84 ([lon, lat], top left, top right, bottom right, bottom left, closed) and their box
    #: (west, south, east, north); None when it places itself nowhere.
    footprint: Optional[list] = None
    bbox: Optional[tuple] = None
    #: The ground size of a pixel at the image's centre (m, across and down averaged); None unplaced.
    resolution_m: Optional[float] = None
    nodata: Optional[float] = None
    #: The first band's overviews (inside the file or in its .ovr).
    overviews: int = 0
    #: Why the file cannot be read ("" when it was).
    problem: str = ""


class _Here:
    """The task's stand-in when the work runs in the caller's own thread."""

    @staticmethod
    def isCanceled() -> bool:  # noqa: N802 (as QgsTask)
        feedback = tasks.current_feedback()
        return feedback is not None and feedback.isCanceled()

    def check(self) -> None:
        if self.isCanceled():
            raise tasks.Cancelled()

    def progress(self, percent: float) -> None:
        pass


def _call(description: str, work: Callable[[Any], Any], then: Optional[Callable[[Any], None]],
          failed: Optional[Callable[[str], None]]):
    """
    `work(task)` in a task (QGIS's status bar shows it, where it can be cancelled): on the main thread waited for
    (QGIS keeps answering) and its result given, or with `then` the task given at once; off the main thread run
    there (its errors raised; `then` called with the result before it is given back).
    """
    if not on_main_thread():
        # (A Processing algorithm, a thread of the script's own: no task of a thread that may end before it does.)
        result = work(_Here())
        if then is not None:
            then(result)
        return result
    if then is not None:
        def told(message: str) -> None:
            if failed is not None:
                failed(message)
            else:
                QgsMessageLog.logMessage(f"{description}: {message}", LOG_TAG, Qgis.MessageLevel.Warning)

        return run_task(description, work, then, told)
    if tasks.holding():  # (the plugin is starting: its tasks wait until it has)
        raise CatalogScriptError("QGIS とプラグインの起動中は使用不可（起動が終わってから実行）")
    loop = QEventLoop()
    got: dict = {}

    def done(result) -> None:
        got["result"] = result
        loop.quit()

    def fail(message: str) -> None:
        got["error"] = message
        loop.quit()

    run_task(description, work, done, fail)
    while not got:
        loop.exec()
    if "error" in got:
        raise CatalogScriptError(f"{description}に失敗: {got['error']}")
    return got["result"]


def _as_list(value, kind) -> list:
    """One of `kind`, or several (a list, a Found): as a list."""
    if value is None:
        return []
    if isinstance(value, kind):
        return [value]
    return list(value)


def _file_name(place: str) -> str:
    """A file's name as obs_images.file_name gives a layer of it (a URL's without its query)."""
    base = re.split(r"[?#]", re.sub(r"^/vsi\w+/", "", place))[0].rstrip("/\\")
    return os.path.basename(base.replace("\\", "/")) or place


# ---- GDAL (any thread) ----

def _metres(a: tuple, b: tuple) -> float:
    """The distance (m) between two places (lon, lat) on a sphere."""
    lon1, lat1, lon2, lat2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371008.8 * math.asin(min(1.0, math.sqrt(h)))


def read_raster(path: str, is_url: bool = False, image_id: str = "", file: str = "") -> RasterInfo:
    """
    What GDAL reads of a file's head (RasterInfo; its `problem` when it cannot be read). A URL is read through
    /vsicurl/ without signing in (a server asking for one: use `layers`, which QGIS signs in).
    """
    info = RasterInfo(path=path, image_id=image_id, file=file)
    source = f"/vsicurl/{path}" if is_url or re.match(r"^https?://", path, re.IGNORECASE) else path
    try:
        ds = gdal.Open(source)
    except RuntimeError as error:
        info.problem = f"読み込みに失敗: {error}"
        return info
    if ds is None:
        info.problem = "読み込みに失敗（GDAL が読み込み不可の形式か、ファイルなし）"
        return info
    try:
        info.width, info.height, info.bands = ds.RasterXSize, ds.RasterYSize, ds.RasterCount
        if ds.RasterCount:
            band = ds.GetRasterBand(1)
            info.data_type = gdal.GetDataTypeName(band.DataType) or ""
            info.nodata = band.GetNoDataValue()
            info.overviews = band.GetOverviewCount()
        gt = ds.GetGeoTransform(can_return_null=True)
        gcps = ds.GetGCPs() or ()
        rpc = ds.GetMetadata("RPC") or {}
        info.gcps, info.rpc = len(gcps), bool(rpc)
        if gt is not None and tuple(gt) != (0.0, 1.0, 0.0, 0.0, 0.0, 1.0):
            info.placed_by, info.geotransform, wkt = "geotransform", tuple(gt), ds.GetProjection() or ""
        elif gcps:
            info.placed_by, wkt = "gcps", ds.GetGCPProjection() or ""
        elif rpc:
            info.placed_by, wkt = "rpc", WGS84.toWkt()
        else:
            wkt = ""
        if wkt:
            crs = QgsCoordinateReferenceSystem.fromWkt(wkt)
            info.crs = wkt
            info.crs_authid = crs.authid() if crs.isValid() else ""
        if info.placed_by:
            _place(ds, info, rpc)
    finally:
        ds = None
    return info


def _place(ds, info: RasterInfo, rpc: dict) -> None:
    """The footprint, box and pixel size of a file that places itself (as GDAL warps it into WGS 84)."""
    options = ["DST_SRS=EPSG:4326"]
    if info.placed_by == "rpc" and rpc.get("HEIGHT_OFF"):
        # As QGIS asks (QgsGdalUtils::rpcAwareCreateTransformer).
        options.append(f"RPC_HEIGHT={str(rpc['HEIGHT_OFF']).split()[0]}")
    try:
        transformer = gdal.Transformer(ds, None, options)
    except RuntimeError:
        return
    if transformer is None:
        return

    def at(x: float, y: float) -> Optional[tuple]:
        try:
            ok, (lon, lat, _z) = transformer.TransformPoint(0, x, y, 0)
        except Exception:  # noqa: BLE001 (outside what the model reaches)
            return None
        return (lon, lat) if ok and math.isfinite(lon) and math.isfinite(lat) else None

    w, h = info.width, info.height
    corners = [at(0, 0), at(w, 0), at(w, h), at(0, h)]
    if None not in corners:
        ring = [[round(p[0], 8), round(p[1], 8)] for p in corners]
        info.footprint = ring + [list(ring[0])]
        lons, lats = [p[0] for p in corners], [p[1] for p in corners]
        info.bbox = (min(lons), min(lats), max(lons), max(lats))
    centre, right, down = at(w / 2, h / 2), at(w / 2 + 1, h / 2), at(w / 2, h / 2 + 1)
    if None not in (centre, right, down):
        info.resolution_m = (_metres(centre, right) + _metres(centre, down)) / 2


# ---- the API ----

class CatalogScript:
    """画像カタログのスクリプト用 API (`plugin.api.catalog`): see the module's text."""

    def __init__(self, context):
        self.context = context
        #: Each catalog layer's field types and paging, read once (by URL).
        self._layers: dict[str, CatalogLayerInfo] = {}

    # ---- the catalogs ----

    def catalogs(self) -> list[CatalogConfig]:
        """The settings file's image catalogs (`label`, `url`, `group`, `fields`…), the practice-only ones last."""
        config = self.context.config
        return [*config.image_catalogs, *config.practice_catalogs]

    def _named(self, name: Union[str, CatalogConfig]) -> list[CatalogConfig]:
        catalogs = self.catalogs()
        if isinstance(name, CatalogConfig):
            return [name]
        text = str(name).strip()
        if text == ALL_LABEL:
            return self._every()
        for test in (lambda c: c.label == text, lambda c: c.group == text, lambda c: c.url.rstrip("/") == text.rstrip("/")):
            found = [c for c in catalogs if test(c)]
            if found:
                return found
        labels = "・".join(dict.fromkeys(c.group or c.label for c in catalogs)) or "なし"
        raise ValueError(f"画像カタログ「{text}」なし（あるもの: {labels}）")

    def _every(self) -> list[CatalogConfig]:
        """The catalogs 「すべてのカタログ」 searches (not `crossSearch: false`; all of them when that leaves one entry)."""
        config = self.context.config
        entries = catalog_entries(config.image_catalogs)
        every = next((e for e in entries if e.kind == "all"), None)
        if every is not None:
            return list(every.catalogs)
        return list(entries[0].catalogs) if entries else []

    def _chosen(self, catalog: CatalogChoice) -> list[CatalogConfig]:
        if catalog is None:
            chosen = self._every()
        elif isinstance(catalog, (str, CatalogConfig)):
            chosen = self._named(catalog)
        else:
            chosen = [c for name in catalog for c in self._named(name)]
        chosen = list({id(c): c for c in chosen}.values())
        if not chosen:
            raise CatalogScriptError("画像カタログなし（管理者に連絡: imageCatalogs）")
        return chosen

    def _layer_of(self, client, catalog: CatalogConfig) -> CatalogLayerInfo:
        info = self._layers.get(catalog.url)
        if info is None:
            info = self._layers[catalog.url] = read_catalog_layer(client, catalog, None)
        return info

    # ---- searching ----

    def search(self, catalog: CatalogChoice = None, area: Any = None, *, selected_only: bool = False,
               crs: Optional[QgsCoordinateReferenceSystem] = None, limit: Optional[int] = None,
               then: Optional[Callable[[Found], None]] = None, failed: Optional[Callable[[str], None]] = None,
               **conditions) -> Found:
        """
        The images matching the conditions (newest first; every page read, at most `limit`), as a Found list of
        CatalogRecord. `conditions`: CatalogSearch's names (acquired_from / acquired_to 「2026-11-01」 or
        「2026-11-01 09:30」, registered_…, system_registered_…, sensor (a list, or 「、」 between), max_angle,
        azimuth_from / azimuth_to, keyword, where). `catalog`: a label, a group's name, a URL or several (None: as
        「すべてのカタログ」, a group's versions of an image as one). `area`: a vector layer (its selected features with
        `selected_only`), a QgsGeometry / QgsRectangle (in `crs`, WGS 84 when None; a referenced one in its own),
        WKT, [west, south, east, north] or a ring / rings of [lon, lat] (WGS 84), or an Esri shape; None anywhere.
        """
        search = self._conditions(conditions)
        box = self._area(area, selected_only, crs)
        if limit is not None and int(limit) <= 0:
            raise ValueError("limit は 1 以上（すべてなら None）")
        catalogs = self._chosen(catalog)
        client = self.context.esri()
        several = len(catalogs) > 1

        def work(task) -> Found:
            records: list = []
            notes: list[str] = []
            for c in catalogs:
                missing = unmet(c, search)
                if missing:
                    if not several:
                        raise CatalogScriptError(f"{c.label}: {'・'.join(missing)}の属性なし（この条件で検索不可）")
                    notes.append(f"{c.label}: {'・'.join(missing)}の属性がないため対象外")
                    continue
                try:
                    read, note = self._read_all(client, c, search, box, limit, task)
                except tasks.Cancelled:
                    raise
                except Exception as error:  # noqa: BLE001 (one catalog of several failing: the others go on)
                    if not several:
                        raise
                    notes.append(f"{c.label}: 検索に失敗（{error}）")
                    continue
                records += read
                if note:
                    notes.append(note)
            if several:
                records = sort_records(merge_records(records, catalogs), "acquired", True)
            if limit is not None:
                records = records[:int(limit)]
            return Found(records, notes)

        return _call("画像カタログの検索", work, then, failed)

    def _read_all(self, client, catalog: CatalogConfig, search: CatalogSearch, box, limit: Optional[int], task) -> tuple[list, str]:
        """Every image of one catalog matching (page after page, `maxResults` at a time), at most `limit`; a note."""
        layer = self._layer_of(client, catalog)
        out: list = []
        offset = 0
        total = None
        while True:
            task.check()
            result = search_catalog(client, catalog, layer, search, box, None, offset, task.isCanceled)
            out += result.records
            total = result.total if result.total is not None else total
            if result.next_offset is None or (limit is not None and len(out) >= int(limit)):
                break
            offset = result.next_offset
        note = ""
        if result.next_offset is None and total is not None and total > len(out) and (limit is None or len(out) < int(limit)):
            note = f"{catalog.label}: {total} 件中 {len(out)} 件だけ（サービスが続きを返さない）"
        return out, note

    @staticmethod
    def _conditions(conditions: dict) -> CatalogSearch:
        unknown = sorted(set(conditions) - set(CONDITIONS))
        if unknown:
            raise TypeError(f"検索の条件にない名前: {', '.join(unknown)}（使用可能な名前: {', '.join(CONDITIONS)}）")
        values = dict(conditions)
        sensor = values.get("sensor")
        if sensor is not None and not isinstance(sensor, str):
            values["sensor"] = SENSOR_SEPARATOR.join(str(s).strip() for s in sensor if str(s).strip())
        for key in _PERIODS:
            text = values.get(key)
            if text is None:
                values[key] = ""
                continue
            text = str(text).strip().replace("T", " ")
            if text and not _when(text):
                raise ValueError(f"{key} は 2026-11-01 か 2026-11-01 09:30 の形（{text}）")
            values[key] = text
        for key in ("max_angle", "azimuth_from", "azimuth_to"):
            if values.get(key) is not None:
                values[key] = float(values[key])
        for key in ("where", "keyword"):
            values[key] = str(values.get(key) or "")
        return CatalogSearch(**values)

    @staticmethod
    def _area(area: Any, selected_only: bool, crs: Optional[QgsCoordinateReferenceSystem]):
        """What to search over, as search_catalog takes it (a box or an Esri shape in WGS 84; None anywhere)."""
        if area is None:
            return None
        if isinstance(area, QgsMapLayer):
            if not isinstance(area, QgsVectorLayer):
                raise ValueError("範囲はベクターレイヤー（地物の形で検索）")
            shape = layer_area(area, selected_only)
            if shape is None:
                raise ValueError(f"「{area.name()}」に{'選択した' if selected_only else '形のある'}地物なし")
            return shape
        if isinstance(area, dict):
            return area
        source = crs if crs is not None else WGS84
        if isinstance(area, (QgsReferencedRectangle, QgsReferencedGeometry)):
            source = area.crs() if area.crs().isValid() else source
        if isinstance(area, str):
            geometry = QgsGeometry.fromWkt(area)
            if geometry.isNull():
                raise ValueError(f"範囲の WKT が読み込み不可: {area[:80]}")
        elif isinstance(area, QgsRectangle):
            geometry = QgsGeometry.fromRect(area)
        elif isinstance(area, QgsGeometry):
            geometry = QgsGeometry(area)
        elif len(area) == 4 and all(isinstance(v, (int, float)) for v in area):
            if crs is None or crs == WGS84:
                return [float(v) for v in area]
            geometry = QgsGeometry.fromRect(QgsRectangle(*[float(v) for v in area]))
        else:
            rings = as_rings(area)
            if not rings:
                raise ValueError("範囲の形が読み込み不可（[西, 南, 東, 北]、[[経度, 緯度], …] の輪、その一覧のどれか）")
            return areas_of([], polygons_of(rings))[0]
        if source != WGS84:
            geometry.transform(QgsCoordinateTransform(source, WGS84, QgsProject.instance()))
        if QgsWkbTypes.isCurvedType(geometry.wkbType()):
            geometry.convertToStraightSegment()
        if geometry.type() == QgsWkbTypes.GeometryType.PolygonGeometry and not geometry.isGeosValid():
            geometry = geometry.makeValid()
        shape = geometries_area([geometry])
        if shape is None:
            raise ValueError("範囲の形が空")
        return shape

    def records_by_ids(self, ids: Union[str, Sequence[str]], catalog: CatalogChoice = None, *,
                       then: Optional[Callable[[Found], None]] = None, failed: Optional[Callable[[str], None]] = None) -> Found:
        """
        The images of these ids (Found, in the order asked; those found nowhere in `missing`): each from the first
        catalog that has it (`catalog` first, then the others; a group's version with image files before one without).
        """
        wanted = list(dict.fromkeys(i.strip() for i in _as_list(ids, str) if i and str(i).strip()))
        catalogs = [c for c in self.catalogs() if c.fields.get("id")]
        if catalog is not None:
            first = self._chosen(catalog)
            catalogs = [*first, *[c for c in lookup_order(catalogs) if not any(c is f for f in first)]]
        else:
            catalogs = lookup_order(catalogs)
        if not catalogs:
            raise CatalogScriptError("画像 ID で検索可能な画像カタログなし（管理者に連絡: fields.id）［E703］")
        client = self.context.esri()

        def work(task) -> Found:
            found: dict[str, CatalogRecord] = {}
            for c in catalogs:
                left = [i for i in wanted if i not in found]
                if not left:
                    break
                task.check()
                for r in records_by_ids(client, c, left, None):
                    found.setdefault(r.id, r)
            return Found([found[i] for i in wanted if i in found], missing=[i for i in wanted if i not in found])

        return _call("画像 ID の検索", work, then, failed)

    # ---- the images and their files ----

    def images(self, records, *, then: Optional[Callable[[list], None]] = None,
               failed: Optional[Callable[[str], None]] = None) -> list[CatalogImage]:
        """
        The records as the images 観測記録 knows (CatalogImage: a joined image's scenes as one, its other scenes read
        from the catalog), each with its files here. No window: an image whose files cannot be found has its
        `problem` (a folder not chosen on this computer for its path's prefix: choose it once by opening an image of
        that place from the catalog dock).
        """
        records = _as_list(records, CatalogRecord)
        context = self.context
        client = context.esri()
        keeper = keeper_of(context)
        mappings = context.config.path_mappings

        def work(task) -> list[CatalogImage]:
            names = context.satellite_names(client, task.isCanceled)
            groups: dict[int, tuple] = {}
            for r in records:
                c = self._catalog_of(r)
                if c is not None:
                    groups.setdefault(id(c), (c, []))[1].append(r)
            found: dict = {}
            for c, rs in groups.values():
                task.check()
                found.update(keeper.scenes_for(client, c, rs, task.isCanceled))
            out = []
            units = units_of(keeper, records, found)
            for i, (join, rs) in enumerate(units):
                task.check()
                out.append(self._image(join, rs, mappings, names, task))
                task.progress(100 * (i + 1) / max(1, len(units)))
            return out

        return _call("画像のファイルの検索", work, then, failed)

    def _catalog_of(self, record: CatalogRecord) -> Optional[CatalogConfig]:
        """A record's catalog (its own; one made otherwise: the only catalog there is)."""
        if record.catalog is not None:
            return record.catalog
        catalogs = self.catalogs()
        return catalogs[0] if len(catalogs) == 1 else None

    def _image(self, join, records: list, mappings, names, task) -> CatalogImage:
        head = records[0] if join is None else head_of(join, records)
        catalog = self._catalog_of(head)
        image = CatalogImage(join.id if join is not None else head.id, head, catalog, scenes=list(records), joined=join is not None)
        if catalog is None:
            image.problem = f"{head.id or '画像'} の画像カタログが不明（record.catalog を指定）"
            return image
        if not catalog.image_files:
            image.problem = f"{head.id or '画像'} は画像ファイルのない画像カタログ（{catalog.label}）の画像"
            return image
        problems: list[str] = []
        if join is not None:
            have = {(r.id or "").strip() for r in records}
            problems += [f"{s} が画像カタログになし" for s in join.scenes if s not in have]
        for r in records:
            task.check()
            try:
                where = record_files(r, self._catalog_of(r) or catalog, mappings, names, task.isCanceled)
            except PathError as error:
                problems.append(str(error))
                continue
            image.located.append((r, where))
            for rel in where.files or [None]:
                path = os.path.join(where.place, *rel.split("/")) if rel else where.place
                file = rel or _file_name(where.place)
                scene = (r.id or "").strip() if join is not None else ""
                image.files.append(CatalogFile(path, f"{scene}/{file}" if scene else file, where.is_url, scene, r))
        if not image.files:
            image.problem = " / ".join(problems) or f"{head.id or '画像'} のファイルが見つからない"
        else:
            image.notes = problems
        return image

    def raster_info(self, target, *, then: Optional[Callable[[list], None]] = None,
                    failed: Optional[Callable[[str], None]] = None) -> list[RasterInfo]:
        """
        What GDAL reads of the files' heads (RasterInfo each, no pixels): of an image (CatalogImage: each of its files),
        a file (CatalogFile), a path or URL, or a list of them. One that cannot be read has its `problem`.
        """
        asked: list[tuple] = []
        for t in _as_list(target, (str, CatalogImage, CatalogFile)):
            if isinstance(t, CatalogImage):
                asked += [(f.path, f.is_url, t.image_id, f.file) for f in t.files]
            elif isinstance(t, CatalogFile):
                asked.append((t.path, t.is_url, "", t.file))
            else:
                asked.append((str(t), False, "", ""))

        def work(task) -> list[RasterInfo]:
            out = []
            for i, (path, is_url, image_id, file) in enumerate(asked):
                task.check()
                out.append(read_raster(path, is_url, image_id, file))
                task.progress(100 * (i + 1) / max(1, len(asked)))
            return out

        return _call("画像ファイルの情報", work, then, failed)

    def layers(self, images) -> list:
        """
        Raster layers of the images' files (CatalogImage, or a list), not added to the project: named and marked as
        the catalog's 「開く」 marks them (画像 ID, IMAGE_FILE, a joined image's scene, the catalog and feature), so
        that Processing tools and 観測記録 take them for the catalog's images. Not kept in 「最近開いた画像」. An image
        without files (its `problem`) gives none. Add one to the map with QgsProject.instance().addMapLayer(layer).
        """
        out = []
        for image in _as_list(images, CatalogImage):
            for record, where in image.located:
                catalog = self._catalog_of(record) or image.catalog
                files = [f.file.split("/", 1)[1] if f.scene else f.file for f in image.files if f.record is record and where.files]
                try:
                    made = open_located(record, catalog, where, files if where.files else None, [], keep=False)
                except PathError as error:
                    QgsMessageLog.logMessage(f"画像カタログ（スクリプト）: {error}", LOG_TAG, Qgis.MessageLevel.Info)
                    continue
                if image.joined:
                    for layer in made:
                        mark_scene(layer, image.image_id, (record.id or "").strip())
                out += made
        return out


__all__ = ["CatalogFile", "CatalogImage", "CatalogScript", "CatalogScriptError", "Found", "RasterInfo", "RecordImages", "read_raster"]
