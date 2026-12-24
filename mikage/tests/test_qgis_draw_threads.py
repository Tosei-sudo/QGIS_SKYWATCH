"""
戻らない描画のスレッドの補充 (qgis_io/draw_threads.py): the map is drawn though QGIS's drawing threads all wait for good, and
the pool is as it was once they are back.
"""
import threading

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsFeature, QgsGeometry, QgsMapRendererParallelJob, QgsMapSettings, QgsPointXY, QgsVectorLayer  # noqa: E402
from qgis.PyQt.QtCore import QRunnable, QSize, QThreadPool  # noqa: E402

from mikage.qgis_io import draw_threads  # noqa: E402
from mikage.qgis_io.draw_threads import HOLD, LOST, DrawThreads, ThreadCount  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402


class Waits(QRunnable):
    """A drawing that does not come back until `event`."""

    def __init__(self, event):
        super().__init__()
        self.event = event

    def run(self):
        self.event.wait(60)


@pytest.fixture
def clock(monkeypatch):
    """The time draw_threads reads, moved by hand."""
    now = [1000.0]

    class Time:
        monotonic = staticmethod(lambda: now[0])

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
