"""
画像の置き直し (core/placement.py): an image whose file says more about
where it is than QGIS (GDAL) reads — tie points or a transformation matrix
GDAL drops, an RPC model QGIS does not use beside a north-up geotransform —
is read through a VRT that places it as the rest of the file says (its tie
points or its matrix as GCPs, or its RPC model without the geotransform),
however it is added (the catalog, Add
Layer, a project read: QgsProject.layersAdded, as complex SAR images).

The VRT is GDAL's own of the file (every band, metadata, RPC) with its
georeferencing replaced, in the profile's `placed` folder, one folder per
file (its path, size and time) under the file's own name, so the layer's
file name stays the image's; MIKAGE knows the image by it (read_by, used
by obs_images, local_copy_io, geo_fix_io): records, the opened images'
history and AI results name the image, not the VRT. A project saved names
the image (local_copy_io._written_source), placed again when it is opened.
An image copied to this PC (localCopy) is read through a VRT of the copy.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
import uuid
from dataclasses import dataclass
from typing import Optional, Sequence

from osgeo import gdal, osr

from ..core.placement import axes, ignored_matrix, ignored_tie_points, read_geotiff_tags, rpc_turned

#: Layer property: the file the layer's placing VRT reads (the image, or its copy on this PC).
PLACED = "mikage/placedSource"
#: How it is placed: TIES, MATRIX or RPC.
PLACED_HOW = "mikage/placedHow"
TIES, MATRIX, RPC = "ties", "matrix", "rpc"
#: Placed by GCPs (the tie points, or the matrix at the corners and the centre).
BY_GCPS = (TIES, MATRIX)
FOLDER = "placed"
META = "mikage-placed.json"
TITLE = "画像の位置"


@dataclass(frozen=True)
class Decision:
    """How a file is placed instead of as GDAL reads it."""
    how: str
    #: TIES, MATRIX: GCPs (pixel, line, x, y, z) in `wkt`.
    gcps: tuple = ()
    wkt: str = ""
    #: RPC: how far it turns the image from the geotransform (degrees).
    turn: float = 0.0

    def told(self) -> str:
        """Why, in a few words (the message bar, the log)."""
        if self.how == TIES:
            return f"ファイル内の基準点 {len(self.gcps)} 点で配置（QGIS は 1 点目のみを使用し、北が上の向きで配置するため）"
        if self.how == MATRIX:
            return "ファイル内の変換行列（回転を含む）で配置（QGIS は画素の大きさと基準点のみを使用し、北が上の向きで配置するため）"
        return f"ファイル内の RPC で配置（北が上の位置情報と向きが {self.turn:.0f}° 食い違うため）"


def _quiet(call):
    gdal.PushErrorHandler("CPLQuietErrorHandler")
    try:
        return call()
    except Exception:  # noqa: BLE001 (what GDAL cannot read decides nothing)
        return None
    finally:
        gdal.PopErrorHandler()


def _wgs84() -> osr.SpatialReference:
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return srs


def _gt_corners(ds, gt) -> Optional[list]:
    """The image's corners (top left, top right, bottom right, bottom left) by its geotransform, in WGS 84 (lon, lat)."""
    wkt = ds.GetProjection() or ""
    if not wkt:
        return None
    srs = osr.SpatialReference()
    if srs.ImportFromWkt(wkt) != 0:
        return None
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    to = osr.CoordinateTransformation(srs, _wgs84())
    w, h = ds.RasterXSize, ds.RasterYSize
    out = []
    for px, ln in ((0, 0), (w, 0), (w, h), (0, h)):
        x, y = gt[0] + px * gt[1] + ln * gt[2], gt[3] + px * gt[4] + ln * gt[5]
        lon, lat, _z = to.TransformPoint(x, y)
        out.append((lon, lat))
    return out


def _rpc_corners(ds, rpc: dict) -> Optional[list]:
    """The image's corners by its RPC model at its own height (HEIGHT_OFF, as QGIS places it), (lon, lat)."""
    height = str(rpc.get("HEIGHT_OFF") or "0").split()[0]
    t = gdal.Transformer(ds, None, ["METHOD=RPC", f"RPC_HEIGHT={height}"])
    w, h = ds.RasterXSize, ds.RasterYSize
    out = []
    for px, ln in ((0, 0), (w, 0), (w, h), (0, h)):
        ok, (lon, lat, _z) = t.TransformPoint(0, px, ln, 0)
        if not ok or not (math.isfinite(lon) and math.isfinite(lat)):
            return None
        out.append((lon, lat))
    return out


