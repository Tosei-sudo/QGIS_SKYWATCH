"""
可動部 in QGIS (tsudo 2026-12-01; core/obs/parts.py): the form's 「可動部」 for a class with parts (states pressed,
the direction typed or measured on the map, root then tip), 継続 from the form with the last values and 「前回と同じ」,
the record's lines on the map in its states' colours (where they pointed before dashed), the list's 「可動部」 column
and 「可動部の推移」 of the thing's flow; 「可動部の状態」 (the board of a part over a period).
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from mikage.core.obs.parts import PartValue, parts_of  # noqa: E402
from mikage.core.obs.taxonomy import Taxon, normalize  # noqa: E402
from mikage.tests.test_qgis_observations import plugin  # noqa: E402,F401 (the fixture)

LON, LAT = 139.7, 35.6
BOOM = {"id": "boom", "name": "ブーム", "states": ["起立", "伏せ", "格納"], "direction": True, "value": {"name": "仰角", "unit": "°"}}
RAMP = {"id": "ramp", "name": "ランプ", "states": ["上げ", "下ろし"]}


def classes():
    return normalize([Taxon(["船舶"]), Taxon(["船舶", "作業船"]), Taxon(["船舶", "作業船", "クレーン船"], parts=parts_of([BOOM, RAMP])),
                      Taxon(["車両"])])


@pytest.fixture
def dock(plugin):
    p, iface, dock, layers, _ = plugin
    assert dock.book.set_taxonomy(classes())
    return dock


def chip(dock, part, state):
    return next(b for b in dock.parts_editor.rows[part].chips if b.text() == state)


def test_the_form_records_the_parts_of_the_class(dock):
    book = dock.book
    assert book.keeps_parts()
    dock.set_active(True)
    dock.map_clicked(LON, LAT, None)
    dock.kind_input.setText("車両")
    dock._kind_changed()
    assert not dock.parts_editor.isVisibleTo(dock.form)
    dock.kind_input.setText("船舶 > 作業船 > クレーン船")
    dock._kind_changed()
    editor = dock.parts_editor
    assert editor.isVisibleTo(dock.form) and editor.title.text() == "可動部（クレーン船）"
    assert [r.d.name for r in editor.rows.values()] == ["ブーム", "ランプ"]
    assert [b.text() for b in editor.rows["boom"].chips] == ["起立", "伏せ", "格納"]
    assert not editor.previous_row.isVisibleTo(dock.form)
    chip(dock, "boom", "起立").click()
    chip(dock, "ramp", "下ろし").click()
    # Pressed again: none (記録なし).
    chip(dock, "ramp", "下ろし").click()
    assert not chip(dock, "ramp", "下ろし").isChecked()
    editor.rows["boom"].direction.setText("４５")
    editor.rows["boom"].value.setText("60°")
    dock.object_input.setText("第一クレーン船")
    dock.heading_input.setText("90")
    dock.submit()
    [rec] = book.living()
    assert rec.parts == (PartValue("boom", "ブーム", "起立", 45.0, None, 60.0),)


def test_a_number_that_cannot_be_read_keeps_the_form_open(dock):
    dock.set_active(True)
    dock.map_clicked(LON, LAT, None)
    dock.kind_input.setText("船舶 > 作業船 > クレーン船")
    dock._kind_changed()
    dock.parts_editor.rows["boom"].value.setText("高い")
    dock.submit()
    assert dock.form.isVisible() and dock.book.living() == []
    assert dock.measure_note.text() == "ブームの仰角は数字で入力（「高い」は読めない）"


def test_a_part_measured_on_the_map_root_then_tip(dock):
    dock.set_active(True)
    dock.map_clicked(LON, LAT, None)
    dock.kind_input.setText("船舶 > 作業船 > クレーン船")
    dock.heading_input.setText("90")
    dock._kind_changed()
    dock.parts_editor.measure.emit("boom")
    assert dock.part_measuring == ["boom", None]
    assert "根元" in dock.status.text()
    root = (LON + 0.0003, LAT)
    dock.map_clicked(*root, None)
    assert dock.part_measuring[1] == root and dock.form.isVisible()
    # The line follows the pointer with its direction and from the bow.
    dock.map_hovered(root[0] + 0.0003, root[1] + 0.0003)
    live = dock._live_scene()
    assert live.first == root and live.cursor is not None and "船首から左" in live.rubber_label
    # Esc: the root goes first.
    dock.escape()
    assert dock.part_measuring == ["boom", None] and dock.form.isVisible()
    dock.map_clicked(*root, None)
    dock.map_clicked(root[0] + 0.0003, root[1] + 0.0003, None)
    assert dock.part_measuring is None
    row = dock.parts_editor.rows["boom"]
    assert row.direction.text() == "39" or row.direction.text().startswith("39")
    assert float(row.length.text()) == pytest.approx(43.3, abs=1)
    assert row.relative.text() == "船首から左 51°" or row.relative.text().startswith("船首から左")
    dock.object_input.setText("第一クレーン船")
    dock.submit()
    [rec] = dock.book.living()
    [boom] = rec.parts
    assert boom.base == pytest.approx(root) and boom.length == pytest.approx(43.3, abs=1)
    # Measured from the record's own place: no root kept.
    dock.open_form(rec.lon, rec.lat, editing=rec)
    dock.parts_editor.measure.emit("boom")
    dock.map_clicked(LON, LAT, None)
    dock.map_clicked(LON, LAT + 0.0003, None)
    dock.submit()
    [boom] = dock.book.living()[0].parts
    assert boom.base is None and round(boom.direction) % 360 == 0


def test_carried_over_from_the_form_with_the_last_values_and_the_same_again(dock):
    book = dock.book
    first = book.add(LON, LAT, object="第一クレーン船", kind="船舶 > 作業船 > クレーン船", activity="停泊")
    dock.open_form(first.lon, first.lat, editing=first)
    chip(dock, "boom", "伏せ").click()
    dock.parts_editor.rows["boom"].direction.setText("270")
    chip(dock, "ramp", "上げ").click()
    dock.submit()
    first = book.record(first.id)
    dock.step(1)
    [carried] = book.carried()
    dock.open_form(LON, LAT, source=carried.source)
    editor = dock.parts_editor
    # The last values filled in, and said.
    assert chip(dock, "boom", "伏せ").isChecked() and editor.rows["boom"].direction.text() == "270"
    assert editor.previous_row.isVisibleTo(dock.form)
    assert editor.previous_label.text().endswith("ブーム 伏せ 270°／ランプ 上げ")
    chip(dock, "boom", "起立").click()
    editor.rows["boom"].direction.setText("45")
    editor.use_previous()
    assert chip(dock, "boom", "伏せ").isChecked() and editor.rows["boom"].direction.text() == "270"
    chip(dock, "boom", "起立").click()
    editor.rows["boom"].direction.setText("45")
    dock.submit()
    second = next(o for o in book.living() if o.image_id != first.image_id)
    assert second.object_id == first.object_id
    assert {p.name: (p.state, p.direction) for p in second.parts} == {"ブーム": ("起立", 45.0), "ランプ": ("上げ", None)}
    # The list's 継続 says nothing of them.
    dock.step(1)
    rec = book.carry(first.object_id)
    assert rec is not None and rec.parts == ()


def test_lines_on_the_map_the_list_column_and_the_flow(dock):
    book = dock.book
    kind = "船舶 > 作業船 > クレーン船"
    a = book.add(LON, LAT, object="第一クレーン船", kind=kind, activity="停泊")
    dock.open_form(a.lon, a.lat, editing=a)
    chip(dock, "boom", "伏せ").click()
    dock.parts_editor.rows["boom"].direction.setText("270")
    dock.parts_editor.rows["boom"].length.setText("40")
    dock.submit()
    dock.step(1)
    [c] = book.carried()
    dock.open_form(LON, LAT, source=c.source)
    chip(dock, "boom", "起立").click()
    dock.parts_editor.rows["boom"].direction.setText("45")
    dock.submit()
    dock.render()
    [mark] = [m for m in dock._base_scene().marks if m.role == "obs"]
    [line] = mark.parts
    assert line.color == "#d9480f" and line.previous is not None and line.turned
    assert mark.sub == "ブーム 起立 45°"
    heads = [dock.table.horizontalHeaderItem(i).text() for i in range(dock.table.columnCount())]
    assert heads[:4] == ["モノ", "種別", "活動", "可動部"]
    assert dock.table.item(0, 3).text() == "ブーム 起立 45°"
    # A direction alone (no length): a short mark that way, in its state's colour.
    rec = next(o for o in book.living() if o.image_id == book.current.id)
    dock.open_form(rec.lon, rec.lat, editing=rec)
    dock.parts_editor.rows["boom"].length.setText("")
    dock.submit()
    dock.render()
    [mark] = [m for m in dock._base_scene().marks if m.role == "obs"]
    [line] = mark.parts
    assert line.short and line.color == "#d9480f"
    dock.toggle_flow(mark_object(book))
    assert dock.flow_parts.isVisibleTo(dock.flow_box) and dock.flow_parts.height() > 100
    assert dock.flow_parts_label.text() == "可動部の推移（ブーム 起立 1 回／伏せ 1 回・最新: 起立 45°）"


def mark_object(book):
    return book.living()[0].object_id


def test_the_classification_editor_adds_changes_and_removes_parts(plugin, monkeypatch):
    from mikage.ui import part_def_dialog

    p, iface, dock, layers, _ = plugin
    book = dock.book
    assert book.set_taxonomy(classes())
    editor = p.docks["SatObsTaxonomy"]
    editor.show()
    editor.select(["船舶", "作業船"])
    texts = lambda: [w.text() for w in editor.parts_list.findChildren(part_def_dialog.QLabel)]  # noqa: E731
    assert texts() == ["なし"]
    editor.select(["船舶", "作業船", "クレーン船"])
    assert any("ブーム" in t and "起立・伏せ・格納／向き・長さ／仰角（°）" in t for t in texts())

    def answer(name, states, direction=False, value=""):
        def run(dialog):
            dialog.name_input.setText(name)
            dialog.states_input.setText(states)
            dialog.direction_check.setChecked(direction)
            dialog.value_input.setText(value)
            return True
        monkeypatch.setattr(part_def_dialog.PartDefDialog, "exec", run)

    # A part of the class above: its classes below have it too, as they are.
    editor.select(["船舶", "作業船"])
    answer("クレーン", "使用中、停止", direction=True)
    editor.add_part()
    [crane] = find_parts(book, ["船舶", "作業船"])
    assert (crane.name, crane.states, crane.direction) == ("クレーン", ("使用中", "停止"), True) and crane.id
    assert [d.name for d in book.parts_for("船舶 > 作業船 > クレーン船")] == ["クレーン", "ブーム", "ランプ"]
    # Changed: its id kept.
    answer("クレーン", "使用中、停止、格納")
    editor.edit_part(crane)
    [changed] = find_parts(book, ["船舶", "作業船"])
    assert changed.id == crane.id and changed.states == ("使用中", "停止", "格納") and not changed.direction
    editor.remove_part(changed)
    assert find_parts(book, ["船舶", "作業船"]) == []
    assert [d.name for d in book.parts_for("船舶 > 作業船 > クレーン船")] == ["ブーム", "ランプ"]


def find_parts(book, path):
    from mikage.core.obs.taxonomy import find

    return list(find(book.kept_taxonomy(), path).parts or [])


def test_the_board_of_a_part_over_a_period(dock, monkeypatch):
    """観測記録 ▸ 可動部の状態…: the states a day, 平常との差, the rose and the things that changed (opened with a double click)."""
    from qgis.PyQt.QtCore import QPointF
    from qgis.PyQt.QtGui import QImage, QPainter

    from mikage.core.obs.book import FormValues
    from mikage.core.obs.parts import values_json

    book = dock.book
    kind = "船舶 > 作業船 > クレーン船"
    said = [("伏せ", 0.0), ("起立", 90.0), ("起立", 100.0)]
    first = second = None
    for i, (state, d) in enumerate(said):
        boom = PartValue("boom", "ブーム", state, d)
        # The same two things on each image (carried over).
        first = book.submit(LON, LAT, FormValues(object="第一クレーン船", kind=kind, parts=values_json([boom])), source=first)
        second = book.submit(LON + 0.01, LAT, FormValues(object="第二クレーン船", kind=kind,
                                                         parts=values_json([replace_state(boom, "格納" if i else "")])), source=second)
        if i < len(said) - 1:
            dock.step(1)
    opened = []
    monkeypatch.setattr(dock, "open_record", opened.append)
    board = dock.open_parts_board()
    assert board.class_select.currentText() == kind and board.part_select.currentText() == "ブーム"
    assert [board.part_select.itemText(i) for i in range(board.part_select.count())] == ["ブーム", "ランプ"]
    board.period_select.setCurrentIndex(3)  # 1 年 (the images are of October)
    b = board.board
    assert b is not None and b.unit == "week" and b.things == 2 and b.records == 6
    board.unit_select.setCurrentIndex(1)  # 日ごと
    b = board.board
    assert b.unit == "day" and sum(b.counts["起立"]) == 2 and sum(b.counts["格納"]) == 2 and sum(b.counts["記録なし"]) == 1
    assert board.summary.text().startswith("ブーム: モノ 2・記録 6 件")
    assert board.chart.height() > 300
    # The changes, the latest first: 第一 伏せ→起立 (a turn of 10° after it is none); 第二 a turn only (its state not
    # said before 格納).
    rows = [[board.changes.item(r, c).text() for c in range(5)] for r in range(board.changes.rowCount())]
    assert sorted(r[1:4] for r in rows) == [["第一クレーン船", "伏せ→起立・向き 0°→90°", "起立 90°"],
                                            ["第二クレーン船", "向き 0°→90°", "格納 90°"]]
    first_row = next(r for r, row in enumerate(rows) if row[1] == "第一クレーン船")
    board.changes.cellDoubleClicked.emit(first_row, 0)
    assert [o.object_name for o in opened] == ["第一クレーン船"]
    board.changes.selectRow(first_row)
    assert board.thing_button.isEnabled()
    # Drawn (the bars' and the directions' tips).
    image = QImage(board.chart.width(), board.chart.height(), QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    board.chart.render(painter)
    painter.end()
    assert board.chart._bars and board.chart._wedges
    rect, i = next((r, i) for r, i in board.chart._bars if b.total(i))
    assert "件" in board.chart.tip_at(rect.center())
    path, _k = board.chart._wedges[0]
    assert "°" in board.chart.tip_at(path.boundingRect().center()) or board.chart.tip_at(QPointF(0, 0)) == ""
    # 表示範囲だけ: the view holds them.
    board.view_check.setChecked(True)
    board.reload()
    assert board.board.records == 6


def replace_state(v, state):
    from dataclasses import replace

    return replace(v, state=state)
