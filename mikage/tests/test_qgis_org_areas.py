"""
共有の関心地域 in QGIS (tsudo, 2026-11-24): the named area layer's areas of
interest named on the 新着画像 cards (ui/feed_web.py) after the person's own, and edited by
everyone in the 「組織」 tab of 「関心地域・地点」 (and its categories).
"""
from dataclasses import replace

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsFeature, QgsGeometry, QgsProject, QgsSettings, QgsVectorLayer  # noqa: E402
from qgis.PyQt.QtGui import QColor  # noqa: E402

from mikage.qgis_io import geometry, qsettings  # noqa: E402
from mikage.core.obs.alerts import DEFAULT_PLACE_FIELDS  # noqa: E402
from mikage.core.named_areas import AreaCategory, OrgArea  # noqa: E402
from mikage.qgis_io.org_areas_io import layer_of  # noqa: E402
from mikage.ui.more_menu import wanted  # noqa: E402
from mikage.tests.fake_esri import FakeLayer  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_interests import AREAS as MY_AREAS, FIELDS as MY_FIELDS, POINTS as MY_POINTS, view_around  # noqa: E402
from mikage.tests.test_qgis_feed_web import config_of, plugin, sections, write_config  # noqa: E402,F401
from mikage.ui import org_areas_panel  # noqa: E402
from mikage.ui.interests_dock import TAB_KEY  # noqa: E402

PLACES = "https://example.com/arcgis/rest/services/Alerts/FeatureServer/3"
CATEGORIES = "https://example.com/arcgis/rest/services/Alerts/FeatureServer/5"
S, I = "esriFieldTypeString", "esriFieldTypeInteger"
FIELDS = {**{v: S for v in DEFAULT_PLACE_FIELDS.values()}, "ACTIVE": "esriFieldTypeSmallInteger", "PRIORITY": I,
          "UPDATED_DATE": "esriFieldTypeDate", "UPDATED_USER": S}
CATEGORY_FIELDS = {"CATEGORY_ID": S, "CATEGORY_NAME": S, "CATEGORY_NAME_EN": S, "PARENT_ID": S, "SORT_ORDER": I, "COLOR": S,
                   "ACTIVE": "esriFieldTypeSmallInteger", "NOTE": S}


def box(w, s, e, n):
    return {"rings": [[[w, s], [w, n], [e, n], [e, s], [w, s]]]}


@pytest.fixture
def org(plugin, monkeypatch):  # noqa: F811
    p, iface, fake, tmp_path = plugin
    monkeypatch.setenv("USERNAME", "tsudo")
    places = fake.add_layer(PLACES, FakeLayer(dict(FIELDS), "esriGeometryPolygon"))
    categories = fake.add_layer(CATEGORIES, FakeLayer(dict(CATEGORY_FIELDS), None))
    mine = fake.add_layer(MY_AREAS, FakeLayer(dict(MY_FIELDS), "esriGeometryPolygon"))
    fake.add_layer(MY_POINTS, FakeLayer(dict(MY_FIELDS), "esriGeometryPoint"))
    # Card A covers 139.6–139.8 / 35.5–35.7, B 140.0–140.2, C 139.5–139.55 / 35.0–35.05.
    places.add({"NAME": "東京湾", "KIND": "海域", "NAMED_AREA_ID": "NA-000001"}, box(139.0, 34.5, 140.5, 36.0))
    places.add({"NAME": "横須賀港", "NAMED_AREA_ID": "NA-000101", "AREA_USE": "両方", "CATEGORY_ID": "PORT", "PARENT_ID": "NA-000001",
                "NAME_KANA": "よこすかこう", "OWNER_GROUP": "第1班", "PRIORITY": 300}, box(139.65, 35.55, 139.70, 35.60))
    places.add({"NAME": "長浦", "AREA_USE": "関心地域", "CATEGORY_ID": "PORT-NAVAL", "COLOR": "#dc2626"}, box(140.05, 35.5, 140.1, 35.6))
    categories.add({"CATEGORY_ID": "PORT", "CATEGORY_NAME": "港湾", "SORT_ORDER": 1, "COLOR": "#0ea5e9", "ACTIVE": 1})
    categories.add({"CATEGORY_ID": "PORT-NAVAL", "CATEGORY_NAME": "軍港", "PARENT_ID": "PORT", "SORT_ORDER": 1, "ACTIVE": 1})
    mine.add({"INTEREST_ID": "a1", "INTEREST_NAME": "房総の沖", "OWNER_USER": "tsudo", "COLOR": "#ec4899"},
             box(140.15, 35.65, 140.4, 35.9))
    config = config_of(tmp_path)
    config["namedAreas"] = {"url": PLACES, "categories": CATEGORIES, "label": "組織の関心"}
    config["interests"] = {"points": MY_POINTS, "areas": MY_AREAS, "label": "私の関心"}
    write_config(tmp_path, config)
    p.api.reload_config()
    assert p.api.problems == [], p.api.problems
    QgsSettings().remove(qsettings.key(org_areas_panel.ON_MAP_KEY))
    QgsSettings().remove(qsettings.key(TAB_KEY))
    yield p, iface, places, categories, fake
    QgsSettings().remove(qsettings.key(org_areas_panel.ON_MAP_KEY))
    QgsSettings().remove(qsettings.key(TAB_KEY))


def panel_of(p):
    dock = p.api.interests
    dock.show()
    dock.tabs.setCurrentWidget(dock.org)
    panel = dock.org
    assert wait_for(lambda: panel.book.list is not None and not panel.book.loading)
    return dock, panel


