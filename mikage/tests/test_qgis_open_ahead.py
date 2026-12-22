"""
画像を裏で開く (qgis_io/open_ahead.py, ui/opening_ahead.py; tsudo 2026-12-22, 案 C): images over the network found and opened
in a task, then shown as an opening always did: the same layers, the folder asked for, the choice among a folder's images,
the reason when there is none, 「前の画像を閉じる」, cancelling; those on this PC at once. The catalog's paths here are
`\\\\nas\\images\\…` (a share by its name), found in a folder of this PC.
"""
import json
import threading
import time

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsRasterLayer  # noqa: E402
from qgis.PyQt.QtCore import QCoreApplication, QThread  # noqa: E402

from mikage.core.catalog.api import path_mappings_of, possible_places  # noqa: E402
from mikage.core.catalog.search import record_of  # noqa: E402
from mikage.qgis_io import catalog_io, local_copy_io, open_ahead  # noqa: E402
from mikage.qgis_io.image_layer import ImageLayer  # noqa: E402
from mikage.qgis_io.obs_images import IMAGE_ID  # noqa: E402
from mikage.qgis_io.prefs import images as image_prefs  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_catalog import plugin, searched  # noqa: E402,F401
from mikage.tests.test_qgis_events import plugin as events_plugin  # noqa: E402,F401
from mikage.tests.test_qgis_observations import geotiff  # noqa: E402

NAS = "\\\\nas\\images"


@pytest.fixture(autouse=True)
def on(monkeypatch, opened_at_once):
    monkeypatch.setattr(open_ahead, "ON", True)


@pytest.fixture
def made(monkeypatch):
    """Where each image was opened: (its file's name, whether in the main thread)."""
    seen = []
    layer_at = catalog_io.layer_at

    def opened(path, *args):
        there = getattr(catalog_io.prepared, "ahead", None)
        if there is None or path not in there._layers:
            seen.append((path.replace("\\", "/").rsplit("/", 1)[-1], QThread.currentThread() is APP.thread()))
        return layer_at(path, *args)

    monkeypatch.setattr(catalog_io, "layer_at", opened)
    return seen


@pytest.fixture
def dock(plugin):  # noqa: F811
    """The catalog's dock, its list read, the share's folder chosen before."""
    p, _iface, folder, _fake, _layer = plugin
    dock = p.api.image_catalog
    searched(dock)
    image_prefs.set_path_folder(NAS, str(folder))
    return dock


def rasters() -> dict:
    """The images open: id → layer."""
    return {str(layer.customProperty(IMAGE_ID)): layer for layer in QgsProject.instance().mapLayers().values()
            if isinstance(layer, QgsRasterLayer)}


def record(dock, image_id: str, path: str, sensor: str = "S1"):
    return record_of({"attributes": {"IMG_ID": image_id, "SENSOR": sensor, "PATH": path}}, dock._shown_catalog.fields)


def of_a(dock, image_id: str = "A"):
    return record(dock, image_id, NAS + "\\2026\\a.tif")


@pytest.fixture
def held(monkeypatch):
    """The readings of the ids put in it wait until they are taken out (or 10 s)."""
    ids: set = set()
    find = open_ahead.Ahead.find

    def slowly(self, rec, *args, **kwargs):
        end = time.monotonic() + 10
        while rec.id in ids and time.monotonic() < end:
            time.sleep(0.01)
        return find(self, rec, *args, **kwargs)

    monkeypatch.setattr(open_ahead.Ahead, "find", slowly)
    yield ids
    ids.clear()


def scene(folder, name: str, files) -> str:
    for rel in files:
        path = folder / "2026" / name / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        geotiff(path)
    return f"{NAS}\\2026\\{name.lower()}"


# ---- the places ------------------------------------------------------------------------------------------------

