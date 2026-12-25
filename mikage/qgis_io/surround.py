"""
周囲の先描き: while the map is dragged (and zoomed out), the images and the
base map show outside the area drawn too, instead of the blank QGIS leaves
until the button is let go (tsudo, 2026-12-22; core/surround.py has why QGIS's
own does not, and the numbers).

How: after each drawing of a map canvas, once it has been still a moment, one
picture of 3 × 3 screens at about half the screen's pixels is drawn behind it
(a QgsMapRendererSequentialJob: one thread, called off as soon as the map is
drawn again), and put in the canvas's scene *under* the map's own picture,
placed by its corners — so a turned map, a zoom and the moment between letting
go and the new drawing are covered as well. The picture before stays until the
next one is there.

Two pictures: the images (and vectors on this PC) over a clear ground, and
under it the base map, whose tiles may come slowly — the images do not wait
for them. Not drawn: labels, layers of a server (ArcGIS, WMS …: 9 screens a
drawing would be asked of it), an image without a pyramid zoomed out (read
whole).

QGIS's own previews are turned off on the canvases watched (theirs, opaque and
without images, would lie over these) and back on when this stops.
"""
from __future__ import annotations

import time
import weakref
from typing import Optional

from qgis.core import (
    Qgis, QgsMapLayer, QgsMapRendererSequentialJob, QgsMapSettings, QgsMessageLog, QgsRasterLayer, QgsRectangle,
    QgsVectorLayer, QgsVectorTileLayer,
)
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QObject, QPointF, QSize, Qt, QTimer
from qgis.PyQt.QtGui import QColor, QPixmap, QPolygonF, QTransform
from qgis.PyQt.QtWidgets import QGraphicsPixmapItem

from ..core import surround as math
from . import layer_reach, qsettings
from .basemap_layer import PROPERTY as BASE_MAP
from .closing import delete_later
from .preload import LOG_TAG

#: Used at all (the settings file's `rasterSpeed.surround`, off with the speed settings).
ON = True
#: The person turned it off in 「地図の描画速度」 ("0").
KEY = "rasterSpeed/surround"
#: The map still this long after a drawing (ms) before its surroundings are drawn.
STILL_MS = 150
#: Under the map's own picture (QgsMapCanvasMap, −10).
Z_IMAGES, Z_BASE = -11.0, -12.0
#: Vector layers read on this PC, and the most features one may have.
LOCAL_VECTORS = ("memory", "ogr", "delimitedtext", "gpx", "spatialite")
MOST_FEATURES = 20000

IMAGE, BASE = "image", "base"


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


# ---- which layers ----------------------------------------------------------------------------------------

def _tiled(layer: QgsRasterLayer) -> bool:
    """A web layer cut in tiles (XYZ, WMTS): coarser ones for a wider area, kept by QGIS once read."""
    source = layer.source()
    return "type=xyz" in source or "tileMatrixSet=" in source


def kind_of(layer) -> str:
    """IMAGE (an image file, a vector layer on this PC), BASE (a map in tiles), or "" for a layer not drawn in advance."""
    if layer is None or not layer.isValid():
        return ""
    if isinstance(layer, QgsVectorTileLayer):
        return BASE
    if isinstance(layer, QgsRasterLayer):
        if layer.providerType() == "gdal":
            return IMAGE
        return BASE if layer.customProperty(BASE_MAP) or layer.providerType() == "wms" and _tiled(layer) else ""
    if isinstance(layer, QgsVectorLayer):
        if layer.providerType() not in LOCAL_VECTORS or "://" in layer.source() or layer.featureCount() > MOST_FEATURES:
            return ""
        return IMAGE
    return ""


def _levels(provider) -> list:
    try:
        return [float(p.getLevel()) for p in provider.buildPyramidList() if p.getExists()]
    except (AttributeError, RuntimeError, TypeError):
        return []


def costly(layer, settings: QgsMapSettings) -> bool:
    """An image that `settings` would read too many pixels of (no pyramid, zoomed out)."""
    if not isinstance(layer, QgsRasterLayer) or layer.providerType() != "gdal":
        return False
    whole = settings.layerExtentToOutputExtent(layer, layer.extent())
    seen = whole.intersect(settings.visibleExtent())
    if whole.isEmpty() or seen.isEmpty():
        return False
    pixels = float(layer.width()) * layer.height() * (seen.width() * seen.height()) / (whole.width() * whole.height())
    if pixels <= math.MOST_READ:
        return False
    drawn = seen.width() * seen.height() / settings.mapUnitsPerPixel() ** 2
    return math.pixels_read(pixels, drawn, _levels(layer.dataProvider())) > math.MOST_READ


def split(layers) -> tuple[list, list]:
    """
    The canvas's layers (the topmost first) drawn in advance: the images' picture, and the base map's under it — the
    maps in tiles below every image (one put above an image is drawn with the images, in its place).
    """
    kinds = [(layer, kind_of(layer)) for layer in layers]
    last = max((i for i, (_l, kind) in enumerate(kinds) if kind == IMAGE), default=-1)
    return [layer for layer, kind in kinds[:last + 1] if kind], [layer for layer, kind in kinds[last + 1:] if kind]


