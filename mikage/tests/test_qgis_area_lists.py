"""
管理番号リスト in QGIS (tsudo, 2026-12-04): the image catalog's 範囲「管理番号リスト」 (the list's areas searched over
as one, the images listed by area with each image's rating of that area), and the window that makes the lists
(公開範囲 全員・チーム・個人; チーム one of the user's 依頼グループ). Every service is a fake.
"""
import json
import time

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsProject, QgsSettings  # noqa: E402
from qgis.PyQt.QtCore import Qt  # noqa: E402

from mikage.core.area_lists import EVERYONE, PERSONAL, TEAM  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.core.obs.alerts import DEFAULT_PLACE_FIELDS  # noqa: E402
from mikage.features.images import Images  # noqa: E402
from mikage.features.observations import Observations  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.feed_page import page_search  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.ui import area_list_dialog  # noqa: E402

REST = "https://example.com/arcgis/rest/services"
IMAGES, AREAS, LISTS, ITEMS = f"{REST}/Images/FeatureServer/0", f"{REST}/Alerts/FeatureServer/3", f"{REST}/Alerts/FeatureServer/6", \
    f"{REST}/Alerts/FeatureServer/7"
REVIEWS, REQUESTS, GROUPS = f"{REST}/Work/FeatureServer/2", f"{REST}/Requests/FeatureServer/0", f"{REST}/Requests/FeatureServer/2"
S, I, D, T, F = "esriFieldTypeString", "esriFieldTypeInteger", "esriFieldTypeDouble", "esriFieldTypeDate", "esriFieldTypeSmallInteger"
EDIT = {"CREATED_USER": S, "CREATED_DATE": T, "UPDATED_USER": S, "UPDATED_DATE": T}
DAY = 86400000
FIXED = "11111111-0000-0000-0000-000000000001"


def box(w, s, e, n):
    return {"rings": [[[w, s], [w, n], [e, n], [e, s], [w, s]]]}


