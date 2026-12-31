"""
The 「建物」 dock (建物台帳, tsudo 2026-11-29: 「ミカゲとして汎用的に建物を管理
したい」): the buildings in the map's view with their use (the named areas'
categories), state and heights, their changes, a value edited by hand (kept
from imports, written to the change table), put back to its source's value,
a building drawn on the map, its outline drawn again, deleted, one chosen by
a click, the search, and the buttons only for 計画担当・判読担当.
"""
import json
from dataclasses import replace
from datetime import date

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsCoordinateReferenceSystem, QgsProject, QgsRectangle, QgsSettings  # noqa: E402

from mikage.core import buildings as bl  # noqa: E402
from mikage.core.esri import EsriClient, UnreachableError  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.features.buildings import Buildings  # noqa: E402
from mikage.features.images import Images  # noqa: E402
from mikage.features.plan import Plan  # noqa: E402
from mikage.qgis_io import geometry, qsettings, settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.building_fakes import REST, _types, add_building_layers, buildings_config  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.ui.more_menu import wanted  # noqa: E402

AREAS = "https://example.com/arcgis/rest/services/Alerts/FeatureServer/3"
CATEGORIES = "https://example.com/arcgis/rest/services/Alerts/FeatureServer/5"
S = "esriFieldTypeString"


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    monkeypatch.setenv("USERNAME", "田中")
    fake = FakeEsri()
    add_building_layers(fake)
    fake.add_layer(AREAS, FakeLayer({"NAME": S, "KIND": S, "NAMED_AREA_ID": S, "ACTIVE": "esriFieldTypeSmallInteger", "AREA_USE": S},
                                    "esriGeometryPolygon"))
    fake.layers[AREAS].add({"NAME": "横須賀本港", "KIND": "港湾", "NAMED_AREA_ID": "NA-000102", "ACTIVE": 1, "AREA_USE": "両方"},
                           {"rings": [sample._sight_ring(-200, -200, 200, 200)]})
    cats = fake.add_layer(CATEGORIES, FakeLayer(_types(sample.AREA_CATEGORY_FIELDS), "esriGeometryNone"))
    for i, n, ne, parent, order, color in sample.AREA_CATEGORIES:
        cats.add({"CATEGORY_ID": i, "CATEGORY_NAME": n, "CATEGORY_NAME_EN": ne, "PARENT_ID": parent or None, "SORT_ORDER": order,
                  "COLOR": color, "ACTIVE": 1})
    config = {"cloudForecast": False, "namedAreas": {"url": AREAS, "categories": CATEGORIES}, **buildings_config()}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    iface = FakeIface()
    p = small_plugin(iface, Images, Plan, Buildings)
    p.initGui()
    for dock in p.docks.values():
        dock.hide()
    assert p.api.problems == [], p.api.problems
    canvas = iface.canvas
    canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:4326"))
    w, s = sample._sight_at(-150, -150)
    e, n = sample._sight_at(150, 150)
    canvas.setExtent(QgsRectangle(w, s, e, n))
    yield p, fake, iface
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def idle(dock, ms=15000):
    assert wait_for(lambda: dock.read_task is None and not dock._tasks and not dock._move_timer.isActive(), ms), dock.status.text()


def rows(fake, n):
    return fake.layers[f"{REST}/{n}"].rows


def ledger_row(fake, bid):
    return next(r["attributes"] for r in rows(fake, 2) if r["attributes"]["BUILDING_ID"] == bid)


def open_dock(p):
    dock = p.docks["SatObsBuildings"]
    dock.show()
    idle(dock)
    book = dock.area_book()
    assert wait_for(lambda: book.list is not None), dock.status.text()
    dock.render()
    return dock


