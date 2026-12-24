"""
画像を MIKAGE が自分で描く (tsudo, 2026-12-22: 「A・B・C をすべて作る」): 回した地図をなめらかに (`rasterSpeed.smoothTurn`)、
ピラミッドのない大きな画像を途中から見せて速く (`rasterSpeed.partsFirst`). The arithmetic: core/image_draw.py.

A layer hands QGIS its drawing for each map (QgsMapLayer.createMapRenderer). The layers MIKAGE makes for an image
(qgis_io/image_layer.py; カタログ, 新着画像) hand it `ImageDrawing` where it does better than QGIS's own:

- a turned map (「向き」): QGIS turns its picture of the image without mixing pixels (SmoothPixmapTransform is off in
  its source): broken lines, jagged edges. Here the same pixels are turned smoothly, taken on the image's own pixels
  where the map's are nearly as large. Colour classes (paletted, 画像補正's classes) are never mixed: QGIS draws them.
- a large image without a pyramid on the screen: QGIS shows nothing until the whole of it is read. Here it is read in
  parts by several readers at once and shown as they come (QgsRenderContext.previewRenderPainter: the canvas shows it
  every 250 ms, over the last drawing), a coarse picture first where the file allows it.

Everything else (`plan` says None) is QGIS's own drawing: an image with a pyramid on an upright map, a print as
vectors, clipping, data-defined properties, elevation. What is drawn is the layer's own pipe, copied as QGIS copies it
(any renderer, 画像補正, the filters, 座標系の置き直し), so the pixels are the same.

The copies are made in the main thread (as QGIS does) and used by one reader at a time. A drawing called off returns
at once: the parts being read end by themselves (each about a megapixel), holding only their own copies.
"""
from __future__ import annotations

import atexit
import math
import os
import threading
import time
import weakref
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Optional

import numpy as np
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QRectF
from qgis.PyQt.QtGui import QImage, QPaintEngine, QPainter
from qgis.core import (
    Qgis, QgsColorRampShader, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsCsException, QgsMapLayerRenderer,
    QgsRasterBlock, QgsRasterBlockFeedback, QgsRasterDataProvider, QgsRasterMinMaxOrigin, QgsRasterProjector, QgsRasterResampleFilter,
    QgsRectangle,
)

from ..core import image_draw as math_
from ..core.surround import pixels_read
from . import fast_draw, raster_reader, smooth_read, strips, warp_draw
from .local_copy_io import network_place

#: Turned maps drawn smoothly (`rasterSpeed.smoothTurn`; the person's 「縮小・拡大・回転した画像をなめらかに描画」 too), large
#: images without a pyramid in parts (`rasterSpeed.partsFirst`); both off with the speed settings.
SMOOTH_TURN = True
PARTS_FIRST = True
#: How many parts are read at once: from a disk of this PC (at most its cores), from a network folder or a URL
#: (most of the time is waiting)…
LOCAL_READERS = 4
#: …and from a disk where nothing is to be decompressed (as fast as the memory: more only wait for each other)…
PLAIN_READERS = 2
NETWORK_READERS = 8
#: A part read before that takes longer (s) is no longer in GDAL's memory.
AGAIN = 0.03
#: The most a layer's image is opened over for turned maps (one called off still reads as the next begins).
MOST_FILES = 6
#: …and of a turned map's picture that is only large (core/image_draw.bands).
BAND_READERS = 2
#: Read in parts: more than strips.AT_ONCE image pixels a band, and this many for each pixel drawn (a pyramid that
#: fits costs at most about 3).
MUCH = 6.0
#: Seconds between two showings of what is there so far (the canvas looks every 0.25 s).
SHOW = 0.2
#: A drawing that takes longer than this (s) keeps the last one on the screen meanwhile (stretched, as QGIS does).
SLOW = 0.1
#: The pixels of an image of another CRS than the map's, to its own (warp_draw.finer).
FINER = 0.97
#: The renderers whose neighbouring pixels may be mixed: colours of values, not classes.
MIXED = {"multibandcolor", "singlebandgray", "singlebandcolordata", "singlecolor"}
ARGB = QImage.Format.Format_ARGB32_Premultiplied

