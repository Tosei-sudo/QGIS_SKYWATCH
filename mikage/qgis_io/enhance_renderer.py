"""
The viewer's image correction drawn by QGIS: a raster renderer that reads the
picture bands from the provider, stretches raw values (16-bit, float) to
8 bits on their own statistics, and runs the correction (core.enhance) on
what is drawn — the canvas's pixels, never the whole image, so big COGs cost
what the screen costs (QGIS reads the overview that fits).

- DRA: the range comes from the area in view (`EnhanceSettings.view`, set
  from the map canvas; without it, from the area being drawn), read at a
  coarse size once per view and shared by every part of one drawing, so
  tiles get one range. 「範囲を固定」 keeps the last range. The statistics are
  read from the layer's own image in its CRS, also when a copy draws it
  warped into the map's (qgis_io/warp_draw.py: `statistics_from`).
- Without DRA, 16-bit and float images stretch on the whole image's 2–98 %
  (QGIS's default), 8-bit images are shown as they are.
- A range is never made up: a view it cannot be taken from (off the image, a
  border of one value, a file that cannot be read now: qgis_io/reconnect.py)
  is drawn with the last DRA range there was, else the whole image's, else
  that of the pixels drawn. From 0 to 1, as before, a 16-bit image was all
  white, at every pan and zoom (2026-12-24). What could not be read is not
  kept: the next drawing reads it again.
- Sharpen reads `margin` pixels more around the area drawn, so there are no
  seams between parts.
- 「グループで範囲を共通にする」: layers whose settings name the same `share`
  (a layer-tree group's key) take DRA and the whole-image stretch from all
  of them together (`GroupShare`, the members read in threads), so tiles of
  one scene meet without seams.
- A correction of per-channel steps alone (all but saturation and sharpen)
  is drawn as one table lookup per band, from the raw value straight to the
  premultiplied colour QGIS takes (`argb`); the tables are kept, so the
  parts of a drawing and the tiles of a group with one range share them.
  Others run the correction (`render`) and are packed after.
- A drawing QGIS calls off (the view or the correction changed again before
  it was done) stops between its steps and parts, so the next one does not
  wait behind it — with a group, behind every one of its layers.
- クイックパンシャープン (qgis_io/quick_pan.py): the picture bands drawn come
  pan-sharpened from the state's link; the statistics (DRA, the whole
  stretch, the histogram) stay those of the multispectral image itself.
- クリーニング（光学） (qgis_io/cleaning.py): from about 1:1 on, the image's
  pixels in view come restored by a small network; the statistics stay those
  of the image itself.

The renderer keeps its settings in the layer's custom property
`satobs/enhance` (JSON) and writes itself into the project as QGIS's own
multiband-colour or single-band-gray renderer with the same raw stretch, so a
project opens without the plugin too; with it, `restore_layer()` puts the
correction back.
"""
from __future__ import annotations

import atexit
import json
import os
import sys
import threading
import time
import weakref
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from typing import Optional

import numpy as np
from qgis.PyQt import sip
from qgis.core import (
    Qgis, QgsColorRampShader, QgsContrastEnhancement, QgsMultiBandColorRenderer, QgsRasterLayer,
    QgsRasterRenderer, QgsRasterShader, QgsRectangle, QgsSingleBandGrayRenderer, QgsSingleBandPseudoColorRenderer,
)
from qgis.PyQt.QtGui import QColor

from ..core.enhance.api import class_palette, class_range
from ..core.enhance.api import apply_palette, color_scale_palette
from ..core.enhance.api import channel_bins
from ..core.enhance.api import Pipeline
from ..core.enhance.api import channel_tables, process
from ..core.enhance.api import (
    RasterHistogram, code_table, compute_raster_stretch, look_up, sample_raster_histogram, stretch_to_rgba, to_codes,
    valid_mask, without_border, without_fill,
)
from ..core.enhance.api import count_pixels, resolve_ops
from . import cleaning, coarser_level, lagrange, raster_block, reconnect, smooth_read, strips
from .raster_reader import reader

RENDERER_TYPE = "satobsEnhance"
PROPERTY = "satobs/enhance"
#: The longest side of the coarse reads for statistics.
STATS_SIZE = 512
#: The raw stretch without DRA (QGIS's default cumulative cut).
WHOLE_STRETCH = {"lowPercent": 2, "highPercent": 2}

#: Threads for one drawing, and the fewest rows a thread gets.
THREADS = max(1, min(8, os.cpu_count() or 1))
STRIP = 128
_POOL: Optional[ThreadPoolExecutor] = None
#: Threads reading a group's members for their shared range (apart from the drawing's, which may be busy with other layers).
_READS: Optional[ThreadPoolExecutor] = None


def _pool() -> ThreadPoolExecutor:
    global _POOL
    if _POOL is None:
        _POOL = ThreadPoolExecutor(THREADS, thread_name_prefix="satobs-enhance")
    return _POOL


def _reads() -> ThreadPoolExecutor:
    global _READS
    if _READS is None:
        _READS = ThreadPoolExecutor(THREADS, thread_name_prefix="satobs-enhance-read")
    return _READS


class CalledOff(Exception):
    """The drawing was called off while its statistics were read (none are kept)."""


class ReadFailed(Exception):
    """The image could not be read, its file opened anew or not (qgis_io/reconnect.py): there are no statistics now."""


def canceled(feedback) -> bool:
    """Whether QGIS called the drawing off (a newer one is on its way: the view or the correction changed)."""
    try:
        return feedback is not None and feedback.isCanceled()
    except RuntimeError:  # the feedback is gone with its drawing
        return True


@contextmanager
def held(lock, feedback=None):
    """
    Under `lock`; CalledOff when the drawing is while another holds it (statistics read from a share that does not answer
    for a minute: the drawings called off meanwhile took all of QGIS's threads, and nothing was drawn).
    """
    while not lock.acquire(timeout=0.05):
        if canceled(feedback):
            raise CalledOff()
    try:
        yield
    finally:
        lock.release()


EIGHT_BIT = {Qgis.DataType.Byte, Qgis.DataType.Int8}

_NUMPY = {
    Qgis.DataType.Byte: np.uint8, Qgis.DataType.UInt16: np.uint16, Qgis.DataType.Int16: np.int16,
    Qgis.DataType.UInt32: np.uint32, Qgis.DataType.Int32: np.int32,
    Qgis.DataType.Float32: np.float32, Qgis.DataType.Float64: np.float64, Qgis.DataType.Int8: np.int8,
}


def numpy_type(data_type):
    """The NumPy type of a QGIS data type of values (None for colours, complex and unknown types)."""
    return _NUMPY.get(data_type)


