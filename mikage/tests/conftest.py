import importlib.util
import os
import socketserver
import sys
import time

# One BLAS thread per test process: the AI tests' NumPy otherwise starts a thread per core in each
# pytest-xdist worker, and the threads fight over the cores (slower than one process). Before NumPy loads.
for _name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_name, "1")

# The PC's clock in 日本時間, as on the PCs MIKAGE runs on (the screens show 日本時間 whatever the PC's zone,
# core/time_display.py; the tests that work out a time with the PC's clock then agree with them).
# Set the zone only where it can be set (not on Windows).
if hasattr(time, "tzset"):
    os.environ["TZ"] = "Asia/Tokyo"
    time.tzset()

# The plugin's folder's parent, so `mikage` imports as a package.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import numpy  # noqa: E402
import pytest  # noqa: E402

# The tests' local HTTP servers stop within 0.05 s of shutdown() (0.5 s by default, for each of ~30 tests).
socketserver.BaseServer.serve_forever.__defaults__ = (0.05,)


def pytest_addoption(parser):
    parser.addoption("--full", action="store_true", default=False,
                     help="also the slow tests (AI training until it learns); MIKAGE_FULL_TESTS=1 does the same")


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: long tests (AI training until it learns), only with --full")
    # With pytest-timeout (requirements-test.txt): a test that hangs (Qt waiting in C++, where Python's signals
    # never come) is stopped after 5 minutes with every thread's stack, instead of holding the run for good.
    if config.pluginmanager.hasplugin("timeout") and not getattr(config.option, "timeout", None):
        config.option.timeout = 300
        config.option.timeout_method = "thread"
    # QGIS / GDAL on the system are built against NumPy 1.x: with NumPy 2 (e.g. pulled in by `pip install onnxruntime`)
    # about 200 tests fail or crash in GDAL. Say so once instead.
    if int(numpy.__version__.split(".")[0]) >= 2 and importlib.util.find_spec("osgeo") is not None:
        try:
            from osgeo import gdal  # noqa: F401
        except Exception:  # noqa: BLE001 - no GDAL for this Python: the QGIS tests skip themselves
            gdal = None
        try:
            if gdal is not None:
                from osgeo import gdal_array  # noqa: F401
        except Exception as e:  # noqa: BLE001
            raise pytest.UsageError(
                f"NumPy {numpy.__version__} では QGIS / GDAL が動かない（{e}）。"
                "`pip uninstall numpy` でシステムの NumPy 1.x に戻すか、`pip install \"numpy<2\"`") from e


def pytest_collection_modifyitems(config, items):
    # MIKAGE_SHARD=2/4 (GitHub Actions): only the 2nd of 4 parts of the tests, dealt one by one in the collected order
    # (the same in every pytest-xdist worker), so that the tests of a slow file are in every part.
    shard = os.environ.get("MIKAGE_SHARD")
    if shard:
        number, count = (int(n) for n in shard.split("/"))
        items[:] = items[number - 1::count]
    if config.getoption("--full") or os.environ.get("MIKAGE_FULL_TESTS") == "1":
        return
    skip = pytest.mark.skip(reason="遅いテスト（--full で実行）")
    for item in items:
        if "slow" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True, scope="session")
def no_freeze_at_the_first_request():
    """
    A run froze for good now and then, every thread waiting (no timeout either: pytest-timeout's thread waits too):
    QGIS's request ending in a thread disconnects from the application, holding one of Qt's locks, and an application
    made in Python (start_app; QGIS makes its own in C++) looks with the GIL for a Python `disconnectNotify`, while
    the main thread, holding the GIL, waits for that lock. Only its first time: that is here, in the main thread.
    """
    core = sys.modules.get("qgis.core")
    app = core.QgsApplication.instance() if core is not None else None
    if app is not None:
        def nothing():
            pass

        app.aboutToQuit.connect(nothing)
        app.aboutToQuit.disconnect(nothing)


@pytest.fixture(autouse=True)
def windows_put_away():
    """
    The windows a test put away (deleteLater) go with it, as they do in QGIS as soon as its event loop goes on. Left for
    a later test, their Python side was collected first, and an event still queued for one crashed that test's process
    (the 点検 window closed at the end of a test: the first window shown after it).
    """
    yield
    core = sys.modules.get("qgis.PyQt.QtCore")
    if core is not None and core.QCoreApplication.instance() is not None:
        core.QCoreApplication.sendPostedEvents(None, core.QEvent.Type.DeferredDelete)


