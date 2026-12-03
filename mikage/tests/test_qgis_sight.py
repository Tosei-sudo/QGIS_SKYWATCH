"""
The 「見通し」 dock in QGIS (tsudo, 2026-11-29): an opening and a point typed in
or from an example, the window on the sky chart, the passes of the sample
satellites through it, and 「臨時依頼を作成」 into the 「撮像依頼」 form with the
conditions that bring them (orbit direction, look side, incidence) and a note.
"""
import json
from dataclasses import replace

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsSettings  # noqa: E402
from qgis.PyQt.QtCore import QDate, QDateTime, QItemSelectionModel  # noqa: E402

from mikage.core.esri import EsriClient  # noqa: E402
from mikage.core.plan.api import SIGHT_TEMPLATES, SightBox, elevation_range, squint_text, swung  # noqa: E402
from mikage.core.request.store import DEFAULT_HISTORY_FIELDS, DEFAULT_REQUEST_FIELDS  # noqa: E402
from mikage.features.plan import Plan  # noqa: E402
from mikage.features.requests import Requests  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, map_crs, wait_for  # noqa: E402
from mikage.tests.test_plan import EPOCH  # noqa: E402
from mikage.ui import sight_dock  # noqa: E402
from mikage.ui.sight_dock import COLUMNS, SQUINT_COLUMN  # noqa: E402

LEDGER = "https://example.com/arcgis/rest/services/Req/FeatureServer/0"
HISTORY = "https://example.com/arcgis/rest/services/Req/FeatureServer/1"
S = "esriFieldTypeString"
#: Where the sample satellites pass in the week after their epoch (35°N).
PLACE = (139.0, 35.0)


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    monkeypatch.setenv("USERNAME", "tsudo")
    fake = FakeEsri()
    types = {n: S for n in DEFAULT_REQUEST_FIELDS.values()}
    types.update({n: "esriFieldTypeDate" for n in ("START_AT", "END_AT", "CREATED_AT", "UPDATED_AT")})
    types.update({n: "esriFieldTypeDouble" for n in ("PRIORITY", "BOOST", "OFF_NADIR_MIN", "OFF_NADIR_MAX", "INCIDENCE_MIN",
                                                     "INCIDENCE_MAX", "RESOLUTION_MAX", "CLOUD_NO_GO")})
    types[DEFAULT_REQUEST_FIELDS["areaFollow"]] = "esriFieldTypeSmallInteger"
    fake.add_layer(LEDGER, FakeLayer(types, "esriGeometryPolygon"))
    htypes = {n: S for n in DEFAULT_HISTORY_FIELDS.values()}
    htypes.update(RUN_DATE="esriFieldTypeDate", TARGET_DATE="esriFieldTypeDate", PLANNED_AT="esriFieldTypeDate")
    fake.add_layer(HISTORY, FakeLayer(htypes, "esriGeometryNone"))
    # No satellite catalog: the imaging plan's samples (an optical and a SAR satellite).
    config = {"cloudForecast": False, "requestStores": [{"label": "撮像依頼", "url": LEDGER, "history": HISTORY}]}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    iface = FakeIface()
    p = small_plugin(iface, Plan, Requests)
    p.initGui()
    for dock in p.docks.values():
        dock.hide()
    assert p.api.problems == [], p.api.problems
    yield p, iface
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def searched(dock, ms=60000):
    dock.run()
    assert wait_for(lambda: dock.task is None, ms), dock.status.text()


def start_at(dock, ms):
    dock.start.setDate(QDateTime.fromMSecsSinceEpoch(int(ms)).date())


def test_the_window_and_the_passes_through_it(plugin):
    p, iface = plugin
    dock = p.api.sight
    dock.show()
    assert wait_for(lambda: len(dock.tree.items()) >= 2), dock.status.text()
    # An example: the eaves and the gap to the next building (facing east).
    dock.template.activated.emit(dock.template.findText("軒下とすき間（SAR）"))
    assert dock.box() == SIGHT_TEMPLATES[1][1] and dock.template.currentIndex() == 0
    assert dock.window_label.text() == "窓: 方位 12〜168°・入射角 31〜79°"
    assert dock.facing_text.text() == "東向き" and dock.chart.rows and len(dock.overlay.items) == 3
    # A point behind the opening's top: no window, nothing searched.
    dock.set_box(SightBox(90, 4, 0, 2, 3, 5))
    assert dock.window_label.text().startswith("窓なし") and dock.chart.rows == []
    dock.run()
    assert dock.task is None and "窓がない" in dock.status.text()
    # A wide opening facing east with the point in it: the eastern half of the sky.
    dock.name.setText("東の口")
    dock.set_point(*PLACE)
    dock.set_box(SightBox(90, 10, 0, 10, 0, 1))
    start_at(dock, EPOCH)
    dock.days.setValue(7)
    searched(dock)
    every = dock.result["passes"]
    assert every and dock.shown
    assert all(p.inside == (0 < (p.op.azimuth - 90 + 540) % 360 - 180 + 90 < 180) for p in every)
    assert dock.model.rowCount() == len(dock.shown) < len(every)
    assert f"撮像機会 {len(every)} 回のうち、窓に入るのは {len(dock.shown)} 回" in dock.status.text()
    assert len(dock.chart.dots) == len(every)
    # The optical passes tell their sunlight; SAR's do not. The samples look across the track only: no 前後の傾き.
    for row, sight in enumerate(dock.shown):
        assert dock.model.item(row, COLUMNS.index("日差し")).text() == (sight.sun or "—")
    assert dock.table.isColumnHidden(SQUINT_COLUMN) and not any(swung(s.op) for s in every)
    # Changing the box drops the passes found for the old one.
    dock.set_box(SightBox(91, 10, 0, 10, 0, 1))
    assert dock.result is None and dock.model.rowCount() == 0 and "探し直す" in dock.status.text()
    dock.hide()
    assert dock.overlay.items == []


