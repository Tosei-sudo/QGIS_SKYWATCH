"""
A picture of what a 観測記録 is of, for 「実例としてナレッジに追加」 (ui/knowledge_example.py): its image's layers alone as QGIS shows
them now (画像補正 and all, no marks), north up, a square of some metres around the record. Drawn off the main thread.
"""
from __future__ import annotations

import math
from typing import Callable, Optional, Sequence

from qgis.core import QgsCoordinateReferenceSystem, QgsMapRendererParallelJob, QgsMapSettings, QgsPointXY, QgsProject, QgsRectangle
from qgis.PyQt.QtCore import QObject, QSize
from qgis.PyQt.QtGui import QColor, QImage

from .draw_jobs import let_go
from .geometry import from_wgs84
from .layer_reach import shown_only

WEB_MERCATOR = "EPSG:3857"
#: The picture (px a side).
SIDE = 640


def in_order(layers: Sequence) -> list:
    """The layers as they lie on the map, the uppermost first."""
    order = {layer.id(): n for n, layer in enumerate(QgsProject.instance().layerTreeRoot().layerOrder())}
    return sorted(layers, key=lambda layer: order.get(layer.id(), len(order)))


class RecordPicture(QObject):
    """Draws one after another: a new one asked for calls off the one before."""

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._job: Optional[QgsMapRendererParallelJob] = None

    def draw(self, layers: Sequence, lon: float, lat: float, span: float, done: Callable[[Optional[QImage]], None]) -> None:
        """`span` metres around a place; `done` with the picture, None where the image has nothing."""
        self.stop()
        crs = QgsCoordinateReferenceSystem(WEB_MERCATOR)
        at = from_wgs84(crs).transform(QgsPointXY(lon, lat))
        half = span / 2 / max(math.cos(math.radians(lat)), 0.01)
        settings = QgsMapSettings()
        settings.setTransformContext(QgsProject.instance().transformContext())
        settings.setLayers(in_order(layers))
        settings.setDestinationCrs(crs)
        settings.setExtent(QgsRectangle(at.x() - half, at.y() - half, at.x() + half, at.y() + half))
        settings.setOutputSize(QSize(SIDE, SIDE))
        settings.setOutputDpi(96)
        settings.setBackgroundColor(QColor(0, 0, 0, 0))
        job = self._job = QgsMapRendererParallelJob(settings)
        job.finished.connect(lambda: self._drawn(job, done))
        with shown_only(settings):
            job.start()

    def _drawn(self, job, done: Callable[[Optional[QImage]], None]) -> None:
        if job is not self._job:
            return
        self._job = None
        picture = job.renderedImage()
        done(on_black(picture) if not picture.isNull() and has_something(picture) else None)

    def stop(self) -> None:
        job, self._job = self._job, None
        if job is not None:
            let_go(job)


def has_something(picture: QImage) -> bool:
    """Whether anything was drawn (outside the image all of it is clear)."""
    small = picture.convertToFormat(QImage.Format.Format_ARGB32).scaled(32, 32)
    return any(QColor.fromRgba(small.pixel(x, y)).alpha() for x in range(32) for y in range(32))


def on_black(picture: QImage) -> QImage:
    """Where the image has nothing, black (an article is read on white and on dark alike)."""
    from qgis.PyQt.QtGui import QPainter

    out = QImage(picture.size(), QImage.Format.Format_RGB32)
    out.fill(QColor(0, 0, 0))
    painter = QPainter(out)
    painter.drawImage(0, 0, picture)
    painter.end()
    return out


__all__ = ["RecordPicture", "SIDE", "has_something", "in_order", "on_black"]