def decide(ds, path: str = "") -> Optional[Decision]:
    """
    How a GDAL dataset (of the file at `path`) is placed instead of as GDAL
    reads it, None when as GDAL reads it: only a file with a geotransform
    (GCPs or RPC alone are placed by QGIS as they say).
    """
    if ds is None or ds.RasterXSize <= 0 or ds.RasterYSize <= 0:
        return None
    gt = ds.GetGeoTransform(can_return_null=True)
    if gt is None:
        return None
    driver = ds.GetDriver().ShortName if ds.GetDriver() is not None else ""
    if path and driver in ("GTiff", "COG") and os.path.isfile(path):
        point = (ds.GetMetadataItem("AREA_OR_POINT") or "").strip().lower() == "point"
        tags = read_geotiff_tags(path)
        gcps = ignored_tie_points(tags, gt, point)
        if gcps:
            return Decision(TIES, gcps=tuple(gcps), wkt=ds.GetProjection() or "")
        gcps = ignored_matrix(tags, gt, (ds.RasterXSize, ds.RasterYSize), point)
        if gcps:
            return Decision(MATRIX, gcps=tuple(gcps), wkt=ds.GetProjection() or "")
    rpc = ds.GetMetadata("RPC") or {}
    if rpc:
        by_gt = _quiet(lambda: _gt_corners(ds, gt))
        by_rpc = _quiet(lambda: _rpc_corners(ds, rpc))
        if by_gt and by_rpc:
            lat = sum(c[1] for c in by_rpc) / 4
            scale = math.cos(math.radians(lat))
            turn = rpc_turned(axes(by_gt, scale), axes(by_rpc, scale))
            if turn is not None:
                return Decision(RPC, turn=turn)
    return None


def described(ds, path: str, decision: Optional[Decision]) -> Optional[str]:
    """
    One line on how the file says where it is and how it is shown (the
    MIKAGE log, on the first open: what to ask for when an image is still
    off, without gdalinfo); None for a file saying nothing about it.
    """
    if ds is None:
        return None
    gt = ds.GetGeoTransform(can_return_null=True)
    tags = read_geotiff_tags(path) if path and os.path.isfile(path) else None
    rpc = bool(ds.GetMetadata("RPC"))
    gcps = ds.GetGCPCount()
    if gt is None and not rpc and not gcps and (tags is None or not (tags.scale or tags.ties or tags.matrix)):
        return None
    if gt is None:
        read = "位置情報なし"
    elif gt[2] == 0 and gt[4] == 0:
        read = f"北が上（画素 {abs(gt[1]):g} × {abs(gt[5]):g}）"
    else:
        read = "回転あり"
    parts = [f"GDAL の読み取り結果 = {read}"]
    if tags is not None:
        parts.append(f"画素の大きさ {'あり' if tags.scale else 'なし'}・基準点 {len(tags.ties)} 点・変換行列 {'あり' if tags.matrix else 'なし'}")
    parts.append(f"RPC {'あり' if rpc else 'なし'}・GCP {gcps} 点・AREA_OR_POINT={ds.GetMetadataItem('AREA_OR_POINT') or '-'}")
    shown = decision.told() if decision is not None else "GDAL の読み取り結果どおりに表示"
    return f"{os.path.basename(path) or '?'} の位置情報: {'・'.join(parts)} → {shown}"


def decide_path(path: str) -> Optional[Decision]:
    """decide for a file (opened here)."""
    return _quiet(lambda: decide(gdal.Open(path), path))


# ---- the VRT -------------------------------------------------------------------------------------------

def translate_options(decision: Optional[Decision]) -> dict:
    """gdal.Translate's options making a VRT of the file placed as decided (TIES, MATRIX); {} otherwise (RPC: strip_geotransform)."""
    if decision is None or decision.how not in BY_GCPS:
        return {}
    return {"GCPs": [gdal.GCP(x, y, z, px, ln) for px, ln, x, y, z in decision.gcps], "outputSRS": decision.wkt}