#: The longest wait (s) for the parts being read when the plugin is unloaded (a share that does not answer).
STOP = 10.0

_executor: Optional[ThreadPoolExecutor] = None
#: The parts being read.
_reading: set = set()


def set_on(smooth_turn: bool, parts_first: bool) -> bool:
    """The two as the settings file says (off with the speed settings); whether either changed."""
    global SMOOTH_TURN, PARTS_FIRST
    now = bool(smooth_turn), bool(parts_first)
    changed = now != (SMOOTH_TURN, PARTS_FIRST)
    SMOOTH_TURN, PARTS_FIRST = now
    return changed


def _readers() -> ThreadPoolExecutor:
    global _executor
    if _executor is None:
        _executor = ThreadPoolExecutor(max_workers=NETWORK_READERS, thread_name_prefix="mikage-draw")
    return _executor


def stop() -> None:
    """
    The readers' threads let go of and every file closed (the plugin is unloaded); a drawing later starts them again.
    The parts still being read (of drawings called off) are waited for: QGIS closing takes GDAL down next, and does not
    know of these threads (it crashed at the end, 2026-12-22).
    """
    global _executor
    executor, _executor = _executor, None
    if executor is not None:
        executor.shutdown(wait=False, cancel_futures=True)
        wait(list(_reading), timeout=STOP)
    for files in list(_all):
        files.forget()


# ---- what to draw, and whether MIKAGE does ------------------------------------------------------------------

@dataclass
class Plan:
    """
    The upright picture of the image for a map: `width` × `height` pixels of `size` map units from (`left`, `top`) in
    the map's CRS, put on the map turned by `rotation` with its corner at `corner` (`scale` map pixels to one of it).
    """
    left: float
    top: float
    size: float
    width: int
    height: int
    corner: tuple
    scale: float
    rotation: float
    #: Its pixels mixed as it is put on the map.
    smooth: bool
    #: Drawn in parts by several readers (none: at once by one); each shown as it comes, the coarse picture first
    #: (its pixels a side; None: not).
    parts: list = field(default_factory=list)
    readers: int = 1
    shown: bool = False
    coarse: Optional[int] = None

    def extent(self, x: int, y: int, width: int, height: int) -> QgsRectangle:
        """The area of its pixels `x`, `y`, `width` × `height` in the map's CRS."""
        return QgsRectangle(self.left + x * self.size, self.top - (y + height) * self.size,
                            self.left + (x + width) * self.size, self.top - y * self.size)


def mixable(renderer) -> bool:
    """Whether the picture's neighbouring pixels may be mixed: not colour classes."""
    kind = renderer.type()
    if kind == "satobsEnhance":
        return not renderer.settings.classes
    if kind == "singlebandpseudocolor":
        shader = renderer.shader()
        ramp = shader.rasterShaderFunction() if shader is not None else None
        return isinstance(ramp, QgsColorRampShader) and ramp.colorRampType() == QgsColorRampShader.Type.Interpolated
    return kind in MIXED


def _painted(context) -> bool:
    """Whether the map is painted as pixels (the canvas: no painter yet, or an image); a PDF or a printer is QGIS's."""
    painter = context.painter()
    if painter is None:
        return True
    engine = painter.paintEngine()
    return engine is not None and engine.type() == QPaintEngine.Type.Raster


def turns() -> bool:
    """Whether images on a turned map are drawn smoothly."""
    return SMOOTH_TURN and smooth_read.personal()


def wanted(context) -> bool:
    """Whether MIKAGE may draw an image for this map: a turned one, or the canvas (large images in parts)."""
    return (bool(context.mapToPixel().mapRotation()) and turns()
            or PARTS_FIRST and context.testFlag(Qgis.RenderContextFlag.RenderPartialOutput))


