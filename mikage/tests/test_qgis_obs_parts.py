"""
可動部 in QGIS (作り直し 2026-12-01; core/obs/parts.py): the form's 「可動部」 on the class's plan (a part pressed to choose
it and again for its next state, a turning part's tip dragged), 継続 from the form with the last values, 「!」 and
「前回と同じ」; the list's 「可動部」 column and the thing's plan in its flow; the plan drawn in 分類体系の編集
(ui/plan_editor.py); 「可動部の状態」 (いまの一覧, a part's states over a period, the changes).
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.PyQt.QtCore import QPoint, Qt  # noqa: E402
from qgis.PyQt.QtTest import QTest  # noqa: E402

from mikage.core.obs.parts import PartValue, plan_of  # noqa: E402
from mikage.core.obs.taxonomy import Taxon, find, normalize  # noqa: E402
from mikage.tests.test_qgis_observations import plugin  # noqa: E402,F401 (the fixture)

LON, LAT = 139.7, 35.6
KIND = "船舶 > 作業船 > クレーン船"
BOOM = {"id": "boom", "name": "ブーム", "states": ["起立", "伏せ", "格納"], "shape": "turn", "at": [200, 50, 70],
        "value": {"name": "仰角", "unit": "°"}}
RAMP = {"id": "ramp", "name": "ランプ", "states": ["上げ", "下ろし"], "shape": "rect", "at": [8, 30, 30, 40]}
HOUSE = {"id": "house", "name": "居住区", "shape": "rect", "at": [50, 25, 40, 50]}
PLAN = {"outline": [[0, 0], [260, 0], [300, 50], [260, 100], [0, 100]], "parts": [BOOM, RAMP, HOUSE]}


def classes():
    return normalize([Taxon(["船舶"]), Taxon(["船舶", "作業船"]), Taxon(["船舶", "作業船", "クレーン船"], plan=plan_of(PLAN)),
                      Taxon(["船舶", "作業船", "クレーン船", "大型"]), Taxon(["車両"])])


@pytest.fixture
def dock(plugin):
    p, iface, dock, layers, _ = plugin
    assert dock.book.set_taxonomy(classes())
    return dock


def chip(editor, state):
    """The chosen part's chip of `state` ('' for 記録なし)."""
    from qgis.PyQt.QtWidgets import QToolButton

    return next(b for b in editor.chips_box.findChildren(QToolButton) if b.text() == (state or "記録なし"))


def sized(view, width=380):
    view.resize(width, view.wanted_height(width))
    return view


def click_part(view, part_id):
    part = view.plan.part(part_id)
    p = view.to_px(*part.center())
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(round(p.x()), round(p.y())))


def drag(widget, a, b):
    """A press at `a`, a move to `b` (the button held) and a release there (QTest's move carries no button with Qt 5)."""
    from qgis.PyQt.QtCore import QEvent, QPointF
    from qgis.PyQt.QtGui import QMouseEvent
    from qgis.PyQt.QtWidgets import QApplication

    left, none = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    for kind, at, button, held in ((QEvent.Type.MouseButtonPress, a, left, left), (QEvent.Type.MouseMove, b, Qt.MouseButton.NoButton, left),
                                   (QEvent.Type.MouseButtonRelease, b, left, Qt.MouseButton.NoButton)):
        QApplication.sendEvent(widget, QMouseEvent(kind, QPointF(at), button, held, none))


def table(editor):
    return [[editor.table.item(r, c).text() for c in range(3)] for r in range(editor.table.rowCount())]


def open_new(dock, kind=KIND):
    dock.set_active(True)
    dock.map_clicked(LON, LAT, None)
    dock.kind_input.setText(kind)
    dock._kind_changed()
    return dock.parts_editor


