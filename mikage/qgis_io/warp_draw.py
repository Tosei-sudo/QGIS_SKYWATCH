"""
座標系の違う画像を地図の座標系に置き直して描く (tsudo, 2026-12-18: 案 3 of
「画像の描画をさらに速くする 調査と案」; `rasterSpeed.gdalWarp`, on by
default, off with the other speed settings).

QGIS draws an image whose CRS is not the map's in two steps: the image's
pixels coloured on its own grid, then each map pixel looked up there by
QGIS's projector (QgsRasterProjector, in the layer's pipe after the
renderer) — about 70–85 ms of a 1700 × 1073 map. A GCP or RPC image (most
SAR, optical images in sensor geometry) is placed by GDAL in lat/lon first
(QGIS's own warped VRT), so in a UTM map (投影法を画像に合わせる) it is warped
twice. Measured on 2026-12-18 (12000² images, 4 cores): a GCP image in UTM
150–190 ms, 330 ms with the map turned 30° (「向き」).

Here the layer's pipe gets MIKAGE's projector (WarpProjector). Drawn in the
layer's own CRS it is QGIS's (the same pixels). Drawn in another, it reads
the image warped by GDAL straight into the map's CRS, through a copy of the
layer's renderer and filters (the colours, the style and 画像補正 are the
layer's): a warped VRT of the layer's file, made in memory once per file and
CRS (nearest, as QGIS draws; RPC at the model's mean height, as QGIS places
it). Zoomed in past its pixels, a VRT on the map's pixels is read instead
(each map pixel the image pixel under its centre, as QGIS's projector looks
it up, not a VRT pixel enlarged); with 縮小・拡大をなめらかに
(qgis_io/smooth_read.py, 2026-12-22) both are interpolated (`HOW`, near only
where values may not be mixed: colour classes), and zoomed out the map's
pixels are made of all those they cover, as in the layer's own CRS: 等倍 31.5
→ 44.7 dB from the ideal picture, 1/1.5 26.7 → 46.2; where 拡大時の補間 interpolates, GDAL
interpolates the image's values at each map pixel (cubic for Lagrange 4 点,
Lanczos for 6 点: the image's pixels are slanted on the map's, not on its
rows and columns). Off the image is transparent (the VRT's alpha band).
Measured (same images, 2026-12-18): the GCP image in UTM 139 → 50 ms, turned
226 → 96 ms; tests/test_qgis_warp_draw.py compares the pixels with GDAL's
warp straight onto the map's.

The layer itself is untouched: its source, CRS, extent, identify, pixel
places (観測記録, AI), 位置ずらし and クイック幾何補正 (both a VRT the layer
reads, so warped as it is). What cannot be drawn this way (a file GDAL
cannot warp, a renderer using bands the warp does not have, a hillshade,
クイックパンシャープン) is drawn by QGIS's projector as before.

The warped images are read by providers of their own, kept for the drawings
to come (each drawing takes one: several draw at once) and let go of after
IDLE seconds unused, when the layer goes or reads another file, and before a
broken pyramid of the image is replaced (Windows cannot replace a file open).
"""
from __future__ import annotations

import atexit
import itertools
import os
import threading
import time
from dataclasses import dataclass
from typing import Optional

import numpy as np
from osgeo import gdal
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QObject, QTimer
from qgis.core import (
    Qgis, QgsCoordinateTransform, QgsCoordinateTransformContext, QgsCsException, QgsDataProvider, QgsProject,
    QgsProviderRegistry, QgsRasterDataProvider, QgsRasterLayer, QgsRasterProjector, QgsRasterRenderer,
    QgsRasterResampleFilter,
)

from . import fast_draw, lagrange, reconnect, smooth_read, strips
from .raster_reader import everyones