def follows_view(layer) -> bool:
    """Whether the layer's colours follow the map's area (最小値・最大値の設定 「表示範囲で更新」)."""
    try:
        return layer.renderer().minMaxOrigin().extent() == QgsRasterMinMaxOrigin.Extent.UpdatedCanvas
    except (AttributeError, RuntimeError):
        return False


def plan(layer, context) -> Optional[Plan]:
    """What MIKAGE draws of the layer for this map; None: QGIS draws it."""
    if not wanted(context):
        return None
    to_pixel = context.mapToPixel()
    rotation = to_pixel.mapRotation()
    on_screen = context.testFlag(Qgis.RenderContextFlag.RenderPartialOutput)
    if context.testFlag(Qgis.RenderContextFlag.RenderPreviewJob) or not layer.isValid() or layer.providerType() != "gdal":
        return None
    provider, pipe = layer.dataProvider(), layer.pipe()
    renderer = pipe.renderer()
    if renderer is None or renderer.input() is None:
        return None
    nx, ny = provider.xSize(), provider.ySize()
    if nx <= 0 or ny <= 0 or not rotation and nx * ny <= strips.AT_ONCE:
        return None
    elevation = layer.elevationProperties()
    if (elevation is not None and elevation.hasElevation() or pipe.dataDefinedProperties().hasActiveProperties()
            or context.clippingRegions() or not _painted(context)):
        return None
    whole = _placed(layer, context)
    if whole is None:
        return None
    mixes = mixable(renderer)
    turned = bool(rotation) and mixes and turns()
    w, h, ratio = to_pixel.mapWidth(), to_pixel.mapHeight(), max(1.0, context.devicePixelRatio())
    step = to_pixel.mapUnitsPerPixel() / ratio
    corners = [to_pixel.toMapCoordinates(x, y) for x, y in ((0, 0), (w, 0), (w, h), (0, h))]
    seen = QgsRectangle(min(p.x() for p in corners), min(p.y() for p in corners),
                        max(p.x() for p in corners), max(p.y() for p in corners))
    other = _other_crs(context)
    levels = strips.levels_of(provider)
    if rotation:
        size, own = step, False
        pixel = min(whole.width() / nx, whole.height() / ny)
        if other:
            pixel *= FINER  # (a little finer than GDAL's warp of the image: it interpolates it on these pixels)
        if turned and max(whole.width() / nx, whole.height() / ny) < 1.5 * pixel and getattr(renderer, "warpable", lambda: True)():
            size, own = math_.grid(step, pixel, levels)
        seen.grow(2 * size)  # (what the smoothing mixes in at the map's edges)
        seen = seen.intersect(whole)
        if seen.isEmpty():
            return None
        ox, oy = (whole.xMinimum(), whole.yMaximum()) if own else (seen.xMinimum(), seen.yMaximum())
        left, width = math_.snapped(seen.xMinimum(), seen.xMaximum(), ox, size)
        up, height = math_.snapped(-seen.yMaximum(), -seen.yMinimum(), -oy, size)
        top = -up
        at = to_pixel.transform(left, top)
        corner, scale = (at.x(), at.y()), size / step / ratio
    else:
        # The pixels QGIS draws: out to whole pixels of the map.
        seen = seen.intersect(whole)
        if seen.isEmpty():
            return None
        a, b = to_pixel.transform(seen.xMinimum(), seen.yMaximum()), to_pixel.transform(seen.xMaximum(), seen.yMinimum())
        x0, y0, x1, y1 = math.floor(a.x()), math.floor(a.y()), math.ceil(b.x()), math.ceil(b.y())
        at = to_pixel.toMapCoordinates(x0, y0)
        left, top, size, corner, scale = at.x(), at.y(), step, (x0, y0), 1 / ratio
        width, height = math.floor((x1 - x0) * ratio), math.floor((y1 - y0) * ratio)
    if width <= 0 or height <= 0:
        return None
    out = Plan(left, top, size, width, height, corner, scale, rotation, turned)
    needed = _needed(out, corners) if rotation else None
    # (画像補正's DRA over what is drawn, no view told: not the same from part to part.)
    in_parts = getattr(renderer, "in_strips", lambda: True)()
    if PARTS_FIRST and on_screen and in_parts:
        _in_parts(out, provider, whole, levels, other, (w * ratio, h * ratio), needed, layer)
    if turned and not out.parts and in_parts:
        out.parts = math_.bands(width, height, needed)
        out.readers = min(BAND_READERS, max(1, len(out.parts)))
    return out if turned or out.parts else None


