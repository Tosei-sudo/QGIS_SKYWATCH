"""
戻らない描画のスレッドの補充と片付け (qgis_io/draw_threads.py): the map is drawn though QGIS's drawing threads all wait for
good, the pool is as it was once they are back, and those that wait for an answer that cannot come are sent home.
"""
import socket
import threading
import time

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import (  # noqa: E402
    QgsFeature, QgsGeometry, QgsMapRendererParallelJob, QgsMapSettings, QgsNetworkAccessManager, QgsPointXY, QgsVectorLayer,
)
from qgis.PyQt.QtCore import QEventLoop, QRunnable, QSize, QThreadPool, QUrl  # noqa: E402
from qgis.PyQt.QtNetwork import QNetworkRequest  # noqa: E402

from mikage.qgis_io import draw_threads  # noqa: E402
from mikage.qgis_io.draw_threads import GRACE, HOLD, LOST, DrawThreads, Requests, ThreadCount  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402


class Waits(QRunnable):
    """A drawing that does not come back until `event`."""

    def __init__(self, event):
        super().__init__()
        self.event = event

    def run(self):
        self.event.wait(60)


class Asks(QRunnable):
    """A drawing that asks a server; `lost`: called off as it does, so its answer never comes (as QGIS's own does it)."""

    def __init__(self, url, lost, through):
        super().__init__()
        self.url, self.lost, self.through = url, lost, through

    def run(self):
        reply = QgsNetworkAccessManager.instance().get(QNetworkRequest(QUrl(self.url)))
        loop = QEventLoop()
        reply.finished.connect(loop.quit)
        if self.lost:
            reply.deleteLater()
        loop.exec()
        self.through.append("lost" if self.lost else reply.error())


@pytest.fixture
def clock(monkeypatch):
    """The time draw_threads reads, moved by hand."""
    now = [1000.0]

    class Time:
        monotonic = staticmethod(lambda: now[0])
        perf_counter = staticmethod(time.perf_counter)
        sleep = staticmethod(time.sleep)

    monkeypatch.setattr(draw_threads, "time", Time)
    return now


@pytest.fixture
def said(monkeypatch):
    lines = []

    class Log:
        logMessage = staticmethod(lambda text, *_a, **_k: lines.append(text))

    monkeypatch.setattr(draw_threads, "QgsMessageLog", Log)
    return lines


@pytest.fixture
def full():
    """QGIS's own pool of two threads, both waiting."""
    pool = QThreadPool.globalInstance()
    pool.waitForDone(20000)
    before = pool.maxThreadCount()
    pool.setMaxThreadCount(2)
    event = threading.Event()
    for _ in range(2):
        pool.start(Waits(event))
    assert wait_for(lambda: pool.activeThreadCount() == 2)
    yield pool, event
    event.set()
    pool.waitForDone(20000)
    pool.setMaxThreadCount(before)


@pytest.fixture
def silent():
    """A server that takes requests and does not answer."""
    with socket.create_server(("127.0.0.1", 0)) as server:
        yield f"http://127.0.0.1:{server.getsockname()[1]}/"


@pytest.fixture
def idle(clock, said):
    """QGIS's own pool of three threads, none at work, and the plugin's watch of it (looking only when told)."""
    pool = QThreadPool.globalInstance()
    pool.waitForDone(20000)
    before = pool.maxThreadCount(), pool.expiryTimeout()
    pool.setMaxThreadCount(3)
    threads = DrawThreads()
    threads.start()
    threads._timer.stop()
    threads.look()
    yield threads
    threads.stop()
    pool.waitForDone(20000)
    assert pool.expiryTimeout() == before[1]
    pool.setMaxThreadCount(before[0])


def watch(threads, clock, seconds):
    for _ in range(int(seconds / 2)):
        clock[0] += 2
        threads.look()


def test_the_fewest_at_work_over_a_while():
    count = ThreadCount()
    assert count.held(10) == 0
    for t, active in enumerate((3, 5, 2, 4, 4, 6)):
        count.add(t * 2.0, active)
    assert count.held(10) == 2  # (never fewer than 2 at a time)
    assert count.held(4) == 4  # (the last three counts)
    assert count.held(12) == 0  # (not watched so long)
    count.add(12.0, 0)
    assert count.held(10) == 0
    for t in range(1000):
        count.add(14.0 + t * 2, 1)
    assert count.held(LOST) == 1 and len(count._seen) <= LOST / 2 + 2


def test_a_map_is_drawn_though_every_thread_waits(full, clock, said):
    pool, event = full
    layer = QgsVectorLayer("Point?crs=EPSG:4326", "points", "memory")
    feature = QgsFeature()
    feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(139.7, 35.3)))
    layer.dataProvider().addFeatures([feature])
    settings = QgsMapSettings()
    settings.setLayers([layer])
    settings.setDestinationCrs(layer.crs())
    settings.setOutputSize(QSize(60, 60))
    settings.setExtent(layer.extent().buffered(0.1))
    job = QgsMapRendererParallelJob(settings)
    job.start()
    threads = DrawThreads()
    try:
        threads.look()
        watch(threads, clock, HOLD - 2)
        assert not wait_for(lambda: not job.isActive(), ms=500)  # (as QGIS is without it)
        assert pool.maxThreadCount() == 2
        watch(threads, clock, 2)
        assert pool.maxThreadCount() == 4
        assert wait_for(lambda: not job.isActive(), ms=10000)
        assert len({job.renderedImage().pixel(x, 30) for x in range(60)}) > 1
        assert not said
        watch(threads, clock, LOST)
        assert len(said) == 1 and "2 個" in said[0]
        # Back again: the pool as QGIS had it.
        event.set()
        assert wait_for(lambda: pool.activeThreadCount() == 0)
        watch(threads, clock, 2)
        assert pool.maxThreadCount() == 2
    finally:
        event.set()
        threads.stop()
        job.cancel()