def test_the_form_records_the_parts_on_the_plan(dock):
    book = dock.book
    assert book.keeps_parts()
    editor = open_new(dock, "車両")
    assert not editor.isVisibleTo(dock.parts_page) and not editor.said()
    # The form's 「可動部」 tab is there only while the class has parts, its name counting those said.
    tabs = dock.form_tabs
    assert not tabs.isTabVisible(tabs.indexOf(dock.parts_page))
    dock.kind_input.setText(KIND)
    dock._kind_changed()
    assert editor.isVisibleTo(dock.parts_page) and editor.said() and editor.title.text() == "可動部（クレーン船）"
    assert tabs.isTabVisible(tabs.indexOf(dock.parts_page)) and tabs.tabText(tabs.indexOf(dock.parts_page)) == "可動部"
    # The plan shows every part (居住区 a mark); the table the ones recorded, none said yet.
    assert [d.name for d in editor.plan_view.plan.parts] == ["ブーム", "ランプ", "居住区"]
    assert [d.name for d in editor.plan_view.parts()] == ["ブーム", "ランプ"]
    assert table(editor) == [["ブーム", "記録なし", ""], ["ランプ", "記録なし", ""]]
    assert editor.chosen == "boom" and not editor.same_button.isVisibleTo(dock.parts_page)
    # A chip, then the ramp pressed on the plan (chosen) and pressed again (its first state), again (the next).
    chip(editor, "起立").click()
    sized(editor.plan_view)
    click_part(editor.plan_view, "ramp")
    assert editor.chosen == "ramp" and editor.values() == [PartValue("boom", "ブーム", "起立")]
    assert tabs.tabText(tabs.indexOf(dock.parts_page)) == "可動部 1"
    QTest.qWait(400)  # not a double click
    click_part(editor.plan_view, "ramp")
    QTest.qWait(400)
    click_part(editor.plan_view, "ramp")
    assert [v.state for v in editor.values()] == ["起立", "下ろし"]
    # Keys: 0 is none, 1 the first state.
    editor.plan_view.setFocus()
    QTest.keyClick(editor.plan_view, Qt.Key.Key_0)
    assert [v.name for v in editor.values()] == ["ブーム"]
    QTest.keyClick(editor.plan_view, Qt.Key.Key_1)
    assert editor.values()[1].state == "上げ"
    # The boom's tip dragged to the thing's right (down on the plan): 90°, said from the bow.
    editor.choose("boom")
    view = editor.plan_view
    tip, pivot = view.tip_px(view.plan.part("boom")), view.to_px(200, 50)
    drag(view, tip, QPoint(round(pivot.x()), round(pivot.y()) + 40))
    assert editor.values()[0].angle == 90.0 and editor.angle_input.text() == "90" and editor.angle_text.text() == "船首から右 90°"
    # Typed: an angle as words, the number.
    editor.angle_input.setText("左 45")
    editor.angle_input.textEdited.emit("左 45")
    editor.value_input.setText("60°")
    editor.value_input.textEdited.emit("60°")
    assert table(editor)[0][1] == "起立・左 45°・仰角 60°"
    dock.object_input.setText("第一クレーン船")
    dock.submit()
    [rec] = book.living()
    assert rec.parts == (PartValue("boom", "ブーム", "起立", 315.0, 60.0), PartValue("ramp", "ランプ", "上げ"))


def test_a_number_that_cannot_be_read_keeps_the_form_open(dock):
    editor = open_new(dock)
    editor.value_input.setText("高い")
    dock.submit()
    assert dock.form.isVisible() and dock.book.living() == []
    assert dock.measure_note.text() == "ブームの仰角は数字で入力（「高い」は読み込み不可）"
    editor.value_input.setText("")
    editor.angle_input.setText("北")
    dock.submit()
    assert dock.measure_note.text() == "ブームの角度は数字（「右 30」なども可）で入力（「北」は読み込み不可）"


