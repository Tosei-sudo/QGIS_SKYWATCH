"""
SAR シミュレーション in QGIS (core/sar_sim.py): the scene read from the
building ledger as 「3D マップで見る」 reads it (core/building_scene.py:
the 3D table's shapes, else the ledger's numbers, openings as boards) and the
ground from `dem` as クイック幾何補正 reads it; water where the DEM has no
value and outside the countries layer (TBL_COUNTRY; tsudo 2026-12-07 「国レイヤーが
あるじゃん？あれ、それ以外を海とするのはどうかな」「あとはデムの値なしだね」); the
tiles computed on this PC or by the server's web tool (`sarSimService`,
core/sar_sim_remote.py); the layers written as GeoTIFFs in the profile
(mikage/sarsim/<日時>/) and shown as a group.

The scene is in local metres about the area's middle, east and north as
building_shape.local_of turns lon, lat (straight lines of lon and lat), so a
grid of metres is a grid of degrees: the GeoTIFFs are in WGS 84.
"""
from __future__ import annotations

import json
import math
import os
import time
from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np
from osgeo import gdal, ogr, osr

from ..core import time_display
from ..core import building_scene as scn
from ..core import building_shape as bs
from ..core import sar_sim as ss
from ..core.geo_fix import compass
from ..core.sar_sim_remote import Server, ServerError

#: Buildings read beyond the area (m): what hides or mirrors into it.
LOAD_MARGIN = 200.0
#: The ground's grid (m).
DEM_STEP = 5.0
#: The buildings read at most.
MOST_BUILDINGS = 200_000
#: The layers' colours (designed: 散乱 緑, 鏡面 青, 二回反射 橙, 多重反射 赤, 重なり 黄, 影 紫).
COLOURS = {ss.DIFFUSE: "#35d04a", ss.SPECULAR: "#2f7dff", ss.DOUBLE: "#ff8c1a", ss.MULTI: "#ff2a2a",
           ss.LAYOVER: "#ffd400", ss.SHADOW: "#9b4dff"}
COLOUR_CODED = "色分け"
#: The element layers keep what is within this many dB of their brightest (the rest is transparent).
ELEMENT_RANGE_DB = 35.0
_KINDS = {scn.ROOF: ss.ROOF, scn.WALL: ss.WALL, scn.FLOOR: ss.FLOOR}


@dataclass
class Frame:
    """Local metres about (lon0, lat0)."""
    lon0: float
    lat0: float

    @property
    def kx(self) -> float:
        return bs.M_LON * math.cos(math.radians(self.lat0))

    def to_local(self, lon, lat):
        return (np.asarray(lon, dtype=np.float64) - self.lon0) * self.kx, (np.asarray(lat, dtype=np.float64) - self.lat0) * bs.M_LAT

    def to_lon_lat(self, x, y):
        return self.lon0 + np.asarray(x, dtype=np.float64) / self.kx, self.lat0 + np.asarray(y, dtype=np.float64) / bs.M_LAT


@dataclass
class Request:
    """What the dock asks: the area (west, south, east, north; WGS 84), the look and options, and where to compute."""
    box: tuple
    look: ss.Look
    options: ss.Options
    server: bool = False
    #: Where the look came from (an image's name, a plan's candidate, 手入力), for the group's name and the notes.
    look_from: str = ""


@dataclass
class Outcome:
    """A run's result: its folder, the files by layer name, what to say about it."""
    folder: str
    files: dict
    notes: list
    request: Request
    seconds: float
    title: str


def result_root() -> str:
    from .qsettings import profile_folder

    return profile_folder("sarsim")


def look_text(look: ss.Look) -> str:
    return f"{look.incidence:.0f}°・{compass(look.toward)}"


def look_of_layer(layer, keeper=None):
    """
    The satellite's direction for an image as クイック幾何補正 reads it (core
    LookGeometry): the one typed there for the image, else its file's; None
    when neither says (an optical image, a file without the angles).
    """
    from .geo_fix_io import GeoFixError, file_look, fix_of, open_base
    from .shift_io import original_source

    fix = None
    try:
        fix = fix_of(layer)
        if fix is None and keeper is not None:
            from .geo_fix_keeper import image_key

            fix = keeper.known(*image_key(layer))
    except Exception:  # noqa: BLE001 (a layer gone, a keeper not reading: the file's then)
        fix = None
    if fix is not None and fix.typed_look:
        return fix.look()
    try:
        return file_look(open_base(original_source(layer).split("|")[0]))
    except (GeoFixError, RuntimeError, OSError, ValueError):
        return None


