"""
縮小・拡大した画像をなめらかに描く (tsudo, 2026-12-22, 「A・B・C をすべて作る」: 案 A of 「画像の描画をさらに軽く速く
見やすくする（再検証）」; `rasterSpeed.smooth`, on by default, and each person's own switch in 「地図の描画速度」).

What MIKAGE's renderers (速い描画's FastMultiBand / FastGray, qgis_io/fast_draw.py, and 画像補正's EnhanceRenderer) read
for a drawing. QGIS's provider gives one band after the other, each map pixel the image pixel under its centre. Here
GDAL gives the pixels of the pyramid level that fits, every band at once and decoded on several cores, and the map's
pixels are made of all those they cover (GDAL's cubic, in threads; core/smooth_read.py): no broken lines or jagged edges
zoomed out, and at a level's own scale (等倍, 1/2, 1/4 …), where the pixels are shown as they are, in half the time
(1700 × 1073 map, 16-bit × 3, 4 cores, 2026-12-22: 54 → 26 ms).

- 拡大時の補間 (Lagrange, from ×1.5) reads the image's own pixels here too; between ×1 and ×1.5 the cubic is used, unless
  the person chose 最近傍 (the pixels' squares) for 拡大時の補間.
- No data (the band's, 画像補正's list), pixels of alpha 0 and NaN are never mixed in, and hide the map pixels whose
  centre is on one, as before: the picture's outline is where it was.
- Not used, and read as before (None): colour classes, a layer whose own resampling (its style's 「縮小時」 with early
  resampling) is not nearest, no-data ranges of the person's, a scaled band, an image that is not GDAL's file as it is
  (QGIS's own warp of a GCP or RPC image, a web service), and an image without a pyramid zoomed far out.

GDAL's datasets are opened once a file and kept for the drawings to come (each drawing takes one: several draw at once).
They are let go of when the layer goes, reads another file or is read again, before a file is replaced (SmoothRead;
Windows cannot replace a file open), and after IDLE seconds unused.
"""
from __future__ import annotations

import atexit
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Optional

import numpy as np
from osgeo import gdal
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QObject, QTimer
from qgis.core import (
    Qgis, QgsProject, QgsProviderRegistry, QgsRasterDataProvider, QgsRasterInterface, QgsRasterLayer, QgsRectangle,
)

from ..core import smooth_read as math
from . import lagrange, qsettings

#: Used at all (`rasterSpeed.smooth`, off with the speed settings).
ON = True
#: The person turned it off in 「地図の描画速度」 ("0").
KEY = "rasterSpeed/smooth"
#: Images made on the map's own pixels (warp_draw's, zoomed in) are not read here: QGIS's provider gives the same pixels.
MAP_PIXELS = "/vsimem/mikage-warp/map-"
#: Images GDAL warps as they are read (warp_draw's), on one core a dataset: read by THREADS of them at once, each always
#: the same groups of WARP_ROWS rows (what it warped is kept in its own cache, for the next drawing).
WARPED = "/vsimem/mikage-warp/"
WARP_ROWS = 256
#: Seconds an image's dataset is kept unused (with what GDAL's cache holds of it; QGIS's own stay open with the layer).
IDLE = 120.0
#: Threads that make the map's pixels.
THREADS = max(1, min(4, os.cpu_count() or 1))
#: The types read so: QGIS's, GDAL's, NumPy's.
TYPES = {
    Qgis.DataType.Byte: (gdal.GDT_Byte, np.uint8),
    Qgis.DataType.UInt16: (gdal.GDT_UInt16, np.uint16),
    Qgis.DataType.Int16: (gdal.GDT_Int16, np.int16),
    Qgis.DataType.Float32: (gdal.GDT_Float32, np.float32),
}

_lock = threading.Lock()
#: (file, its open options) → [(dataset free to take, time let go)].
_free: dict = {}
#: (file, its open options) → how many times it was let go of (a dataset taken before that is not kept after).
_turns: dict = {}
_POOL: Optional[ThreadPoolExecutor] = None


def set_on(value: bool) -> bool:
    """Used at all, as the speed settings in use say; whether it changed."""
    global ON
    changed = bool(value) != ON
    ON = bool(value)
    return changed


def personal() -> bool:
    return qsettings.pref(KEY) != "0"


def set_personal(on: bool) -> None:
    qsettings.set_pref(KEY, "1" if on else "0")


def on() -> bool:
    return ON and personal()


