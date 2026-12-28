"""
画像の評価 in QGIS (tsudo, 2026-11-24: 「4は、形状ありで、ネームドエリアごと1行にしようか」):
the 評価 line beside 分担 in 観測記録, the window (the whole image, then the
named areas the image shows cut by its footprint, first ratings from the
不可範囲), saved one row per image × named area, 分担's 完了 opening it, and
the image catalog's 評価 column.
"""
import json

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsGeometry  # noqa: E402
from qgis.PyQt.QtCore import Qt  # noqa: E402
from qgis.PyQt.QtTest import QSignalSpy, QTest  # noqa: E402

from mikage.core.esri import EsriClient  # noqa: E402
from mikage.core.image_reviews import BAD, COLORS, GOOD, PART, WHOLE, ImageReview  # noqa: E402
from mikage.qgis_io import settings  # noqa: E402
from mikage.qgis_io.geometry import rings_geometry  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_alerts import plugin  # noqa: E402,F401

REVIEWS = "https://x/arcgis/rest/services/Work/FeatureServer/2"
WORK = "https://x/arcgis/rest/services/Work/FeatureServer/0"
AREAS = "https://x/arcgis/rest/services/Alerts/FeatureServer/1"
S, D, N = "esriFieldTypeString", "esriFieldTypeDate", "esriFieldTypeDouble"
REVIEW_TYPES = {"REVIEW_ID": S, "IMAGE_ID": S, "IMAGE_NAME": S, "IMAGE_TIME": D, "SATELLITE": S, "NAMED_AREA_ID": S, "NAMED_AREA_NAME": S,
                "RATING": S, "VISIBLE_PCT": N, "REASONS": S, "NOTE": S, "REVIEWED_BY": S, "REVIEWED_AT": D}


def box(w, s, e, n):
    return {"rings": [[[w, s], [e, s], [e, n], [w, n], [w, s]]]}


def _setup(p, tmp_path, work=False, named=True, rule=None):
    """The image of the fixture is 139.6–139.8, 35.5–35.7 (test_qgis_observations.geotiff)."""
    fake = FakeEsri()
    reviews = fake.add_layer(REVIEWS, FakeLayer(dict(REVIEW_TYPES), "esriGeometryPolygon"))
    areas = fake.add_layer(AREAS, FakeLayer({"NAME": S, "KIND": S, "NAMED_AREA_ID": S, "ACTIVE": "esriFieldTypeSmallInteger",
                                             "AREA_USE": S}, "esriGeometryPolygon"))
    # 東京湾 crosses the image's edge (cut by it); 横須賀港 is small and inside; 相模湾 is outside; 古い港 is inactive.
    areas.add({"NAME": "東京湾", "KIND": "海域", "NAMED_AREA_ID": "NA-000001", "ACTIVE": 1}, box(139.65, 35.3, 140.1, 35.65))
    areas.add({"NAME": "横須賀港", "KIND": "港", "NAMED_AREA_ID": "NA-000101", "ACTIVE": 1, "AREA_USE": "両方"},
              box(139.62, 35.62, 139.66, 35.66))
    areas.add({"NAME": "相模湾", "KIND": "海域", "NAMED_AREA_ID": "NA-000002", "ACTIVE": 1}, box(139.1, 34.9, 139.5, 35.3))
    areas.add({"NAME": "古い港", "KIND": "港", "NAMED_AREA_ID": "NA-000900", "ACTIVE": 0}, box(139.7, 35.6, 139.72, 35.62))
    if work:
        fake.add_layer(WORK, FakeLayer({"IMAGE_ID": S, "IMAGE_NAME": S, "IMAGE_TIME": D, "ASSIGNEE": S, "STATUS": S, "NOTE": S,
                                        "TAKEN_AT": D, "DONE_AT": D}, ""))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"imageReviews": {"url": REVIEWS, "areas": rule} if rule else REVIEWS, "editTracking": {"user": "田中"},
                                  **({"namedAreas": AREAS} if named else {}),
                                  **({"assignments": {"url": WORK, "mode": "exclusive"}} if work else {})}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    return fake, reviews


