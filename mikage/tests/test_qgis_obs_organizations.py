"""
組織台帳 with the records (tsudo, 2026-11-30: 「個体には紐付けて、モノも紐付け
られて」「例外だけ記録に付けられる」): a known individual's 「組織」 in
「分類体系の編集」 (a 所属 written as text before kept read only), a thing's in 「この対象物の詳細」, and a record's in
its form: its own link, else its thing's, else its individual's, else its
class's (2026-12-03), at the image's time; and 「組織」's dock opening an
individual, a thing and a record.
"""
import json
import sys

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsRasterLayer, QgsSettings  # noqa: E402

from mikage.core.esri import EsriClient  # noqa: E402
from mikage.core.obs.taxonomy import find  # noqa: E402
from mikage.core.organizations import CLASS as CLASS_ITEM, MEMBER, OBSERVATION, THING, OrgLink  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.features.observations import Observations  # noqa: E402
from mikage.features.organizations import Organizations  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.ui import last_inputs  # noqa: E402
from mikage.ui.kind_levels import KIND_CHIPS_MAX  # noqa: E402
from mikage.ui.pick_list import SearchCombo  # noqa: E402
from qgis.PyQt import sip  # noqa: E402
from qgis.PyQt.QtCore import QEvent  # noqa: E402
from qgis.PyQt.QtWidgets import QApplication, QToolButton  # noqa: E402
from mikage.tests.building_fakes import _types  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.tests.test_qgis_observations import geotiff  # noqa: E402

ORGS = "https://example.com/arcgis/rest/services/Organizations/FeatureServer/0"
LINKS = "https://example.com/arcgis/rest/services/Organizations/FeatureServer/1"
SHIPS = [{"name": "船舶", "levels": ["大分類", "種別", "級"], "nameLabel": "艦名", "children": [
    {"name": "支援船", "children": [
        {"name": "〇〇級", "members": [{"name": "△△", "specs": {"番号": "101", "所属": "第1支援群"}}, "□□"]},
    ]},
]}]
CLASS = ["船舶", "支援船", "〇〇級"]


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    settings.set_recorder("田中")
    monkeypatch.setenv("USERNAME", "田中")
    fake = FakeEsri()
    orgs = fake.add_layer(ORGS, FakeLayer(_types(sample.ORG_FIELDS), ""))
    for i, n, ne, k, a, parent, kind, c, o, note in sample.ORGANIZATIONS:
        orgs.add({"ORG_ID": i, "ORG_NAME": n, "ORG_NAME_EN": ne, "NAME_KANA": k, "NAME_ALIAS": a or None, "PARENT_ID": parent or None,
                  "ORG_KIND": kind, "COUNTRY_CODE": c, "ACTIVE": 1, "SORT_ORDER": o})
    fake.add_layer(LINKS, FakeLayer(_types(sample.ORG_LINK_FIELDS), ""))
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"cloudForecast": False, "organizations": {"url": ORGS, "links": LINKS}}, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    iface = FakeIface()
    p = small_plugin(iface, Observations, Organizations)
    p.initGui()
    layer = QgsRasterLayer(geotiff(tmp_path / "d1.tif", "2026-10-01T01:00:00Z"), "d1")
    assert layer.isValid()
    QgsProject.instance().addMapLayers([layer])
    iface.canvas.setDestinationCrs(layer.crs())
    iface.canvas.setLayers([layer])
    iface.canvas.setExtent(layer.extent())
    dock = p.api.observation_dock
    dock.show()
    assert dock.book.set_taxonomy(SHIPS)
    ledger = p.org_ledger
    ledger.load()
    assert wait_for(lambda: ledger.book is not None and not ledger.loading), ledger.failure
    yield p, fake, dock
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def links(fake):
    return [r["attributes"] for r in fake.layers[LINKS].rows]


def member_id(dock, name):
    return find(dock.book.taxonomy(), CLASS).member(name).id