@pytest.fixture(autouse=True)
def no_esri_network(monkeypatch):
    """
    No request leaves the tests: the plugin's Esri client fails at once until a
    test puts its FakeEsri in (initGui reads the settings file and asks the
    catalogs before the test can, and a real request may hang without a network).
    """
    try:
        from mikage.core.esri import EsriClient, EsriError
        from mikage.qgis_io.context import PluginContext
    except ImportError:  # no QGIS
        return

    def offline(url, form):
        raise EsriError(f"テストでは通信なし（{url}）")

    monkeypatch.setattr(PluginContext, "esri", lambda self, background=False: EsriClient(offline))


@pytest.fixture(autouse=True)
def own_offline_file(monkeypatch, tmp_path):
    """Each test has its own file of offline work (the cache and what waits): none is left from another test."""
    try:
        from mikage.qgis_io import settings
    except ImportError:  # no QGIS
        return
    monkeypatch.setattr(settings, "offline_path", lambda: str(tmp_path / "offline_work.sqlite"))


@pytest.fixture(autouse=True)
def text_assist_on(monkeypatch):
    """
    The generative AI's features are on in the tests (opt-in: off for a new person, ui/first_setup.py's
    「生成 AI の機能を使う」); the tests of the switch itself set it off.
    """
    try:
        from mikage.qgis_io.prefs import ai
    except ImportError:  # no QGIS
        return
    monkeypatch.setattr(ai, "TEXT_ASSIST_DEFAULT", "1")


@pytest.fixture(autouse=True)
def names_of_the_observation_dock():
    """The observation dock's parts' names on the dock, as the tests say them (obs_dock_names.py)."""
    try:
        from mikage.tests import obs_dock_names

        obs_dock_names.install()
    except ImportError:  # no QGIS
        return


@pytest.fixture(autouse=True)
def no_class_question(monkeypatch):
    """「分類の選択」 (AI results of a class name the classification does not have) is modal: as cancelled, unless a test answers it."""
    try:
        from mikage.ui import ai_results_feed
    except ImportError:  # no QGIS
        return
    monkeypatch.setattr(ai_results_feed, "ask_class_names", lambda *_args: None)


@pytest.fixture(autouse=True)
def no_thing_question(monkeypatch):
    """What 観測記録 asks before one 対象物 would become two (ui/obs_dock/one_thing.py) is modal: as 入力に戻る, unless a test answers it."""
    try:
        from mikage.ui.obs_dock import one_thing
    except ImportError:  # no QGIS
        return
    monkeypatch.setattr(one_thing, "ask_which", lambda *_args, **_kw: "")


@pytest.fixture(autouse=True)
def no_upload_question(monkeypatch):
    """
    The question about the work waiting (a modal box) never opens by itself in a test: nobody answers it, and
    the run would hang until its timeout. The tests that ask put their own answer in.
    """
    try:
        from mikage.ui import offline_status
    except ImportError:  # no QGIS
        return
    monkeypatch.setattr(offline_status, "ask_upload", lambda parent, work, back: "later")


@pytest.fixture(autouse=True)
def own_place_cache(monkeypatch, tmp_path):
    """Each test has its own 地名・国の控え (memory and file): none is left from another test."""
    from mikage.core.obs import place_cache

    try:
        from mikage.qgis_io import settings
    except ImportError:  # no QGIS
        settings = None
    if settings is not None:
        monkeypatch.setattr(settings, "place_cache_path", lambda: str(tmp_path / "place_cache.sqlite"))
    place_cache.PLACES.close()
    yield
    place_cache.PLACES.close()


@pytest.fixture(autouse=True)
def own_opened_images(monkeypatch, tmp_path):
    """Each test has its own 開いた画像の履歴 (core/catalog/opened.py), never the profile's."""
    try:
        from mikage.qgis_io import settings
    except ImportError:  # no QGIS
        return
    monkeypatch.setattr(settings, "opened_images_path", lambda: str(tmp_path / "opened_images.json"))


@pytest.fixture(autouse=True)
def own_audit_folder(monkeypatch, tmp_path):
    """Each test's audit log (監査ログ) is written in its own folder, never the profile's; none is left set after it."""
    from mikage.core import audit

    try:
        from mikage.ui import audit_status
    except ImportError:  # no QGIS
        audit_status = None
    if audit_status is not None:
        monkeypatch.setattr(audit_status, "default_folder", lambda: str(tmp_path / "audit"))
    yield
    audit.set_log(None)


@pytest.fixture(autouse=True)
def own_feature_use_folder(monkeypatch, tmp_path):
    """Each test's counts of 機能の使われ方 are kept in its own folder, never the profile's."""
    try:
        from mikage.ui import feature_use
    except ImportError:  # no QGIS
        return
    monkeypatch.setattr(feature_use, "default_folder", lambda: str(tmp_path / "feature-use"))


