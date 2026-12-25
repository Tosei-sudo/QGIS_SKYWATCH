"""
登録見込み in QGIS (tsudo, 2026-12-25: 「どの衛星が、どの地上局を使えて、どの処理をされて登録まで行くのかをシミュレーションできれば
おけ」): the plan's list, its CSV file and its layer, from the ground stations' tables of a fake Esri service.
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()
import json, sys, traceback  # noqa: E401
sys.excepthook = lambda *a: traceback.print_exception(*a)

from qgis.core import QgsProject, QgsSettings  # noqa: E402

from mikage.core.esri import EsriClient  # noqa: E402
from mikage.features.plan import Plan  # noqa: E402
from mikage.qgis_io import settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.tests.test_plan import EPOCH, LINE1, LINE2  # noqa: E402
from mikage.tests.test_qgis_imaging_plan import SAR1, SAR2, plan, points_layer, start_at  # noqa: E402

BASE = "https://example.com/arcgis/rest/services/Sats/FeatureServer"
S, D, I = "esriFieldTypeString", "esriFieldTypeDouble", "esriFieldTypeInteger"


def tables(fake: FakeEsri) -> dict:
    """The satellites (one without a TLE) and the three tables, with their rows."""
    sats = fake.add_layer(f"{BASE}/0", FakeLayer({n: S for n in ("SAT_ID", "NAME", "TLE", "KIND", "SYSTEM")} | {"MAX": D, "SWATH": D}, geometry=None))
    sats.add({"SAT_ID": "SAT-000001", "NAME": "OPT-1", "TLE": f"{LINE1}\n{LINE2}", "KIND": "光学", "SYSTEM": "SYS-A", "MAX": 30, "SWATH": 40})
    sats.add({"SAT_ID": "SAT-000002", "NAME": "SAR-1", "TLE": f"{SAR1}\n{SAR2}", "KIND": "SAR", "SYSTEM": "SYS-B", "MAX": 45, "SWATH": 50})
    sats.add({"SAT_ID": "SAT-000003", "NAME": "委託-1", "KIND": "SAR", "SYSTEM": "SYS-A"})
    stations = fake.add_layer(f"{BASE}/65", FakeLayer({"STATION_ID": S, "STATION_NAME": S, "OPERATOR_NAME": S, "MIN_ELEVATION": D, "NOTE": S}))
    stations.add({"STATION_ID": "GS-000001", "STATION_NAME": "勝浦局"}, {"x": 140.3, "y": 35.15})
    stations.add({"STATION_ID": "GS-000002", "STATION_NAME": "北海道局"}, {"x": 143.2, "y": 42.6})
    links = fake.add_layer(f"{BASE}/66", FakeLayer({n: S for n in ("LINK_ID", "STATION_ID", "SAT_ID", "SYSTEM_NAME", "NOTE")}
                                                   | {n: D for n in ("RECEIVE_MIN", "WAIT_MIN", "WAIT_LONG_MIN")}, geometry=None))
    links.add({"LINK_ID": "a", "STATION_ID": "GS-000001", "SYSTEM_NAME": "SYS-A", "RECEIVE_MIN": 3})
    links.add({"LINK_ID": "b", "STATION_ID": "GS-000002", "SYSTEM_NAME": "SYS-A", "RECEIVE_MIN": 3})
    links.add({"LINK_ID": "c", "STATION_ID": "GS-000002", "SAT_ID": "SAT-000003", "RECEIVE_MIN": 10, "WAIT_MIN": 60, "WAIT_LONG_MIN": 120})
    steps = fake.add_layer(f"{BASE}/67", FakeLayer(
        {n: S for n in ("STEP_ID", "STEP_NAME", "SAT_ID", "SYSTEM_NAME", "STATION_ID", "SENSOR_TYPE", "TIME_FROM", "TIME_TO", "SOURCE", "NOTE")}
        | {"STEP_ORDER": I, "TYPICAL_MIN": D, "LONG_MIN": D, "WEEKDAYS_ONLY": I}, geometry=None))
    steps.add({"STEP_ID": "STEP-000001", "STEP_NAME": "画像化処理", "STEP_ORDER": 1, "TYPICAL_MIN": 20, "LONG_MIN": 45})
    steps.add({"STEP_ID": "STEP-000002", "STEP_NAME": "検疫", "STEP_ORDER": 2, "TYPICAL_MIN": 40, "LONG_MIN": 90, "TIME_FROM": "08:00", "TIME_TO": "20:00"})
    return {"sats": sats, "stations": stations, "links": links, "steps": steps}


@pytest.fixture
def plugin(tmp_path, monkeypatch, request):
    QgsSettings().remove("mikage")
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "satelliteCatalogs": [{"label": "テスト衛星", "url": f"{BASE}/0", "fields": {
            "satId": "SAT_ID", "name": "NAME", "tle": "TLE", "kind": "KIND", "system": "SYSTEM", "maxOffNadir": "MAX", "swath": "SWATH"}}],
        "groundStations": {"url": f"{BASE}/65", "links": f"{BASE}/66", "steps": f"{BASE}/67"},
        "requestExports": [{"system": "SYS-A", "label": "システム A", "format": "csv", "columns": [{"key": "ID", "source": "id"}]},
                           {"system": "SYS-B", "label": "システム B", "format": "csv", "columns": [{"key": "ID", "source": "id"}]}],
    }, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(config))
    fake = FakeEsri()
    layers = tables(fake)
    p = small_plugin(FakeIface(), Plan, request=request)
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    p.initGui()
    for dock in p.docks.values():
        dock.hide()
    assert p.api.problems == [], p.api.problems
    yield p, fake, layers, tmp_path
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def planned(p):
    """The plan dock with a week over Tokyo calculated."""
    points_layer([("東京", 139.7, 35.68)])
    dock = p.api.imaging_plan
    dock.show()
    assert wait_for(lambda: dock.loading_task is None)
    start_at(dock, EPOCH, 7)
    plan(dock)
    return dock


def test_the_list_tells_when_each_picture_is_registered(plugin):
    p, _fake, _layers, tmp_path = plugin
    dock = planned(p)
    column = next(c for c in dock.columns() if c.key == "registered")
    assert column.label == "登録見込み"
    sats = dock.plan["sats"]
    mine = [op for op in dock.shown if sats[op.satellite].name == "OPT-1"]
    others = [op for op in dock.shown if sats[op.satellite].name == "SAR-1"]
    assert mine and others and any(op.delivery for op in mine)
    op = next(op for op in mine if op.delivery)
    title = column.title(op)
    assert "受信: " in title and "画像化処理: " in title and "登録: " in title and "長めの場合の登録: " in title
    assert column.text(others[0]) == "—" and "下ろせる地上局なし" in column.title(others[0])
    dock.save_csv(str(tmp_path / "plan.csv"))
    head = (tmp_path / "plan.csv").read_text(encoding="utf-8-sig").splitlines()[0]
    assert "登録見込み（ローカル）,登録見込み・長め（ローカル）" in head
    layer = dock.add_layer()
    assert {"registered", "registered_long", "station"} <= {f.name() for f in layer.fields()}


def test_unreadable_tables_are_said_and_the_passes_stay(plugin, monkeypatch):
    p, fake, layers, _tmp = plugin
    del layers["steps"].types["TYPICAL_MIN"]
    dock = planned(p)
    assert dock.shown and all(c.key != "registered" for c in dock.columns())
    assert "地上局の表は読み込み不可" in dock.status.text() and "TYPICAL_MIN" in dock.status.text()