def test_carried_over_from_the_form_with_the_last_values_marks_and_the_same_again(dock):
    book = dock.book
    first = book.add(LON, LAT, object="第一クレーン船", kind=KIND, activity="停泊")
    dock.open_form(first.lon, first.lat, editing=first)
    editor = dock.parts_editor
    editor.set_state("boom", "伏せ")
    editor._dragged("boom", 270.0)
    editor.set_state("ramp", "上げ")
    dock.submit()
    first = book.record(first.id)
    dock.step(1)
    [carried] = book.carried()
    dock.open_form(LON, LAT, source=carried.source)
    # The last values filled in, nothing changed yet.
    assert [(v.state, v.angle) for v in editor.values()] == [("伏せ", 270.0), ("上げ", None)]
    assert editor.same_button.isVisibleTo(dock.parts_page) and editor.changed_label.text() == ""
    assert table(editor)[0][2] == "伏せ・左 90°" and editor.before_label.text().startswith("前回 10-0")
    # Changed: marked 「!」 and counted.
    editor.set_state("boom", "起立")
    editor._dragged("boom", 45.0)
    assert editor.changed_label.text().endswith("から変わった 1") and table(editor)[0][1] == "起立・右 45°  !"
    assert editor.plan_view.changed == {"boom"}
    editor.use_previous()
    assert [(v.state, v.angle) for v in editor.values()] == [("伏せ", 270.0), ("上げ", None)] and editor.changed_label.text() == ""
    editor.set_state("boom", "起立")
    editor._dragged("boom", 45.0)
    dock.submit()
    second = next(o for o in book.living() if o.image_id != first.image_id)
    assert second.object_id == first.object_id
    assert {p.name: (p.state, p.angle) for p in second.parts} == {"ブーム": ("起立", 45.0), "ランプ": ("上げ", None)}
    # The list's 継続 copies them as they were (tsudo 2026-12-17, card: 「可動部も行の継続で引き継ぐ」), kept in the store.
    dock.step(1)
    rec = book.carry(first.object_id)
    assert rec is not None and {p.name: (p.state, p.angle) for p in rec.parts} == {"ブーム": ("起立", 45.0), "ランプ": ("上げ", None)}
    book.reload()
    assert book.record(rec.id).parts == rec.parts


def test_the_list_column_and_the_flow_with_the_plan(dock):
    book = dock.book
    a = book.add(LON, LAT, object="第一クレーン船", kind=KIND, activity="停泊")
    dock.open_form(a.lon, a.lat, editing=a)
    dock.parts_editor.set_state("boom", "伏せ")
    dock.submit()
    dock.step(1)
    [c] = book.carried()
    dock.open_form(LON, LAT, source=c.source)
    dock.parts_editor.set_state("boom", "起立")
    dock.parts_editor._dragged("boom", 45.0)
    dock.submit()
    dock.render()
    heads = [dock.table.horizontalHeaderItem(i).text() for i in range(dock.table.columnCount())]
    assert heads[:4] == ["対象物", "種別", "活動", "可動部"]
    assert dock.table.item(0, 3).text() == "ブーム 起立・右 45°"
    # Nothing of them on the map.
    [mark] = [m for m in dock._base_scene().marks if m.role == "obs"]
    assert not hasattr(mark, "parts")
    dock.toggle_flow(a.object_id)
    assert dock.flow_parts.isVisibleTo(dock.flow_box) and dock.flow_plan.isVisibleTo(dock.flow_box)
    assert dock.flow_parts_label.text() == "可動部の推移（ブーム 起立 1 回／伏せ 1 回・最新: 起立・右 45°）"
    assert dock.flow_plan.values["boom"].state == "起立" and dock.flow_plan.changed == {"boom"}