def test_what_is_over_the_network_is_told_by_its_name(monkeypatch, dock):
    monkeypatch.setattr(local_copy_io, "network_place", lambda path: path.startswith(("\\\\", "//", "Z:")))
    mappings = path_mappings_of([{"prefix": "\\\\nas\\images", "label": "画像"}, {"prefix": "/data", "label": "データ"},
                                 {"prefix": "/web", "label": "Web", "url": "https://files.example/web"}], [])
    folders = {"/data": "Z:/data"}
    assert possible_places("/data/a.tif", mappings, folders.get)[-1] == "Z:/data"
    assert possible_places("/web/a.tif", mappings, folders.get) == ["https://files.example/web/a.tif"]
    assert possible_places("/home/a.tif", mappings, folders.get) == ["/home/a.tif"]
    monkeypatch.setattr(image_prefs, "path_folder", folders.get)
    for path, far in (("\\\\nas\\images\\a.tif", True), ("/data/a.tif", True), ("/web/a.tif", True), ("https://x.example/b.tif", True),
                      ("/home/a.tif", False), (None, False)):
        assert open_ahead.far(record(dock, "X", path), mappings) is far, path
    monkeypatch.setattr(open_ahead, "ON", False)
    assert not open_ahead.far(record(dock, "X", "\\\\nas\\images\\a.tif"), mappings)


# ---- the catalog's dock -------------------------------------------------------------------------------------------

def test_an_image_on_a_share_is_opened_in_a_task(dock, made):
    a = next(r for r in dock.records if r.id == "A")
    assert dock.open_records([a]) == [] and rasters() == {}
    assert dock.status.text() == "画像の読み込み（A）中…"
    assert wait_for(lambda: "A" in rasters())
    assert made == [("A.TIF", False)]  # (in the task, once)
    layer = rasters()["A"]
    # As one opened at once: MIKAGE's own layer, of the main thread, its name and what the catalog says of it.
    main = QCoreApplication.instance().thread()
    assert isinstance(layer, ImageLayer) and layer.isValid() and layer.name() == "A"
    assert layer.thread() is main and layer.dataProvider().thread() is main
    assert layer.customProperty("satobs/catalog") == "衛星画像" and layer.customProperty("satobs/sensorAzimuth") == 100
    assert "中…" not in dock.status.text()
    # Open already: chosen at once or after a reading, never twice.
    dock.open_records([a])
    assert wait_for(lambda: "開いている画像" in dock.status.text()) and rasters() == {"A": layer}


def test_an_image_on_this_pc_is_opened_at_once(dock, made, plugin):  # noqa: F811
    here = record(dock, "H", str(plugin[2] / "2026" / "A.TIF"))
    [layer] = dock.open_records([here])
    assert layer.isValid() and made == [("A.TIF", True)]


def test_the_folder_still_to_be_chosen_is_asked_for(dock, monkeypatch, plugin):  # noqa: F811
    image_prefs.clear_path_folders()
    asked = []
    monkeypatch.setattr(dock, "choose_folder", lambda mapping: asked.append(QThread.currentThread() is APP.thread()) or str(plugin[2]))
    dock.open_records([of_a(dock)])
    assert wait_for(lambda: "A" in rasters())
    assert asked == [True] and image_prefs.path_folder(NAS) == str(plugin[2])


def test_the_images_of_a_folder_are_chosen_then_opened_in_a_task(dock, made, monkeypatch, plugin):  # noqa: F811
    d = record(dock, "D", scene(plugin[2], "Scene_D", ("PAN/a_P.tif", "PAN/b_P.tif", "PAN/c_P.tif")))
    asked = []
    monkeypatch.setattr(dock, "choose_images", lambda r, files, more: asked.append((r.id, files, list(made))) or files[:2])
    dock.open_records([d])
    assert wait_for(lambda: len(QgsProject.instance().mapLayers()) == 2)
    assert asked == [("D", ["PAN/a_P.tif", "PAN/b_P.tif", "PAN/c_P.tif"], [])]  # (asked once, before any was opened)
    assert made == [("a_P.tif", False), ("b_P.tif", False)]
    group = QgsProject.instance().layerTreeRoot().findGroup("D")
    assert [node.name() for node in group.findLayers()] == ["PAN/a_P.tif", "PAN/b_P.tif"]
    # None chosen: nothing opens.
    QgsProject.instance().clear()
    monkeypatch.setattr(dock, "choose_images", lambda r, files, more: asked.append("again"))
    dock.open_records([d])
    assert wait_for(lambda: asked[-1] == "again")
    assert not wait_for(lambda: rasters(), 300) and len(asked) == 2


def test_an_image_not_there_says_why(dock):
    dock.open_records([record(dock, "N", NAS + "\\2026\\none.tif")])
    assert wait_for(lambda: "中…" not in dock.status.text())
    assert "2026/none.tif なし" in dock.status.text() and "［E502］" in dock.status.text()
    assert rasters() == {}


