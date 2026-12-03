"""
建物と地域の紐付け in the 「建物」 dock (ui/building_areas.py; tsudo 2026-12-03
「建物ドックに追加しよう。ジオメトリ的に関係があるところを簡単に紐付けられるように。
ただ、重なってなくてもできるようにして」): the box 「地域」 with the chosen
building's links, 「＋ 地域…」 offering the areas near it (meeting it or not,
each under its 上位の地域) with the 関係 offered, others by name or a click on
the map, 「編集…」 and 「外す」 (the import's link kept as 外した, made a link
again by adding it), 「地域にまとめて紐付け…」 for an area's buildings, and
only those who edit buildings change them. Also the lists of areas under
their 上位の地域 (共有 ▸ カテゴリー別, 「地域から…」).
"""
import json

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsCoordinateReferenceSystem, QgsPointXY, QgsProject, QgsRectangle, QgsSettings  # noqa: E402
from qgis.PyQt.QtCore import Qt  # noqa: E402

from mikage.core import building_areas as ba  # noqa: E402
from mikage.core import buildings as bl  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.features.buildings import Buildings  # noqa: E402
from mikage.features.images import Images  # noqa: E402
from mikage.features.plan import Plan  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.building_fakes import REST, _types, add_building_layers, buildings_config  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.ui.area_pick_dialog import AreaPickDialog  # noqa: E402

AREAS = "https://example.com/arcgis/rest/services/Alerts/FeatureServer/3"
CATEGORIES = "https://example.com/arcgis/rest/services/Alerts/FeatureServer/5"
S = "esriFieldTypeString"
ring = sample._sight_ring

#: The areas around the sample buildings (metres east and north of 横須賀本港's middle).
AREA_ROWS = [
    ("横須賀市", "NA-000101", "地名", "", "", ring(-3000, -3000, 3000, 3000)),
    ("横須賀本港", "NA-000102", "両方", "NA-000101", "PORT", ring(-200, -200, 200, 200)),
    ("東の岸壁", "NA-000110", "関心地域", "NA-000102", "PORT", ring(300, -50, 400, 50)),
    ("沖の泊地", "NA-000120", "関心地域", "", "PORT", ring(3000, -100, 3200, 100)),
    ("ドック地区", "NA-000130", "関心地域", "NA-000102", "", ring(-30, -70, 30, 20)),
    ("番号のない地域", None, "関心地域", "", "", ring(-450, -50, -300, 50)),
]


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    monkeypatch.setenv("USERNAME", "田中")
    fake = FakeEsri()
    add_building_layers(fake)
    layer = fake.add_layer(AREAS, FakeLayer({"NAME": S, "KIND": S, "NAMED_AREA_ID": S, "ACTIVE": "esriFieldTypeSmallInteger",
                                             "AREA_USE": S, "PARENT_ID": S, "CATEGORY_ID": S}, "esriGeometryPolygon"))
    for name, aid, use, parent, category, rings in AREA_ROWS:
        layer.add({"NAME": name, "NAMED_AREA_ID": aid, "ACTIVE": 1, "AREA_USE": use, "PARENT_ID": parent or None,
                   "CATEGORY_ID": category or None}, {"rings": [rings]})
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
    assert wait_for(lambda: dock.read_task is None and not dock._tasks and not dock._move_timer.isActive()
                    and dock.area_field.task is None and dock.bulk_task is None, ms), dock.status.text()


def open_dock(p, building="BLD-0002"):
    dock = p.docks["SatObsBuildings"]
    dock.show()
    idle(dock)
    book = dock.area_book()
    assert wait_for(lambda: book.list is not None), dock.status.text()
    dock.render()
    dock.choose(building)
    assert wait_for(lambda: dock.area_field.rows is not None), dock.status.text()
    idle(dock)
    return dock


def shown_links(dock):
    return [dock.area_field.list.item(i).text() for i in range(dock.area_field.list.count())]


def choose(field, name):
    field.list.setCurrentRow([i for i in range(field.list.count()) if field.list.item(i).text().startswith(name)][0])


def link_rows(fake, building):
    return {r["attributes"]["NAMED_AREA_ID"]: r["attributes"] for r in fake.layers[f"{REST}/4"].rows
            if r["attributes"]["BUILDING_ID"] == building}


