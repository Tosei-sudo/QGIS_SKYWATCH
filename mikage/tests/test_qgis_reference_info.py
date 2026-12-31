"""
出典つきの参考情報 in QGIS (tsudo, 2026-11-24: 「4,5,7を実装して」の 7): the
dock (the period, the words, 「地図の範囲だけ」, the points on the map), its
form (the place by a click, a named area or the map's centre), who may delete,
「参考情報 n 件」 under 観測記録's image, the records' and things' links
(「参考情報 ▾」) and イベント's tab 「参考情報」.
"""
import json
import time
from datetime import datetime, timezone

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsCoordinateReferenceSystem, QgsPointXY, QgsProject, QgsRasterLayer, QgsRectangle, QgsSettings  # noqa: E402
from qgis.gui import QgsMapCanvas  # noqa: E402
from qgis.PyQt.QtWidgets import QMenu  # noqa: E402

from mikage.core.esri import EsriClient  # noqa: E402
from mikage.core.events import new_event  # noqa: E402
from mikage.core.reference_info import DELETE_ANY, EVENT, OBSERVATION, THING  # noqa: E402
from mikage.features.events import Events  # noqa: E402
from mikage.features.images import Images  # noqa: E402
from mikage.features.observations import Observations  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.tests.test_qgis_observations import geotiff  # noqa: E402
from mikage.tests.obs_classes import offer  # noqa: E402

INFOS = "https://example.com/arcgis/rest/services/Events/FeatureServer/2"
LINKS = "https://example.com/arcgis/rest/services/Events/FeatureServer/3"
EVENTS = "https://example.com/arcgis/rest/services/Events/FeatureServer/0"
EVENT_LINKS = "https://example.com/arcgis/rest/services/Events/FeatureServer/1"
AREAS = "https://example.com/arcgis/rest/services/Alerts/FeatureServer/1"
S, T = "esriFieldTypeString", "esriFieldTypeDate"
DAY = 86_400_000
#: The image's time (geotiff's ACQUISITION_START_TIME).
SHOT = "2026-10-01T01:00:00Z"
SHOT_MS = int(datetime(2026, 10, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)
INFO_TYPES = {"INFO_ID": S, "TITLE": S, "INFO_TIME": T, "PUBLISHED_AT": T, "SOURCE": S, "SOURCE_REF": S, "RELIABILITY": S, "SUMMARY": S,
              "KIND": S, "NAMED_AREA_ID": S, "NOTE": S, "CREATED_USER": S, "CREATED_DATE": T, "UPDATED_USER": S, "UPDATED_DATE": T}


def box(w, s, e, n):
    return {"rings": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    settings.set_recorder("田中")
    monkeypatch.setenv("USERNAME", "田中")
    config = {"referenceInfo": {"layer": INFOS, "links": LINKS}, "events": {"layer": EVENTS, "links": EVENT_LINKS},
              "namedAreas": AREAS}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))
    fake = FakeEsri()
    infos = fake.add_layer(INFOS, FakeLayer(dict(INFO_TYPES), "esriGeometryPoint"))
    links = fake.add_layer(LINKS, FakeLayer({"INFO_ID": S, "ITEM_TYPE": S, "ITEM_ID": S, "LABEL": S, "CREATED_USER": S, "CREATED_DATE": T}, ""))
    fake.add_layer(EVENTS, FakeLayer({"EVENT_ID": S, "EVENT_NAME": S, "EVENT_KIND": S, "STATUS": S, "START_AT": T, "END_AT": T, "NOTE": S},
                                     "esriGeometryPolygon"))
    fake.add_layer(EVENT_LINKS, FakeLayer({"EVENT_ID": S, "ITEM_TYPE": S, "ITEM_ID": S, "ITEM_LABEL": S, "ITEM_TIME": T, "SOURCE": S,
                                           "NOTE": S}, ""))
    areas = fake.add_layer(AREAS, FakeLayer({"NAME": S, "KIND": S, "NAMED_AREA_ID": S, "ACTIVE": "esriFieldTypeSmallInteger",
                                             "AREA_USE": S, "NAME_ALIAS": S, "NOTE": S}, "esriGeometryPolygon"))
    # 東京湾 crosses the image (139.6–139.8, 35.5–35.7); 相模湾 is outside it.
    areas.add({"NAME": "東京湾", "KIND": "海域", "NAMED_AREA_ID": "NA-000001", "ACTIVE": 1, "AREA_USE": "地名"}, box(139.65, 35.3, 140.1, 35.65))
    areas.add({"NAME": "相模湾", "KIND": "海域", "NAMED_AREA_ID": "NA-000002", "ACTIVE": 1, "AREA_USE": "地名"}, box(139.1, 34.9, 139.5, 35.3))
    now = int(time.time() * 1000)
    # In the image, 2 days before it; about 東京湾 (placed outside the image) 3 days after it; in the image but a month before;
    # recent, somewhere else, by another person.
    infos.add({"INFO_ID": "REF-1", "TITLE": "湾内で貨物船が座礁", "INFO_TIME": SHOT_MS - 2 * DAY, "SOURCE": "海上保安部", "SOURCE_REF": "航行警報 第12号",
               "RELIABILITY": "確定", "CREATED_USER": "佐藤"}, {"x": 139.7, "y": 35.6})
    infos.add({"INFO_ID": "REF-2", "TITLE": "東京湾で演習の予告", "INFO_TIME": SHOT_MS + 3 * DAY, "SOURCE": "〇〇新聞",
               "SOURCE_REF": "https://news.example/2", "RELIABILITY": "推定", "NAMED_AREA_ID": "NA-000001", "CREATED_USER": "佐藤"},
              {"x": 139.9, "y": 35.4})
    infos.add({"INFO_ID": "REF-3", "TITLE": "先月の工事", "INFO_TIME": SHOT_MS - 30 * DAY, "CREATED_USER": "佐藤"}, {"x": 139.7, "y": 35.6})
    infos.add({"INFO_ID": "REF-4", "TITLE": "相模湾の新しい岸壁", "INFO_TIME": now - 2 * DAY, "SOURCE": "〇〇新聞", "CREATED_USER": "佐藤"},
              {"x": 139.3, "y": 35.1})
    iface = FakeIface()
    p = small_plugin(iface, Events, Images, Observations)
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    p.initGui()
    for dock in p.docks.values():
        dock.hide()
    assert p.api.problems == [], p.api.problems
    p.named_layer = areas
    yield p, iface, infos, links, tmp_path
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def idle(dock):
    return wait_for(lambda: dock.task is None and not dock._tasks)