def test_a_file_that_is_no_image_says_so(dock, plugin):  # noqa: F811
    (plugin[2] / "2026" / "bad.tif").write_text("not an image")
    dock.open_records([record(dock, "X", NAS + "\\2026\\bad.tif")])
    assert wait_for(lambda: "X" in dock.status.text() and "中…" not in dock.status.text())
    assert rasters() == {}


def test_the_newest_is_kept_with_close_previous(dock, held):
    """「前の画像を閉じる」: a slow image asked for first would open last and close the one asked for after it."""
    assert dock.close_previous.isChecked()
    held.add("A")
    dock.open_records([of_a(dock)])
    dock.open_records([of_a(dock, "A2")])
    assert wait_for(lambda: "A2" in rasters())
    held.clear()
    assert not wait_for(lambda: "A" in rasters(), 500) and list(rasters()) == ["A2"]
    # Without it both open.
    dock.close_previous.setChecked(False)
    held.add("A3")
    dock.open_records([of_a(dock, "A3")])
    dock.open_records([of_a(dock, "A4")])
    assert wait_for(lambda: "A4" in rasters())
    held.clear()
    assert wait_for(lambda: set(rasters()) == {"A2", "A3", "A4"})


def test_the_image_before_closes_once_the_next_is_open(dock, held):
    dock.open_records([of_a(dock)])
    assert wait_for(lambda: "A" in rasters())
    held.add("A2")
    dock.open_records([of_a(dock, "A2")])
    assert not wait_for(lambda: set(rasters()) != {"A"}, 300)  # (still looked at while the next is read)
    held.clear()
    assert wait_for(lambda: list(rasters()) == ["A2"])


def test_asked_for_twice_it_opens_once(dock, made, held):
    held.add("A")
    for _ in range(3):  # (an impatient double click)
        dock.open_records([of_a(dock)])
    held.clear()
    assert wait_for(lambda: "A" in rasters())
    assert not wait_for(lambda: len(QgsProject.instance().mapLayers()) > 1, 300) and made == [("A.TIF", False)]


def test_called_off_nothing_opens(dock, held):
    held.add("A")
    then, missing = [], []
    dock.open_then(dock._shown_catalog, [of_a(dock)], then.append, missing.append)
    [waiting] = dock._openings._waiting
    waiting.task.cancel()
    held.clear()
    assert wait_for(lambda: dock.status.text() == "取消")
    assert rasters() == {} and then == [] and dock._openings._waiting == []
    # Asked for again it opens.
    dock.open_records([of_a(dock)])
    assert wait_for(lambda: "A" in rasters())


def test_what_comes_after_an_opening_gets_its_layers(dock):
    then, missing = [], []
    dock.open_then(dock._shown_catalog, [of_a(dock)], then.append, missing.append)
    assert then == [] and wait_for(lambda: then)
    assert [layer.id() for layer in then[0]] == [rasters()["A"].id()] and missing == []


# ---- the page and 「イベント」 ----------------------------------------------------------------------------------------

def test_from_the_page_it_is_opened_in_the_pages_thread(dock, made, plugin):  # noqa: F811
    p = plugin[0]
    answers = []
    catalog = dock._shown_catalog
    from mikage.qgis_io.open_ahead import Ask

    def asked() -> None:  # (as Feed's commands: in the thread of the page's server, the opening on the main one)
        use = p.feed_web._read_ahead([Ask(catalog, of_a(dock))])
        answers.append(p.feed_web.main.call(use(lambda: p.feed_web.open_images([(catalog, of_a(dock))], {}))))

    thread = threading.Thread(target=asked)
    thread.start()
    assert wait_for(lambda: answers)
    thread.join()
    assert [layer.name() for layer in answers[0]] == ["A"] and made == [("A.TIF", False)]


def test_from_an_event_it_is_opened_in_a_task(made, events_plugin):  # noqa: F811
    p, _iface, _events, _links, folder = events_plugin
    geotiff(folder / "a.tif")
    image_prefs.set_path_folder(NAS, str(folder))
    p.context.config.path_mappings = [*p.context.config.path_mappings, *path_mappings_of([{"prefix": NAS, "label": "画像"}], [])]
    catalog = p.context.config.image_catalogs[0]
    image = record_of({"attributes": {"IMG_ID": "IMG0", "SENSOR": "WV03", "PATH": NAS + "\\a.tif"}}, catalog.fields)
    dock = p.api.events
    dock._open_images([(catalog, [image])])
    assert rasters() == {}
    assert wait_for(lambda: "IMG0" in rasters()) and made == [("a.tif", False)]