# ---- reading the scene ----------------------------------------------------------------------------

def countries_source(config):
    """The countries layer (TBL_COUNTRY): 共有の関心地域's, else 通報's; None without one."""
    for settings in (getattr(config, "named_areas", None), getattr(config, "alert_reports", None)):
        source = getattr(settings, "countries", None) if settings is not None else None
        if source is not None:
            return source
    return None


def land_wkts(context, box: tuple, cancelled) -> Optional[list]:
    """The countries' polygons meeting box (WKT, WGS 84); None without a countries layer."""
    from qgis.core import QgsArcGisRestUtils, QgsGeometry, QgsRectangle

    from ..core.buildings import box_query

    source = countries_source(context.config)
    if source is None:
        return None
    client = context.esri()
    info = client.layer(source.url)
    rows = client.query_all(source.url, source.where or "1=1", None, out_fields=info.object_id_field or "*", geometry=True,
                            extra={**box_query(box), "geometryPrecision": "7"}, limit=200, cut=True, cancelled=cancelled)
    area = QgsRectangle(*box)
    out = []
    for row in rows:
        geometry = row.get("geometry")
        if not isinstance(geometry, dict):
            continue
        made = QgsArcGisRestUtils.convertGeometry(geometry, "esriGeometryPolygon", False, False)
        shape = made[0] if isinstance(made, tuple) else made
        if shape is None:
            continue
        g = QgsGeometry(shape).clipped(area)
        if g is not None and not g.isEmpty():
            out.append(g.asWkt(7))
    return out


def _dem_path(context, box: tuple, cancelled, progress) -> str:
    """The DEM over `box` (as クイック幾何補正 reads it), '' without `dem`."""
    from . import settings
    from .dem_io import fetch_dem
    from .network import qgis_transport

    dem = getattr(context.config, "dem", None)
    if dem is None or not dem.configured:
        return ""
    client = context.esri() if dem.url else None
    post = qgis_transport(settings.auth_for)
    return fetch_dem(dem, box, (lambda url, params: client.ask(url, params)) if client else None, post, None,
                     cancelled=cancelled, progress=progress)


def _burnt(wkts: list, frame: Frame, terrain: ss.Terrain) -> np.ndarray:
    """The ground's points inside the polygons (GDAL burns them on the grid)."""
    ny, nx = terrain.z.shape
    lon0, lat0 = frame.to_lon_lat(terrain.x0, terrain.y0)
    dlon, dlat = terrain.step / frame.kx, terrain.step / bs.M_LAT
    # A pixel per point, rows from the north.
    north = float(lat0) + (ny - 1) * dlat
    raster = gdal.GetDriverByName("MEM").Create("", nx, ny, 1, gdal.GDT_Byte)
    raster.SetGeoTransform((float(lon0) - dlon / 2, dlon, 0, north + dlat / 2, 0, -dlat))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    raster.SetProjection(srs.ExportToWkt())
    source = ogr.GetDriverByName("Memory").CreateDataSource("")
    layer = source.CreateLayer("water", srs, ogr.wkbUnknown)
    for wkt in wkts:
        geometry = ogr.CreateGeometryFromWkt(wkt)
        if geometry is None:
            continue
        feature = ogr.Feature(layer.GetLayerDefn())
        feature.SetGeometry(geometry)
        layer.CreateFeature(feature)
    gdal.RasterizeLayer(raster, [1], layer, burn_values=[1])
    return raster.GetRasterBand(1).ReadAsArray()[::-1] > 0