def test_the_plan_drawn_in_the_classification_editor(plugin, monkeypatch):
    from mikage.ui import plan_editor

    p, iface, dock, layers, _ = plugin
    book = dock.book
    assert book.set_taxonomy(classes())
    editor = p.docks["SatObsTaxonomy"]
    editor.show()
    editor.select(["船舶", "作業船"])
    assert editor.parts_text.text() == "なし" and editor.edit_plan_button.text() == "平面図を作成…"
    assert not editor.remove_plan_button.isVisibleTo(editor.parts_box)
    editor.select(["船舶", "作業船", "クレーン船"])
    # On the tab 可動部 (tsudo 2026-12-01, 同時に出る UI を減らす), named with the parts' count.
    assert editor.form_tabs.currentIndex() == 0 and editor.form_tabs.tabText(2).startswith("可動部 ")
    assert editor.edit_plan_button.text() == "平面図を編集…" and editor.plan_preview.isVisibleTo(editor.parts_box)
    assert editor.parts_text.text() == "ブーム（起立・伏せ・格納／角度／仰角（°））、ランプ（上げ・下ろし）"
    # Below it, the plan above: made its own here (a hatch added, the parts' ids kept).
    editor.select(["船舶", "作業船", "クレーン船", "大型"])
    assert editor.parts_text.text().startswith("上位の分類「船舶 > 作業船 > クレーン船」の平面図。")
    assert editor.edit_plan_button.text() == "この分類用に作成…"
    shown = []

    def draw(dialog):
        shown.append([p.name for p in dialog.parts])
        dialog.add_drawn("rect", (100, 20), (140, 60))
        dialog.name_input.setText("ハッチ")
        dialog._name_typed()
        dialog.set_select.setCurrentIndex(1)  # 開閉
        dialog.set_select.activated.emit(1)
        return True

    monkeypatch.setattr(plan_editor.PlanEditorDialog, "exec", draw)
    editor.edit_plan()
    assert shown == [["ブーム", "ランプ", "居住区"]]
    plan = book.plan_for(f"{KIND} > 大型")
    assert [(d.id, d.name) for d in plan.parts][:3] == [("boom", "ブーム"), ("ramp", "ランプ"), ("house", "居住区")]
    hatch = plan.parts[3]
    assert (hatch.name, hatch.states, hatch.shape) == ("ハッチ", ("開", "閉", "半開"), "rect")
    assert find(book.kept_taxonomy(), ["船舶", "作業船", "クレーン船", "大型"]).plan == plan
    assert editor.edit_plan_button.text() == "平面図を編集…" and editor.remove_plan_button.isVisibleTo(editor.parts_box)
    # Removed: the one above again.
    editor.remove_plan()
    assert book.plan_for(f"{KIND} > 大型") == plan_of(PLAN)
    assert editor.edit_plan_button.text() == "この分類用に作成…"


def test_the_plan_editor():
    from mikage.core.obs.parts import TEMPLATES
    from mikage.ui.plan_editor import PlanEditorDialog

    dialog = PlanEditorDialog(None, "船舶 > 作業船", "船首", "ship", [("開閉", ("開", "閉", "半開"))])
    assert dialog.outline == list(TEMPLATES["ship"][1]) and dialog.parts == []
    assert dialog.result_plan().parts == ()
    # Drawn on the canvas: a box dragged with 四角.
    dialog.resize(1100, 720)
    dialog.show()
    QTest.qWait(50)
    canvas = dialog.canvas
    dialog.set_tool("rect")
    a, b = canvas.to_px(40, 20), canvas.to_px(90, 70)
    drag(canvas, a, b)
    [box] = dialog.parts
    assert box.shape == "rect" and box.name == "部品 1" and abs(box.at[2] - 50) < 3 and abs(box.at[3] - 50) < 3
    assert canvas.tool == "select" and dialog.chosen == box.id
    # A turning part, a copy of the box beside it, a name twice (said, not kept).
    dialog.add_drawn("turn", (200, 50), (200, 110))
    turn = dialog.parts[1]
    assert turn.shape == "turn" and turn.rest == 90.0 and turn.at == (200.0, 50.0, 60.0) and turn.turns
    dialog.choose(box.id)
    dialog.copy_part()
    assert [p.name for p in dialog.parts] == ["部品 1", "部品 2", "回る部品 1"] and dialog.parts[1].at[0] > box.at[0]
    dialog.name_input.setText("部品 1")
    dialog._name_typed()
    assert not dialog._check() and "同じ名前の部品がある: 部品 1" in dialog.problem.text()
    dialog.name_input.setText("ハッチ 2")
    dialog._name_typed()
    assert dialog._check()
    # States from a set; a number to record.
    dialog.choose(box.id)
    dialog.set_select.setCurrentIndex(1)
    dialog.set_select.activated.emit(1)
    dialog.value_input.setText("開口")
    dialog.unit_input.setText("%")
    dialog._value_typed()
    part = dialog.parts[0]
    assert part.states == ("開", "閉", "半開") and (part.value_name, part.value_unit) == ("開口", "%")
    dialog.remove_part()
    assert [p.name for p in dialog.parts] == ["ハッチ 2", "回る部品 1"]
    # The outline: a corner moved, one added, removed down to three (no fewer).
    n = len(dialog.outline)
    dialog.move_vertex(0, (5, 5))
    dialog.insert_vertex(1, (50, -5))
    assert dialog.outline[0] == (5.0, 5.0) and len(dialog.outline) == n + 1
    while len(dialog.outline) > 3:
        dialog.remove_vertex(0)
    dialog.remove_vertex(0)
    assert len(dialog.outline) == 3 and "3 つ未満に削減不可" in dialog.problem.text()
    plan = dialog.result_plan()
    assert plan_of(plan_json_of(plan)) == plan
    dialog.close()


