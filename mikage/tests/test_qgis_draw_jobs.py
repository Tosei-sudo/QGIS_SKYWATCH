"""
描画の中断 (qgis_io/draw_jobs.py): a drawing of the plugin's own whose thread does not come back is called off without
waiting for it, 「スワイプ比較」's too, and let go of once it has stopped.
"""
import gc
import threading
import time
import weakref

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import (  # noqa: E402
    QgsCoordinateReferenceSystem, QgsMapLayerRenderer, QgsMapRendererParallelJob, QgsMapSettings, QgsPluginLayer, QgsProject, QgsRectangle,
)
from qgis.PyQt.QtCore import QSize, QThreadPool  # noqa: E402

from mikage.features.enhance import Enhance  # noqa: E402
from mikage.qgis_io import draw_jobs  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402


class Waits(QgsPluginLayer):
    """A layer whose drawing does not come back until `event`."""

    def __init__(self):
        super().__init__("mikage-test-waits", "waits")
        self.event, self.at_work, self._renderers = threading.Event(), threading.Event(), []
        self.setValid(True)
        self.setCrs(QgsCoordinateReferenceSystem("EPSG:3857"))
        self.setExtent(QgsRectangle(0, 0, 50, 50))

    def setTransformContext(self, context):
        pass

    def createMapRenderer(self, context):
        layer = self

        class Renderer(QgsMapLayerRenderer):
            def render(self):
                layer.at_work.set()
                layer.event.wait(60)
                return True

        self._renderers.append(Renderer(self.id(), context))
        return self._renderers[-1]


@pytest.fixture
def waits():
    layer = Waits()
    QgsProject.instance().addMapLayer(layer)
    yield layer
    layer.event.set()
    assert QThreadPool.globalInstance().waitForDone(20000)
    QgsProject.instance().removeAllMapLayers()


def started(layer):
    settings = QgsMapSettings()
    settings.setLayers([layer])
    settings.setDestinationCrs(layer.crs())
    settings.setOutputSize(QSize(60, 60))
    settings.setExtent(layer.extent())
    job = QgsMapRendererParallelJob(settings)
    job.start()
    assert layer.at_work.wait(10)
    return job


def test_a_drawing_is_called_off_without_waiting_for_it(waits):
    job, heard = started(waits), []
    job.finished.connect(lambda: heard.append(1))
    held, before = weakref.ref(job), time.monotonic()
    draw_jobs.let_go(job)
    del job
    gc.collect()
    assert time.monotonic() - before < 5 and held() is not None
    waits.event.set()
    assert wait_for(lambda: not draw_jobs._ending) and wait_for(lambda: held() is None)
    assert not heard


def test_the_plugin_goes_while_one_does_not_come_back(waits, monkeypatch):
    monkeypatch.setattr(draw_jobs, "LAST", 0.2)
    draw_jobs.wait_out()  # (none: nothing to wait for)
    draw_jobs.let_go(started(waits))
    before = time.monotonic()
    draw_jobs.wait_out()
    gc.collect()
    assert 0.2 <= time.monotonic() - before < 5 and not draw_jobs._ending
    # One that stops in time is waited for.
    waits.event.set()
    assert wait_for(lambda: not QThreadPool.globalInstance().activeThreadCount())
    waits.event.clear()
    waits.at_work.clear()
    draw_jobs.let_go(started(waits))
    threading.Timer(0.05, waits.event.set).start()
    draw_jobs.wait_out()
    assert not draw_jobs._ending and not QThreadPool.globalInstance().activeThreadCount()


def test_the_swipe_is_turned_off_and_drawn_again_while_one_does_not_come_back(waits):
    iface = FakeIface()
    plugin = small_plugin(iface, Enhance)
    plugin.initGui()
    try:
        canvas, swipe = iface.canvas, plugin.api.swipe
        canvas.setDestinationCrs(waits.crs())
        iface.window.show()
        canvas.setLayers([waits])
        canvas.setExtent(waits.extent())
        assert canvas.mapSettings().hasValidSettings()
        canvas.stopRendering()
        iface.setActiveLayer(None)
        waits.at_work.clear()
        swipe.set_active(True)
        assert waits.at_work.wait(10)
        before = time.monotonic()
        first = swipe.job
        swipe.draw()  # (the map moved on)
        assert swipe.job is not None and swipe.job is not first
        swipe.set_active(False)
        assert time.monotonic() - before < 5 and swipe.job is None
        waits.event.set()
        assert wait_for(lambda: not draw_jobs._ending)
    finally:
        waits.event.set()
        plugin.unload()
