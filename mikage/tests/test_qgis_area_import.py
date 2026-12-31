"""
共有の関心地域の取り込み・一括編集 in QGIS (tsudo 2026-12-07 「共有の関心地域、外部からインポートできるように
したいのと、一括編集機能がほしい」; design as recommended): a file or a project layer read through OGR, the dry
run's table and ticks, the import (numbered, the areas chosen in the list), its undo, the menu entry; the chosen
areas (a category's row: the areas under it) changed together, the confirmation and 「元に戻す」.
"""
import json

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsFeature, QgsGeometry, QgsProject, QgsVectorLayer  # noqa: E402
from qgis.PyQt.QtCore import Qt  # noqa: E402

from mikage.core import area_import as ai  # noqa: E402
from mikage.core.area_bulk import BulkChange  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_feed_web import plugin  # noqa: E402,F401
from mikage.tests.test_qgis_org_areas import org, panel_of  # noqa: E402,F401
from mikage.ui import org_areas_panel  # noqa: E402
from mikage.ui.more_menu import wanted  # noqa: E402


def polygon(w, s, e, n):
    return {"type": "Polygon", "coordinates": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}


def write_geojson(path, features):
    path.write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": props, "geometry": geom} for props, geom in features]}, ensure_ascii=False), encoding="utf-8")
    return str(path)


def lines_of(d):
    """The dry run's table: (取り込む, 結果, 名前, 管理番号) by name."""
    out = {}
    for i in range(d.table.rowCount()):
        tick = d.table.item(i, 0)
        on = None if not tick.flags() & Qt.ItemFlag.ItemIsUserCheckable else tick.checkState() == Qt.CheckState.Checked
        out[d.table.item(i, 2).text() or d.table.item(i, 4).text()] = (on, d.table.item(i, 1).text(), d.table.item(i, 3).text(),
                                                                         d.table.item(i, 5).text())
    return out


def open_import(panel):
    assert wanted(panel.buttons["import"]) and panel.buttons["import"].isEnabled()
    panel.buttons["import"].click()
    d = panel.import_dialog
    assert d is not None and d.isVisible() and d.windowTitle() == "共有の関心地域の取り込み"
    return d