#: Whether images in another CRS are drawn warped by GDAL (`rasterSpeed.gdalWarp`, off with the speed settings).
ON = True
#: Seconds a warped image's reader is kept unused.
IDLE = 10.0
#: Warped images on the map's pixels (zoomed in) kept for each file and CRS: the last scales drawn.
FINER_KEPT = 4
#: The largest warped image on the map's pixels (GDAL's limit): zoomed in more, the warp's own pixels are read.
LARGEST = 1 << 30
#: A warp on pixels this near the map's (relative) is read for it (one for the parts of the drawings at a scale).
SAME_SCALE = 0.005
#: The alpha band's values as NumPy reads them, by QGIS's type (the warp's alpha band is of the image's type).
ALPHA_TYPES = {"Byte": np.uint8, "UInt16": np.uint16, "Int16": np.int16, "UInt32": np.uint32, "Int32": np.int32,
               "Float32": np.float32, "Float64": np.float64}
#: GDAL's largest error of its approximate transformation, in pixels (gdalwarp's own default).
ERROR_THRESHOLD = 0.125
FOLDER = "/vsimem/mikage-warp"
#: The warp's resampling with 縮小・拡大をなめらかに (a new area costs 1.4 times nearest's; cubic 2 times for 2 dB more).
HOW = "bilinear"
#: GDAL's interpolation for 拡大時の補間's choice (the same number of image pixels each way: 4 and 6).
INTERPOLATIONS = {lagrange.LAGRANGE4: "cubic", lagrange.LAGRANGE6: "lanczos"}
#: The renderers whose pixels are their values' alone (QGIS's colourings, MIKAGE's 画像補正): drawn so. A hillshade or
#: contours, made from the cells around in the image's own units, are drawn by QGIS's projector.
RENDERERS = {"multibandcolor", "singlebandgray", "singlebandpseudocolor", "paletted", "singlecolor", "satobsEnhance"}

_lock = threading.Lock()
#: (file, map CRS, layer CRS, resampling or (pixel size, resampling)) → the warped VRT ("" when GDAL could not make it): Warp.
_warps: dict = {}
#: The warped images on the map's pixels, last used first.
_finer: list = []
#: VRT path → [(reader, time let go, whose)].
_free: dict = {}
_names = itertools.count(1)


def set_on(value: bool) -> bool:
    """Drawn so or not (the settings file's, off with the speed settings); whether it changed."""
    global ON
    value = bool(value)
    changed = value != ON
    ON = value
    return changed


def source_of(layer) -> str:
    """The file a GDAL layer reads, as GDAL opens it; "" for anything else (a web service, a subdataset, options)."""
    if not isinstance(layer, QgsRasterLayer) or not layer.isValid() or layer.providerType() != "gdal":
        return ""
    uri = layer.source()
    parts = QgsProviderRegistry.instance().decodeUri("gdal", uri)
    path = parts.get("path") or ""
    if not path or os.path.normcase(os.path.abspath(path)) != os.path.normcase(os.path.abspath(uri)):
        return ""
    return os.path.abspath(path) if os.path.isfile(path) else ""


# ---- the warped images ------------------------------------------------------------------------------------

def _crs_key(crs) -> str:
    authid = crs.authid()
    return authid if authid.upper().startswith("EPSG:") else crs.toWkt()


class Away(Exception):
    """The image cannot be opened now (its server is down)."""


@dataclass(frozen=True)
class Warp:
    """A warped image: its VRT, its alpha band, how many bands, its pixel size, its size in pixels and its bounds."""
    path: str
    alpha: int
    count: int
    pixel: tuple
    size: tuple
    bounds: tuple