def _needed(out: Plan, corners):
    """The columns of `out`'s picture that the map (its `corners`, in order) shows of some rows, and what smoothing mixes in."""
    outline = [((p.x() - out.left) / out.size, (out.top - p.y()) / out.size) for p in corners]

    def needed(y: int, rows: int) -> tuple:
        first, last = math_.columns_in(outline, y - 2, rows + 4)
        return first - 2, last + 2
    return needed


def _in_parts(out: Plan, provider, whole, levels, other: bool, screen: tuple, needed, layer) -> None:
    """`out` read in parts when it costs much: more than strips.AT_ONCE pixels a band, without a pyramid that fits."""
    nx, ny = provider.xSize(), provider.ySize()
    step = out.size * nx / whole.width(), out.size * ny / whole.height()
    drawn = float(out.width) * out.height
    read = pixels_read(drawn * step[0] * step[1], drawn, levels)
    if read <= strips.AT_ONCE or read <= MUCH * drawn:
        return
    # (GDAL warps an image of another CRS block by block: as one in tiles.)
    block = (512, 128) if other else (max(1, provider.xBlockSize()), max(1, provider.yBlockSize()))
    offset = ((out.left - whole.xMinimum()) / out.size * step[0], (whole.yMaximum() - out.top) / out.size * step[1])
    far = _far(layer)
    out.parts = math_.parts(out.width, out.height, step, offset, (nx, ny), block, screen, needed,
                            math_.FAR_PART_PIXELS if far else math_.PART_PIXELS)
    if len(out.parts) < 2:
        out.parts = []
        return
    out.shown = True
    readers = NETWORK_READERS if far else PLAIN_READERS if not other and _plain(layer) else LOCAL_READERS
    out.readers = min(len(out.parts), readers if far else min(readers, os.cpu_count() or 1))
    if far:  # (from a disk the first parts are there as soon)
        out.coarse = math_.coarse_factor(*step, *block, out.width, out.height)


def _far(layer) -> bool:
    """Whether the image is read over the network."""
    source = layer.source()
    return source.startswith("/vsi") and not source.startswith("/vsimem") or "://" in source or network_place(source)


def _plain(layer) -> bool:
    """Whether the image's file is not compressed (as large as its pixels are)."""
    provider = layer.dataProvider()
    pixels = sum(QgsRasterBlock.typeSize(provider.sourceDataType(band)) for band in range(1, provider.bandCount() + 1))
    try:
        return os.path.getsize(layer.source()) >= pixels * provider.xSize() * provider.ySize()
    except OSError:
        return False


def _other_crs(context) -> bool:
    transform = context.coordinateTransform()
    return transform.isValid() and transform.sourceCrs() != transform.destinationCrs()


def _placed(layer, context) -> Optional[QgsRectangle]:
    """The image's extent in the map's CRS, as QGIS sees it; None when it cannot be told."""
    transform = context.coordinateTransform()
    out = layer.extent()
    if transform.isValid() and transform.sourceCrs() != transform.destinationCrs():
        try:
            transform = QgsCoordinateTransform(transform)
            transform.setBallparkTransformsAreAppropriate(True)
            out = transform.transformBoundingBox(out)
        except QgsCsException:
            return None
    return out if out.isFinite() and not out.isEmpty() else None


# ---- the image's file, opened several times over ------------------------------------------------------------