def test_areas_imported_from_a_file_and_the_import_undone(org, tmp_path):
    p, _iface, places, _c, _fake = org
    _dock, panel = panel_of(p)
    def attributes():  # (the editor tracking's aside)
        return [{k: v for k, v in r["attributes"].items() if not k.startswith("UPDATED_")} for r in places.rows]

    before = attributes()
    path = write_geojson(tmp_path / "areas.geojson", [
        # 横須賀港 by its 管理番号: カテゴリー changed (by its name), the empty よみがな kept, the same shape.
        ({"NAME": "横須賀港", "NAMED_AREA_ID": "na-000101", "CATEGORY_ID": "軍港", "NAME_KANA": ""}, polygon(139.65, 35.55, 139.70, 35.60)),
        # New, with a 種類 the settings do not have (no kinds: no item) and a 国 of its own.
        ({"NAME": "猿島", "COUNTRY_CODE": "JP", "NOTE": "無人島"}, polygon(139.80, 35.28, 139.82, 35.30)),
        # 長浦's name without a 管理番号: not ticked at first.
        ({"NAME": "長浦"}, polygon(140.05, 35.5, 140.1, 35.6)),
        # A point: left out unless points are taken as circles.
        ({"NAME": "灯台"}, {"type": "Point", "coordinates": [139.75, 35.25]}),
    ])
    d = open_import(panel)
    assert "いま 3 件" in d.target.text()
    assert d.choose_file(path)
    assert "地物 4 件（面 3・点 1）" in d.source_note.text() and "EPSG:4326" in d.source_note.text()
    # Columns guessed from the layer's own field names; 用途 for new areas 関心地域 by default.
    assert d.combos["name"].currentData() == "NAME" and d.combos["id"].currentData() == "NAMED_AREA_ID"
    assert d.combos["category"].currentData() == "CATEGORY_ID" and d.combos["note"].currentData() == "NOTE"
    assert d.defaults["use"].currentData() == "関心地域"
    assert not d.import_button.isEnabled() and d.try_button.isEnabled()
    d.try_button.click()
    assert wait_for(lambda: d.plan is not None)
    shown = lines_of(d)
    assert shown["横須賀港"][:3] == (True, "更新", "NA-000101") and "カテゴリー" in shown["横須賀港"][3] and "形" not in shown["横須賀港"][3]
    assert shown["猿島"][:3] == (True, "新規", "（自動）")
    assert shown["長浦"][:2] == (False, "新規") and "同じ名前" in shown["長浦"][3]
    assert shown["灯台"][:2] == (None, "取り込み不可") and "面の形なし" in shown["灯台"][3]
    assert d.import_button.text() == "取り込み（2 件）"
    # Points as circles: the dry run is asked again.
    d.points.setChecked(True)
    assert d.plan is None and not d.import_button.isEnabled()
    d.try_run()
    assert lines_of(d)["灯台"][:2] == (True, "新規") and d.import_button.text() == "取り込み（3 件）"
    d.tick(next(line.key for line in d.plan.lines if line.area is not None and line.area.name == "灯台"), False)
    assert d.import_button.text() == "取り込み（2 件）"

    assert d.run_import(ask=False)
    assert wait_for(lambda: not d._running and d.result is not None), d.status.text()
    assert d.status.text() == "取り込み: 新規 1 件・更新 1 件" and d.undo_button.isEnabled()
    rows = {r["attributes"]["NAME"]: r for r in places.rows}
    assert len(places.rows) == 4 and rows["横須賀港"]["attributes"]["CATEGORY_ID"] == "PORT-NAVAL"
    assert rows["横須賀港"]["attributes"]["NAME_KANA"] == "よこすかこう"
    new = rows["猿島"]["attributes"]
    assert new["NAMED_AREA_ID"] == "NA-000102" and new["AREA_USE"] == "関心地域" and new["NOTE"] == "無人島"
    assert new["COUNTRY_CODE"] == "JP"
    # In the tab: said, the list read again, the areas imported chosen (the form empty: two areas).
    assert wait_for(lambda: panel.status.text().startswith("取り込み: 新規 1 件・更新 1 件")), panel.status.text()
    assert sorted(a.name for a in panel.chosen()) == ["横須賀港", "猿島"]
    assert panel.buttons["bulk"].isVisible() and panel.buttons["bulk"].text() == "一括編集（2 件）…"

    # 今回の取り込みを取り消し: the new area deleted, 横須賀港 as it was.
    assert d.undo(ask=False)
    assert wait_for(lambda: not d._running and d.result is None), d.status.text()
    assert d.status.text() == "今回の取り込みを取り消した" and not d.undo_button.isEnabled()
    assert attributes() == before
    assert places.rows[1]["geometry"]["rings"][0][2] == [139.70, 35.60]
    assert wait_for(lambda: panel.status.text().startswith("今回の取り込みを取り消した"))
    d.close()


def test_features_of_a_project_layer_and_only_the_selected_ones(org):
    p, _iface, places, _c, _fake = org
    _dock, panel = panel_of(p)
    # A layer in another CRS (Web Mercator) with Japanese column names.
    layer = QgsVectorLayer("Polygon?crs=EPSG:3857&field=名称:string&field=区分:string", "港の一覧", "memory")
    for name, (w, s, e, n) in (("観音崎", (139.74, 35.25, 139.76, 35.26)), ("走水", (139.72, 35.26, 139.73, 35.27))):
        f = QgsFeature(layer.fields())
        f.setAttributes([name, "港湾"])
        g = QgsGeometry.fromWkt(f"POLYGON(({w} {s},{e} {s},{e} {n},{w} {n},{w} {s}))")
        from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform

        g.transform(QgsCoordinateTransform(QgsCoordinateReferenceSystem("EPSG:4326"), QgsCoordinateReferenceSystem("EPSG:3857"),
                                           QgsProject.instance()))
        f.setGeometry(g)
        layer.dataProvider().addFeature(f)
    QgsProject.instance().addMapLayer(layer)
    try:
        d = open_import(panel)
        d.layer_select.setLayer(layer)
        assert d.from_layer.isChecked() and "地物 2 件" in d.source_note.text() and "EPSG:3857" in d.source_note.text()
        assert d.combos["name"].currentData() == "名称" and d.combos["category"].currentData() == "区分"
        layer.selectByExpression("\"名称\" = '走水'")
        d.selected_only.setChecked(True)
        assert "地物 1 件" in d.source_note.text()
        d.try_run()
        assert list(lines_of(d)) == ["走水"]
        assert d.run_import(ask=False)
        assert wait_for(lambda: not d._running and d.result is not None), d.status.text()
        row = next(r for r in places.rows if r["attributes"]["NAME"] == "走水")
        # In WGS 84; 区分 「港湾」 read as the category's id.
        xs = [pt[0] for pt in row["geometry"]["rings"][0]]
        assert min(xs) == pytest.approx(139.72, abs=1e-6) and row["attributes"]["CATEGORY_ID"] == "PORT"
        d.close()
    finally:
        QgsProject.instance().removeMapLayer(layer.id())