def test_the_dock_lists_the_period_and_draws_points(plugin):
    p, iface, infos, links, tmp_path = plugin
    dock = p.docks["SatObsReferences"]
    dock.show()
    # 30 days by default: the recent one only.
    assert wait_for(lambda: dock.infos is not None and idle(dock))
    assert [x.title for x in dock.shown] == ["相模湾の新しい岸壁"]
    dock.period.setCurrentIndex(dock.period.findData(None))
    assert wait_for(lambda: len(dock.infos or []) == 4 and idle(dock))
    assert [dock.table.item(i, 1).text() for i in range(4)] == ["相模湾の新しい岸壁", "東京湾で演習の予告", "湾内で貨物船が座礁", "先月の工事"]
    assert dock.table.item(2, 2).text() == "海上保安部（航行警報 第12号）" and dock.table.item(2, 3).text() == "確定"
    assert dock.points.numberOfVertices() == 4
    dock.search.setText("新聞")
    assert [x.id for x in dock.shown] == ["REF-4", "REF-2"]
    # None: why in the list (tsudo 2026-12-28), by the words, and by the period read.
    dock.search.setText("ない題名")
    assert dock.empty.shown_text() == "該当する参考情報なし（全 4 件）。絞り込み中: 「ない題名」"
    kept, dock.infos = dock.infos, []
    dock.search.setText("")
    assert dock.empty.shown_text() == "参考情報の登録なし（「新規…」で登録）"
    dock.period.blockSignals(True)
    dock.period.setCurrentIndex(0)
    dock.render()
    assert dock.empty.shown_text() == "期間「7 日」の参考情報なし（期間を広げると古いものも表示）"
    dock.set_focus(("画像 IMG1", []))
    assert dock.empty.shown_text() == "画像 IMG1: なし（「すべてに戻す」で期間の一覧）"
    dock.set_focus(None)
    dock.period.setCurrentIndex(dock.period.findData(None))
    dock.period.blockSignals(False)
    dock.infos = kept
    dock.render()
    assert dock.empty.shown_text() == ""
    # 「地図の範囲だけ」: the map over the image.
    iface.canvas.setExtent(iface.canvas.extent().__class__(139.6, 35.5, 139.8, 35.7))
    dock.in_view.setChecked(True)
    assert [x.id for x in dock.shown] == ["REF-1", "REF-3"]
    dock.in_view.setChecked(False)
    dock.choose("REF-2")
    assert dock.buttons["url"].isEnabled() and "出典: 〇〇新聞" in dock.detail.text()
    assert dock.chosen_point.numberOfVertices() == 1
    dock.hide()
    assert dock.points.numberOfVertices() == 0


def test_the_form_saves_a_place_from_the_map_or_a_named_area(plugin):
    p, iface, infos, links, tmp_path = plugin
    dock = p.docks["SatObsReferences"]
    dock.show()
    assert wait_for(lambda: dock.infos is not None and idle(dock))
    # Nothing on the map yet (QGIS just started): no place, not 0, 0 (ありえない操作の検証 2026-12-28).
    form = dock.create()
    assert form.place is None and form.place_text.text() == "なし" and not form.problem.text()
    form.use_centre()
    assert form.place is None and form.problem.text() == "地図に表示中のものなし（画像かレイヤーを開くと指定可能）"
    iface.canvas.setExtent(QgsRectangle(139.6, 35.5, 139.8, 35.7))
    form = dock.create()
    assert form.reliability.findText("推定") > 0 and "海上保安部" not in dock.sources()  # (older than the period)
    assert form.place is not None  # the map's centre first
    form._accept()
    assert form.problem.text() == "題名を入力"
    form.title_edit.setText("港内でクレーン設置")
    form.source_edit.setText("〇〇新聞")
    form.reliability.setCurrentText("推定")
    form.summary_edit.setPlainText("大型クレーン 2 基")
    book = dock.area_book()
    book.load()
    assert wait_for(lambda: book.areas is not None)
    form.choose_area(book.find_id("NA-000001"))
    assert wait_for(lambda: form.area_id == "NA-000001")
    assert "地名: 東京湾" in form.place_text.text()
    lon, lat = form.place
    assert 139.65 <= lon <= 140.1 and 35.3 <= lat <= 35.65
    form._accept()
    assert wait_for(lambda: any(r["attributes"]["TITLE"] == "港内でクレーン設置" for r in infos.rows) and idle(dock))
    row = next(r for r in infos.rows if r["attributes"]["TITLE"] == "港内でクレーン設置")
    assert row["attributes"]["NAMED_AREA_ID"] == "NA-000001" and row["attributes"]["CREATED_USER"] == "田中"
    assert row["attributes"]["INFO_ID"].startswith("REF-") and row["geometry"]["x"] == pytest.approx(lon)
    assert dock.chosen().title == "港内でクレーン設置" and dock.table.item(dock.shown.index(dock.chosen()), 4).text() == "東京湾"
    # A click on the map moves it.
    edit = dock.edit()
    edit.click_button.setChecked(True)
    assert iface.canvas.mapTool() is edit.tool
    edit._clicked(iface.canvas.extent().center().__class__(139.71, 35.61))
    assert not edit.click_button.isChecked() and edit.place == pytest.approx((139.71, 35.61))
    edit._accept()
    assert wait_for(lambda: row["geometry"]["x"] == pytest.approx(139.71) and idle(dock))