def warped(source: str, crs, source_crs=None, pixel: Optional[tuple] = None, how: str = "near", around=None,
           bounds: Optional[tuple] = None) -> Optional[Warp]:
    """
    The image warped into `crs`, made once; None when GDAL cannot. `source_crs`: the layer's CRS, for an image placed
    by a geotransform (the layer's may have been set by hand); `pixel`: (x, y) pixel size wanted (zoomed in past the
    warp's own: the map's), None for GDAL's; `how`: GDAL's resampling; `around`: the layer's
    extent in `crs` as QGIS sees it (the warp covers it: QGIS asks for no more); `bounds`: the warp's (another's).
    """
    base = (source, _crs_key(crs), _crs_key(source_crs) if source_crs is not None else "")
    key = base + ((pixel[0], pixel[1], how) if pixel else how,)
    with _lock:
        if pixel:
            # One on (nearly) the map's pixels already: the drawings at one scale differ a little (its parts).
            near = next((k for k in _finer if k[:3] == base and k[3][2] == how
                         and abs(k[3][0] / pixel[0] - 1) < SAME_SCALE and abs(k[3][1] / pixel[1] - 1) < SAME_SCALE), None)
            if near is not None:
                _finer.remove(near)
                _finer.insert(0, near)
                return _warps[near] or None
        elif key in _warps:
            return _warps[key] or None
    made = None
    try:
        made = _make(source, crs, source_crs, pixel, how, around, bounds)
    except Away:
        return None  # (not for good: tried again at the next drawing)
    except Exception as e:  # noqa: BLE001 (QGIS's projector draws it)
        if not pixel:
            fast_draw._tell(f"MIKAGE の座標変換: {os.path.basename(source)} は QGIS の再投影で描画", e)
    gone = []
    with _lock:
        if key in _warps:  # (made meanwhile by another drawing)
            if made:
                gdal.Unlink(made.path)
            return _warps[key] or None
        _warps[key] = made or ""
        if pixel:
            _finer.insert(0, key)
            same = [k for k in _finer if k[:3] == base]
            for old in same[FINER_KEPT:]:
                gone += _drop(old)
    return made


def _drop(key) -> list:
    """(Under the lock) a warped image forgotten, its VRT unlinked; its free readers (to be let go of outside the lock)."""
    made = _warps.pop(key, "")
    if key in _finer:
        _finer.remove(key)
    if not made:
        return []
    gdal.Unlink(made.path)
    smooth_read.forget(made.path)
    return [r for r, _t, _w in _free.pop(made.path, [])]


def finer(made: Warp, extent, width: int, height: int) -> Optional[tuple]:
    """Zoomed in past the warp's pixels: the map's pixel size (for a warp on it); None zoomed out, or too large."""
    x, y = extent.width() / width, extent.height() / height
    if x <= 0 or y <= 0 or min(x / made.pixel[0], y / made.pixel[1]) >= 1 - SAME_SCALE:
        return None
    if made.size[0] * made.pixel[0] / x > LARGEST or made.size[1] * made.pixel[1] / y > LARGEST:
        return None
    return x, y