def tree_rows(tree, columns=(0, 1, 2)):
    """(depth, cells) of every row, in order."""
    out = []

    def walk(item, depth):
        out.append((depth, tuple(item.text(c) for c in columns)))
        for i in range(item.childCount()):
            walk(item.child(i), depth + 1)

    for i in range(tree.topLevelItemCount()):
        walk(tree.topLevelItem(i), 0)
    return out


def near_dialog(dock):
    d = dock.area_field.add()
    assert d is not None and d.isVisible()
    assert wait_for(lambda: d.near is not None), d.status.text()
    return d


def test_the_areas_near_a_building_meeting_it_or_not_under_their_parents(plugin):
    p, fake, iface = plugin
    dock = open_dock(p)
    assert dock.area_box.isVisible()
    assert shown_links(dock) == ["横須賀本港（隣接）"]
    d = near_dialog(dock)
    # Within 500 m: the city (its centre in it), the port (linked already), the dock area 5 m off, the quay 235 m off, and an
    # area without a 管理番号; each under its 上位の地域 when that is listed; 沖の泊地 (2.9 km) not.
    rows = tree_rows(d.tree)
    assert [(depth, name) for depth, (name, _d, _k) in rows] == [
        (0, "横須賀市"), (1, "横須賀本港"), (2, "ドック地区"), (2, "東の岸壁"), (0, "番号のない地域")]
    cells = {name: (dist, kind) for _depth, (name, dist, kind) in rows}
    assert cells["横須賀市"] == ("重なる", "所属") and cells["横須賀本港"] == ("重なる", "紐付け済み（隣接）")
    assert cells["ドック地区"][1] == "隣接" and cells["東の岸壁"][1] == "隣接"
    assert 230 <= int(cells["東の岸壁"][0].split()[0]) <= 240
    item = d._items
    assert not item["NA-000102"].flags() & Qt.ItemFlag.ItemIsUserCheckable
    assert not item[[k for k in item if k.startswith("#")][0]].flags() & Qt.ItemFlag.ItemIsUserCheckable
    assert not d.buttons.button(d.buttons.StandardButton.Ok).isEnabled()
    # Two ticked: the quay as offered, the city as 関連 (selected, 「選んだ行の関係」).
    assert d.tick("NA-000110")
    d.tree.clearSelection()
    item["NA-000101"].setSelected(True)
    d.set_kind(ba.RELATED)
    assert d.ticked == {"NA-000110": ba.NEXT, "NA-000101": ba.RELATED}
    # 「選んだ行の関係」 shows the selected row's.
    assert d.kind_select.currentData() == ba.RELATED
    d.tree.clearSelection()
    item["NA-000110"].setSelected(True)
    assert d.kind_select.currentData() == ba.NEXT
    assert d.buttons.button(d.buttons.StandardButton.Ok).text() == "紐付ける（2）"
    d.accept()
    idle(dock)
    rows = link_rows(fake, "BLD-0002")
    assert (rows["NA-000110"]["LINK_KIND"], rows["NA-000110"]["SOURCE"], rows["NA-000110"]["CREATED_USER"]) == ("隣接", "手で紐付け", "田中")
    assert rows["NA-000101"]["LINK_KIND"] == "関連"
    assert shown_links(dock) == ["横須賀本港（隣接）", "東の岸壁（隣接）", "横須賀市（関連）"]
    assert "紐付けを保存（追加 2 件）" in dock.status.text()


def test_far_areas_by_the_distance_by_name_and_by_a_click(plugin):
    p, fake, iface = plugin
    dock = open_dock(p)
    d = near_dialog(dock)
    assert "NA-000120" not in [k for k in d._items]
    # Found by its name, however far: its distance (its shape is read with the areas of interest), offered as 関連.
    d.search.setText("沖の")
    rows = tree_rows(d.tree)
    assert rows[-1][1][0] == "沖の泊地" and rows[-1][1][1].endswith("km") and rows[-1][1][2] == "関連"
    d.search.setText("")
    # Within 5 km: listed, offered as 隣接.
    d.limit.setValue(5000)
    assert wait_for(lambda: d.near is not None and d.limit_read == 5000 and "NA-000120" in d.near), d.status.text()
    assert d._items["NA-000120"].text(2) == "隣接"
    d.limit.setValue(500)
    assert wait_for(lambda: d.near is not None and d.limit_read == 500 and "NA-000120" not in d.near), d.status.text()
    # A click on the map in the far area: it is listed and ticked.
    d.pick_button.setChecked(True)
    assert iface.canvas.mapTool() is d.picker.tool
    x, y = sample._sight_at(3100, 0)
    d.picker.tool.canvasClicked.emit(QgsPointXY(x, y), Qt.MouseButton.LeftButton)
    assert wait_for(lambda: "NA-000120" in d.ticked), d.status.text()
    assert d._items["NA-000120"].checkState(0) == Qt.CheckState.Checked
    d.reject()
    assert iface.canvas.mapTool() is not d.picker.tool
    assert link_rows(fake, "BLD-0002").keys() == {"NA-000102"}