def test_the_import_from_the_menu(org):
    p, _iface, _places, _c, _fake = org
    dock = p.api.interests
    dock.hide()
    dock.tabs.setCurrentIndex(0)
    panel = dock.org
    assert panel.book.list is None
    # The 「共有」 tab in front, the window once the areas are read.
    p.entry_action("地名・共有の関心地域の取り込み…").trigger()
    assert dock.isVisible() and dock.tabs.currentWidget() is panel
    assert wait_for(lambda: panel.import_dialog is not None and panel.import_dialog.isVisible())
    d = panel.import_dialog
    assert "いま 3 件" in d.target.text()
    # Chosen again: the same window.
    p.entry_action("地名・共有の関心地域の取り込み…").trigger()
    assert panel.import_dialog is d
    d.close()


def test_the_chosen_areas_changed_together_and_put_back(org, monkeypatch):
    p, _iface, places, _c, _fake = org
    _dock, panel = panel_of(p)
    panel.show_select.setCurrentIndex(panel.show_select.findData(org_areas_panel.SHOW_ALL))
    panel.way_select.setCurrentIndex(panel.way_select.findData(org_areas_panel.FLAT))
    assert not panel.buttons["bulk"].isVisible()
    panel.choose_keys(["NA-000101"])
    assert not panel.buttons["bulk"].isVisible()  # one area: its form
    panel.choose_keys(["NA-000001", "NA-000101"])
    assert panel.buttons["bulk"].isVisible() and panel.buttons["bulk"].text() == "一括編集（2 件）…"
    # The window: only the items the layer has (no 種類 without the settings' list), nothing ticked.
    panel.buttons["bulk"].click()
    d = panel.bulk_dialog
    assert d is not None and d.isVisible() and d.windowTitle() == "共有の関心地域の一括編集"
    assert "kind" not in d.ticks and not any(t.isChecked() for t in d.ticks.values())
    d._ok()
    assert d.isVisible() and d.message.text() == "変更する項目にチェック"
    # Ticked: asked with what changes and what it means.
    asked = []
    monkeypatch.setattr(org_areas_panel, "ask_no", lambda _p, title, text, **_k: asked.append(text) or True)
    d.tick("use", "関心地域")
    d.tick("ownerGroup", "第3班")
    d.tick("note", ("要確認", True))
    d._ok()
    assert not d.isVisible() and len(asked) == 1
    assert "用途: 関心地域" in asked[0] and "担当チーム: 第3班" in asked[0] and "メモ: 末尾に追加「要確認」" in asked[0]
    assert "⚠ 2 件が地名でなくなる" in asked[0]
    assert wait_for(lambda: not panel._bulk_running and panel.bulk_result is not None), panel.status.text()
    rows = {r["attributes"].get("NAMED_AREA_ID"): r["attributes"] for r in places.rows}
    assert rows["NA-000001"]["AREA_USE"] == "関心地域" and rows["NA-000101"]["OWNER_GROUP"] == "第3班"
    assert rows["NA-000001"]["NOTE"] == "要確認"
    assert panel.status.text().startswith("2 件を一括編集") and panel.bulk_undo_button.isVisible()

    # 元に戻す: the items as they were.
    panel.bulk_undo_button.click()
    assert wait_for(lambda: not panel._bulk_running and not panel.bulk_undo_button.isVisible()), panel.status.text()
    rows = {r["attributes"].get("NAMED_AREA_ID"): r["attributes"] for r in places.rows}
    assert rows["NA-000101"]["AREA_USE"] == "両方" and rows["NA-000101"]["OWNER_GROUP"] == "第1班"
    assert not rows["NA-000001"].get("NOTE")
    assert panel.status.text().startswith("2 件を元に戻した")