def _open(dock):
    bar = dock.review_bar
    assert wait_for(lambda: bar.rows(dock.book.current.id) is not None)
    dialog = bar.open()
    assert dialog is not None
    assert wait_for(lambda: dialog.save_button.isEnabled())
    return bar, dialog


def test_the_line_and_the_window_list_the_named_areas_the_image_shows(plugin):
    p, iface, dock, tmp_path = plugin
    _setup(p, tmp_path)
    bar = dock.review_bar
    assert bar.isVisible() and not dock.assignment_bar.isVisible()  # with or without 分担
    assert wait_for(lambda: bar.label.text() == "評価: なし")
    # A record in 東京湾: listed first, though 横須賀港 is smaller.
    dock.book.add(139.75, 35.55, object="船A", kind="船舶", activity="航行")
    _bar, dialog = _open(dock)
    names = [r.name for r in dialog.rows]
    assert names == [WHOLE, "東京湾", "横須賀港"], names
    assert dialog.table.item(1, 0).text() == "東京湾（記録 1）"
    # 東京湾's row is its part inside the image (cut by the footprint), not the whole bay.
    part = rings_geometry(dialog.rows[1].rings)
    assert part.boundingBox().xMinimum() == pytest.approx(139.65) and part.boundingBox().xMaximum() == pytest.approx(139.8)
    assert part.boundingBox().yMinimum() == pytest.approx(35.5) and part.boundingBox().yMaximum() == pytest.approx(35.65)
    assert "地名 2 件" in dialog.status.text()
    # The search narrows the named areas (the whole image stays).
    dialog.search.setText("横須賀")
    assert [dialog.table.isRowHidden(i) for i in range(3)] == [False, True, False]
    dialog.search.setText("")
    dialog.reject()


def test_saved_one_row_per_named_area_and_written_over(plugin):
    p, iface, dock, tmp_path = plugin
    fake, reviews = _setup(p, tmp_path)
    bar, dialog = _open(dock)
    dialog.set_rating(dialog.row_of("東京湾"), BAD)
    seen = dialog.table.cellWidget(dialog.row_of("東京湾"), 2)
    assert dialog.table.horizontalHeaderItem(2).text() == "可視率"
    assert [seen.itemText(k) for k in range(seen.count())] == ["—", *(f"{v}%" for v in range(100, -1, -10))]
    dialog.set_visible(dialog.row_of("東京湾"), 20)
    menu = dialog.table.cellWidget(dialog.row_of("東京湾"), 3).menu()
    next(a for a in menu.actions() if a.text() == "雲").setChecked(True)
    dialog.set_rating(dialog.row_of("横須賀港"), GOOD)
    dialog.save()
    assert wait_for(lambda: bar.dialog is None)
    rows = {r["attributes"]["NAMED_AREA_NAME"]: r for r in reviews.rows}
    assert set(rows) == {"東京湾", "横須賀港"}
    bay = rows["東京湾"]
    assert (bay["attributes"]["RATING"], bay["attributes"]["VISIBLE_PCT"], bay["attributes"]["REASONS"]) == (BAD, 20, "雲")
    assert bay["attributes"]["NAMED_AREA_ID"] == "NA-000001" and bay["attributes"]["IMAGE_ID"] == dock.book.current.id
    assert bay["attributes"]["REVIEWED_BY"] == "田中" and bay["geometry"]["rings"]
    assert QgsGeometry.fromWkt("POINT(139.9 35.5)").within(rings_geometry(bay["geometry"]["rings"])) is False
    assert bar.label.text() == "評価: 可 1・不可 1" and "東京湾: 不可（可視率 20%・雲）" in bar.label.toolTip()
    assert "画像の評価を保存" in dock.status.text()
    # Opened again: the rows saved; 東京湾 put back to empty and 画像全体 rated → one deleted, one added.
    _bar, again = _open(dock)
    assert again.visible_of(again.row_of("東京湾")) == 20 and again.visible_of(again.row_of("横須賀港")) is None
    assert again.rating_of(again.row_of("東京湾")) == BAD and "田中" in again.table.item(again.row_of("東京湾"), 5).text()
    again.set_rating(again.row_of("東京湾"), "")
    again.set_rating(0, PART)
    again.save()
    assert wait_for(lambda: bar.dialog is None)
    assert sorted(r["attributes"]["NAMED_AREA_NAME"] or WHOLE for r in reviews.rows) == sorted([WHOLE, "横須賀港"])
    assert bar.label.text().startswith("評価: ")