RAIL = {"shape": "rail", "at": [30, 20, 270, 20], "ends": ["陸側", "海側"], "length": 240, "stops": [["格納位置", 0], ["中央", 50]]}
YARD = {"outline": [[0, 0], [300, 0], [300, 100], [0, 100]], "parts": [
    {"id": "c1", "name": "クレーン 1", "states": ["稼働", "停止"], "arm": 40, "rest": 90, "stand": 20, **RAIL},
    {"id": "c2", "name": "クレーン 2", "states": ["稼働", "停止"], "arm": 40, "rest": 90, "stand": 70, **RAIL}]}


def moved_to(view, part_id, pos):
    """Where a moving part's middle is on the plan at a position of its rail."""
    return view.to_px(*view.plan.part(part_id).along(pos)[:2])


def test_a_moving_part_in_the_form():
    """移動部品: dragged along its rail, a 定位置 pressed, typed in % and metres, its arm; the change from before."""
    from qgis.PyQt.QtWidgets import QToolButton

    from mikage.ui.part_editor import PartsEditor

    editor = PartsEditor()
    before = [PartValue("c1", "クレーン 1", "停止", None, None, 30.0)]
    editor.show_for(plan_of(YARD), before, "造船ドック", before, "12-20", "前")
    editor.resize(400, 640)
    editor.show()
    QTest.qWait(30)
    view = editor.plan_view
    assert editor.pos_input.text() == "30" and editor.changed_label.isHidden()
    drag(view, moved_to(view, "c1", 30), moved_to(view, "c1", 64.7))
    [v] = editor.values()
    assert (v.name, v.state, v.pos) == ("クレーン 1", "停止", 65.0) and editor.pos_input.text() == "65"
    assert editor.pos_text.text() == "陸側から 156 m（全長 240 m）" and "変わった 1" in editor.changed_label.text()
    # Near a named place it is put there; its button is the one pressed.
    drag(view, moved_to(view, "c1", 65), moved_to(view, "c1", 51.2))
    buttons = {b.text(): b for b in editor.places_box.findChildren(QToolButton)}
    assert editor.values()[0].pos == 50.0 and [n for n, b in buttons.items() if b.isChecked()] == ["中央"]
    buttons["海側の端"].click()
    assert editor.values()[0].pos == 100.0
    # Typed: metres, one that cannot be read said when saving and not kept.
    editor.pos_input.setText("60 m")
    editor.pos_input.textEdited.emit("60 m")
    assert editor.values()[0].pos == 25.0 and editor.unreadable() is None
    editor.pos_input.setText("300 m")
    editor.pos_input.textEdited.emit("300 m")
    box, said = editor.unreadable()
    assert box is editor.pos_input and "クレーン 1の位置は 0〜100 の数字" in said and "全長 240 m まで" in said
    # Its arm's tip turns; the other crane chosen by its body has no position yet, and its next state by pressing again.
    editor.set_pos("c1", 25.0)
    part = view.plan.part("c1")
    drag(view, view.tip_px(part), view.to_px(part.along(25)[0] + 40, part.along(25)[1]))
    assert editor.values()[0].angle == 0.0
    editor.choose("c2")
    assert editor.pos_input.text() == "" and editor.pos_text.text() == "0% 陸側〜100% 海側"
    view.grab()
    editor.close()