def test_a_category_row_stands_for_the_areas_under_it(org, monkeypatch):
    p, _iface, places, _c, _fake = org
    _dock, panel = panel_of(p)
    # 関心地域 by category: 港湾 ▸ (軍港 ▸ 長浦), 横須賀港.
    port = panel.tree.topLevelItem(0)
    assert port.text(0) == "港湾（2）"
    port.setSelected(True)
    assert panel.chosen() == [] and sorted(a.name for a in panel.bulk_targets()) == ["横須賀港", "長浦"]
    assert panel.buttons["bulk"].text() == "一括編集（2 件）…" and panel.buttons["zoom"].isEnabled()
    # 停止: said how many stop being used.
    asked = []
    monkeypatch.setattr(org_areas_panel, "ask_no", lambda _p, _t, text, **_k: asked.append(text) or False)
    assert not panel.bulk_edit(BulkChange(values={"active": False}), value_text=lambda _r, v: "停止")
    assert "⚠ 停止する 2 件は関心地域・地名のどちらにも使用されなくなる" in asked[0]
    # 上位の地域: not an area's own nor of one above it; the 管理番号 the other gets.
    panel.bulk_edit(BulkChange(values={"parent": "NA-000101", "priority": 100}), ask=False)
    assert wait_for(lambda: not panel._bulk_running and panel.bulk_result is not None), panel.status.text()
    # The category's row stays chosen (another change can follow).
    assert panel.tree.topLevelItem(0).isSelected() and panel.buttons["bulk"].isVisible()
    rows = {r["attributes"]["NAME"]: r["attributes"] for r in places.rows}
    assert not rows["長浦"].get("PARENT_ID") and rows["長浦"]["PRIORITY"] == 100  # 長浦 has no 管理番号: no parent
    assert rows["横須賀港"]["PARENT_ID"] == "NA-000001" and rows["横須賀港"]["PRIORITY"] == 100
    # A save in the form ends the undo.
    panel.choose_keys(["NA-000101"])
    panel.memo.setPlainText("メモ")
    panel._form_edited()
    panel.save()
    assert wait_for(lambda: not panel._saving)
    assert panel.bulk_result is None and not panel.bulk_undo_button.isVisible()


def test_points_too_many_columns_and_kinds(org, tmp_path):
    """The values for new areas: 用途 地名, 国 （なし）; a 種類 from the settings' list (with its English)."""
    p, _iface, places, _c, _fake = org
    _dock, panel = panel_of(p)
    path = write_geojson(tmp_path / "places.geojson", [({"名称": "浦賀"}, polygon(139.70, 35.22, 139.72, 35.24))])
    d = open_import(panel)
    d.choose_file(path)
    d.defaults["use"].setCurrentIndex(d.defaults["use"].findData("地名"))
    d.try_run()
    assert lines_of(d)["浦賀"][:2] == (True, ai.NEW)
    assert d.run_import(ask=False)
    assert wait_for(lambda: not d._running and d.result is not None), d.status.text()
    row = next(r["attributes"] for r in places.rows if r["attributes"]["NAME"] == "浦賀")
    assert row["AREA_USE"] == "地名" and row["NAMED_AREA_ID"] == "NA-000102"
    # Shown as 地名: not chosen in the list showing 関心地域 (the status says it).
    assert wait_for(lambda: panel.status.text().startswith("取り込み: 新規 1 件"))
    assert panel.chosen() == []
    d.close()


def test_nothing_of_the_windows_answers_qgis_after_the_plugin_is_stopped(org, monkeypatch):
    """
    The 取り込み and 一括編集 windows, opened and closed, go with the plugin (the sequence audit of 2026-12-16: the
    取り込み window stayed under QGIS's window after unload, and its layer list ran the old plugin's code as the
    project changed).
    """
    import os
    import sys

    from qgis.PyQt.QtCore import QCoreApplication, QEvent

    p, _iface, _places, _c, _fake = org
    _dock, panel = panel_of(p)
    d = open_import(panel)
    d.close()
    p.unload()
    monkeypatch.setattr(p, "unload", lambda: None)
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    plugin_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ran = []

    def calls(frame, event, _arg):
        path = frame.f_code.co_filename
        if event == "call" and path.startswith(plugin_dir) and os.sep + "tests" + os.sep not in path:
            ran.append(f"{os.path.relpath(path, plugin_dir)}:{frame.f_code.co_firstlineno} {frame.f_code.co_name}")

    layer = QgsVectorLayer("Polygon?crs=EPSG:4326&field=NAME:string", "areas", "memory")
    sys.setprofile(calls)
    try:
        QgsProject.instance().addMapLayer(layer)
        QgsProject.instance().clear()
    finally:
        sys.setprofile(None)
    assert ran == []