def read_scene(context, request: Request, frame: Frame, notes: list, cancelled: Callable[[], bool],
               progress: Callable[[float, str], None]) -> ss.Scene:
    """The area's ground (DEM, else flat) with its water, and its buildings, in local metres."""
    from .dem_io import Heights

    west, south, east, north = request.box
    x0, y0 = frame.to_local(west, south)
    x1, y1 = frame.to_local(east, north)
    box = (float(x0), float(y0), float(x1), float(y1))
    pad = ss.MAX_MARGIN + 2 * DEM_STEP
    gx0, gy0 = box[0] - pad, box[1] - pad
    nx = int(math.ceil((box[2] - box[0] + 2 * pad) / DEM_STEP)) + 1
    ny = int(math.ceil((box[3] - box[1] + 2 * pad) / DEM_STEP)) + 1
    xs = gx0 + np.arange(nx) * DEM_STEP
    ys = gy0 + np.arange(ny) * DEM_STEP
    lons, lats = frame.to_lon_lat(xs, ys)
    progress(0.0, "地形（DEM）を読み込み中…")
    path = _dem_path(context, (float(lons[0]), float(lats[0]), float(lons[-1]), float(lats[-1])), cancelled,
                     lambda p: progress(0.3 * p / 100, "地形（DEM）を読み込み中…"))
    flat = not path
    water = np.zeros((ny, nx), dtype=bool)
    if flat:
        z = np.zeros((ny, nx), dtype=np.float32)
        notes.append("地形（DEM）が設定にないため、平らな地面で計算")
    else:
        LON, LAT = np.meshgrid(lons, lats)
        z = Heights(path).at(LON, LAT).astype(np.float32)
        empty = ~np.isfinite(z)
        if empty.all():
            notes.append("DEM にこの範囲の値がないため、平らな地面で計算")
            flat = True
            z[:] = 0
        elif empty.any():
            # (No value: the sea, for the DEMs that leave it empty; card 「海と陸をどう分けますか」.)
            water |= empty
            z[empty] = 0
            share = empty.mean() * 100
            notes.append(f"DEM に値がない所を水面として計算（{share:.0f}%）")
    terrain = ss.Terrain(gx0, gy0, DEM_STEP, z, water)
    try:
        land = land_wkts(context, (float(lons[0]), float(lats[0]), float(lons[-1]), float(lats[-1])), cancelled)
    except ss.Cancelled:
        raise
    except Exception as error:  # noqa: BLE001 (the countries only help: said, the DEM's empty cells still are water)
        land = None
        notes.append(f"国レイヤーは読み込み不可のため、DEM の値なしだけで水面を決めた（{error}）")
    if land is not None:
        sea = ~_burnt(land, frame, terrain)
        water |= sea
        if sea.any():
            notes.append(f"国レイヤーの外を水面として計算（{max(1, round(sea.mean() * 100))}%）")
    if cancelled():
        raise ss.Cancelled()
    terrain.water = water if water.any() else None
    if cancelled():
        raise ss.Cancelled()
    tris, kinds = _buildings(context, request, frame, terrain, notes, cancelled, progress)
    return ss.Scene(box, terrain, tris, kinds, flat)


def _buildings(context, request: Request, frame: Frame, terrain: ss.Terrain, notes: list, cancelled, progress) -> tuple:
    settings = getattr(context.config, "buildings", None)
    if settings is None:
        notes.append("建物台帳が設定にないため、地形だけで計算")
        return np.zeros((0, 3, 3)), np.zeros(0, dtype=np.uint8)
    progress(0.35, "建物を読み込み中…")
    pad_lon = LOAD_MARGIN / frame.kx
    pad_lat = LOAD_MARGIN / bs.M_LAT
    west, south, east, north = request.box
    found = scn.load_scene(context.esri(), settings, (west - pad_lon, south - pad_lat, east + pad_lon, north + pad_lat),
                           most=MOST_BUILDINGS, cancelled=cancelled)
    notes.extend(f"建物の{p}" for p in found.problems)
    progress(0.6, f"建物 {found.shown} 棟を三角形に分解中…")
    # Each building on the ground at its lowest point (its heights are above its foot).
    points: dict = {}
    for piece in found.pieces:
        pts = [p for polygon in piece.polygons for ring in polygon for p in ring]
        if pts:
            points.setdefault(piece.building, []).extend((p[0], p[1]) for p in pts)
    foot = {}
    for building, pts in points.items():
        a = np.asarray(pts, dtype=np.float64)
        x, y = frame.to_local(a[:, 0], a[:, 1])
        foot[building] = float(np.min(terrain.at(x, y)))
    tris, kinds = [], []
    for n, piece in enumerate(found.pieces):
        if n % 200 == 0 and cancelled():
            raise ss.Cancelled()
        kind = _KINDS.get(piece.kind, ss.BOARD)
        base = foot.get(piece.building, 0.0)
        for polygon in piece.polygons:
            rings = []
            for ring in polygon:
                a = np.asarray(ring, dtype=np.float64)
                x, y = frame.to_local(a[:, 0], a[:, 1])
                rings.append(np.stack([x, y, a[:, 2] + base], 1))
            if not rings or len(rings[0]) < 3:
                continue
            try:
                order = bs.triangulate3d([[tuple(p) for p in r] for r in rings])
            except (ValueError, ZeroDivisionError, IndexError):
                continue
            every = np.concatenate(rings)
            for t in order:
                tris.append(every[list(t)])
                kinds.append(kind)
    if found.shown:
        notes.append(f"建物 {found.shown} 棟（3D の表から {found.with_3d} 棟）")
    if not tris:
        return np.zeros((0, 3, 3)), np.zeros(0, dtype=np.uint8)
    return np.asarray(tris, dtype=np.float64), np.asarray(kinds, dtype=np.uint8)