def _make(source: str, crs, source_crs, pixel: Optional[tuple] = None, how: str = "near", around=None,
          bounds: Optional[tuple] = None) -> Optional[Warp]:
    try:
        src = gdal.Open(source)
    except RuntimeError as e:
        raise Away() from e
    if src is None:
        raise Away()
    options = {}
    rpc = src.GetMetadata("RPC")
    gt = src.GetGeoTransform(can_return_null=True)
    if gt is None and rpc and rpc.get("HEIGHT_OFF"):
        # As QGIS places an RPC image (QgsGdalUtils::rpcAwareAutoCreateWarpedVrt): at the model's mean height.
        options["transformerOptions"] = [f"RPC_HEIGHT={rpc['HEIGHT_OFF']}"]
    if gt is not None and source_crs is not None and source_crs.isValid():
        options["srcSRS"] = source_crs.toWkt()
    src = None
    if pixel:
        options.update(xRes=pixel[0], yRes=pixel[1])
    if bounds:
        options["outputBounds"] = bounds
    path = f"{smooth_read.MAP_PIXELS if pixel else FOLDER + '/'}{next(_names)}.vrt"

    def warp(**more):
        return gdal.Warp(path, source, format="VRT", dstSRS=crs.toWkt(), resampleAlg=how, errorThreshold=ERROR_THRESHOLD,
                         dstAlpha=True, **options, **more)

    out = warp()
    if out is None:
        return None
    gt = out.GetGeoTransform()
    if gt[2] or gt[4]:
        out = None
        gdal.Unlink(path)
        return None
    x, y = abs(gt[1]), abs(gt[5])
    have = (gt[0], gt[3] - y * out.RasterYSize, gt[0] + x * out.RasterXSize, gt[3])
    if around is not None and not bounds:
        # Out to the layer's extent as QGIS sees it (and 2 pixels more): a part QGIS asks for off the warp would be
        # empty there (no data, drawn by QGIS's colouring), off the image as it is transparent.
        want = (min(have[0], around.xMinimum() - 2 * x), min(have[1], around.yMinimum() - 2 * y),
                max(have[2], around.xMaximum() + 2 * x), max(have[3], around.yMaximum() + 2 * y))
        if want != have:
            out = None
            gdal.Unlink(path)
            options.update(xRes=x, yRes=y)
            out = warp(outputBounds=want)
            if out is None:
                return None
            gt = out.GetGeoTransform()
            have = (gt[0], gt[3] - y * out.RasterYSize, gt[0] + x * out.RasterXSize, gt[3])
    alpha = next((b for b in range(out.RasterCount, 0, -1)
                  if out.GetRasterBand(b).GetColorInterpretation() == gdal.GCI_AlphaBand), 0)
    made = Warp(path, alpha, out.RasterCount, (x, y), (out.RasterXSize, out.RasterYSize), have)
    out = None
    if not alpha:
        gdal.Unlink(path)
        return None
    return made


def _take(path: str, like: QgsRasterDataProvider, whose=None) -> QgsRasterDataProvider:
    """
    A reader of the warped image for this drawing, told what the layer's provider was (no data, resampling); `whose`:
    that one's again where several read the image at once (each has in memory what it has read), None for any.
    """
    reader = None
    with _lock:
        free = _free.get(path) or []
        at = next((i for i in range(len(free) - 1, -1, -1) if whose is None or free[i][2] == whose), None)
        if at is not None:
            reader = free.pop(at)[0]
    if reader is None:
        reader = QgsProviderRegistry.instance().createProvider("gdal", path, QgsDataProvider.ProviderOptions())
        if reader is None or not reader.isValid():
            raise fast_draw.Unsupported()
        everyones(reader)
    set_like(reader, like)
    return reader


def set_like(reader: QgsRasterDataProvider, like: QgsRasterDataProvider) -> None:
    """A reader of the same bands set as `like` (a layer's provider) is: no data, resampling."""
    for band in range(1, min(like.bandCount(), reader.bandCount()) + 1):
        reader.setUseSourceNoDataValue(band, like.useSourceNoDataValue(band))
        reader.setUserNoDataValue(band, like.userNoDataValues(band))
    hint = QgsRasterDataProvider.ProviderCapability.ProviderHintCanPerformProviderResampling
    if like.providerCapabilities() & hint and reader.providerCapabilities() & hint:
        reader.enableProviderResampling(like.isProviderResamplingEnabled())
        reader.setZoomedInResamplingMethod(like.zoomedInResamplingMethod())
        reader.setZoomedOutResamplingMethod(like.zoomedOutResamplingMethod())
        reader.setMaxOversampling(like.maxOversampling())


def _give(path: str, reader: QgsRasterDataProvider, whose=None) -> None:
    with _lock:
        if any(w and w.path == path for w in _warps.values()):
            _free.setdefault(path, []).append((reader, time.monotonic(), whose))


def trim(idle: float = IDLE) -> int:
    """The readers unused for `idle` seconds let go of (their files closed); how many."""
    now = time.monotonic()
    gone = []
    with _lock:
        for path, free in _free.items():
            keep = [one for one in free if now - one[1] < idle]
            gone += [one[0] for one in free if now - one[1] >= idle]
            free[:] = keep
    return len(gone)