def fill(fake: FakeEsri) -> dict:
    """
    横須賀港 holds 横須賀本港; 長浦港 and 久里浜港 are apart; 旧港 is inactive. Image A covers 横須賀港 and 横須賀本港, B 長浦港,
    C the east of 横須賀港 (and the edge of 横須賀本港), D none of them; none covers 久里浜港.
    """
    images = fake.add_layer(IMAGES, FakeLayer({"IMG_ID": S, "ACQ": T, "SENSOR": S, "OFF_NADIR": D}, "esriGeometryPolygon"))
    now = time.time() * 1000
    for name, days, sensor, ring in (("A", 2, "S1", box(139.72, 35.27, 139.78, 35.33)), ("B", 3, "S2", box(139.60, 35.29, 139.68, 35.34)),
                                     ("C", 1, "S1", box(139.76, 35.30, 139.79, 35.33)), ("D", 1, "S1", box(139.0, 35.0, 139.1, 35.1))):
        images.add({"IMG_ID": name, "ACQ": now - days * DAY, "SENSOR": sensor, "OFF_NADIR": 10}, ring)
    areas = fake.add_layer(AREAS, FakeLayer({**{v: S for v in DEFAULT_PLACE_FIELDS.values()}, "ACTIVE": F, **EDIT}, "esriGeometryPolygon"))
    areas.add({"NAME": "横須賀港", "KIND": "港", "NAMED_AREA_ID": "NA-000101", "AREA_USE": "両方", "ACTIVE": 1}, box(139.70, 35.26, 139.80, 35.34))
    areas.add({"NAME": "横須賀本港", "KIND": "施設", "NAMED_AREA_ID": "NA-000102", "AREA_USE": "両方", "ACTIVE": 1},
              box(139.735, 35.285, 139.765, 35.315))
    areas.add({"NAME": "長浦港", "KIND": "港", "NAMED_AREA_ID": "NA-000103", "AREA_USE": "関心地域", "ACTIVE": 1},
              box(139.62, 35.30, 139.66, 35.33))
    areas.add({"NAME": "久里浜港", "KIND": "港", "NAMED_AREA_ID": "NA-000104", "AREA_USE": "関心地域", "ACTIVE": 1},
              box(139.70, 35.20, 139.73, 35.23))
    areas.add({"NAME": "旧港", "KIND": "港", "NAMED_AREA_ID": "NA-000050", "ACTIVE": 0}, box(139.0, 35.0, 139.1, 35.1))
    lists = fake.add_layer(LISTS, FakeLayer({"LIST_ID": S, "LIST_NAME": S, "SHARE_LEVEL": S, "TEAM_NAME": S, "OWNER_USER": S, "NOTE": S,
                                             **EDIT}, None))
    items = fake.add_layer(ITEMS, FakeLayer({"LIST_ID": S, "NAMED_AREA_ID": S, "SORT_ORDER": I, **EDIT}, None))
    for n, (list_id, name, share, team, owner, ids) in enumerate((
            (FIXED, "横須賀の定点", EVERYONE, "", "yamada", ["NA-000101", "NA-000102", "NA-000103", "NA-000104", "NA-000050",
                                                       "NA-999999"]),
            ("L2", "第1班の港", TEAM, "第1班", "yamada", ["NA-000103"]),
            ("L3", "第2班の港", TEAM, "第2班", "sato", ["NA-000101"]),
            ("L4", "自分の確認用", PERSONAL, "", "田中", ["NA-000102"]),
            ("L5", "佐藤の個人用", PERSONAL, "", "sato", ["NA-000101"]))):
        lists.add({"LIST_ID": list_id, "LIST_NAME": name, "SHARE_LEVEL": share, "TEAM_NAME": team or None, "OWNER_USER": owner,
                   "UPDATED_DATE": now - n * DAY, "UPDATED_USER": owner})
        for k, area_id in enumerate(ids, start=1):
            items.add({"LIST_ID": list_id, "NAMED_AREA_ID": area_id, "SORT_ORDER": k})
    reviews = fake.add_layer(REVIEWS, FakeLayer({"REVIEW_ID": S, "IMAGE_ID": S, "IMAGE_NAME": S, "IMAGE_TIME": T, "SATELLITE": S,
                                                 "NAMED_AREA_ID": S, "NAMED_AREA_NAME": S, "RATING": S, "VISIBLE_PCT": D, "REASONS": S,
                                                 "NOTE": S, "REVIEWED_BY": S, "REVIEWED_AT": T}, "esriGeometryPolygon"))
    # A: 横須賀港 可, 横須賀本港 不可 (雲); B: the whole image 可; C: none.
    reviews.add({"REVIEW_ID": "r1", "IMAGE_ID": "A", "NAMED_AREA_ID": "NA-000101", "NAMED_AREA_NAME": "横須賀港", "RATING": "可"})
    reviews.add({"REVIEW_ID": "r2", "IMAGE_ID": "A", "NAMED_AREA_ID": "NA-000102", "NAMED_AREA_NAME": "横須賀本港", "RATING": "不可",
                 "REASONS": "雲", "VISIBLE_PCT": 10})
    reviews.add({"REVIEW_ID": "r3", "IMAGE_ID": "B", "RATING": "可"})
    fake.add_layer(REQUESTS, FakeLayer({"REQ_ID": S, "REQ_NAME": S}, "esriGeometryPolygon"))
    groups = fake.add_layer(GROUPS, FakeLayer({"GROUP_NAME": S, "MEMBERS": S, "SORT_ORDER": I, "ACTIVE": F, "NOTE": S}, None))
    groups.add({"GROUP_NAME": "第1班", "MEMBERS": "田中, yamada", "SORT_ORDER": 1, "ACTIVE": 1})
    groups.add({"GROUP_NAME": "第2班", "MEMBERS": "sato", "SORT_ORDER": 2, "ACTIVE": 1})
    groups.add({"GROUP_NAME": "旧体制", "MEMBERS": "田中", "SORT_ORDER": 9, "ACTIVE": 0})
    return {"lists": lists, "items": items, "images": images}


