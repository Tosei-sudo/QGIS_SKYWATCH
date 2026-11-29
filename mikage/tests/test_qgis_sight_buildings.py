"""
The 「見通し」 dock with the settings file's `sight` (tsudo, 2026-11-29): the
targets and openings saved in their tables, the buildings around the point
(footprints and an LOD3 with a door) making the window, the 3D hole and an
opening drawn on the map, and the targets kept on this PC without a table.
"""
import json

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsSettings  # noqa: E402
from qgis.PyQt.QtCore import QDateTime  # noqa: E402

from mikage.core.esri import EsriClient  # noqa: E402
from mikage.core.plan.sight_data import (  # noqa: E402
    DEFAULT_AREA_LINK_FIELDS, DEFAULT_BUILDING3D_FIELDS, DEFAULT_FOOTPRINT_FIELDS, DEFAULT_OPENING_FIELDS, DEFAULT_TARGET_FIELDS,
)
from mikage.core.request.store import DEFAULT_HISTORY_FIELDS, DEFAULT_REQUEST_FIELDS  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.features.plan import Plan  # noqa: E402
from mikage.features.requests import Requests  # noqa: E402
from mikage.qgis_io import settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.tests.test_plan import EPOCH  # noqa: E402
from mikage.ui import sight_dock  # noqa: E402
from mikage.ui.sight_dock import OVERLAP_COLUMN  # noqa: E402

S, D, T, I = "esriFieldTypeString", "esriFieldTypeDouble", "esriFieldTypeDate", "esriFieldTypeInteger"
REST = "https://example.com/arcgis/rest/services/Sight/FeatureServer"
LEDGER = "https://example.com/arcgis/rest/services/Req/FeatureServer/0"
HISTORY = "https://example.com/arcgis/rest/services/Req/FeatureServer/1"


def _layers(fake):
    types = {n: S for n in DEFAULT_OPENING_FIELDS.values()}
    types.update(FACING_AZIMUTH=D, BOTTOM_HEIGHT_M=D, TOP_HEIGHT_M=D, STATE_DATE=T)
    fake.add_layer(f"{REST}/0", FakeLayer(types, "esriGeometryPolyline"))
    types = {n: S for n in DEFAULT_TARGET_FIELDS.values()}
    types.update(TARGET_HEIGHT_M=D, BLOCK_DISTANCE_M=D, BLOCK_HEIGHT_M=D)
    fake.add_layer(f"{REST}/1", FakeLayer(types, "esriGeometryPoint"))
    types = {n: S for n in DEFAULT_FOOTPRINT_FIELDS.values()}
    types.update(HEIGHT_M=D, EAVE_HEIGHT_M=D, BASE_ELEVATION=D, SOURCE_DATE=T)
    fake.add_layer(f"{REST}/2", FakeLayer(types, "esriGeometryPolygon"))
    types = {n: S for n in DEFAULT_BUILDING3D_FIELDS.values()}
    types.update(LOD=I, BASE_ELEVATION=D, SOURCE_DATE=T)
    fake.add_layer(f"{REST}/3", FakeLayer(types, "esriGeometryMultiPatch"))
    fake.add_layer(f"{REST}/4", FakeLayer({n: S for n in DEFAULT_AREA_LINK_FIELDS.values()}, "esriGeometryNone"))
    rows = sample.sight_features(int(EPOCH))
    for i, key in enumerate(("openings", "targets", "footprints", "buildings3d", "areaLinks")):
        for f in rows[key]:
            fake.layers[f"{REST}/{i}"].add(f["attributes"], f.get("geometry"))