@dataclass(frozen=True)
class EnhanceSettings:
    """What the renderer draws; saved as JSON on the layer."""
    #: Bands shown, 1-based: one (gray) or three (R, G, B).
    bands: tuple = (1, 2, 3)
    #: The correction, `{"version": 1, "ops": [...]}`. DRA is an `autoStretch` step first.
    pipeline: dict = field(default_factory=lambda: Pipeline().to_json())
    #: Keep the DRA range when the view moves.
    locked: bool = False
    #: Values that are no data in every picture band, besides the file's own.
    no_data: tuple = ()
    #: The colour scale, the viewer's LayerColorScale: {"scale": name or stops, "reverse", "fade", "classes"}; None for none.
    color: Optional[dict] = None
    #: The key of the layer-tree group whose rasters share one range (「グループで範囲を共通にする」); "" for the layer's own.
    share: str = ""
    #: クリーニング（光学）: {"strength": 0…1, "finish": 仕上げ}; None for off.
    clean: Optional[dict] = None

    def to_json(self) -> str:
        d = asdict(self)
        d["bands"] = list(self.bands)
        d["no_data"] = list(self.no_data)
        return json.dumps(d, ensure_ascii=False)

    @staticmethod
    def from_json(text: str) -> "EnhanceSettings":
        d = json.loads(text)
        p = Pipeline.from_json(d.get("pipeline") or {"version": 1, "ops": []})
        bands = tuple(int(b) for b in d.get("bands") or (1,))
        if len(bands) not in (1, 3):
            bands = bands[:1]
        color = d.get("color")
        return EnhanceSettings(bands, p.to_json(), bool(d.get("locked", False)),
                               tuple(float(v) for v in d.get("no_data") or ()), color if isinstance(color, dict) else None,
                               str(d.get("share") or ""), cleaning_of(d.get("clean")))

    @property
    def correction(self) -> Pipeline:
        return Pipeline.from_json(self.pipeline)

    @property
    def classes(self) -> Optional[dict]:
        """Colour classes, when the image is shown by classes of its values (no correction then)."""
        return (self.color or {}).get("classes") or None

    @property
    def palette(self) -> Optional[np.ndarray]:
        """The 256-entry RGBA table the picture is coloured through, or None."""
        return palette_of(self.color)

    @property
    def dra(self) -> Optional[dict]:
        """The `autoStretch` step's options when DRA is on."""
        return self.correction.get("autoStretch")


def cleaning_of(value) -> Optional[dict]:
    """`EnhanceSettings.clean` as read from a layer; None when it is off or cannot be read."""
    if not isinstance(value, dict):
        return None
    strength = value.get("strength", 1.0)
    if isinstance(strength, bool) or not isinstance(strength, (int, float)) or not 0 <= strength <= 1:
        strength = 1.0
    return {"strength": float(strength), "finish": bool(value.get("finish", True))}


_palettes: dict = {}


def palette_of(color: Optional[dict]) -> Optional[np.ndarray]:
    """The palette of a LayerColorScale (classes over their own value range), kept by its JSON."""
    if not color:
        return None
    key = json.dumps(color, sort_keys=True)
    if key not in _palettes:
        classes = color.get("classes")
        if classes:
            table = class_palette(classes, class_range(classes))
        else:
            table = color_scale_palette(color.get("scale") or "gray", reverse=bool(color.get("reverse")), fade=bool(color.get("fade")))
        if len(_palettes) > 32:
            _palettes.clear()
        _palettes[key] = table
    return _palettes[key]


class EnhanceState:
    """What the clones of one layer's renderer share: the view and the statistics."""

    def __init__(self):
        self.lock = threading.Lock()
        #: The area in view, in the layer's CRS (set from the canvas).
        self.view: Optional[QgsRectangle] = None
        #: Statistics by what they were taken for.
        self.cache: dict = {}
        #: The last DRA result, kept while locked.
        self.kept: Optional[tuple] = None
        self.generation = 0
        #: クイックパンシャープン (qgis_io.quick_pan.PanLink): its `sharpened()` reads the picture bands in place of
        #: `read_bands`, with a panchromatic image's detail put in; None for none.
        self.pan = None
        #: クリーニング: 「クリーニング前」 held down (drawn without it), and the number its tiles are told by.
        self.before = False
        self.serial = cleaning.serial()
        weakref.finalize(self, cleaning.gone, self.serial).atexit = False

    def clear(self) -> None:
        with self.lock:
            self.cache.clear()
            self.generation += 1

    def clear_views(self) -> None:
        """Drops the statistics of views (the image moved: the same pixels, elsewhere); the whole image's stay."""
        with self.lock:
            _drop_views(self.cache)
            self.generation += 1


def _drop_views(cache: dict) -> None:
    for key in [k for k in cache if k[0] != "whole"]:
        del cache[key]


class GroupShare:
    """
    The range the rasters of one layer-tree group share (「グループで範囲を共通
    にする」): DRA and the whole-image stretch are taken over all of them
    together, each read at the same ground size, so tiles meet without seams.
    """

    def __init__(self):
        self.lock = threading.Lock()
        #: Layer id -> (its own provider clone, read only under the lock; the layer's renderer state, for its view).
        self.members: dict = {}
        #: Statistics by what they were taken for.
        self.cache: dict = {}
        #: Those of them taken without the members that could not be read: until when they do.
        self.until: dict = {}
        #: The last DRA result, kept while locked.
        self.kept: Optional[tuple] = None


#: The shares by key (a group's `satobs/enhanceShare`).
_shares: dict = {}


def _join(layer: QgsRasterLayer, renderer: "EnhanceRenderer", moved: bool = False) -> None:
    """
    Puts the layer into the share its settings name (and out of any other).
    `moved`: the layer has a new source with the same pixels elsewhere (位置ずらし):
    its provider is taken again, the whole images' statistics stay.
    """
    key = renderer.settings.share
    for k in [k for k, share in _shares.items() if k != key and layer.id() in share.members]:
        _leave(k, layer.id())
    if not key:
        return
    share = _shares.setdefault(key, GroupShare())
    current = share.members.get(layer.id())
    if current is None or current[1] is not renderer.state or moved:
        provider = reader(layer)
        with share.lock:
            share.members[layer.id()] = (provider, renderer.state)
            if moved and current is not None:
                _drop_views(share.cache)
            else:
                share.cache.clear()


def opened_again(layer: QgsRasterLayer) -> None:
    """The layer's file has been opened again (qgis_io/reconnect.py): its share reads it anew too."""
    renderer = enhance_renderer(layer)
    if renderer is not None:
        _join(layer, renderer, moved=True)


def _leave(key: str, layer_id: str) -> None:
    share = _shares.get(key)
    if share is None:
        return
    with share.lock:
        share.members.pop(layer_id, None)
        share.cache.clear()
    if not share.members:
        _shares.pop(key, None)


def forget(layer_ids) -> None:
    """Layers leaving the project leave their share."""
    for layer_id in list(layer_ids):
        for key in [k for k, share in _shares.items() if layer_id in share.members]:
            _leave(key, layer_id)


@atexit.register
def _at_exit() -> None:
    # The shares' providers closed while GDAL is there (Python would delete them after: a crash at the end).
    _shares.clear()