# ---- the run ------------------------------------------------------------------------------------

def compute(context, request: Request, task, status: Callable[[str], None]) -> Outcome:
    """The whole run (in a task): the scene, the tiles here or on the server, the layers written."""
    started = time.monotonic()
    notes: list = []
    cancelled = task.isCanceled

    def progress(fraction: float, text: str) -> None:
        task.progress(fraction * 100)
        if text:
            status(text)

    west, south, east, north = request.box
    frame = Frame((west + east) / 2, (south + north) / 2)
    scene = read_scene(context, request, frame, notes, cancelled, lambda f, t: progress(0.15 * f, t))
    plan = ss.plan(scene, request.look, request.options)
    status(f"{len(plan.tiles)} 区画を計算中…")
    if request.server:
        total = _on_server(context, scene, plan, cancelled, lambda f, t: progress(0.15 + 0.8 * f, t))
        notes.append(f"サーバーで計算（{len(plan.tiles)} 区画）")
    else:
        total = ss.run(scene, plan, lambda f, t: progress(0.15 + 0.8 * f, t), cancelled)
    progress(0.96, "地図に置いています…")
    picture = ss.picture(scene, plan, total)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    folder = os.path.join(result_root(), stamp)
    os.makedirs(folder, exist_ok=True)
    files = write_layers(folder, frame, picture)
    seconds = time.monotonic() - started
    title = f"SAR シミュレーション {time_display.now_text('%m/%d %H:%M')}（{look_text(request.look)}）"
    _write_notes(folder, request, plan, notes, seconds, total)
    progress(1.0, "")
    return Outcome(folder, files, notes, request, seconds, title)


def _on_server(context, scene: ss.Scene, plan: ss.Plan, cancelled, progress) -> ss.Total:
    from . import settings
    from .network import get_bytes, post_file

    service = context.config.sar_sim_service
    if service is None:
        raise ServerError("設定ファイルに sarSimService（SAR シミュレーションの Web ツール）なし")
    client = context.esri()

    def upload(url: str, name: str, data: bytes) -> dict:
        answer = post_file(url, {"f": "json", "description": "MIKAGE SAR シミュレーション"}, "file", name, data, settings.auth_for(url))
        try:
            value = json.loads(answer.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError):
            raise ServerError("区画のファイルを送った答えが読み込み不可") from None
        if isinstance(value, dict) and isinstance(value.get("error"), dict):
            error = value["error"]
            raise ServerError(f"区画のファイルをサーバーに送れなかった（{error.get('code')} {error.get('message') or ''}）")
        return value if isinstance(value, dict) else {}

    total = ss.Total(plan.slant)
    server = Server(service, lambda url, params: client.ask(url, params), upload, lambda url: get_bytes(url, settings.auth_for(url)))
    server.run(len(plan.tiles), lambda k: ss.pack_job(ss.tile_job(scene, plan, k)), total.add, plan.slant, progress, cancelled)
    return total