def test_what_another_person_rated_while_the_window_was_open_stays(plugin):
    # 2026-12-28: every rated row was written again, so 「保存」 put the other person's rows back.
    p, iface, dock, tmp_path = plugin
    fake, reviews = _setup(p, tmp_path)
    bar, dialog = _open(dock)
    dialog.set_rating(dialog.row_of("東京湾"), BAD)
    dialog.set_rating(dialog.row_of("横須賀港"), BAD)
    dialog.save()
    assert wait_for(lambda: bar.dialog is None and len(reviews.rows) == 2)
    _bar, dialog = _open(dock)
    assert dialog.wanted() == ([], [])
    theirs = next(r["attributes"] for r in reviews.rows if r["attributes"]["NAMED_AREA_NAME"] == "横須賀港")
    theirs.update(RATING=GOOD, NOTE="雲が切れた", REVIEWED_BY="鈴木")
    dialog.table.cellWidget(dialog.row_of("東京湾"), 4).setText("ほぼ雲")
    assert [r.area_name for r in dialog.wanted()[0]] == ["東京湾"]
    dialog.save()
    assert wait_for(lambda: bar.dialog is None)
    rows = {r["attributes"]["NAMED_AREA_NAME"]: r["attributes"] for r in reviews.rows}
    assert rows["東京湾"]["NOTE"] == "ほぼ雲" and (rows["横須賀港"]["RATING"], rows["横須賀港"]["REVIEWED_BY"]) == (GOOD, "鈴木")
    assert bar.label.text() == "評価: 可 1・不可 1"


def _choose(dialog, i, column, text):
    """The person's input: one rating button click, or the 可視率 pull-down's activation."""
    if column == 1:
        QTest.mouseClick(dialog.table.cellWidget(i, column).buttons[text], Qt.MouseButton.LeftButton)
        return
    combo = dialog.table.cellWidget(i, column)
    k = combo.findText(text)
    assert k >= 0, text
    combo.setCurrentIndex(k)
    combo.activated.emit(k)


def test_the_rating_and_the_visible_follow_each_other_as_chosen(plugin):
    """tsudo 2026-12-18: 「可にしたら、可視率100」「50%とかにしたら一部」「あくまで入力のときね」; 不可 → 0%."""
    p, iface, dock, tmp_path = plugin
    _setup(p, tmp_path)
    _bar, dialog = _open(dock)
    i = dialog.row_of("東京湾")
    _choose(dialog, i, 1, GOOD)
    assert dialog.visible_of(i) == 100
    _choose(dialog, i, 2, "50%")
    assert dialog.rating_of(i) == PART and dialog.visible_of(i) == 50
    _choose(dialog, i, 1, BAD)  # 50% goes with 不可 (too little seen): kept
    assert dialog.visible_of(i) == 50
    _choose(dialog, i, 2, "20%")  # 不可 goes with 20%: kept
    assert dialog.rating_of(i) == BAD
    _choose(dialog, i, 2, "100%")
    assert dialog.rating_of(i) == GOOD
    _choose(dialog, i, 1, PART)  # 100% does not go with 一部: — for the person to choose
    assert dialog.visible_of(i) is None
    _choose(dialog, i, 1, BAD)
    assert dialog.visible_of(i) == 0
    _choose(dialog, i, 2, "0%")
    assert dialog.rating_of(i) == BAD
    _choose(dialog, i, 2, "—")  # — keeps the rating
    assert dialog.rating_of(i) == BAD and dialog.visible_of(i) is None
    # The checked button follows the rating set by the 可視率.
    _choose(dialog, i, 2, "100%")
    assert dialog.table.cellWidget(i, 1).buttons[GOOD].isChecked()
    # Only as chosen: the window's own setting (rows saved, first ratings) leaves the other alone.
    j = dialog.row_of("横須賀港")
    dialog.set_rating(j, GOOD)
    assert dialog.visible_of(j) is None
    dialog.set_visible(j, 30)
    assert dialog.rating_of(j) == GOOD
    dialog.reject()