class Opened:
    """The layer's image opened once more: when first read, in the thread that reads it (a share takes a while)."""

    def __init__(self, make, spare):
        self._make = make
        #: What reads it where it cannot be opened anew: a copy of the layer's provider (made in the main thread).
        self._spare = spare
        self.provider = None

    def get(self) -> QgsRasterDataProvider:
        if self.provider is None:
            self.provider, self._make, self._spare = self._make() or self._spare, None, None
        return self.provider

    def follow(self, make, like) -> None:
        """As the layer's provider is set now (main thread)."""
        if self.provider is None:
            self._make = make
        else:
            warp_draw.set_like(self.provider, like)


#: Those of every layer.
_all: "weakref.WeakSet[Files]" = weakref.WeakSet()


class Files:
    """
    A layer's image opened several times over, for the parts read at once, kept between drawings: GDAL keeps in memory
    what each has read. Those of a drawing called off come back as they end. Each opens the file for itself (not a copy
    of the layer's provider: QGIS keeps the files of those open after the layer is gone, see raster_reader.py).
    """

    def __init__(self):
        self._changed = threading.Condition()
        #: Which provider of the layer's they are as (its address and source: a layer read from another file has a new one).
        self._of: tuple = ()
        self._free: dict = {}
        self._names: set = set()
        self._next = 0
        #: Which has read a place of the image (core/image_draw.Part.places).
        self.read_by: dict = {}
        _all.add(self)

    def ready(self, layer, free: int, most: int) -> None:
        """(Main thread) `free` of them free if there are to be no more than `most`; as the layer's provider is set now."""
        provider = layer.dataProvider()
        of = sip.unwrapinstance(provider), layer.source()
        make = raster_reader.reader_later(layer)
        with self._changed:
            if of != self._of:
                self._forget()
                self._of = of
            for one in self._free.values():
                one.follow(make, provider)
            while len(self._free) < free and len(self._names) < most:
                self._names.add(self._next)
                self._free[self._next] = Opened(make, provider.clone())
                self._next += 1

    def free(self) -> list:
        with self._changed:
            return list(self._free)

    def names(self) -> set:
        with self._changed:
            return set(self._names)

    def take(self, name: int) -> Optional[Opened]:
        """One for a reading; None when another drawing took it meanwhile."""
        with self._changed:
            return self._free.pop(name, None)

    def give(self, name: int, opened: Opened) -> None:
        with self._changed:
            if name in self._names:
                self._free[name] = opened
            self._changed.notify_all()

    def wait(self, seconds: float) -> bool:
        """Until one comes back, at most `seconds`; False when none will (`forget`: the layer closed, another file)."""
        with self._changed:
            if not self._free and self._names:
                self._changed.wait(seconds)
            return bool(self._names)

    def forget(self) -> None:
        """All closed (those being read as they end)."""
        with self._changed:
            self._forget()

    def _forget(self) -> None:
        self._free.clear()
        self._names.clear()
        self.read_by.clear()
        self._of = ()
        self._changed.notify_all()


@atexit.register
def _at_exit() -> None:
    # Closed while GDAL and QGIS are there (Python would delete them after: a crash at the end).
    for files in list(_all):
        files.forget()


