"""
地図サービスの問い合わせの中断 (qgis_io/calm_cancel.py): a drawing called off is heard of in the thread that asks, once it
waits for its answer and not before; what went wrong is told as before.
"""
import threading

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import Qgis, QgsRasterBlock, QgsRasterBlockFeedback, QgsRasterInterface, QgsRasterLayer, QgsRectangle  # noqa: E402
from qgis.PyQt import sip  # noqa: E402
from qgis.PyQt.QtCore import QEventLoop, QRunnable, QThreadPool, QTimer  # noqa: E402

from mikage.qgis_io.calm_cancel import CalmProjector, ear, may_be_lost  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402


class Asks(QgsRasterInterface):
    """What asks a server: it is about to (`asking`), goes on once told to (`go`), then waits in its event loop."""

    def __init__(self):
        super().__init__()
        self.asking, self.go, self.notes = threading.Event(), threading.Event(), []

    def bandCount(self):
        return 1

    def dataType(self, band_no):
        return Qgis.DataType.Byte

    def block(self, band_no, extent, width, height, feedback=None):
        loop = QEventLoop()
        self.notes.append(feedback.isPreviewOnly())
        self.of_python = sip.ispycreated(feedback)
        feedback.canceled.connect(loop.quit)
        self.asking.set()
        self.go.wait(20)
        self.notes.append(feedback.isCanceled())
        late = QTimer()
        late.setSingleShot(True)
        late.timeout.connect(lambda: (self.notes.append("late"), loop.quit()))
        late.start(10000)
        if not feedback.isCanceled():
            loop.exec()
        self.notes.append(feedback.isCanceled())
        feedback.appendError("no answer")
        return QgsRasterBlock(Qgis.DataType.Byte, width, height)


class Draws(QRunnable):
    def __init__(self, projector, feedback, done):
        super().__init__()
        self.projector, self.feedback, self.done = projector, feedback, done

    def run(self):
        block = self.projector.block(1, QgsRectangle(0, 0, 10, 10), 5, 4, self.feedback)
        self.done.append((block.width(), block.height()))


@pytest.fixture
def drawing():
    asks, projector, feedback, done = Asks(), CalmProjector().clone(), QgsRasterBlockFeedback(), []
    feedback.setPreviewOnly(True)
    assert projector.setInput(asks)
    yield asks, projector, feedback, done
    asks.go.set()
    assert QThreadPool.globalInstance().waitForDone(20000)


def test_called_off_while_it_asks(drawing):
    asks, projector, feedback, done = drawing
    QThreadPool.globalInstance().start(Draws(projector, feedback, done))
    assert asks.asking.wait(10)
    feedback.cancel()
    asks.go.set()
    assert wait_for(lambda: done, 8000)
    # Not called off until it waits, then at once.
    assert asks.notes == [True, False, True] and done == [(5, 4)]
    assert feedback.errors() == ["no answer"]
    # Made by QGIS: one of Python's own, connected to in a thread, stopped QGIS for good now and then (2026-12-26).
    assert asks.of_python is False
    # The next piece of the same drawing, in the same thread or (never in QGIS) in another: as called off.
    projector.block(1, QgsRectangle(0, 0, 10, 10), 5, 4, feedback)
    assert feedback.errors() == ["no answer"]


def test_called_off_before(drawing):
    asks, projector, feedback, done = drawing
    feedback.cancel()
    asks.go.set()
    QThreadPool.globalInstance().start(Draws(projector, feedback, done))
    assert wait_for(lambda: done, 8000)
    assert not asks.notes  # (QGIS's own projector asks for nothing then)


def test_a_copy(drawing):
    _asks, projector, _feedback, _done = drawing
    projector.setPrecision(CalmProjector.Precision.Exact)
    copy = projector.clone()
    assert type(copy) is CalmProjector and copy.precision() == CalmProjector.Precision.Exact


def test_only_a_drawing_prepared_in_the_main_thread_has_its_own():
    found = []
    thread = threading.Thread(target=lambda: found.append(ear()))
    thread.start()
    thread.join()
    mine, other = ear(), []
    thread = threading.Thread(target=lambda: other.append((mine.taken(), mine.taken())))
    thread.start()
    thread.join()
    assert found == [None] and other == [(True, True)] and not mine.taken()


def test_which_layers(tmp_path):
    assert not may_be_lost(None)
    assert not may_be_lost(QgsRasterLayer(str(tmp_path / "none.tif"), "a"))
