"""
登録見込み in QGIS (tsudo, 2026-12-25: 「どの衛星が、どの地上局を使えて、どの処理をされて登録まで行くのかをシミュレーションできれば
おけ」): the plan's list, its CSV file and its layer, from the ground stations' tables of a fake Esri service.
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()
import json, sys, threading, traceback  # noqa: E401
sys.excepthook = lambda *a: traceback.print_exception(*a)

from qgis.core import Qgis, QgsApplication, QgsProject, QgsSettings  # noqa: E402
from qgis.PyQt.QtWidgets import QCheckBox, QLabel  # noqa: E402

from mikage.core.esri import EsriClient  # noqa: E402
from mikage.features.plan import Plan  # noqa: E402
from mikage.qgis_io import settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.tests.test_plan import EPOCH, LINE1, LINE2  # noqa: E402
from mikage.ui.delivery_trial_dialog import SHOT  # noqa: E402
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


# --- 入手時間の試算 ---------------------------------------------------------------------------------------


def trial(p):
    """The dialog opened over Tokyo from EPOCH on, calculated."""
    points_layer([("東京", 139.7, 35.68)])
    dialog = p.open_delivery_trial()
    assert calculated(dialog)
    dialog.start.set_ms(EPOCH)
    dialog.run()
    assert calculated(dialog)
    return dialog


def calculated(dialog) -> bool:
    return wait_for(lambda: dialog.task is None and dialog.run_button.isEnabled())


def column(dialog, k: int) -> list[str]:
    return [dialog.table.item(r, k).text() for r in range(dialog.table.rowCount())]


def test_the_trial_shows_each_satellites_way_and_its_pictures(plugin):
    p, _fake, _layers, tmp_path = plugin
    dialog = trial(p)
    assert [f.name for f in dialog.flows] == ["OPT-1", "SAR-1", "委託-1"]
    # A result a satellite with stations; the one without is named.
    assert sorted(dialog.results) == [0, 2]
    assert [w.text() for w in dialog.results[2]] == ["撮像から登録まで", "2 時間 10 分"]
    assert any("下ろせる地上局なし: SAR-1" == w.text() for w in dialog.flow_area.widget().findChildren(QLabel))
    assert {"OPT-1", "委託-1"} == set(column(dialog, 1))
    # In time order, one target: its column is not shown.
    times = [dialog.table.item(r, 0).data(SHOT).imaged for r in range(dialog.table.rowCount())]
    assert times == sorted(times) and dialog.table.isColumnHidden(2)
    given = next(t for t in column(dialog, 0) if "仮定" in t)
    assert given.endswith("10:00（仮定）")
    # The chosen row's way under the table.
    assert dialog.chosen() is not None and "登録" in dialog.path.text() and "→" in dialog.path.text()
    assert dialog.grab().width() > 0
    dialog.save_csv(str(tmp_path / "trial.csv"))
    rows = (tmp_path / "trial.csv").read_text(encoding="utf-8-sig").splitlines()
    assert len(rows) == 1 + len(dialog.shots) and "検疫の終わり（ローカル）" in rows[0] and "システム A" in rows[1]


def test_a_station_unticked_is_left_out_of_the_trial_only(plugin):
    p, fake, layers, _tmp = plugin
    dialog = trial(p)
    before = repr({k: layer.rows for k, layer in layers.items()})
    own = {s.delivery.station.name for s in dialog.shots if s.flow == 0 and s.delivery}
    assert "勝浦局" in own
    first = next(b for b in dialog.flow_area.widget().findChildren(QCheckBox) if b.text() == "勝浦局")
    first.setChecked(False)
    assert wait_for(lambda: dialog.task is None and "勝浦局" not in column(dialog, 3))
    assert "北海道局" in column(dialog, 3)
    # Kept when calculated again; ticked again, as it was.
    dialog.run()
    assert calculated(dialog) and "勝浦局" not in column(dialog, 3)
    next(b for b in dialog.flow_area.widget().findChildren(QCheckBox) if b.text() == "勝浦局").setChecked(True)
    assert wait_for(lambda: dialog.task is None and "勝浦局" in column(dialog, 3))
    # Nothing written to the tables.
    assert before == repr({k: layer.rows for k, layer in layers.items()})


def test_the_trial_without_a_place_still_shows_the_ways(plugin):
    p, _fake, _layers, _tmp = plugin
    dialog = p.open_delivery_trial()
    assert calculated(dialog)
    assert "対象の地点が未指定" in dialog.status.text() and set(column(dialog, 1)) == {"委託-1"}
    assert sorted(dialog.results) == [0, 2] and dialog.results[0][1].text() == "撮像機会なし"


def test_the_trial_closed_while_it_reads_is_no_failure_and_calculates_when_opened_again(plugin, monkeypatch):
    p, _fake, _layers, _tmp = plugin
    points_layer([("東京", 139.7, 35.68)])
    reading, go_on = threading.Event(), threading.Event()
    real = PluginContext.read_network

    def slow(self, client=None, cancelled=None, anew=False):
        first = not reading.is_set()
        reading.set()
        if first:
            go_on.wait(5)
        return (None, "地上局の表は読み込み不可（取消）") if cancelled() else real(self, client, cancelled, anew)

    monkeypatch.setattr(PluginContext, "read_network", slow)
    logged = []
    QgsApplication.messageLog().messageReceived.connect(lambda text, _tag, level: logged.append((text, level)))
    dialog = p.open_delivery_trial()
    assert wait_for(reading.is_set)
    dialog.close()
    # Opened again before the first has stopped: calculated, not 「計算の取消」.
    assert p.open_delivery_trial() is dialog
    go_on.set()
    assert wait_for(lambda: dialog.task is not None) and calculated(dialog)
    assert dialog.flows and "撮像機会" in dialog.status.text()
    wait_for(lambda: False, 200)
    assert "撮像機会" in dialog.status.text() and not [text for text, level in logged if "入手時間の試算" in text and level == Qgis.MessageLevel.Warning]


def test_a_missing_station_table_is_told_without_a_warning_in_the_log(plugin):
    p, _fake, layers, _tmp = plugin
    del layers["steps"].types["TYPICAL_MIN"]
    logged = []
    QgsApplication.messageLog().messageReceived.connect(lambda text, _tag, level: logged.append((text, level)))
    dialog = p.open_delivery_trial()
    assert calculated(dialog) and "地上局の表は読み込み不可" in dialog.status.text() and "TYPICAL_MIN" in dialog.status.text()
    assert not [text for text, level in logged if "Traceback" in text]


def test_no_station_tables_no_trial(plugin):
    p, _fake, _layers, _tmp = plugin
    dock = p.api.imaging_plan
    # In the dock's 「その他 ▾」 with the tables set, not without them.
    assert any(a.text() == "入手時間の試算…" for a in dock.actions_more.actions())
    dock.context.config.ground_stations = None
    dock._config_changed()
    assert all(a.text() != "入手時間の試算…" for a in dock.actions_more.actions())
    assert p.open_delivery_trial() is None