def test_the_buildings_in_view_their_use_state_and_changes(plugin):
    p, fake, iface = plugin
    dock = open_dock(p)
    assert [b.id for b in dock.shown] == ["BLD-0001", "BLD-0003", "BLD-0002"]
    table = [[dock.table.item(i, j).text() for j in range(dock.table.columnCount())] for i in range(dock.table.rowCount())]
    assert table[0] == ["倉庫（サンプル）", "倉庫", "使用中", "10 m（軒 9 m）", "2", "BLD-0001"]
    # The outlines on the map by their state.
    assert dock.bands[bl.IN_USE].numberOfVertices() > 0
    # The neighbour: its height edited by hand (kept from imports), its change and its named area.
    dock.choose("BLD-0002")
    idle(dock)
    text = dock.detail.text()
    assert "用途: 建物" in text and "高さ: 12 m（画像の影から（モック））" in text and "手動で編集した項目: 高さ（取り込みで上書きしない）" in text
    # Its named area: in the box 「地域」 (2026-12-03; no longer a line of the details).
    assert "地名:" not in text
    assert [dock.area_field.list.item(i).text() for i in range(dock.area_field.list.count())] == ["横須賀本港（隣接）"]
    assert dock.history.rowCount() == 1
    assert [dock.history.item(0, j).text() for j in range(1, 6)] == ["高さ", "9", "12", "画像の影から（モック）", "モック"]
    # The warehouse's opening.
    dock.choose("BLD-0001")
    idle(dock)
    assert "開口部: 倉庫の東の軒下（開）" in dock.detail.text()
    # The state chosen: only those.
    dock.state_filter.setCurrentIndex(dock.state_filter.findData(bl.DEMOLISHED))
    assert dock.shown == [] and dock.empty.shown_text() == "該当する建物なし（全 3 件）。絞り込み中: 状態「解体済み」"
    dock.state_filter.setCurrentIndex(0)
    assert dock.empty.shown_text() == ""
    # The words filter those in view; Enter searches the ledger (「地図の範囲」 off).
    dock.search.setText("格納庫")
    assert [b.id for b in dock.shown] == ["BLD-0003"]
    dock.search.setText("隣")
    dock.find()
    idle(dock)
    assert not dock.in_view.isChecked() and [b.id for b in dock.shown] == ["BLD-0002"] and dock.listed_for == ("search", "隣")
    dock.search.clear()
    dock.in_view.setChecked(True)
    idle(dock)
    assert len(dock.shown) == 3
    # Too wide a view: none read, said why in the list (tsudo 2026-12-28), not at the foot too.
    iface.canvas.setExtent(QgsRectangle(139.0, 35.0, 140.0, 35.6))
    dock.reload()
    idle(dock)
    assert dock.shown == [] and dock.empty.shown_text().startswith("地図を拡大すると建物を表示（幅 ") and dock.status.text() == ""


def test_the_empty_list_says_why(plugin, monkeypatch):
    """「最新を取得」が必要・絞り込み・オフラインなど: in the list itself, for each way it can be empty (tsudo 2026-12-28)."""
    p, fake, iface = plugin
    dock = open_dock(p)
    here = iface.canvas.extent()
    # Nobody's buildings around.
    iface.canvas.setExtent(QgsRectangle(150.0, 30.0, 150.005, 30.005))
    dock.reload()
    assert dock.empty.shown_text() == ""  # those read before stay till the answer
    idle(dock)
    assert dock.empty.shown_text() == "地図の範囲に建物なし（名前か ID で検索する場合は「地図の範囲」を外す）"
    # 「地図の範囲」 off: what to type, then what was not found.
    dock.in_view.setChecked(False)
    assert dock.empty.shown_text() == "建物名か ID を入力して Enter（台帳を検索）" and dock.status.text() == ""
    dock.search.setText("どこにもない")
    dock.find()
    assert dock.empty.shown_text() == "建物を取得中…"
    idle(dock)
    assert dock.empty.shown_text() == "「どこにもない」に該当する建物なし（台帳の建物名・ID を検索）"
    # The server out of reach: the reason in the list, with its code also at the foot (a click there opens the help).
    monkeypatch.setattr(bl, "search_buildings", lambda *_a, **_k: (_ for _ in ()).throw(UnreachableError(code="E107")))
    dock.find()
    idle(dock)
    assert dock.empty.shown_text() == "建物の取得に失敗: オフライン中で控えなし［E107］（接続の回復後に「最新を取得」）"
    assert "［E107］" in dock.status.text()
    # Back in view: the rows, nothing over them.
    dock.search.clear()
    iface.canvas.setExtent(here)
    dock.in_view.setChecked(True)
    idle(dock)
    assert len(dock.shown) == 3 and dock.empty.shown_text() == ""
    # A blank map (a new project).
    dock.buildings = []
    monkeypatch.setattr(dock, "_view_box", lambda: None)
    dock.reload()
    assert dock.empty.shown_text() == "地図に表示中のものなし（画像かレイヤーを開くと、範囲の建物を表示）"


def test_a_view_moved_while_reading_is_not_filled_with_what_was_read_before(plugin):
    p, _fake, iface = plugin
    dock = open_dock(p)
    dock.reload()
    assert dock.read_task is not None
    iface.canvas.setExtent(QgsRectangle(139.0, 35.0, 140.0, 35.6))
    dock.reload()  # too wide: nothing to read, the reading under way of the place before
    idle(dock)
    assert dock.shown == [] and dock.empty.shown_text().startswith("地図を拡大すると建物を表示")