def _pool() -> ThreadPoolExecutor:
    global _POOL
    if _POOL is None:
        _POOL = ThreadPoolExecutor(THREADS, thread_name_prefix="mikage-smooth")
    return _POOL


# ---- the images' datasets ----------------------------------------------------------------------------------

@dataclass
class Image:
    """An image open in GDAL: itself and its pyramid levels (how many times as coarse, the dataset), one thread at a time."""
    key: tuple
    turn: int
    levels: list
    #: The same image open again, for the other threads of one drawing (WARPED's), opened as they are first needed.
    more: list

    @property
    def whole(self):
        return self.levels[0][1]


def key_of(provider) -> Optional[tuple]:
    """(the file, its open options) a GDAL provider reads, as GDAL opens it; None for anything else."""
    if not isinstance(provider, QgsRasterDataProvider) or provider.name() != "gdal":
        return None
    parts = QgsProviderRegistry.instance().decodeUri("gdal", provider.dataSourceUri())
    path = parts.get("path") or ""
    if not path or parts.get("layerName") or parts.get("vsiPrefix") or parts.get("vsiSuffix"):
        return None
    if path.startswith(MAP_PIXELS):
        return None
    if not path.startswith("/vsimem/"):
        if path.startswith("/vsi") or "://" in path:
            return None
        path = os.path.abspath(path)
    return path, tuple(parts.get("openOptions") or ())


class Gone(Exception):
    """A warped image let go of while it was drawn (its layer reads another file now)."""


class Lost(RuntimeError):
    """An image open here can no longer be read (its share's connection was cut: qgis_io/reconnect.py)."""


def _open(key: tuple, turn: int) -> Image:
    if key[0].startswith(WARPED) and gdal.VSIStatL(key[0]) is None:
        raise Gone()
    dataset = gdal.OpenEx(key[0], gdal.OF_RASTER, open_options=list(key[1]))
    if dataset is None:
        raise RuntimeError(f"{key[0]} の読み込みに失敗")
    levels = [(1.0, dataset)]
    band = dataset.GetRasterBand(1)
    for i in range(band.GetOverviewCount()):
        overview = band.GetOverview(i)
        reduced = overview.GetDataset() if overview is not None else None
        if reduced is not None and reduced.RasterCount == dataset.RasterCount and overview.XSize < dataset.RasterXSize:
            levels.append((dataset.RasterXSize / overview.XSize, reduced))
    return Image(key, turn, levels, [None] * (THREADS - 1))


def _take(key: tuple) -> Image:
    with _lock:
        free = _free.get(key)
        if free:
            return free.pop()[0]
        turn = _turns.setdefault(key, 0)
    return _open(key, turn)


def _give(image: Image) -> None:
    with _lock:
        if _turns.get(image.key, 0) == image.turn:
            _free.setdefault(image.key, []).append((image, time.monotonic()))


def trim(idle: float = IDLE) -> int:
    """The datasets unused for `idle` seconds closed; how many."""
    now = time.monotonic()
    gone = []
    with _lock:
        for key, free in list(_free.items()):
            gone += [i for i, t in free if now - t >= idle]
            free[:] = [(i, t) for i, t in free if now - t < idle]
            if not free:
                del _free[key]
    return len(gone)


def forget(source: Optional[str] = None) -> None:
    """The datasets of `source` (every one when None) closed, those in use as soon as their drawing is done."""
    target = _same(source) if source else None
    gone = []
    with _lock:
        for key in set(_free) | set(_turns) if target is None else [k for k in set(_free) | set(_turns) if _same(k[0]) == target]:
            gone += _free.pop(key, [])
            _turns[key] = _turns.get(key, 0) + 1


def _same(path: str) -> str:
    return path if path.startswith("/vsi") else os.path.normcase(os.path.abspath(path))


@atexit.register
def _at_exit() -> None:
    # The datasets closed while GDAL is there.
    forget()


# ---- reading -----------------------------------------------------------------------------------------------

@dataclass
class Planes:
    """A drawing's bands (H×W, of their own type) and the map pixels to leave out (no data, off the image; None: none)."""
    bands: dict
    alpha: Optional[np.ndarray]
    hidden: Optional[np.ndarray]


def usable(provider) -> bool:
    """Whether the provider's image may be read here at all: a GDAL raster with a size, not resampled in a way of the person's."""
    if not isinstance(provider, QgsRasterDataProvider):
        return False
    if not provider.capabilities() & QgsRasterInterface.Capability.Size:
        return False
    nearest = QgsRasterDataProvider.ResamplingMethod.Nearest
    return not (provider.isProviderResamplingEnabled() and provider.zoomedOutResamplingMethod() != nearest)


