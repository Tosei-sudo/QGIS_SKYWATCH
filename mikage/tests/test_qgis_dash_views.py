"""
ダッシュボードの表示の窓口 in QGIS (ui/dash_views_web.py, tsudo 2026-12-20): the person, the settings,
the sign-in and the roles are the 入力's; what only QGIS has is read on its main thread (LOOKS) and
said when it cannot be.
"""
import threading

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.PyQt.QtWidgets import QApplication  # noqa: E402

from mikage.core.dash_views.common import ViewError  # noqa: E402
from mikage.ui import dash_views_web  # noqa: E402
from mikage.ui.dash_inputs_web import DashInputsWeb  # noqa: E402
from mikage.ui.dash_views_web import DashViewsWeb  # noqa: E402


class Context:
    loading, config = False, object()

    def esri(self):
        return "client"


class Ports:
    def observations(self):
        return None


def web():
    inputs = DashInputsWeb(None, Context(), Ports(), lambda feature: feature != "撮像計画ファイル出力")
    return inputs, DashViewsWeb(inputs)


def test_the_person_and_the_settings_are_the_inputs(monkeypatch):
    monkeypatch.setattr("mikage.core.edit_stamp.user_name", lambda *a: "tester")
    _inputs, views = web()
    assert views.ready() is None and views.client() == "client" and views.user() == "tester" and views.names() == ["tester"]
    assert views.allows("観測記録") and not views.allows("撮像計画ファイル出力")
    status, value = views.views.handle("GET", "/state", {}, None)
    assert status == 200 and value["problem"] == ""


def test_what_qgis_has_is_read_on_its_main_thread(monkeypatch):
    _inputs, views = web()
    seen = []

    def look(env, value):
        seen.append(threading.current_thread() is threading.main_thread())
        return {"image": "IMG-1", **value}

    monkeypatch.setitem(dash_views_web.LOOKS, "open", look)
    box = {}

    def asked():
        try:
            box["value"] = views.qgis("open", {"what": 1})
        except Exception as error:  # noqa: BLE001
            box["error"] = error

    t = threading.Thread(target=asked)
    t.start()
    while t.is_alive():
        QApplication.processEvents()
        t.join(0.01)
    assert box == {"value": {"image": "IMG-1", "what": 1}} and seen == [True]
    with pytest.raises(ViewError, match="不明"):
        views.qgis("nothing", {})


def test_once_the_plugin_unloaded_nothing_is_asked_of_qgis(monkeypatch):
    inputs, views = web()
    monkeypatch.setitem(dash_views_web.LOOKS, "open", lambda env, value: 1)
    inputs.close_down()
    with pytest.raises(ViewError, match="終了中"):
        views.qgis("open", {})


class Image:
    id, name, time, satellite, level = "IMG-1", "画像 1", 1765000000000, "OPT-1", "秘密"


class Record:
    def __init__(self, rid):
        self.id, self.image_id, self.level = rid, "IMG-1", {"R2": "極秘"}.get(rid, "")


class Book:
    current = Image()


class ObsDock:
    book = Book()

    def selected_records(self):
        return [Record("R1"), Record("R2")]


class Iface:
    def __init__(self, canvas):
        self.canvas = canvas

    def mapCanvas(self):  # noqa: N802 (QGIS's name)
        return self.canvas


def test_mikage_to_follow_reads_the_image_the_records_and_the_view():
    """MIKAGE と連動 (core/dash_views/follow.py): the LOOK `follow` on QGIS's main thread."""
    from qgis.core import QgsCoordinateReferenceSystem, QgsRectangle
    from qgis.gui import QgsMapCanvas

    canvas = QgsMapCanvas()
    canvas.resize(400, 400)
    canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    canvas.setExtent(QgsRectangle(139.7, 35.6, 139.8, 35.7))

    class WithDock(Ports):
        def observations(self):
            return ObsDock()

    inputs = DashInputsWeb(Iface(canvas), Context(), WithDock(), lambda feature: True)
    views = DashViewsWeb(inputs)
    seen = dash_views_web.LOOKS["follow"](views, {})
    assert seen["image"] == {"id": "IMG-1", "name": "画像 1", "time": 1765000000000, "satellite": "OPT-1", "level": "秘密"}
    assert seen["records"] == [{"id": "R1", "image": "IMG-1", "level": ""}, {"id": "R2", "image": "IMG-1", "level": "極秘"}]
    west, south, east, north = seen["extent"]
    assert west < 139.701 and east > 139.799 and south < 35.601 and north > 35.699 and east - west < 1
    # No dock (観測記録 not in the roles): no image, no records, the view still
    plain = DashViewsWeb(DashInputsWeb(Iface(canvas), Context(), Ports(), lambda feature: True))
    seen = dash_views_web.LOOKS["follow"](plain, {})
    assert seen["image"] is None and seen["records"] == [] and seen["extent"]