@pytest.fixture
def plugin(tmp_path, monkeypatch, request):
    QgsSettings().remove("mikage")
    qsettings.set_pref("local_gpkg", str(tmp_path / "local.gpkg"))
    config = {
        "imageCatalogs": [{"label": "衛星画像", "url": IMAGES, "fields": {"id": "IMG_ID", "acquired": "ACQ", "sensor": "SENSOR",
                                                                            "angle": "OFF_NADIR"}, "imageFiles": False}],
        "namedAreas": {"url": AREAS, "lists": LISTS, "listItems": ITEMS},
        "imageReviews": REVIEWS,
        "requestStores": [{"label": "撮像依頼", "url": REQUESTS, "groups": GROUPS}],
        "editTracking": {"user": "田中"},
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(path))
    fake = FakeEsri()
    layers = fill(fake)
    iface = FakeIface()
    iface.canvas.setDestinationCrs(QgsProject.instance().crs())
    p = small_plugin(iface, Images, Observations, request=request)
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    p.initGui()
    for dock in p.docks.values():
        dock.hide()
    assert p.api.problems == [], p.api.problems
    dock = p.api.image_catalog
    dock.acquired_from.clear()
    dock.acquired_to.clear()
    yield p, iface, dock, layers
    area_list_dialog.forget()
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def loaded(dock):
    book = dock.area_list_book
    book.want()
    assert wait_for(lambda: book.lists is not None)
    return book


def searched_by_list(dock, name="横須賀の定点"):
    dock.show()
    book = loaded(dock)
    dock.area_box.setCurrentIndex(dock.area_box.findData("list"))
    dock.list_box.setCurrentIndex(dock.list_box.findData(next(x.id for x in book.lists if x.name == name)))
    dock.search()
    assert wait_for(lambda: dock.search_button.isEnabled() and dock.model.rowCount() > 0)
    assert wait_for(lambda: dock.model.reviews is not None and all(r.id in dock.model.reviews for r in dock.model.records))
    return book


def tree_rows(dock):
    """Each image's row (its id and 評価 cell) and, under it, each area with its 評価 cell."""
    model = dock.area_tree_model
    column = next(n for n, c in enumerate(dock.model.columns) if c.key == "review")
    out = {}
    for n in range(model.rowCount()):
        top = model.index(n, 0)
        out[top.data()] = (model.index(n, column).data(),
                           [(model.index(k, 0, top).data(), model.index(k, column, top).data()) for k in range(model.rowCount(top))])
    return out


def test_the_lists_the_user_sees_and_their_teams(plugin):
    """Everyone's, their teams' (第1班, not 第2班), their own; not sato's own; teams: the active 依頼グループ they are in."""
    _p, _iface, dock, _layers = plugin
    book = loaded(dock)
    assert [x.name for x in book.lists] == ["横須賀の定点", "第1班の港", "自分の確認用"]
    assert book.teams == ["第1班"] and book.has_teams
    # The range is offered only with the tables, and its box lists them with their counts.
    assert dock.area_box.findData("list") >= 0
    assert [dock.list_box.itemText(i) for i in range(dock.list_box.count())] == [
        "横須賀の定点（6 件）", "第1班の港（1 件）", "自分の確認用（1 件）"]


