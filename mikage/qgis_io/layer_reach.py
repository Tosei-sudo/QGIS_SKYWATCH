"""
見えている範囲だけを描く: a web service's layer (背景地図, 関心地域の地図サービス) in another CRS than the map's, WGS 84 or Web
Mercator on a UTM map, is asked for what the map shows and not for the whole earth.

QGIS works out where a layer is to be drawn by carrying the map's view into the layer's CRS and back. When the view's
lower left corner comes out east of its upper right one, it takes the view to cross the 180th meridian and goes on with
−180 … 180° (QgsMapRendererJob::reprojectToLayerExtent; in Web Mercator x runs from one end to the other there, with the
same result): the layer is drawn around the whole earth at the map's scale, in pieces of 2000 × 2000 pixels, hundreds to
thousands of them one after the other. The drawing does not end, and every such layer is missing at once. Around Tokyo
(UTM 54N, 1900 × 1000 pixels) it begins at about 1 : 13,000,000; near the meridian, or away from the zone's own part of
the earth, at larger scales too, and sooner when the map is turned (measured on 3.34.4, 2026-12-25). The layer's extent
does not limit it: `arcgismapserver` has QGIS ignore it.

QGIS draws a layer in the map's own CRS over the view and nothing else. So while a drawing is prepared (the layers'
renderers are made, each with a copy of its layer's pipe, in the main thread as it starts) such a layer is said to be in
the map's CRS and to reach over the view, with a projector of MIKAGE's in its pipe that carries the pixels over from the
layer's real one (`ShownProjector`); right after, the layer is as it was. Only a layer that would be drawn over more than
TOO_MUCH times the view is drawn so, and one in degrees (below). A canvas gives no signal before it prepares a drawing; the timer it does so by is
watched instead (`LayerReach`). The map services whose requests a drawing called off may leave without an answer are given
their projector (calm_cancel.CalmProjector) in the same moment.

A layer in degrees on a map in metres (a WGS 84 service on a UTM map) is asked for as a WGS 84 map of the same place asks:
pixels as fine, and no more of them (`InDegrees`). QGIS's projector picks a fineness of its own, in steps by the place, the
map's scale and its size: 0.72 to 1.13 times the map's pixels along the meridian, where a WGS 84 map has 1 / cos(latitude).
An ArcGIS server takes the scale from the fineness alone (whatever the latitude: measured on Esri's sample server), and
shows and hides the kinds of a map service by it. So kinds shown on the WGS 84 map were gone on the UTM one, and from some
latitude on only: around 1 : 1,000,000, 1,900 pixels wide, the scale asked for falls from 1.02 to 0.94 times the map's at
40° north (tsudo, 2026-12-28 「32652のとき、北緯40以上ぐらいが消えてる」). The pictures QGIS asks for also widen with
1 / cos(latitude), past what a server gives at once.
"""
from __future__ import annotations

import math
from contextlib import contextmanager
from typing import Optional

import numpy as np
from qgis.core import (
    Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsCsException, QgsMapSettings, QgsMessageLog, QgsPointXY,
    QgsRasterDataProvider, QgsRasterInterface, QgsRasterLayer, QgsRasterProjector, QgsRectangle,
)
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QEvent, QObject, Qt, QTimer
from qgis.PyQt.QtGui import QImage

from .calm_cancel import CalmProjector, ear, heard_here, keep, may_be_lost
from .closing import delete_later
from .preload import LOG_TAG
from .raster_block import new_block

#: The layers drawn so: pictures from a web service (ArcGIS のマップサービス, WMS・WMTS・XYZ).
PROVIDERS = {"arcgismapserver", "wms"}
#: A layer QGIS would draw over more than this many times the view is drawn over the view alone (at the scales people work
#: at, 1.1 on its own UTM zone, 1.3 at most).
TOO_MUCH = 1.5
#: Pixels a side, at most, of the pictures a layer in degrees is asked for (QGIS's pieces of a map are 2000; servers give
#: 2048 at least).
PIECE = 2048
#: Points across a piece looked at to see whether it crosses the 180th meridian (a side per this many).
STEPS = 8
#: Projections whose x is a multiple of the longitude.
STRAIGHT = {"merc", "webmerc", "eqc", "cea", "mill"}

_BACK = Qgis.TransformDirection.Reverse


def _finite(box: QgsRectangle) -> bool:
    return not box.isNull() and all(math.isfinite(v) for v in (box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum()))


# ---- how far QGIS would draw a layer ----------------------------------------------------------------------

