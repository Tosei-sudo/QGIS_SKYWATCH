"""
個体ごとの平面図 in QGIS (tsudo 2026-12-23; core/obs/parts.py plan_at, tests/test_member_plans.py): the individual's tab
「可動部」 in 分類体系の編集 (a copy of its class's plan drawn, how it differs, the class's again), 平面図の編集 beside the class's
plan (追加・変更・なし, 分類と同じに戻す), the record form that turns to the individual's plan as its name is typed, and
「可動部の状態」 with 「—」 where a thing has no such part.
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.PyQt.QtCore import QPoint, Qt  # noqa: E402
from qgis.PyQt.QtTest import QTest  # noqa: E402

from mikage.core.obs.book import FormValues  # noqa: E402
from mikage.core.obs.parts import PartValue, plan_of, state_sets, values_json  # noqa: E402
from mikage.core.obs.taxonomy import find  # noqa: E402
from mikage.tests.test_member_plans import CRANE_SHIP, KIND, OWN, TREE  # noqa: E402
from mikage.tests.test_obs_parts import PLAN  # noqa: E402
from mikage.tests.test_qgis_observations import plugin  # noqa: E402,F401 (the fixture)

LON, LAT = 139.7, 35.6


def names(parts):
    return [p.name for p in parts]


def listed(dialog):
    return [dialog.part_list.item(i).text().split("　")[0] for i in range(dialog.part_list.count())]


def beside_the_class(**kw):
    from mikage.ui.plan_editor import PlanEditorDialog

    dialog = PlanEditorDialog(plan_of(OWN), "第一", "船首", "ship", state_sets(), base=plan_of(PLAN), base_name=KIND, **kw)
    dialog.resize(1100, 700)
    dialog.show()
    QTest.qWait(50)
    return dialog


def test_the_individuals_tab(plugin, monkeypatch):
    from mikage.ui import plan_editor

    p, iface, dock, layers, _ = plugin
    book = dock.book
    assert book.set_taxonomy(TREE)
    editor = p.docks["SatObsTaxonomy"]
    editor.show()
    box = editor.member_parts_box
    member = lambda name: find(book.kept_taxonomy(), CRANE_SHIP).member(name).plan  # noqa: E731
    # Its own: how it differs from its class's now.
    editor.select(CRANE_SHIP, "第一")
    tab = editor.member_tabs.indexOf(box)
    assert editor.member_tabs.tabText(tab) == "可動部 2" and names(editor.member_plan_preview.plan.parts) == ["ブーム", "サイドランプ", "居住区"]
    assert editor.member_parts_text.text().endswith(f"分類「{KIND}」との違い: 追加 サイドランプ／変更 ブーム／なし ハッチ 1")
    assert editor.member_edit_plan_button.text() == "平面図を編集…" and editor.member_remove_plan_button.isVisibleTo(box)
    assert not editor.member_parts_note.isVisibleTo(box)
    # Another has its class's: a copy of it is drawn; closed as it is, none is made.
    editor.select(CRANE_SHIP, "第二")
    assert editor.member_parts_text.text().startswith(f"分類「{KIND}」の平面図。ブーム")
    assert editor.member_edit_plan_button.text() == "この個体用に作成…" and not editor.member_remove_plan_button.isVisibleTo(box)
    shown = []

    def draw(dialog, change):
        shown.append((names(dialog.parts), dialog.diff.text(), dialog.windowTitle()))
        change(dialog)
        return True

    monkeypatch.setattr(plan_editor.PlanEditorDialog, "exec", lambda d: draw(d, lambda _d: None))
    editor.edit_plan()
    assert member("第二") is None and shown[-1][:2] == (["ブーム", "ハッチ 1", "居住区"], "") and "第二" in shown[-1][2]

    def without_hatch(dialog):
        dialog.choose("hatch1")
        dialog.remove_part()

    monkeypatch.setattr(plan_editor.PlanEditorDialog, "exec", lambda d: draw(d, without_hatch))
    editor.edit_plan()
    assert names(member("第二").parts) == ["ブーム", "居住区"] and names(book.plan_for(KIND).parts) == ["ブーム", "ハッチ 1", "居住区"]
    assert editor.member == "第二" and editor.member_parts_text.text().endswith("との違い: なし ハッチ 1")
    # Its class's again.
    editor.member_remove_plan_button.click()
    assert member("第二") is None and editor.member_edit_plan_button.text() == "この個体用に作成…"
    # The class's own plan is drawn as before: beside nothing.
    editor.select(CRANE_SHIP)
    monkeypatch.setattr(plan_editor.PlanEditorDialog, "exec", lambda d: shown.append(d.base) or False)
    editor.edit_plan()
    assert shown[-1] is None


def test_the_plan_editor_beside_the_class():
    dialog = beside_the_class()
    canvas = dialog.canvas
    assert dialog.base_box.isVisible() and dialog.base_label.text() == f"分類「{KIND}」の平面図との違い: 追加 サイドランプ／変更 ブーム／なし ハッチ 1"
    assert listed(dialog) == ["［変更］ブーム", "［追加］サイドランプ", "居住区", "［なし］ハッチ 1"] and not dialog.outline_button.isVisible()
    # A part added is its own (削除, nothing to restore); one of the class's: 「この個体になし」.
    dialog.choose("side")
    assert dialog.remove_button.text() == "削除" and not dialog.restore_button.isEnabled()
    dialog.choose("boom")
    assert dialog.remove_button.text() == "この個体になし" and dialog.restore_button.isEnabled()
    assert "分類と違うところ:" in dialog.part_note.text() and "位置・大きさ" in dialog.part_note.text()
    # The part it does not have, pressed where the class has it (dashed): chosen, and back in its place.
    at = canvas.shape_rect(plan_of(PLAN).part("hatch1")).center()
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(round(at.x()), round(at.y())))
    assert dialog.chosen == "hatch1" and dialog._part() is None and "この個体にない部品" in dialog.part_note.text()
    assert not dialog.form_box.isEnabled() or not dialog.name_input.isEnabled()
    dialog.restore_button.click()
    assert names(dialog.parts) == ["ブーム", "ハッチ 1", "サイドランプ", "居住区"] and dialog.chosen == "hatch1"
    # Taken off again: it stays chosen in the list, one press from coming back.
    dialog.remove_part()
    assert listed(dialog)[-1] == "［なし］ハッチ 1" and dialog.chosen == "hatch1" and dialog.restorable()
    # The boom as the class has it; a part added and removed is gone from the list.
    dialog.choose("boom")
    dialog.restore_part()
    assert dialog.parts[0] == plan_of(PLAN).part("boom") and not dialog.restorable()
    dialog.choose("side")
    dialog.remove_part()
    assert listed(dialog) == ["ブーム", "居住区", "［なし］ハッチ 1"] and dialog.chosen == ""
    # The outline.
    dialog.move_vertex(0, (5, 5))
    assert dialog.outline_button.isVisible() and dialog.diff.text() == "なし ハッチ 1／輪郭"
    dialog.outline_button.click()
    assert not dialog.outline_button.isVisible() and dialog.outline == list(plan_of(PLAN).outline)
    dialog.grab()  # (painted with the marks)
    dialog.close()


def test_a_moving_part_beside_the_class():
    """Two cranes on one rail: the individual has one of them, its rail moved."""
    from mikage.ui.plan_editor import PlanEditorDialog

    rail = {"shape": "rail", "at": [20, 20, 180, 20], "body": [20, 16], "arm": 24, "rest": 90}
    base = plan_of({**PLAN, "parts": [{**rail, "id": "one", "name": "クレーン 1", "stand": 20}, {**rail, "id": "two", "name": "クレーン 2", "stand": 80}]})
    own = plan_of({**PLAN, "parts": [{**rail, "id": "one", "name": "クレーン 1", "stand": 20, "at": [20, 40, 180, 40]}]})
    dialog = PlanEditorDialog(own, "第一", "船首", "ship", state_sets(), base=base, base_name=KIND)
    dialog.resize(1100, 700)
    dialog.show()
    QTest.qWait(50)
    canvas = dialog.canvas
    assert dialog.diff.text() == "変更 クレーン 1／なし クレーン 2"
    # Pressed where the class has it (its box, its arm), not where its rail alone goes.
    two = base.part("two")
    assert canvas._gone_at(canvas.to_px(*two.center())) == canvas._gone_at(canvas.to_px(*two.tip(90))) == "two"
    assert canvas._gone_at(canvas.to_px(*two.along(50)[:2])) == ""
    # Back: on the rail as the individual has it, with the one that is on it.
    dialog.choose("two")
    dialog.grab()  # (painted: its rail and its box dashed)
    dialog.restore_part()
    assert names(dialog.parts) == ["クレーン 1", "クレーン 2"] and dialog.parts[0].at == dialog.parts[1].at == (20, 40, 180, 40)
    # One as the class has it: its rail for both on it.
    dialog.restore_part()
    assert dialog.parts == list(base.parts) and not dialog.diff
    dialog.close()


def test_the_form_turns_to_the_individuals_plan_as_its_name_is_typed(plugin):
    p, iface, dock, layers, _ = plugin
    assert dock.book.set_taxonomy(TREE)
    dock.set_active(True)
    dock.map_clicked(LON, LAT, None)
    dock.kind_input.setText(KIND)
    dock._kind_changed()
    editor = dock.parts_editor
    shown = lambda: (editor.title.text(), names(editor.plan_view.parts()))  # noqa: E731
    assert shown() == ("可動部（クレーン船）", ["ブーム", "ハッチ 1"])
    editor.set_state("boom", "起立")
    for name in ("第一", "KS-1"):  # its name, another name of it
        dock.object_input.setText(name)
        dock.object_input.textEdited.emit(name)
        assert shown() == ("可動部（第一の平面図）", ["ブーム", "サイドランプ"]), name
        assert [v.state for v in editor.values()] == ["起立"]  # what was said stays
        dock.object_input.setText("第二")
        dock.object_input.textEdited.emit("第二")
        assert shown() == ("可動部（クレーン船）", ["ブーム", "ハッチ 1"])
    dock.object_input.setText("第一")
    dock.object_input.textEdited.emit("第一")
    editor.set_state("side", "開")
    dock.submit()
    [rec] = dock.book.living()
    assert {v.name: v.state for v in rec.parts} == {"ブーム": "起立", "サイドランプ": "開"}
    # Opened again: the individual's.
    dock.open_form(rec.lon, rec.lat, editing=rec)
    assert shown()[0] == "可動部（第一の平面図）" and [v.state for v in editor.values()] == ["起立", "開"]


def test_the_board_says_which_parts_a_thing_does_not_have(plugin):
    p, iface, dock, layers, _ = plugin
    book = dock.book
    assert book.set_taxonomy(TREE)
    book.submit(LON, LAT, FormValues(object="第一", kind=KIND, parts=values_json([PartValue("side", "サイドランプ", "開")])))
    book.submit(LON + 0.01, LAT, FormValues(object="第二", kind=KIND, parts=values_json([PartValue("hatch1", "ハッチ 1", "閉")])))
    board = dock.open_parts_board()
    board.period_select.setCurrentIndex(3)  # 1 年
    g = board.now_grid
    assert [g.horizontalHeaderItem(c).text() for c in range(g.columnCount())] == ["対象物", "ブーム", "ハッチ 1", "サイドランプ", "確認日"]
    cells = {g.item(r, 0).text(): [g.item(r, c).text() for c in (1, 2, 3)] for r in range(g.rowCount())}
    assert cells == {"第一": ["記録なし", "—", "開"], "第二": ["記録なし", "閉", "—"]}
