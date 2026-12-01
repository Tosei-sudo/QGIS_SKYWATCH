"""
建物台帳's state changes in 「通報」 (tsudo 2026-11-30 「通報の方にも入れようやっぱり」, card 「抽出に入れる＋手でも追加」):
「抽出」 lists the buildings meeting a geofence whose state became 解体済み with the records, 「記録してコピー」 keeps them
once in the log (ITEM_TYPE buildingChange), their lines and rows open the building in 「建物」, and 通知 ▸ 建物's
「通報に追加」 adds them by hand.
"""
import json
import math
import time

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsRasterLayer, QgsSettings  # noqa: E402

from mikage.core import buildings as bl  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.features.buildings import Buildings  # noqa: E402
from mikage.features.images import Images  # noqa: E402
from mikage.features.observations import Observations  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.building_fakes import REST, add_building_layers  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.tests.test_qgis_observations import geotiff  # noqa: E402

DAY = 86_400_000
FENCES = "https://x/arcgis/rest/services/Alerts/FeatureServer/1"
LOG = "https://x/arcgis/rest/services/Alerts/FeatureServer/2"
LON, LAT = 139.70, 35.60


def square(lon, lat, half_m):
    k = 111_320.0 * math.cos(math.radians(lat))
    dx, dy = half_m / k, half_m / 110_574.0
    return [[[lon - dx, lat - dy], [lon - dx, lat + dy], [lon + dx, lat + dy], [lon + dx, lat - dy], [lon - dx, lat - dy]]]


