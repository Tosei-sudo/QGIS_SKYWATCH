"""
組織台帳 in QGIS (tsudo, 2026-11-30): the 「組織」 dock (the tree, an
organisation added under another and saved, one with links not deleted but
made 今はない, the items linked to it by kind, those of the organisations
under it, opened in their docks) and an item's 「組織」 field (建物・イベント・
参考情報・共有の関心地域: linked, its dates changed, taken off).
"""
import json
import time

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsSettings  # noqa: E402
from dataclasses import replace  # noqa: E402

from qgis.PyQt.QtCore import QDate  # noqa: E402
from qgis.PyQt.QtGui import QColor  # noqa: E402
from qgis.PyQt.QtWidgets import QApplication, QHeaderView  # noqa: E402

from mikage.core.esri import EsriClient  # noqa: E402
from mikage.core.organizations import BUILDING, EVENT, NAMED_AREA, REFERENCE  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.features.buildings import Buildings  # noqa: E402
from mikage.features.events import Events  # noqa: E402
from mikage.features.images import Images  # noqa: E402
from mikage.features.organizations import Organizations  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.building_fakes import _types, add_building_layers, buildings_config  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, shown_tip, wait_for  # noqa: E402
from mikage.ui.org_widgets import FAINT_COLOR, OrgPickDialog  # noqa: E402
from mikage.ui.more_menu import wanted  # noqa: E402

ORGS = "https://example.com/arcgis/rest/services/Organizations/FeatureServer/0"
LINKS = "https://example.com/arcgis/rest/services/Organizations/FeatureServer/1"
AREAS = "https://example.com/arcgis/rest/services/Alerts/FeatureServer/3"
EVENTS = "https://example.com/arcgis/rest/services/Events/FeatureServer/0"
EVENT_LINKS = "https://example.com/arcgis/rest/services/Events/FeatureServer/1"
INFOS = "https://example.com/arcgis/rest/services/Events/FeatureServer/2"
INFO_LINKS = "https://example.com/arcgis/rest/services/Events/FeatureServer/3"
S, T = "esriFieldTypeString", "esriFieldTypeDate"
NOW = 1_764_000_000_000


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    monkeypatch.setenv("USERNAME", "田中")
    fake = FakeEsri()
    add_building_layers(fake)
    orgs = fake.add_layer(ORGS, FakeLayer(_types(sample.ORG_FIELDS), ""))
    for i, n, ne, k, a, parent, kind, c, o, note in sample.ORGANIZATIONS:
        orgs.add({"ORG_ID": i, "ORG_NAME": n, "ORG_NAME_EN": ne, "NAME_KANA": k, "NAME_ALIAS": a or None, "PARENT_ID": parent or None,
                  "ORG_KIND": kind, "COUNTRY_CODE": c, "ACTIVE": 1, "SORT_ORDER": o, "NOTE": note or None})
    links = fake.add_layer(LINKS, FakeLayer(_types(sample.ORG_LINK_FIELDS), ""))
    for f in sample.org_links(NOW):
        links.add(dict(f["attributes"]))
    areas = fake.add_layer(AREAS, FakeLayer({"NAME": S, "KIND": S, "NAMED_AREA_ID": S, "ACTIVE": "esriFieldTypeSmallInteger",
                                             "AREA_USE": S}, "esriGeometryPolygon"))
    areas.add({"NAME": "横須賀本港", "KIND": "施設", "NAMED_AREA_ID": "NA-000102", "ACTIVE": 1, "AREA_USE": "両方"},
              {"rings": [sample._box_ring((139.735, 35.285, 139.765, 35.315))]})
    events = fake.add_layer(EVENTS, FakeLayer({"EVENT_ID": S, "EVENT_NAME": S, "EVENT_KIND": S, "STATUS": S, "START_AT": T, "END_AT": T,
                                               "NOTE": S}, "esriGeometryPolygon"))
    events.add({"EVENT_ID": "EV-1", "EVENT_NAME": "台風 12 号", "STATUS": "対応中"}, None)
    fake.add_layer(EVENT_LINKS, FakeLayer({"EVENT_ID": S, "ITEM_TYPE": S, "ITEM_ID": S, "ITEM_LABEL": S, "ITEM_TIME": T, "SOURCE": S,
                                           "NOTE": S, "CREATED_USER": S, "CREATED_DATE": T}, ""))
    infos = fake.add_layer(INFOS, FakeLayer({"INFO_ID": S, "TITLE": S, "INFO_TIME": T, "SOURCE": S, "RELIABILITY": S, "CREATED_USER": S,
                                             "CREATED_DATE": T}, "esriGeometryPoint"))
    infos.add({"INFO_ID": "REF-1", "TITLE": "第1支援群の発表", "INFO_TIME": int(time.time() * 1000) - 3_600_000, "SOURCE": "〇〇新聞"},
              {"x": 139.75, "y": 35.3})
    fake.add_layer(INFO_LINKS, FakeLayer({"INFO_ID": S, "ITEM_TYPE": S, "ITEM_ID": S, "LABEL": S, "CREATED_USER": S, "CREATED_DATE": T}, ""))
    config = {"cloudForecast": False, "namedAreas": {"url": AREAS}, **buildings_config(),
              "events": {"layer": EVENTS, "links": EVENT_LINKS}, "referenceInfo": {"layer": INFOS, "links": INFO_LINKS},
              "organizations": {"url": ORGS, "links": LINKS}}
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    iface = FakeIface()
    p = small_plugin(iface, Images, Events, Buildings, Organizations)
    p.initGui()
    for dock in p.docks.values():
        dock.hide()
    assert p.api.problems == [], p.api.problems
    yield p, fake, iface
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def read(p):
    ledger = p.org_ledger
    ledger.load()
    assert wait_for(lambda: ledger.book is not None and not ledger.loading), ledger.failure
    return ledger