def test_the_cards_name_the_organisations_areas_after_mine(org):
    p, _iface, _places, _c, _fake = org
    a = dict(sections(p, "A"))
    headings = [heading for heading, _lines in sections(p, "A")]
    # 横須賀港 (両方) in its category's colour; 東京湾 (地名 only) never; after the person's own.
    assert a["組織の関心（1 件）"] == [("横須賀港（港湾）", "#0ea5e9")] and "東京湾" not in str(a)
    assert headings.index("私の関心（0 件）") < headings.index("組織の関心（1 件）")
    assert dict(sections(p, "B"))["組織の関心（1 件）"] == [("長浦（軍港）", "#dc2626")]
    assert "組織の関心（0 件）" in dict(sections(p, "C"))
    # Each line carries its area's key (the 管理番号, else the name), which 画像の評価 goes by (2026-12-18).
    assert dict(sections(p, "A", keys=True))["組織の関心（1 件）"] == [("横須賀港（港湾）", "#0ea5e9", "NA-000101")]
    assert dict(sections(p, "B", keys=True))["組織の関心（1 件）"] == [("長浦（軍港）", "#dc2626", "名前:長浦")]


def test_the_list_by_category_parent_and_use(org):
    p, _iface, _places, _c, _fake = org
    dock, panel = panel_of(p)
    tree = panel.tree
    # 関心地域 by category: 港湾 ▸ 横須賀港, 軍港 ▸ 長浦 (東京湾 is a place name only).
    assert [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())] == ["港湾（2）"]
    port = tree.topLevelItem(0)
    assert [port.child(i).text(0) for i in range(port.childCount())] == ["軍港（1）", "横須賀港"]
    assert port.child(0).child(0).text(0) == "長浦" and port.child(0).child(0).text(1) == "（未付番）"
    panel.show_select.setCurrentIndex(panel.show_select.findData(org_areas_panel.SHOW_ALL))
    panel.way_select.setCurrentIndex(panel.way_select.findData(org_areas_panel.BY_PARENT))
    assert [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())] == ["東京湾", "長浦"]
    assert tree.topLevelItem(0).child(0).text(0) == "横須賀港"
    panel.search.setText("よこすか")
    assert tree.topLevelItemCount() == 1 and tree.topLevelItem(0).text(0) == "横須賀港"
    assert "表示 1 件" in panel.status.text()
    # None found: why in the list, with all that narrows it (tsudo 2026-12-28).
    panel.show_select.setCurrentIndex(panel.show_select.findData(org_areas_panel.SHOW_PLACE))
    panel.search.setText("ない名前")
    assert panel.empty.shown_text() == "該当する地域なし（全 3 件）。絞り込み中: 表示「地名」・「ない名前」"
    # The tab is remembered.
    assert QgsSettings().value(qsettings.key(TAB_KEY), 0, type=int) == 1


def test_a_new_area_started_lets_go_of_the_one_chosen(org):
    """「新しい地域」 with an area chosen: a name typed before the shape was drawn renamed the chosen one for everyone (2026-12-28)."""
    p, iface, places, _c, _fake = org
    dock, panel = panel_of(p)
    panel.choose("NA-000101")
    assert panel.draft.oid is not None and panel.form.isVisibleTo(panel)
    panel.buttons["new"].setChecked(True)
    assert panel.draft is None and not panel.form.isVisibleTo(panel) and not panel.chosen()
    assert panel.buttons["new"].isChecked() and iface.canvas.mapTool() is panel.draw_tool and "頂点をクリック" in panel.status.text()
    panel._drawn([[139.70, 35.60], [139.75, 35.60], [139.75, 35.65]])
    assert panel.draft.oid is None and panel.form.title() == "新しい共有の関心地域" and not panel.buttons["new"].isChecked()
    # What was typed over the one chosen and not saved is not thrown away by the button.
    panel.choose("NA-000101")
    panel.name.setText("横須賀港（東）")
    panel._form_edited()
    panel.buttons["new"].setChecked(True)
    assert panel.draft.name == "横須賀港（東）" and iface.canvas.mapTool() is panel.draw_tool


def test_everyone_adds_and_edits_areas_and_numbers_them(org):
    p, iface, places, _c, _fake = org
    dock, panel = panel_of(p)
    assert wanted(panel.buttons["number"]) and "1 件" in panel.buttons["number"].text()
    # 新しい地域: drawn, a name, then saved: numbered after the largest (NA-000101 → NA-000102).
    panel.buttons["new"].setChecked(True)
    assert iface.canvas.mapTool() is panel.draw_tool
    panel._drawn([[139.70, 35.60], [139.75, 35.60], [139.75, 35.65]])
    assert panel.form.isVisibleTo(panel) and panel.form.title() == "新しい共有の関心地域" and panel.use.currentData() == "関心地域"
    panel.save()
    assert panel.problem.text() == "名前が必要"
    panel.name.setText("観音崎")
    panel.kana.setText("かんのんざき")
    panel.alias.setText("Kannonzaki, 観音崎灯台")
    panel.category.setCurrentIndex(panel.category.findData("PORT"))
    panel.owner_group.setEditText("第2班")
    panel.priority.setValue(200)
    panel._form_edited()
    panel.save()
    assert wait_for(lambda: not panel._saving and len(places.rows) == 4)
    row = places.rows[-1]["attributes"]
    assert row["NAMED_AREA_ID"] == "NA-000102" and row["NAME_ALIAS"] == "Kannonzaki, 観音崎灯台" and row["OWNER_GROUP"] == "第2班"
    assert row["PRIORITY"] == 200 and row["AREA_USE"] == "関心地域" and row["CATEGORY_ID"] == "PORT"
    assert "管理番号 NA-000102" in panel.status.text() and panel.form.title() == "「観音崎」の編集"
    # A number some other row has is refused before saving.
    panel.area_id.setText("NA-000101")
    panel._form_edited()
    panel.save()
    assert "横須賀港" in panel.problem.text()
    panel.cancel()
    # Edited: 用途 and colour; the shape not sent.
    panel.choose("NA-000101")
    assert panel.name.text() == "横須賀港" and panel.parent_area.currentText().startswith("NA-000001")
    panel.color.setColor(QColor("#16a34a"))
    panel.active.setChecked(False)
    panel._form_edited()
    panel.save()
    assert wait_for(lambda: not panel._saving and places.rows[1]["attributes"]["COLOR"] == "#16a34a")
    assert places.rows[1]["attributes"]["ACTIVE"] == 0 and places.rows[1]["geometry"] == box(139.65, 35.55, 139.70, 35.60)
    # 付番: the row without one (長浦).
    panel.number_blanks(ask=False)
    assert wait_for(lambda: not panel._saving and places.rows[2]["attributes"]["NAMED_AREA_ID"] == "NA-000103")
    assert not wanted(panel.buttons["number"])