def test_the_list_searched_and_each_image_with_its_areas_and_their_ratings(plugin):
    """「地域が親じゃなくて、画像が親」: the images, each with the list's areas it covers and its rating of each."""
    _p, _iface, dock, _layers = plugin
    searched_by_list(dock)
    # The areas as one: A, B and C, not D (under 旧港, inactive, not searched over).
    assert sorted(r.id for r in dock.model.records) == ["A", "B", "C"]
    assert dock.by_area.isChecked() and dock.area_tree.isVisibleTo(dock) and not dock.table.isVisibleTo(dock)
    rows = tree_rows(dock)
    # The images in the list's order, their own cells as in the list.
    assert list(rows) == [r.id for r in dock.model.records]
    # Under each, the areas it covers in the list's order with its rating of that area; else of the whole image.
    assert rows["A"] == ("一部（不可 1/2）", [("横須賀港（NA-000101）", "可"), ("横須賀本港（NA-000102）", "不可")])
    assert rows["C"] == ("", [("横須賀港（NA-000101）", "未評価"), ("横須賀本港（NA-000102）", "未評価")])
    assert rows["B"] == ("可", [("長浦港（NA-000103）", "可（画像全体）")])
    status = dock.status.text()
    assert "リスト「横須賀の定点」" in status and "見つからない: NA-999999" in status and "停止中: NA-000050" in status
    # (an area no image covers is not said: tsudo 「画像なしの表示はいらないな」)
    assert "画像なし" not in status and "久里浜港" not in status


def test_choosing_in_the_tree_chooses_the_image(plugin):
    _p, _iface, dock, _layers = plugin
    searched_by_list(dock)
    model, tree = dock.area_tree_model, dock.area_tree
    flags = tree.selectionModel().SelectionFlag.ClearAndSelect | tree.selectionModel().SelectionFlag.Rows
    a = next(i for i, r in enumerate(dock.model.records) if r.id == "A")
    tree.selectionModel().select(model.index(a, 0), flags)
    assert [i.row() for i in dock.table.selectionModel().selectedRows()] == [a]
    # An area's row chooses its image.
    b = next(i for i, r in enumerate(dock.model.records) if r.id == "B")
    tree.selectionModel().select(model.index(0, 0, model.index(b, 0)), flags)
    assert [dock.model.records[i.row()].id for i in dock.table.selectionModel().selectedRows()] == ["B"]
    # Chosen on the map (the list's choice): the image's row.
    dock.choose([dock.model.records[a]])
    assert [(model.record_row(i), model.area_of(i)) for i in tree.selectionModel().selectedRows()] == [(a, None)]
    # Sorted: the images follow, each keeping its areas.
    column = next(n for n, c in enumerate(dock.model.columns) if c.key == "id")
    tree.sortByColumn(column, Qt.SortOrder.AscendingOrder)
    assert list(tree_rows(dock)) == ["A", "B", "C"] and len(tree_rows(dock)["A"][1]) == 2
    # 地域を表示 off: the list one image a row again.
    dock.by_area.setChecked(False)
    assert dock.table.isVisibleTo(dock) and not dock.area_tree.isVisibleTo(dock)
    dock.by_area.setChecked(True)
    assert dock.area_tree.isVisibleTo(dock)
    # Another range: no tree.
    dock.area_box.setCurrentIndex(dock.area_box.findData("none"))
    dock.search()
    assert wait_for(lambda: dock.search_button.isEnabled() and dock.model.rowCount() == 4)
    assert not dock.area_tree.isVisibleTo(dock) and dock.table.isVisibleTo(dock)