def org_dock(p, org_id=""):
    dock = p.docks["SatObsOrganizations"]
    read(p)
    dock.show()
    if org_id:
        dock.show_org(org_id)
    return dock


def names(tree):
    out = []

    def walk(item, depth):
        out.append(("  " * depth) + item.text(0))
        for i in range(item.childCount()):
            walk(item.child(i), depth + 1)

    for i in range(tree.topLevelItemCount()):
        walk(tree.topLevelItem(i), 0)
    return out


def test_the_tree_and_an_organisation_added_under_another(plugin):
    p, fake, _iface = plugin
    dock = org_dock(p)
    assert names(dock.tree) == ["サンプル海軍", "  第1支援群", "  第2支援群", "サンプル造船"]
    # None chosen: what to do, nothing to type in.
    assert dock.form_hint.isVisibleTo(dock) and not dock.form.isEnabled() and not dock.save_button.isEnabled()
    dock.search.setText("2sg")
    assert names(dock.tree) == ["サンプル海軍", "  第2支援群"]
    dock.search.clear()
    dock.show_org("ORG-SAMPLE02")
    assert dock.chosen().id == "ORG-SAMPLE02" and dock.form.name.text() == "第1支援群"
    dock.below.setChecked(True)
    assert dock.links.topLevelItemCount() > 0
    dock.create(below=True)
    assert dock.form.parent_text.text() == "第1支援群（サンプル海軍）"
    assert dock.links.topLevelItemCount() == 0  # a new one has none linked yet
    dock.below.setChecked(False)
    assert not dock.form_hint.isVisibleTo(dock) and dock.form.isEnabled() and dock.form_box.title() == "新しい組織"
    # Its kind and country from the one above.
    assert (dock.form.kind.currentText(), dock.form._country_value()) == ("軍", "JP")
    dock.form.name.setText("第11隊")
    dock.form.aliases.setText("11D、第十一隊")
    dock.form.kind.setCurrentText("軍")
    dock.save()
    assert wait_for(lambda: len(fake.layers[ORGS].rows) == 5)
    a = fake.layers[ORGS].rows[-1]["attributes"]
    assert (a["ORG_NAME"], a["PARENT_ID"], a["NAME_ALIAS"], a["ORG_KIND"], a["ACTIVE"]) == ("第11隊", "ORG-SAMPLE02", "11D, 第十一隊", "軍", 1)
    assert a["ORG_ID"].startswith("ORG-")
    assert wait_for(lambda: dock.chosen() is not None and dock.chosen().name == "第11隊")
    assert "    第11隊" in names(dock.tree)
    # The picker's button says what it does.
    picker = OrgPickDialog(p.org_ledger, dock, "上位の組織を選ぶ")
    assert picker.buttons.button(picker.buttons.StandardButton.Ok).text() == "選択"
    picker.reject()
    # A parent cannot be the organisation itself or one under it.
    dock.show_org("ORG-SAMPLE01")
    dock.form.set_parent("ORG-SAMPLE02")
    assert dock.form.problems() == ["上位に自分の下の組織は選択不可"]