def read(provider, bands, extent: QgsRectangle, width: int, height: int, feedback=None, alpha: int = 0,
         no_data=()) -> Optional[Planes]:
    """
    `bands` of `extent` as a map of width × height pixels shows them, with the alpha band `alpha` (0: none) as it is
    under each map pixel's centre (`bands` may be none: it alone); `no_data`: values that count as no data in any band
    (画像補正's). None when it is not read here (the caller reads it as before); empty when called off (QGIS throws the
    drawing away).
    """
    if not on() or width <= 0 or height <= 0 or extent is None or extent.isEmpty() or not usable(provider):
        return None
    try:
        try:
            return _read(provider, list(bands), extent, width, height, feedback, alpha, tuple(no_data))
        except Lost:
            # (Those kept open of the file are closed: opened anew, once.)
            forget(key_of(provider)[0])
            return _read(provider, list(bands), extent, width, height, feedback, alpha, tuple(no_data))
    except Gone:
        return None
    except Exception as e:  # noqa: BLE001 (drawn as before instead of an empty area)
        from .fast_draw import _tell
        _tell("MIKAGE の縮小・拡大の描画: 画素を選択して描画", e)
        return None


def _read(provider, bands: list, extent: QgsRectangle, width: int, height: int, feedback, alpha: int,
          no_data: tuple) -> Optional[Planes]:
    types = [TYPES.get(provider.dataType(b)) for b in bands]
    if None in types or alpha in bands or any(provider.bandScale(b) != 1 or provider.bandOffset(b) for b in bands):
        return None
    if any(provider.userNoDataValues(b) for b in bands) or alpha and TYPES.get(provider.dataType(alpha)) is None:
        return None
    key = key_of(provider)
    if key is None:
        return None
    warped, asked = key[0].startswith(WARPED), alpha
    if warped and not alpha:
        # (Off the turned image: never mixed in, whether or not the caller knows of the warp's alpha band.)
        alpha = provider.bandCount()
        if alpha in bands or provider.colorInterpretation(alpha) != Qgis.RasterColorInterpretation.AlphaBand:
            return None
        if TYPES.get(provider.dataType(alpha)) is None:
            return None
    whole = provider.extent()
    nx, ny = provider.xSize(), provider.ySize()
    if nx <= 0 or ny <= 0 or whole.isEmpty():
        return None
    dx, dy = extent.width() / width / (whole.width() / nx), extent.height() / height / (whole.height() / ny)
    image = _take(key)
    try:
        if not _on_the_grid(image.whole, provider, whole):
            return None
        if any(image.whole.GetRasterBand(b).DataType != t[0] for b, t in zip(bands, types)):
            return None
        at = math.level([f for f, _d in image.levels], min(dx, dy), drawing_pixels(feedback, width * height),
                        math.AT_ONCE_WARPED if warped else math.AT_ONCE)
        if at is None:
            return None
        dataset = image.levels[at][1]
        X, Y = dataset.RasterXSize, dataset.RasterYSize
        rx, ry = whole.width() / X, whole.height() / Y
        step_x, step_y = extent.width() / width / rx, extent.height() / height / ry
        same = math.same_scale(step_x, step_y, width, height)
        if not same and min(dx, dy) < 1 and lagrange.method() == lagrange.NEAREST:
            return None  # zoomed in, the pixels' squares: the person's choice
        x = math.axis((extent.xMinimum() - whole.xMinimum()) / rx, step_x, width, X, same)
        y = math.axis((whole.yMaximum() - extent.yMaximum()) / ry, step_y, height, Y, same)
        if x is None or y is None:
            return None
        every = bands + [alpha] if alpha else bands
        kinds = types + [TYPES[provider.dataType(alpha)]] if alpha else types
        pixels = _warped_pixels(image, at, every, kinds, x, y) if warped else _pixels(dataset, every, kinds, x, y)
        mask = pixels.pop() if alpha else None
    finally:
        _give(image)
    if feedback is not None and feedback.isCanceled():
        return Planes({b: np.zeros((height, width), dtype=t[1]) for b, t in zip(bands, types)},
                      None if mask is None else np.zeros((height, width), dtype=mask.dtype), None)
    made = _made(bands, pixels, mask, _valid(provider, bands, pixels, mask, no_data), x, y, width, height)
    return made if asked else Planes(made.bands, None, made.hidden)