@pytest.mark.parametrize("look", ("standard", "smart"))
def test_rating_buttons_choose_switch_clear_with_one_click_and_keep_the_row_height(plugin, monkeypatch, look):
    from qgis.PyQt.QtWidgets import QApplication
    from mikage.ui import theme

    monkeypatch.setattr(theme, "look", lambda: look)
    p, iface, dock, tmp_path = plugin
    _setup(p, tmp_path)
    _bar, dialog = _open(dock)
    assert dialog.table.horizontalHeaderItem(1).text() == "評価"
    row = dialog.row_of("東京湾")
    buttons = dialog.table.cellWidget(row, 1)
    other = dialog.row_of("横須賀港")
    height = dialog.table.rowHeight(row)
    QApplication.processEvents()
    assert height == dialog.table.verticalHeader().defaultSectionSize()
    assert [b.text() for b in buttons.buttons.values()] == ["○", "△", "✕"]
    assert [b.toolTip() for b in buttons.buttons.values()] == [GOOD, PART, BAD]
    assert [b.accessibleName() for b in buttons.buttons.values()] == [GOOD, PART, BAD]
    assert len({b.font().toString() for b in buttons.buttons.values()}) == 1
    for button in buttons.buttons.values():
        assert button.width() == button.height() == height - 1
        assert button.geometry().right() < buttons.width()
    assert not any(b.isChecked() for b in buttons.buttons.values())
    chosen = QSignalSpy(buttons.chosen)
    for value in (GOOD, PART, BAD):
        before = len(chosen)
        _choose(dialog, row, 1, value)
        assert len(chosen) == before + 1 and chosen[-1] == [value]
        assert dialog.rating_of(row) == value
        assert [v for v, b in buttons.buttons.items() if b.isChecked()] == [value]
        assert dialog.rating_of(other) == ""
        assert dialog.table.rowHeight(row) == height
    _choose(dialog, row, 1, BAD)
    assert chosen[-1] == [""] and dialog.rating_of(row) == ""
    assert not any(b.isChecked() for b in buttons.buttons.values())
    # The squares follow a resized row, without changing the row themselves.
    dialog.table.setRowHeight(row, height + 8)
    QApplication.processEvents()
    assert all(b.width() == b.height() == height + 7 for b in buttons.buttons.values())
    assert dialog.table.columnWidth(1) >= buttons.width()
    dialog.reject()


def test_rating_buttons_clear_keeps_the_visible_and_saved_rows_are_deleted_only_on_save(plugin):
    p, iface, dock, tmp_path = plugin
    fake, reviews = _setup(p, tmp_path)
    bar, dialog = _open(dock)
    row = dialog.row_of("東京湾")
    _choose(dialog, row, 2, "50%")
    _choose(dialog, row, 1, PART)  # The current button again: empty, but 可視率 still 50%.
    assert dialog.rating_of(row) == "" and dialog.visible_of(row) == 50
    assert dialog.wanted() == ([], []) and not reviews.rows
    _choose(dialog, row, 1, BAD)
    dialog.save()
    assert wait_for(lambda: bar.dialog is None)
    assert len(reviews.rows) == 1 and reviews.rows[0]["attributes"]["RATING"] == BAD
    _bar, again = _open(dock)
    row = again.row_of("東京湾")
    assert again.table.cellWidget(row, 1).buttons[BAD].isChecked()
    _choose(again, row, 1, BAD)
    assert again.wanted()[1] and len(reviews.rows) == 1
    again.reject()  # Closing without saving the clear leaves the saved row.
    _bar, last = _open(dock)
    assert last.rating_of(last.row_of("東京湾")) == BAD
    _choose(last, last.row_of("東京湾"), 1, BAD)
    last.save()
    assert wait_for(lambda: bar.dialog is None) and not reviews.rows