def _plugin(tmp_path, monkeypatch, sight: bool):
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    settings._set("local_gpkg", str(tmp_path / "local.gpkg"))
    monkeypatch.setenv("USERNAME", "tsudo")
    fake = FakeEsri()
    types = {n: S for n in DEFAULT_REQUEST_FIELDS.values()}
    types.update({n: "esriFieldTypeDate" for n in ("START_AT", "END_AT", "CREATED_AT", "UPDATED_AT")})
    types.update({n: D for n in ("PRIORITY", "BOOST", "OFF_NADIR_MIN", "OFF_NADIR_MAX", "INCIDENCE_MIN", "INCIDENCE_MAX",
                                 "RESOLUTION_MAX", "CLOUD_NO_GO")})
    types[DEFAULT_REQUEST_FIELDS["areaFollow"]] = "esriFieldTypeSmallInteger"
    fake.add_layer(LEDGER, FakeLayer(types, "esriGeometryPolygon"))
    htypes = {n: S for n in DEFAULT_HISTORY_FIELDS.values()}
    htypes.update(RUN_DATE=T, TARGET_DATE=T, PLANNED_AT=T)
    fake.add_layer(HISTORY, FakeLayer(htypes, "esriGeometryNone"))
    config = {"cloudForecast": False, "requestStores": [{"label": "撮像依頼", "url": LEDGER, "history": HISTORY}]}
    if sight:
        _layers(fake)
        config["sight"] = {"openings": f"{REST}/0", "targets": f"{REST}/1", "footprints": f"{REST}/2", "buildings3d": f"{REST}/3",
                           "areaLinks": f"{REST}/4"}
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
    return p, fake


@pytest.fixture
def with_sight(tmp_path, monkeypatch):
    p, fake = _plugin(tmp_path, monkeypatch, True)
    yield p, fake
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


@pytest.fixture
def without_sight(tmp_path, monkeypatch):
    p, fake = _plugin(tmp_path, monkeypatch, False)
    yield p, fake
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def settled(dock, ms=20000):
    assert wait_for(lambda: dock.read_task is None and dock.window_task is None and dock.write_task is None
                    and not dock._read_timer.isActive() and not dock._window_timer.isActive(), ms), dock.status.text()


def test_a_target_its_opening_and_the_buildings_make_the_window(with_sight):
    p, fake = with_sight
    dock = p.api.sight
    dock.show()
    assert wait_for(lambda: dock.target_combo.count() == 2), dock.status.text()
    assert dock.target_combo.itemText(1) == "倉庫の軒下の奥（サンプル）"
    dock.target_combo.activated.emit(1)
    settled(dock)
    target = dock.target
    assert dock.name.text() == target.name and dock.lon_lat() == pytest.approx((target.lon, target.lat))
    assert dock.point_height.value() == 1.5
    # The buildings around it (a building linked to two named areas), its opening chosen, the window made from them.
    label = dock.buildings_label.text()
    assert label.startswith("3D で 1 棟・平面形と高さで 2 棟（半径 300 m）") and "。点のある建物: 倉庫（サンプル）（NA-000102・所属、NA-000101・所属）。" in label
    assert "3D の穴 1 個" in label and "保存した口 1 個" in label
    assert dock.opening_combo.currentText().startswith("倉庫の東の軒下（軒下・幅 12.0 m")
    assert dock._sky() and not dock.blocked.isEnabled() and not dock.wide.isEnabled() and not dock.deep.isEnabled()
    assert dock.window_label.text() == "窓: 方位 40〜140°・入射角 32〜55°（建物 3D で 1 棟・平面形と高さで 2 棟 から）"
    assert "奥へ 5.0 m" in dock.offset_text.text()
    # The buildings and the opening's line on the map.
    assert len(dock.overlay.items) >= 3
    # Without the buildings: the values typed in (the opening's box).
    dock.use_buildings.setChecked(False)
    assert dock.window_label.text().startswith("窓: 方位") and "建物" not in dock.window_label.text()
    dock.use_buildings.setChecked(True)
    settled(dock)
    # The passes through it, and a request whose note starts with the target's id.
    dock.start.setDate(QDateTime.fromMSecsSinceEpoch(int(EPOCH)).date())
    dock.days.setValue(7)
    assert wait_for(lambda: len(dock.tree.items()) >= 2)
    dock.run()
    assert wait_for(lambda: dock.task is None and dock.result is not None, 60000), dock.status.text()
    assert dock.result["target_id"] == target.id and not dock.result["closed"]
    assert dock.table.isColumnHidden(OVERLAP_COLUMN) == (not any(s.overlap is not None for s in dock.shown))
    if dock.shown:
        form = dock.request()
        assert form is not None and form.note.toPlainText().startswith(f"見通しの対象: {target.id}\n見通し（倉庫の軒下の奥（サンプル））")
        assert "建物（3D で 1 棟・平面形と高さで 2 棟）から作った窓" in form.note.toPlainText()
        form.close()


