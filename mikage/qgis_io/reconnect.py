"""
接続の切れた画像を開き直す (tsudo, 2026-12-24: 「DRA入れていると、真っ白になってパン、ズームしても変わらないことが起こる
らしい」「特に継続使用していると起こりやすい気がする」).

QGIS opens an image's file once and reads it through that as long as the layer is there. Once it is of no use any more
(the shared folder's connection was cut and made again, the PC slept, the file was put anew) every read fails, though the
file itself opens as before. QGIS tells nobody: it gives a block of no data (`isValid()` False), at every pan and zoom,
until the layer is opened again. One whose file could not be opened (the server away for a moment as the layer was read
anew: F5, a drawing's copy) is worse: it gives whatever was in memory, as if read (`told`). The picture's pixels mostly come from files MIKAGE opens itself for a while
(qgis_io/smooth_read.py), so the image went on being drawn, while DRA took its range through QGIS's: no range, and a
16-bit image drawn from 0 to 1, all white.

`block` reads as the provider does; what it could not read is read again from the file opened anew. If that works the
connection was lost: `Reconnect` (in the main thread) has the project's layers of the file open it again too (QGIS's
provider, the files MIKAGE keeps open for it) and draws them again. What cannot be read opened anew either (the server is
down, the file is broken) stays as it was, asked again after AGAIN seconds.
"""
from __future__ import annotations

import atexit
import os
import threading
import time
from typing import Optional

from qgis.PyQt.QtCore import QObject, Qt, QTimer, pyqtSignal
from qgis.core import (
    Qgis, QgsDataProvider, QgsError, QgsMessageLog, QgsProject, QgsProviderRegistry, QgsRasterDataProvider, QgsRasterLayer,
)

from . import smooth_read
from .raster_reader import everyones

LOG_TAG = "MIKAGE"
#: Seconds until a file that could not be read opened anew either is opened anew once more.
AGAIN = 5.0
#: Seconds after a layer opened its file again in which what is told about it comes from drawings begun before.
REST = 3.0
#: Seconds the files opened anew here are kept, for the other bands and parts of a drawing.
KEPT = 10.0

_lock = threading.Lock()
#: (the provider's source, its settings) → the provider opened anew (kept only while Reconnect closes them in time).
_anew: dict = {}
#: The same key → when it could not be read opened anew either.
_no_use: dict = {}
#: How many reads of this thread have failed for good (`misses`).
_local = threading.local()
_here: "Optional[Reconnect]" = None


def failed(block) -> bool:
    """Whether the block could not be read (off the image it is valid, with no data)."""
    return block is not None and not block.isValid()


def no_file(provider) -> bool:
    """Whether the provider could not open its file (known once it has been read)."""
    return isinstance(provider, QgsRasterDataProvider) and not provider.isValid()


def told(provider, block):
    """The block just read from `provider`, `failed` where it had no file to read: QGIS 3.34 says that it was read."""
    if block is not None and no_file(provider):
        block.setValid(False)
        block.setError(QgsError("ファイルの読み込みに失敗", LOG_TAG))  # (QGIS crashes on the summary of an error that is not there)
    return block


def misses() -> int:
    """How many reads this thread could not make so far, the file opened anew or not."""
    return getattr(_local, "misses", 0)


def block(provider, band: int, extent, width: int, height: int, feedback=None):
    """`provider.block`, from the file opened anew where the provider can no longer read it."""
    made = told(provider, provider.block(band, extent, width, height, feedback))
    if not failed(made) or feedback is not None and feedback.isCanceled():
        return made
    again = _read_anew(provider, band, extent, width, height, feedback)
    if again is not None:
        return again
    _local.misses = misses() + 1
    return made


def check(provider) -> bool:
    """
    Whether the provider can read its file (one pixel of it), opened anew or not: for a drawing that does not read the
    provider itself but found something amiss with it (`block` tells Reconnect of it).
    """
    return not failed(block(provider, 1, provider.extent(), 1, 1))


def _read_anew(provider, band: int, extent, width: int, height: int, feedback):
    """The block from the file opened anew; None when that does not help."""
    if not isinstance(provider, QgsRasterDataProvider) or provider.name() != "gdal":
        return None
    source = provider.dataSourceUri()
    if source.startswith(smooth_read.WARPED):
        return None  # (GDAL's warp of an image: made again as a whole, warp_draw.drawn)
    key = source, _settings(provider)
    with _lock:
        tried = _no_use.get(key)
        if tried is not None and time.monotonic() - tried < AGAIN:
            return None
        ready = _anew.get(key)
    for anew in ([ready] if ready is not None else []) + [None]:
        anew = anew or _open(provider, source)
        made = told(anew, anew.block(band, extent, width, height, feedback)) if anew is not None else None
        if made is not None and not failed(made):
            with _lock:
                _no_use.pop(key, None)
                if _here is not None:
                    _anew[key] = anew
            _tell(source)
            return made
        with _lock:
            _anew.pop(key, None)
    with _lock:
        _no_use[key] = time.monotonic()
    return None