@pytest.mark.parametrize("suggestion", (False, True))
def test_rating_buttons_support_keyboard_selection_and_clear(plugin, suggestion):
    p, iface, dock, tmp_path = plugin
    _setup(p, tmp_path)
    if suggestion:
        assert dock.book.add_area([[139.61, 35.61], [139.67, 35.61], [139.67, 35.67], [139.61, 35.67], [139.61, 35.61]], unseen="雲")
    _bar, dialog = _open(dock)
    row = dialog.row_of("横須賀港" if suggestion else "東京湾")
    value, visible = (BAD, 0) if suggestion else (GOOD, 100)
    button = dialog.table.cellWidget(row, 1).buttons[value]
    button.setFocus()
    QTest.keyClick(button, Qt.Key.Key_Space)
    assert dialog.rating_of(row) == value and dialog.visible_of(row) == visible
    QTest.keyClick(button, Qt.Key.Key_Space)
    assert dialog.rating_of(row) == "" and dialog.visible_of(row) == visible
    dialog.reject()


@pytest.mark.parametrize("look", ("standard", "smart"))
@pytest.mark.parametrize("area", ("横須賀港", WHOLE))
def test_first_rating_is_confirmed_before_the_same_button_clears_it(plugin, monkeypatch, look, area):
    from mikage.ui import theme

    monkeypatch.setattr(theme, "look", lambda: look)
    p, iface, dock, tmp_path = plugin
    _fake, reviews = _setup(p, tmp_path)
    assert dock.book.add_area([[139.61, 35.61], [139.67, 35.61], [139.67, 35.67], [139.61, 35.67], [139.61, 35.61]], unseen="雲")
    bar, dialog = _open(dock)
    row = dialog.row_of(area)
    value, visible = dialog.rating_of(row), dialog.visible_of(row)
    assert value == (BAD if area == "横須賀港" else PART)
    saved_name = "" if area == WHOLE else area
    buttons = dialog.table.cellWidget(row, 1)
    assert buttons.drafted
    # Only the suggested button in italics (the other two upright), its dotted border in its colour.
    assert [b.font().italic() for b in buttons.buttons.values()] == [v == value for v in buttons.buttons]
    assert f"dotted {COLORS[value]}" in theme.written(buttons.buttons[value])
    _choose(dialog, row, 1, value)  # Confirm the suggested 不可/一部, rather than losing its row.
    assert dialog.rating_of(row) == value and dialog.visible_of(row) == visible
    assert not buttons.drafted and not buttons.buttons[value].font().italic()
    seen = dialog.table.cellWidget(row, 2)
    assert "案" not in seen.toolTip() and "italic" not in seen.styleSheet()
    assert any(r.area_name == saved_name and r.rating == value for r in dialog.wanted()[0])
    other = dialog.row_of(WHOLE if area != WHOLE else "横須賀港")
    assert dialog.table.cellWidget(other, 1).drafted  # Another row's suggestion is untouched.
    _choose(dialog, row, 1, value)
    assert dialog.rating_of(row) == ""
    assert not any(r.area_name == saved_name for r in dialog.wanted()[0])
    _choose(dialog, row, 1, value)
    dialog.save()
    assert wait_for(lambda: bar.dialog is None)
    assert any((r["attributes"]["NAMED_AREA_NAME"] or "") == saved_name and r["attributes"]["RATING"] == value for r in reviews.rows)