def test_the_place_of_the_form_off_the_earth_of_a_utm_map_is_not_taken(plugin):
    """The map's middle or a click where a UTM map has no place (QgsCsException before, ありえない操作の検証 2026-12-28)."""
    p, iface, infos, links, tmp_path = plugin
    dock = p.docks["SatObsReferences"]
    dock.show()
    assert wait_for(lambda: dock.infos is not None and idle(dock))
    iface.canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:32654"))
    iface.canvas.setExtent(QgsRectangle(-9e7, 7e7, -8e7, 8e7))
    form = dock.create()
    assert form.place is None and form.place_text.text() == "なし"
    form.set_place((139.7, 35.6))
    form.click_button.setChecked(True)
    form._clicked(QgsPointXY(-9e7, 9e7))
    assert form.place == (139.7, 35.6) and not form.click_button.isChecked()
    assert form.problem.text().endswith("では位置を取得できない場所")


def test_a_click_on_a_blank_map_is_no_place(plugin, monkeypatch):
    """A new project with no layer: a pixel is a degree, and the top left was 「南緯 20 度・東経 138 度」."""
    p, iface, infos, links, tmp_path = plugin
    dock = p.docks["SatObsReferences"]
    dock.show()
    assert wait_for(lambda: dock.infos is not None and idle(dock))
    form = dock.create()
    form.set_place((139.7, 35.6))
    monkeypatch.setattr(dock, "canvas", QgsMapCanvas())
    form._clicked(QgsPointXY(138, -20))
    assert form.place == (139.7, 35.6) and form.problem.text().startswith("地図に表示中のものなし")


def test_only_the_creator_or_an_administrator_deletes(plugin):
    p, iface, infos, links, tmp_path = plugin
    dock = p.docks["SatObsReferences"]
    dock.show()
    assert wait_for(lambda: dock.infos is not None and idle(dock))
    dock.set_allows(lambda feature: feature != DELETE_ANY)  # not an administrator
    dock.choose("REF-4")
    dock.delete(confirm=False)
    assert "作成者（佐藤）か管理者のみ" in dock.status.text() and len(infos.rows) == 4
    dock.set_allows(lambda feature: True)  # 管理者
    dock.delete(confirm=False)
    assert wait_for(lambda: len(infos.rows) == 3 and idle(dock))


def _image(p, iface, tmp_path):
    layer = QgsRasterLayer(geotiff(tmp_path / "d1.tif", SHOT), "d1")
    QgsProject.instance().addMapLayers([layer])
    iface.canvas.setDestinationCrs(layer.crs())
    iface.canvas.setLayers([layer])
    obs = p.api.observation_dock
    obs.show()
    obs.render()
    return obs


def test_the_image_line_counts_its_infos_and_lists_them(plugin):
    p, iface, infos, links, tmp_path = plugin
    obs = _image(p, iface, tmp_path)
    line = obs.reference_line
    # In the image within 7 days, and about 東京湾 which it shows (placed outside it); not the month before.
    assert wait_for(lambda: line.text() == "参考情報 2 件")
    assert line.isVisibleTo(obs) and "湾内で貨物船が座礁" in line.toolTip() and "先月の工事" not in line.toolTip()
    dock = line.open()
    assert dock is p.docks["SatObsReferences"] and dock.isVisible()
    assert {x.id for x in dock.shown} == {"REF-1", "REF-2"} and dock.focus_row.isVisibleTo(dock)
    assert dock.focus_label.text() == "画像「d1.tif」の前後 7 日: 2 件"
    assert wait_for(lambda: dock.infos is not None and idle(dock))
    dock.set_focus(None)
    assert not dock.focus_row.isVisibleTo(dock) and [x.id for x in dock.shown] == ["REF-4"]