def _asked(view: QgsRectangle, to_map: QgsCoordinateTransform) -> Optional[QgsRectangle]:
    """Where QGIS draws a layer (its CRS to the map's: `to_map`), but for the layer's extent; None: without any limit."""
    try:
        there = to_map.transformBoundingBox(view, _BACK)
        if to_map.sourceCrs().isGeographic():
            low = to_map.transform(QgsPointXY(view.xMinimum(), view.yMinimum()), _BACK)
            high = to_map.transform(QgsPointXY(view.xMaximum(), view.yMaximum()), _BACK)
            if low.x() > high.x():
                there = QgsRectangle(-180, there.yMinimum(), 180, there.yMaximum())
        elif to_map.destinationCrs().isGeographic() and not QgsRectangle(-180, -90, 180, 90).contains(view):
            return None
        back = to_map.transformBoundingBox(there)
    except QgsCsException:
        return None
    return back if _finite(back) else None


def times(settings: QgsMapSettings, layer: QgsRasterLayer) -> float:
    """How many times the view QGIS would draw the layer over."""
    view = settings.visibleExtent()
    if view.isEmpty():
        return 0.0
    to_map = QgsCoordinateTransform(layer.crs(), settings.destinationCrs(), settings.transformContext())
    # (As QGIS carries extents: without asking the person for a transformation's grid file.)
    to_map.setBallparkTransformsAreAppropriate(True)
    drawn = _asked(view, to_map)
    if not layer.ignoreExtents():
        try:
            own = to_map.transformBoundingBox(layer.extent())
        except QgsCsException:
            return 0.0  # (QGIS draws nothing)
        if _finite(own):
            drawn = own if drawn is None else drawn.intersect(own)
    if drawn is None:
        return math.inf
    return 0.0 if drawn.isEmpty() else drawn.width() * drawn.height() / (view.width() * view.height())


# ---- the pixels ------------------------------------------------------------------------------------------

def _half_round(crs: QgsCoordinateReferenceSystem) -> float:
    """How far x goes half round the earth: 180 in degrees, 20,037,508 in Web Mercator; 0 when that is not the same everywhere."""
    if crs.isGeographic():
        return 180.0
    if crs.projectionAcronym() not in STRAIGHT:
        return 0.0
    to = QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:4326"), crs, QgsMapSettings().transformContext())
    try:
        return 2 * abs(to.transform(QgsPointXY(45, 0)).x() - to.transform(QgsPointXY(-45, 0)).x())
    except QgsCsException:
        return 0.0


def degrees_a_pixel(settings: QgsMapSettings, crs: QgsCoordinateReferenceSystem) -> float:
    """
    How many degrees a pixel of a map in `crs` (geographic) is, which shows as much of the place in the middle of
    `settings`' map in as many pixels; 0 when that place is nowhere on earth.
    """
    back = QgsCoordinateTransform(settings.destinationCrs(), crs, settings.transformContext())
    middle, pixels = settings.visibleExtent().center(), 16
    step = settings.mapUnitsPerPixel() / settings.devicePixelRatio() * pixels
    try:
        here = back.transform(middle)
        beside = [back.transform(QgsPointXY(middle.x() + step, middle.y())), back.transform(QgsPointXY(middle.x(), middle.y() + step))]
    except QgsCsException:
        return 0.0
    # (The 180th meridian may lie between two of them.)
    size = max(math.hypot((p.x() - here.x() + 180) % 360 - 180, p.y() - here.y()) for p in beside) / pixels
    return size if math.isfinite(size) else 0.0


def _turned(crs: QgsCoordinateReferenceSystem) -> QgsCoordinateReferenceSystem:
    """The CRS with its x counted from the 180th meridian (one from Greenwich, x of which is the longitude's multiple)."""
    words = [w for w in crs.toProj().split() if not w.startswith(("+pm=", "+lon_0="))]
    words.append("+pm=180" if crs.isGeographic() else "+lon_0=180")
    return QgsCoordinateReferenceSystem.fromProj(" ".join(words))