@pytest.fixture
def plugin(tmp_path, request, monkeypatch):
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    settings.set_recorder("田中")
    fake = FakeEsri()
    add_building_layers(fake, rows=False, only={2, 5})
    ledger, changes = fake.layers[f"{REST}/2"], fake.layers[f"{REST}/5"]
    ledger.add({"BUILDING_ID": "BLD-1", "BUILDING_NAME": "第1格納庫", "BUILDING_STATE": bl.DEMOLISHED}, {"rings": square(LON, LAT, 20)})
    ledger.add({"BUILDING_ID": "BLD-2", "BUILDING_NAME": "倉庫", "BUILDING_STATE": bl.IN_USE}, {"rings": square(LON + 0.03, LAT, 20)})
    fences = fake.add_layer(FENCES, FakeLayer({"NAME": "esriFieldTypeString", "ACTIVE": "esriFieldTypeSmallInteger"}, "esriGeometryPolygon"))
    fences.add({"NAME": "第1基地", "ACTIVE": 1}, {"rings": square(LON, LAT, 500)})
    log = fake.add_layer(LOG, FakeLayer({n: "esriFieldTypeString" for n in ("OBS_ID", "REPORT_NAME", "TEXT", "REPORTED_BY", "BATCH_ID", "ITEM_TYPE")}
                                        | {"REPORTED_AT": "esriFieldTypeDate"}, ""))
    now = int(time.time() * 1000)
    changes.add({"CHANGE_ID": "C2", "BUILDING_ID": "BLD-1", "FIELD_NAME": "BUILDING_STATE", "OLD_VALUE": bl.IN_USE,
                 "NEW_VALUE": bl.DEMOLISHED, "CHANGE_SOURCE": "画像 B", "CREATED_DATE": now - 3_600_000, "CREATED_USER": "佐藤"}, None)
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "cloudForecast": False,
        "buildings": {"url": f"{REST}/2", "changes": f"{REST}/5", "notice": {"seconds": 10}},
        "alertReports": {"geofences": FENCES, "table": LOG, "live": {"seconds": 0},
                         "formats": [{"name": "速報", "fields": ["objectName", "activity", "area", "item"]}]},
    }, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(config))
    iface = FakeIface()
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    p = small_plugin(iface, Images, Observations, Buildings, request=request)
    p.initGui()
    for dock in p.docks.values():
        dock.hide()
    assert p.api.problems == [], p.api.problems
    layer = QgsRasterLayer(geotiff(tmp_path / "d1.tif", "2026-10-01T01:00:00Z"), "d1")
    QgsProject.instance().addMapLayers([layer])
    iface.canvas.setDestinationCrs(layer.crs())
    iface.canvas.setLayers([layer])
    iface.canvas.setExtent(layer.extent())
    obs = p.api.observation_dock
    obs.show()
    yield p, fake, log, obs
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def test_picked_reported_once_and_opened_in_the_buildings_dock(plugin):
    p, fake, log, obs = plugin
    dialog = obs.open_alerts(0)
    assert dialog.buildings_check.isVisibleTo(dialog) and dialog.buildings_check.isChecked()
    dialog.pick()
    assert wait_for(lambda: dialog.status.text().startswith("1 件を抽出")), dialog.status.text()
    assert "うち建物の状態の変化 1 件" in dialog.status.text()
    assert dialog.lines_table.item(0, 1).text() == "第1格納庫|解体済み|第1基地|建物の変化"
    assert "建物" in dialog.lines_table.item(0, 0).text()
    # Its line opens the building in 「建物」.
    buildings = p.docks["SatObsBuildings"]
    dialog._open_item(dialog.items[0])
    assert wait_for(lambda: buildings.chosen() is not None and buildings.chosen().id == "BLD-1", 10000), buildings.status.text()
    # Kept once in the log.
    dialog.send()
    assert wait_for(lambda: "件を通報" in dialog.status.text()), dialog.status.text()
    assert wait_for(lambda: len(log.rows) == 1)
    a = log.rows[0]["attributes"]
    assert (a["OBS_ID"], a["ITEM_TYPE"], a["TEXT"]) == ("C2", "buildingChange", "第1格納庫|解体済み|第1基地|建物の変化")
    dialog.pick()
    assert wait_for(lambda: dialog.status.text().startswith("0 件を抽出")), dialog.status.text()
    # Not asked for: none.
    dialog.again_check.setChecked(True)
    dialog.buildings_check.setChecked(False)
    dialog.pick()
    assert wait_for(lambda: dialog.status.text().startswith("0 件を抽出")), dialog.status.text()
    # 通報記録's row (the change's id only): its building looked up and opened.
    buildings.show_building("BLD-2")
    assert wait_for(lambda: buildings.chosen() is not None and buildings.chosen().id == "BLD-2", 10000)
    dialog.tabs.setCurrentIndex(1)
    dialog.read_log()
    assert wait_for(lambda: dialog.status.text() == "通報記録 1 件")
    assert dialog._shown_log()[0].building_change
    dialog._open_log(dialog._shown_log()[0])
    assert wait_for(lambda: buildings.chosen() is not None and buildings.chosen().id == "BLD-1" and not buildings._tasks, 10000)
    # 通知 ▸ 通報: the same.
    feed = p.docks["SatObsNotices"].alerts
    feed.poll(force=True)
    assert wait_for(lambda: len(feed.rows) == 1)
    buildings.show_building("BLD-2")
    assert wait_for(lambda: buildings.chosen().id == "BLD-2", 10000)
    feed.go(0)
    assert wait_for(lambda: buildings.chosen().id == "BLD-1" and not buildings._tasks, 10000)


def test_added_by_hand_from_the_notices(plugin):
    p, fake, log, obs = plugin
    notices = p.docks["SatObsNotices"]
    feed = notices.buildings
    notices.show()
    assert wait_for(lambda: len(feed.rows) == 1 and feed._task is None), feed.status.text()
    assert feed.alert_button.isVisibleTo(feed) and feed.alert_button.isEnabled()
    assert feed.add_to_alerts()
    dialog = obs._alerts
    assert wait_for(lambda: dialog.status.text().startswith("建物の状態の変化 1 件を追加")), dialog.status.text()
    item = dialog.items[0]
    assert (item.record.id, item.manual, item.areas, item.rules) == ("C2", True, ["第1基地"], ["手動"])
    assert dialog.lines_table.item(0, 1).text() == "第1格納庫|解体済み|第1基地|建物の変化"
    # Added again: not twice.
    feed.add_to_alerts()
    assert dialog.status.text() == "追加する建物の変化なし（すでに一覧にあるものは追加しない）"