@pytest.fixture(autouse=True)
def no_time_zone_rules():
    """Each test starts with no settings file's time zones (they are module state, as in the viewer)."""
    from mikage.core import time_zone

    yield
    time_zone.set_rules([])


@pytest.fixture(autouse=True)
def japan_time_display():
    """Each test ends with the times shown in 日本時間 (時刻の表示 is module state, core/time_display.py)."""
    from mikage.core import time_display

    yield
    time_display.choose("jst")


@pytest.fixture(autouse=True)
def default_edit_tracking():
    """Each test starts with the default tracking fields (module state, set from the settings file)."""
    from mikage.core import edit_stamp

    yield
    edit_stamp.set_tracking(None)


@pytest.fixture(autouse=True)
def no_name_links():
    """Each test starts with every table judged by names (core/name_links.py: module state, set from the settings file)."""
    from mikage.core import name_links

    yield
    name_links.use([])


@pytest.fixture(autouse=True)
def no_first_setup_page(monkeypatch):
    """「最初の設定」 does not pop up in every plugin test (tests/test_qgis_first_setup.py turns it on)."""
    try:
        from mikage.ui import first_setup
    except ImportError:  # no QGIS
        return
    monkeypatch.setattr(first_setup, "ENABLED", False)


@pytest.fixture(autouse=True)
def no_preload(monkeypatch):
    """「先読み」 does not start reads of its own in every plugin test (tests/test_qgis_preload.py turns it on)."""
    try:
        from mikage.qgis_io import preload
    except ImportError:  # no QGIS
        return
    monkeypatch.setattr(preload.Preloader, "DELAY_MS", 24 * 3600 * 1000)


@pytest.fixture(autouse=True)
def no_analysis_autostart(monkeypatch):
    """統合データ分析's server does not start with every plugin test's settings file
    (tests/test_qgis_mock_esri.py turns it on)."""
    try:
        from mikage.qgis_io import analysis_web
    except ImportError:  # no QGIS
        return
    monkeypatch.setattr(analysis_web, "AUTOSTART", False)


@pytest.fixture(autouse=True)
def no_stall_watch(monkeypatch):
    """「画面が止まった」 is not told in every plugin test (a busy test run stops the screen; tests/test_qgis_stall_watch.py turns it on)."""
    try:
        from mikage.qgis_io import stall_watch
    except ImportError:  # no QGIS
        return
    monkeypatch.setattr(stall_watch.StallWatch, "ENABLED", False)


@pytest.fixture(autouse=True)
def no_crash_log(monkeypatch):
    """The crash file and the threads' error hook stay off in the plugin's tests (tests/test_qgis_crash_log.py turns them on)."""
    try:
        from mikage.qgis_io import crash_log
    except ImportError:  # no QGIS
        return
    monkeypatch.setattr(crash_log, "ENABLED", False)


@pytest.fixture(autouse=True)
def no_raster_speed(monkeypatch):
    """地図の描画を速くする設定 is not used in every plugin test (each xdist worker would decode GDAL's reads on cores the
    others use, and QGIS's options would be changed; tests/test_qgis_raster_speed.py turns it on)."""
    try:
        from mikage.qgis_io import raster_speed
    except ImportError:  # no QGIS
        return
    monkeypatch.setattr(raster_speed, "ENABLED", False)


@pytest.fixture(autouse=True)
def nearest_zoomed_in(monkeypatch):
    """拡大時の補間 is 最近傍 in every plugin test (they compare the pixels QGIS draws, many with an image drawn zoomed in;
    tests/test_qgis_lagrange.py chooses Lagrange)."""
    try:
        from mikage.qgis_io import lagrange
    except ImportError:  # no QGIS
        return
    monkeypatch.setattr(lagrange, "_method", lagrange.NEAREST)
    monkeypatch.setattr(lagrange, "DEFAULT", lagrange.NEAREST)
    monkeypatch.setattr(lagrange, "THRESHOLD", lagrange.THRESHOLD)  # (a settings file's rasterSpeed.zoomInFrom)


@pytest.fixture(autouse=True)
def gdal_chooses_the_level(monkeypatch):
    """縮小時のピラミッド is not used in every plugin test (GDAL's choice of a pyramid level, as the tests' pixels were
    drawn; tests/test_qgis_coarser_level.py uses it). 速い描画 is on as it is for everyone (its pixels are QGIS's)."""
    try:
        from mikage.qgis_io import coarser_level
    except ImportError:  # no QGIS
        return
    monkeypatch.setattr(coarser_level, "LIMIT", 1.0)