# ---- one canvas ------------------------------------------------------------------------------------------

def settings_for(canvas, layers, coarse: float) -> QgsMapSettings:
    """The canvas's settings for a picture of its surroundings."""
    now = canvas.mapSettings()
    size, extent = now.outputSize(), now.extent()
    width, height, step = math.size_of(size.width(), size.height(), now.devicePixelRatio(), coarse)
    s = QgsMapSettings(now)
    s.setLayers(layers)
    s.setDevicePixelRatio(1.0)
    # Symbols keep their size on the map (the picture is enlarged `step` times). A map in picture tiles alone is asked for
    # at the screen's own: by it QGIS chooses the tiles, and the coarser ones are a quarter as many.
    if any(not isinstance(layer, QgsRasterLayer) for layer in layers):
        s.setOutputDpi(now.outputDpi() / step)
    s.setOutputSize(QSize(width, height))
    s.setExtent(QgsRectangle.fromCenterAndSize(extent.center(), extent.width() * math.REACH, extent.height() * math.REACH))
    s.setBackgroundColor(QColor(0, 0, 0, 0))
    flag = Qgis.MapSettingsFlag
    s.setFlag(flag.DrawLabeling, False)
    s.setFlag(flag.RecordProfile, False)
    s.setFlag(flag.RenderPartialOutput, False)
    # Not RenderPreviewJob (QGIS 3.34 draws no image with it). An image stretched to the area shown (「地図キャンバスの
    # 範囲」で更新) would be stretched anew to these 3 × 3 screens, on the map too; for a 3D map's drawing QGIS leaves
    # its stretch alone, and the flag does nothing else.
    s.setFlag(flag.Render3DMap, True)
    return s


class _Picture:
    """One picture under the map: its item in the scene, where it lies, the drawing under way."""

    def __init__(self, canvas, z: float):
        self.canvas = canvas
        self.pace = math.Pace()
        self.job: Optional[QgsMapRendererSequentialJob] = None
        self.started = 0.0
        self.corners: list = []
        self.item = QGraphicsPixmapItem()
        self.item.setZValue(z)
        self.item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        # (Smoothed, a repaint of the whole map takes 2 ms more; it moves with the scene as the map is dragged.)
        self.item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        canvas.scene().addItem(self.item)

    def put(self, image, settings: QgsMapSettings) -> None:
        to_map = settings.mapToPixel()
        w, h = image.width(), image.height()
        self.corners = [to_map.toMapCoordinates(x, y) for x, y in ((0, 0), (w, 0), (w, h), (0, h))]
        self.item.setPixmap(QPixmap.fromImage(image))
        self.place()

    def place(self) -> None:
        """Where the picture lies on the canvas now (panned, zoomed, turned since)."""
        if not self.corners:
            return
        size = self.item.pixmap().size()
        w, h = size.width(), size.height()
        to_canvas = self.canvas.getCoordinateTransform()
        quad = QPolygonF([QPointF(p.x(), p.y()) for p in (to_canvas.transform(c) for c in self.corners)])
        transform = QTransform()
        if QTransform.quadToQuad(QPolygonF([QPointF(0, 0), QPointF(w, 0), QPointF(w, h), QPointF(0, h)]), quad, transform):
            self.item.setTransform(transform)

    def clear(self) -> None:
        self.corners = []
        self.item.setPixmap(QPixmap())


