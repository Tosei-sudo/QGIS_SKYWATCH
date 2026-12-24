"""
戻らない描画のスレッドの補充: the map goes on being drawn when some of QGIS's drawing threads never come back.

QGIS draws the layers of all its maps on one pool of threads, as many as the PC has cores. A thread waiting for good is
one fewer; with the last one gone no layer is drawn any more, images and vectors alike, until QGIS is started again, and
closing it hangs (it waits for the drawing under way). That happens in QGIS itself: a drawing called off (the map moved
on) just as it sends a request to an ArcGIS server throws the request away and then waits for its answer, without a time
limit (QgsBlockingNetworkRequest::doRequest: `abort` deletes the reply, whose `finished` never comes; the same in 3.34,
3.40 and later). Layers read from `arcgisfeatureserver` and, not in tiles, `arcgismapserver`; measured on 3.34.4, one
thread lost in 11 to 50 drawings called off (2026-12-25). Python cannot keep a vector layer's drawing from it
(`QgsVectorLayer.createMapRenderer` cannot be overridden), nor wake the thread. A share that does not answer holds
threads too, for as long as it does not.

So the threads that did not come back within HOLD are not counted: the pool may have as many more, and as many fewer
again once they are back.
"""
from __future__ import annotations

import time
from collections import deque
from typing import Optional

from qgis.core import Qgis, QgsMessageLog
from qgis.PyQt.QtCore import QCoreApplication, QObject, QThreadPool, QTimer

from .preload import LOG_TAG

#: How often the threads at work are counted (ms).
LOOK_MS = 2000
#: Threads at work all this time (s) are made up for (a slow drawing's too: it does no harm, and ends with it).
HOLD = 10.0
#: Threads at work all this time (s) are taken for lost, and told in the log (QGIS gives a request up after 60 s).
LOST = 150.0
#: The most threads made up for.
MOST = 200


class ThreadCount:
    """The fewest threads at work over a while, from a count now and then (no Qt here)."""

    def __init__(self) -> None:
        self._seen: deque[tuple[float, int]] = deque()

    def add(self, now: float, active: int) -> None:
        self._seen.append((now, active))
        # (The last count older than LOST stays: it says the whole while was seen.)
        while len(self._seen) > 1 and self._seen[1][0] <= now - LOST:
            self._seen.popleft()

    def held(self, seconds: float) -> int:
        """How many threads were at work at every count of the last `seconds` (0 when not watched that long)."""
        if not self._seen or self._seen[-1][0] - self._seen[0][0] < seconds:
            return 0
        since = self._seen[-1][0] - seconds
        fewest = None
        for when, active in reversed(self._seen):
            fewest = active if fewest is None else min(fewest, active)
            if when <= since:
                break
        return fewest or 0


class DrawThreads(QObject):
    """QGIS's drawing threads made up for, while the plugin is loaded."""

    def __init__(self, parent=None, pool: Optional[QThreadPool] = None):
        super().__init__(parent)
        self.pool = pool or QThreadPool.globalInstance()
        self.count = ThreadCount()
        #: What QGIS (or the person) lets the pool have, and what this let it have.
        self._own = self.pool.maxThreadCount()
        self._given = self._own
        #: The most lost threads told so far.
        self.told = 0
        self._timer = QTimer(self)
        self._timer.setInterval(LOOK_MS)
        self._timer.timeout.connect(self.look)

    def start(self) -> None:
        self._timer.start()

    def look(self) -> None:
        most = self.pool.maxThreadCount()
        if most != self._given:  # (QGIS's option changed meanwhile: 「描画に使うコアの最大数」)
            self._own = self._given = most
        self.count.add(time.monotonic(), self.pool.activeThreadCount())
        self._give(self._own + min(self.count.held(HOLD), MOST))
        lost = self.count.held(LOST)
        if lost > self.told:
            self.told = lost
            QgsMessageLog.logMessage(QCoreApplication.translate(
                "DrawThreads", "地図の描画: QGIS の描画のスレッド {n} 個が {s} 秒以上戻らず（サーバーや共有フォルダの応答待ちの"
                "まま）、その分を増やして描画を継続").format(n=lost, s=int(LOST)), LOG_TAG, Qgis.MessageLevel.Warning, notifyUser=False)

    def _give(self, most: int) -> None:
        if most != self._given:
            self._given = most
            self.pool.setMaxThreadCount(most)

    def stop(self) -> None:
        """The plugin goes: the pool as QGIS has it, but for the threads that still do not come back."""
        self._timer.stop()
        if self.pool.maxThreadCount() == self._given:
            self._give(self._own + min(self.count.held(HOLD), MOST))