def test_two_people_on_one_area(org):
    """2026-12-28: a form filled a while ago put back all of what someone else had changed of the area."""
    p, _iface, places, _c, _fake = org
    _dock, panel = panel_of(p)
    row = places.rows[1]["attributes"]
    panel.choose("NA-000101")
    row.update({"PRIORITY": 100, "OWNER_GROUP": "第3班", "CATEGORY_ID": "OLD-ONE"})  # by someone else
    panel.memo.setPlainText("こちらのメモ")
    panel._form_edited()
    panel.save()
    assert wait_for(lambda: not panel._saving and row["NOTE"] == "こちらのメモ")
    assert (row["PRIORITY"], row["OWNER_GROUP"], row["CATEGORY_ID"]) == (100, "第3班", "OLD-ONE")
    # Read again: the form as it is now; a category no longer in the table stays as it is.
    panel.book.load()
    assert wait_for(lambda: panel.priority.value() == 100)
    assert panel.owner_group.currentText() == "第3班" and panel.category.currentText() == "OLD-ONE（カテゴリーの表になし）"
    row["PRIORITY"] = 200
    panel.kana.setText("よこすか")
    panel._form_edited()
    panel.book.load()
    assert wait_for(lambda: not panel.book.loading)
    assert panel.kana.text() == "よこすか" and panel.priority.value() == 100  # (typed in: left as it is)
    panel.save()
    assert wait_for(lambda: not panel._saving and row["NAME_KANA"] == "よこすか")
    assert row["PRIORITY"] == 200 and row["CATEGORY_ID"] == "OLD-ONE"


def test_a_new_area_typed_in_while_it_is_saved_is_one_area(org):
    """2026-12-28: a name typed on after 保存, then 保存 again, made a second area."""
    p, _iface, places, _c, _fake = org
    _dock, panel = panel_of(p)
    panel._drawn([[139.70, 35.60], [139.75, 35.60], [139.75, 35.65]])
    panel.name.setText("観音")
    panel._form_edited()
    panel.save()
    panel.name.setText("観音崎")
    panel._form_edited()
    assert wait_for(lambda: not panel._saving and len(places.rows) == 4)
    assert panel.name.text() == "観音崎" and panel.area_id.text() == "NA-000102" and panel._changed()
    panel.save()
    assert wait_for(lambda: not panel._saving and places.rows[-1]["attributes"]["NAME"] == "観音崎")
    assert len(places.rows) == 4 and places.rows[-1]["attributes"]["NAMED_AREA_ID"] == "NA-000102"


def test_kinds_are_picked_from_the_settings(org, tmp_path):
    """種類 from namedAreas.kinds, never typed; its English beside it, written on saving (tsudo 2026-12-05)."""
    p, iface, places, _c, _fake = org
    dock, panel = panel_of(p)
    # Without the list the 種類 row is not shown (the column still is).
    panel.choose("NA-000101")
    assert not panel.rows["kind"][1].isVisibleTo(panel.form) and "kindEn" not in panel.rows
    places.rows[2]["attributes"]["KIND"] = "湾"  # 長浦: a 種類 not in the list
    places.rows[0]["attributes"]["KIND_EN"] = "Sea"
    config = config_of(tmp_path)
    config["namedAreas"] = {"url": PLACES, "categories": CATEGORIES,
                            "kinds": [{"name": "海域", "en": "Sea area"}, {"name": "港", "en": "Port"}, "施設"]}
    write_config(tmp_path, config)
    p.api.reload_config()
    assert p.api.problems == [], p.api.problems
    assert wait_for(lambda: panel.book.list is not None and not panel.book.loading)
    panel.show_select.setCurrentIndex(panel.show_select.findData(org_areas_panel.SHOW_ALL))
    panel.choose("NA-000101")
    assert panel.rows["kind"][1].isVisibleTo(panel.form) and not panel.kind.isEditable()
    assert [panel.kind.itemText(i) for i in range(panel.kind.count())] == ["（なし）", "海域", "港", "施設"]
    assert panel.kind.currentIndex() == 0 and panel.kind_en.text() == ""
    panel.kind.setCurrentIndex(panel.kind.findData("港"))
    assert panel.kind_en.text() == "Port" and panel.save_button.isEnabled()
    panel.save()
    assert wait_for(lambda: not panel._saving and places.rows[1]["attributes"].get("KIND") == "港")
    assert places.rows[1]["attributes"]["KIND_EN"] == "Port"
    # A 種類 not in the list: shown as such and kept when not changed.
    panel.choose("#3")
    assert panel.kind.currentText() == "湾（設定になし）" and panel.kind.currentData() == "湾" and not panel.save_button.isEnabled()
    panel.priority.setValue(10)
    panel.save()
    assert wait_for(lambda: not panel._saving and places.rows[2]["attributes"].get("PRIORITY") == 10)
    assert places.rows[2]["attributes"]["KIND"] == "湾" and places.rows[2]["attributes"].get("KIND_EN") is None
    # 種類の英語名をそろえる: 東京湾's "Sea" is not the list's.
    assert wanted(panel.buttons["kindEn"]) and "（1 件）" in panel.buttons["kindEn"].text()
    panel.align_kind_en(ask=False)
    assert wait_for(lambda: not panel._saving and places.rows[0]["attributes"]["KIND_EN"] == "Sea area")
    assert not wanted(panel.buttons["kindEn"])
    # 参考情報の取り込みの「新しい地名」: the same list.
    from mikage.core import reference_import as ri
    from mikage.ui.new_area_dialog import NewAreaDialog

    made = []
    d = NewAreaDialog(panel.book, iface.mapCanvas(), iface, [ri.AreaLine(key="k", text="新港", rows=[0])], made.append,
                      {"k": OrgArea(name="新港", kind="港", rings=box(139.7, 35.6, 139.8, 35.7)["rings"])})
    assert not d.kind.isEditable() and [d.kind.itemText(i) for i in range(d.kind.count())] == ["（なし）", "海域", "港", "施設"]
    assert d.kind.currentData() == "港"
    d.kind.setCurrentIndex(d.kind.findData("施設"))
    drafts, problems = d.drafts()
    assert problems == [] and drafts["k"].kind == "施設"
    d.close()