def test_an_individuals_organisation_is_linked_in_its_form(plugin):
    p, fake, dock = plugin
    editor = p.docks["SatObsTaxonomy"]
    dock.edit_taxonomy(CLASS, "△△")
    assert editor.member == "△△" and editor.member_org.isVisibleTo(editor.member_form)
    # 所属 written as text stays, read only; 「組織」 says none yet.
    box = editor._member_spec_inputs["所属"]
    assert box.text() == "第1支援群" and box.isReadOnly()
    assert editor.member_org.text.text() == "なし"
    # □□ has no 所属: no box for it (the organisation is 「組織」).
    dock.edit_taxonomy(CLASS, "□□")
    assert "所属" not in editor._member_spec_inputs
    # Linked in its form.
    dock.edit_taxonomy(CLASS, "△△")
    editor.member_org.add(p.org_ledger.book.find("ORG-SAMPLE02"))._save()
    assert wait_for(lambda: len(links(fake)) == 1)
    a = links(fake)[0]
    kaga = member_id(dock, "△△")
    assert kaga and (a["ORG_ID"], a["ITEM_TYPE"], a["ITEM_ID"], a["LINK_KIND"]) == ("ORG-SAMPLE02", MEMBER, kaga, "所属")
    # The text is kept; the form shows the link.
    assert find(dock.book.taxonomy(), CLASS).member("△△").specs["所属"] == "第1支援群"
    assert wait_for(lambda: editor.member_org.list.count() == 1)
    assert editor.member_org.list.item(0).text() == "第1支援群（サンプル海軍）・所属"
    # 「組織」's dock opens the individual in the editor.
    dock.edit_taxonomy(CLASS, "□□")
    assert dock.open_member(kaga) and editor.member == "△△"


def test_a_record_takes_its_things_or_individuals_organisation_unless_it_has_its_own(plugin):
    p, fake, dock = plugin
    ledger = p.org_ledger
    # △△ is of the 1st group (linked in 「分類体系の編集」).
    editor = p.docks["SatObsTaxonomy"]
    dock.edit_taxonomy(CLASS, "△△")
    editor.member_org.add(ledger.book.find("ORG-SAMPLE02"))._save()
    assert wait_for(lambda: len(links(fake)) == 1)
    # A record of △△: its form says the individual's.
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.object_input.setText("△△")
    dock._object_typed()
    field = dock.record_org
    assert field.isVisibleTo(dock.detail_page) and field.text.text() == "個体「△△」から: 第1支援群（サンプル海軍）・所属"
    assert not field.add_button.isEnabled()  # a new record: its own link once saved
    dock.submit()
    [record] = dock.book.living()
    dock.open_record(record)
    assert field.item_type == OBSERVATION and field.item_id == record.id and field.add_button.isEnabled()
    # The thing linked (所属不明 then known): its own before its individual's.
    dock.choose(record.object_id)
    dock.flow_more.set_open(True)
    dock._render_rekind()
    thing = dock.flow_org
    assert thing.isVisibleTo(dock.flow_more) and thing.text.text() == "個体「△△」から: 第1支援群（サンプル海軍）・所属"
    thing.add(ledger.book.find("ORG-SAMPLE03"))._save()
    assert wait_for(lambda: len(links(fake)) == 2 and links(fake)[-1]["ITEM_TYPE"] == THING)
    assert wait_for(lambda: thing.list.count() == 1 and thing.text.text() == "")
    dock.open_record(record)
    assert field.text.text() == "対象物から: 第2支援群（サンプル海軍）・所属"
    # The record's own (an exception): it alone.
    field.add(ledger.book.find("ORG-SAMPLE04"))._save()
    assert wait_for(lambda: len(links(fake)) == 3 and links(fake)[-1]["ITEM_TYPE"] == OBSERVATION)
    assert wait_for(lambda: field.list.count() == 1 and field.list.item(0).text() == "サンプル造船・所属" and field.text.text() == "")
    # 「組織」's dock opens the thing and the record.
    dock.choose(None)
    dock.open_thing(record.object_id)
    assert dock.chosen == record.object_id
    dock.close_form()
    dock.open_record_id(record.id)
    assert wait_for(lambda: dock.form.isVisible() and dock.pending is not None and dock.pending[2] is not None
                    and dock.pending[2].id == record.id)


# ---- 組織で絞る (tsudo 2026-12-02: 「分類が増えると大変になってくるので、所属組織でフィルターする方法があってもいいかも」) ----

TREE = [{"name": "船舶", "levels": ["大分類", "種別", "級"], "nameLabel": "艦名", "children": [
    {"name": "支援船", "children": [{"name": "〇〇級", "members": [{"name": "△△", "id": "m-1"}, {"name": "□□", "id": "m-2"}]}]},
    {"name": "護衛艦", "children": [{"name": "あ級", "members": [{"name": "あ1", "id": "m-3"}, {"name": "あ2", "id": "m-4"}]}]}]},
    {"name": "航空機", "children": [{"name": "哨戒機", "children": [{"name": "P-1"}]}]}, {"name": "車両"}]


