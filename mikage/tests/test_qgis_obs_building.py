"""
建物 of the 観測記録 form (建物台帳 段階 2, tsudo 2026-11-29 「全部」): a new
record takes the building its point is inside (not the demolished one),
「選ぶ ▾」 offers those near it nearest first and 「外す」 takes it off, a record
changed keeps its own; and the 「建物」 dock's tab 「観測記録」 lists the records
at the chosen building, opened in 「観測記録」 by a double click.
"""
import json
import math

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsRasterLayer, QgsRectangle, QgsSettings  # noqa: E402

from mikage.core import buildings as bl  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.features.buildings import Buildings  # noqa: E402
from mikage.features.observations import Observations  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.building_fakes import REST, add_building_layers  # noqa: E402
from mikage.tests.fake_esri import FakeEsri  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.tests.test_qgis_observations import geotiff  # noqa: E402

LON, LAT = 139.70, 35.60
K = 111_320.0 * math.cos(math.radians(LAT))


def square(lon, lat, half_m):
    dx, dy = half_m / K, half_m / 110_574.0
    return [[[lon - dx, lat - dy], [lon - dx, lat + dy], [lon + dx, lat + dy], [lon + dx, lat - dy], [lon - dx, lat - dy]]]


#: The hangar holding the point, the old one there (demolished), the one next door (60 m east) and one far off.
LEDGER = [("BLD-A", "第1格納庫", "使用中", square(LON, LAT, 20)), ("BLD-D", "旧格納庫", bl.DEMOLISHED, square(LON, LAT, 10)),
          ("BLD-B", "第2格納庫", "使用中", square(LON + 80 / K, LAT, 20)), ("BLD-F", "遠くの倉庫", "使用中", square(LON + 0.05, LAT, 20))]


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    settings.set_recorder("田中")
    fake = FakeEsri()
    add_building_layers(fake, rows=False, only={2, 5})
    for i, name, state, rings in LEDGER:
        fake.layers[f"{REST}/2"].add({"BUILDING_ID": i, "BUILDING_NAME": name, "CATEGORY_ID": "HANGAR", "BUILDING_STATE": state,
                                      "SOURCE": "手入力"}, {"rings": rings})
    config = {"cloudForecast": False, "buildings": {"url": f"{REST}/2", "changes": f"{REST}/5"}}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    iface = FakeIface()
    p = small_plugin(iface, Observations, Buildings)
    p.initGui()
    assert p.api.problems == [], p.api.problems
    project = QgsProject.instance()
    layers = []
    for day in (1, 2):
        layer = QgsRasterLayer(geotiff(tmp_path / f"d{day}.tif", f"2026-10-0{day}T01:00:00Z"), f"d{day}")
        assert layer.isValid()
        layers.append(layer)
    project.addMapLayers(layers)
    iface.canvas.setDestinationCrs(layers[0].crs())
    iface.canvas.setLayers(layers)
    iface.canvas.setExtent(layers[0].extent())
    dock = p.api.observation_dock
    dock.show()
    yield p, iface, dock, fake
    p.unload()
    project.removeAllMapLayers()
    QgsSettings().remove("mikage")


def opened_at(dock, lon, lat, **how):
    dock.open_form(lon, lat, **how)
    assert wait_for(lambda: dock._building_near is not None), dock.building_text.text()


def test_a_new_record_takes_the_building_its_point_is_inside(plugin):
    p, iface, dock, fake = plugin
    assert dock.book.keeps_building()
    dock.set_active(True)
    dock.map_clicked(LON, LAT, None)
    assert dock.building_row.isVisibleTo(dock.detail_page)
    assert wait_for(lambda: dock._building_near is not None)
    # Not the demolished one, though it is the smallest holding the point.
    assert dock.building_text.text() == "第1格納庫（BLD-A）・点が建物の中"
    dock._fill_building_menu()
    texts = [a.text() for a in dock.building_menu.actions() if a.text()]
    assert texts == ["第1格納庫（中）", "第2格納庫（60 m）", "旧格納庫（中）・解体済み", "解除"]
    assert [a.isChecked() for a in dock.building_menu.actions()][:3] == [True, False, False]
    dock.object_input.setText("F-15")
    dock.kind_input.setText("航空機")
    dock.submit()
    [r] = dock.book.living()
    assert r.building_id == "BLD-A"
    # Outside every building: none.
    dock.map_clicked(LON + 0.02, LAT, None)
    assert wait_for(lambda: dock._building_near is not None)
    assert dock.building_text.text() == "なし"
    dock._fill_building_menu()
    assert [a.text() for a in dock.building_menu.actions() if a.text()] == ["100 m 以内に建物なし", "解除"]
    dock.object_input.setText("トラック")
    dock.kind_input.setText("車両")
    dock.submit()
    assert [o.building_id for o in dock.book.living() if o.object_name == "トラック"] == [""]