def test_the_number_of_cores_changed_meanwhile_is_kept(full, clock, said):
    pool, event = full
    threads = DrawThreads()
    threads.look()
    watch(threads, clock, HOLD)
    assert pool.maxThreadCount() == 4
    pool.setMaxThreadCount(3)  # (「描画に使うコアの最大数」)
    watch(threads, clock, 2)
    assert pool.maxThreadCount() == 5
    threads.stop()
    assert pool.maxThreadCount() == 5  # (two still wait)
    event.set()
    assert wait_for(lambda: pool.activeThreadCount() == 0)
    threads.look()
    threads.stop()
    assert pool.maxThreadCount() == 3


def test_the_last_request_of_each_thread():
    requests = Requests()
    requests.asked(1, 100, 0.0)
    requests.asked(2, 200, 0.0)
    requests.asked(3, 300, 50.0)
    assert requests.waiting(74.0, 75.0) == set()
    assert requests.waiting(75.0, 75.0) == {100, 200}
    requests.heard(1, 60.0)  # (still coming in)
    requests.asked(4, 200, 60.0)  # (through with the first)
    requests.ended(2)
    assert requests.waiting(75.0, 75.0) == set() and requests.waiting(135.0, 75.0) == {100, 200, 300}
    requests.ended(4)
    requests.ended(99)
    requests.heard(99, 1.0)
    requests.through(300)
    assert requests.waiting(1000.0, 75.0) == {100}
    requests.forget()
    assert not requests.waiting(1000.0, 0.0)


def limit():
    return QgsNetworkAccessManager.timeout() / 1000 + GRACE


def test_threads_waiting_for_an_answer_that_cannot_come_are_sent_home(idle, clock, said, silent):
    pool, through = idle.pool, []
    assert pool.maxThreadCount() == 3 and len(idle._threads) >= 3 + draw_threads.SPARE
    for _ in range(2):
        pool.start(Asks(silent, True, through))
    assert wait_for(lambda: len(idle.requests.waiting(clock[0], 0)) == 2)
    assert not wait_for(lambda: through, ms=300)
    watch(idle, clock, limit() - 2)
    assert pool.activeThreadCount() == 2 and pool.maxThreadCount() == 5 and not through and not said
    watch(idle, clock, 4)
    assert through == ["lost", "lost"] and pool.activeThreadCount() == 0
    assert len(said) == 1 and "2 個" in said[0] and idle.sent_home == 2
    watch(idle, clock, 2)
    assert pool.maxThreadCount() == 3
    # The same threads draw on: one that asks again waits for its answer (a thread told to quit would not).
    for _ in range(3):
        pool.start(Asks(silent, False, through))
    assert wait_for(lambda: len(idle.requests.waiting(clock[0], 0)) == 3)
    assert not wait_for(lambda: len(through) > 2, ms=300)
    assert pool.activeThreadCount() == 3
    watch(idle, clock, limit() + 2)
    assert len(through) == 5


def test_a_request_that_may_still_be_answered_is_left_alone(idle, clock, said, silent):
    pool, through = idle.pool, []
    pool.start(Asks(silent, True, through))
    assert wait_for(lambda: len(idle.requests.waiting(clock[0], 0)) == 1)
    watch(idle, clock, limit() - 10)
    pool.start(Asks(silent, False, through))
    assert wait_for(lambda: len(idle.requests.waiting(clock[0], 0)) == 2)
    watch(idle, clock, 12)
    assert through == ["lost"] and pool.activeThreadCount() == 1 and idle.sent_home == 1


def test_nothing_is_sent_home_while_others_work(idle, clock, said, silent):
    pool, through, event = idle.pool, [], threading.Event()
    pool.start(Asks(silent, True, through))
    pool.start(Waits(event))
    try:
        assert wait_for(lambda: idle.requests.waiting(clock[0], 0))
        watch(idle, clock, limit() + 20)
        assert not through and pool.activeThreadCount() == 2
    finally:
        event.set()
    assert wait_for(lambda: pool.activeThreadCount() == 1)
    watch(idle, clock, 2)
    assert through == ["lost"] and pool.activeThreadCount() == 0


def test_a_request_answered_is_not_waited_for(idle, clock, said):
    through = []
    with socket.create_server(("127.0.0.1", 0)) as server:
        url = f"http://127.0.0.1:{server.getsockname()[1]}/"
    idle.pool.start(Asks(url, False, through))  # (refused: ended with an error)
    assert wait_for(lambda: through)
    assert wait_for(lambda: not idle.requests.waiting(clock[0], 0))
    watch(idle, clock, limit() + 10)
    assert idle.sent_home == 0 and not said