def test_records_and_things_are_linked_and_their_infos_listed(plugin):
    p, iface, infos, links, tmp_path = plugin
    dock = p.docks["SatObsReferences"]
    dock.show()
    dock.period.setCurrentIndex(dock.period.findData(None))
    assert wait_for(lambda: len(dock.infos or []) == 4 and idle(dock))
    obs = _image(p, iface, tmp_path)
    offer(obs.book, "船舶 > 貨物船")
    a = obs.book.add(139.7, 35.6, object="船A", kind="船舶 > 貨物船", activity="停泊")
    obs.render()
    row = next(i for i, records in enumerate(obs._row_records) if any(o.id == a.id for o in records))
    obs.table.selectRow(row)
    assert obs.reference_button.isVisible() and obs.chosen_more_button.isVisibleTo(obs)  # 「その他 ▸ 参考情報」
    menu = obs.reference_menu()
    assert isinstance(menu, QMenu)
    texts = [x.text() for x in menu.actions() if x.text()]
    assert texts == ["記録を参考情報に紐付け…（1 件）", "対象物を参考情報に紐付け…（1 件）", "この記録・対象物の参考情報"]
    # The record: REF-1 chosen in the window.
    menu.actions()[0].trigger()
    menu.close()
    pick = dock._pick
    assert pick.table.rowCount() == 4
    pick.table.selectRow(next(i for i, x in enumerate(pick.shown) if x.id == "REF-1"))
    pick.accept()
    assert wait_for(lambda: len(links.rows) == 1 and idle(dock))
    assert (links.rows[0]["attributes"]["ITEM_TYPE"], links.rows[0]["attributes"]["ITEM_ID"]) == (OBSERVATION, a.id)
    assert links.rows[0]["attributes"]["LABEL"].startswith("船A / 貨物船")
    # The thing: REF-2, and REF-1 again (twice the same pair stays one row).
    things = obs.reference_targets(THING, [a])
    assert [t.item_id for t in things] == [a.object_id]
    dock.link(["REF-2", "REF-1"], things)
    assert wait_for(lambda: len(links.rows) == 3 and idle(dock))
    dock.link(["REF-2"], things)
    assert wait_for(lambda: "紐付け済み" in dock.status.text() and idle(dock))
    assert len(links.rows) == 3
    # 「この記録・対象物の参考情報」.
    menu = obs.reference_menu()
    menu.actions()[-1].trigger()
    menu.close()
    assert wait_for(lambda: dock.focus is not None and idle(dock))
    assert {x.id for x in dock.shown} == {"REF-1", "REF-2"} and "記録「船A" in dock.focus_label.text()
    # The chosen info's links, under the list and in its form (外す).
    dock.choose("REF-1")
    assert wait_for(lambda: "紐付け: " in dock.detail.text())
    assert "対象物「船A / 貨物船」" in dock.detail.text()
    form = dock.edit()
    assert form.links.count() == 2
    form.links.item(0).setSelected(True)
    form.unlink()
    assert wait_for(lambda: len(links.rows) == 2 and form.links.count() == 1)
    form.reject()


def _menu_lines(menu) -> list:
    """A menu's lines: (its words, whether it can be pressed)."""
    return [(a.text(), a.isEnabled()) for a in menu.actions()]


def test_links_are_added_from_the_infos_form(plugin):
    """The form had a list of links and no way to add one (ありえない操作の検証 2026-12-28)."""
    p, iface, infos, links, tmp_path = plugin
    dock = p.docks["SatObsReferences"]
    dock.show()
    dock.period.setCurrentIndex(dock.period.findData(None))
    assert wait_for(lambda: len(dock.infos or []) == 4 and idle(dock))
    obs = _image(p, iface, tmp_path)
    offer(obs.book, "船舶 > 貨物船")
    a = obs.book.add(139.7, 35.6, object="船A", kind="船舶 > 貨物船", activity="停泊")
    obs.render()
    dock.choose("REF-1")
    form = dock.edit()
    assert form.link_button.isVisible() and form.links.count() == 0
    # Nothing chosen elsewhere, no event yet (the events are read for the menu): each line says how to have some.
    form.link_button.click()
    assert wait_for(lambda: getattr(dock, "_link_menu", None) is not None)
    menu = dock._link_menu
    assert _menu_lines(menu) == [("イベント", True), ("観測記録で選択した記録なし（「観測記録」の一覧で選択）", False),
                                 ("観測記録で選択した対象物なし（「観測記録」の一覧で選択）", False)]
    assert _menu_lines(menu.actions()[0].menu()) == [("対応中のイベントなし", False)]
    menu.close()
    # An event, and a record chosen while the form is open.
    events = p.api.events
    events.save(new_event("座礁 & 流出"))
    assert wait_for(lambda: events.chosen() is not None and events.task is None and not events.sending)
    obs.table.selectRow(next(i for i, records in enumerate(obs._row_records) if any(o.id == a.id for o in records)))
    form.link_button.click()
    menu = dock._link_menu
    of_events = menu.actions()[0].menu()
    assert _menu_lines(of_events) == [("座礁 && 流出", True)]
    assert [t for t, on in _menu_lines(menu) if on][1] == "観測記録で選択した記録: 船A / 貨物船 / 停泊 / d1.tif"
    of_events.actions()[0].trigger()
    menu.close()
    assert wait_for(lambda: form.links.count() == 1 and idle(dock))
    assert form.links.item(0).text() == "イベント: 座礁 & 流出"
    # The event's tab has it at once.
    assert wait_for(lambda: events.reference_table.rowCount() == 1)
    # The record too, with another info chosen in the list meanwhile: linked to the form's.
    dock.choose("REF-2")
    form.link_button.click()
    menu = dock._link_menu
    menu.actions()[1].trigger()
    menu.close()
    assert wait_for(lambda: form.links.count() == 2 and idle(dock))
    assert {(r["attributes"]["INFO_ID"], r["attributes"]["ITEM_TYPE"]) for r in links.rows} == {("REF-1", EVENT), ("REF-1", OBSERVATION)}
    # Taken off in the form: off the event's tab too.
    next(form.links.item(i) for i in range(2) if form.links.item(i).text().startswith("イベント")).setSelected(True)
    form.unlink()
    assert wait_for(lambda: form.links.count() == 1 and events.reference_table.rowCount() == 0)
    form.reject()


