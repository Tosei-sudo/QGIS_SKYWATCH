"""
戻らない描画のスレッドの補充と片付け: the map goes on being drawn when some of QGIS's drawing threads never come back,
and those that wait for an answer that cannot come are sent home.

QGIS draws the layers of all its maps on one pool of threads, as many as the PC has cores. A thread waiting for good is
one fewer; with the last one gone no layer is drawn any more, images and vectors alike, until QGIS is started again, and
closing it hangs (it waits for the drawing under way). That happens in QGIS itself: a drawing called off (the map moved
on) just as it sends a request to an ArcGIS server throws the request away and then waits for its answer, without a time
limit (QgsBlockingNetworkRequest::doRequest: `abort` deletes the reply, whose `finished` never comes; the same in 3.34,
3.40 and later). Layers read from `arcgisfeatureserver` and, not in tiles, `arcgismapserver`; measured on 3.34.4, one
thread lost in 11 to 50 drawings called off (2026-12-25). A map service's drawing is kept from it (calm_cancel.py); Python
cannot do so for a vector layer's (`QgsVectorLayer.createMapRenderer` cannot be overridden). A share that does not answer
holds threads too, for as long as it does not.

- 補充: the threads that did not come back within HOLD are not counted: the pool may have as many more, and as many fewer
  again once they are back.
- 片付け: a lost thread keeps its whole drawing with it: the pictures of all its layers, and the image files it has open
  (60 images opened one after another with three ArcGIS layers on the map: 71 threads, 36 files of images taken off the
  map, 7.8 GB; 2026-12-26). It waits in an event loop, which `QThread.quit` ends: the drawing, long called off, then
  cleans up after itself. Which threads: those of the pool whose last request QGIS never told the end of (Requests), for
  longer than QGIS lets any request take. Only while every thread at work waits for an answer (some may be about to get
  theirs: they are left alone) and nothing is queued: a thread told to quit ends every event loop at once from then on,
  until it is started anew, so it must not go on to another drawing (nor the pool keep it: `expiryTimeout` 0 meanwhile).
"""
from __future__ import annotations

import threading
import time
from collections import deque
from typing import Dict, Optional, Set, Tuple

from qgis.core import Qgis, QgsMessageLog, QgsNetworkAccessManager
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QCoreApplication, QObject, QRunnable, QThread, QThreadPool, QTimer

from .preload import LOG_TAG

#: How often the threads at work are counted (ms).
LOOK_MS = 2000
#: Threads at work all this time (s) are made up for (a slow drawing's too: it does no harm, and ends with it).
HOLD = 10.0
#: Threads at work all this time (s) are taken for lost, and told in the log (QGIS gives a request up after 60 s).
LOST = 150.0
#: The most threads made up for.
MOST = 200
#: A request not heard of for QGIS's own time limit and this much longer (s) has no answer to come.
GRACE = 15.0
#: The threads told to quit are waited for at most this long (s; measured: 0.02 for nine of them).
GOING = 0.3
#: The threads known beyond those the pool may have now: those it gets when some are made up for.
SPARE = 24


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


class Requests:
    """Each thread's last request that has not ended, by the thread's address (no Qt here)."""

    def __init__(self) -> None:
        self._last: Dict[int, Tuple[int, float]] = {}
        self._thread: Dict[int, int] = {}

    def asked(self, request: int, thread: int, now: float) -> None:
        # (A thread that asks again is through with what it asked before.)
        self.through(thread)
        self._last[thread] = (request, now)
        self._thread[request] = thread

    def heard(self, request: int, now: float) -> None:
        thread = self._thread.get(request)
        if thread is not None:
            self._last[thread] = (request, now)

    def ended(self, request: int) -> None:
        thread = self._thread.pop(request, None)
        if thread is not None:
            del self._last[thread]

    def through(self, thread: int) -> None:
        last = self._last.pop(thread, None)
        if last is not None:
            self._thread.pop(last[0], None)

    def forget(self) -> None:
        self._last.clear()
        self._thread.clear()

    def waiting(self, now: float, seconds: float) -> Set[int]:
        """The threads whose last request was not heard of for `seconds`."""
        return {thread for thread, (_request, when) in self._last.items() if now - when >= seconds}


class _RollCall:
    """The pool's free threads, by address: each holds a runnable until all have one, so no thread answers twice."""

    class _Here(QRunnable):
        def __init__(self, call: "_RollCall") -> None:
            super().__init__()
            self.call = call

        def run(self) -> None:
            self.call.here(sip.unwrapinstance(QThread.currentThread()))

    def __init__(self, pool: QThreadPool, threads: int) -> None:
        self.present: Set[int] = set()
        self._left = threads
        self._lock = threading.Lock()
        self._all = threading.Event()
        for _ in range(threads):
            pool.start(self._Here(self))
        self._all.wait(GOING)

    def here(self, thread: int) -> None:
        with self._lock:
            self.present.add(thread)
            self._left -= 1
            if self._left <= 0:
                self._all.set()
        self._all.wait(GOING)