def _settings(provider) -> tuple:
    """What the provider was told beyond its source, as far as it changes what is read."""
    bands = range(1, provider.bandCount() + 1)
    return (tuple((provider.useSourceNoDataValue(b), tuple((r.min(), r.max()) for r in provider.userNoDataValues(b))) for b in bands),
            provider.isProviderResamplingEnabled(), provider.zoomedInResamplingMethod(), provider.zoomedOutResamplingMethod())


def _open(provider, source: str) -> Optional[QgsRasterDataProvider]:
    from .warp_draw import set_like

    anew = QgsProviderRegistry.instance().createProvider("gdal", source, QgsDataProvider.ProviderOptions())
    if anew is None or not anew.isValid() or anew.bandCount() != provider.bandCount():
        return None
    set_like(anew, provider)
    return everyones(anew)


def _tell(source: str) -> None:
    here = _here
    if here is not None:
        try:
            here.lost.emit(source)
        except RuntimeError:  # (the plugin is being unloaded)
            pass


@atexit.register
def forget() -> None:
    """The files opened anew here closed (those in use as their reading ends)."""
    with _lock:
        gone = list(_anew.values())
        _anew.clear()
        _no_use.clear()
    del gone


class Reconnect(QObject):
    """Has the project's layers open a file again whose connection a drawing found lost."""

    #: The source of a provider that can no longer read, though its file opens (from any thread).
    lost = pyqtSignal(str)

    def __init__(self, parent=None, project: Optional[QgsProject] = None):
        super().__init__(parent)
        self.project = project or QgsProject.instance()
        #: Source → when its layers opened it again.
        self._done: dict = {}
        self._close = QTimer(self)
        self._close.setSingleShot(True)
        self._close.setInterval(int(KEPT * 1000))
        self._close.timeout.connect(forget)
        self.lost.connect(self._again, Qt.ConnectionType.QueuedConnection)

    def start(self) -> None:
        global _here
        _here = self
        self.project.layersWillBeRemoved.connect(self.let_go)

    def stop(self) -> None:
        global _here
        if _here is self:
            _here = None
            self.project.layersWillBeRemoved.disconnect(self.let_go)
        self._close.stop()
        forget()

    def let_go(self, _layer_ids=None) -> None:
        """The files are about to be closed or replaced: not kept open here either."""
        forget()

    def _again(self, source: str) -> None:
        self._close.start()
        now = time.monotonic()
        if _here is not self or now - self._done.get(source, -REST) < REST:
            return
        layers = [layer for layer in self.project.mapLayers().values() if reads(layer, source)]
        for layer in layers:
            open_again(layer)
        forget()
        if any(no_file(layer.dataProvider()) for layer in layers):
            return  # (gone again meanwhile: the drawings to come tell of it)
        self._done[source] = time.monotonic()
        if layers:
            name = os.path.basename(source.split("|")[0])
            QgsMessageLog.logMessage(f"{name}: ファイルとの接続が切れていたため再接続（レイヤー {len(layers)} 件）",
                                     LOG_TAG, Qgis.MessageLevel.Info, notifyUser=False)


def reads(layer, source: str) -> bool:
    """Whether the layer reads `source` (a provider's)."""
    if not isinstance(layer, QgsRasterLayer) or layer.providerType() != "gdal" or layer.dataProvider() is None:
        return False
    return source in (layer.source(), layer.dataProvider().dataSourceUri())


def open_again(layer: QgsRasterLayer) -> None:
    """The layer's file opened again: by QGIS's provider, and by what MIKAGE keeps open for its drawings."""
    from . import enhance_renderer, quick_pan, warp_draw

    provider = layer.dataProvider()
    provider.reloadData()
    smooth_read.close(layer)
    key = smooth_read.key_of(provider)
    if key is not None:
        smooth_read.forget(key[0])
        warp_draw.forget(key[0])
    enhance_renderer.opened_again(layer)
    quick_pan.opened_again(layer)
    layer.triggerRepaint()
