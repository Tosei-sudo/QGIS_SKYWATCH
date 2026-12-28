"""
裏で開いたレイヤーの座標系 (tsudo, 2026-12-28: 「Web新着画像から開くと、画像の位置が異なる場所に投影されることがある」):
a layer's CRS made again in the main thread.

QGIS (3.34 to 4) shares a CRS between everything that names it the same way, and what it computes with (PROJ's object)
belongs to the thread that made it first: when that thread ends, QGIS throws it away, for everyone. The CRS still says
it is valid, with its name and code, but nothing can be transformed from or to it any more: an image in UTM opened in a
thread (qgis_io/open_ahead.py) lay at its metres on a map in degrees or Web Mercator, the map moved there, and the
base map was not to be seen. A thread of the page's server ends with its request (each image opened from 新着画像), a
task's half a minute after its last task. The file of a layer opened here can name its CRS as a file read in a task
does, too (手元のコピー, 位置ずらし): the same.

`own_crs(layer)` gives a layer its CRS made here: under a spelling of its code nothing else uses, so that QGIS does
not hand out the thread's. (Emptying QGIS's own store of them instead made it worse: the next thread to read a file
became the owner of those the main thread had made.)

QGIS keeps the transforms too, by the codes of the two CRSs, each with the CRSs it was made from. One made from the
thread's while it lived goes on in the threads that used it, and gives any other (a drawing's) the coordinates back as
they are, saying it is valid: those kept are let go of here (one in use stays whole for its user).
"""
from __future__ import annotations

from typing import Optional

from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform

from .network import on_main_thread

PREFERRED = QgsCoordinateReferenceSystem.WktVariant.WKT_PREFERRED


def main_crs(crs: QgsCoordinateReferenceSystem, wkt: str = "") -> Optional[QgsCoordinateReferenceSystem]:
    """
    The same CRS made in the main thread (called there), None when it cannot be. `wkt`: its definition, for one without
    a code whose thread has ended (it no longer tells it itself).
    """
    code = crs.authid()
    made = QgsCoordinateReferenceSystem.fromOgcWmsCrs(code.capitalize()) if code else QgsCoordinateReferenceSystem()
    if not made.isValid() or made.authid() != code:
        wkt = wkt or crs.toWkt(PREFERRED)
        made = QgsCoordinateReferenceSystem.fromWkt(wkt + " ") if wkt else QgsCoordinateReferenceSystem()
        if not made.isValid() or made.authid() != code:
            return None
    epoch = crs.coordinateEpoch()
    if epoch == epoch:  # (not NaN: a CRS that moves with time, at one)
        made.setCoordinateEpoch(epoch)
    return made


def own_crs(layer, wkt: str = "") -> None:
    """The layer's CRS made in the main thread, the same (nothing is told of a change); in another thread, nothing is done."""
    if layer is None or not on_main_thread():
        return
    crs = layer.crs()
    made = main_crs(crs, wkt) if crs.isValid() else None
    if made is not None:
        layer.setCrs(made, False)
        QgsCoordinateTransform.invalidateCache()