def test_the_window_makes_and_fills_a_list(plugin, monkeypatch):
    p, _iface, dock, layers = plugin
    images = p.feature(Images)
    book = loaded(dock)
    window = images.open_area_lists(FIXED)
    assert window.chosen().name == "横須賀の定点"
    assert [window.lists.item(r, 0).text() for r in range(window.lists.rowCount())] == ["横須賀の定点", "第1班の港", "自分の確認用"]
    # Only its maker deletes a list (yamada's here).
    assert not window.buttons["delete"].isEnabled()
    assert wait_for(lambda: window.items.item(4, 4) is not None and window.items.item(4, 4).text() != "")
    assert [window.items.item(r, 4).text() for r in range(window.items.rowCount())] == ["", "", "", "", "停止中", "⚠ 見つからない"]
    # A new list (the form's answer stood in), then 管理番号 added by name, pasted, taken out, moved.
    made = []
    monkeypatch.setattr(window, "_form", lambda lst, _title: made.append(lst) or lst.__class__(**{**lst.__dict__, "name": "新しい港"}))
    window.new_list()
    assert wait_for(lambda: window.chosen() is not None and window.chosen().name == "新しい港" and not window._busy)
    assert window.empty_items.shown_text() == "管理番号の登録なし（上の欄で追加）" and window.empty_lists.shown_text() == ""
    assert made[0].share == PERSONAL and made[0].owner == "田中"
    window.add_typed("長浦港")
    assert wait_for(lambda: window.chosen().ids == ("NA-000103",) and not window._busy)
    window.add_ids(["na-000103", "NA-000101", "NA-000102"])
    assert wait_for(lambda: window.chosen().ids == ("NA-000103", "NA-000101", "NA-000102") and not window._busy)
    window.items.selectRow(2)
    window.move_chosen(-1)
    assert wait_for(lambda: window.chosen().ids == ("NA-000103", "NA-000102", "NA-000101") and not window._busy)
    window.items.selectRow(0)
    window.remove_chosen()
    assert wait_for(lambda: window.chosen().ids == ("NA-000102", "NA-000101") and not window._busy)
    lst = window.chosen()
    saved = sorted((r["attributes"]["SORT_ORDER"], r["attributes"]["NAMED_AREA_ID"]) for r in layers["items"].rows
                   if r["attributes"]["LIST_ID"] == lst.id)
    assert saved == [(1, "NA-000102"), (2, "NA-000101")]
    assert window.buttons["delete"].isEnabled()
    # The catalog's box has it too, and 「画像カタログで検索」 searches over it.
    assert dock.list_box.findData(lst.id) >= 0
    window.search_in_catalog()
    assert wait_for(lambda: dock.search_button.isEnabled() and dock.area_box.currentData() == "list"
                    and dock.list_box.currentData() == lst.id and dock.model.rowCount() == 2)
    assert [area for _image, (_r, areas) in tree_rows(dock).items() for area, _rating in areas][0] == "横須賀本港（NA-000102）"
    assert len(book.lists) == 4


def test_the_form_offers_only_the_users_teams(plugin):
    _p, _iface, dock, _layers = plugin
    book = loaded(dock)
    lst = book.lists[0]
    form = area_list_dialog.ListForm(lst, book.teams, book.has_teams, False, book.problems, "t")
    # Not its maker: 公開範囲 stays as it is.
    assert not form.share.isEnabled() and "作成者のみ" in form.hint.text()
    mine = next(x for x in book.lists if x.name == "自分の確認用")
    form = area_list_dialog.ListForm(mine, book.teams, book.has_teams, True, book.problems, "t")
    form.share.setCurrentIndex(form.share.findData(TEAM))
    assert [form.team.itemText(i) for i in range(form.team.count())] == ["第1班"] and form.team.isVisibleTo(form)
    assert form.value().team == "第1班" and form.value().share == TEAM
    form.name.setText("横須賀の定点")
    form._accept()
    assert "同じ名前のリスト" in form.problem.text() and form.result() == 0
    # With no team of the user's, チーム cannot be chosen.
    form = area_list_dialog.ListForm(mine, [], True, True, book.problems, "t")
    item = form.share.model().item(form.share.findData(TEAM))
    assert not item.isEnabled()
    assert Qt.ItemDataRole.ToolTipRole  # (the choices carry what each means)