def test_the_rail_drawn_in_the_plan_editor():
    """「移動部品」: a rail drawn, bent, the part's place, its size and its arm; the ends, the length, the 定位置; two on one rail."""
    from mikage.ui.plan_editor import PlanEditorDialog

    dialog = PlanEditorDialog(None, "建物 > 造船ドック", "前", "building", [])
    dialog.resize(1100, 720)
    dialog.show()
    QTest.qWait(50)
    canvas = dialog.canvas
    dialog.set_tool("rail")
    drag(canvas, canvas.to_px(40, 50), canvas.to_px(140, 50))
    [part] = dialog.parts
    assert part.shape == "rail" and part.name == "移動部品 1" and part.states == () and part.records()
    assert part.at == pytest.approx((40, 50, 140, 50), abs=2) and canvas.tool == "select" and dialog.chosen == part.id
    assert not dialog._rail_rows[0][1].isHidden()
    dialog.put_part(plan_of({"parts": [dict(YARD["parts"][0], id=part.id, at=[40, 50, 140, 50], arm=0, ends=["", ""], stops=[], length=0)]}).parts[0])
    # Dragged along its rail; its rail's end; a corner added with a double click and taken off.
    drag(canvas, moved_to(canvas, part.id, 20), moved_to(canvas, part.id, 60.2))
    assert dialog.parts[0].stand == 60.0 and dialog.parts[0].at == (40.0, 50.0, 140.0, 50.0)
    drag(canvas, canvas.to_px(140, 50), canvas.to_px(180, 50))
    assert dialog.parts[0].at == pytest.approx((40, 50, 180, 50), abs=2)
    dialog.insert_rail_corner((100, 60))
    assert len(dialog.parts[0].rail()) == 3 and dialog.parts[0].rail()[1] == (100.0, 60.0)
    dialog.remove_rail_corner(1)
    dialog.remove_rail_corner(1)
    assert len(dialog.parts[0].rail()) == 2
    body = next(at for k, at in canvas._handles() if k == "body")
    k = canvas.scale()[0]
    from qgis.PyQt.QtCore import QPointF

    drag(canvas, body, body + QPointF(5 * k, 4 * k))
    assert dialog.parts[0].body == pytest.approx((36, 26), abs=2)
    # The arm, the ends' names, the length, a 定位置 where it stands, one typed over.
    dialog.arm_check.setChecked(True)
    assert dialog.parts[0].turns and "tip" in [k for k, _ in canvas._handles()]
    dialog.end_inputs[0].setText("閉")
    dialog.end_inputs[1].setText("開")
    dialog.length_input.setText("240")
    dialog._rail_typed()
    dialog.add_stop()
    assert dialog.parts[0].stops == (("定位置 1", 60.0),)
    dialog.stop_table.item(0, 0).setText("格納位置")
    dialog.stop_table.item(0, 1).setText("10%")
    assert dialog.parts[0].stops == (("格納位置", 10.0),) and dialog.parts[0].ends == ("閉", "開") and dialog.parts[0].length_m == 240
    # A copy on the same rail: the rail changed for both, till it is given one of its own.
    dialog.copy_part()
    first, second = dialog.parts
    assert second.at == first.at and dialog.shares_rail()
    dialog.length_input.setText("300")
    dialog._rail_typed()
    assert [p.length_m for p in dialog.parts] == [300.0, 300.0]
    dialog.split_rail()
    assert dialog.parts[1].at != dialog.parts[0].at and dialog.parts[0].at == first.at and not dialog.shares_rail()
    # Another shape has none of these rows.
    dialog.add_drawn("rect", (10, 10), (40, 40))
    assert dialog._rail_rows[0][1].isHidden()
    plan = dialog.result_plan()
    assert plan_of(plan_json_of(plan)) == plan
    canvas.grab()
    dialog.close()


def test_the_board_and_the_flow_show_positions(dock):
    from mikage.core.obs.book import FormValues
    from mikage.core.obs.parts import values_json

    book = dock.book
    assert book.update_class(("船舶", "作業船", "クレーン船"), plan=plan_of(YARD))
    rec = None
    for i, pos in enumerate((0.0, 5.0, 65.0)):
        v = PartValue("c1", "クレーン 1", "稼働", 90.0, None, pos)
        rec = book.submit(LON, LAT, FormValues(object="第一", kind=KIND, parts=values_json([v])), source=rec)
        if i < 2:
            dock.step(1)
    board = dock.open_parts_board()
    board.period_select.setCurrentIndex(3)
    assert board.now_grid.item(0, 1).text() == "稼働・65%（156 m）・右 90° ●"
    rows = [[board.changes_table.item(r, c).text() for c in range(5)] for r in range(board.changes_table.rowCount())]
    assert [r[1:4] for r in rows] == [["第一", "クレーン 1", "位置 5%（12 m）→65%（156 m）"]]