def linked(p, fake, *rows):
    """Links saved as 「組織」 saves them: (organisation, item type, item id, label)."""
    n = len(links(fake))
    p.org_ledger.save_links([OrgLink(org=o, type=t, item=i, label=label, kind="所属") for o, t, i, label in rows], lambda _s: None,
                            lambda m: pytest.fail(m))
    assert wait_for(lambda: len(links(fake)) == n + len(rows))


def choose_org(dock, text):
    combo = dock.org_filter_select
    [at] = [i for i in range(combo.count()) if combo.itemText(i).strip("　") == text]
    combo.setCurrentIndex(at)
    return dock._org_filter_activated(at)


def test_the_forms_kinds_and_individuals_are_narrowed_to_an_organisation(plugin):
    p, fake, dock = plugin
    assert dock.book.set_taxonomy(TREE)
    linked(p, fake, ("ORG-SAMPLE02", MEMBER, "m-1", "△△"), ("ORG-SAMPLE03", MEMBER, "m-3", "あ1"))
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.choose_kind([])
    levels = dock.kind_levels
    # The row 「組織」 above 大分類, its caption lined up with the levels'; organisations with individuals and those above them.
    assert levels.head_shown() and levels.head_caption.text() == "組織:"
    combo = dock.org_filter_select
    assert [combo.itemText(i) for i in range(combo.count())] == ["すべて", "サンプル海軍", "　第1支援群", "　第2支援群", "選ぶ…"]
    assert combo.currentText() == "すべて" and not dock.org_filter_clear.isVisibleTo(dock.org_filter_row)
    assert dock.kind_level_rows()[0][1] == ["船舶", "航空機", "車両"]
    # 第1支援群: only 船舶; its individual △△ as soon as a 大分類 is chosen (whatever level); a click brings its class.
    choose_org(dock, "第1支援群")
    assert dock.org_filter == "ORG-SAMPLE02" and dock.org_filter_clear.isVisibleTo(dock.org_filter_row)
    assert dock.kind_level_rows() == [("大分類", ["船舶"], "")]
    assert [b.text() for b in levels.buttons()] == ["船舶"]
    levels.press("船舶")
    assert [b.text() for b in levels.buttons()] == ["船舶", "支援船", "△△"]
    levels.press("△△")
    assert dock.object_input.text() == "△△" and dock.kind_input.text() == "船舶 > 支援船 > 〇〇級"
    assert [r[1] for r in dock.kind_level_rows()] == [["船舶"], ["支援船"], ["〇〇級"]]
    # 大分類 let go after an individual (tsudo 2026-12-02: 「大分類を選択外すと、個体がすべて列挙される」): no individuals.
    levels.press("船舶")
    assert dock.kind_input.text() == "" and [b.text() for b in levels.buttons()] == ["船舶"]
    levels.press("船舶")
    levels.press("△△")
    # 長さからの候補 asks the same.
    assert dock.org_keeps(["船舶", "支援船", "〇〇級"], "△△") and not dock.org_keeps(["船舶", "支援船", "〇〇級"], "□□")
    assert dock.org_keeps(["船舶"]) and not dock.org_keeps(["船舶", "護衛艦"]) and not dock.org_keeps(["航空機"])
    # The navy: both groups' individuals.
    dock.choose_kind(["船舶"])
    choose_org(dock, "サンプル海軍")
    assert dock.kind_level_rows()[1][1] == ["支援船", "護衛艦"]
    assert [b.text() for b in levels.buttons()][-2:] == ["△△", "あ1"]
    # Kept for the next record, and in this QGIS profile.
    dock.close_form()
    dock.map_clicked(139.71, 35.61, None)
    assert dock.org_filter == "ORG-SAMPLE01" and combo.currentText().strip("　") == "サンプル海軍"
    assert last_inputs.read("observation_org") == {"org": "ORG-SAMPLE01"}
    # 「すべて」 or × lets it go.
    choose_org(dock, "すべて")
    assert dock.org_filter == "" and dock.org_keeps(["航空機"]) and "航空機" in dock.kind_level_rows()[0][1]
    choose_org(dock, "第2支援群")
    dock.org_filter_clear.click()
    assert dock.org_filter == "" and combo.currentText() == "すべて"


