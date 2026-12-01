"""
建物台帳 段階 3 in QGIS (tsudo 2026-11-29 「全部」): 通知 ▸ 建物 lists the
buildings whose state became 建設中・解体済み lately (those come in since bold,
the tab's count) and opens one in 「建物」; the 「建物」 dock's tab
「状態の移り変わり」 shows the states the chosen building went through.
"""
import json
import math
import time

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsCoordinateReferenceSystem, QgsProject, QgsRectangle, QgsSettings  # noqa: E402

from mikage.core import buildings as bl  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.features.buildings import Buildings  # noqa: E402
from mikage.features.images import Images  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.building_fakes import REST, add_building_layers  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402

DAY = 86_400_000
FENCES = "https://example.com/arcgis/rest/services/Alerts/FeatureServer/1"
ALERTS = {"geofences": FENCES, "formats": [{"name": "速報", "fields": ["objectName"]}]}
LON, LAT = 139.70, 35.60


def square(lon, lat, half_m):
    k = 111_320.0 * math.cos(math.radians(lat))
    dx, dy = half_m / k, half_m / 110_574.0
    return [[[lon - dx, lat - dy], [lon - dx, lat + dy], [lon + dx, lat + dy], [lon + dx, lat - dy], [lon - dx, lat - dy]]]


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    fake = FakeEsri()
    add_building_layers(fake, rows=False, only={2, 5})
    ledger, changes = fake.layers[f"{REST}/2"], fake.layers[f"{REST}/5"]
    ledger.add({"BUILDING_ID": "BLD-1", "BUILDING_NAME": "第1格納庫", "BUILDING_STATE": bl.DEMOLISHED, "SOURCE": "手入力"},
               {"rings": square(LON, LAT, 20)})
    ledger.add({"BUILDING_ID": "BLD-2", "BUILDING_NAME": "倉庫", "BUILDING_STATE": bl.IN_USE, "SOURCE": "手入力"},
               {"rings": square(LON + 0.03, LAT, 20)})
    ledger.add({"BUILDING_ID": "BLD-3", "BUILDING_NAME": "町の倉庫", "BUILDING_STATE": bl.DEMOLISHED, "SOURCE": "手入力"},
               {"rings": square(LON + 0.2, LAT, 20)})
    # 通報's geofences: the base holds the hangar, the port the warehouse; the town's warehouse is in none (and one is off).
    fences = fake.add_layer(FENCES, FakeLayer({"NAME": "esriFieldTypeString", "ACTIVE": "esriFieldTypeSmallInteger"}, "esriGeometryPolygon"))
    fences.add({"NAME": "第1基地", "ACTIVE": 1}, {"rings": square(LON, LAT, 500)})
    fences.add({"NAME": "港", "ACTIVE": 1}, {"rings": square(LON + 0.03, LAT, 500)})
    fences.add({"NAME": "町（無効）", "ACTIVE": 0}, {"rings": square(LON + 0.2, LAT, 500)})
    now = int(time.time() * 1000)
    changes.add({"CHANGE_ID": "C1", "BUILDING_ID": "BLD-1", "FIELD_NAME": "BUILDING_STATE", "OLD_VALUE": bl.BUILDING_UP,
                 "NEW_VALUE": bl.IN_USE, "CHANGE_SOURCE": "画像 A", "CREATED_DATE": now - 200 * DAY, "CREATED_USER": "田中"}, None)
    changes.add({"CHANGE_ID": "C2", "BUILDING_ID": "BLD-1", "FIELD_NAME": "BUILDING_STATE", "OLD_VALUE": bl.IN_USE,
                 "NEW_VALUE": bl.DEMOLISHED, "CHANGE_SOURCE": "画像 B", "CREATED_DATE": now - DAY, "CREATED_USER": "佐藤"}, None)
    changes.add({"CHANGE_ID": "C9", "BUILDING_ID": "BLD-3", "FIELD_NAME": "BUILDING_STATE", "OLD_VALUE": bl.IN_USE,
                 "NEW_VALUE": bl.DEMOLISHED, "CHANGE_SOURCE": "画像 Z", "CREATED_DATE": now - DAY, "CREATED_USER": "佐藤"}, None)
    config = {"cloudForecast": False, "buildings": {"url": f"{REST}/2", "changes": f"{REST}/5", "notice": {"seconds": 10}},
              "alertReports": ALERTS}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    iface = FakeIface()
    p = small_plugin(iface, Images, Buildings)
    p.initGui()
    for dock in p.docks.values():
        dock.hide()
    assert p.api.problems == [], p.api.problems
    iface.canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    iface.canvas.setExtent(QgsRectangle(LON - 0.004, LAT - 0.003, LON + 0.004, LAT + 0.003))
    yield p, fake, now
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def test_the_notices_tab_lists_the_buildings_demolished_lately_and_opens_one(plugin):
    p, fake, now = plugin
    notices = p.docks["SatObsNotices"]
    feed = notices.buildings
    assert notices.tabs.isTabVisible(notices.buildings_tab)
    notices.show()
    assert wait_for(lambda: len(feed.rows) == 1 and feed._task is None), feed.status.text()
    # The town's warehouse, demolished too, is in no active geofence: not told.
    assert [feed.table.item(0, c).text() for c in range(1, 7)] == ["第1格納庫", "第1基地", bl.IN_USE, bl.DEMOLISHED, "画像 B", "佐藤"]
    assert feed.status.text().startswith("ジオフェンスに当たる建物で建設中・解体済みになったもの 1 件（30 日以内、")
    # Another comes in while another tab is looked at: bold, counted on the tab.
    notices.tabs.setCurrentIndex(0)
    fake.layers[f"{REST}/5"].add({"CHANGE_ID": "C3", "BUILDING_ID": "BLD-2", "FIELD_NAME": "BUILDING_STATE", "OLD_VALUE": bl.IN_USE,
                                  "NEW_VALUE": bl.BUILDING_UP, "CHANGE_SOURCE": "画像 C", "CREATED_DATE": now, "CREATED_USER": "田中"}, None)
    feed.poll(force=True)
    assert wait_for(lambda: len(feed.rows) == 2 and feed._task is None)
    assert feed.table.item(0, 1).text() == "倉庫" and feed.table.item(0, 1).font().bold() and not feed.table.item(1, 1).font().bold()
    assert feed.table.item(0, 2).text() == "港"
    assert notices.tabs.tabText(notices.buildings_tab) == "建物（1）"
    notices.tabs.setCurrentIndex(notices.buildings_tab)
    assert notices.tabs.tabText(notices.buildings_tab) == "建物" and feed.unseen == set()
    # Opened in 「建物」.
    feed.go(0)
    dock = p.docks["SatObsBuildings"]
    assert wait_for(lambda: dock.chosen() is not None and dock.chosen().id == "BLD-2", 10000), dock.status.text()