class _Source(QgsRasterDataProvider):
    """
    A layer's pixels given to QGIS's projector in another way. (A data provider, because the projector reads nothing of
    anything that does not say how far it reaches.)
    """

    def __init__(self, source: QgsRasterInterface, reach: QgsRectangle):
        super().__init__()
        self.source = source
        self.reach = reach

    def name(self) -> str:
        return "mikage"

    def description(self) -> str:
        return ""

    def isValid(self) -> bool:
        return True

    def crs(self) -> QgsCoordinateReferenceSystem:
        return QgsCoordinateReferenceSystem()

    def extent(self) -> QgsRectangle:
        return self.reach

    def bandCount(self) -> int:
        return self.source.bandCount()

    def dataType(self, band_no: int):
        return self.source.dataType(band_no)

    def sourceDataType(self, band_no: int):
        return self.source.dataType(band_no)

    @staticmethod
    def _patched(width: int, height: int, parts) -> np.ndarray:
        """Pictures side by side in one of `width` × `height`: (first column, first row, columns, rows, block) each."""
        out = np.zeros((height, width), np.uint32)  # (colour pictures: PROVIDERS' only kind)
        for left, top, wide, high, block in parts:
            if block is not None and not block.isEmpty():
                out[top:top + high, left:left + wide] = np.frombuffer(bytes(block.data()), np.uint32).reshape(high, wide)
        return out