def test_a_settings_file_read_again_does_not_leave_the_open_dock_waiting(plugin):
    """2026-12-28: 練習モード begun or ended, or the portal's settings taken, left the open dock at 「組織台帳を取得中…」."""
    p, _fake, _iface = plugin
    dock = org_dock(p)
    before = names(dock.tree)
    assert before
    p.context.reload()
    assert dock.status.text() == "組織台帳を取得中…" == dock.empty.shown_text()
    assert wait_for(lambda: names(dock.tree) == before, 10000), dock.status.text()
    # Open since QGIS started, before the settings file said where the ledger is.
    config, p.context.config = p.context.config, replace(p.context.config, organizations=None)
    p.context.configChanged.emit()
    assert wait_for(lambda: not p.org_ledger.loading, 10000) and p.org_ledger.book is None
    assert dock.empty.shown_text() == "組織台帳は使用不可（管理者に連絡: organizations）"
    p.context.config = config
    p.context.configChanged.emit()
    assert wait_for(lambda: names(dock.tree) == before, 10000), dock.status.text()


def test_the_dock_keeps_what_is_typed_and_says_what_it_shows(plugin):
    """見た目の点検 (2026-11-30): a search kept the form, counts what it found, the ancestors greyed, names in full."""
    p, fake, _iface = plugin
    dock = org_dock(p, "ORG-SAMPLE02")
    assert dock.tree.header().sectionResizeMode(0) == QHeaderView.ResizeMode.ResizeToContents
    assert dock.status.text() == "4 組織"
    dock.form.name.setText("第1支援群（改）")
    dock.search.setText("2sg")
    assert dock.form.name.text() == "第1支援群（改）" and dock.status.text() == "1 組織が該当（全 4 組織）"
    navy = dock.tree.topLevelItem(0)
    assert navy.text(0) == "サンプル海軍" and navy.foreground(0).color() == QColor(FAINT_COLOR)
    assert navy.child(0).foreground(0).color() != QColor(FAINT_COLOR)
    dock.search.setText("該当なし")
    assert dock.status.text() == "該当する組織なし（全 4 組織）"
    assert dock.empty.shown_text() == "該当する組織なし（全 4 件）。絞り込み中: 「該当なし」"  # in the list too (tsudo 2026-12-28)
    dock.search.clear()
    assert dock.empty.shown_text() == ""
    assert dock.chosen().id == "ORG-SAMPLE02" and dock.form.name.text() == "第1支援群（改）"
    # A reading that failed is said.
    fake.fail_next = {"error": {"code": 500, "message": "busy"}}
    p.org_ledger.load()
    assert wait_for(lambda: not p.org_ledger.loading)
    assert "最新を取得できなかった" in dock.status.text() and dock.form.name.text() == "第1支援群（改）"
    # A long name's title shortened, the whole of it on hovering; a problem said beside 保存.
    long = replace(p.org_ledger.book.find("ORG-SAMPLE02"), name="第123特別任務混成航空支援群司令部付属整備補給隊")
    dock._show_form(long)
    assert dock.form_box.title().endswith("…」") and dock.form_box.toolTip() == long.name
    dock.create()
    dock.save()
    assert dock.form_status.isVisibleTo(dock) and dock.form_status.text() == "名前が必要"