def drawing_pixels(feedback, part: int) -> int:
    """
    The pixels of the whole drawing this is a part of (QGIS asks for a map wider than 2000 pixels in pieces, strips.py in
    strips: all read from one level, or their seams would show); `part` when it cannot be told.
    """
    try:
        place = feedback.renderContext().mapToPixel()
        return max(part, int(place.mapWidth()) * int(place.mapHeight()))
    except (AttributeError, RuntimeError):
        return part


def _on_the_grid(dataset, provider, whole: QgsRectangle) -> bool:
    """Whether GDAL's image is the one QGIS shows (not QGIS's own warp of it, or a turned one)."""
    if dataset.RasterXSize != provider.xSize() or dataset.RasterYSize != provider.ySize():
        return False
    gt = dataset.GetGeoTransform(can_return_null=True)
    if gt is None or gt[2] or gt[4] or gt[1] <= 0 or gt[5] >= 0:
        return False
    x, y = gt[1] / 100, -gt[5] / 100
    return (abs(gt[0] - whole.xMinimum()) < x and abs(gt[3] - whole.yMaximum()) < y
            and abs(gt[0] + gt[1] * dataset.RasterXSize - whole.xMaximum()) < x
            and abs(gt[3] + gt[5] * dataset.RasterYSize - whole.yMinimum()) < y)


def _pixels(dataset, bands, types, x: math.Axis, y: math.Axis) -> list:
    """The level's pixels the drawing is made from, a plane a band (read at once where the bands are of one type)."""
    w, h = x.high - x.low, y.high - y.low
    if len(set(types)) > 1:
        return [_pixels(dataset, [b], [t], x, y)[0] for b, t in zip(bands, types)]
    different = sorted(set(bands))
    planes = np.empty((len(different), h, w), dtype=types[0][1])
    _fill(dataset, different, types[0][0], x.low, y.low, planes)
    return [planes[different.index(b)] for b in bands]


def _fill(dataset, bands: list, kind: int, column: int, row: int, planes: np.ndarray) -> None:
    """`planes` (bands×H×W, of GDAL's type `kind`) filled with the dataset's pixels from (column, row)."""
    _bands, h, w = planes.shape
    try:
        read = dataset.ReadRaster(column, row, w, h, buf_type=kind, band_list=bands, buf_obj=planes)
    except RuntimeError as e:  # (gdal.UseExceptions)
        raise Lost(f"読み込みに失敗: {e}") from e
    if read is None:
        raise Lost(f"読み込みに失敗: {gdal.GetLastErrorMsg()}")


