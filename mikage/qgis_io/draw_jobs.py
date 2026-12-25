"""
描画の中断: a map drawing of the plugin's own (QgsMapRendererParallelJob) called off without waiting for its threads.

A thread of a drawing called off may never come back (a request to an ArcGIS server, qgis_io/draw_threads.py; an image on
a share that does not answer). `job.cancel()` waits for it, and so does deleting a job under way: QGIS froze for good
(「スワイプ比較」 turned off with ArcGIS layers on the map; found 2026-12-26). So the job is told to stop, as QGIS's own map
does with its drawings, and kept until it has.
"""
from __future__ import annotations

import time
import weakref
from typing import List

from qgis.PyQt import sip
from qgis.PyQt.QtCore import QThreadPool, QTimer

#: How long the plugin waits for them when it goes (s): their threads may be in its Python.
LAST = 2.0

#: The drawings called off that have not stopped yet.
_ending: List[object] = []


def let_go(job) -> None:
    """The drawing called off: nothing hears from it any more."""
    try:
        job.finished.disconnect()
    except TypeError:  # (nothing was to hear of it)
        pass
    if not job.isActive():
        return
    _ending.append(job)
    # (Not the job itself: it would hold itself, and its picture.)
    held = weakref.ref(job)
    job.finished.connect(lambda: _ended(held()))
    job.cancelWithoutBlocking()


def _ended(job) -> None:
    # (Once QGIS is back out of the job's signal.)
    QTimer.singleShot(0, lambda: job in _ending and _ending.remove(job))


def wait_out() -> None:
    """The plugin goes: the drawings called off have stopped, but for those whose threads do not come back."""
    if not _ending:
        return
    pool = QThreadPool.globalInstance()
    end = time.monotonic() + LAST
    while pool.activeThreadCount() and time.monotonic() < end:
        time.sleep(0.005)
    stopped = not pool.activeThreadCount()
    for job in _ending:
        if stopped:
            job.cancel()  # (only its signal was still to come)
        else:
            sip.transferto(job, None)  # (deleted by Python, it would wait for its threads)
    _ending.clear()