def forget(source: Optional[str] = None) -> None:
    """The warped images of `source` (every one when None) and their readers let go of."""
    target = os.path.normcase(os.path.abspath(source)) if source else None
    gone = []
    with _lock:
        for key in [k for k in _warps if target is None or os.path.normcase(k[0]) == target]:
            gone += _drop(key)


@atexit.register
def _at_exit() -> None:
    # The readers closed while GDAL and QGIS are there (Python would delete them after: a crash at the end).
    forget()


# ---- drawing ----------------------------------------------------------------------------------------------

def _chain(projector) -> tuple:
    """(the renderer, the filters from it to the projector, first last) above the projector in a drawing's pipe."""
    filters = []
    interface = projector.input()
    while interface is not None and not isinstance(interface, QgsRasterRenderer):
        filters.append(interface)
        interface = interface.input()
    return interface, filters


#: File → when its warps were made anew because they could no longer be read.
_anew: dict = {}


def drawn(projector, source: str, band_no, extent, width, height, feedback):
    """
    The pixels of `extent` (the map's CRS) read from the image warped by GDAL; None for QGIS's projector to draw. Warps
    that can no longer read their file (its connection was cut: qgis_io/reconnect.py) are made anew, once.
    """
    before = reconnect.misses()
    block = _drawn(projector, source, band_no, extent, width, height, feedback)
    now = time.monotonic()
    if reconnect.misses() == before or strips.called_off(feedback) or now - _anew.get(source, -reconnect.AGAIN) < reconnect.AGAIN:
        return block
    _anew[source] = now
    forget(source)
    return _drawn(projector, source, band_no, extent, width, height, feedback)


def _drawn(projector, source: str, band_no, extent, width, height, feedback):
    renderer, filters = _chain(projector)
    if renderer is None or renderer.type() not in RENDERERS or not getattr(renderer, "warpable", lambda: True)():
        return None
    like = renderer.input()
    if not isinstance(like, QgsRasterDataProvider):
        return None
    crs, source_crs = projector.destinationCrs(), projector.sourceCrs()
    smooth = mixes(renderer, like)
    if reconnect.no_file(like):
        reconnect.check(like)  # (drawn from a file opened here: the layer's own would stay without one, not smooth)
    made = warped(source, crs, source_crs, how=HOW if smooth else "near", around=_around(like, source_crs, crs))
    if made is None or any(b > made.count for b in renderer.usesBands()):
        return None
    # Zoomed in past the warp's pixels: one on the map's (each map pixel the image pixel under its centre, or the
    # image's values interpolated there: 拡大時の補間).
    # (クリーニング takes the warp's own pixels and interpolates them itself.)
    pixel = finer(made, extent, width, height) if not getattr(renderer, "cleaned", lambda: False)() else None
    if pixel is not None:
        how = interpolation(renderer, filters, made, extent, width, height, smooth)
        made = warped(source, crs, source_crs, pixel, how, bounds=made.bounds) or made
    path, alpha = made.path, made.alpha
    whose = getattr(projector, "reader", None)
    reader = _take(path, like, whose)
    try:
        top = renderer.clone()
        top.setInput(reader)
        if hasattr(top, "statistics_from"):
            # 画像補正: DRA and the 16-bit stretch over the layer's own image, in its CRS (the view is kept in it).
            top.statistics_from(like, _box_in(extent, crs, source_crs))
        kept = [top]  # (the copies live while they draw)
        for interface in reversed(filters):
            copy = interface.clone()
            copy.setInput(top)
            kept.append(copy)
            top = copy
        block = top.block(band_no, extent, width, height, feedback)
        if block is None or block.isEmpty() or renderer.alphaBand() == alpha or feedback is not None and feedback.isCanceled():
            return block
        # Off the image transparent, whatever the renderer does with an alpha band.
        read = smooth_read.read(reader, [], extent, width, height, feedback, alpha) if smooth else None
        if read is not None:
            return _cut(block, read.alpha.ravel() == 0, width, height)  # (from what the renderer read just now)
        mask = reconnect.block(reader, alpha, extent, width, height, feedback)
        if mask is None or mask.isEmpty() or reconnect.failed(mask):
            return block
        kind = ALPHA_TYPES.get(Qgis.DataType(mask.dataType()).name)
        if kind is None:
            raise fast_draw.Unsupported()
        return _cut(block, np.frombuffer(bytes(mask.data()), dtype=kind, count=width * height) == 0, width, height)
    finally:
        _give(path, reader, whose)