def test_the_events_tab(plugin):
    p, iface, infos, links, tmp_path = plugin
    dock = p.docks["SatObsReferences"]
    dock.show()
    dock.period.setCurrentIndex(dock.period.findData(None))
    assert wait_for(lambda: len(dock.infos or []) == 4 and idle(dock))
    events = p.api.events
    events.show()
    events.raise_()  # the tab beside 「参考情報」 in front
    assert wait_for(lambda: events.events == [] and events.task is None)
    quake = new_event("〇〇沖の座礁")
    events.save(quake)
    assert wait_for(lambda: events.chosen() is not None and events.task is None)
    assert events.tabs.isTabVisible(events.reference_tab)
    events.tabs.setCurrentIndex(events.reference_tab)
    assert events.buttons["ref_link"].isVisibleTo(events) and not events.buttons["open"].isVisibleTo(events)
    assert events.current_type() == "" and events.chosen_links() == []
    pick = events.link_references()
    pick.table.selectRow(next(i for i, x in enumerate(pick.shown) if x.id == "REF-1"))
    pick.accept()
    assert wait_for(lambda: events.reference_table.rowCount() == 1)
    assert links.rows[0]["attributes"]["ITEM_TYPE"] == EVENT and links.rows[0]["attributes"]["LABEL"] == "〇〇沖の座礁"
    assert events.reference_table.item(0, 1).text() == "湾内で貨物船が座礁" and events.reference_table.item(0, 4).text() == "田中"
    assert events.tabs.tabText(events.reference_tab) == "参考情報（1）"
    events.show_references()
    assert wait_for(lambda: dock.focus is not None and idle(dock))
    assert [x.id for x in dock.shown] == ["REF-1"] and "イベント「〇〇沖の座礁」" in dock.focus_label.text()
    events.reference_table.selectRow(0)
    events.unlink_references(confirm=False)
    assert wait_for(lambda: events.reference_table.rowCount() == 0 and not links.rows)


def test_json_import_tries_then_imports_and_lists_what_came_in(plugin):
    """「JSON 取り込み…」 (2026-11-25): the dry run in the window, then the import; the dock lists the infos imported."""
    p, iface, infos, links, tmp_path = plugin
    dock = p.docks["SatObsReferences"]
    dock.show()
    assert wait_for(lambda: dock.infos is not None and idle(dock))
    path = tmp_path / "警報.json"
    path.write_text(json.dumps({"defaults": {"source": "海上保安部", "reliability": "確定"}, "infos": [
        # An update of REF-1 (its summary), a new one in a named area (by its name), a duplicate of REF-4, one whose area is
        # found nowhere (in without an area, 2026-12-07).
        {"id": "REF-1", "title": "湾内で貨物船が座礁", "time": "2026-09-29T01:00:00Z", "sourceRef": "航行警報 第12号", "summary": "離礁作業中"},
        {"title": "浦賀水道で工事", "time": "2026-11-20T09:00", "area": "東京湾", "links": [{"type": "event", "id": "EV-1", "label": "工事"}]},
        {"title": "相模湾の新しい岸壁", "time": infos.rows[3]["attributes"]["INFO_TIME"] and _iso(infos.rows[3]["attributes"]["INFO_TIME"]),
         "source": "〇〇新聞"},
        {"title": "地名違い", "time": "2026-11-20", "area": "伊勢湾"},
    ]}, ensure_ascii=False), encoding="utf-8")
    assert dock.buttons["import"].isEnabled()
    dialog = dock.open_import(str(path))
    assert wait_for(lambda: dialog.plan is not None and idle(dock))
    assert dialog.summary.text() == "新規 2・更新 1・重複（スキップ） 1（注意 1 件）　一致しない地名 1 つは地名なし"
    assert [dialog.table.item(i, 1).text() for i in range(4)] == ["更新", "新規", "重複（スキップ）", "新規"]
    assert dialog.table.item(0, 5).text() == "変更: 要旨" and dialog.table.item(1, 4).text().startswith("東京湾")
    assert dialog.table.item(3, 5).text() == "注意: 地名「伊勢湾」が見つからないため地名なし" and dialog.table.item(3, 4).text() == "地名なし"
    assert dialog.import_button.text() == "取り込み（3 件）" and dialog.import_button.isEnabled() and len(infos.rows) == 4
    dialog.problems_only.setChecked(True)
    assert dialog.table.rowCount() == 1
    dialog.problems_only.setChecked(False)
    assert dialog.run_import()
    assert wait_for(lambda: dialog.result is not None and idle(dock) and dock.focus is not None)
    assert dialog.summary.text() == "取り込み済み: 追加 2・更新 1・紐付け 1・重複（スキップ） 1"
    assert len(infos.rows) == 6 and infos.rows[0]["attributes"]["SUMMARY"] == "離礁作業中"
    no_area = infos.rows[5]["attributes"]
    assert not no_area.get("NAMED_AREA_ID") and no_area["NOTE"] == "地名（未紐付け）: 伊勢湾"
    new = infos.rows[4]["attributes"]
    assert new["NAMED_AREA_ID"] == "NA-000001" and new["SOURCE"] == "海上保安部" and new["CREATED_USER"] == "田中"
    assert [(r["attributes"]["ITEM_ID"], r["attributes"]["INFO_ID"]) for r in links.rows] == [("EV-1", new["INFO_ID"])]
    assert dock.focus[0] == "取り込んだ参考情報" and {x.title for x in dock.shown} == {"湾内で貨物船が座礁", "浦賀水道で工事", "地名違い"}
    # The same file again: nothing to import.
    dialog.try_run()
    assert wait_for(lambda: dialog.plan is not None and idle(dock))
    assert dialog.summary.text().startswith("変更なし 1・重複（スキップ） 3") and not dialog.import_button.isEnabled()
    # A file that does not fit the schema is refused as a whole.
    bad = tmp_path / "bad.json"
    bad.write_text('{"items": []}', encoding="utf-8")
    assert not dialog.choose_file(str(bad))
    assert dialog.summary.text() == "このファイルは取り込み不可" and "未対応のキー「items」" in dialog.notes.text()
    # The Python API: tried, then saved.
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"infos": [{"title": "API から", "time": "2026-11-21"}]}, ensure_ascii=False), encoding="utf-8")
    r = p.api.import_reference_infos(str(other))
    assert r["summary"] == "新規 1" and r["rows"][0]["action"] == "new" and len(infos.rows) == 6
    r = p.api.import_reference_infos(str(other), save=True)
    assert (r["added"], r["failures"]) == (1, []) and len(infos.rows) == 7
    assert p.api.import_reference_infos(str(bad))["problems"]