def share_members(key: str) -> list:
    """The ids of the layers sharing `key`'s range."""
    share = _shares.get(key)
    return list(share.members) if share is not None else []


def _flat(reads: list) -> Optional[tuple]:
    """Several reads (bands, valid) as one 1×N read, each without its image's border (told by the pixels beside: before)."""
    reads = [r for r in reads if r is not None and r[1].any()]
    if not reads:
        return None
    reads = [(bands, without_border(bands, valid)) for bands, valid in reads]
    n = len(reads[0][0])
    bands = [np.concatenate([np.asarray(r[0][c]).ravel() for r in reads]).reshape(1, -1) for c in range(n)]
    valid = np.concatenate([r[1].ravel() for r in reads]).reshape(1, -1)
    return bands, valid


def default_settings(layer: QgsRasterLayer) -> EnhanceSettings:
    """Bands 1, 2, 3 (or the first alone for fewer than three picture bands), no correction."""
    return EnhanceSettings(bands=(1, 2, 3) if picture_bands(layer) >= 3 else (1,))


def picture_bands(layer: QgsRasterLayer) -> int:
    """The layer's bands that hold the picture: all but the alpha band QGIS's warp puts last (`alpha_band`)."""
    n = layer.bandCount()
    provider = layer.dataProvider()
    return n - 1 if n > 1 and provider is not None and alpha_band(provider) == n else n


#: GDAL's alpha band (QGIS's colour interpretation AlphaBand).
ALPHA_BAND = 6


def alpha_band(provider) -> int:
    """
    The provider's alpha band, 0 for none. QGIS shows an image placed by GCPs
    or RPC (a SAR image in its radar's geometry, an optical L1) warped with an
    alpha band when the file has no no-data value: 0 around the turned image,
    in the north-up box it is read in.
    """
    try:
        n = provider.bandCount()
        return next((b for b in range(n, 0, -1) if int(provider.colorInterpretation(b)) == ALPHA_BAND), 0)
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return 0


def read_bands(provider, bands, extent: QgsRectangle, width: int, height: int, no_data=(), feedback=None,
               strict: bool = False) -> tuple:
    """
    The picture bands as H×W arrays of their own type (float64 where
    unreadable) and the mask of pixels that count: not no data, and inside
    the image where the provider has an alpha band (`alpha_band`). None counts
    where the image cannot be read; `strict`: ReadFailed then.
    """
    arrays = []
    valid = np.ones((height, width), dtype=bool)
    for b in bands:
        block = reconnect.block(provider, b, extent, width, height, feedback)
        dtype = _NUMPY.get(block.dataType())
        if reconnect.failed(block):
            if strict:
                raise ReadFailed()
            valid[:] = False
            arrays.append(np.zeros((height, width), dtype=dtype or np.float64))
            continue
        if dtype is None or block.isEmpty():
            a = np.full((height, width), np.nan)
        else:
            a = np.frombuffer(bytes(block.data()), dtype=dtype, count=width * height).reshape(height, width)
            if block.hasNoDataValue():
                valid &= a != block.noDataValue()
            if block.hasNoData() and not block.hasNoDataValue():
                # A no-data bitmap (no value to compare with): ask the block where it is.
                for y, x in zip(*np.nonzero(a == 0)):
                    if block.isNoData(int(y), int(x)):
                        valid[y, x] = False
        arrays.append(a)
    alpha = alpha_band(provider)
    if alpha and alpha not in bands:
        block = reconnect.block(provider, alpha, extent, width, height, feedback)
        dtype = _NUMPY.get(block.dataType())
        if strict and reconnect.failed(block):
            raise ReadFailed()
        if dtype is not None and not block.isEmpty():
            valid &= np.frombuffer(bytes(block.data()), dtype=dtype, count=width * height).reshape(height, width) > 0
    valid &= valid_mask(arrays, no_data)
    return arrays, valid


def _statistics(read: Optional[tuple], eight: bool, options: Optional[dict], whole: bool = False):
    """
    The statistics of what was read (bands, valid): a histogram of 8-bit codes (`eight`), or the raw stretch; None when
    there is no range to take from it: off the image, no data, one value (nearly) everywhere (without_fill; the `whole`
    image's stretch is then that value's). A border the file does not declare is not the image (without_border).
    """
    if read is None or not read[1].any():
        return None
    bands, valid = read
    valid = without_border(bands, valid)
    seen = without_fill(bands, valid)
    if seen is None:
        if not whole:
            return None
        seen = valid
    if eight:
        rgba = stretch_to_rgba(bands, seen, [0.0] * len(bands), [255.0] * len(bands))
        return count_pixels(rgba, "gray" if len(bands) == 1 else "rgb")
    stats = sample_raster_histogram(bands, seen)
    return compute_raster_stretch(stats, options) if stats else None


def _coarse_size(extent: QgsRectangle, layer_extent: QgsRectangle, xres: float, yres: float) -> tuple:
    """A read of `extent` at most STATS_SIZE a side and no finer than the image."""
    w = max(1, min(STATS_SIZE, int(round(extent.width() / xres)) if xres > 0 else STATS_SIZE))
    h = max(1, min(STATS_SIZE, int(round(extent.height() / yres)) if yres > 0 else STATS_SIZE))
    scale = min(STATS_SIZE / max(w, h), 1.0)
    return max(1, int(w * scale)), max(1, int(h * scale))


#: The tables of the drawings made lately (`EnhanceRenderer._luts`; at most 768 KB each), by what they were made from.
_LUTS: dict = {}
_LUTS_LOCK = threading.Lock()
LUTS_KEPT = 32
LITTLE_ENDIAN = sys.byteorder == "little"