class DrawThreads(QObject):
    """QGIS's drawing threads made up for, and those lost sent home, while the plugin is loaded."""

    def __init__(self, parent=None, pool: Optional[QThreadPool] = None):
        super().__init__(parent)
        self.pool = pool or QThreadPool.globalInstance()
        self.count = ThreadCount()
        #: What QGIS (or the person) lets the pool have, and what this let it have.
        self._own = self.pool.maxThreadCount()
        self._given = self._own
        #: The most lost threads told so far, and those sent home (all of them, and what the log said last).
        self.told = 0
        self.sent_home = 0
        self._said_home = 0
        self.requests = Requests()
        #: The pool's threads by address (it keeps them, asleep or ended, as long as one of them is at work).
        self._threads: Set[int] = set()
        #: The pool's own `expiryTimeout`, while threads told to quit have not all gone.
        self._expiry: Optional[int] = None
        self._timer = QTimer(self)
        self._timer.setInterval(LOOK_MS)
        self._timer.timeout.connect(self.look)

    def start(self) -> None:
        for signal, slot in self._told_by():
            signal.connect(slot)
        self._timer.start()

    # ---- the requests ------------------------------------------------------------------------------------

    def _told_by(self):
        """QGIS's signals of the requests of every thread (the main thread's manager passes them on, there)."""
        nam = QgsNetworkAccessManager.instance()
        return ((nam.requestAboutToBeCreated["QgsNetworkRequestParameters"], self._asked),
                (nam.downloadProgress, self._heard),
                (nam.finished["QgsNetworkReplyContent"], self._ended))

    def _asked(self, request) -> None:
        try:
            thread = int(request.originatingThreadId(), 16)
        except ValueError:
            return
        self.requests.asked(request.requestId(), thread, time.monotonic())

    def _heard(self, request: int, _received: int, _total: int) -> None:
        self.requests.heard(request, time.monotonic())

    def _ended(self, reply) -> None:
        self.requests.ended(reply.requestId())

    # ---- the threads -------------------------------------------------------------------------------------

    def look(self) -> None:
        most = self.pool.maxThreadCount()
        if most != self._given:  # (QGIS's option changed meanwhile: 「描画に使うコアの最大数」)
            self._own = self._given = most
        now = time.monotonic()
        self.count.add(now, self._send_home(now, self.pool.activeThreadCount()))
        self._give(self._own + min(self.count.held(HOLD), MOST))
        lost = self.count.held(LOST)
        if lost > self.told:
            self.told = lost
            self._log(QCoreApplication.translate(
                "DrawThreads", "地図の描画: QGIS の描画のスレッド {n} 個が {s} 秒以上戻らず（サーバーや共有フォルダの応答待ちの"
                "まま）、その分を増やして描画を継続").format(n=lost, s=int(LOST)), Qgis.MessageLevel.Warning)

    def _give(self, most: int) -> None:
        if most != self._given:
            self._given = most
            self.pool.setMaxThreadCount(most)

    def _send_home(self, now: float, active: int) -> int:
        """The threads that wait for an answer that cannot come told to go; how many are at work then."""
        if self._expiry is not None and not active:
            self._keep_again()
        if not active:
            # (What is left was asked by threads that are through with it, or by none of the pool's.)
            self.requests.forget()
            self._know(0)
            return 0
        limit = QgsNetworkAccessManager.timeout() / 1000.0
        lost = self.requests.waiting(now, (limit if limit > 0 else LOST) + GRACE) & self._threads
        asking = self.requests.waiting(now, 0.0) & self._threads
        if active != len(asking) or active >= self.pool.maxThreadCount():
            return active
        self._know(active)
        if not lost:
            return active
        if self._expiry is None:
            self._expiry = self.pool.expiryTimeout()
            self.pool.setExpiryTimeout(0)
        for thread in lost:
            sip.wrapinstance(thread, QThread).quit()
            self.requests.through(thread)
        end = time.perf_counter() + GOING
        while self.pool.activeThreadCount() > active - len(lost) and time.perf_counter() < end:
            time.sleep(0.002)  # (Not `wait`: their drawing may need Python.)
        left = self.pool.activeThreadCount()
        if left <= active - len(lost):
            time.sleep(0.002)
            self._keep_again()
        self.sent_home += active - left
        # (Told at 1, 2, 4, 8… of them: they come by the hundred in a day's work.)
        if self.sent_home >= max(1, 2 * self._said_home):
            self._said_home = self.sent_home
            self._log(QCoreApplication.translate(
                "DrawThreads", "地図の描画: 中断した問い合わせの応答を待ち続けていた QGIS の描画のスレッドを片付けた（起動してから {n} 個）"
            ).format(n=self.sent_home), Qgis.MessageLevel.Info)
        return left

    def _keep_again(self) -> None:
        self.pool.setExpiryTimeout(self._expiry)
        self._expiry = None

    def _know(self, active: int) -> None:
        """Every thread the pool has, and SPARE more for it to have (it takes one it had before it makes a new one)."""
        most = self.pool.maxThreadCount()
        if len(self._threads) >= most + SPARE // 2:
            return
        self.pool.setMaxThreadCount(most + SPARE)
        try:
            self._threads |= _RollCall(self.pool, most + SPARE - active).present
        finally:
            self.pool.setMaxThreadCount(most)

    @staticmethod
    def _log(text: str, level) -> None:
        QgsMessageLog.logMessage(text, LOG_TAG, level, notifyUser=False)

    def stop(self) -> None:
        """The plugin goes: the pool as QGIS has it, but for the threads that still do not come back."""
        self._timer.stop()
        for signal, slot in self._told_by():
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):  # (never started)
                pass
        if self._expiry is not None:
            self._keep_again()
        if self.pool.maxThreadCount() == self._given:
            self._give(self._own + min(self.count.held(HOLD), MOST))