def test_the_form_fits_a_narrow_dock(org):
    from qgis.PyQt.QtCore import Qt
    from mikage.tests.layout_probe import problems, summary

    p, iface, _places, _c, _fake = org
    dock, panel = panel_of(p)
    panel.choose("NA-000101")
    window = iface.window
    window.resize(1400, 900)
    window.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
    for width in (440, 300):
        window.resizeDocks([dock], [width], Qt.Orientation.Horizontal)
        for _ in range(10):
            APP.processEvents()
        scroll = dock.widget()
        # Nothing wider than the dock: no scrolling sideways, nothing drawn over anything else.
        assert scroll.widget().minimumSizeHint().width() <= scroll.viewport().width(), width
        assert problems(dock) == [], summary(problems(dock))


def test_the_shape_from_a_feature_and_the_vertex_tool(org):
    p, iface, places, _c, _fake = org
    dock, panel = panel_of(p)
    layer = QgsVectorLayer("Polygon?crs=EPSG:4326&field=name:string", "港湾区域", "memory")
    f = QgsFeature(layer.fields())
    f.setAttributes(["横浜港"])
    f.setGeometry(QgsGeometry.fromWkt("POLYGON((139.6 35.4, 139.7 35.4, 139.7 35.5, 139.6 35.4))"))
    layer.dataProvider().addFeatures([f])
    QgsProject.instance().addMapLayer(layer)
    iface.setActiveLayer(layer)
    layer.selectAll()
    panel.from_selection()
    assert panel.name.text() == "横浜港" and panel.shape.text() == "頂点 3" and panel.draft.oid is None
    # 頂点を直す: a copy in edit mode, its shape taken back when the button is let go.
    panel.vertex_button.setChecked(True)
    editing = panel._edit_layer
    assert editing is not None and editing.isEditable()
    editing_id = editing.id()
    fid = next(editing.getFeatures()).id()
    editing.changeGeometry(fid, QgsGeometry.fromWkt("MULTIPOLYGON(((139.6 35.4, 139.8 35.4, 139.8 35.6, 139.6 35.6, 139.6 35.4)))"))
    panel.vertex_button.setChecked(False)
    assert panel._edit_layer is None and panel.shape.text() == "頂点 4" and editing_id not in QgsProject.instance().mapLayers()
    panel.save()
    assert wait_for(lambda: not panel._saving and len(places.rows) == 4)
    assert len(places.rows[-1]["geometry"]["rings"][0]) == 5


def test_the_vertex_tool_let_go_while_the_shape_is_read_does_not_start_after(org, monkeypatch):
    p, iface, _places, _c, _fake = org
    dock, panel = panel_of(p)
    panel.choose("NA-000101")
    panel.draft = replace(panel.draft, rings=None)  # (a place name's shape, not read with the list)
    asked = []
    monkeypatch.setattr(panel.book, "shape", lambda area, done, failed=None: asked.append((area, done)))
    panel.vertex_button.setChecked(True)
    assert asked and "形を取得中" in panel.status.text()
    # Pressed again (let go) before the shape comes: no edit layer, no vertex tool, after it comes either.
    panel.vertex_button.setChecked(False)
    area, done = asked[0]
    done(replace(area, rings=[[[139.65, 35.55], [139.7, 35.55], [139.7, 35.6], [139.65, 35.55]]]))
    assert panel._edit_layer is None and not panel._editing_vertices()
    assert not any(layer.customProperty(org_areas_panel.EDIT_LAYER) for layer in QgsProject.instance().mapLayers().values())


def _edit_vertices_of(panel, key):
    """「頂点を編集」 on a saved area, one vertex added to its copy (a box: 4 vertices, then 5)."""
    panel.choose(key)
    assert panel.draft.key == key and panel.shape.text() == "頂点 4"
    assert not panel.save_button.isEnabled()
    panel.vertex_button.setChecked(True)
    editing = panel._edit_layer
    assert editing is not None and editing.isEditable()
    assert "クリックで掴んで移動先でクリック" in panel.status.text() and "ドラッグ" not in panel.status.text()
    fid = next(editing.getFeatures()).id()
    editing.changeGeometry(fid, QgsGeometry.fromWkt(
        "MULTIPOLYGON(((139.65 35.55, 139.65 35.60, 139.675 35.62, 139.70 35.60, 139.70 35.55, 139.65 35.55)))"))
    return editing