def test_an_organisation_with_nothing_says_so_and_one_is_picked_from_the_whole_ledger(plugin):
    p, fake, dock = plugin
    assert dock.book.set_taxonomy(TREE)
    linked(p, fake, ("ORG-SAMPLE02", MEMBER, "m-1", "△△"))
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    # 「選ぶ…」: the ledger's tree; the one chosen joins the drop-down.
    dialog = choose_org(dock, "選ぶ…")
    assert dialog is not None and dock.org_filter == ""
    dialog.search.setText("造船")
    [item] = [dialog.tree.topLevelItem(i) for i in range(dialog.tree.topLevelItemCount())]
    dialog.tree.setCurrentItem(item)
    dialog._accept()
    assert dock.org_filter == "ORG-SAMPLE04" and dock.org_filter_select.currentText() == "サンプル造船"
    # Nothing of it in the classification: said, and no level buttons.
    assert dock.org_filter_note.isVisibleTo(dock.org_filter_row) and dock.org_filter_note.text() == "紐付けなし"
    dock.choose_kind([])
    assert dock.kind_level_rows() == [] and dock.kind_levels.buttons() == [] and dock.kind_levels.head_shown()
    # Typing is never narrowed.
    dock.kind_input.setText("航空機 > 哨戒機")
    dock._kind_changed()
    assert dock.kind_level_rows()[0] == ("大分類", ["航空機"], "航空機")


def test_a_class_used_by_an_organisation_keeps_the_classes_below_it(plugin):
    p, fake, dock = plugin
    assert dock.book.set_taxonomy(TREE)
    editor = p.docks["SatObsTaxonomy"]
    # 哨戒機 linked to the navy in 「分類体系の編集」 (no individual of it is known).
    dock.edit_taxonomy(["航空機", "哨戒機"])
    assert editor.class_org.isVisibleTo(editor.form) and editor.class_org.text.text() == "なし"
    editor.class_org.add(p.org_ledger.book.find("ORG-SAMPLE01"))._save()
    assert wait_for(lambda: len(links(fake)) == 1)
    a = links(fake)[0]
    mpa = find(dock.book.taxonomy(), ["航空機", "哨戒機"]).id
    assert (a["ORG_ID"], a["ITEM_TYPE"], a["ITEM_ID"], a["ITEM_LABEL"], a["LINK_KIND"]) == (
        "ORG-SAMPLE01", CLASS_ITEM, mpa, "航空機 > 哨戒機", "使用")
    # The class below says it takes its organisation from above.
    dock.edit_taxonomy(["航空機", "哨戒機", "P-1"])
    assert wait_for(lambda: editor.class_org.text.text().startswith("上位「哨戒機」から: サンプル海軍"))
    # The form narrowed to the navy: 航空機 down to P-1.
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    choose_org(dock, "サンプル海軍")
    dock.choose_kind(["航空機", "哨戒機"])
    assert [r[1] for r in dock.kind_level_rows()] == [["航空機"], ["哨戒機"], ["P-1"]]
    # 「組織」's dock opens the class.
    dock.edit_taxonomy(["船舶"])
    assert dock.open_class(mpa) and editor.selected == "航空機 > 哨戒機"
    assert not dock.open_class("no-such-class")



def test_a_drop_down_opened_before_is_narrowed_without_an_error(plugin, monkeypatch):
    # tsudo 2026-12-25: 「何か選択した状態から組織で表示を絞っていくと、Pythonエラーになることがある」「リストボックスに組織の
    # フィルターが反映されない」. 支援船 has more 級 than buttons: a drop-down. The first half is the 1st group's, the rest the
    # 2nd's, and 支援船 itself is the 1st's.
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda _kind, value, _tb: errors.append(str(value)))
    p, fake, dock = plugin
    half = KIND_CHIPS_MAX + 1
    names = [f"級{i:02d}" for i in range(2 * half)]
    assert dock.book.set_taxonomy([{"name": "船舶", "levels": ["大分類", "種別", "級"], "children": [
        {"name": "支援船", "children": [{"name": n} for n in names]}, {"name": "護衛艦"}]}])
    taxa = dock.book.taxonomy()

    def cid(*path):
        return find(taxa, ["船舶", *path]).id

    linked(p, fake, ("ORG-SAMPLE02", CLASS_ITEM, cid("支援船"), "支援船"),
           *[("ORG-SAMPLE03", CLASS_ITEM, cid("支援船", n), n) for n in names[half:]])
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.choose_kind(["船舶", "支援船", names[0]])

    def look():
        """The drop-down's list opened, read and closed without a pick; deleted as Qt does a moment later."""
        [combo] = dock.kind_levels.box.findChildren(SearchCombo)
        combo.showPopup()
        pick = combo.pick_list
        shown = pick.shown()
        pick.close()
        QApplication.sendPostedEvents(pick, QEvent.Type.DeferredDelete)
        assert sip.isdeleted(pick)
        return shown[1:]

    assert look() == names
    choose_org(dock, "第1支援群")
    assert look() == names[:half]
    # Another organisation's: the 級 chosen stays in the list, whatever it is of.
    choose_org(dock, "第2支援群")
    assert look() == [*names[half:], names[0]]
    choose_org(dock, "サンプル海軍")
    assert look() == names
    dock.close_form()
    assert errors == []