def test_what_is_typed_while_another_is_saved_stays(plugin, monkeypatch):
    """2026-12-28: on a slow server the answer put the saved organisation back in the form, the one opened meanwhile gone."""
    p, fake, _iface = plugin
    dock = org_dock(p, "ORG-SAMPLE02")
    ledger, waiting = p.org_ledger, []
    save = ledger.save_org
    monkeypatch.setattr(ledger, "save_org", lambda *a, **k: waiting.append((a, k)))

    def answer():
        a, k = waiting.pop()
        got = []
        save(a[0], lambda o: (a[1](o), got.append(o)), a[2], *a[3:], **k)
        assert wait_for(lambda: got)

    dock.form.note.setPlainText("保存する")
    dock.save()
    dock.show_org("ORG-SAMPLE03")
    dock.form.name.setText("第2支援群（入力の途中）")
    answer()
    assert dock._form_id == "ORG-SAMPLE03" and dock.form.name.text() == "第2支援群（入力の途中）"
    assert dock.chosen().id == "ORG-SAMPLE03" and dock.save_button.isEnabled()
    assert dock.status.text() == "「第1支援群」を保存"
    # Typed on in the same one: kept, and saved against what was saved.
    dock.save()
    dock.form.note.setPlainText("保存中に入力")
    answer()
    assert dock.form.note.toPlainText() == "保存中に入力" and dock.form.edited()
    assert dock.form_status.text() == "「第2支援群（入力の途中）」を保存（そのあとの入力は未保存）"
    # A new one typed on while it was added: saved again, it is the same one.
    dock.create()
    dock.form.name.setText("新しい隊")
    dock.save()
    dock.form.name.setText("新しい隊（改）")
    answer()
    dock.save()
    answer()
    rows = fake.layers[ORGS].rows
    assert len(rows) == 5 and rows[-1]["attributes"]["ORG_NAME"] == "新しい隊（改）" and dock.form_box.title() == "組織「新しい隊（改）」"


def test_an_order_not_a_number_is_said_and_a_large_one_kept(plugin):
    p, fake, _iface = plugin
    fake.layers[ORGS].rows[1]["attributes"]["SORT_ORDER"] = 1234567
    dock = org_dock(p, "ORG-SAMPLE02")
    assert dock.form.order.text() == "1234567" and not dock.form.edited()
    for wrong in ("一番上", "nan", "1e999"):
        dock.form.order.setText(wrong)
        dock.save()
        assert dock.form_status.text() == "表示順は数で指定"
    assert fake.layers[ORGS].rows[1]["attributes"]["SORT_ORDER"] == 1234567


def test_one_used_by_someone_since_is_not_deleted_and_the_tree_read_again(plugin):
    p, fake, _iface = plugin
    fake.layers[ORGS].add({"ORG_ID": "ORG-FREE", "ORG_NAME": "第3支援群", "ACTIVE": 1})
    dock = org_dock(p, "ORG-FREE")
    fake.layers[ORGS].add({"ORG_ID": "ORG-NEW", "ORG_NAME": "第21隊", "PARENT_ID": "ORG-FREE", "ACTIVE": 1})
    dock.delete(confirm=False)
    assert wait_for(lambda: "  第21隊" in names(dock.tree))
    assert dock.status.text().startswith("「第3支援群」は下に 1 組織あるため削除不可（ほかの人が追加）")
    assert len(fake.layers[ORGS].rows) == 6 and fake.layers[ORGS].rows[4]["attributes"]["ACTIVE"] == 1


