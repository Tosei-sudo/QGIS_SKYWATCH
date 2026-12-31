"""
個人の関心地域・地点 in QGIS (tsudo, 2026-11-14): each person's own points and
areas (Esri, the settings file's `interests`) named first in the 新着画像
cards' 「写っている地物」 (ui/feed_web.py), and edited in their dock 「関心地域・地点」.
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import (  # noqa: E402
    QgsCoordinateReferenceSystem, QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsRectangle, QgsSettings, QgsVectorLayer,
)
from qgis.gui import QgsLayerTreeMapCanvasBridge, QgsMapCanvas  # noqa: E402

from mikage.core.interests import POINT  # noqa: E402
from mikage.qgis_io import qsettings  # noqa: E402
from mikage.qgis_io.interests_io import layers_of  # noqa: E402
from mikage.tests.fake_esri import FakeLayer  # noqa: E402
from mikage.tests.feed_page import page_search  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_feed_web import config_of, plugin, sections, write_config  # noqa: E402,F401
from mikage.ui.interests_dock import ON_MAP_KEY  # noqa: E402

POINTS = "https://example.com/arcgis/rest/services/MIKAGE/FeatureServer/25"
AREAS = "https://example.com/arcgis/rest/services/MIKAGE/FeatureServer/26"
S, T = "esriFieldTypeString", "esriFieldTypeDate"
FIELDS = {"INTEREST_ID": S, "INTEREST_NAME": S, "OWNER_USER": S, "COLOR": S, "NOTE": S, "UPDATED_DATE": T, "CREATED_USER": S}


@pytest.fixture
def interests(plugin, monkeypatch):  # noqa: F811
    p, iface, fake, tmp_path = plugin
    monkeypatch.setenv("USERNAME", "tsudo")
    iface.canvas.setExtent(QgsRectangle(139, 35, 141, 36))
    points = fake.add_layer(POINTS, FakeLayer(dict(FIELDS), "esriGeometryPoint"))
    areas = fake.add_layer(AREAS, FakeLayer(dict(FIELDS), "esriGeometryPolygon"))
    # Card A covers 139.6–139.8 / 35.5–35.7, B 140.0–140.2, C 139.5–139.55 / 35.0–35.05.
    points.add({"INTEREST_ID": "p1", "INTEREST_NAME": "横須賀の岸壁", "OWNER_USER": "TSUDO", "COLOR": "#1e3a8a"}, {"x": 139.66, "y": 35.6})
    points.add({"INTEREST_ID": "p2", "INTEREST_NAME": "佐藤さんの港", "OWNER_USER": "sato", "COLOR": "#dc2626"}, {"x": 139.7, "y": 35.6})
    areas.add({"INTEREST_ID": "a1", "INTEREST_NAME": "房総の沖", "OWNER_USER": "tsudo", "COLOR": "pink"},
              {"rings": [[[140.15, 35.65], [140.15, 35.9], [140.4, 35.9], [140.4, 35.65], [140.15, 35.65]]]})
    config = config_of(tmp_path)
    config["interests"] = {"points": POINTS, "areas": AREAS, "label": "私の関心"}
    write_config(tmp_path, config)
    p.api.reload_config()
    assert p.api.problems == [], p.api.problems
    QgsSettings().remove(qsettings.key(ON_MAP_KEY))
    yield p, iface, points, areas, fake
    QgsSettings().remove(qsettings.key(ON_MAP_KEY))


def test_the_cards_name_my_points_and_areas_first(interests):
    p, _iface, _points, _areas, fake = interests
    a = sections(p, "A")
    # Mine only (another person's in the same layer never), in its colour, before the catalog's layers.
    assert a[0] == ("私の関心（1 件）", [("横須賀の岸壁", "#1e3a8a")]) and a[1][0].startswith("施設")
    assert "佐藤さん" not in str(a)
    assert sections(p, "B")[0] == ("私の関心（1 件）", [("房総の沖", "#ffc0cb")])
    assert sections(p, "C")[0] == ("私の関心（0 件）", [("なし", None)])
    # Added in the dock: every card at once (nothing asked of Esri per card).
    dock = p.api.interests
    dock.show()
    assert wait_for(lambda: dock.table.rowCount() == 2)
    dock._clicked(QgsPointXY(139.52, 35.02))
    dock.name.setText("小さな島")
    dock._form_edited()
    dock.save()
    assert wait_for(lambda: sections(p, "C")[0] == ("私の関心（1 件）", [("小さな島", "#2563eb")]) or "小さな島" in str(sections(p, "C")[0]))
    asked = len(fake.asked)
    sections(p, "C")
    # Only the search went to Esri: no query of the person's items per card.
    assert not [u for u, _ in fake.asked[asked:] if u.startswith((POINTS, AREAS))]


def test_a_new_one_started_lets_go_of_the_one_chosen(interests):
    """A name typed for the new one before its place was given renamed the one chosen (2026-12-28)."""
    p, iface, points, areas, _fake = interests
    dock = p.api.interests
    dock.show()
    assert wait_for(lambda: dock.table.rowCount() == 2)
    for key, tool in (("point", dock.point_tool), ("area", dock.draw_tool)):
        dock.choose("p1")
        assert dock.draft is not None and dock.form.isVisible()
        dock.buttons[key].setChecked(True)
        assert dock.draft is None and not dock.form.isVisible() and not dock.chosen()
        assert dock.buttons[key].isChecked() and iface.canvas.mapTool() is tool
        dock.buttons[key].setChecked(False)
        assert iface.canvas.mapTool() is not tool


def test_a_click_on_a_blank_map_is_no_point(interests, monkeypatch):
    """A new project with no layer: a pixel is a degree, and the top left was 「南緯 20 度・東経 138 度」."""
    p, iface, points, areas, _fake = interests
    dock = p.api.interests
    dock.show()
    assert wait_for(lambda: dock.table.rowCount() == 2)
    dock.buttons["point"].setChecked(True)
    monkeypatch.setattr(dock, "canvas", QgsMapCanvas())
    dock._clicked(QgsPointXY(138, -20))
    assert dock.status.text().startswith("地図に表示中のものなし") and dock.draft is None and dock.buttons["point"].isChecked()


def test_a_blank_map_goes_around_ones_only_point(interests, monkeypatch):
    """
    QGIS moves a blank map to its first layer: 1:1 for one point alone (a click anywhere the same place, 2026-12-28
    ありえない操作の検証).
    """
    p, iface, points, areas, _fake = interests
    dock = p.api.interests
    dock.show()
    assert wait_for(lambda: dock.table.rowCount() == 2)
    dock.book.items = [i for i in dock.book.items if i.kind == POINT]
    dock._map_toggled(False)
    assert wait_for(lambda: not QgsProject.instance().mapLayers())
    canvas = QgsMapCanvas()
    canvas.resize(800, 600)
    bridge = QgsLayerTreeMapCanvasBridge(QgsProject.instance().layerTreeRoot(), canvas)
    monkeypatch.setattr(dock, "canvas", canvas)
    dock._map_toggled(True)
    assert wait_for(lambda: canvas.scale() > 1000 and canvas.extent().contains(QgsPointXY(139.66, 35.6)))
    assert canvas.extent().width() < 0.1
    # Where the person has gone since is left.
    canvas.zoomScale(500_000)
    dock._map_toggled(False)
    dock._map_toggled(True)
    APP.processEvents()
    assert canvas.scale() == pytest.approx(500_000)
    del bridge


def test_the_dock_adds_edits_and_deletes_my_items(interests):
    p, iface, points, areas, _fake = interests
    dock = p.api.interests
    dock.show()
    assert wait_for(lambda: dock.table.rowCount() == 2)
    assert [dock.table.item(r, 0).text() for r in range(2)] == ["房総の沖", "横須賀の岸壁"]
    assert "tsudo さん" in dock.note.text() and dock.buttons["point"].isEnabled() and dock.buttons["area"].isEnabled()
    # None found: why in the list (tsudo 2026-12-28).
    dock.search.setText("ない名前")
    assert dock.empty.shown_text() == "該当する関心地域なし（全 2 件）。絞り込み中: 「ない名前」"
    dock.search.clear()
    assert dock.empty.shown_text() == ""
    # 地点を追加: a click, then a name, then 保存.
    dock.buttons["point"].setChecked(True)
    assert iface.canvas.mapTool() is dock.point_tool and "地図をクリック" in dock.status.text()
    # Let go by the button: what to click goes with it.
    dock.buttons["point"].setChecked(False)
    assert iface.canvas.mapTool() is not dock.point_tool and dock.status.text() == ""
    dock.buttons["point"].setChecked(True)
    assert iface.canvas.mapTool() is dock.point_tool
    # A click off the earth (a UTM map zoomed far out): said, the button stays on for another click.
    crs = iface.canvas.mapSettings().destinationCrs()
    iface.canvas.setDestinationCrs(QgsCoordinateReferenceSystem("EPSG:32654"))
    dock._clicked(QgsPointXY(3e7, 0))
    assert "UTM zone 54N）では位置の読み込み不可の場所" in dock.status.text() and dock.buttons["point"].isChecked()
    iface.canvas.setDestinationCrs(crs)
    dock._clicked(QgsPointXY(139.9, 35.4))
    assert iface.canvas.mapTool() is not dock.point_tool and not dock.buttons["point"].isChecked()
    assert dock.form.isVisible() and dock.form.title() == "新しい地点" and dock.save_button.isEnabled()
    dock.save()
    assert "名前を入力して" in dock.status.text() and len(points.rows) == 2
    dock.name.setText("観音崎")
    dock.memo.setPlainText("夜も見る")
    dock._form_edited()
    dock.save()
    assert wait_for(lambda: dock.table.rowCount() == 3 and not dock._saving)
    row = next(r for r in points.rows if r["attributes"]["INTEREST_NAME"] == "観音崎")
    assert row["attributes"]["OWNER_USER"] == "tsudo" and row["attributes"]["NOTE"] == "夜も見る" and row["geometry"]["x"] == pytest.approx(139.9)
    assert [i.name for i in dock.chosen()] == ["観音崎"] and dock.form.title() == "「観音崎」の編集"
    # 地域を追加: a polygon drawn.
    dock.buttons["area"].setChecked(True)
    assert iface.canvas.mapTool() is dock.draw_tool
    dock._drawn([[139.0, 35.0], [139.2, 35.0], [139.2, 35.2]])
    assert dock.form.title() == "新しい地域" and dock.shape.text() == "地域（頂点 3）"
    dock.name.setText("相模湾")
    dock._form_edited()
    dock.save()
    assert wait_for(lambda: dock.table.rowCount() == 4 and not dock._saving)
    assert len(areas.rows) == 2
    # Edited: the colour and the shape (形を描き直す), the same row.
    dock.choose(next(i.id for i in dock.shown if i.name == "相模湾"))
    dock.color.setColor(dock.color.color().fromRgb(0, 128, 0))
    dock.reshape_button.setChecked(True)
    assert iface.canvas.mapTool() is dock.draw_tool
    dock._drawn([[139.0, 35.0], [139.3, 35.0], [139.3, 35.3], [139.0, 35.3]])
    assert dock.shape.text() == "地域（頂点 4）" and dock.save_button.isEnabled()
    dock.save()
    assert wait_for(lambda: not dock._saving and dock.book.find(dock.chosen()[0].id).color == "#008000")
    assert len(areas.rows) == 2 and areas.rows[1]["attributes"]["COLOR"] == "#008000"
    # 取り消し on a chosen one: back to what is saved.
    dock.name.setText("別の名前")
    dock._form_edited()
    dock.cancel()
    assert dock.name.text() == "相模湾"
    # 削除: the chosen ones.
    dock.choose(next(i.id for i in dock.shown if i.name == "観音崎"))
    dock.delete(confirm=False)
    assert wait_for(lambda: dock.table.rowCount() == 3 and not dock._saving)
    assert [r["attributes"]["INTEREST_NAME"] for r in points.rows] == ["横須賀の岸壁", "佐藤さんの港"]


def test_what_is_typed_for_another_one_while_one_is_saved_stays(interests):
    import threading

    p, iface, points, areas, fake = interests
    dock = p.api.interests
    dock.show()
    assert wait_for(lambda: dock.table.rowCount() == 2)
    hold = threading.Event()
    answer = fake.answer

    def slow(url, form):
        if url.endswith("/applyEdits"):
            hold.wait(10)
        return answer(url, form)

    fake.answer = slow
    dock.choose(next(i.id for i in dock.shown if i.name == "横須賀の岸壁"))
    dock.name.setText("横須賀の岸壁（北）")
    dock._form_edited()
    dock.save()
    assert dock._saving
    # Meanwhile another chosen and its name typed (not saved yet).
    dock.choose(next(i.id for i in dock.shown if i.name == "房総の沖"))
    dock.name.setText("房総の沖（南）")
    dock._form_edited()
    hold.set()
    assert wait_for(lambda: not dock._saving)
    assert any(r["attributes"]["INTEREST_NAME"] == "横須賀の岸壁（北）" for r in points.rows)
    # The form still has what was typed for the other one, on it.
    assert dock.name.text() == "房総の沖（南）" and dock.draft is not None and dock.draft.name == "房総の沖（南）"
    assert [i.name for i in dock.chosen()] == ["房総の沖"]


def test_new_from_the_selected_feature(interests):
    p, iface, _points, _areas, _fake = interests
    dock = p.api.interests
    dock.show()
    assert wait_for(lambda: dock.table.rowCount() == 2)
    layer = QgsVectorLayer("Polygon?crs=EPSG:4326&field=name:string", "港湾区域", "memory")
    f = QgsFeature(layer.fields())
    f.setAttributes(["横浜港"])
    f.setGeometry(QgsGeometry.fromWkt("POLYGON((139.6 35.4, 139.7 35.4, 139.7 35.5, 139.6 35.4))"))
    layer.dataProvider().addFeatures([f])
    QgsProject.instance().addMapLayer(layer)
    iface.setActiveLayer(layer)
    dock.from_selection()
    assert "先に作業中のレイヤーで地物を選択" in dock.status.text() and dock.draft is None
    layer.selectAll()
    dock.from_selection()
    assert dock.draft.kind == "area" and dock.name.text() == "横浜港" and dock.shape.text() == "地域（頂点 3）"


def test_on_the_map_as_two_layers(interests):
    p, iface, _points, _areas, _fake = interests
    dock = p.api.interests
    project = QgsProject.instance()
    dock.show()
    assert wait_for(lambda: dock.table.rowCount() == 2)
    # On by default once the person has items: 「関心地点」「関心地域」, each item in its colour, labelled.
    assert wait_for(lambda: set(layers_of()) == {"point", "area"})
    shown = layers_of()
    assert [f["name"] for f in shown["point"].getFeatures()] == ["横須賀の岸壁"]
    assert shown["area"].featureCount() == 1 and shown["point"].customProperty("skipMemoryLayersCheck") == 1
    assert shown["point"].readOnly() and shown["point"].labelsEnabled() and dock.buttons["map"].isChecked()
    # Chosen in the dock: selected on the map.
    dock.choose("p1")
    assert shown["point"].selectedFeatureCount() == 1 and shown["area"].selectedFeatureCount() == 0
    # A new project (every layer goes): back again.
    other = QgsVectorLayer("Point?crs=EPSG:4326", "ほか", "memory")
    project.addMapLayer(other)
    project.removeAllMapLayers()
    iface.newProjectCreated.emit()
    assert wait_for(lambda: set(layers_of()) == {"point", "area"})
    # Taken away by hand (other layers stay): not shown again until 「地図に表示」.
    project.addMapLayer(QgsVectorLayer("Point?crs=EPSG:4326", "ほか", "memory"))
    project.removeMapLayer(layers_of()["point"].id())
    assert not QgsSettings().value(qsettings.key(ON_MAP_KEY), True, type=bool)
    iface.newProjectCreated.emit()
    wait_for(lambda: False, ms=300)
    assert set(layers_of()) == {"area"}
    dock.buttons["map"].setChecked(False)
    assert layers_of() == {}
    dock.buttons["map"].setChecked(True)
    assert set(layers_of()) == {"point", "area"} and QgsSettings().value(qsettings.key(ON_MAP_KEY), True, type=bool)


def test_without_the_settings_or_a_user_name(plugin, monkeypatch):  # noqa: F811
    p, *_ = plugin
    dock = p.api.interests
    dock.show()
    assert "interests" in dock.note.text() and not dock.buttons["point"].isEnabled()
    assert dock.empty.shown_text() == "関心地域は使用不可（管理者に連絡）"
    # No interests: the cards as before (no section).
    assert [heading for heading, _lines in sections(p, "A")] == ["施設（2 件）"]


def view_around(canvas, w, s, e, n):
    """The map shown around a box (WGS 84), 800 × 600 pixels: a click reaches a part 8 pixels away."""
    from qgis.core import QgsRectangle

    from mikage.qgis_io.geometry import from_wgs84

    canvas.resize(800, 600)
    canvas.setExtent(from_wgs84(canvas.mapSettings().destinationCrs()).transformBoundingBox(QgsRectangle(w, s, e, n)))


def test_an_area_of_several_parts(interests):
    """関心地域のマルチポリゴン (tsudo 2026-12-03): 「部分を足す」「部分を消す」 and several features as one area."""
    p, iface, _points, areas, _fake = interests
    dock = p.api.interests
    dock.show()
    assert wait_for(lambda: dock.table.rowCount() == 2)
    dock.choose("a1")
    assert dock.shape.text() == "地域（頂点 4）" and not dock.add_part_button.isHidden() and dock.add_part_button.isEnabled()
    assert not dock.remove_part_button.isEnabled()  # one part: none to take away
    # 部分を足す: a polygon apart added as it is.
    dock.add_part_button.setChecked(True)
    assert iface.canvas.mapTool() is dock.draw_tool
    dock._drawn([[140.5, 35.7], [140.6, 35.7], [140.6, 35.8]])
    assert dock.shape.text() == "地域（2 か所・頂点 7）" and "部分を追加（2 か所" in dock.status.text()
    assert not dock.add_part_button.isChecked() and dock.remove_part_button.isEnabled() and dock.save_button.isEnabled()
    # One overlapping a part: merged with it.
    dock.add_part_button.setChecked(True)
    dock._drawn([[140.35, 35.7], [140.45, 35.7], [140.45, 35.8], [140.35, 35.8]])
    assert dock.shape.text().startswith("地域（2 か所") and "重なる部分と結合" in dock.status.text()
    dock.save()
    assert wait_for(lambda: not dock._saving and len(areas.rows[0]["geometry"]["rings"]) == 2)
    # 部分を消す: a click beside every part does nothing; one on the part apart takes it (the last one stays).
    view_around(iface.canvas, 139.0, 35.0, 141.0, 36.5)
    dock.remove_part_button.setChecked(True)
    assert iface.canvas.mapTool() is dock.point_tool
    dock._clicked(QgsPointXY(139.0, 30.0))
    assert "部分なし" in dock.status.text() and dock.remove_part_button.isChecked()
    dock._clicked(QgsPointXY(140.58, 35.72))
    assert dock.shape.text().startswith("地域（頂点") and "残り 1 か所" in dock.status.text()
    assert not dock.remove_part_button.isChecked() and iface.canvas.mapTool() is not dock.point_tool
    dock.cancel()
    assert dock.shape.text().startswith("地域（2 か所")
    # A point has no parts.
    dock.choose("p1")
    assert dock.add_part_button.isHidden() and dock.remove_part_button.isHidden()
    # Several polygons selected: one area of their parts (the overlapping ones merged).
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
    dock.from_selection()
    assert dock.draft.kind == "area" and dock.name.text() == "横浜港" and dock.shape.text().startswith("地域（2 か所")
    assert "選択 3 件を 1 つの地域に: 2 か所" in dock.status.text()


def test_the_new_images_page_searches_over_one_of_mine(interests):
    """新着画像（ブラウザ）'s 範囲 「私の関心」 (the settings file's label): a point (the images over it) or an area of mine."""
    p, _iface, _points, _areas, _fake = interests
    web = p.feed_web
    assert wait_for(lambda: "interest" not in web.areas()["pending"])
    offered = web.areas()
    assert offered["labels"]["interest"] == "私の関心"
    assert [(i["name"], i["point"]) for i in offered["interest"]] == [("房総の沖", False), ("横須賀の岸壁", True)]
    week = {"acquired": {"kind": "days", "days": 7}}
    found = page_search(web.feed, {**week, "area": {"kind": "interest", "id": "p1", "name": "横須賀の岸壁"}})
    assert [i["id"] for i in found["images"]] == ["A"] and found["area"] == {"points": [[139.66, 35.6]]}
    found = page_search(web.feed, {**week, "area": {"kind": "interest", "id": "a1", "name": "房総の沖"}})
    assert [i["id"] for i in found["images"]] == ["B"]
    with pytest.raises(Exception, match="個人の関心地域・地点「佐藤さんの港」なし"):
        page_search(web.feed, {**week, "area": {"kind": "interest", "id": "p2", "name": "佐藤さんの港"}})