class Surround(QObject):
    """The surroundings of one map canvas."""

    def __init__(self, canvas, parent=None):
        super().__init__(parent)
        self.canvas = canvas
        self.images = _Picture(canvas, Z_IMAGES)
        self.base = _Picture(canvas, Z_BASE)
        #: Drawings called off that have not stopped yet, and those just ended (let go of once their signal is over).
        self._ending: list = []
        self._previews = canvas.previewJobsEnabled()
        canvas.setPreviewJobsEnabled(False)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(STILL_MS)
        self._timer.timeout.connect(self.draw)
        self._signals = ((canvas.renderStarting, self.call_off), (canvas.mapCanvasRefreshed, self._drawn),
                         (canvas.extentsChanged, self._moved), (canvas.rotationChanged, self._moved),
                         (canvas.layersChanged, self.clear), (canvas.destinationCrsChanged, self.clear))
        for signal, slot in self._signals:
            signal.connect(slot)
        self._timer.start()

    # ---- the canvas ----

    def _moved(self, *_args) -> None:
        for picture in (self.images, self.base):
            picture.place()

    def _drawn(self) -> None:
        self._timer.start()

    # ---- the pictures ----

    def draw(self) -> None:
        """The images' picture drawn anew, then the base map's."""
        if self.canvas.isDrawing() or not self.canvas.isVisible() or not self.canvas.mapSettings().hasValidSettings():
            return
        self.call_off()
        images, base = split(self.canvas.mapSettings().layers())
        self._start(self.images, images, lambda: self._start(self.base, base))

    def _start(self, picture: _Picture, layers: list, then=None) -> None:
        coarse = picture.pace.coarse()
        settings = settings_for(self.canvas, layers, coarse) if layers and coarse is not None else None
        if settings is not None:
            layers = [layer for layer in layers if not costly(layer, settings)]
            settings.setLayers(layers)
        if settings is None or not layers:
            picture.clear()
            if then is not None:
                then()
            return
        job = QgsMapRendererSequentialJob(settings)
        picture.job, picture.started = job, time.perf_counter()
        # What the signal calls must not hold the job: the two would hold each other, and its picture (16 MB and more on a
        # large screen) stay in memory after every move of the map, until Python next looks for such rings (tasks.py:
        # after 10,000 new objects, hundreds of moves later). Memory ran out, and no layer was drawn any more.
        held = weakref.ref(job)
        job.finished.connect(lambda: self._finished(picture, held(), then))
        with layer_reach.shown_only(settings):
            job.start()

    def _finished(self, picture: _Picture, job, then) -> None:
        if job is None:
            return  # (let go of before its signal came)
        # The job is let go of once QGIS is back out of its signal.
        if job not in self._ending:
            self._ending.append(job)
        QTimer.singleShot(0, lambda: self._let_go(job))
        if picture.job is not job:
            return  # (called off)
        picture.job = None
        picture.pace.took((time.perf_counter() - picture.started) * 1000)
        try:
            picture.put(job.renderedImage(), job.mapSettings())
        except Exception as error:  # noqa: BLE001 (the map itself is drawn; it stays blank around)
            QgsMessageLog.logMessage(f"周囲の先描き: {error!r}", LOG_TAG, Qgis.MessageLevel.Warning, notifyUser=False)
            picture.clear()
        if then is not None:
            then()

    def _let_go(self, job) -> None:
        if job in self._ending:
            self._ending.remove(job)

    def call_off(self) -> None:
        """The map is drawn (or its layers change): the drawing behind it stops; the pictures there stay."""
        self._timer.stop()
        for picture in (self.images, self.base):
            job, picture.job = picture.job, None
            if job is not None and job.isActive():
                picture.pace.took((time.perf_counter() - picture.started) * 1000, finished=False)
                self._ending.append(job)
                job.cancelWithoutBlocking()

    def clear(self, *_args) -> None:
        """Other layers, another CRS: what the pictures show is no longer the map's."""
        self.call_off()
        for picture in (self.images, self.base):
            picture.pace.again()
            picture.clear()
        self._timer.start()

    def drawing(self) -> bool:
        return self.images.job is not None or self.base.job is not None

    def forget(self) -> None:
        """The drawings under way ended (they read the layers) and let go of, the canvas not touched."""
        self.canvas = None
        self.call_off()
        for job in list(self._ending):
            if job.isActive():
                job.cancel()
        self._ending.clear()

    def stop(self) -> None:
        """The canvas as QGIS has it."""
        canvas = self.canvas
        self.forget()
        if canvas is None or sip.isdeleted(canvas):
            return
        for signal, slot in self._signals:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        for picture in (self.images, self.base):
            canvas.scene().removeItem(picture.item)
        canvas.setPreviewJobsEnabled(self._previews)


# ---- the canvases ----------------------------------------------------------------------------------------

class SurroundDraw(QObject):
    """周囲の先描き on QGIS's map canvases, while it is on (`refresh` after a choice changed)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._canvases: list = []
        self.surrounds: list[Surround] = []

    def watch(self, canvases) -> None:
        for canvas in canvases:
            if canvas is None or any(canvas is c for c, _gone in self._canvases):
                continue

            def gone(*_args, canvas=canvas) -> None:
                self._forget(canvas)

            canvas.destroyed.connect(gone)
            self._canvases.append((canvas, gone))
        self.refresh()

    def _forget(self, canvas) -> None:
        """A map view closed: it is no longer there to be asked anything (its scene took the pictures with it)."""
        self._canvases = [(c, gone) for c, gone in self._canvases if c is not canvas]
        for surround in [s for s in self.surrounds if s.canvas is canvas]:
            surround.forget()
            self.surrounds.remove(surround)

    def refresh(self) -> int:
        """As the settings and the person say; on how many canvases it is on."""
        if not on():
            self._stop_all()
            return 0
        for canvas, _gone in self._canvases:
            if not any(s.canvas is canvas for s in self.surrounds):
                self.surrounds.append(Surround(canvas, self))
        return len(self.surrounds)

    def _stop_all(self) -> None:
        for surround in self.surrounds:
            surround.stop()
            delete_later(surround)
        self.surrounds = []

    def stop(self) -> None:
        self._stop_all()
        for canvas, gone in self._canvases:
            try:
                canvas.destroyed.disconnect(gone)
            except (RuntimeError, TypeError):
                pass
        self._canvases = []