def strip_geotransform(text: str) -> str:
    """A VRT's XML without its geotransform and its CRS (an image placed by its RPC model, in WGS 84)."""
    text = re.sub(r"\s*<GeoTransform>.*?</GeoTransform>", "", text, flags=re.DOTALL)
    return re.sub(r"\s*<SRS[^>]*>.*?</SRS>", "", text, count=1, flags=re.DOTALL)


def vrt_text(ds, decision: Decision, **options) -> str:
    """The XML of a VRT of `ds` placed as decided (`options` for gdal.Translate: bandList…)."""
    made = gdal.Translate("", ds, format="VRT", **translate_options(decision), **options)
    if made is None:
        raise RuntimeError(gdal.GetLastErrorMsg() or "VRT は作成不可")
    text = made.GetMetadata("xml:VRT")[0]
    made = None
    return strip_geotransform(text) if decision.how == RPC else text


_known: dict[str, str] = {}
_lock = threading.Lock()


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def default_folder() -> str:
    from .qsettings import profile_folder

    return profile_folder(FOLDER)


def vrt_for(path: str, decision: Decision, folder: Optional[str] = None) -> str:
    """
    The VRT reading the file at `path` placed as decided, under the file's
    own name in a folder of its own (by its path, size, time and the
    decision); made when missing, reused when there.
    """
    st = os.stat(path)
    key = f"{_key(path)}|{st.st_size}|{st.st_mtime_ns}|{decision.how}|{len(decision.gcps)}"
    root = folder or default_folder()
    here = os.path.join(root, hashlib.sha1(key.encode("utf-8", "surrogatepass")).hexdigest()[:16])
    vrt = os.path.join(here, os.path.basename(path))
    if os.path.isfile(vrt) and os.path.isfile(os.path.join(here, META)):
        _remember(vrt, path)
        return vrt
    os.makedirs(here, exist_ok=True)
    ds = gdal.Open(path)
    if ds is None:
        raise RuntimeError(gdal.GetLastErrorMsg() or f"{path} の読み込みに失敗")
    text = vrt_text(ds, decision)
    ds = None
    # (Written whole under another name first: a half-written one is never read; META last.)
    part = f"{vrt}.{uuid.uuid4().hex[:8]}.part"
    with open(part, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(part, vrt)
    part = os.path.join(here, META + ".part")
    with open(part, "w", encoding="utf-8") as f:
        json.dump({"source": path, "image": os.path.basename(path), "how": decision.how}, f, ensure_ascii=False)
    os.replace(part, os.path.join(here, META))
    _remember(vrt, path)
    return vrt


def _remember(vrt: str, path: str) -> None:
    with _lock:
        _known[_key(vrt)] = path


def read_by(path: str) -> Optional[str]:
    """The file a placing VRT reads (its path given: the image, or its copy on this PC); None for any other file."""
    if not path:
        return None
    key = _key(path)
    with _lock:
        known = _known.get(key)
    if known:
        return known
    folder = os.path.dirname(os.path.abspath(path))
    if os.path.basename(os.path.dirname(folder)) != FOLDER:
        return None
    try:
        with open(os.path.join(folder, META), encoding="utf-8") as f:
            meta = json.load(f)
        source = meta["source"]
        if not isinstance(source, str) or meta.get("image") != os.path.basename(path):
            return None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    _remember(path, source)
    return source


# ---- the layers ----------------------------------------------------------------------------------------

def placed_source(layer) -> Optional[str]:
    """The file a placed layer's VRT reads, None for other layers."""
    try:
        value = layer.customProperty(PLACED)
    except (AttributeError, RuntimeError):
        return None
    return str(value) if value else None


def written_image(layer) -> Optional[str]:
    """The image a placed layer shows, as a project names it (the image on the share, not its copy); None for other layers."""
    read = placed_source(layer)
    if not read:
        return None
    from .local_copy_io import original_of

    return original_of(read) or read


def _point(layer, vrt: str) -> bool:
    """The layer reads `vrt`, its style and correction kept; back on what it read when it cannot be opened. Whether it did."""
    from qgis.core import QgsDataProvider, QgsProject, QgsProviderRegistry

    from . import enhance_renderer as er
    from .layer_crs import own_crs
    from .raster_reader import give_no_data, no_data_of

    corrected = er.enhance_renderer(layer)
    state = corrected.state if corrected is not None else None
    options = QgsDataProvider.ProviderOptions()
    options.transformContext = QgsProject.instance().transformContext()
    before, no_data = layer.source(), no_data_of(layer.dataProvider())
    layer.setDataSource(QgsProviderRegistry.instance().encodeUri("gdal", {"path": vrt}), layer.name(), "gdal", options)
    if not layer.isValid():
        layer.setDataSource(before, layer.name(), "gdal", options)
        own_crs(layer)
        give_no_data(layer.dataProvider(), no_data)
        return False
    own_crs(layer)
    give_no_data(layer.dataProvider(), no_data)
    from .shift_io import _alpha_as_source

    # QGIS shows it warped (turned) with an alpha band when the file has no no-data value: clear around it, not black.
    _alpha_as_source(layer)
    if layer.customProperty(er.PROPERTY):
        er.restore_layer(layer, state)
    layer.triggerRepaint()
    return True


def place_layer(layer, folder: Optional[str] = None) -> Optional[Decision]:
    """
    Points a raster layer whose file GDAL places in part at its placing VRT;
    the decision, None when left as it is (reading one already, not a local
    file, a complex SAR image's VRT: complex_sar places its own).
    """
    from . import raster_facts
    from .complex_sar import source_of
    from .overviews_io import local_path

    path = local_path(layer)
    # (Its source, not its properties: a project names the image, with the properties of the layer placed then.)
    if not path or source_of(layer) or read_by(path):
        return None
    decision = raster_facts.placement(layer.id(), path)
    if decision is None:
        return None
    return decision if _switch(layer, path, decision, folder) else None


def _switch(layer, path: str, decision: Decision, folder: Optional[str] = None) -> bool:
    from qgis.core import Qgis, QgsMessageLog

    try:
        vrt = vrt_for(path, decision, folder)
    except (OSError, RuntimeError) as error:
        QgsMessageLog.logMessage(f"{os.path.basename(path)} の再配置の VRT は作成不可（{error}）。GDAL の読み取り結果どおりに表示",
                                 "MIKAGE", Qgis.MessageLevel.Warning)
        return False
    layer.setCustomProperty(PLACED, path)
    layer.setCustomProperty(PLACED_HOW, decision.how)
    if not _point(layer, vrt):
        layer.removeCustomProperty(PLACED)
        layer.removeCustomProperty(PLACED_HOW)
        QgsMessageLog.logMessage(f"{os.path.basename(path)} の再配置の VRT は読み込み不可。GDAL の読み取り結果どおりに表示", "MIKAGE",
                                 Qgis.MessageLevel.Warning)
        return False
    QgsMessageLog.logMessage(f"{os.path.basename(path)}（レイヤー「{layer.name()}」）を{decision.told()}: {vrt}", "MIKAGE",
                             Qgis.MessageLevel.Info, notifyUser=False)
    return True


def switch_to_copy(layer, copy: str, original: str) -> bool:
    """A placed layer of the image `original` reads its copy on this PC (localCopy) through a VRT of the copy. Whether it did."""
    from . import raster_facts

    decision = raster_facts.placement(layer.id(), copy)
    if decision is None or not _switch(layer, copy, decision):
        return False
    from .local_copy_io import ORIGINAL

    layer.setCustomProperty(ORIGINAL, original)
    return True


def layers_added(layers: Sequence, message_bar=None, folder: Optional[str] = None) -> list:
    """Places the layers among `layers` whose files GDAL places in part; those placed, told in the message bar."""
    done = []
    for layer in layers:
        try:
            decision = place_layer(layer, folder)
        except Exception as error:  # noqa: BLE001 (never keeps an image from being shown as GDAL reads it)
            from qgis.core import Qgis, QgsMessageLog

            QgsMessageLog.logMessage(f"画像の再配置に失敗（{getattr(layer, 'name', lambda: '?')()}: {error!r}）", "MIKAGE",
                                     Qgis.MessageLevel.Warning)
            continue
        if decision is not None:
            done.append((layer, decision))
    if done and message_bar is not None:
        for told in dict.fromkeys(d.told() for _, d in done):
            these = [layer for layer, d in done if d.told() == told]
            names = "、".join(layer.name() for layer in these[:3]) + (" ほか" if len(these) > 3 else "")
            message_bar.pushInfo(TITLE, f"{names} を{told}")
    return [layer for layer, _ in done]