def test_one_with_links_is_made_inactive_not_deleted(plugin):
    p, fake, _iface = plugin
    dock = org_dock(p, "ORG-SAMPLE04")
    dock.delete(confirm=False)
    rows = lambda: fake.layers[ORGS].rows  # noqa: E731 (an update writes a new list)
    assert wait_for(lambda: rows()[3]["attributes"]["ACTIVE"] == 0) and len(rows()) == 4
    assert wait_for(lambda: "サンプル造船" not in names(dock.tree))
    # Its form (kept, nothing typed) as it is now: 有効 off.
    assert dock.form.name.text() == "サンプル造船" and not dock.form.active.isChecked()
    dock.all.setChecked(True)
    assert "サンプル造船（廃止）" in names(dock.tree)
    # One with nothing linked nor under it: deleted.
    dock.create()
    dock.form.name.setText("消す組織")
    dock.save()
    assert wait_for(lambda: len(rows()) == 5 and dock.chosen() is not None and dock.chosen().name == "消す組織")
    dock.delete(confirm=False)
    assert wait_for(lambda: len(rows()) == 4)


def test_the_items_linked_by_kind_and_those_below(plugin):
    p, _fake, _iface = plugin
    dock = org_dock(p, "ORG-SAMPLE01")
    assert dock.links.topLevelItemCount() == 0
    dock.below.setChecked(True)
    groups = [dock.links.topLevelItem(i).text(0) for i in range(dock.links.topLevelItemCount())]
    assert groups == ["既知の個体（1）", "地名（1）", "建物（1）"]
    building = dock.links.topLevelItem(2).child(0)
    assert building.text(0) == "倉庫（サンプル）" and building.text(1) == "使用" and building.text(2) == "第1支援群（サンプル海軍）"
    # Opened in 「建物」.
    assert dock.open_item(building)
    buildings = p.docks["SatObsBuildings"]
    assert wait_for(lambda: buildings.chosen() is not None and buildings.chosen().id == "BLD-0001", 15000)
    # The ended link of サンプル造船 (none here: its start only) and the past ones shown on asking.
    dock.show_org("ORG-SAMPLE04")
    assert dock.links.topLevelItem(0).text(0) == "既知の個体（1）"


def test_an_items_field_links_changes_and_takes_off(plugin):
    p, fake, _iface = plugin
    read(p)
    buildings = p.docks["SatObsBuildings"]
    buildings.show()
    buildings.show_building("BLD-0001")
    assert wait_for(lambda: buildings.chosen() is not None and buildings.chosen().id == "BLD-0001", 15000)
    field = buildings.org_field
    assert buildings.org_box.isVisibleTo(buildings) and field.list.count() == 1
    # As high as its one row, no blank line under it.
    assert not field.text.isVisibleTo(field) and field.list.height() < 2 * field.list.sizeHintForRow(0)
    assert field.list.item(0).text() == "第1支援群（サンプル海軍）・使用"
    # A long row wrapped is shown whole, no scroll bar.
    field.list.item(0).setText("第123特別任務混成航空支援群司令部付属整備補給隊・" * 6)
    field._fit_list()
    QApplication.processEvents()
    assert field.list.visualItemRect(field.list.item(0)).height() > 2 * field.list.fontMetrics().height()
    assert field.list.visualItemRect(field.list.item(0)).bottom() < field.list.viewport().height()
    assert not field.list.verticalScrollBar().isVisible()
    field.render()
    # Linked to another, 管理 since a day.
    dialog = field.add(p.org_ledger.book.find("ORG-SAMPLE04"))
    assert dialog.kind.currentText() == "使用"
    dialog.kind.setCurrentText("管理")
    dialog.start_on.setChecked(True)
    dialog.start.setDate(QDate(2025, 4, 1))
    dialog.source.setText("報道")
    dialog._save()
    rows = lambda: fake.layers[LINKS].rows  # noqa: E731
    assert wait_for(lambda: len(rows()) == 5)
    a = rows()[-1]["attributes"]
    assert (a["ORG_ID"], a["ITEM_TYPE"], a["ITEM_ID"], a["ITEM_LABEL"], a["LINK_KIND"], a["SOURCE"]) == (
        "ORG-SAMPLE04", BUILDING, "BLD-0001", "倉庫（サンプル）", "管理", "報道")
    assert a["START_AT"] is not None and a["LINK_ID"]
    assert wait_for(lambda: field.list.count() == 2)
    # Ended: shown only with 「過去分も」.
    field.list.setCurrentRow([field.list.item(i).text() for i in range(2)].index("サンプル造船・管理（2025-04-01〜）"))
    dialog = field.edit()
    dialog.end_on.setChecked(True)
    dialog.end.setDate(QDate(2025, 12, 31))
    dialog._save()
    assert wait_for(lambda: rows()[-1]["attributes"]["END_AT"] is not None and field.list.count() == 1)
    assert wanted(field.past) and field.past.text() == "過去分も（1）"  # in 「その他 ▾」
    field.past.setChecked(True)
    assert field.list.count() == 2
    # Taken off.
    field.past.setChecked(False)
    field.list.setCurrentRow(0)
    field.remove()
    assert wait_for(lambda: len(rows()) == 4 and not any(r["attributes"]["ITEM_ID"] == "BLD-0001" and r["attributes"]["ORG_ID"] == "ORG-SAMPLE02"
                                                            for r in rows()))