class Chain:
    """A copy of the layer's renderer, filters and projector (made in the main thread), for one reading at a time."""

    def __init__(self, layer, context):
        source = layer.pipe()
        first = source.at(0)
        self.pieces = []
        for i in range(1, source.size()):
            piece = source.at(i).clone()
            if isinstance(piece, warp_draw.WarpProjector):
                warp_draw.not_kept(piece)  # (it lives as long as this holds it)
            if not piece.setInput(self.pieces[-1] if self.pieces else first):
                raise RuntimeError(f"the pipe's {i} could not be copied")
            self.pieces.append(piece)
        stage = source.resamplingStage()
        transform = context.coordinateTransform()
        crs, target = QgsCoordinateReferenceSystem(), QgsCoordinateReferenceSystem()
        if transform.isValid():
            crs, target = layer.crs(), transform.destinationCrs()
            hint = QgsRasterDataProvider.ProviderCapability.ProviderHintCanPerformProviderResampling
            if crs != target and first.providerCapabilities() & hint:
                stage = Qgis.RasterResamplingStage.Provider  # (as QGIS does where it projects the image)
        self.in_provider = stage == Qgis.RasterResamplingStage.Provider
        for piece in self.pieces:
            if isinstance(piece, QgsRasterResampleFilter):
                piece.setOn(stage == Qgis.RasterResamplingStage.ResampleFilter)
            elif isinstance(piece, QgsRasterProjector):
                piece.setCrs(crs, target, context.transformContext())

    def renderer(self):
        return self.pieces[0]

    def image(self, name: int, provider, extent: QgsRectangle, width: int, height: int, feedback) -> Optional[QImage]:
        """The pixels of `extent` read by `provider` (`name`: Files's); None when there are none (off the image, called off)."""
        provider.enableProviderResampling(self.in_provider)
        if isinstance(self.pieces[-1], warp_draw.WarpProjector):
            self.pieces[-1].reader = name  # (the image warped: the same reader for the same places)
        self.pieces[0].setInput(provider)
        block = self.pieces[-1].block(1, extent, width, height, feedback)
        if block is None or block.isEmpty():
            return None
        image = block.image()
        if image.isNull() or image.width() != width or image.height() != height:
            return None
        return image if image.format() == ARGB else image.convertToFormat(ARGB)