def _cut(block, off: np.ndarray, width: int, height: int):
    """`block` (of colours) with the pixels `off` transparent."""
    if not off.any():
        return block
    argb = np.frombuffer(bytes(block.data()), dtype=np.uint32, count=width * height).copy()
    argb[off] = 0
    return fast_draw._output(argb, width, height)


def _around(provider, source_crs, crs):
    """The provider's extent in the map's CRS, as QGIS sees it; None when it cannot be told."""
    return _box_in(provider.extent(), source_crs, crs)


def _box_in(box, crs, other):
    """The box of `box` (in `crs`) in another CRS; None when it cannot be told."""
    try:
        transform = QgsCoordinateTransform(crs, other, QgsCoordinateTransformContext())
        transform.setBallparkTransformsAreAppropriate(True)
        out = transform.transformBoundingBox(box)
    except QgsCsException:
        return None
    return out if out.isFinite() and not out.isEmpty() else None


def mixes(renderer, provider) -> bool:
    """
    Whether 縮小・拡大をなめらかに mixes the image's pixels: where qgis_io/smooth_read.py would in its own CRS (MIKAGE's
    速い描画 and 画像補正, not colour classes), without no-data values GDAL's warp does not know of.
    """
    if not smooth_read.on() or not smooth_read.usable(provider):
        return False
    bands = renderer.usesBands()
    if any(provider.userNoDataValues(b) for b in bands):
        return False
    if isinstance(renderer, (fast_draw.FastMultiBand, fast_draw.FastGray)):
        return renderer.COLOURS and fast_draw.drawable(renderer)
    return renderer.type() == "satobsEnhance" and not renderer.settings.classes and not renderer.settings.no_data


def interpolation(renderer, filters, made: Warp, extent, width: int, height: int, smooth: bool = False) -> str:
    """
    GDAL's resampling zoomed in: interpolated where MIKAGE's 拡大時の補間 would interpolate the image (the person's
    choice, from THRESHOLD map pixels an image pixel; QGIS's colourings drawn by MIKAGE and 画像補正, not colour
    classes), and with `smooth` (縮小・拡大をなめらかに) below it too; nearest elsewhere and where the layer's own
    resampling interpolates (its style's 拡大時).
    """
    how = INTERPOLATIONS.get(lagrange.method())
    if how is None:
        return "near"
    zoom = min(made.pixel[0] * width / extent.width(), made.pixel[1] * height / extent.height())
    if zoom < lagrange.THRESHOLD * (1 - 1e-9):
        return HOW if smooth else "near"
    if any(isinstance(f, QgsRasterResampleFilter) and f.zoomedInResampler() is not None for f in filters):
        return "near"
    if isinstance(renderer, (fast_draw.FastMultiBand, fast_draw.FastGray)):
        return how
    if renderer.type() == "satobsEnhance" and not renderer.settings.classes and renderer.state.pan is None:
        return how
    return "near"