@pytest.mark.parametrize("visible", (0, 20, None))
def test_explicit_visible_choice_removes_its_draft_description_without_changing_the_rating(plugin, visible):
    p, iface, dock, tmp_path = plugin
    _setup(p, tmp_path)
    assert dock.book.add_area([[139.61, 35.61], [139.67, 35.61], [139.67, 35.67], [139.61, 35.67], [139.61, 35.61]], unseen="雲")
    _bar, dialog = _open(dock)
    row = dialog.row_of("横須賀港")
    _choose(dialog, row, 2, "—" if visible is None else f"{visible}%")
    seen = dialog.table.cellWidget(row, 2)
    assert dialog.rating_of(row) == BAD and dialog.visible_of(row) == visible
    assert "案" not in seen.toolTip() and "italic" not in seen.styleSheet()
    dialog.reject()


def test_first_rating_tip_is_visible_on_the_button_and_changes_when_confirmed(plugin):
    from qgis.PyQt.QtCore import QEvent
    from qgis.PyQt.QtGui import QHelpEvent
    from qgis.PyQt.QtWidgets import QApplication, QToolTip

    p, iface, dock, tmp_path = plugin
    _setup(p, tmp_path)
    assert dock.book.add_area([[139.61, 35.61], [139.67, 35.61], [139.67, 35.67], [139.61, 35.67], [139.61, 35.61]], unseen="雲")
    _bar, dialog = _open(dock)
    row = dialog.row_of("横須賀港")
    buttons = dialog.table.cellWidget(row, 1)
    button = buttons.buttons[BAD]
    point = button.rect().center()
    for expected in ("不可（不可範囲からの案）", BAD):
        QApplication.sendEvent(button, QHelpEvent(QEvent.Type.ToolTip, point, button.mapToGlobal(point)))
        QApplication.processEvents()
        assert QToolTip.text() == expected
        QToolTip.hideText()
        if expected != BAD:
            _choose(dialog, row, 1, BAD)
    dialog.reject()


def test_first_rating_can_be_replaced_with_a_different_choice(plugin):
    p, iface, dock, tmp_path = plugin
    _setup(p, tmp_path)
    assert dock.book.add_area([[139.61, 35.61], [139.67, 35.61], [139.67, 35.67], [139.61, 35.67], [139.61, 35.61]], unseen="雲")
    _bar, dialog = _open(dock)
    row = dialog.row_of("横須賀港")
    _choose(dialog, row, 1, GOOD)
    assert dialog.rating_of(row) == GOOD and dialog.visible_of(row) == 100
    assert not dialog.table.cellWidget(row, 1).drafted
    assert any(r.area_name == "横須賀港" and r.rating == GOOD for r in dialog.wanted()[0])
    dialog.reject()


def test_first_ratings_come_from_the_unseen_areas(plugin):
    p, iface, dock, tmp_path = plugin
    _setup(p, tmp_path)
    if not dock.book.keeps_unseen_areas():
        pytest.skip("この保存先は不可範囲を記録できない")
    # 横須賀港 all under cloud: 不可 (雲) as a first rating, said as such; the whole image only partly: 一部.
    assert dock.book.add_area([[139.61, 35.61], [139.67, 35.61], [139.67, 35.67], [139.61, 35.67], [139.61, 35.61]], unseen="雲")
    _bar, dialog = _open(dock)
    i = dialog.row_of("横須賀港")
    assert dialog.rating_of(i) == BAD and dialog.table.cellWidget(i, 3).text() == "雲"
    # Its 可視率 too: none of it seen (0%), the whole image partly (90% at most), in italics as a first value.
    assert dialog.visible_of(i) == 0 and "案" in dialog.table.cellWidget(i, 2).toolTip()
    assert "italic" in dialog.table.cellWidget(i, 2).styleSheet()
    assert dialog.rating_of(0) == PART and dialog.visible_of(0) is not None and 0 <= dialog.visible_of(0) <= 90
    assert dialog.rating_of(dialog.row_of("東京湾")) in (PART, "")
    assert "不可範囲から" in dialog.status.text() and "案" in dialog.table.cellWidget(i, 1).toolTip()
    # Written on 「保存」, but not over what someone else rated since: until confirmed, or anything of the row chosen.
    key = dialog.rows[i].key
    assert key in dialog.suggestions() and "" in dialog.suggestions() and key in [r.key for r in dialog.wanted()[0]]
    dialog.table.cellWidget(i, 4).setText("全面")
    _choose(dialog, 0, 1, PART)
    assert key not in dialog.suggestions() and "" not in dialog.suggestions()
    dialog.reject()