def test_a_link_edited_taken_off_and_the_imports_kept_as_taken_off(plugin):
    p, fake, iface = plugin
    fake.layers[f"{REST}/4"].add({"BUILDING_ID": "BLD-0003", "NAMED_AREA_ID": "NA-000130", "LINK_KIND": "所属",
                                  "SOURCE": ba.AUTO_SOURCE})
    dock = open_dock(p, "BLD-0003")
    field = dock.area_field
    assert shown_links(dock) == ["横須賀本港（所属）", "ドック地区（所属）"]
    # 「編集…」: its 関係 and note, the plugin's from now on.
    choose(field, "横須賀本港")
    edit = field.edit()
    edit.kind_select.setCurrentIndex(edit.kind_select.findData(ba.NEXT))
    edit.note_edit.setText("岸壁側")
    edit.accept()
    idle(dock)
    row = link_rows(fake, "BLD-0003")["NA-000102"]
    assert (row["LINK_KIND"], row["NOTE"], row["SOURCE"]) == ("隣接", "岸壁側", "手で紐付け")
    # 「外す」 the import's: kept as 外した (not shown, never made again by the import).
    choose(field, "ドック地区")
    assert field.remove()
    idle(dock)
    row = link_rows(fake, "BLD-0003")["NA-000130"]
    assert (row["LINK_KIND"], row["SOURCE"]) == ("外した", "手で紐付け")
    assert shown_links(dock) == ["横須賀本港（隣接）"]
    # Added again: that row is a link again (no second row).
    d = near_dialog(dock)
    assert d.tick("NA-000130", ba.IN)
    d.accept()
    idle(dock)
    rows = [r for r in fake.layers[f"{REST}/4"].rows if r["attributes"]["BUILDING_ID"] == "BLD-0003"
            and r["attributes"]["NAMED_AREA_ID"] == "NA-000130"]
    assert len(rows) == 1 and rows[0]["attributes"]["LINK_KIND"] == "所属"
    # 「外す」 one of the plugin's: deleted.
    choose(field, "横須賀本港")
    assert field.remove()
    idle(dock)
    assert "NA-000102" not in link_rows(fake, "BLD-0003")


def test_an_areas_buildings_in_and_around_it_at_once(plugin):
    p, fake, iface = plugin
    dock = open_dock(p, "BLD-0001")
    book = dock.area_book()
    d = dock.link_area_buildings(book.find_id("NA-000130"))
    assert d is not None
    assert wait_for(lambda: d.near is not None), d.status.text()
    rows = {r[1][0]: r[1] for r in tree_rows(d.tree)}
    # The warehouse and the hangar in it (ticked, 所属), the neighbour 5 m off (not ticked, 隣接).
    assert set(rows) == {"倉庫（サンプル）", "格納庫（サンプル、LOD3）", "隣の建物（サンプル）"}
    assert rows["倉庫（サンプル）"][1:] == ("重なる・中", "所属") and rows["隣の建物（サンプル）"][2] == "隣接"
    assert d.ticked == {"BLD-0001": ba.IN, "BLD-0003": ba.IN}
    assert "中 2 棟・周り 1 棟" in d.status.text()
    d.accept()
    idle(dock)
    assert link_rows(fake, "BLD-0001")["NA-000130"]["LINK_KIND"] == "所属"
    assert link_rows(fake, "BLD-0003")["NA-000130"]["SOURCE"] == "手で紐付け"
    assert "NA-000130" not in link_rows(fake, "BLD-0002")
    assert "ドック地区（所属）" in shown_links(dock)
    assert "「ドック地区」に 2 棟" in dock.status.text()
    # Opened again on the area: the linked ones are shown as such (not ticked again); the rest ticked by hand.
    d = dock.link_area_buildings(book.find_id("NA-000130"))
    assert wait_for(lambda: d.near is not None), d.status.text()
    assert d.ticked == {} and d._items["BLD-0001"].text(2) == "紐付け済み（所属）"
    d.tick_all(True)
    assert d.ticked == {"BLD-0002": ba.NEXT}
    d._items["BLD-0002"].setSelected(True)
    assert d.kind_select.isEnabled() and d.kind_select.currentData() == ba.NEXT
    d.set_kind(ba.RELATED)
    assert d.ticked == {"BLD-0002": ba.RELATED} and d.kind_select.currentData() == ba.RELATED
    d.reject()