def test_events_infos_and_areas_have_the_field(plugin):
    p, fake, _iface = plugin
    read(p)
    events = p.docks["SatObsEvents"]
    events.show()
    events.reload()
    assert wait_for(lambda: events.events is not None and events.task is None)
    events.choose("EV-1")
    assert events.org_box.isVisibleTo(events) and events.org_field.item_type == EVENT and events.org_field.text.text() == "なし"
    events.org_field.add(p.org_ledger.book.find("ORG-SAMPLE01"))._save()
    rows = lambda: fake.layers[LINKS].rows  # noqa: E731
    assert wait_for(lambda: len(rows()) == 5 and rows()[-1]["attributes"]["LINK_KIND"] == "関与")
    infos = p.docks["SatObsReferences"]
    infos.show()
    infos.reload()
    assert wait_for(lambda: infos.infos is not None and not infos._tasks)
    infos.choose("REF-1")
    assert infos.org_box.isVisibleTo(infos) and infos.org_field.item_type == REFERENCE
    dialog = infos.org_field.add(p.org_ledger.book.find("ORG-SAMPLE02"))
    assert [dialog.kind.itemText(i) for i in range(dialog.kind.count())] == ["発表元", "対象", "関連"]
    # The organisation's dock lists both.
    dock = org_dock(p, "ORG-SAMPLE01")
    assert dock.links.topLevelItem(0).text(0) == "イベント（1）"
    assert dock.open_item(dock.links.topLevelItem(0).child(0))
    assert events.chosen() is not None and events.chosen().id == "EV-1"
    # A shared area's form.
    panel = p.docks["SatObsInterests"].org
    assert panel is not None
    p.org_areas.load()
    assert wait_for(lambda: p.org_areas.areas is not None and not p.org_areas.loading)
    area = p.org_areas.find_id("NA-000102")
    panel._fill(area)
    assert panel.org_field.item_type == NAMED_AREA and panel.org_field.list.count() == 1
    assert panel.org_field.list.item(0).text() == "第1支援群（サンプル海軍）・拠点"


def test_other_people_s_names_in_the_tree_s_tooltip_show_as_written(plugin):
    """#546: an English name `Fleet <b>X</b>` was read as HTML: bold, the tag gone, the lines run together."""
    p, fake, _iface = plugin
    row = next(r for r in fake.layers[ORGS].rows if r["attributes"]["ORG_ID"] == "ORG-SAMPLE02")
    row["attributes"]["ORG_NAME_EN"] = "Fleet <b>X</b>"
    row["attributes"]["NOTE"] = "<img src='x.png'> & more"
    dock = org_dock(p)
    item = dock.tree.topLevelItem(0).child(0)
    assert item.text(0) == "第1支援群"
    assert shown_tip(item.toolTip(0)) == "Fleet <b>X</b>\nだいいちしえんぐん\n1SG\nORG-SAMPLE02\n<img src='x.png'> & more"
    # Without anything like a tag: as it was.
    assert dock.tree.topLevelItem(0).toolTip(0) == "Sample Navy\nさんぷるかいぐん\nORG-SAMPLE01\n練習用の組織"