def _write_notes(folder: str, request: Request, plan: ss.Plan, notes: list, seconds: float, total: ss.Total) -> None:
    o = request.options
    value = {
        "範囲": list(request.box), "入射角": request.look.incidence, "衛星の方位": request.look.toward, "向きの出どころ": request.look_from,
        "分解能": o.resolution, "反射の回数": o.bounces, "細かさ": o.quality, "スペックル": o.speckle,
        "材質": {k: {"拡散": m.diffuse, "鏡面": m.mirror, "広がり": m.spread} for k, m in o.materials.items()},
        "計算": "サーバー" if request.server else "この PC", "区画": len(plan.tiles), "光線": total.rays,
        "秒": round(seconds, 1), "メモ": notes,
    }
    with open(os.path.join(folder, "条件.json"), "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=1)


# ---- the layers ---------------------------------------------------------------------------------

def _db(value: np.ndarray) -> np.ndarray:
    return (10 * np.log10(np.maximum(value, 1e-12))).astype(np.float32)


def _stretch(db: np.ndarray, valid: np.ndarray) -> np.ndarray:
    if not valid.any():
        return np.zeros(db.shape, dtype=np.uint8)
    lo, hi = np.percentile(db[valid], [2, 99.5])
    out = np.clip((db - lo) / max(hi - lo, 1e-6), 0, 1) * 255
    return np.where(valid, out, 0).astype(np.uint8)


def write_layers(folder: str, frame: Frame, picture: ss.Picture) -> dict:
    """The layers as GeoTIFFs (WGS 84): 合成画像 and the elements in dB (float32), 色分け RGB, 重なり・影 masks; their paths by name."""
    L = picture.layers
    ny, nx = L[ss.COMPOSITE].shape
    lon0, lat1 = frame.to_lon_lat(picture.x0, picture.y1)
    transform = (float(lon0), picture.resolution / frame.kx, 0.0, float(lat1), 0.0, -picture.resolution / bs.M_LAT)
    files = {}

    def write(name: str, bands: list, dtype, nodata=None) -> None:
        path = os.path.join(folder, f"{name}.tif")
        ds = gdal.GetDriverByName("GTiff").Create(path, nx, ny, len(bands), dtype, ["COMPRESS=DEFLATE", "TILED=YES"])
        ds.SetGeoTransform(transform)
        srs = osr.SpatialReference()
        srs.ImportFromEPSG(4326)
        ds.SetProjection(srs.ExportToWkt())
        for i, band in enumerate(bands, 1):
            b = ds.GetRasterBand(i)
            if nodata is not None:
                b.SetNoDataValue(nodata)
            b.WriteArray(band)
            # Kept with the file: QGIS reads them instead of computing them (an empty layer, 多重反射 with 2 bounces, said an error).
            valid = band[np.isfinite(band)] if band.dtype.kind == "f" else band.ravel()
            if nodata is not None and not math.isnan(nodata):
                valid = valid[valid != nodata]
            if valid.size:
                b.SetStatistics(float(valid.min()), float(valid.max()), float(valid.mean()), float(valid.std()))
            else:
                b.SetStatistics(0.0, 0.0, 0.0, 0.0)
        ds.FlushCache()
        ds = None
        files[name] = path

    composite = _db(L[ss.COMPOSITE])
    write(ss.COMPOSITE, [composite], gdal.GDT_Float32)
    channels = []
    for names in ((ss.DOUBLE, ss.MULTI), (ss.DIFFUSE,), (ss.SPECULAR,)):
        v = sum(L[n] for n in names)
        channels.append(_stretch(_db(v), v > 0))
    write(COLOUR_CODED, channels, gdal.GDT_Byte)
    for name in (ss.DIFFUSE, ss.SPECULAR, ss.DOUBLE, ss.MULTI):
        v = L[name]
        db = _db(v)
        keep = v > 0
        if keep.any():
            keep &= db >= np.percentile(db[keep], 99.5) - ELEMENT_RANGE_DB
        write(name, [np.where(keep, db, np.nan).astype(np.float32)], gdal.GDT_Float32, float("nan"))
    for name in (ss.LAYOVER, ss.SHADOW):
        write(name, [L[name].astype(np.uint8)], gdal.GDT_Byte, 0)
    return files


def add_layers(outcome: Outcome) -> None:
    """The run's layers as a group at the top of the layer panel (main thread)."""
    from qgis.core import QgsProject, QgsRasterLayer

    project = QgsProject.instance()
    group = project.layerTreeRoot().insertGroup(0, outcome.title)
    # Top to bottom: the masks, the elements, 色分け, 合成画像; shown: 合成画像 with the returns of two bounces and more on it.
    order = (ss.LAYOVER, ss.SHADOW, ss.MULTI, ss.DOUBLE, ss.SPECULAR, ss.DIFFUSE, COLOUR_CODED, ss.COMPOSITE)
    shown = {ss.COMPOSITE, ss.DOUBLE, ss.MULTI}
    for name in order:
        path = outcome.files.get(name)
        if not path:
            continue
        layer = QgsRasterLayer(path, name, "gdal")
        if not layer.isValid():
            continue
        style(layer, name)
        project.addMapLayer(layer, False)
        node = group.addLayer(layer)
        node.setItemVisibilityChecked(name in shown)
        node.setExpanded(False)


def style(layer, name: str) -> None:
    """How each layer is drawn: 合成画像 grey (dB), elements in their colour (brighter, more opaque), masks half transparent."""
    from qgis.core import (
        QgsColorRampShader, QgsContrastEnhancement, QgsMultiBandColorRenderer, QgsPalettedRasterRenderer, QgsRasterShader,
        QgsSingleBandGrayRenderer, QgsSingleBandPseudoColorRenderer,
    )
    from qgis.PyQt.QtGui import QColor

    provider = layer.dataProvider()
    if name == COLOUR_CODED:
        layer.setRenderer(QgsMultiBandColorRenderer(provider, 1, 2, 3))
        return
    if name in (ss.LAYOVER, ss.SHADOW):
        colour = QColor(COLOURS[name])
        layer.setRenderer(QgsPalettedRasterRenderer(provider, 1, [QgsPalettedRasterRenderer.Class(1, colour, name)]))
        layer.setOpacity(0.5)
        return
    values = _band_values(layer.source())
    lo, hi = (np.percentile(values, [2, 99.5]) if len(values) else (-30.0, 0.0))
    hi = max(hi, lo + 1e-3)
    if name == ss.COMPOSITE:
        renderer = QgsSingleBandGrayRenderer(provider, 1)
        enhancement = QgsContrastEnhancement(provider.dataType(1))
        enhancement.setContrastEnhancementAlgorithm(QgsContrastEnhancement.ContrastEnhancementAlgorithm.StretchToMinimumMaximum)
        enhancement.setMinimumValue(float(lo))
        enhancement.setMaximumValue(float(hi))
        renderer.setContrastEnhancement(enhancement)
        layer.setRenderer(renderer)
        return
    base = QColor(COLOURS[name])
    dim = QColor(base)
    dim.setAlpha(70)
    bright = QColor(base).lighter(150)
    ramp = QgsColorRampShader(float(lo), float(hi))
    ramp.setColorRampType(QgsColorRampShader.Type.Interpolated)
    ramp.setColorRampItemList([QgsColorRampShader.ColorRampItem(float(lo), dim, f"{lo:.0f} dB"),
                               QgsColorRampShader.ColorRampItem(float((lo + hi) / 2), base, ""),
                               QgsColorRampShader.ColorRampItem(float(hi), bright, f"{hi:.0f} dB")])
    shader = QgsRasterShader(float(lo), float(hi))
    shader.setRasterShaderFunction(ramp)
    renderer = QgsSingleBandPseudoColorRenderer(provider, 1, shader)
    renderer.setClassificationMin(float(lo))
    renderer.setClassificationMax(float(hi))
    layer.setRenderer(renderer)


def _band_values(path: str) -> np.ndarray:
    ds = gdal.Open(path)
    if ds is None:
        return np.zeros(0)
    a = ds.GetRasterBand(1).ReadAsArray()
    step = max(1, int(math.sqrt(a.size / 1_000_000)))
    a = a[::step, ::step].astype(np.float64)
    return a[np.isfinite(a) & (a > -100)]