def test_without_named_areas_only_the_whole_image(plugin):
    p, iface, dock, tmp_path = plugin
    _setup(p, tmp_path, named=False)
    _bar, dialog = _open(dock)
    assert [r.name for r in dialog.rows] == [WHOLE] and "namedAreas" in dialog.status.text()
    dialog.reject()


def test_only_the_named_areas_of_the_rule_and_the_others_when_asked(plugin):
    """tsudo 2026-12-24: 「画像の評価に出す関心地域、基準って決められないんだっけ 種別が〇〇とか」."""
    p, iface, dock, tmp_path = plugin
    fake, reviews = _setup(p, tmp_path, rule={"kinds": ["港"]})
    dock.book.add(139.75, 35.55, object="船A", kind="船舶", activity="航行")  # in 東京湾, not of the rule
    bar, dialog = _open(dock)
    assert [r.name for r in dialog.rows] == [WHOLE, "横須賀港"]
    assert dialog.status.text() == "地名 1 件（基準: 種類 港）"
    button = dialog.outside_button
    assert button.isVisible() and button.isEnabled() and "種類 港" in button.toolTip()
    # The others at the end, what was chosen before kept; no first rating in them.
    dialog.set_rating(1, GOOD)
    button.click()
    assert wait_for(lambda: len(dialog.rows) == 3)
    bay = dialog.row_of("東京湾")
    assert bay == 2 and dialog.table.item(bay, 0).text() == "東京湾（記録 1）（基準外）" and dialog.rating_of(bay) == ""
    assert dialog.rating_of(1) == GOOD and "基準外 1 件" in dialog.status.text()
    # Put away again; one rated stays seen (it will be saved); not read twice.
    asked = len(fake.asked)
    button.click()
    assert dialog.table.isRowHidden(bay) and dialog.outside_task is None
    button.click()
    _choose(dialog, bay, 1, BAD)
    button.click()
    assert not dialog.table.isRowHidden(bay) and len(dialog.rows) == 3 and len(fake.asked) == asked
    dialog.save()
    assert wait_for(lambda: bar.dialog is None)
    assert {r["attributes"]["NAMED_AREA_NAME"]: r["attributes"]["RATING"] for r in reviews.rows} == {"東京湾": BAD, "横須賀港": GOOD}
    # Opened again: the one rated is listed though not of the rule, with its shape to light it on the map.
    _bar, again = _open(dock)
    assert [r.name for r in again.rows] == [WHOLE, "横須賀港", "東京湾"] and again.rows[2].rings
    assert again.rating_of(2) == BAD and not again.table.isRowHidden(2)
    again.outside_button.click()
    assert wait_for(lambda: again.outside_read) and len(again.rows) == 3 and "基準外 0 件" in again.status.text()
    again.reject()


def test_the_others_not_read_are_said_and_can_be_asked_again(plugin):
    p, iface, dock, tmp_path = plugin
    fake, _reviews = _setup(p, tmp_path, rule={"kinds": ["港"]})
    _bar, dialog = _open(dock)
    fake.fail_next = {"error": {"code": 500, "message": "busy"}}
    dialog.outside_button.click()
    assert wait_for(lambda: "基準外の地名の取得に失敗" in dialog.status.text())
    assert not dialog.outside_button.isChecked() and len(dialog.rows) == 2
    dialog.outside_button.click()
    assert wait_for(lambda: len(dialog.rows) == 3)
    dialog.reject()