def test_a_uses_id_changed_goes_to_the_buildings_listed(plugin):
    """2026-12-28: 「地域・建物のカテゴリー」 gave the areas the new id, not the buildings: their 用途 was nowhere."""
    p, fake, _iface = plugin
    dock = open_dock(p)
    book = p.org_areas
    book.want()
    assert wait_for(lambda: book.list is not None and not book.loading)
    use = next(c for c in book.categories if c.id == "WAREHOUSE")
    got = []
    book.save_category(replace(use, id="DEPOT"), use, lambda saved, moved: got.append(moved), got.append)
    assert wait_for(lambda: got) and got == [[("建物", 1)]]
    assert ledger_row(fake, "BLD-0001")["CATEGORY_ID"] == "DEPOT"
    assert wait_for(lambda: next((b.category for b in dock.buildings if b.id == "BLD-0001"), "") == "DEPOT")
    # One only a building has is not deleted.
    gone = []
    book.delete_categories([c for c in book.categories if c.id == "DEPOT"], lambda *a: gone.append(a), gone.append)
    assert wait_for(lambda: gone) and gone[0][0] == [] and "建物 1 件があるので削除不可" in gone[0][1][0]


def test_a_value_edited_by_hand_is_marked_kept_and_put_back(plugin):
    p, fake, iface = plugin
    dock = open_dock(p)
    dock.choose("BLD-0001")
    idle(dock)
    form = dock.edit()
    assert form is not None and form.category.currentData() == "WAREHOUSE"
    # The use offered as the named areas' categories, in their tree.
    assert [form.category.itemText(i) for i in range(form.category.count())][:3] == ["", "港湾", "　軍港"]
    form.height_edit.setText("11.5")
    form.state.setCurrentIndex(form.state.findData(bl.BUILDING_UP))
    assert form.has_state_date.isChecked()
    form.source_edit.setText("画像 2026-11-28 の判読")
    form.image_edit.setText("IMG-1")
    form._accept()
    idle(dock)
    row = ledger_row(fake, "BLD-0001")
    assert row["HEIGHT_M"] == 11.5 and row["BUILDING_STATE"] == "建設中"
    assert set(bl.manual_names(row["MANUAL_FIELDS"])) == {"HEIGHT_M", "BUILDING_STATE", "STATE_DATE"}
    changes = [r["attributes"] for r in rows(fake, 5) if r["attributes"]["BUILDING_ID"] == "BLD-0001"]
    assert sorted((c["FIELD_NAME"], c["OLD_VALUE"] or "", c["NEW_VALUE"][:4]) for c in changes) == [
        ("BUILDING_STATE", "使用中", "建設中"), ("HEIGHT_M", "10", "11.5"), ("STATE_DATE", "", str(date.today().year))]
    assert {c["CHANGE_SOURCE"] for c in changes} == {"画像 2026-11-28 の判読"} and {c["IMAGE_ID"] for c in changes} == {"IMG-1"}
    assert "変更の記録 3 件" in dock.status.text() and dock.history.rowCount() == 3
    assert dock.bands[bl.BUILDING_UP].numberOfVertices() > 0
    # The next form starts with what it was seen on.
    assert dock.last_source == "画像 2026-11-28 の判読"
    # The height put back to its source's value (the value before the first hand change): not marked any more.
    dock.revert("HEIGHT_M", confirm=False)
    idle(dock)
    row = ledger_row(fake, "BLD-0001")
    assert row["HEIGHT_M"] == 10.0 and "HEIGHT_M" not in bl.manual_names(row["MANUAL_FIELDS"])
    last = rows(fake, 5)[-1]["attributes"]
    assert (last["FIELD_NAME"], last["OLD_VALUE"], last["NEW_VALUE"], last["CHANGE_SOURCE"]) == ("HEIGHT_M", "11.5", "10", bl.REVERT_SOURCE)
    # The sample's neighbour: back to the value its change row kept (9 m).
    dock.choose("BLD-0002")
    idle(dock)
    menu = dock.offer_revert()
    assert menu is not None and [a.text() for a in menu.actions()] == ["高さ"]
    menu.close()
    dock.revert("HEIGHT_M", confirm=False)
    idle(dock)
    assert ledger_row(fake, "BLD-0002")["HEIGHT_M"] == 9.0 and not ledger_row(fake, "BLD-0002")["MANUAL_FIELDS"]