class WarpProjector(QgsRasterProjector):
    """
    QGIS's projector, but an image drawn in another CRS is read warped into it by GDAL (`drawn`), and a large one
    without a pyramid is drawn in strips, so that it stops soon when called off (qgis_io/strips.py).
    """

    def __init__(self, source: str = ""):
        super().__init__()
        #: The file the layer reads (source_of).
        self.source = source
        #: The image's pyramid levels (a drawing's copy: taken from the layer's as QGIS copied its pipe).
        self.levels: tuple = ()
        #: Which of several reading the image at once this is (image_draw), None otherwise.
        self.reader = None

    def clone(self):
        copy = WarpProjector(self.source)
        copy.setPrecision(self.precision())
        copy.levels = strips.levels_of(self._provider())
        _keep(copy)
        return copy

    def _provider(self):
        """What the pipe's renderer reads; None without a renderer."""
        renderer = _chain(self)[0]
        return renderer.input() if renderer is not None else None

    def _rows(self, extent, width: int, height: int, feedback) -> int:
        """How many rows to draw at once (`height`: all)."""
        if feedback is None or width <= 0 or height <= 0:
            return height  # (nobody to call it off)
        renderer = _chain(self)[0]
        if renderer is None or not getattr(renderer, "in_strips", lambda: True)():
            return height
        source, destination = self.sourceCrs(), self.destinationCrs()
        other = source.isValid() and destination.isValid() and source != destination
        return strips.rows_at_once(renderer.input(), _box_in(extent, destination, source) if other else extent, width, height,
                                   self.levels)

    def block(self, band_no, extent, width, height, feedback=None):
        try:
            rows = self._rows(extent, width, height, feedback)
            if rows < height:
                block = strips.drawn(lambda part, w, h: self._block(band_no, part, w, h, feedback), extent, width, height,
                                     rows, feedback)
                if block is not None:
                    return block
        except Exception as e:  # noqa: BLE001 (drawn at once instead of an empty area)
            fast_draw._tell("MIKAGE の帯ごとの描画: 一度に描画", e)
        return self._block(band_no, extent, width, height, feedback)

    def _block(self, band_no, extent, width, height, feedback):
        if ON and self.source and width > 0 and height > 0:
            source, destination = self.sourceCrs(), self.destinationCrs()
            if source.isValid() and destination.isValid() and source != destination:
                try:
                    block = drawn(self, self.source, band_no, extent, width, height, feedback)
                    if block is not None:
                        return block
                except fast_draw.Unsupported:
                    pass
                except Exception as e:  # noqa: BLE001 (QGIS's projector draws it instead of an empty area)
                    fast_draw._tell("MIKAGE の座標変換: QGIS の再投影で描画", e)
        return super().block(band_no, extent, width, height, feedback)


#: Projectors put in pipes (Python's half of an object C++ owns lives while Python holds it: see fast_draw._kept).
_kept: set = set()


def _keep(projector) -> None:
    for p in [p for p in _kept if sip.isdeleted(p)]:
        _kept.discard(p)
    _kept.add(projector)


def not_kept(projector) -> None:
    """A copy Python owns (image_draw's): it goes as its holder lets go of it."""
    _kept.discard(projector)


def install(layer) -> bool:
    """The layer's pipe drawn by WarpProjector (a GDAL layer of a file); whether it is."""
    source = source_of(layer)
    pipe = layer.pipe() if isinstance(layer, QgsRasterLayer) else None
    if not source or pipe is None:
        return False
    now = pipe.projector()
    if isinstance(now, WarpProjector) and now.source == source:
        return True
    projector = WarpProjector(source)
    if now is not None:
        projector.setPrecision(now.precision())
    _keep(projector)
    return pipe.set(projector)


def uninstall(layer) -> bool:
    """QGIS's own projector back; whether it was MIKAGE's."""
    pipe = layer.pipe() if isinstance(layer, QgsRasterLayer) else None
    if pipe is None or not isinstance(pipe.projector(), WarpProjector):
        return False
    projector = QgsRasterProjector()
    projector.setPrecision(pipe.projector().precision())
    return pipe.set(projector)