def test_without_a_rule_no_button_for_the_others(plugin):
    p, iface, dock, tmp_path = plugin
    _setup(p, tmp_path)
    _bar, dialog = _open(dock)
    assert not dialog.outside_button.isVisible() and dialog.status.text() == "地名 2 件"
    dialog.reject()


def test_done_opens_the_window_when_the_image_has_no_rating(plugin):
    p, iface, dock, tmp_path = plugin
    fake, reviews = _setup(p, tmp_path, work=True)
    work, bar = dock.assignment_bar, dock.review_bar
    assert wait_for(lambda: work.read_at > 0)
    work.take()
    assert wait_for(lambda: work.check_button.isVisible())
    work.set_status("完了")
    assert wait_for(lambda: bar.dialog is not None)
    assert bar.dialog.later_button.text() == "あとで"
    bar.dialog.reject()
    assert wait_for(lambda: bar.dialog is None)
    # Rated already: 完了 again does not open it.
    reviews.add({"REVIEW_ID": "REV-1", "IMAGE_ID": dock.book.current.id, "RATING": GOOD, "REVIEWED_BY": "田中"},
                box(139.6, 35.5, 139.8, 35.7))
    bar.read_at.clear()
    bar.after_done(dock.book.current)
    assert wait_for(lambda: bar.rows(dock.book.current.id))
    assert bar.dialog is None and bar.label.text() == "評価: 画像全体 可"


def test_the_catalog_column(plugin):
    from mikage.ui.catalog_model import CatalogModel
    from mikage.core.catalog.api import CatalogRecord

    model = CatalogModel()
    records = [CatalogRecord({}, None, i, None, None, None, "", None, None, None) for i in "ABC"]
    model.set_records(None, records, reviews=True)
    # Next to the image's id (here the first column).
    assert [c.label for c in model.columns][:2] == ["場所", "評価"]
    assert model.text(records[0], "review") == "…"
    model.set_reviews({"A": [ImageReview("A", GOOD, area_name="呉港"), ImageReview("A", BAD, area_name="江田島")],
                       "B": [ImageReview("B", BAD)], "C": []})
    assert [model.text(r, "review") for r in records] == ["一部（不可 1/2）", BAD, ""]
    column = 1
    assert "江田島: 不可" in model.data(model.index(0, column), 3)  # ToolTipRole
    assert model.data(model.index(1, column), 9).name() == "#c62828"  # ForegroundRole
    model.sort(column)
    assert [r.id for r in model.records] == ["A", "B", "C"]
    model.sort(column, 1)
    assert [r.id for r in model.records] == ["B", "A", "C"]


def test_the_window_goes_at_once_and_comes_back_as_it_was_when_the_save_did_not_go(plugin):
    """A slow server (tsudo 2026-11-28): 「保存」 puts the window away now (the line says 送信中); back when not saved."""
    import threading

    p, iface, dock, tmp_path = plugin
    fake, reviews = _setup(p, tmp_path)
    bar, dialog = _open(dock)
    hold, refuse = threading.Event(), [{"error": {"code": 500, "message": "busy"}}]
    answer = fake.answer

    def slow(url, form):
        if url == f"{REVIEWS}/applyEdits":
            hold.wait(10)
            if refuse:
                return refuse.pop()
        return answer(url, form)

    fake.answer = slow
    dialog.set_rating(dialog.row_of("東京湾"), BAD)
    dialog.save()
    assert not dialog.isVisible() and bar.label.text() == "評価: 送信中…"
    hold.set()
    assert wait_for(lambda: dialog.isVisible() and "保存に失敗" in dialog.status.text())
    assert dialog.rating_of(dialog.row_of("東京湾")) == BAD and dialog.save_button.isEnabled() and not reviews.rows
    dialog.save()
    assert wait_for(lambda: bar.dialog is None and len(reviews.rows) == 1)
    assert bar.label.text() == "評価: 不可 1"