def test_json_import_settles_areas_by_hand_linked_made_or_none(plugin):
    """地名の対応 (2026-11-30): a text found nowhere linked (and made an 別名), made a new area (drawn), or left without one."""
    p, iface, infos, links, tmp_path = plugin
    dock = p.docks["SatObsReferences"]
    dock.show()
    assert wait_for(lambda: dock.infos is not None and idle(dock))
    path = tmp_path / "警報.json"
    path.write_text(json.dumps({"infos": [
        {"title": "湾口で作業", "time": "2026-11-20T09:00", "area": "東京湾口", "lon": 139.75, "lat": 35.3},
        {"title": "新しい岸壁", "time": "2026-11-20T10:00", "area": "久里浜港"},
        {"title": "どこかの話", "time": "2026-11-20T11:00", "area": "不明な場所", "lon": 139.0, "lat": 35.0},
        {"title": "湾内", "time": "2026-11-20T12:00", "area": "東京湾"},
    ]}, ensure_ascii=False), encoding="utf-8")
    dialog = dock.open_import(str(path))
    assert wait_for(lambda: dialog.plan is not None and idle(dock))
    fold, table = dialog.areas_fold, dialog.area_table
    # Open at once with the texts found nowhere only; the one found shows with 「決まらないものだけ」 off.
    assert fold.isVisible() and fold.is_open() and dialog.unsettled_only.isChecked() and dialog.alias_check.isVisible()
    assert [table.item(i, 0).text() for i in range(table.rowCount())] == ["東京湾口", "久里浜港", "不明な場所"]
    assert table.item(0, 2).text() == "✕ 見つからない → 地名なし（候補: 東京湾 NA-000001）" and table.item(1, 2).text() == "✕ 見つからない → 地名なし"
    dialog.unsettled_only.setChecked(False)
    assert table.rowCount() == 4 and table.item(3, 2).text() == "東京湾（NA-000001）"
    dialog.unsettled_only.setChecked(True)
    # Not settled yet: in without an area (2026-12-07), told in the warning colour.
    assert [dialog.table.item(i, 1).text() for i in range(4)] == ["新規"] * 4 and dialog.table.item(1, 4).text() == "地名なし"
    assert dialog.summary.text() == "新規 4（注意 3 件）　一致しない地名 3 つは地名なし"
    # 東京湾口 → 東京湾 (an 別名 on importing); 不明な場所 → no area; 久里浜港 → a new area drawn on the map.
    table.selectRow(0)
    assert dialog.make_button.isEnabled() and dialog.link_button.isEnabled() and not dialog.reset_button.isEnabled()
    tokyo = dock.area_book().find_id("NA-000001")
    assert dialog.link_chosen(tokyo)
    assert wait_for(lambda: dialog.plan is not None and idle(dock))
    assert table.item(0, 2).text() == "→ 東京湾（NA-000001）　別名に追加" and dialog.table.item(0, 4).text().startswith("東京湾（紐付け変更）　35.3000")
    table.clearSelection()
    table.selectRow(2)
    dialog.none_button.click()
    assert wait_for(lambda: dialog.plan is not None and idle(dock))
    assert table.item(2, 2).text() == "地名なしで取り込み" and dialog.table.item(2, 4).text() == "地名なし　35.0000, 139.0000"
    table.clearSelection()
    table.selectRow(1)
    assert dialog.make_button.isEnabled()
    new = dialog.make_chosen()
    assert new.name.text() == "久里浜港" and new.use.currentText() == "地名" and not new.circle.isEnabled() and new.drawn.isChecked()
    new.make()
    assert new.problem.text() == "形なし（久里浜港）" and new.isVisible()
    new._drawn([[139.70, 35.21], [139.73, 35.21], [139.73, 35.24]])
    new.make()
    assert not new.isVisible()
    assert wait_for(lambda: dialog.plan is not None and idle(dock))
    assert table.item(1, 2).text() == "＋ 久里浜港（取り込みで作成）" and dialog.table.item(1, 4).text().startswith("久里浜港（取り込みで作成）")
    assert dialog.summary.text() == "新規 4" and fold.full_title() == "地名の対応"
    # Nothing was written by the tries.
    named = p.named_layer
    assert len(named.rows) == 2 and len(infos.rows) == 4
    assert dialog.run_import()
    assert wait_for(lambda: dialog.result is not None and idle(dock) and dock.focus is not None)
    assert dialog.summary.text() == "取り込み済み: 追加 4・更新 0・地名を作成 1・別名を追加 1"
    assert "地名: 久里浜港（NA-000003）" in dialog.notes.text() and "別名を追加: 東京湾 ← 東京湾口" in dialog.notes.text()
    made = named.rows[2]["attributes"]
    assert (made["NAME"], made["NAMED_AREA_ID"], made["AREA_USE"], made["NOTE"]) == ("久里浜港", "NA-000003", "地名", "参考情報の取り込みで作成")
    assert named.rows[0]["attributes"]["NAME_ALIAS"] == "東京湾口"
    by_title = {r["attributes"]["TITLE"]: r["attributes"] for r in infos.rows}
    assert by_title["湾口で作業"]["NAMED_AREA_ID"] == "NA-000001" and by_title["新しい岸壁"]["NAMED_AREA_ID"] == "NA-000003"
    assert not by_title["どこかの話"].get("NAMED_AREA_ID") and by_title["どこかの話"]["NOTE"] == "地名（未紐付け）: 不明な場所"
    # The file again: found by itself now (the new name, the 別名); the no-area choice stays while the window is open.
    assert wait_for(lambda: dock.area_book().find_id("NA-000003") is not None and not dock.area_book().loading)
    dialog.try_run()
    assert wait_for(lambda: dialog.plan is not None and idle(dock))
    assert [a.state for a in dialog.plan.areas] == ["found", "found", "no-area", "found"]
    assert dialog.summary.text() == "重複（スキップ） 4" and table.rowCount() == 1
    # 「元に戻す」: as the file writes it.
    table.selectRow(0)
    dialog.reset_button.click()
    assert wait_for(lambda: dialog.plan is not None and idle(dock))
    assert table.rowCount() == 1 and table.item(0, 2).text().startswith("✕ 見つからない")
    # The Python API: texts settled by a 管理番号 or a name (made an 別名 unless told not), or None for no area.
    other = tmp_path / "api.json"
    other.write_text(json.dumps({"infos": [{"title": "API 1", "time": "2026-11-21", "area": "相模の海"},
                                           {"title": "API 2", "time": "2026-11-21", "area": "どこか"},
                                           {"title": "API 3", "time": "2026-11-21", "area": "ないところ"}]}, ensure_ascii=False),
                     encoding="utf-8")
    r = p.api.import_reference_infos(str(other), areas={"相模の海": "相模湾", "どこか": None, "ないところ": "NA-999"})
    assert [(a["text"], a["state"], (a["area"] or {}).get("id"), a["alias"]) for a in r["areas"]] == [
        ("相模の海", "linked", "NA-000002", True), ("どこか", "no-area", None, False), ("ないところ", "missing", None, False)]
    assert r["rows"][0]["area"] == {"text": "相模の海", "how": "linked", "id": "NA-000002"}
    assert r["rows"][2]["warnings"] == ["地名「ないところ」が見つからない（対応の「NA-999」: 地名「NA-999」が見つからない）ため地名なし"]
    r = p.api.import_reference_infos(str(other), save=True, areas={"相模の海": "NA-000002", "どこか": None}, add_aliases=False)
    assert (r["added"], r["aliases"]) == (3, []) and named.rows[1]["attributes"].get("NAME_ALIAS") in (None, "")