def premultiplied(rgba: np.ndarray, opacity: float = 1.0) -> np.ndarray:
    """H×W×4 RGBA as QGIS draws it: premultiplied ARGB32 numbers 0xAARRGGBB, alpha times `opacity`."""
    h, w = rgba.shape[:2]
    alpha = rgba[..., 3]
    clear = alpha == 0
    if LITTLE_ENDIAN and opacity >= 1 and bool((clear | (alpha == 255)).all()):
        # Opaque or transparent only: the colours as they are (0 where transparent), bytes B, G, R, A.
        out = np.empty((h, w), dtype=np.uint32)
        b = out.view(np.uint8).reshape(h, w, 4)
        b[..., 0] = rgba[..., 2]
        b[..., 1] = rgba[..., 1]
        b[..., 2] = rgba[..., 0]
        b[..., 3] = alpha
        if clear.any():
            out[clear] = 0
        return out
    a = alpha.astype(np.uint32)
    if opacity < 1:
        a = (a * opacity + 0.5).astype(np.uint32)
    r, g, b = (rgba[..., c].astype(np.uint32) * a // 255 for c in range(3))
    return (a << 24) | (r << 16) | (g << 8) | b


def _argb_of(codes: np.ndarray, palette: Optional[np.ndarray], opacity: float) -> np.ndarray:
    """The premultiplied ARGB32 of 256 corrected codes drawn opaque (gray, or through `palette` with its alpha)."""
    if palette is None:
        rgba = np.empty((1, 256, 4), dtype=np.uint8)
        rgba[0, :, 0] = rgba[0, :, 1] = rgba[0, :, 2] = codes
        rgba[0, :, 3] = 255
    else:
        rgba = palette[codes][None].astype(np.uint8)
    out = premultiplied(rgba, opacity)[0]
    out.setflags(write=False)
    return out


def _drawn(lut: tuple, band: np.ndarray) -> np.ndarray:
    """A band's share of the colour drawn: its table at each raw value (or at each code)."""
    table, offset, stretch = lut
    if stretch is not None:
        return table[to_codes(band, stretch[0], stretch[1])]
    return look_up(table, offset, band)


class EnhanceRenderer(QgsRasterRenderer):
    def __init__(self, input_=None, settings: Optional[EnhanceSettings] = None, state: Optional[EnhanceState] = None,
                 eight_bit: Optional[bool] = None):
        super().__init__(input_, RENDERER_TYPE)
        self.settings = settings or EnhanceSettings()
        self.state = state or EnhanceState()
        self._eight_bit = eight_bit
        #: Drawing the image warped into the map's CRS (`statistics_from`): (the layer's own provider, the area drawn in
        #: the layer's CRS or None); None otherwise (the input is the layer's).
        self._own: Optional[tuple] = None

    # ---- QgsRasterRenderer ----

    def clone(self):
        r = EnhanceRenderer(self.input(), self.settings, self.state, self._eight_bit)
        r.copyCommonProperties(self, True)
        return coarser_level.carry(self, r)

    def usesBands(self):  # noqa: N802 (QGIS's name)
        return list(self.settings.bands)

    def writeXml(self, doc, parent):  # noqa: N802 (QGIS's name)
        fallback = self.fallback()
        if fallback is not None:
            fallback.writeXml(doc, parent)

    def block(self, band_no, extent, width, height, feedback=None):  # noqa: ARG002
        # Made by C++ (raster_block.py: one made in Python crashed QGIS under warp_draw's projector).
        out = raster_block.new_block(width, height)
        provider = self.input()
        if provider is None or width <= 0 or height <= 0:
            return out
        try:
            clean = self.clean(extent, width, height, feedback)
            zoom = self.zoom(extent, width, height) if clean is None else None
            read = self.smooth(extent, width, height, feedback) if clean is None and zoom is None else None
            shrink = self.shrink(extent, width, height) if clean is None and zoom is None and read is None else None
            if clean is not None:
                # クリーニング: its picture corrected, then interpolated onto the map's pixels (qgis_io/cleaning.py).
                zoom, read = clean
                argb = self.argb(zoom.extent, zoom.width, zoom.height, feedback, read)
                argb = zoom.resample(argb) if argb is not None else None
            elif zoom is not None:
                # 拡大時の補間: the image's own pixels corrected, then interpolated onto the map's (qgis_io/lagrange.py).
                argb = self.argb(zoom.extent, zoom.width, zoom.height, feedback)
                argb = zoom.resample(argb) if argb is not None else None
            elif shrink is not None:
                # 縮小時のピラミッド: a coarser level's pixels corrected, then enlarged (qgis_io/coarser_level.py).
                argb = self.argb(extent, shrink.width, shrink.height, feedback)
                argb = shrink.enlarge(argb) if argb is not None else None
            else:
                argb = self.argb(extent, width, height, feedback, read)
        except (CalledOff, cleaning.CalledOff):
            argb = None
        except Exception:  # noqa: BLE001 (a drawing error must not take QGIS down; the area stays empty)
            import traceback

            from qgis.core import QgsMessageLog
            QgsMessageLog.logMessage(traceback.format_exc(), "MIKAGE", Qgis.MessageLevel.Warning)
            argb = None
        if argb is None:
            # Failed, or called off (QGIS throws the area away and draws again).
            out.setIsNoData()
            return out
        out.setData(argb.tobytes())
        return out

    def cleaned(self) -> bool:
        """Whether クリーニング is on and has something to do: not for colour classes, nor with クイックパンシャープン (the
        detail is the pan's), nor while 「クリーニング前」 is held down."""
        return (cleaning.ON and self.settings.clean is not None and not self.settings.classes and self.state.pan is None
                and not self.state.before)

    def clean(self, extent: QgsRectangle, width: int, height: int, feedback=None) -> Optional[tuple]:
        """
        クリーニング: how the map's pixels are made of the cleaned picture's, and its pixels as `read_bands` gives them
        (with the sharpen's margin); None to draw the image as it is: off, zoomed out, nothing to take the range from,
        no ONNX Runtime. CalledOff once the drawing is.
        """
        if not self.cleaned():
            return None
        provider, s = self.input(), self.settings
        plan = cleaning.plan(provider, extent, width, height)
        stretch = self._whole_stretch(feedback) if plan is not None else None
        if stretch is None:
            return None
        if self.eight_bit():
            # (Shown as it is: one range for the bands, so that their colours stay in proportion.)
            n = len(s.bands)
            stretch = {"black": [min(stretch["black"])] * n, "white": [max(stretch["white"])] * n}
        zoom, finer = plan
        nx, ny, whole = provider.xSize(), provider.ySize(), provider.extent()
        rx, ry = whole.width() / nx, whole.height() / ny

        def read(x: int, y: int, w: int, h: int) -> tuple:
            area = QgsRectangle(whole.xMinimum() + x * rx, whole.yMaximum() - (y + h) * ry,
                                whole.xMinimum() + (x + w) * rx, whole.yMaximum() - y * ry)
            return read_bands(provider, s.bands, area, w, h, s.no_data, strict=True)  # (whole, or not kept)

        m = s.correction.margin
        window = (zoom.x.first - m, zoom.y.first - m, zoom.x.last + 1 + m, zoom.y.last + 1 + m)
        key = (self.state.serial, tuple(s.bands), tuple(s.no_data), whole.toString(6))
        try:
            drawn = cleaning.picture(read, (nx, ny), key, window, finer, stretch, s.clean, lambda: canceled(feedback))
        except ReadFailed:
            return None  # (drawn as without クリーニング: what can be read of it)
        return None if drawn is None else (zoom, drawn)

    def zoom(self, extent: QgsRectangle, width: int, height: int):
        """
        How a drawing zoomed in is interpolated (拡大時の補間); None to draw the map's pixels as before: not zoomed in,
        nearest chosen, colour classes (a class is never mixed with the next), or クイックパンシャープン (its detail is
        the pan's, finer than the image's own pixels).
        """
        if self.settings.classes or self.state.pan is not None:
            return None
        return lagrange.zoomed(self.input(), extent, width, height)

    def warpable(self) -> bool:
        """Whether a copy of it may draw the image warped into the map's CRS (qgis_io/warp_draw.py): not with
        クイックパンシャープン (the pan is read in its own CRS, where the image lies)."""
        return self.state.pan is None

    def in_strips(self) -> bool:
        """Whether it may be drawn strip by strip (qgis_io/strips.py): not where DRA takes its range from what is drawn
        (no view told: a print), which would differ from strip to strip."""
        view = self.state.view
        return self.settings.dra is None or view is not None and not view.isEmpty()

    def statistics_from(self, provider, area: Optional[QgsRectangle]) -> None:
        """
        For a copy whose input is the image warped into the map's CRS (warp_draw): the statistics (DRA, the whole
        stretch) are read from the layer's own `provider`, `area` being what is drawn, in the layer's CRS (None: not
        known). The view they are taken over is kept in the layer's CRS: on the warped image it lies off the picture
        (no range: DRA did nothing, and 16-bit images were all white, 2026-12-22).
        """
        self._own = (provider, area)

    def shrink(self, extent: QgsRectangle, width: int, height: int):
        """
        How a drawing zoomed out between two pyramid levels reads the coarser one (縮小時のピラミッド); None to draw the
        map's pixels as before: not between two levels, クイックパンシャープン (the pan's detail), or a filter over
        neighbouring pixels (sharpen: its strength is in the pixels it is drawn at).
        """
        if self.state.pan is not None or self.settings.correction.margin:
            return None
        return coarser_level.shrunk(self, extent, width, height)

    def smooth(self, extent: QgsRectangle, width: int, height: int, feedback=None) -> Optional[tuple]:
        """
        The picture bands and the mask of pixels that count as `read_bands` gives them (with the sharpen's margin), each
        map pixel made of every image pixel it covers (縮小・拡大をなめらかに, qgis_io/smooth_read.py); None to read them as
        before: colour classes (never mixed), クイックパンシャープン (the pan's detail), an image it does not read.
        """
        if self.settings.classes or self.state.pan is not None:
            return None
        bands, provider = self.settings.bands, self.input()
        alpha = alpha_band(provider)
        area, w, h = self._with_margin(extent, width, height)
        made = smooth_read.read(provider, bands, area, w, h, feedback, 0 if alpha in bands else alpha, self.settings.no_data)
        if made is None:
            return None
        return [made.bands[b] for b in bands], np.ones((h, w), dtype=bool) if made.hidden is None else ~made.hidden

    # ---- the picture ----

    def _with_margin(self, extent: QgsRectangle, width: int, height: int) -> tuple:
        """What is read to draw `extent`: with the correction's `margin` pixels more each side (extent, width, height)."""
        m = 0 if self.settings.classes else self.settings.correction.margin
        if not m:
            return extent, width, height
        px, py = extent.width() / width, extent.height() / height
        return (QgsRectangle(extent.xMinimum() - m * px, extent.yMinimum() - m * py, extent.xMaximum() + m * px,
                             extent.yMaximum() + m * py), width + 2 * m, height + 2 * m)

    def eight_bit(self) -> bool:
        if self._eight_bit is None:
            p = self.input()
            self._eight_bit = all(p.dataType(b) in EIGHT_BIT for b in self.settings.bands)
        return self._eight_bit

    def _drawing(self, extent: QgsRectangle, width: int, height: int, feedback=None,
                 read: Optional[tuple] = None) -> Optional[tuple]:
        """
        What drawing `extent` takes: the picture bands read (with the sharpen's
        `m` pixels more each side; `read`: already), the mask of pixels that count,
        the raw black and white, and the steps with DRA resolved; None when called off.
        """
        s = self.settings
        correction = Pipeline() if s.classes else s.correction
        m = correction.margin
        read_extent, rw, rh = self._with_margin(extent, width, height)
        link = self.state.pan
        if link is not None:
            read = link.sharpened(s.bands, read_extent, rw, rh, s.no_data, feedback)
        elif read is None:
            read = self.smooth(extent, width, height, feedback)
        bands, valid = read if read is not None else read_bands(self.input(), s.bands, read_extent, rw, rh, s.no_data, feedback)
        if canceled(feedback):
            return None
        try:
            black, white, ops = self.ranges(extent, correction, feedback, (bands, valid))
        except CalledOff:
            return None
        if canceled(feedback):
            return None
        return bands, valid, black, white, ops, m

    def _rows(self, drawing: tuple, width: int):
        """Output rows y0..y1 as H×W×4 RGBA: the correction on those rows and `m` more each side (what the whole would give)."""
        bands, valid, black, white, ops, m = drawing
        mode = "gray" if len(self.settings.bands) == 1 else "rgb"
        palette = self.settings.palette

        def rows(y0: int, y1: int) -> np.ndarray:
            a0, a1 = y0, y1 + 2 * m
            rgba = stretch_to_rgba([b[a0:a1] for b in bands], valid[a0:a1], black, white)
            out = process(rgba, ops, mode=mode)[m:m + y1 - y0, m:m + width]
            return out if palette is None else apply_palette(out, palette)

        return rows

    @staticmethod
    def _strips(height: int, strip, feedback=None) -> None:
        """Runs `strip(y0, y1)` over the rows in parts, in threads (NumPy lets go of the GIL); a part called off is skipped."""
        def part(y0: int, y1: int) -> None:
            if not canceled(feedback):
                strip(y0, y1)

        parts = min(THREADS, max(1, height // STRIP))
        cuts = [round(i * height / parts) for i in range(parts + 1)]
        if parts == 1:
            part(0, height)
        else:
            list(_pool().map(lambda i: part(cuts[i], cuts[i + 1]), range(parts)))

    def render(self, extent: QgsRectangle, width: int, height: int, feedback=None) -> np.ndarray:
        """The corrected H×W×4 uint8 RGBA of `extent` (transparent when called off)."""
        out = np.zeros((height, width, 4), dtype=np.uint8)
        drawing = self._drawing(extent, width, height, feedback)
        if drawing is None:
            return out
        rows = self._rows(drawing, width)

        def strip(y0: int, y1: int) -> None:
            out[y0:y1] = rows(y0, y1)

        self._strips(height, strip, feedback)
        return out

    def argb(self, extent: QgsRectangle, width: int, height: int, feedback=None,
             read: Optional[tuple] = None) -> Optional[np.ndarray]:
        """
        What `block` draws: the H×W premultiplied ARGB32 (numbers 0xAARRGGBB)
        of `extent` at the renderer's opacity, as `render` and then
        premultiplying give it; None when called off. A correction of
        per-channel steps alone (all but saturation and sharpen) is one table
        lookup per band from the raw values to the colour drawn. `read`: the
        bands already read (`smooth`).
        """
        drawing = self._drawing(extent, width, height, feedback, read)
        if drawing is None:
            return None
        bands, valid, black, white, ops, m = drawing
        opacity = self.opacity()
        out = np.empty((height, width), dtype=np.uint32)
        luts = None if m else self._luts(bands, black, white, ops, opacity)
        if luts is not None:
            every = bool(valid.all())

            def strip(y0: int, y1: int) -> None:
                acc = _drawn(luts[0], bands[0][y0:y1])
                for lut, band in zip(luts[1:], bands[1:]):
                    acc |= _drawn(lut, band[y0:y1])
                if not every:
                    acc[~valid[y0:y1]] = 0
                out[y0:y1] = acc
        else:
            rows = self._rows(drawing, width)

            def strip(y0: int, y1: int) -> None:
                out[y0:y1] = premultiplied(rows(y0, y1), opacity)

        self._strips(height, strip, feedback)
        return None if canceled(feedback) else out

    def _luts(self, bands: list, black, white, ops: list, opacity: float) -> Optional[list]:
        """
        Per picture band, the premultiplied ARGB32 share of each raw value (or
        each code, for types without a table) when the correction is per-channel
        steps alone: one band gives the whole colour (gray, or through the colour
        scale), three their R, G and B (alpha with R). None for any other.
        """
        s = self.settings
        gray = len(s.bands) == 1
        palette = s.palette
        if palette is not None and not gray:
            return None
        key = (tuple(b.dtype.str for b in bands), tuple(float(x) for x in black), tuple(float(x) for x in white),
               json.dumps(ops, sort_keys=True, default=str), gray, json.dumps(s.color, sort_keys=True) if s.color else "",
               float(opacity))
        with _LUTS_LOCK:
            luts = _LUTS.get(key, False)
        if luts is not False:
            return luts
        tables = channel_tables(ops, "gray" if gray else "rgb")
        luts = None
        if tables is not None:
            if gray:
                colours = [_argb_of(tables[0], palette, opacity)]
            else:
                shares = [_argb_of(t, None, opacity) for t in tables]
                # R with alpha, G, B: OR-ed together per pixel.
                colours = [shares[0] & np.uint32(0xFFFF0000), shares[1] & np.uint32(0x0000FF00), shares[2] & np.uint32(0x000000FF)]
            luts = []
            for c, colour in enumerate(colours):
                raw = code_table(bands[c].dtype, black[c], white[c])
                if raw is not None:
                    luts.append((colour[raw[0]], raw[1], None))
                else:
                    luts.append((colour, None, (black[c], white[c])))
        with _LUTS_LOCK:
            while len(_LUTS) >= LUTS_KEPT:
                _LUTS.pop(next(iter(_LUTS)))
            _LUTS[key] = luts
        return luts

    def ranges(self, extent: QgsRectangle, correction: Pipeline, feedback=None, drawn: Optional[tuple] = None) -> tuple:
        """
        The raw black and white per band, and the steps with DRA resolved; CalledOff once the drawing is. `drawn`: what is
        drawn (bands, valid), its own range the last resort.
        """
        s = self.settings
        if s.classes:
            # Classes take the values as read, stretched over the classes' own range (no correction).
            lo, hi = class_range(s.classes)
            return [lo] * len(s.bands), [hi] * len(s.bands), []
        n = len(s.bands)
        dra = correction.get("autoStretch")
        ops = list(correction.ops)
        if self.eight_bit():
            black, white = [0.0] * n, [255.0] * n
            if dra:
                hist = self._view_stats(extent, eight=True, feedback=feedback)
                ops = resolve_ops(ops, hist)
            return black, white, ops
        if dra:
            stretch = self._view_stats(extent, eight=False, options=dra, feedback=feedback)
            ops = [op for op in ops if op["op"] != "autoStretch"]
            if stretch is None:
                stretch = self._whole_stretch(feedback)
        else:
            stretch = self._whole_stretch(feedback)
        if stretch is None:
            stretch = _statistics(drawn, False, dra or WHOLE_STRETCH, whole=True)
        if stretch is None:
            return [0.0] * n, [1.0] * n, ops  # (nothing to draw)
        return stretch["black"], stretch["white"], ops

    def _statistics_input(self):
        """The provider the statistics are read from: the layer's own, in its CRS."""
        return self._own[0] if self._own is not None else self.input()

    def _key(self) -> tuple:
        return (tuple(self.settings.bands), tuple(self.settings.no_data))

    def _coarse(self, area: QgsRectangle, provider=None, ground: float = 0.0, feedback=None):
        """
        The picture bands of `area` read coarsely: at most STATS_SIZE a side, or
        (`ground` > 0) at that size of a pixel on the ground, never finer than
        the image. `provider` is another layer's (a share's member). For a
        drawing (`feedback`), a large image without a pyramid is read in strips
        (qgis_io/strips.py): CalledOff between two once it is called off.
        ReadFailed when the image cannot be read.
        """
        p = provider if provider is not None else self._statistics_input()
        if any(b > p.bandCount() for b in self.settings.bands):
            return None
        layer_extent = p.extent()
        area = area.intersect(layer_extent)
        if area.isEmpty():
            return None
        xres = layer_extent.width() / max(1, p.xSize()) if p.capabilities() & p.Size else 0
        yres = layer_extent.height() / max(1, p.ySize()) if p.capabilities() & p.Size else 0
        if ground > 0:
            w = max(1, min(STATS_SIZE, int(round(area.width() / max(ground, xres)))))
            h = max(1, min(STATS_SIZE, int(round(area.height() / max(ground, yres)))))
        else:
            w, h = _coarse_size(area, layer_extent, xres, yres)
        rows = h
        if feedback is not None:
            levels = getattr(self, coarser_level.ATTRIBUTE, None) if provider is None else None
            rows = strips.rows_at_once(p, area, w, h, levels or ())
        if rows >= h:
            return read_bands(p, self.settings.bands, area, w, h, self.settings.no_data, strict=True)
        parts = []
        for _y, n, part in strips.cut(area, h, rows):
            if canceled(feedback):
                raise CalledOff()
            parts.append(read_bands(p, self.settings.bands, part, w, n, self.settings.no_data, strict=True))
        return [np.concatenate(band) for band in zip(*(arrays for arrays, _v in parts))], np.concatenate([v for _a, v in parts])

    def _share(self) -> Optional[GroupShare]:
        key = self.settings.share
        share = _shares.get(key) if key else None
        return share if share is not None and share.members else None

    def _shared_stats(self, share: GroupShare, eight: bool, options: Optional[dict], whole: bool, feedback=None):
        """
        The statistics over every member of `share` (as `_view_stats` and
        `_whole_stretch` take them for one layer): each member's view (the
        canvas's, in its CRS) read at one ground size, or (`whole`, or no view
        known) each whole image at most STATS_SIZE a side. Those of a view
        there is no range in are the last there were; those without a member
        that could not be read are taken again after reconnect.AGAIN seconds.
        """
        opts = json.dumps(options, sort_keys=True) if options else ""
        with held(share.lock, feedback):
            members = list(share.members.items())
            views = [None if whole else st.view for _id, (_p, st) in members]
            if not any(v is not None and not v.isEmpty() for v in views):
                whole = True
            areas = tuple((i, "" if whole else (v.toString(6) if v is not None else "-")) for (i, _m), v in zip(members, views))
            what = ("whole" if whole else "view", eight, opts) + self._key()
            key = what + (areas,)
            if not whole and self.settings.locked and share.kept is not None and share.kept[0] == what:
                return share.kept[1]
            if share.until.get(key, float("inf")) <= time.monotonic():
                share.cache.pop(key, None)
            if key not in share.cache:
                missing: list = []

                def one(item):
                    (layer_id, (provider, _st)), view = item
                    try:
                        if whole:
                            return self._coarse(provider.extent(), provider, feedback=feedback)
                        if view is not None and not view.isEmpty():
                            return self._coarse(view, provider, max(view.width(), view.height()) / STATS_SIZE, feedback)
                    except ReadFailed:
                        missing.append(layer_id)
                    return None

                # Each member from its own provider, so in threads (in the members' order: the same statistics).
                items = list(zip(members, views))
                reads = list(_reads().map(one, items)) if len(items) > 1 else [one(item) for item in items]
                result = _statistics(_flat(reads), eight, options, whole)
                for old in [k for k in share.cache if k[0] == "view"][:-8]:
                    del share.cache[old]
                share.cache[key] = result
                for old in [k for k in share.until if k not in share.cache]:
                    del share.until[old]
                share.until.pop(key, None)
                if missing:
                    share.until[key] = time.monotonic() + reconnect.AGAIN
            result = share.cache[key]
            if whole:
                return result
            if result is not None and key not in share.until:
                share.kept = (what, result)
            elif result is None and share.kept is not None and share.kept[0] == what:
                return share.kept[1]
            return result

    def _whole_stretch(self, feedback=None) -> Optional[dict]:
        share = self._share()
        if share is not None:
            return self._shared_stats(share, False, WHOLE_STRETCH, whole=True, feedback=feedback)
        key = ("whole",) + self._key()
        st = self.state
        with held(st.lock, feedback):
            if key not in st.cache:
                try:
                    read = self._coarse(self._statistics_input().extent(), feedback=feedback)
                except ReadFailed:
                    return None  # (not kept)
                st.cache[key] = _statistics(read, False, WHOLE_STRETCH, whole=True)
            return st.cache[key]

    def _view_stats(self, extent: QgsRectangle, eight: bool, options: Optional[dict] = None, feedback=None):
        """
        The DRA statistics of the view: a histogram of 8-bit codes, or the raw stretch. The last there were where the
        view has none (off the image, one value everywhere) or cannot be read now; None without any.
        """
        share = self._share()
        if share is not None:
            return self._shared_stats(share, eight, options, whole=False, feedback=feedback)
        st = self.state
        if st.view is not None and not st.view.isEmpty():
            area = st.view
        else:
            area = extent if self._own is None else self._own[1] or self._own[0].extent()
        opts = json.dumps(options, sort_keys=True) if options else ""
        what = (eight, opts) + self._key()
        key = ("view", eight, opts, area.toString(6)) + self._key()
        with held(st.lock, feedback):
            last = st.kept[1] if st.kept is not None and st.kept[0] == what else None
            if self.settings.locked and last is not None:
                return last
            if key not in st.cache:
                try:
                    result = _statistics(self._coarse(area, feedback=feedback), eight, options)
                except ReadFailed:
                    return last  # (not kept)
                # Views come and go; keep only the latest few.
                for old in [k for k in st.cache if k[0] == "view"][:-8]:
                    del st.cache[old]
                st.cache[key] = result
            if st.cache[key] is None:
                # (範囲を固定 turned on over such a view keeps the last range there was too.)
                return last
            st.kept = (what, st.cache[key])
            return st.cache[key]

    # ---- in the project ----

    def legendSymbologyItems(self):  # noqa: N802 (QGIS's name)
        """The classes, for the layer's legend (a smooth scale has none, as QGIS's own renderers in the layer tree)."""
        classes = self.settings.classes
        if not classes:
            return []
        return [(c.get("label") or str(c["value"]), QColor(*rgba_of(c["color"])))
                for c in sorted(classes["classes"], key=lambda c: c["value"])]

    def _pseudo_color(self, stretch: Optional[dict]) -> QgsSingleBandPseudoColorRenderer:
        """QGIS's single-band pseudo-colour renderer with the classes or the scale (over the raw stretch, without the correction)."""
        s = self.settings
        classes = s.classes
        shader = QgsColorRampShader()
        if classes:
            items = sorted(classes["classes"], key=lambda c: c["value"])
            exact = classes["kind"] == "exact"
            shader.setColorRampType(QgsColorRampShader.Type.Exact if exact else QgsColorRampShader.Type.Discrete)
            ramp = [QgsColorRampShader.ColorRampItem(float("inf") if not exact and i == len(items) - 1 else c["value"],
                                                     QColor(*rgba_of(c["color"])), c.get("label") or str(c["value"]))
                    for i, c in enumerate(items)]
            lo, hi = class_range(classes)
        else:
            lo, hi = (stretch["black"][0], stretch["white"][0]) if stretch else (0.0, 255.0)
            palette = s.palette
            shader.setColorRampType(QgsColorRampShader.Type.Interpolated)
            # Every 8th code of the palette (the fade and the reverse come with it).
            ramp = [QgsColorRampShader.ColorRampItem(lo + (hi - lo) * v / 255, QColor(*(int(x) for x in palette[v])), "")
                    for v in list(range(0, 256, 8)) + [255]]
        shader.setColorRampItemList(ramp)
        shader.setMinimumValue(lo)
        shader.setMaximumValue(hi)
        raster_shader = QgsRasterShader(lo, hi)
        raster_shader.setRasterShaderFunction(shader)
        return QgsSingleBandPseudoColorRenderer(self.input(), s.bands[0], raster_shader)

    def fallback(self) -> Optional[QgsRasterRenderer]:
        """QGIS's own renderer with the same raw stretch (for the project file, and QGIS without the plugin)."""
        p = self.input()
        if p is None:
            return None
        s = self.settings
        stretch = None
        if not self.eight_bit():
            try:
                stretch = self._whole_stretch()
            except Exception:  # noqa: BLE001 (no statistics: QGIS's own min and max)
                stretch = None
            if stretch is None and self.state.kept is not None and isinstance(self.state.kept[1], dict):
                stretch = self.state.kept[1]  # (the image cannot be read now: DRA's last)

        def enhancement(i: int, band: int) -> QgsContrastEnhancement:
            ce = QgsContrastEnhancement(p.dataType(band))
            ce.setContrastEnhancementAlgorithm(QgsContrastEnhancement.ContrastEnhancementAlgorithm.StretchToMinimumMaximum)
            if stretch:
                ce.setMinimumValue(stretch["black"][i])
                ce.setMaximumValue(stretch["white"][i])
            else:
                ce.setMinimumValue(0)
                ce.setMaximumValue(255)
            return ce

        if len(s.bands) == 1 and s.color:
            r = self._pseudo_color(stretch)
        elif len(s.bands) == 1:
            r = QgsSingleBandGrayRenderer(p, s.bands[0])
            r.setContrastEnhancement(enhancement(0, s.bands[0]))
        else:
            r = QgsMultiBandColorRenderer(p, *s.bands)
            r.setRedContrastEnhancement(enhancement(0, s.bands[0]))
            r.setGreenContrastEnhancement(enhancement(1, s.bands[1]))
            r.setBlueContrastEnhancement(enhancement(2, s.bands[2]))
        r.copyCommonProperties(self, True)
        return r


def in_strips(height: int, strip, feedback=None) -> None:
    """Runs `strip(y0, y1)` over `height` rows in parts, in the drawing's threads (as the renderer's own steps)."""
    EnhanceRenderer._strips(height, strip, feedback)


def rgba_of(color) -> tuple:
    c = [int(round(float(x))) for x in list(color)[:4]]
    return tuple(c + [0] * (3 - len(c)) + ([255] if len(c) < 4 else []))[:4]


def enhance_renderer(layer: QgsRasterLayer) -> Optional[EnhanceRenderer]:
    r = layer.renderer()
    return r if isinstance(r, EnhanceRenderer) else None


#: Renderers put on layers. A layer made in C++ (opened from a project or by QGIS) has a Python wrapper only
#: while Python holds it, and the renderer handed to it lives only as long as that wrapper: without this, the
#: Python half of the renderer goes and QGIS draws the layer with the plain base renderer.
_kept: set = set()


def _keep(renderer: EnhanceRenderer) -> None:
    for r in [r for r in _kept if sip.isdeleted(r)]:
        _kept.discard(r)
    _kept.add(renderer)


def apply(layer: QgsRasterLayer, settings: EnhanceSettings, state: Optional[EnhanceState] = None) -> EnhanceRenderer:
    """
    Draws the layer with the correction (or updates it) and keeps the settings
    on the layer. `state`: a new renderer's, that of the one the layer had
    before it was moved to a new source (位置ずらし: the same pixels elsewhere),
    so the view and a 範囲を固定 range stay; the views' statistics are dropped.
    """
    current = enhance_renderer(layer)
    if current is not None:
        bands_changed = current.settings.bands != settings.bands or current.settings.no_data != settings.no_data
        current.settings = settings
        if bands_changed:
            current._eight_bit = None
            current.state.clear()
        renderer = current
    else:
        if state is not None:
            state.clear_views()
        renderer = EnhanceRenderer(layer.dataProvider(), settings, state)
        old = layer.renderer()
        if old is not None:
            renderer.copyCommonProperties(old, True)
        layer.setRenderer(renderer)
        _keep(renderer)
    _join(layer, renderer, moved=state is not None)
    layer.setCustomProperty(PROPERTY, settings.to_json())
    layer.triggerRepaint()
    return renderer


def remove(layer: QgsRasterLayer) -> None:
    """Back to QGIS's own renderer (the same bands and raw stretch)."""
    current = enhance_renderer(layer)
    if current is not None:
        fallback = current.fallback()
        if fallback is not None:
            layer.setRenderer(fallback)
        _kept.discard(current)
    forget([layer.id()])
    layer.removeCustomProperty(PROPERTY)
    layer.triggerRepaint()


def restore_layer(layer, state: Optional[EnhanceState] = None) -> bool:
    """Puts the correction kept on a layer (opened from a project, or given a new source) back; True when it did."""
    if not isinstance(layer, QgsRasterLayer) or enhance_renderer(layer) is not None:
        return False
    text = layer.customProperty(PROPERTY)
    if not text:
        return False
    try:
        settings = EnhanceSettings.from_json(str(text))
    except (ValueError, TypeError):
        return False
    if any(b < 1 or b > layer.bandCount() for b in settings.bands):
        return False
    apply(layer, settings, state)
    return True


def view_histograms(provider, settings: EnhanceSettings, state: EnhanceState, view: QgsRectangle) -> dict:
    """
    Counts (256 per channel, one for gray) of the area in view before and
    after the correction (and the colour scale, counted as the image's
    colour mode, as the viewer counts what it shows), read at most
    STATS_SIZE a side. `provider` must be the caller's own (a clone, off the
    main thread).
    """
    r = EnhanceRenderer(provider, settings, state)
    try:
        read = r._coarse(view)
    except ReadFailed:
        read = None
    if read is None:
        return {"before": [], "after": []}
    bands, valid = read
    black, white, ops = r.ranges(view.intersect(provider.extent()), settings.correction, None, read)
    gray = len(settings.bands) == 1
    before = stretch_to_rgba(bands, valid, black, white)
    after = process(before, ops, mode="gray" if gray else "rgb")
    palette = settings.palette
    if palette is None:
        return {"before": channel_bins(before, gray), "after": channel_bins(after, gray)}
    shown = count_pixels(apply_palette(after, palette), "gray" if gray else "rgb").bins
    return {"before": channel_bins(before, gray), "after": [b.astype(np.int64) for b in shown]}


def sum_histograms(parts: list) -> dict:
    """
    The histograms of several layers (`view_histograms`' results) added up:
    those counted as the first one with pixels is (gray or RGB).
    """
    out: dict = {"before": [], "after": []}
    for part in parts:
        for which in ("before", "after"):
            channels = part.get(which) or []
            if not channels:
                continue
            if not out[which]:
                out[which] = [np.asarray(c, dtype=np.int64).copy() for c in channels]
            elif len(channels) == len(out[which]):
                out[which] = [a + np.asarray(c, dtype=np.int64) for a, c in zip(out[which], channels)]
    return out


def value_histogram(provider, settings: EnhanceSettings) -> Optional[RasterHistogram]:
    """
    The values of the whole image's first picture band (read at most
    STATS_SIZE a side), as the viewer's getValueHistogram: the raw values of
    16-bit and float images, the codes 0..255 of 8-bit ones. For classes;
    `provider` must be the caller's own (a clone, off the main thread).
    """
    one = replace(settings, bands=settings.bands[:1], color=None)
    r = EnhanceRenderer(provider, one, EnhanceState())
    try:
        read = r._coarse(provider.extent())
    except ReadFailed:
        read = None
    if read is None:
        return None
    bands, valid = read
    if r.eight_bit():
        codes = np.clip(np.asarray(bands[0])[valid].astype(np.int64), 0, 255)
        return RasterHistogram((0.0, 255.0), [np.bincount(codes, minlength=256).astype(np.float64)], int(codes.size)) \
            if codes.size else None
    return sample_raster_histogram(bands, valid)


def set_view(layer: QgsRasterLayer, view: Optional[QgsRectangle]) -> None:
    """The area in view, in the layer's CRS, for DRA."""
    r = enhance_renderer(layer)
    if r is not None:
        r.state.view = QgsRectangle(view) if view is not None else None


def with_pipeline(settings: EnhanceSettings, pipeline: Pipeline) -> EnhanceSettings:
    return replace(settings, pipeline=pipeline.to_json())