def _pieces(size: int) -> list[tuple[int, int]]:
    """`size` pixels in as few pieces of at most PIECE as can be, about as large each: (its first, how many)."""
    count = -(-size // PIECE)
    ends = [round(size * i / count) for i in range(count + 1)]
    return [(first, last - first) for first, last in zip(ends, ends[1:])]


class InDegrees(_Source):
    """
    The pixels of a layer in degrees, asked for as a map in degrees asks for them: `cell` degrees a pixel, whatever the
    projector would have, at most PIECE a side at once; made as many as it wants after.
    """

    def __init__(self, source: QgsRasterInterface, reach: QgsRectangle, cell: float):
        super().__init__(source, reach)
        self.cell = cell

    def clone(self):
        return InDegrees(self.source, self.reach, self.cell)

    def block(self, band_no, extent, width, height, feedback=None):
        wide, high = (max(1, round(size / self.cell)) for size in (extent.width(), extent.height()))
        across, down = extent.width() / wide, extent.height() / high
        parts = []
        for top, rows in _pieces(high):
            for left, columns in _pieces(wide):
                if feedback is not None and feedback.isCanceled():
                    break
                box = QgsRectangle(extent.xMinimum() + left * across, extent.yMaximum() - (top + rows) * down,
                                   extent.xMinimum() + (left + columns) * across, extent.yMaximum() - top * down)
                block = self.source.block(band_no, box, columns, rows, feedback)
                if (columns, rows) == (width, height):
                    return block
                parts.append((left, top, columns, rows, block))
        kind = self.dataType(band_no)
        form = QImage.Format.Format_ARGB32_Premultiplied if kind == Qgis.DataType.ARGB32_Premultiplied else QImage.Format.Format_ARGB32
        pixels = self._patched(wide, high, parts).tobytes()
        if (wide, high) != (width, height):
            image = QImage(pixels, wide, high, wide * 4, form).scaled(
                width, height, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation).convertToFormat(form)
            pixels = image.constBits().asstring(width * height * 4)
        out = new_block(width, height, kind)
        out.setData(pixels)
        return out


class OtherSide(_Source):
    """
    A layer's pixels with x counted from the 180th meridian (`_turned`): what lies west of it and what lies east of it
    read each from its own end of the layer, and put side by side. Carried over from the layer's own CRS, a piece of the
    map across the meridian is read from one end of the earth to the other instead.
    """

    def __init__(self, source: QgsRasterInterface, reach: QgsRectangle, half: float):
        super().__init__(source, reach)
        self.half = half

    def clone(self):
        return OtherSide(self.source, self.reach, self.half)

    def block(self, band_no, extent, width, height, feedback=None):
        west, size = extent.xMinimum(), extent.width() / width
        cut = min(max(round(-west / size), 0), width)
        at = west + cut * size
        parts = []
        for x0, x1, by, first, last in ((west, at, self.half, 0, cut), (at, extent.xMaximum(), -self.half, cut, width)):
            if last <= first:
                continue
            box = QgsRectangle(max(x0 + by, -self.half), extent.yMinimum(), min(x1 + by, self.half), extent.yMaximum())
            block = self.source.block(band_no, box, last - first, height, feedback)
            if last - first == width:
                return block
            parts.append((first, 0, last - first, height, block))
        out = new_block(width, height, self.dataType(band_no))
        out.setData(self._patched(width, height, parts).tobytes())
        return out


class ShownProjector(QgsRasterProjector):
    """
    The projector of a layer said to be in the map's CRS: carries its pixels over from its own, one in degrees asked for
    `cell` degrees a pixel (0: as QGIS's projector asks).
    """

    def __init__(self, crs: QgsCoordinateReferenceSystem, map_crs: QgsCoordinateReferenceSystem, context, calm: bool = False,
                 cell: float = 0.0, mine=None):
        super().__init__()
        self.crs, self.map_crs, self.context, self.calm, self.cell, self._ear = crs, map_crs, context, calm, cell, mine
        self.half = _half_round(crs)
        self.turned = _turned(crs) if self.half else None

    def clone(self):
        copy = ShownProjector(self.crs, self.map_crs, self.context, self.calm, self.cell, ear() if self.calm else None)
        copy.setPrecision(self.precision())
        keep(copy)
        return copy

    def _across(self, extent: QgsRectangle) -> bool:
        """Whether a piece of the map is narrower with x counted from the 180th meridian: it lies across it."""
        if self.turned is None or not self.turned.isValid():
            return False
        back = QgsCoordinateTransform(self.map_crs, self.crs, self.context)
        xs = []
        for i in range(STEPS + 1):
            for j in range(STEPS + 1):
                try:
                    x = back.transform(QgsPointXY(extent.xMinimum() + extent.width() * i / STEPS,
                                                  extent.yMinimum() + extent.height() * j / STEPS)).x()
                except QgsCsException:
                    continue  # (off the earth: a wide view's corner)
                if math.isfinite(x):
                    xs.append(x)
        if not xs or max(xs) - min(xs) <= self.half:
            return False
        turned = [x - math.copysign(self.half, x) for x in xs]
        return max(turned) - min(turned) < max(xs) - min(xs)

    def block(self, band_no, extent, width, height, feedback=None):
        if feedback is not None:
            with heard_here(feedback, self._ear) as own:
                return self._block(band_no, extent, width, height, own)
        return self._block(band_no, extent, width, height, None)

    def _block(self, band_no, extent, width, height, feedback):
        source = self.input()
        try:
            provider = source.sourceInput()
            reach = provider.extent() if isinstance(provider, QgsRasterDataProvider) else None
            if self.cell and reach is not None:
                source = InDegrees(source, reach, self.cell)
            if self._across(extent):
                low, high = (reach.yMinimum(), reach.yMaximum()) if reach is not None else (-math.inf, math.inf)
                other = OtherSide(source, QgsRectangle(-self.half, low, self.half, high), self.half)
                return self._carried(other, self.turned, band_no, extent, width, height, feedback)
        except Exception as error:  # noqa: BLE001 (read from one end of the earth to the other)
            _tell(error)
        return self._carried(source, self.crs, band_no, extent, width, height, feedback)

    def _carried(self, source, crs, band_no, extent, width, height, feedback):
        projector = QgsRasterProjector()
        projector.setPrecision(self.precision())
        projector.setCrs(crs, self.map_crs, self.context)
        projector.setInput(source)
        return projector.block(band_no, extent, width, height, feedback)


# ---- the layers while a drawing is prepared ---------------------------------------------------------------

_told: set = set()


def _tell(error: Exception) -> None:
    if repr(error) not in _told:
        _told.add(repr(error))
        QgsMessageLog.logMessage(f"見えている範囲だけの描画: {error!r}", LOG_TAG, Qgis.MessageLevel.Warning, notifyUser=False)


def _say(layer: QgsRasterLayer, crs: QgsCoordinateReferenceSystem, projector: QgsRasterProjector, extent: QgsRectangle,
         back: bool = False) -> bool:
    """
    The layer said to be in `crs` and to reach over `extent`, with `projector` in its pipe: for the drawing alone, nobody
    told. `back`: in its own again.
    """
    before = layer.pipe().projector()
    if before is not None:
        projector.setPrecision(before.precision())
    if not layer.pipe().set(projector):
        return False
    if layer.crs() == crs:
        return True
    blocked = layer.blockSignals(True)
    try:
        # (As an extent is set, QGIS carries it to WGS 84 by the layer's CRS, and logs an error when it cannot: a wide
        # view by the map's CRS. So it is set while the layer is in its own.)
        if not back:
            layer.setExtent(extent)
        layer.setCrs(crs, False)
        if back:
            layer.setExtent(extent)
    finally:
        layer.blockSignals(blocked)
    return True


def prepare(settings: QgsMapSettings) -> list:
    """
    The layers QGIS would draw far beyond the view, and those in degrees on a map in metres, made to be drawn over the view
    alone; those of calm_cancel.py asked for in its way: [(layer, its own CRS, its own extent)].
    """
    changed: list = []
    try:
        crs = settings.destinationCrs()
        if not settings.hasValidSettings() or not crs.isValid():
            return changed
        # A WMS・WMTS・XYZ layer is drawn where it reaches: said in the map's CRS too, or a layer in degrees is nowhere on
        # a map in metres and nothing is asked for (a layer beyond the view is not said so: `times`).
        shown = QgsRectangle(settings.visibleExtent())
        shown.scale(2)
        for layer in settings.layers():
            if not isinstance(layer, QgsRasterLayer) or not layer.isValid() or layer.providerType() not in PROVIDERS:
                continue
            own, reach, calm = QgsCoordinateReferenceSystem(layer.crs()), QgsRectangle(layer.extent()), may_be_lost(layer)
            much = times(settings, layer) if own.isValid() and own != crs else 0.0
            cell = degrees_a_pixel(settings, own) if much and own.isGeographic() and not crs.isGeographic() else 0.0
            if much > TOO_MUCH or cell:
                projector, said = ShownProjector(own, crs, settings.transformContext(), calm, cell), crs
            elif calm:
                projector, said = CalmProjector(), own
            else:
                continue
            keep(projector)
            if _say(layer, said, projector, shown):
                changed.append((layer, own, reach))
    except Exception as error:  # noqa: BLE001 (drawn as QGIS does)
        _tell(error)
    return changed


def put_back(changed: list) -> None:
    """The layers as they were (prepare)."""
    while changed:
        layer, own, reach = changed.pop()
        if not sip.isdeleted(layer):
            _say(layer, own, QgsRasterProjector(), reach, back=True)


@contextmanager
def shown_only(settings: QgsMapSettings):
    """A drawing of `settings` started within asks for its layers over the view alone."""
    changed = prepare(settings)
    try:
        yield
    finally:
        put_back(changed)


# ---- the canvases ----------------------------------------------------------------------------------------

class CanvasReach(QObject):
    """One map canvas: its layers prepared from its timer's going off to the drawing's start."""

    def __init__(self, canvas, parent=None):
        super().__init__(parent)
        self.canvas = canvas
        self._changed: list = []
        #: QGIS's own timers of the canvas: a drawing asked for (QgsMapCanvas::refresh) starts as one goes off.
        self.timers = [t for t in canvas.findChildren(QTimer, options=Qt.FindChildOption.FindDirectChildrenOnly) if t.isSingleShot()]
        for timer in self.timers:
            timer.installEventFilter(self)
        canvas.renderStarting.connect(self.put_back)

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Timer and self.canvas is not None:
            self.put_back()
            self._changed = prepare(self.canvas.mapSettings())
            if self._changed:
                QTimer.singleShot(0, self._over)
        return False

    def _over(self) -> None:
        """The timer's work is done: the layers as they were, though no drawing came of it (one starting may let events in)."""
        if self._changed and self.canvas is not None and self.canvas.isDrawing():
            QTimer.singleShot(20, self._over)
        else:
            self.put_back()

    def put_back(self) -> None:
        put_back(self._changed)

    def forget(self) -> None:
        """The canvas is gone: not to be asked anything."""
        self.canvas = None
        self.timers = []
        self.put_back()

    def stop(self) -> None:
        canvas, timers = self.canvas, self.timers
        self.forget()
        if canvas is None or sip.isdeleted(canvas):
            return
        for timer in timers:
            if not sip.isdeleted(timer):
                timer.removeEventFilter(self)
        try:
            canvas.renderStarting.disconnect(self.put_back)
        except (RuntimeError, TypeError):
            pass


class LayerReach(QObject):
    """見えている範囲だけを描く on QGIS's map canvases, while the plugin is loaded."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.canvases: list = []

    def watch(self, canvases) -> None:
        for canvas in canvases:
            if canvas is None or any(c.canvas is canvas for c, _gone in self.canvases):
                continue
            reach = CanvasReach(canvas, self)

            def gone(*_args, reach=reach) -> None:
                reach.forget()
                self.canvases = [(c, g) for c, g in self.canvases if c is not reach]

            canvas.destroyed.connect(gone)
            self.canvases.append((reach, gone))

    def stop(self) -> None:
        for reach, gone in self.canvases:
            canvas = reach.canvas
            reach.stop()
            try:
                canvas.destroyed.disconnect(gone)
            except (AttributeError, RuntimeError, TypeError):
                pass
            delete_later(reach)
        self.canvases = []