def test_a_record_without_an_organisation_of_its_own_takes_its_classes(plugin):
    # tsudo 2026-12-03: 「個体IDが空で、分類IDだけのときに組織が出ない？」 → 「分類を 4 段目に足す」.
    p, fake, dock = plugin
    assert dock.book.set_taxonomy(TREE)
    taxa = dock.book.taxonomy()
    mpa, p1, oo = (find(taxa, c).id for c in (["航空機", "哨戒機"], ["航空機", "哨戒機", "P-1"], ["船舶", "支援船", "〇〇級"]))
    linked(p, fake, ("ORG-SAMPLE01", CLASS_ITEM, mpa, "航空機 > 哨戒機"), ("ORG-SAMPLE02", MEMBER, "m-1", "△△"),
           ("ORG-SAMPLE04", CLASS_ITEM, oo, "船舶 > 支援船 > 〇〇級"))
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    field = dock.record_org
    # A P-1 (no individual known): the nearest class above with an organisation.
    dock.choose_kind(["航空機", "哨戒機", "P-1"])
    assert field.text.text() == "分類「哨戒機」から: サンプル海軍・所属"
    # P-1 linked itself: the nearest wins.
    linked(p, fake, ("ORG-SAMPLE03", CLASS_ITEM, p1, "航空機 > 哨戒機 > P-1"))
    assert wait_for(lambda: field.text.text() == "分類「P-1」から: 第2支援群（サンプル海軍）・所属")
    # A known individual's own link comes before its class's; one without a link takes the class's.
    # (Of another 大分類 than the one chosen: its class comes when it is said to be meant, 2026-12-24.)
    dock.object_input.setText("△△")
    dock._object_typed()
    assert dock.kind_input.text() == "航空機 > 哨戒機 > P-1" and dock.thing_hint_button.text() == "船舶の「△△」にする"
    dock.thing_hint_button.click()
    assert dock.kind_input.text() == "船舶 > 支援船 > 〇〇級" and not dock.thing_hint.isVisibleTo(dock.form)
    assert field.text.text() == "個体「△△」から: 第1支援群（サンプル海軍）・所属"
    dock.object_input.setText("□□")
    dock._object_typed()
    assert field.text.text() == "分類「〇〇級」から: サンプル造船・所属"
    # The thing's details the same.
    dock.submit()
    [record] = dock.book.living()
    dock.choose(record.object_id)
    dock.flow_more.set_open(True)
    dock._render_rekind()
    assert dock.flow_org.text.text() == "分類「〇〇級」から: サンプル造船・所属"


def test_the_length_candidates_follow_the_organisation(plugin):
    # tsudo 2026-12-02: 「所属組織からフィルターの方と連携し、候補もそれを考慮するようにね」.
    p, fake, dock = plugin
    assert dock.book.set_taxonomy([{"name": "船舶", "children": [
        {"name": "A型", "specs": {"全長": "170"}, "members": [{"name": "あ1", "id": "m-1"}]},
        {"name": "B型", "specs": {"全長": "165"}, "members": [{"name": "い1", "id": "m-2"}]}]}])
    linked(p, fake, ("ORG-SAMPLE02", MEMBER, "m-1", "あ1"))
    dock.set_active(True)
    dock.map_clicked(139.7, 35.6, None)
    dock.choose_kind(["船舶"])
    dock.length_input.setText("168")
    dock._render_size_candidates()

    def offered():
        # Not 「すべて候補に」 after them (候補の種別).
        return [b.text().split(" ")[0] for b in dock.size_box.findChildren(QToolButton)
                if b.objectName() != "obsSizeAllCandidates"] if dock.size_box.isVisibleTo(dock.basic_page) else []

    assert set(offered()) == {"A型", "B型"}
    # Narrowed to the 1st group: B型 is not its; choosing it draws the candidates again.
    choose_org(dock, "第1支援群")
    assert offered() == ["A型"]
    dock.org_filter_clear.click()
    assert set(offered()) == {"A型", "B型"}