def test_the_vertex_tool_saves_with_its_button_and_keeps_the_shape_when_its_layer_goes(org):
    """tsudo 2026-12-02 (頂点編集の使い方): 「保存」 was grey while editing, and the copy was dropped unasked."""
    p, _iface, places, _c, _fake = org
    _dock, panel = panel_of(p)
    editing = _edit_vertices_of(panel, "NA-000101")
    # A vertex moved: 「保存」 usable at once (it takes the copy's shape).
    assert panel.save_button.isEnabled()
    # A click on the list's empty space (nothing chosen) or on another area: the copy and the form stay.
    panel.tree.clearSelection()
    assert panel._edit_layer is editing and panel.draft is not None and panel.draft.key == "NA-000101"
    panel.choose(next(k for k in panel._items if k != "NA-000101"))  # (長浦)
    assert panel._edit_layer is editing and panel.draft.key == "NA-000101" and "頂点を編集中" in panel.status.text()
    # Its layer removed by hand: what was done is in the form (to be saved), the button let go.
    QgsProject.instance().removeMapLayer(editing.id())
    assert panel._edit_layer is None and not panel.vertex_button.isChecked()
    assert panel.shape.text() == "頂点 5" and panel.shape_changed and panel.save_button.isEnabled()
    assert "そこまでの形をフォームに入れた" in panel.status.text()
    panel.save()
    assert wait_for(lambda: not panel._saving)
    row = next(r for r in places.rows if r["attributes"].get("NAMED_AREA_ID") == "NA-000101")
    assert len(row["geometry"]["rings"][0]) == 6


def test_the_vertex_tool_saved_straight_away_and_kept_through_another_project(org):
    p, _iface, places, _c, _fake = org
    _dock, panel = panel_of(p)
    _edit_vertices_of(panel, "NA-000101")
    # 「保存」 while editing: the copy's shape saved, the copy gone.
    panel.save_button.click()
    assert wait_for(lambda: not panel._saving)
    assert panel._edit_layer is None and not panel.vertex_button.isChecked()
    assert not any(layer.customProperty(org_areas_panel.EDIT_LAYER) for layer in QgsProject.instance().mapLayers().values())
    row = next(r for r in places.rows if r["attributes"].get("NAMED_AREA_ID") == "NA-000101")
    assert len(row["geometry"]["rings"][0]) == 6
    # Another project (every layer removed) while a copy is edited: its shape stays in the form.
    panel.choose("NA-000101")
    editing_id = _edit_vertices_of_again(panel).id()
    QgsProject.instance().clear()
    assert panel._edit_layer is None and not panel.vertex_button.isChecked()
    assert panel.draft.key == "NA-000101" and panel.shape_changed and panel.shape.text() == "頂点 3"
    assert editing_id not in QgsProject.instance().mapLayers()


def _edit_vertices_of_again(panel):
    """The saved 5-vertex area's copy cut to a triangle."""
    panel.vertex_button.setChecked(True)
    editing = panel._edit_layer
    fid = next(editing.getFeatures()).id()
    editing.changeGeometry(fid, QgsGeometry.fromWkt("MULTIPOLYGON(((139.65 35.55, 139.675 35.62, 139.70 35.55, 139.65 35.55)))"))
    assert panel.save_button.isEnabled()
    return editing


def test_a_personal_area_becomes_the_organisations(org):
    p, _iface, places, _c, _fake = org
    dock = p.api.interests
    dock.show()
    dock.tabs.setCurrentIndex(0)
    assert wait_for(lambda: dock.table.rowCount() == 1)
    dock.choose("a1")
    assert dock.buttons["org"].isEnabled()
    dock.to_org()
    panel = dock.org
    assert dock.tabs.currentWidget() is panel and panel.name.text() == "房総の沖" and panel.draft.rings
    assert panel.color.color().name() == "#ec4899"
    # The tab shown: the rows read (the form kept as it is).
    assert wait_for(lambda: panel.book.list is not None and panel.save_button.isVisibleTo(panel))
    assert panel.name.text() == "房総の沖"
    panel.save()
    assert wait_for(lambda: not panel._saving and len(places.rows) == 4)
    assert places.rows[-1]["attributes"]["NAME"] == "房総の沖" and places.rows[-1]["attributes"]["AREA_USE"] == "関心地域"


def test_on_the_map(org):
    p, _iface, _places, _c, _fake = org
    dock, panel = panel_of(p)
    assert layer_of() is None and not panel.buttons["map"].isChecked()  # off until turned on
    panel.buttons["map"].setChecked(True)
    layer = layer_of()
    assert layer is not None and sorted(f["name"] for f in layer.getFeatures()) == ["横須賀港", "長浦"]
    assert {f["name"]: f["color"] for f in layer.getFeatures()} == {"横須賀港": "#0ea5e9", "長浦": "#dc2626"}
    # An area of several parts is named on each.
    assert layer.labeling().settings().labelPerPart
    panel.choose("NA-000101")
    assert layer.selectedFeatureCount() == 1
    panel.buttons["map"].setChecked(False)
    assert layer_of() is None