def _iso(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_without_settings_the_dock_says_so(tmp_path, monkeypatch):
    QgsSettings().remove("mikage")
    path = tmp_path / "config.json"
    path.write_text("{}", encoding="utf-8")
    settings.set_config_source(str(path))
    iface = FakeIface()
    p = small_plugin(iface, Events, Images, Observations)
    p.initGui()
    try:
        dock = p.docks["SatObsReferences"]
        dock.show()
        assert "referenceInfo" in dock.note.text() and not dock.buttons["new"].isEnabled() and not dock.buttons["import"].isEnabled()
        assert not p.docks["SatObsEvents"].tabs.isTabVisible(p.docks["SatObsEvents"].reference_tab)
        assert p.api.observation_dock.reference_line.isHidden()
    finally:
        p.unload()
        QgsSettings().remove("mikage")


def test_an_info_saved_is_listed_at_once_and_its_form_opens_again_when_it_did_not_go(plugin, monkeypatch):
    """A slow server (tsudo 2026-11-28): 「保存」 closes the form now; 送信中 until saved; only it is put in the list."""
    import threading

    import mikage.ui.reference_dock as module
    from mikage.core.esri import EsriError
    from qgis.PyQt import sip

    p, iface, infos, links, tmp_path = plugin
    dock = p.docks["SatObsReferences"]
    dock.show()
    assert wait_for(lambda: dock.infos is not None and idle(dock))
    hold, reads, refuse = threading.Event(), [], []
    real_save, real_load = module.save_info, module.load_infos

    def slow(*a, **k):
        hold.wait(10)
        if refuse:
            raise EsriError(refuse.pop())
        return real_save(*a, **k)

    monkeypatch.setattr(module, "save_info", slow)
    monkeypatch.setattr(module, "load_infos", lambda *a, **k: reads.append(1) or real_load(*a, **k))
    n = len(dock.infos)
    form = dock.create()
    form.title_edit.setText("港内でクレーン設置")
    form._accept()
    assert sip.isdeleted(form) or not form.isVisible()
    assert len(dock.infos) == n + 1 and dock.chosen().title == "港内でクレーン設置"
    row = dock.shown.index(dock.chosen())
    assert dock.table.item(row, 1).text() == "港内でクレーン設置（送信中）" and not dock.buttons["edit"].isEnabled()
    hold.set()
    assert wait_for(lambda: not dock.sending and any(r["attributes"]["TITLE"] == "港内でクレーン設置" for r in infos.rows))
    assert dock.chosen().oid is not None and dock.buttons["edit"].isEnabled() and reads == []
    # Not saved: listed as it was, and the form open again as typed.
    hold.clear()
    refuse.append("ネットワーク")
    form = dock.create()
    form.title_edit.setText("別の情報")
    form._accept()
    hold.set()
    assert wait_for(lambda: dock._form is not None and "保存に失敗" in dock._form.problem.text())
    assert dock._form.title_edit.text() == "別の情報" and dock._form.windowTitle() == "新しい参考情報"
    assert len(dock.infos) == n + 1 and not dock.sending


def test_an_infos_level_is_chosen_from_its_tables_up_and_raises_the_screen(plugin):
    """機密区分 (2026-12-23): the form's list, the row's column, the band while the list shows it."""
    from mikage.core import classification
    from mikage.core.config import parse_config

    p, iface, infos, links, tmp_path = plugin
    dock = p.docks["SatObsReferences"]
    levels = parse_config({"classification": {"levels": [{"name": "低"}, {"name": "中", "mark": "中"}, {"name": "高", "mark": "高"}], "default": "中"}})[0]
    classification.use(levels.classification)
    try:
        dock.show()
        assert wait_for(lambda: dock.infos is not None and idle(dock))
        assert dock.create().level_select.count() == 0, "a layer without the column: no such row"
        infos.types["SECURITY_LEVEL"] = S
        dock.reload()
        assert wait_for(lambda: dock.keeps_level() and idle(dock))
        form = dock.create()
        assert [form.level_select.itemText(i) for i in range(form.level_select.count())] == ["中", "高"] and form.level_select.currentText() == "中"
        form.title_edit.setText("持出禁止の資料")
        form.level_select.setCurrentText("高")
        assert classification.screen().name == "中"
        form._accept()
        assert wait_for(lambda: any(r["attributes"].get("SECURITY_LEVEL") == "高" for r in infos.rows) and idle(dock))
        assert classification.screen().name == "高"
        dock.search.setText("岸壁")
        assert classification.screen().name == "中", "not in the list"
        dock.search.setText("")
        dock.hide()
        assert classification.screen().name == "中"
        dock.show()
        dock.choose(next(x.id for x in dock.shown if x.title == "持出禁止の資料"))
        assert dock.edit().level_select.currentText() == "高"
    finally:
        classification.use(None)


def test_an_infos_kinds_of_information_are_ticked(plugin):
    """情報の種類 (2026-12-24): its table's ticked and kept, any other by hand."""
    from mikage.core import classification
    from mikage.core.config import parse_config

    p, iface, infos, links, tmp_path = plugin
    dock = p.docks["SatObsReferences"]
    value = {"levels": [{"code": "S", "name": "秘密", "mark": "秘"}, {"code": "TS", "name": "極秘", "mark": "極秘"}],
             "categories": [{"code": "B", "name": "営業情報"}, {"code": "T", "name": "技術情報"}], "default": {"level": "S", "categories": ["B"]}}
    classification.use(parse_config({"classification": value})[0].classification)
    try:
        infos.types["SECURITY_LEVEL"] = S
        dock.show()
        assert wait_for(lambda: dock.infos is not None and dock.keeps_level() and idle(dock))
        assert dock.create().level_fields.boxes == {}, "a layer without the column"
        infos.types["SECURITY_CATEGORY"] = S
        dock.reload()
        assert wait_for(lambda: dock.keeps_category() and idle(dock))
        form = dock.create()
        assert {b.text(): (b.isChecked(), b.isEnabled()) for b in form.level_fields.boxes.values()} == {"営業情報": (True, False), "技術情報": (False, True)}
        form.title_edit.setText("図面")
        form.level_fields.boxes["T"].setChecked(True)
        form._accept()
        assert wait_for(lambda: any(r["attributes"].get("SECURITY_CATEGORY") == "B,T" for r in infos.rows) and idle(dock))
        assert classification.screen().name == "秘密・営業情報・技術情報"
    finally:
        classification.use(None)