def test_the_states_it_went_through(plugin):
    p, fake, now = plugin
    dock = p.docks["SatObsBuildings"]
    dock.show()
    dock.reload()
    assert wait_for(lambda: dock.read_task is None and not dock._tasks and "BLD-1" in [b.id for b in dock.shown])
    assert dock.choose("BLD-1")
    assert wait_for(lambda: dock.states.rowCount() == 3 and not dock._tasks, 10000)
    rows = [[dock.states.item(r, c).text() for c in range(4)] for r in range(3)]
    assert [r[1] for r in rows] == [bl.BUILDING_UP, bl.IN_USE, "解体済み（現在）"]
    assert rows[0][0] == "（不明）" and rows[2][2:] == ["画像 B", "佐藤"] and rows[2][0] == bl.day_text(now - DAY)
    assert "状態の移り変わり: 建設中 → 使用中 → 解体済み" in dock.detail.text()
    assert dock.lower_tabs.isTabVisible(dock.states_tab)


def test_off_with_false(tmp_path, monkeypatch, plugin):
    p, fake, now = plugin
    path = tmp_path / "config2.json"
    path.write_text(json.dumps({"cloudForecast": False, "buildings": {"url": f"{REST}/2", "changes": f"{REST}/5", "notice": False},
                                "alertReports": ALERTS}), encoding="utf-8")
    settings.set_config_source(str(path))
    p.context.reload()
    notices = p.docks["SatObsNotices"]
    assert wait_for(lambda: notices.buildings.settings() is None)
    assert not notices.tabs.isTabVisible(notices.buildings_tab)
    # Without 通報's geofences: no tab either.
    path.write_text(json.dumps({"cloudForecast": False, "buildings": {"url": f"{REST}/2", "changes": f"{REST}/5"}}), encoding="utf-8")
    p.context.reload()
    assert wait_for(lambda: p.context.config.buildings is not None and p.context.config.buildings.notice is not None)
    assert notices.buildings.settings() is None and not notices.tabs.isTabVisible(notices.buildings_tab)