def test_a_building_drawn_drawn_again_and_deleted(plugin):
    p, fake, iface = plugin
    dock = open_dock(p)
    before = len(rows(fake, 2))
    dock.create()
    assert dock.draw_tool is not None
    # The map moved meanwhile (the buildings in view read again): the line goes on saying how to draw.
    dock.reload()
    idle(dock)
    assert dock.status.text().startswith("地図で外形を描く")
    corners = [sample._sight_at(x, y) for x, y in ((80, 40), (80, 60), (110, 60), (110, 40))]
    dock.draw_tool._drawn([list(c) for c in corners])
    form = dock._form
    assert form is not None and form.before is None and form.building.id.startswith("BLD-") and form.outline_label.text().startswith("面積 60")
    assert wait_for(lambda: dock.draw_tool is None)
    form.name_edit.setText("新しい倉庫")
    form.category.setCurrentIndex(form.category.findData("WAREHOUSE"))
    form.height_edit.setText("x")
    form._accept()
    assert "高さは数で入力" in form.problem.text()
    form.height_edit.setText("8")
    form._accept()
    idle(dock)
    assert len(rows(fake, 2)) == before + 1
    new = rows(fake, 2)[-1]
    a = new["attributes"]
    assert (a["BUILDING_NAME"], a["CATEGORY_ID"], a["BUILDING_STATE"], a["HEIGHT_M"], a["SOURCE"]) == ("新しい倉庫", "WAREHOUSE", "使用中", 8.0, "手入力")
    assert new["geometry"]["rings"] and dock.chosen().id == a["BUILDING_ID"]
    added = rows(fake, 5)[-1]["attributes"]
    assert (added["BUILDING_ID"], added["FIELD_NAME"], added["NEW_VALUE"]) == (a["BUILDING_ID"], "ADDED", "新しい倉庫")
    # Its outline drawn again: the one before kept with the change.
    dock.redraw()
    wider = [sample._sight_at(x, y) for x, y in ((80, 40), (80, 70), (110, 70), (110, 40))]
    dock.draw_tool._drawn([list(c) for c in wider])
    form = dock._form
    assert form.before is not None and form.outline_label.text().startswith("面積 90")
    form._accept()
    idle(dock)
    shape = rows(fake, 5)[-1]
    assert shape["attributes"]["FIELD_NAME"] == "SHAPE" and shape["geometry"]["rings"]
    assert "SHAPE" in bl.manual_names(ledger_row(fake, a["BUILDING_ID"])["MANUAL_FIELDS"])
    # Deleted: its name and outline kept in the change table.
    dock.delete(confirm=False)
    idle(dock)
    assert len(rows(fake, 2)) == before and a["BUILDING_ID"] not in [b.id for b in dock.shown]
    gone = rows(fake, 5)[-1]
    assert (gone["attributes"]["FIELD_NAME"], gone["attributes"]["OLD_VALUE"]) == ("DELETED", "新しい倉庫") and gone["geometry"]["rings"]


def test_a_click_the_map_menu_and_the_sight_dock_choose_a_building(plugin):
    p, fake, iface = plugin
    dock = open_dock(p)
    # Inside the hangar.
    dock.building_at(*sample._sight_at(0, -50))
    idle(dock)
    assert dock.chosen().id == "BLD-0003"
    # Far from the buildings in view: asked of the ledger, nothing there.
    dock.building_at(*sample._sight_at(3000, 3000))
    idle(dock)
    assert "ここに建物なし" in dock.status.text()
    # 見通し's 「建物ドックで開く」: the building holding its point.
    sight = p.docks["SatObsSight"]
    assert sight.open_building is not None
    dock.choose("BLD-0003")
    sight.open_building("BLD-0001")
    assert dock.chosen().id == "BLD-0001"


def test_a_click_off_the_earth_is_said(plugin, monkeypatch):
    """2026-12-28: a UTM map shows places with no latitude nor longitude; a click there was a Python error."""
    from qgis.core import QgsCoordinateReferenceSystem, QgsPointXY

    p, _fake, iface = plugin
    dock = open_dock(p)
    settings = iface.canvas.mapSettings()
    settings.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:32654"))
    monkeypatch.setattr(iface.canvas, "mapSettings", lambda: settings)
    dock._picked(QgsPointXY(5e7, 5e7), None)
    assert "では位置の読み込み不可の場所" in dock.status.text()
    # A map showing nothing yet (a new project): a pixel is a degree there, no place either.
    monkeypatch.setattr(geometry, "shows_nothing", lambda _canvas: True)
    dock._picked(QgsPointXY(138, -20), None)
    assert dock.status.text() == "地図に表示中のものなし（画像かレイヤーを開くと指定可能）"


def test_only_those_who_edit_see_the_buttons(plugin):
    p, fake, iface = plugin
    dock = open_dock(p)
    dock.set_allows(lambda feature: feature != bl.EDIT)
    dock.roles_changed()
    assert not dock.buttons["new"].isVisibleTo(dock) and not dock.buttons["edit"].isVisibleTo(dock)
    assert dock.buttons["zoom"].isVisibleTo(dock) and wanted(dock.buttons["pick"])
    dock.choose("BLD-0001")
    assert dock.edit() is None and "計画" in dock.status.text()