def installed(layer) -> bool:
    return isinstance(layer, QgsRasterLayer) and isinstance(layer.pipe().projector(), WarpProjector)


class WarpDraw(QObject):
    """Keeps the project's raster layers' pipes drawn by WarpProjector while it is on: those added, those read again."""

    def __init__(self, parent=None, project: Optional[QgsProject] = None):
        super().__init__(parent)
        self.project = project or QgsProject.instance()
        self.running = False
        self._watched: dict = {}
        #: Layer id → the file it was last drawn from (its warps let go of once no layer reads it).
        self._sources: dict = {}
        self._timer = QTimer(self)
        self._timer.setInterval(int(IDLE * 1000))
        self._timer.timeout.connect(trim)

    def refresh(self) -> int:
        """After the setting changed (and at start): on or off; how many layers are drawn so."""
        if ON:
            return self.start()
        self.stop()
        return 0

    def start(self) -> int:
        if not self.running:
            self.running = True
            self.project.layersAdded.connect(self._added)
            self.project.layersWillBeRemoved.connect(self._removed)
            self._timer.start()
        self._added(list(self.project.mapLayers().values()))
        return self.count()

    def stop(self, put_back: bool = True) -> None:
        if self.running:
            self.running = False
            for signal, slot in ((self.project.layersAdded, self._added), (self.project.layersWillBeRemoved, self._removed)):
                try:
                    signal.disconnect(slot)
                except (TypeError, RuntimeError):
                    pass
            self._timer.stop()
        for layer, again, going in list(self._watched.values()):
            if not sip.isdeleted(layer):
                for signal, slot in ((layer.dataSourceChanged, again), (layer.rendererChanged, again), (layer.willBeDeleted, going)):
                    try:
                        signal.disconnect(slot)
                    except (TypeError, RuntimeError):
                        pass
                if put_back:
                    uninstall(layer)
        self._watched.clear()
        self._sources.clear()
        forget()

    def count(self) -> int:
        return sum(1 for layer in self.project.mapLayers().values() if installed(layer))

    def let_go(self, layer_ids) -> None:
        """What the layers' files are held by here let go of (their pyramid is about to be replaced: overview_repair)."""
        for layer_id in layer_ids:
            layer = self.project.mapLayer(layer_id)
            projector = layer.pipe().projector() if isinstance(layer, QgsRasterLayer) else None
            if isinstance(projector, WarpProjector) and projector.source:
                forget(projector.source)

    def _added(self, layers) -> None:
        for layer in layers:
            if not isinstance(layer, QgsRasterLayer):
                continue
            if layer.id() not in self._watched:
                def again(layer=layer) -> None:
                    # Read from another file (a copy, a COG, a VRT: a new pipe) or a new style: MIKAGE's again a
                    # moment later, the old file's warps let go of.
                    QTimer.singleShot(0, lambda: self._again(layer))

                def going(layer_id=layer.id()) -> None:
                    self._watched.pop(layer_id, None)

                layer.dataSourceChanged.connect(again)
                layer.rendererChanged.connect(again)
                layer.willBeDeleted.connect(going)
                self._watched[layer.id()] = (layer, again, going)
            self._install(layer)

    def _install(self, layer) -> None:
        old = self._sources.pop(layer.id(), "")
        if install(layer):
            self._sources[layer.id()] = layer.pipe().projector().source
        if old and old != self._sources.get(layer.id()):
            self._let_go_unless_used(old)

    def _again(self, layer) -> None:
        if self.running and not sip.isdeleted(layer):
            self._install(layer)

    def _removed(self, layer_ids) -> None:
        for layer_id in layer_ids:
            source = self._sources.pop(layer_id, "")
            if source:
                self._let_go_unless_used(source)

    def _let_go_unless_used(self, source: str) -> None:
        target = os.path.normcase(source)
        if all(os.path.normcase(s) != target for s in self._sources.values()):
            forget(source)