@pytest.fixture(autouse=True)
def one_pixel_each(monkeypatch):
    """縮小・拡大をなめらかに is not used in every plugin test (the pixels of images drawn zoomed out as QGIS chooses them;
    tests/test_qgis_smooth_read.py uses it); the files it opened are let go of after each test."""
    try:
        from mikage.qgis_io import smooth_read
    except ImportError:  # no QGIS (a generator fixture must still yield)
        yield
        return
    monkeypatch.setattr(smooth_read, "ON", False)
    yield
    smooth_read.forget()


@pytest.fixture(autouse=True)
def opened_at_once(monkeypatch):
    """Images over the network are opened where they are asked for, as those on this PC, in every test but
    tests/test_qgis_open_ahead.py (the tests' UNC paths and URLs: what comes after the opening is looked at next)."""
    try:
        from mikage.qgis_io import open_ahead
    except ImportError:  # no QGIS
        return
    monkeypatch.setattr(open_ahead, "ON", False)


@pytest.fixture(autouse=True)
def qgis_reprojects(monkeypatch):
    """座標系の違う画像 are drawn by QGIS's projector in every test but tests/test_qgis_warp_draw.py (GDAL's warp places
    the pixels as QGIS does, but not to the last pixel's edge); its warped images are let go of after each test."""
    try:
        from mikage.qgis_io import warp_draw
    except ImportError:  # no QGIS (a generator fixture must still yield)
        yield
        return
    monkeypatch.setattr(warp_draw, "ON", False)
    yield
    warp_draw.forget()


@pytest.fixture(autouse=True)
def no_shape_receiver(monkeypatch):
    """「外部から図形を受け取る」 does not listen in every plugin test (tests/test_qgis_shape_receiver.py turns it on)."""
    try:
        from mikage.ui import shape_receiver
    except ImportError:  # no QGIS
        return
    monkeypatch.setattr(shape_receiver.ShapeReceiver, "LISTEN", False)


def _let_go_of_keys_and_buttons() -> None:
    """Ctrl, Shift… and mouse buttons Qt Test left held for the process: let go of (see `no_keys_held`)."""
    widgets = sys.modules.get("qgis.PyQt.QtWidgets")
    if widgets is None or widgets.QApplication.instance() is None:
        return
    from qgis.PyQt.QtCore import Qt
    from qgis.PyQt.QtTest import QTest

    app = widgets.QApplication
    held, pressed = app.keyboardModifiers(), app.mouseButtons()
    if held == Qt.KeyboardModifier.NoModifier and pressed == Qt.MouseButton.NoButton:
        return
    nobody = widgets.QWidget()
    if held != Qt.KeyboardModifier.NoModifier:
        # A release with no modifier: QApplication keeps the modifiers of the last such event.
        QTest.keyRelease(nobody, Qt.Key.Key_Shift, Qt.KeyboardModifier.NoModifier)
    for button in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton, Qt.MouseButton.MiddleButton):
        if pressed & button:
            QTest.mouseRelease(nobody, button, Qt.KeyboardModifier.NoModifier)
    nobody.deleteLater()


@pytest.fixture(autouse=True)
def no_keys_held():
    """
    No key nor mouse button held at a test's start: QApplication keeps the
    modifiers of the last key or mouse event Qt Test sent, and its Ctrl+F or
    Ctrl+click ends with Ctrl still held (the release of Ctrl carries Ctrl).
    A later test in the same process then had Ctrl held: a row chosen by the
    code (QTableView.selectRow) was added to the rows chosen instead of
    replacing them (test_qgis_interests failed in every `-n auto` run, after
    test_qgis_help in the same worker; it passed alone).
    """
    _let_go_of_keys_and_buttons()
    yield
    _let_go_of_keys_and_buttons()


def pytest_unconfigure(config):
    """
    The plugin's GDAL datasets closed before Python's exit (QGIS and GDAL are
    gone by then: one closed after them crashed the process, "corrupted size
    vs. prev_size" or "double free", after every test had passed; the plugin's
    unload does the same in QGIS).
    """
    pixel_place = sys.modules.get("mikage.qgis_io.pixel_place")
    if pixel_place is not None:
        pixel_place.forget()
    _end_the_maps()


def _end_the_maps() -> None:
    """
    The maps of the tests ended while QGIS is still there. A drawing under way at the end otherwise closed its image after
    QGIS had closed them all (the same "corrupted size vs. prev_size" after every test had passed, one run in two of
    test_qgis_pixel_place's carried record; QGIS itself deletes its map first).
    """
    gui, widgets = sys.modules.get("qgis.gui"), sys.modules.get("qgis.PyQt.QtWidgets")
    if gui is None or widgets is None or widgets.QApplication.instance() is None:
        return
    from qgis.PyQt import sip

    for widget in widgets.QApplication.allWidgets():
        if not sip.isdeleted(widget) and isinstance(widget, gui.QgsMapCanvas):
            sip.delete(widget)
