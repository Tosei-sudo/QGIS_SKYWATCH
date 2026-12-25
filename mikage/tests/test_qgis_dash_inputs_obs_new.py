"""
ダッシュボードの入力部品「観測記録の作成」 in QGIS (ui/dash_inputs_web.py; tsudo 2026-12-25): a record made from the page on an
image not open goes through 観測記録's dock (its book and queue) and leaves the image recorded on there as it is; a scene of a
結合画像 is recorded on as the whole of it; opened later, the image has the record.
"""
import time
from types import SimpleNamespace

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject  # noqa: E402

from mikage.core.image_joins import ImageJoin  # noqa: E402
from mikage.qgis_io.image_joins_io import LocalJoins, keeper_of  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_catalog import DAY, plugin  # noqa: E402,F401
from mikage.tests.test_qgis_image_joins import scenes  # noqa: E402
from mikage.ui.dash_inputs_web import DashInputsWeb  # noqa: E402
from mikage.ui.dash_views_web import DashViewsWeb  # noqa: E402


def call(web, path, body):
    status, value = web.inputs.handle("POST", f"/obs_new/{path}", {}, body)
    assert status == 200, value
    return value


def test_a_record_from_the_page_through_the_dock(plugin, monkeypatch, tmp_path):  # noqa: F811
    p, iface, folder, _fake, layer = plugin
    catalog, dock = p.api.image_catalog, p.api.observation_dock
    monkeypatch.setattr(catalog, "choose_folder", lambda mapping: str(folder))
    scenes(layer, folder, time.time() * 1000 - 5 * DAY)
    keeper = keeper_of(p.context)
    keeper.local = LocalJoins(str(tmp_path / "image_joins.json"))
    keeper.local.save(ImageJoin("T-1", ("T-1", "T-2", "T-3")))
    web = DashInputsWeb(iface, p.context, SimpleNamespace(observations=lambda: dock), lambda _f: True)
    DashViewsWeb(web)
    try:
        assert web.views() is not None and web.finishing()[0] is None
        first = dock.book.current
        kind = web.inputs.state()["parts"]["obs_new"]["kinds"][0]

        # An image of its own
        got = call(web, "around", {"image": {"id": "A"}})
        assert got["image"]["id"] == "A" and not got["image"]["qgis"] and got["records"] == [] and got["work"]["on"] is False
        saved = call(web, "save", {"image": {"id": "A"}, "recordId": got["recordId"], "lon": 139.7, "lat": 35.6, "values": {"kind": kind},
                                   "pixel": {"file": "A.TIF", "x": 3, "y": 4}})
        o = dock.book.record(got["recordId"])
        assert saved["ok"] and (o.image_id, o.image_file, o.pixel_x, o.pixel_y, o.satellite) == ("A", "A.TIF", 3, 4, "S1")
        assert dock.book.current is first and dock.pending is None and dock.book.drafts() == []

        # A scene of a 結合画像: the joined image's, its file named with the scene as QGIS names it
        got = call(web, "around", {"image": {"id": "T-2"}})
        assert got["image"]["id"] == "T-1" and got["image"]["scenes"] == 3 and [c["objectId"] for c in got["carried"]] == [o.object_id]
        saved = call(web, "save", {"image": {"id": "T-2"}, "recordId": got["recordId"], "lon": 139.75, "lat": 35.6, "values": {"kind": kind},
                                   "pixel": {"file": "T2.TIF", "x": 1, "y": 2}})
        joined = dock.book.record(got["recordId"])
        assert (joined.image_id, joined.image_file) == ("T-1", "T-2/T2.TIF")

        # Opened in QGIS after: the record is there, and the page records on the image as it is open
        catalog.open_from_catalogs("A")
        assert wait_for(lambda: any(i.id == "A" and i.file for i in dock.book.images))
        assert o.id in {r.id for r in dock.book.records if r.image_id == "A"}
        assert call(web, "around", {"image": {"id": "A"}, "again": False})["image"]["qgis"]
    finally:
        web.close_down()
        QgsProject.instance().removeAllMapLayers()