def test_the_categories_dialog(org, monkeypatch):
    p, _iface, places, categories, fake = org
    dock, panel = panel_of(p)
    panel.open_categories()
    d = panel.dialog
    assert d.tree.topLevelItemCount() == 1 and d.tree.topLevelItem(0).child(0).text(0) == "軍港"
    assert d.tree.topLevelItem(0).text(3) == "1" and "カテゴリー 2 件" in d.status.text()
    # 新規 under the chosen one, then its ID changed: the areas follow.
    d.tree.topLevelItem(0).setSelected(True)
    form = d.add()
    assert form.parent_select.currentData() == "PORT"
    form.cid.setText("AIR")
    form.name.setText("空港")
    form.parent_select.setCurrentIndex(0)
    form._accept()
    assert wait_for(lambda: not d.busy and len(categories.rows) == 3)
    assert categories.rows[-1]["attributes"]["SORT_ORDER"] == 2
    d.tree.clearSelection()
    d.tree.topLevelItem(0).child(0).setSelected(True)
    form = d.edit()
    form.cid.setText("NAVAL")
    assert form.renamed.text() == "保存すると、このカテゴリーの地域（1 件）・建物・下のカテゴリーの ID も「NAVAL」に変更"
    form._accept()
    assert wait_for(lambda: not d.busy and places.rows[2]["attributes"]["CATEGORY_ID"] == "NAVAL")
    # Not saved: the form is back as it was typed, with why (what was typed went with it).
    d.tree.clearSelection()
    d.tree.topLevelItem(0).setSelected(True)
    form = d.edit()
    form.note.setText("岸壁の写真は別の棚")
    fake.fail_next = {"error": {"code": 500, "message": "書き込み不可"}}
    form._accept()
    assert wait_for(lambda: not d.busy) and form.isVisible() and "保存に失敗" in form.problem.text()
    form._accept()
    assert wait_for(lambda: not d.busy and categories.rows[0]["attributes"]["NOTE"] == "岸壁の写真は別の棚") and not form.isVisible()
    # In use: not deleted.
    d.tree.clearSelection()
    d.tree.topLevelItem(0).setSelected(True)
    d.delete(ask=False)
    assert "地域があるカテゴリーは削除不可" in d.status.text() and len(categories.rows) == 3
    d.tree.clearSelection()
    item = next(d.tree.topLevelItem(i) for i in range(d.tree.topLevelItemCount()) if d.tree.topLevelItem(i).text(1) == "AIR")
    item.setSelected(True)
    d.delete(ask=False)
    assert wait_for(lambda: not d.busy and len(categories.rows) == 2)
    # Saved, though the rows could not be read again after it: not left busy for good.
    d.tree.clearSelection()
    d.tree.topLevelItem(0).setSelected(True)
    form = d.edit()
    form.note.setText("メモ")
    form._accept()
    reading = panel.book.load
    monkeypatch.setattr(panel.book, "load", lambda then=None: (setattr(fake, "fail_next", {"error": {"code": 500, "message": "busy"}}), reading(then)))
    assert wait_for(lambda: not d.busy and not panel.book.loading) and panel.book.failure
    assert categories.rows[0]["attributes"]["NOTE"] == "メモ"
    assert AreaCategory  # (imported for the reader)


def test_the_named_areas_and_their_categories_from_the_menu(org, tmp_path):
    # 基礎情報 (tsudo 2026-12-01): the named areas and their categories from the plugin's menu too.
    p, iface, _places, _c, _fake = org
    dock = p.api.interests
    dock.hide()
    dock.tabs.setCurrentIndex(0)
    panel = dock.org
    assert panel.book.list is None
    # 地域・建物のカテゴリー…: the window opens before the areas are read and fills once they are.
    p.entry_action("地域・建物のカテゴリー…").trigger()
    d = panel.dialog
    assert d is not None and d.isVisible() and d.windowTitle() == "地域・建物のカテゴリー"
    assert wait_for(lambda: d.tree.topLevelItemCount() == 1 and d.tree.topLevelItem(0).child(0).text(0) == "軍港")
    d.close()
    # 地名・共有の関心地域: 関心地域・地点 in front on its 「共有」 tab, the list shown.
    p.entry_action("地名・共有の関心地域").trigger()
    assert dock.isVisible() and dock.tabs.currentWidget() is panel
    assert wait_for(lambda: panel.tree.topLevelItemCount() == 1)
    # Chosen again on that tab: stays there.
    p.entry_action("地名・共有の関心地域").trigger()
    assert dock.tabs.currentWidget() is panel
    # Without the categories' table: told who to ask (its key, the code of 対処法), no window.
    panel.dialog = None
    config = config_of(tmp_path)
    config["namedAreas"] = {"url": PLACES}
    write_config(tmp_path, config)
    p.api.reload_config()
    p.entry_action("地域・建物のカテゴリー…").trigger()
    assert panel.dialog is None
    assert "管理者に連絡: namedAreas.categories）［E703］" in iface.bar.currentItem().text()