def plan_json_of(plan):
    from mikage.core.obs.parts import plan_json

    return plan_json(plan)


def test_the_board_of_a_class(dock, monkeypatch):
    """観測記録 ▸ 可動部の状態…: いまの一覧, the states of a part a day (平常との差), the changes (opened with a double click)."""
    from qgis.PyQt.QtGui import QImage, QPainter

    from mikage.core.obs.book import FormValues
    from mikage.core.obs.parts import values_json

    book = dock.book
    said = [("伏せ", 0.0), ("起立", 90.0), ("起立", 100.0)]
    first = second = None
    for i, (state, a) in enumerate(said):
        boom = PartValue("boom", "ブーム", state, a)
        # The same two things on each image (carried over).
        first = book.submit(LON, LAT, FormValues(object="第一クレーン船", kind=KIND, parts=values_json([boom])), source=first)
        second = book.submit(LON + 0.01, LAT, FormValues(object="第二クレーン船", kind=KIND,
                                                         parts=values_json([PartValue("ramp", "ランプ", "上げ" if i else "")] if i else [])),
                             source=second)
        if i < len(said) - 1:
            dock.step(1)
    opened, things = [], []
    monkeypatch.setattr(dock, "open_record", opened.append)
    monkeypatch.setattr(dock, "open_thing", things.append)
    board = dock.open_parts_board()
    assert [board.class_select.itemText(i) for i in range(board.class_select.count())] == [KIND]
    board.period_select.setCurrentIndex(3)  # 1 年 (the images are of October)
    assert board.summary.text().startswith(f"{KIND}: 対象物 2（")
    # いまの一覧: a thing a row, a part a column; the boom's turn of 10° is no change, the ramp said for the first time none.
    g = board.now_grid
    heads = [g.horizontalHeaderItem(c).text() for c in range(g.columnCount())]
    assert heads == ["対象物", "ブーム", "ランプ", "確認日"]
    cells = {g.item(r, 0).text(): [g.item(r, c).text() for c in (1, 2)] for r in range(g.rowCount())}
    assert cells == {"第一クレーン船": ["起立・右 100°", "記録なし"], "第二クレーン船": ["記録なし", "上げ"]}
    assert g.item(0, 1).background().color().name() != "#000000"
    board.now_grid.cellDoubleClicked.emit(0, 1)
    assert [o.object_name for o in opened] == [g.item(0, 0).text()]
    g.setCurrentCell(0, 1)
    assert board.thing_button.isEnabled()
    board.thing_button.click()
    assert len(things) == 1
    # 変わった記録: 第一 伏せ→起立 (a turn of 10° after it is none).
    board.tabs.setCurrentIndex(2)
    rows = [[board.changes_table.item(r, c).text() for c in range(5)] for r in range(board.changes_table.rowCount())]
    assert [r[1:5] for r in rows] == [["第一クレーン船", "ブーム", "伏せ→起立・角度 前→右 90°", "起立・右 90°"]]
    # 状態の推移 of a part.
    board.tabs.setCurrentIndex(1)
    assert [board.part_select.itemText(i) for i in range(board.part_select.count())] == ["ブーム", "ランプ"]
    b = board.board
    assert b is not None and b.unit == "week" and b.things == 2 and b.records == 6
    board.unit_select.setCurrentIndex(1)  # 日ごと
    b = board.board
    assert b.unit == "day" and sum(b.counts["起立"]) == 2 and sum(b.counts["伏せ"]) == 1 and sum(b.counts["記録なし"]) == 3
    board.part_select.setCurrentIndex(1)
    assert sum(board.board.counts["上げ"]) == 2
    board.chart.resize(700, board.chart.height())
    image = QImage(board.chart.width(), board.chart.height(), QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    board.chart.render(painter)
    painter.end()
    rect, i = next((r, i) for r, i in board.chart._bars if board.board.total(i))
    assert "件" in board.chart.tip_at(rect.center())
    # 表示範囲だけ: the view holds them.
    board.view_check.setChecked(True)
    board.reload()
    assert len(board.rows) == 2
