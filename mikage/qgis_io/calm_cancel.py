"""
地図サービスの問い合わせの中断: a drawing called off reaches a request to an ArcGIS server in the thread that makes it.

QGIS calls a drawing off from the main thread, whatever its threads are doing. One that is just sending a request
(QgsBlockingNetworkRequest::doRequest) then throws the request away and waits for its answer for good
(qgis_io/draw_threads.py has what comes of that): with the map moved on and on, up to one drawing of a map service in five
(2026-12-26). A thread that hears of it in its own event loop, which it is in only while it waits for the answer, ends the
request as QGIS means it to. So the request is given a feedback of its own, which passes the calling off on in that thread.

That feedback is one QGIS has made, not Python. QgsBlockingNetworkRequest connects to it, and the connection's end (~QObject)
tells it under one of Qt's locks; made in Python, it asks Python who wants to know, and waits for the GIL. With the main
thread holding the GIL and waiting for that lock (QTimer.singleShot is enough) QGIS froze for good: at the 40th image of a
long run (2026-12-26). The same goes for any QObject made in Python and handed to QGIS's code in a thread.

For the pictures of `arcgismapserver` not kept in tiles (the tiles are asked for in another way, which waits for nothing).
A vector layer's requests cannot be reached so: Python has no say in its drawing.
"""
from __future__ import annotations

import atexit
import threading
from contextlib import contextmanager
from typing import Optional

from osgeo import gdal
from qgis.core import QgsRasterBlockFeedback, QgsRasterLayer, QgsRasterProjector, QgsRenderContext
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QCoreApplication, Qt, QThread

#: An image of one pixel, of which only a drawing's feedback is wanted.
PIXEL = "/vsimem/mikage-calm-cancel.tif"
_pixel: Optional[QgsRasterLayer] = None


def may_be_lost(layer) -> bool:
    """Whether the layer's drawing asks its server in the way that can lose a thread."""
    return isinstance(layer, QgsRasterLayer) and layer.providerType() == "arcgismapserver" and not layer.dataProvider().nativeResolutions()


class Ear:
    """A feedback for what one drawing's thread asks for (made in the main thread, as the drawing is prepared)."""

    def __init__(self):
        global _pixel
        if _pixel is None:
            gdal.GetDriverByName("GTiff").Create(PIXEL, 1, 1)
            _pixel = QgsRasterLayer(PIXEL, "", "gdal")
        # (Nothing is drawn: the context has no extent. The feedback is the drawing's, and goes with it.)
        self._drawing = _pixel.createMapRenderer(QgsRenderContext())
        self.feedback = sip.cast(self._drawing.feedback(), QgsRasterBlockFeedback)
        # Of no thread, until one takes it: only a thread itself can.
        self.feedback.moveToThread(None)
        self._thread: Optional[int] = None

    def taken(self) -> bool:
        """This thread's from now on; False when it is another's."""
        me = threading.get_ident()
        if self._thread is None:
            self._thread = me
            self.feedback.moveToThread(QThread.currentThread())
        return self._thread == me


def ear() -> Optional[Ear]:
    """One for a drawing being prepared; None elsewhere than in the main thread."""
    return Ear() if QThread.currentThread() is QCoreApplication.instance().thread() else None


@atexit.register
def _at_exit() -> None:
    # Closed while GDAL and QGIS are there.
    global _pixel
    _pixel = None


@contextmanager
def heard_here(feedback, mine: Optional[Ear]):
    """A feedback for what this thread asks for within, called off when `feedback` is, but in this thread's event loop."""
    if mine is None or not mine.taken():
        yield feedback  # (as QGIS does)
        return
    own = mine.feedback
    own.setPreviewOnly(feedback.isPreviewOnly())
    told = len(own.errors())
    # (PyQt lets go of the GIL to connect and disconnect, and `cancel` is QGIS's own slot: no Python in it.)
    feedback.canceled.connect(own.cancel, Qt.ConnectionType.QueuedConnection)
    if feedback.isCanceled():
        own.cancel()
    try:
        yield own
    finally:
        feedback.canceled.disconnect(own.cancel)
        for error in own.errors()[told:]:
            feedback.appendError(error)


class CalmProjector(QgsRasterProjector):
    """QGIS's projector, what is under it asked with `heard_here` (in the copies QGIS makes of it, one for each drawing)."""

    def __init__(self, mine: Optional[Ear] = None):
        super().__init__()
        self._ear = mine

    def clone(self):
        copy = CalmProjector(ear())
        copy.setPrecision(self.precision())
        keep(copy)
        return copy

    def block(self, band_no, extent, width, height, feedback=None):
        if feedback is None:
            return super().block(band_no, extent, width, height)
        with heard_here(feedback, self._ear) as own:
            return super().block(band_no, extent, width, height, own)


#: Projectors put in pipes (Python's half of an object C++ owns lives while Python holds it: fast_draw._kept).
_kept: set = set()


def keep(projector) -> None:
    for p in [p for p in _kept if sip.isdeleted(p)]:
        _kept.discard(p)
    _kept.add(projector)