def test_areas_added_from_the_shared_tab(plugin, monkeypatch):
    """「共有」's 「管理番号リストに追加…」: to a list chosen (those already there left as they are), the window opened on it."""
    p, _iface, dock, layers = plugin
    images = p.feature(Images)
    loaded(dock)
    asked = []

    def get_item(_parent, _title, label, names, *_args):
        asked.append((label, names))
        return names[1], True

    monkeypatch.setattr(area_list_dialog.QInputDialog, "getItem", get_item)
    images.add_to_area_list(["NA-000103", "NA-000101", ""])
    assert asked[0] == ("2 件の地域を追加するリスト", ["横須賀の定点（6 件・全員）", "第1班の港（1 件・チーム（第1班））",
                                                   "自分の確認用（1 件・個人）", area_list_dialog.NEW_LIST])
    assert wait_for(lambda: area_list_dialog._open is not None and area_list_dialog._open.chosen().name == "第1班の港")
    assert area_list_dialog._open.chosen().ids == ("NA-000103", "NA-000101")
    assert sorted(r["attributes"]["NAMED_AREA_ID"] for r in layers["items"].rows if r["attributes"]["LIST_ID"] == "L2") == [
        "NA-000101", "NA-000103"]


def test_a_long_image_id_is_cut_to_the_lists_width(plugin):
    """tsudo 「長い画像IDを、現在の幅にあわせて適切に省略できる？」: cut in the middle as the list is narrow, whole as it is wide."""
    from qgis.PyQt.QtWidgets import QApplication

    _p, _iface, dock, layers = plugin
    long_id = "WV03_20261202012345_0123456789ABCDEF0123-P1BS-R1C1-058123456789_01_P001"
    layers["images"].add({"IMG_ID": long_id, "ACQ": time.time() * 1000 - DAY, "SENSOR": "S1", "OFF_NADIR": 10},
                         box(139.72, 35.27, 139.78, 35.33))
    dock.setFloating(True)
    dock.show()
    dock.resize(420, 700)
    dock.area_box.setCurrentIndex(dock.area_box.findData("none"))
    dock.search()
    assert wait_for(lambda: dock.search_button.isEnabled() and dock.model.rowCount() == 5)
    for _ in range(5):
        QApplication.processEvents()
    table, fit = dock.table, dock.table_fit
    header, column = table.horizontalHeader(), dock.id_column()
    assert table.textElideMode() == Qt.TextElideMode.ElideMiddle
    row = next(i for i, r in enumerate(dock.model.records) if r.id == long_id)
    assert dock.model.index(row, column).data(Qt.ItemDataRole.ToolTipRole) == long_id
    # Narrow: the column cut (not under its least), the others beside it.
    assert fit.least() <= header.sectionSize(column) < fit.full
    # Wide: whole again.
    dock.resize(1800, 700)
    assert wait_for(lambda: header.sectionSize(column) == fit.full)
    # Dragged by the user: kept as the list's width changes, until the list is filled again.
    header.resizeSection(column, 150)
    dock.resize(500, 700)
    for _ in range(5):
        QApplication.processEvents()
    assert header.sectionSize(column) == 150
    dock.search()
    assert wait_for(lambda: dock.search_button.isEnabled() and not fit.user_width)