def _warped_pixels(image: Image, at: int, bands, types, x: math.Axis, y: math.Axis) -> list:
    """`_pixels` of an image GDAL warps as it is read (all its bands of one type), by several threads, each its own dataset."""
    different = sorted(set(bands))
    kind, dtype = types[0]
    w = x.high - x.low
    planes = np.empty((len(different), y.high - y.low, w), dtype=dtype)
    groups = range(y.low // WARP_ROWS, (y.high - 1) // WARP_ROWS + 1)

    def job(k: int) -> None:
        mine = [g for g in groups if g % THREADS == k]
        if not mine:
            return
        if k and image.more[k - 1] is None:
            image.more[k - 1] = _open(image.key, image.turn)
        dataset = (image.more[k - 1] if k else image).levels[at][1]
        for g in mine:
            begin, end = max(y.low, g * WARP_ROWS), min(y.high, (g + 1) * WARP_ROWS)
            part = np.empty((len(different), end - begin, w), dtype=dtype)
            _fill(dataset, different, kind, x.low, begin, part)
            planes[:, begin - y.low:end - y.low] = part

    list(_pool().map(job, range(THREADS)))
    return [planes[different.index(b)] for b in bands]


def _valid(provider, bands, pixels: list, mask: Optional[np.ndarray], no_data) -> Optional[np.ndarray]:
    """The pixels read that count (H×W bool): not no data in any band, not NaN, not transparent; None when every one does."""
    def bad(k: int) -> Optional[np.ndarray]:
        plane, band = pixels[k], bands[k]
        values = [v for v in no_data]
        if provider.sourceHasNoDataValue(band) and provider.useSourceNoDataValue(band):
            values.append(provider.sourceNoDataValue(band))
        out = None
        if plane.dtype.kind == "f":
            out = ~np.isfinite(plane)
        for value in values:
            if plane.dtype.kind != "f":
                info = np.iinfo(plane.dtype)
                if value != value or value != int(value) or not info.min <= value <= info.max:
                    continue
                value = int(value)
            hit = plane == plane.dtype.type(value)
            out = hit if out is None else out | hit
        return out if out is not None and out.any() else None

    found = {b: k for k, b in enumerate(bands)}
    out = None
    for hit in _pool().map(bad, found.values()):
        if hit is not None:
            out = hit if out is None else out | hit
    if mask is not None:
        clear = mask == 0
        if clear.any():
            out = clear if out is None else out | clear
    return None if out is None else ~out


def _made(bands, pixels: list, mask: Optional[np.ndarray], valid: Optional[np.ndarray], x: math.Axis, y: math.Axis,
          width: int, height: int) -> Planes:
    """The map's pixels from the level's."""
    everywhere = x.count == width and y.count == height
    area = np.s_[y.first:y.last, x.first:x.last]
    rows, columns = y.picks(), x.picks()

    def picked(plane: np.ndarray) -> np.ndarray:
        """The pixel under each map pixel's centre."""
        return plane if x.same else plane[rows][:, columns]

    def placed(part: np.ndarray, fill=0) -> np.ndarray:
        """A plane of the map from the part of it on the image."""
        if everywhere:
            return part
        out = np.full((height, width), fill, dtype=part.dtype)
        out[area] = part
        return out

    made = {}
    if x.same:
        for band, plane in zip(bands, pixels):
            made[band] = placed(plane)
    else:
        for band, plane in zip(bands, pixels):
            if band not in made:
                made[band] = np.empty((height, width), dtype=plane.dtype) if everywhere else np.zeros((height, width), plane.dtype)
        _resample([(plane, made[band][area]) for band, plane in dict(zip(bands, pixels)).items()], valid, x, y, rows, columns)
    hidden = None
    if valid is not None:
        hidden = placed(~picked(valid), True)
    elif not everywhere:
        hidden = placed(np.zeros((y.count, x.count), dtype=bool), True)
    if hidden is not None and not hidden.any():
        hidden = None
    return Planes(made, placed(picked(mask)) if mask is not None else None, hidden)


def _resample(planes: list, valid: Optional[np.ndarray], x: math.Axis, y: math.Axis, rows, columns) -> None:
    """Each (level's pixels, map's pixels to fill): GDAL's cubic over what each map pixel covers, in threads."""
    left, right = math.inside(x)
    top, bottom = math.inside(y)
    alpha = None if valid is None else valid.view(np.uint8) * np.uint8(255)
    jobs = []
    for source, out in planes:
        if valid is not None and source.dtype.kind == "f":
            source = np.where(valid, source, source.dtype.type(0))  # (a NaN times a weight of 0 is a NaN)
        # The map pixels over the image's edge: the pixel under their centre.
        for k in {*range(0, top), *range(bottom, y.count)}:
            out[k] = source[rows[k]][columns]
        for k in {*range(0, left), *range(right, x.count)}:
            out[:, k] = source[rows, columns[k]]
        if right > left and bottom > top:
            cuts = math.cuts(bottom - top, right - left, THREADS)
            jobs += [(source, out[top + a:top + b, left:right], top + a, top + b) for a, b in zip(cuts, cuts[1:])]

    def job(work) -> None:
        source, out, begin, end = work
        h, w = source.shape
        at_x, wide = math.box(x, left, right)
        at_y, high = math.box(y, begin, end)
        if min(wide, high) < 0.5:
            # (Zoomed in, one map pixel: GDAL rounds less than half a pixel to none and reads nothing.)
            out[...] = source[rows[begin:end]][:, columns[left:right]]
            return
        kind = next(g for g, t in TYPES.values() if t is source.dtype.type)
        memory = gdal.GetDriverByName("MEM").Create("", w, h, 0, kind)
        memory.AddBand(kind, [f"DATAPOINTER={source.ctypes.data}"])
        masked = False
        if alpha is not None:
            reach = int(2 * max(1.0, y.step)) + 2
            if not valid[max(0, int(at_y) - reach):int(at_y + high) + reach + 1].all():
                memory.AddBand(gdal.GDT_Byte, [f"DATAPOINTER={alpha.ctypes.data}"])
                memory.GetRasterBand(2).SetColorInterpretation(gdal.GCI_AlphaBand)
                masked = True
        whole = out if out.flags.c_contiguous else np.empty(out.shape, dtype=out.dtype)
        if memory.GetRasterBand(1).ReadRaster(at_x, at_y, wide, high, out.shape[1], out.shape[0], buf_type=kind,
                                              resample_alg=gdal.GRIORA_Cubic, buf_obj=whole) is None:
            raise RuntimeError(f"リサンプリングできない: {gdal.GetLastErrorMsg()}")
        if masked:
            # Among mostly pixels that do not count GDAL makes none (0): the pixel under the centre, if it does.
            none = np.nonzero(whole == 0)
            whole[none] = source[rows[begin + none[0]], columns[left + none[1]]]
        if whole is not out:
            out[...] = whole

    if len(jobs) == 1:
        job(jobs[0])
    else:
        list(_pool().map(job, jobs))


# ---- the project's layers ------------------------------------------------------------------------------------

class SmoothRead(QObject):
    """
    Lets go of the images' files opened here: once no layer reads them, when a layer is read again (another pyramid
    beside its image), before one is replaced (`let_go`), and unused for a while. Those an ImageLayer keeps for its
    drawings (image_layer.py) with them.
    """

    def __init__(self, parent=None, project: Optional[QgsProject] = None):
        super().__init__(parent)
        self.project = project or QgsProject.instance()
        self.running = False
        #: Layer id → (the layer, what hears that it reads another file).
        self._watched: dict = {}
        #: Layer id → (the file it reads, what hears that its provider is read again).
        self._reads: dict = {}
        self._timer = QTimer(self)
        self._timer.setInterval(int(IDLE * 500))
        self._timer.timeout.connect(trim)

    def start(self) -> None:
        if not self.running:
            self.running = True
            self.project.layersAdded.connect(self._added)
            self.project.layersWillBeRemoved.connect(self._removed)
            self._timer.start()
        self._added(list(self.project.mapLayers().values()))

    def stop(self) -> None:
        if self.running:
            self.running = False
            _disconnect(self.project.layersAdded, self._added)
            _disconnect(self.project.layersWillBeRemoved, self._removed)
            self._timer.stop()
        for layer_id, (layer, slot) in self._watched.items():
            if not sip.isdeleted(layer):
                _disconnect(layer.dataSourceChanged, slot)
                self._leave(layer_id, layer.dataProvider())
                close(layer)
        self._watched.clear()
        self._reads.clear()
        forget()

    def let_go(self, layer_ids) -> None:
        """The layers' files are about to be replaced (their pyramid: overview_repair)."""
        for layer_id in layer_ids:
            path = self._reads.get(layer_id, ("", None))[0]
            if path:
                forget(path)
            close(self._watched.get(layer_id, (None,))[0])

    def _added(self, layers) -> None:
        for layer in layers:
            if not isinstance(layer, QgsRasterLayer) or layer.id() in self._watched:
                continue

            def changed(layer=layer) -> None:
                if self.running and not sip.isdeleted(layer):
                    self._follow(layer)

            layer.dataSourceChanged.connect(changed)
            self._watched[layer.id()] = (layer, changed)
            self._follow(layer)

    def _follow(self, layer) -> None:
        """What the layer reads now: the file it read before let go of unless another layer reads it."""
        close(layer)
        provider = layer.dataProvider()
        before = self._leave(layer.id(), provider)
        key = key_of(provider) if provider is not None else None
        if key is not None:
            def again(path=key[0]) -> None:
                forget(path)

            provider.dataChanged.connect(again)
            self._reads[layer.id()] = (key[0], again)
        if before:
            self._forget_unless_read(before)

    def _leave(self, layer_id: str, provider) -> str:
        """The layer's file no longer followed (`provider`: the layer's now, None when it goes); its path ("": none)."""
        path, slot = self._reads.pop(layer_id, ("", None))
        if provider is not None and slot is not None:
            _disconnect(provider.dataChanged, slot)
        return path

    def _removed(self, layer_ids) -> None:
        for layer_id in layer_ids:
            close(self._watched.pop(layer_id, (None,))[0])
            path = self._leave(layer_id, None)
            if path:
                self._forget_unless_read(path)

    def _forget_unless_read(self, path: str) -> None:
        if all(_same(read[0]) != _same(path) for read in self._reads.values()):
            forget(path)


def close(layer) -> None:
    """The files an ImageLayer keeps open for its drawings closed (nothing for QGIS's own layer)."""
    let_go = getattr(layer, "let_go", None)
    if let_go is not None and not sip.isdeleted(layer):
        let_go()


def _disconnect(signal, slot) -> None:
    try:
        signal.disconnect(slot)
    except (TypeError, RuntimeError):
        pass