def test_an_area_of_several_parts(org, monkeypatch):
    """関心地域のマルチポリゴン (tsudo 2026-12-03): 「部分を追加」「部分を削除」「選択した地物から」 several, saved as one row."""
    from qgis.core import QgsCoordinateReferenceSystem, QgsPointXY

    from mikage.qgis_io.geometry import from_wgs84

    p, iface, places, _c, _fake = org
    dock, panel = panel_of(p)
    panel.choose("NA-000101")
    assert panel.shape.text() == "頂点 4" and panel.add_part_button.isEnabled() and not panel.remove_part_button.isEnabled()
    # 部分を足す: a polygon apart added as it is.
    panel.add_part_button.setChecked(True)
    assert iface.canvas.mapTool() is panel.draw_tool
    panel._drawn([[139.80, 35.55], [139.85, 35.55], [139.85, 35.60]])
    assert panel.shape.text() == "2 か所・頂点 7" and "部分を追加（2 か所" in panel.status.text()
    assert not panel.add_part_button.isChecked() and panel.remove_part_button.isEnabled() and panel.save_button.isEnabled()
    # One overlapping the first part: merged with it.
    panel.add_part_button.setChecked(True)
    panel._drawn([[139.69, 35.56], [139.75, 35.56], [139.75, 35.59], [139.69, 35.59]])
    assert panel.shape.text().startswith("2 か所") and "重なる部分と結合" in panel.status.text()
    panel.save()
    assert wait_for(lambda: not panel._saving and len(places.rows[1]["geometry"]["rings"]) == 2)
    # Read back: one area of two parts, the cards' matching and the map layer take both.
    assert panel.book.find("NA-000101").shape_text() == "2 か所・頂点 11"
    # 部分を消す: a click on the part apart takes it; the last part stays.
    view_around(iface.canvas, 139.5, 35.3, 140.2, 35.8)
    to_map = from_wgs84(iface.canvas.mapSettings().destinationCrs())
    panel.remove_part_button.setChecked(True)
    assert iface.canvas.mapTool() is panel.pick_tool
    panel._part_clicked(to_map.transform(QgsPointXY(139.0, 30.0)))
    assert "部分なし" in panel.status.text() and panel.remove_part_button.isChecked()
    # A click off the earth (a UTM map zoomed far out): said, nothing taken.
    crs = iface.canvas.mapSettings().destinationCrs()
    iface.canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:32654"))
    panel._part_clicked(QgsPointXY(3e7, 0))
    assert "位置の読み込み不可の場所" in panel.status.text() and panel.remove_part_button.isChecked()
    iface.canvas.setDestinationCrs(crs)
    # A map showing nothing: said, nothing taken.
    with monkeypatch.context() as m:
        m.setattr(geometry, "shows_nothing", lambda _canvas: True)
        panel._part_clicked(to_map.transform(QgsPointXY(139.82, 35.57)))
        assert panel.status.text().startswith("地図に表示中のものなし") and panel.remove_part_button.isChecked()
    panel._part_clicked(to_map.transform(QgsPointXY(139.82, 35.57)))
    assert panel.shape.text().startswith("頂点") and "残り 1 か所" in panel.status.text()
    assert not panel.remove_part_button.isChecked() and iface.canvas.mapTool() is not panel.pick_tool
    panel.cancel()
    assert panel.shape.text().startswith("2 か所")
    # 選択した地物から with several features: one area of their parts (the overlapping ones merged).
    layer = QgsVectorLayer("Polygon?crs=EPSG:4326&field=name:string", "港湾区域", "memory")
    features = []
    for name, wkt in (("", "POLYGON((139.6 35.4, 139.7 35.4, 139.7 35.5, 139.6 35.5, 139.6 35.4))"),
                      ("横浜港", "POLYGON((139.9 35.4, 140.0 35.4, 140.0 35.5, 139.9 35.4))"),
                      ("", "POLYGON((139.65 35.45, 139.75 35.45, 139.75 35.55, 139.65 35.45))")):
        f = QgsFeature(layer.fields())
        f.setAttributes([name])
        f.setGeometry(QgsGeometry.fromWkt(wkt))
        features.append(f)
    layer.dataProvider().addFeatures(features)
    QgsProject.instance().addMapLayer(layer)
    iface.setActiveLayer(layer)
    layer.selectAll()
    panel.from_selection()
    assert panel.name.text() == "横浜港" and panel.shape.text().startswith("2 か所") and panel.draft.oid is None
    assert "選択 3 件を 1 つの地域に: 2 か所" in panel.status.text()


# ---- 選択が残る (tsudo 2026-12-05 「共有地域の編集？か選択？周りに、選択が残る不具合」) ------------------------------------------


def _band_on(panel) -> bool:
    return panel.band.numberOfVertices() > 0


def test_the_chosen_area_leaves_the_map_with_the_tab(org):
    """The chosen area's marks (its dashed shape, its selection on 「共有の関心地域」) and the tab's map tools stayed after the tab or the dock."""
    from mikage.qgis_io.interests_io import layers_of as my_layers

    p, iface, _places, _c, _fake = org
    dock, panel = panel_of(p)
    # The layer not on the map: the chosen area drawn dashed, only while the tab is in view.
    panel.choose("NA-000101")
    assert _band_on(panel)
    dock.tabs.setCurrentIndex(0)
    assert not _band_on(panel) and panel.draft.key == "NA-000101"
    dock.tabs.setCurrentWidget(panel)
    assert _band_on(panel)
    dock.hide()
    assert not _band_on(panel)
    dock.show()
    assert _band_on(panel)
    # On the map: selected while the tab is in view, back with it.
    panel.buttons["map"].setChecked(True)
    layer = layer_of()
    assert layer.selectedFeatureCount() == 1 and not _band_on(panel)
    dock.tabs.setCurrentIndex(0)
    assert layer.selectedFeatureCount() == 0
    dock.tabs.setCurrentWidget(panel)
    assert layer.selectedFeatureCount() == 1
    dock.hide()
    assert layer.selectedFeatureCount() == 0
    # Read again while out of view: still none (and no selection counting the old features).
    panel.book.load()
    assert wait_for(lambda: not panel.book.loading)
    assert layer.selectedFeatureCount() == 0 and len(list(layer.getSelectedFeatures())) == 0
    dock.show()
    assert [f["key"] for f in layer.getSelectedFeatures()] == ["NA-000101"]
    # A selection the person made there with QGIS's tools is left.
    layer.selectAll()
    dock.tabs.setCurrentIndex(0)
    assert layer.selectedFeatureCount() == 2
    dock.tabs.setCurrentWidget(panel)
    # A map tool of the tab let go with it (the area drawn would have gone into a form out of view).
    panel.buttons["new"].setChecked(True)
    assert iface.canvas.mapTool() is panel.draw_tool and "頂点をクリック" in panel.status.text()
    # Let go by the button: what to click goes with it (a person went on clicking the map, 2026-12-28).
    panel.buttons["new"].setChecked(False)
    assert iface.canvas.mapTool() is not panel.draw_tool and panel.status.text() == ""
    panel.buttons["new"].setChecked(True)
    dock.tabs.setCurrentIndex(0)
    assert iface.canvas.mapTool() is not panel.draw_tool and not panel.buttons["new"].isChecked()
    # 「自分」 likewise: its chosen area not left selected under 「共有」.
    assert wait_for(lambda: dock.table.rowCount() == 1 and "area" in my_layers()), (dock.table.rowCount(), set(my_layers()))
    dock.choose("a1")
    mine = my_layers()["area"]
    assert mine.selectedFeatureCount() == 1
    dock.tabs.setCurrentWidget(panel)
    assert mine.selectedFeatureCount() == 0
    dock.tabs.setCurrentIndex(0)
    assert mine.selectedFeatureCount() == 1