def test_a_request_from_the_passes(plugin):
    p, iface = plugin
    dock = p.api.sight
    dock.show()
    assert wait_for(lambda: len(dock.tree.items()) >= 2), dock.status.text()
    dock.name.setText("東の口")
    dock.set_point(*PLACE)
    box = SightBox(90, 10, 0, 10, 0, 1)
    dock.set_box(box)
    start_at(dock, EPOCH)
    dock.days.setValue(7)
    searched(dock)
    assert dock.request_button.isEnabled()
    # The first pass chosen: its direction and side, the window's incidence along its line of sight.
    dock.table.selectionModel().select(dock.model.index(0, 0), QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
    chosen = dock.chosen()
    assert len(chosen) == 1 and dock.chart.dots
    sight = chosen[0]
    form = dock.request()
    assert form is not None and form.isVisible()
    assert form.orbit.currentText() == ("昇交" if sight.op.ascending else "降交")
    assert form.look.currentText() == ("右" if sight.op.side == "right" else "左")
    low, high = elevation_range(box, sight.op.azimuth)
    assert form.inc_min.value() <= sight.op.incidence <= form.inc_max.value()
    assert form.inc_max.value() <= 90 - low + 1
    note = form.note.toPlainText()
    assert note.startswith("見通し（東の口）: 東向き（90°）の開口部") and "\n見通しから: " in note
    assert form.name.text() == "東の口"
    assert "臨時依頼のフォームを開いた" in dock.status.text()
    form.close()


def test_passes_looking_forward_or_back(plugin, monkeypatch):
    p, iface = plugin
    # The samples as satellites that can look forward or back up to 30° (MAX_SQUINT).
    real = sight_dock.attach
    monkeypatch.setattr(sight_dock, "attach", lambda *a: [replace(s, maxSquint=30) for s in real(*a)])
    dock = p.api.sight
    dock.show()
    assert wait_for(lambda: len(dock.tree.items()) >= 2), dock.status.text()
    dock.name.setText("南の口")
    dock.set_point(*PLACE)
    # A narrow opening facing south-south-east: one pass comes through it only looking forward.
    dock.set_box(SightBox(165, 6, 0, 30, 1, 0))
    start_at(dock, EPOCH)
    dock.days.setValue(7)
    searched(dock)
    turned = [s for s in dock.shown if swung(s.op)]
    straight = [s for s in dock.shown if not swung(s.op)]
    assert len(turned) == 1 and straight, [(s.op.squint, s.op.shift) for s in dock.shown]
    assert "うち 1 回は前後に振って窓に入れる" in dock.status.text()
    assert not dock.table.isColumnHidden(SQUINT_COLUMN)
    row = dock.shown.index(turned[0])
    item = dock.model.item(row, SQUINT_COLUMN)
    assert item.text() == squint_text(turned[0].op, turned[0].sat) and item.text().startswith(("前", "後"))
    assert "振って撮像" in item.toolTip()
    # Both kinds chosen (none chosen: all of them): asked, then one request after the other.
    asked = []
    monkeypatch.setattr(sight_dock, "ask_no", lambda _parent, _title, text, yes="": asked.append(text) or True)
    first = dock.request()
    assert len(asked) == 1 and "2 件に分けて" in asked[0]
    assert first is not None and first.isVisible()
    r = first.value()
    assert r.time_of_day != "時刻" and r.incidence_min is not None and "閉じると前後に振る" in dock.status.text()
    first.close()
    requests = p.api.requests
    assert wait_for(lambda: requests.form is not None and requests.form is not first and requests.form.isVisible())
    second = requests.form.value()
    assert (second.time_of_day, second.incidence_min, second.incidence_max) == ("時刻", None, None)
    assert second.time_from and second.time_to and squint_text(turned[0].op, turned[0].sat) in second.note
    assert "前後に振る撮像機会 1 回" in dock.status.text()
    requests.form.close()
    # Asked and not wanted: no form.
    monkeypatch.setattr(sight_dock, "ask_no", lambda *_a, **_k: False)
    assert dock.request() is None


def test_the_point_follows_the_maps_crs(plugin):
    from qgis.gui import QgsVertexMarker

    p, iface = plugin
    dock = p.api.sight
    dock.show()
    dock.set_point(*PLACE)
    dock._draw_map()

    def point():
        [marker] = [m for m in dock.overlay.items if isinstance(m, QgsVertexMarker)]
        return marker.center()

    assert point().x() == pytest.approx(139.0)
    # The map in UTM 54N: drawn again there; a point the map cannot show (90° from its meridian at the equator): no marker.
    with map_crs(iface, "EPSG:32654"):
        assert 300000 < point().x() < 400000 and 3.8e6 < point().y() < 3.9e6
        dock.set_point(51.0, 0.0)
        dock._draw_map()
        assert not [m for m in dock.overlay.items if isinstance(m, QgsVertexMarker)]
    dock.hide()