def test_chosen_from_those_near_taken_off_and_kept_when_changed(plugin):
    p, iface, dock, fake = plugin
    book = dock.book
    first = book.add(LON + 70 / K, LAT, object="F-15", kind="航空機", activity="駐機")
    assert first.building_id == ""
    # The aircraft in front of the hangar: chosen from those near.
    opened_at(dock, first.lon, first.lat, editing=first)
    assert dock.building_text.text() == "なし"
    dock._fill_building_menu()
    [choice] = [a for a in dock.building_menu.actions() if a.text().startswith("第2格納庫")]
    choice.trigger()
    assert dock.building_text.text() == "第2格納庫（BLD-B）"
    dock.submit()
    assert book.record(first.id).building_id == "BLD-B"
    # Changed again without a word of it: its building stays.
    opened_at(dock, first.lon, first.lat, editing=book.record(first.id))
    assert dock.building_text.text() == "第2格納庫（BLD-B）"
    dock.note_input.setText("給油中")
    dock.submit()
    assert book.record(first.id).building_id == "BLD-B"
    # 「外す」.
    opened_at(dock, first.lon, first.lat, editing=book.record(first.id))
    dock._fill_building_menu()
    [off] = [a for a in dock.building_menu.actions() if a.text() == "解除"]
    assert off.isEnabled()
    off.trigger()
    assert dock.building_text.text() == "なし"
    dock.submit()
    assert book.record(first.id).building_id == ""


def test_the_building_dock_lists_its_records_and_opens_one(plugin):
    p, iface, dock, fake = plugin
    book = dock.book
    a = book.add(LON, LAT, object="F-15", kind="航空機", activity="駐機")
    dock.open_form(a.lon, a.lat, editing=a)
    dock.choose_building("BLD-A")
    dock.submit()
    b = book.add(LON + 5 / K, LAT, object="F-16", kind="航空機", activity="整備")
    dock.open_form(b.lon, b.lat, editing=b)
    dock.choose_building("BLD-A")
    dock.submit()
    book.add(LON + 0.02, LAT, object="トラック", kind="車両", activity="移動")
    assert sorted(o.building_id for o in book.living()) == ["", "BLD-A", "BLD-A"]
    iface.canvas.setExtent(QgsRectangle(LON - 0.005, LAT - 0.004, LON + 0.005, LAT + 0.004))
    buildings = p.docks["SatObsBuildings"]
    buildings.show()
    buildings.reload()
    assert wait_for(lambda: buildings.read_task is None and not buildings._tasks and "BLD-A" in [x.id for x in buildings.shown]), \
        buildings.status.text()
    assert buildings.choose("BLD-A")
    assert wait_for(lambda: buildings.lower_tabs.tabText(buildings.records_tab) == "観測記録（2）", 10000)
    assert buildings.lower_tabs.isTabVisible(buildings.records_tab) and buildings.lower_tabs.isTabVisible(buildings.history_tab)
    names = {buildings.records.item(r, 1).text() for r in range(buildings.records.rowCount())}
    assert names == {"F-15", "F-16"}
    assert [buildings.records.item(r, 3).text() for r in range(2)] in (["駐機", "整備"], ["整備", "駐機"])
    dock.close_form()
    row = next(r for r in range(2) if buildings.records.item(r, 1).text() == "F-16")
    buildings.open_record(row)
    assert wait_for(lambda: dock.pending is not None and dock.pending[2] is not None and dock.pending[2].id == b.id)
    # Another building: none.
    buildings.choose("BLD-B")
    assert wait_for(lambda: buildings.records.rowCount() == 0 and buildings.lower_tabs.tabText(buildings.records_tab) == "観測記録")