def test_the_list_keeps_its_choice_through_the_narrowing(org):
    """A chosen row hidden by the search came back unchosen while the form and the map kept the area."""
    p, _iface, places, _c, _fake = org
    dock, panel = panel_of(p)
    panel.buttons["map"].setChecked(True)
    layer = layer_of()
    panel.choose("NA-000101")
    panel.name.setText("横須賀港（本港）")
    panel._form_edited()
    panel.search.setText("長浦")
    assert panel.tree.selectedItems() == [] and panel.draft.key == "NA-000101" and layer.selectedFeatureCount() == 1
    panel.search.setText("")
    assert [i.text(0) for i in panel.tree.selectedItems()] == ["横須賀港"]
    assert panel.name.text() == "横須賀港（本港）" and layer.selectedFeatureCount() == 1
    # A 管理番号 typed (not saved): the form not taken for gone when the rows are read again, 「取消」 goes back to the area.
    panel.area_id.setText("NA-000150")
    panel._form_edited()
    panel.book.load()
    assert wait_for(lambda: not panel.book.loading)
    assert panel.draft is not None and panel.area_id.text() == "NA-000150"
    panel.cancel()
    assert panel.area_id.text() == "NA-000101" and panel.name.text() == "横須賀港" and panel.form.isVisibleTo(panel)
    # Another area chosen while one is saved: the list does not jump back to the saved one.
    panel.name.setText("横須賀")
    panel._form_edited()
    panel.save()
    panel.choose(next(k for k in panel._items if k != "NA-000101"))  # (長浦)
    assert wait_for(lambda: not panel._saving)
    assert [i.text(0) for i in panel.tree.selectedItems()] == ["長浦"] and panel.name.text() == "長浦"
    assert [f["name"] for f in layer.getSelectedFeatures()] == ["長浦"]
    assert any(r["attributes"].get("NAME") == "横須賀" for r in places.rows)
    # The settings read again: the form and the list's choice go together (the row could not be chosen again to edit it).
    panel._config_changed()
    assert panel.tree.selectedItems() == [] and panel.draft is None
    assert wait_for(lambda: panel.book.list is not None and not panel.book.loading)
    panel.choose("NA-000101")
    assert panel.draft is not None and panel.draft.key == "NA-000101"


def test_the_vertex_tool_gives_the_map_back(org, monkeypatch):
    """QGIS's vertex tool stayed the map's tool after 「頂点を編集」, with the vertices it had selected on the copy."""
    from qgis.gui import QgsMapTool, QgsMapToolPan

    from mikage.tests.qgis_fakes import QAction

    p, iface, _places, _c, _fake = org
    _dock, panel = panel_of(p)
    canvas = iface.canvas

    class VertexTool(QgsMapTool):
        """As QGIS's: what it selected let go when it is turned off."""

        def __init__(self, canvas):
            super().__init__(canvas)
            self.selected = []

        def deactivate(self):  # noqa: N802
            self.selected = []
            super().deactivate()

    vertex, pan = VertexTool(canvas), QgsMapToolPan(canvas)
    actions = {}
    for name, tool in (("actionVertexTool", vertex), ("actionPan", pan)):
        action = QAction(name, iface.window)
        action.triggered.connect(lambda _on=False, tool=tool: canvas.setMapTool(tool))
        actions[name] = action
        monkeypatch.setattr(iface, name, lambda action=action: action, raising=False)
    identify = QgsMapToolPan(canvas)  # (the person's own tool before)
    canvas.setMapTool(identify)

    def edit() -> None:
        """「頂点を編集」 on 横須賀港 (as saved), a vertex selected by QGIS's tool on the copy."""
        panel.cancel()
        panel.choose("NA-000101")
        panel.vertex_button.setChecked(True)
        assert panel._edit_layer is not None
        vertex.selected = [2] if canvas.mapTool() is vertex else []

    edit()
    assert canvas.mapTool() is vertex and vertex.selected == [2]
    panel.vertex_button.setChecked(False)
    assert canvas.mapTool() is identify and vertex.selected == []
    # Saved straight away: the same.
    _edit_vertices_of(panel, "NA-000101")
    vertex.selected = [1]
    panel.save_button.click()
    assert wait_for(lambda: not panel._saving)
    assert canvas.mapTool() is identify and vertex.selected == []
    # No tool before (or one of the plugin's): QGIS's pan.
    canvas.unsetMapTool(identify)
    edit()
    panel.cancel()
    assert canvas.mapTool() is pan and vertex.selected == []
    # Another tool taken meanwhile: that one stays.
    edit()
    canvas.setMapTool(identify)
    panel.vertex_button.setChecked(False)
    assert canvas.mapTool() is identify
    # The vertex tool in use already: off and on again (its selection on the copy goes).
    canvas.setMapTool(vertex)
    edit()
    assert vertex.selected == [2]
    panel.vertex_button.setChecked(False)
    assert canvas.mapTool() is vertex and vertex.selected == []