def test_the_bulk_list_starts_on_the_chosen_buildings_area_or_a_click(plugin):
    p, fake, iface = plugin
    dock = open_dock(p, "BLD-0001")
    # The warehouse's 所属 (横須賀市 and 横須賀本港 in the sample): the first is chosen.
    d = dock.link_area_buildings()
    assert d.area is not None and d.area.id == "NA-000101"
    assert wait_for(lambda: d.near is not None), d.status.text()
    d.pick_button.setChecked(True)
    x, y = sample._sight_at(350, 0)
    d.picker.tool.canvasClicked.emit(QgsPointXY(x, y), Qt.MouseButton.LeftButton)
    assert wait_for(lambda: d.area.id == "NA-000110" and d.near is not None), d.status.text()
    assert not d.pick_button.isChecked()
    # 東の岸壁: no building in it; three around.
    assert d.ticked == {} and len(d.near) == 3
    d.reject()


def test_only_those_who_edit_buildings_change_the_links(plugin):
    p, fake, iface = plugin
    dock = open_dock(p)
    dock.set_allows(lambda feature: feature != bl.EDIT)
    dock.roles_changed()
    assert dock.area_box.isVisible() and shown_links(dock) == ["横須賀本港（隣接）"]
    assert not dock.area_field.buttons.isVisible() and not dock.buttons["areas"].isVisible()
    assert dock.area_field.add() is None and dock.link_area_buildings() is None
    dock.set_allows(lambda _feature: True)
    dock.roles_changed()
    assert dock.area_field.buttons.isVisible()


def test_the_areas_under_their_parents_in_the_shared_list_and_the_picker(plugin):
    p, fake, iface = plugin
    dock = open_dock(p)
    book = dock.area_book()
    # 「地域から…」: each under its 上位の地域 when that is listed.
    picker = AreaPickDialog(book)
    rows = [(depth, cells[0]) for depth, cells in tree_rows(picker.tree, (0,))]
    assert (1, "横須賀本港") in rows and (2, "東の岸壁") in rows and (2, "ドック地区") in rows and (0, "沖の泊地") in rows
    picker.search.setText("岸壁")
    assert tree_rows(picker.tree, (0,)) == [(0, ("東の岸壁",))]
    picker.close()


def test_the_shared_list_by_category_hangs_areas_under_their_parent(plugin):
    p, fake, iface = plugin
    dock = p.api.interests
    dock.show()
    dock.tabs.setCurrentWidget(dock.org)
    panel = dock.org
    assert wait_for(lambda: panel.book.list is not None and not panel.book.loading)
    panel.render()
    tree = panel.tree
    # By category (the default) with the areas of interest: the quay and the dock area under 横須賀本港 (its 上位の地域, shown
    # too) whatever their own category; 横須賀本港's own 上位 (横須賀市, a place name) is not shown, so it is at the top of 港湾.
    assert [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())] == ["港湾（4）", "（カテゴリーなし）（1）"]
    port = tree.topLevelItem(0)
    assert [port.child(i).text(0) for i in range(port.childCount())] == ["横須賀本港", "沖の泊地"]
    main = port.child(0)
    assert [(main.child(i).text(0), main.child(i).text(3)) for i in range(main.childCount())] == [("ドック地区", ""), ("東の岸壁", "港湾")]
    # Every 用途: 横須賀市 shown, so 横須賀本港 under it (in 横須賀市's place: no category).
    from mikage.ui import org_areas_panel

    panel.show_select.setCurrentIndex(panel.show_select.findData(org_areas_panel.SHOW_ALL))
    assert [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())] == ["港湾（1）", "（カテゴリーなし）（5）"]
    none = tree.topLevelItem(1)
    city = next(none.child(i) for i in range(none.childCount()) if none.child(i).text(0) == "横須賀市")
    assert city.child(0).text(0) == "横須賀本港" and city.child(0).childCount() == 2