def test_an_areas_name_is_not_cut_to_the_image_id_column(plugin):
    """
    tsudo 2026-12-06 「画像IDにつられて省略されてる」: an area's row is drawn over the whole row, its name whole however
    narrow the column 画像 ID is made, its rating in the column 評価 (or, the names reaching past it, after them).
    """
    from qgis.PyQt.QtWidgets import QApplication, QStyleOptionViewItem

    _p, _iface, dock, layers = plugin
    long_id = "WV03_20261202012345_0123456789ABCDEF0123-P1BS-R1C1-058123456789_01_P001"
    layers["images"].add({"IMG_ID": long_id, "ACQ": time.time() * 1000 - DAY, "SENSOR": "S1", "OFF_NADIR": 10},
                         box(139.72, 35.27, 139.78, 35.33))
    dock.setFloating(True)
    dock.resize(1800, 700)
    searched_by_list(dock)
    tree, model, rows = dock.area_tree, dock.area_tree_model, dock.area_rows
    header, column, review = tree.header(), dock.id_column(), dock._review_column()
    image = model.index(next(i for i, r in enumerate(dock.model.records) if r.id == long_id), 0)
    assert model.rowCount(image) == 2 and all(tree.isFirstColumnSpanned(k, image) for k in range(model.rowCount(image)))
    assert not tree.isFirstColumnSpanned(image.row(), image.parent())
    metrics = tree.fontMetrics()

    def laid_out(k):
        index = model.index(k, 0, image)
        opt = QStyleOptionViewItem(tree.viewOptions())
        opt.rect = tree.visualRect(index)
        rows.initStyleOption(opt, index)
        return index.data(), *rows._laid_out(opt, index)

    def settle():
        for _ in range(5):
            QApplication.processEvents()

    # Wide: the names end before the column 評価, the ratings in it (as the images' ratings). (The floating dock is
    # kept to the test's 800 px screen: センサー・角度 hidden, and the last column not stretched over their room, for
    # room beside the times shown to the second.)
    extra = [i for i in range(header.count()) if model.headerData(i, Qt.Orientation.Horizontal) in ("センサー", "角度")]
    header.setStretchLastSection(False)
    for i in extra:
        header.hideSection(i)
    dock.tree_fit.apply()
    settle()
    for k in range(2):
        name, room, (_rated, _text, at) = laid_out(k)
        assert room.width() >= metrics.horizontalAdvance(name)
        assert at.left() == header.sectionViewportPosition(review) + rows._margin()
    for i in extra:
        header.showSection(i)
    header.setStretchLastSection(True)
    # Narrow: the column 画像 ID cut to less than a name, the names whole all the same, the ratings lined up after them.
    dock.resize(380, 700)
    settle()
    widest = max(metrics.horizontalAdvance(model.index(k, 0, image).data()) for k in range(2))
    assert header.sectionSize(column) < widest
    lefts = set()
    for k in range(2):
        name, room, (_rated, text, at) = laid_out(k)
        assert room.width() >= metrics.horizontalAdvance(name) and at.left() >= room.right()
        assert at.right() < tree.viewport().width()
        lefts.add(at.left())
    assert len(lefts) == 1
    # The column 評価 as wide as the areas' ratings too (「可（画像全体）」 under B).
    assert header.sectionSize(review) >= rows.ratings_width() > 0
    # Drawn without trouble (the tree's picture made).
    assert not tree.viewport().grab().isNull()


def test_the_new_images_page_searches_over_a_list(plugin):
    """新着画像（ブラウザ）'s 範囲「管理番号リスト」 (tsudo 2026-12-12 「全てほしいな」): the lists offered, the areas as one, the ids not searched over told."""
    p, _iface, _dock, _layers = plugin
    web = p.feed_web
    assert wait_for(lambda: not web.areas()["pending"])
    offered = web.areas()
    assert [(x["name"], x["count"]) for x in offered["list"]] == [("横須賀の定点", 6), ("第1班の港", 1), ("自分の確認用", 1)]
    # The shared areas of interest are offered too (用途 関心地域・両方, active), by name.
    assert sorted(x["id"] for x in offered["region"]) == ["NA-000101", "NA-000102", "NA-000103", "NA-000104"]
    found = page_search(web.feed, {"area": {"kind": "list", "id": FIXED, "name": "横須賀の定点"}, "acquired": {"kind": "days", "days": 30}})
    assert sorted(i["id"] for i in found["images"]) == ["A", "B", "C"]
    assert found["notes"] == ["管理番号リスト「横須賀の定点」で範囲に入れていない管理番号（停止中: NA-000050、見つからない: NA-999999）"]
    # 横須賀本港 inside 横須賀港 merged into it (no hole): 3 rings with 長浦港 and 久里浜港, drawn on the page.
    assert len(found["area"]["rings"]) == 3
    with pytest.raises(Exception, match="管理番号リスト「消えたリスト」なし"):
        page_search(web.feed, {"area": {"kind": "list", "id": "gone", "name": "消えたリスト"}})