def test_the_3d_hole_and_an_opening_drawn_are_saved(with_sight, monkeypatch):
    p, fake = with_sight
    dock = p.api.sight
    dock.show()
    # Inside the hangar, 5 m behind its door.
    dock.set_point(*sample._sight_at(0, -45))
    settled(dock)
    texts = [dock.opening_combo.itemText(i) for i in range(dock.opening_combo.count())]
    hole = next(i for i, t in enumerate(texts) if t.startswith("3D の穴: BLD-0003 北の壁"))
    assert texts[:2] == ["手入力（下の値）", "口なし（建物のあいだの屋外の点）"]
    dock.opening_combo.activated.emit(hole)
    settled(dock)
    assert dock.opening is not None and dock.opening.kind == "扉" and dock.facing.value() == 0
    assert dock.window_label.text().startswith("窓: 方位 316〜44°")
    openings = fake.layers[f"{REST}/0"]
    before = len(openings.rows)
    dock.save_opening()
    settled(dock)
    assert len(openings.rows) == before + 1 and openings.rows[-1]["attributes"]["OPENING_KIND"] == "扉"
    assert dock.opening.oid is not None and dock.opening_combo.currentText().startswith("BLD-0003 北の壁の扉")
    # Seen closed: told, and kept with the opening when saved.
    dock.state.setCurrentText("閉")
    dock.state.activated.emit(dock.state.currentIndex())
    assert dock.closed_label.isVisibleTo(dock) and "閉じていれば中は見えない" in dock.closed_label.text()
    dock.save_opening()
    settled(dock)
    assert openings.rows[-1]["attributes"]["OPEN_STATE"] == "閉" and openings.rows[-1]["attributes"]["STATE_DATE"]
    # Drawn on the map along the warehouse's west wall (put on it) and out to the west.
    dock.draw_button.setChecked(True)
    for x, y in ((-20.8, -3.0), (-20.6, 3.0), (-30.0, 0.0)):
        dock.add_click(*sample._sight_at(x, y))
    settled(dock)
    drawn = dock.opening
    assert drawn.oid is None and drawn.building == "BLD-0001" and round(drawn.facing) == 270 and drawn.width == pytest.approx(6, abs=0.05)
    assert "口を描いた" in dock.status.text() and not dock.draw_button.isChecked()
    assert dock.opening_combo.currentText().startswith("口（未保存）")
    dock.save_opening()
    settled(dock)
    assert len(openings.rows) == before + 2
    # Deleted (asked first, the targets through it named).
    monkeypatch.setattr(sight_dock, "ask_no", lambda *_a, **_k: True)
    dock.delete_opening()
    settled(dock)
    assert len(openings.rows) == before + 1 and dock.opening is None and "削除した" in dock.status.text()


def test_targets_are_kept_on_this_pc_without_the_table(without_sight):
    p, fake = without_sight
    dock = p.api.sight
    dock.show()
    assert "sight の建物・口の表がない" in dock.buildings_label.text()
    assert not dock.reread.isEnabled() and not dock.use_buildings.isEnabled()
    dock.name.setText("手元の点")
    dock.set_point(139.5, 35.5)
    dock.save_target()
    assert dock.target is not None and dock.target.local and "この PC に保存" in dock.status.text()
    # Read back when the list is read again (another session).
    dock.targets = []
    dock.load_targets()
    assert [t.name for t in dock.targets] == ["手元の点"] and dock.target_combo.count() == 2
    monkeypatch_ask = sight_dock.ask_no
    try:
        sight_dock.ask_no = lambda *_a, **_k: True
        dock.target_combo.setCurrentIndex(1)
        dock.target_combo.activated.emit(1)
        dock.delete_target()
    finally:
        sight_dock.ask_no = monkeypatch_ask
    assert dock.targets == [] and dock.target_combo.count() == 1
