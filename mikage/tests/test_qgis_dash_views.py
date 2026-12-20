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