def _pixels(image: QImage) -> np.ndarray:
    """The image's pixels (H × W uint32), without a copy: it is to live as long as they are used."""
    bits = image.constBits()
    bits.setsize(image.sizeInBytes())
    return np.frombuffer(bits, dtype=np.uint32).reshape(image.height(), image.bytesPerLine() // 4)[:, :image.width()]


# ---- drawing ------------------------------------------------------------------------------------------------

class ImageDrawing(QgsMapLayerRenderer):
    """MIKAGE's drawing of an image layer for a map (`plan`), made in the main thread and drawn in one of QGIS's."""

    def __init__(self, layer, context, what: Plan, files: Files, took: list):
        super().__init__(layer.id(), context)
        self.what = what
        self.files = files
        #: How long the layer's last drawing took (s): the layer's own list, for the next.
        self.took = took
        self.partial = what.shown or took[0] > SLOW
        self.fill = context.testFlag(Qgis.RenderContextFlag.RenderPartialOutput) or layer.opacity() < 1
        # (One called off is waited for only where the parts are small.)
        files.ready(layer, what.readers, what.readers if what.shown else MOST_FILES)
        self.chains = [Chain(layer, context) for _ in range(what.readers)]
        self.stopped = QgsRasterBlockFeedback()
        # (What is read for a part follows from the whole map: smooth_read.drawing_pixels.)
        self.stopped.setRenderContext(context)

    # ---- asked by QGIS in the main thread ----

    def feedback(self):
        return self.stopped

    def forceRasterRender(self):  # noqa: N802 (QGIS's name)
        return self.fill

    def flags(self):
        if self.partial:
            flag = Qgis.MapLayerRendererFlag
            return Qgis.MapLayerRendererFlags(flag.RenderPartialOutputs | flag.RenderPartialOutputOverPreviousCachedImage)
        return Qgis.MapLayerRendererFlags()

    # ---- in a drawing thread ----

    def render(self):
        started = time.perf_counter()
        try:
            try:
                done = self._parts() if self.what.parts else self._at_once()
            except Exception as error:  # noqa: BLE001 (drawn at once instead of an empty area)
                fast_draw._tell("MIKAGE の画像の描画: 一度に描画", error)
                done = self._at_once()
        except Exception as error:  # noqa: BLE001 (a drawing error must not take QGIS down; the area stays empty)
            fast_draw._tell("MIKAGE の画像の描画: 描画不可", error)
            done = False
        if done:
            self.took[0] = time.perf_counter() - started
        return done

    def _at_once(self) -> bool:
        whole = math_.Part(0, 0, self.what.width, self.what.height)
        got: list = []
        if not self._read([whole], self._part_image, lambda part, image: got.append(image), None):
            return False
        if got[0] is not None:
            self._put(self.renderContext().painter(), got[0])
        return True

    def _part_image(self, chain: Chain, name: int, provider, part) -> Optional[QImage]:
        return chain.image(name, provider, self.what.extent(*part.box), part.width, part.height, self.stopped)

    def _empty(self) -> tuple:
        """
        A transparent picture and its pixels, to be filled (the picture reads them: they are to live as long). Never
        painted on: Qt would then give the picture pixels of its own, and what is put in these would not be seen.
        """
        width, height = self.what.width, self.what.height
        pixels = np.zeros((height, width), dtype=np.uint32)  # (memory not touched costs nothing)
        return QImage(pixels.data, width, height, width * 4, ARGB), pixels

    def _put(self, painter, image: QImage, part=None, over: bool = False) -> None:
        """The picture (or `part` of it: x, y, width, height) on the map; `over`: in place of what is there."""
        if painter is None:
            return
        what = self.what
        x, y, width, height = part or (0, 0, what.width, what.height)
        fx, fy = image.width() / what.width, image.height() / what.height
        painter.save()
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, what.smooth or what.scale != 1 and not what.rotation)
            if over:
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
            painter.translate(*what.corner)
            if what.rotation:
                painter.rotate(what.rotation)
            if what.scale != 1:
                painter.scale(what.scale, what.scale)
            if part is None and fx == 1 and fy == 1:
                painter.drawImage(0, 0, image)
            else:
                painter.drawImage(QRectF(x, y, width, height), image, QRectF(x * fx, y * fy, width * fx, height * fy))
        finally:
            painter.restore()

    def _parts(self) -> bool:
        what = self.what
        whole, pixels = self._empty()
        left = list(what.parts)
        readers = self.files.names()
        known = sum(1 for part in left if math_.reader_of(part, self.files.read_by, readers) is not None)
        if what.coarse and known < len(left) / 2 and not self._coarse(whole, pixels):
            return False

        def take(part, image) -> None:
            pixels[part.y:part.y + part.height, part.x:part.x + part.width] = _pixels(image) if image is not None else 0

        def show(parts) -> None:
            painter = self.renderContext().previewRenderPainter() if what.shown else None
            for part in parts:
                self._put(painter, whole, part.box, over=True)

        if known:
            self._again(left, take, show)
        done = self._read(left, self._part_image, take, show if what.shown else None)
        if done:
            self._put(self.renderContext().painter(), whole)
        return done

    def _again(self, left: list, take, show) -> None:
        """
        The parts read before (removed from `left`), one after another in this thread: they are in GDAL's memory, and
        several threads would only wait for each other (Python runs one at a time). It ends where one is not.
        """
        files, stopped = self.files, self.stopped
        fresh: list = []
        shown = time.monotonic()
        for name in files.free():
            readers = files.names()
            own = [part for part in left if math_.reader_of(part, files.read_by, readers) == name]
            opened = files.take(name) if own else None
            if opened is None:
                continue
            try:
                for part in own:
                    if stopped.isCanceled():
                        return
                    began = time.perf_counter()
                    image = self._part_image(self.chains[-1], name, opened.get(), part)
                    if stopped.isCanceled():
                        return
                    take(part, image)
                    left.remove(part)
                    fresh.append(part)
                    if time.perf_counter() - began > AGAIN:
                        show(fresh)
                        return
                    if self.what.shown and time.monotonic() - shown >= SHOW:
                        show(fresh)
                        fresh = []
                        shown = time.monotonic()
            finally:
                files.give(name, opened)
        if left:
            show(fresh)

    def _coarse(self, whole: QImage, pixels: np.ndarray) -> bool:
        """The coarse picture, shown and put in `whole` (its `pixels`; the parts then replace it); False when called off."""
        what = self.what
        f = what.coarse
        width, height = math.ceil(what.width / f), math.ceil(what.height / f)
        coarse = np.zeros((height, width), dtype=np.uint32)
        count = min(what.readers, height)
        cuts = [round(i * height / count) for i in range(count + 1)]
        rows = [math_.Part(0, a, width, b - a) for a, b in zip(cuts[:-1], cuts[1:]) if b > a]

        def read(chain: Chain, name: int, provider, part):
            return chain.image(name, provider, what.extent(0, part.y * f, width * f, part.height * f), width, part.height,
                               self.stopped)

        def take(part, image) -> None:
            if image is not None:
                coarse[part.y:part.y + part.height] = _pixels(image)

        if not self._read(rows, read, take, None):
            return False
        small = QImage(coarse.data, width, height, width * 4, ARGB)
        large = QImage(what.width, what.height, ARGB)
        large.fill(0)
        painter = QPainter(large)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, mixable(self.chains[0].renderer()))
        painter.drawImage(QRectF(0, 0, width * f, height * f), small, QRectF(0, 0, width, height))
        painter.end()
        pixels[:] = _pixels(large)
        self._put(self.renderContext().previewRenderPainter(), whole, over=True)
        return True

    def _read(self, left: list, read, take, show) -> bool:
        """
        The parts read, several at once: `take(part, image)` as each comes, `show(parts)` (None: not) those new since
        the last showing; False when called off (the parts being read are left to end by themselves), or the readers
        were let go of meanwhile (the layer was closed, or is drawn anew from its file).
        """
        files, stopped = self.files, self.stopped
        if len(left) == 1:
            return self._read_here(left.pop(), read, take)
        pool = _readers()
        going: dict = {}
        fresh: list = []
        shown = time.monotonic()

        def one(chain: Chain, name: int, opened: Opened, part) -> Optional[QImage]:
            try:
                return read(chain, name, opened.get(), part)
            finally:
                files.give(name, opened)

        try:
            while left or going:
                if stopped.isCanceled():
                    return False
                for name in files.free():
                    if not left or not self.chains:
                        break
                    part = math_.next_part(left, name, files.read_by, files.names())
                    if part is None:
                        continue
                    opened = files.take(name)
                    if opened is None:
                        left.insert(0, part)
                        continue
                    chain = self.chains.pop()
                    for place in part.places:
                        files.read_by[place] = name
                    future = pool.submit(one, chain, name, opened, part)
                    going[future] = (chain, part)
                    _reading.add(future)
                    future.add_done_callback(_reading.discard)
                if not going:
                    if not files.wait(SHOW):
                        return False
                    continue
                ended, _still = wait(going, timeout=SHOW, return_when=FIRST_COMPLETED)
                for future in ended:
                    chain, part = going.pop(future)
                    self.chains.append(chain)
                    if stopped.isCanceled():
                        return False
                    take(part, future.result())
                    fresh.append(part)
                if show is not None and fresh and (left or going) and time.monotonic() - shown >= SHOW:
                    show(fresh)
                    fresh = []
                    shown = time.monotonic()
        except Exception:
            for chain, _part in going.values():
                self.chains.append(chain)
            wait(going)  # (all is drawn at once instead, with the same copies)
            raise
        return not stopped.isCanceled()

    def _read_here(self, part, read, take) -> bool:
        """One part read in this thread."""
        files, stopped = self.files, self.stopped
        while not stopped.isCanceled():
            for name in files.free():
                opened = files.take(name)
                if opened is None:
                    continue
                try:
                    image = read(self.chains[-1], name, opened.get(), part)
                finally:
                    files.give(name, opened)
                if stopped.isCanceled():
                    return False
                take(part, image)
                return True
            if not files.wait(SHOW):
                return False  # (QGIS waited for it without an end, the map standing still, 2026-12-24)
        return False


def drawing(layer, context, files: Files, took: list) -> Optional[ImageDrawing]:
    """MIKAGE's drawing of the layer for this map; None: QGIS's own."""
    try:
        what = plan(layer, context)
        return ImageDrawing(layer, context, what, files, took) if what is not None else None
    except Exception as error:  # noqa: BLE001 (QGIS draws it)
        fast_draw._tell("MIKAGE の画像の描画: QGIS の描画に切り替え", error)
        return None
