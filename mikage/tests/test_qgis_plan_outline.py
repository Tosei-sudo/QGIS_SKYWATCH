"""
輪郭を自分で描く in QGIS (tsudo 2026-12-24; ui/plan_outline.py, qgis_io/outline_io.py): ペン・四角・丸・多角形 on the plan editor's
canvas, 描き直す・足す・削る, what an outline cannot be, 元に戻す・やり直し, the 下絵 that stays while it is traced.
"""
import math

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.PyQt.QtCore import QEvent, QPointF, Qt  # noqa: E402
from qgis.PyQt.QtGui import QColor, QMouseEvent, QPixmap  # noqa: E402
from qgis.PyQt.QtTest import QTest  # noqa: E402
from qgis.PyQt.QtWidgets import QApplication  # noqa: E402

from mikage.core.obs.outline import area, circle  # noqa: E402
from mikage.core.obs.parts import TEMPLATES, plan_of  # noqa: E402
from mikage.qgis_io.outline_io import ADD, APART, CUT, HOLE, NEW, NOTHING, OPEN, SAME, SPLIT, drawn_on, enclosed  # noqa: E402
from mikage.ui.plan_editor import PlanEditorDialog  # noqa: E402
from mikage.ui.plan_outline import BOX, CIRCLE, PEN, POLYGON  # noqa: E402

HALL = [(0, 0), (200, 0), (200, 100), (0, 100)]
LEFT, RIGHT, NONE = Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton, Qt.MouseButton.NoButton


def corners(points):
    return {(round(x), round(y)) for x, y in points}


# ---- on the outline (qgis_io/outline_io.py) ----------------------------------------------------------------------------


def test_drawn_on_the_outline():
    annex = [(0, 80), (90, 80), (90, 160), (0, 160)]
    out, why = drawn_on(HALL, annex, ADD)
    assert why == "" and corners(out) == {(0, 0), (200, 0), (200, 100), (90, 100), (90, 160), (0, 160)} and len(out) == 6
    out, why = drawn_on(HALL, [(150, -10), (210, -10), (210, 40), (150, 40)], CUT)
    assert why == "" and corners(out) == {(0, 0), (150, 0), (150, 40), (200, 40), (200, 100), (0, 100)}
    out, why = drawn_on(HALL, annex, NEW)
    assert why == "" and corners(out) == corners(annex) and len(out) == 4
    # Without an outline what is added is the outline.
    assert corners(drawn_on([], annex, ADD)[0]) == corners(annex)


@pytest.mark.parametrize("shape, how, why", [
    ([(300, 0), (400, 0), (400, 50)], ADD, APART),
    ([(90, -10), (110, -10), (110, 110), (90, 110)], CUT, SPLIT),
    ([(50, 40), (80, 40), (80, 60), (50, 60)], CUT, HOLE),
    ([(-10, -10), (210, -10), (210, 110), (-10, 110)], CUT, NOTHING),
    ([(50, 40), (80, 40), (80, 60), (50, 60)], ADD, SAME),
    ([(300, 0), (400, 0), (400, 50)], CUT, SAME),
    ([(0, 0), (50, 50)], NEW, OPEN),
    ([(0, 0), (50, 50), (100, 100)], ADD, OPEN),
])
def test_what_an_outline_cannot_be_leaves_it_as_it_was(shape, how, why):
    assert drawn_on(HALL, shape, how) == (HALL, why)
    assert drawn_on([], HALL, CUT) == ([], NOTHING)


def test_what_a_line_goes_round():
    # An end drawn past the beginning leaves no tail; a loop within it no hole.
    ring = [(100 + 50 * math.cos(a / 20), 100 + 50 * math.sin(a / 20)) for a in range(0, 126)]
    assert area(enclosed([*ring, (155, 110), (170, 125)])) == pytest.approx(math.pi * 2500, rel=0.05)
    curl = [(0, 0), (100, 0), (100, 60), (60, 60), (60, 40), (80, 40), (80, 80), (0, 80)]
    out = enclosed(curl)
    assert area(out) >= 7500 and enclosed([(0, 0), (0, 0)]) == []


# ---- on the canvas -----------------------------------------------------------------------------------------------------


@pytest.fixture
def dialog():
    d = PlanEditorDialog(plan_of({"outline": HALL, "parts": [{"id": "d", "name": "大扉", "states": ["開", "閉"], "at": [190, 30, 14, 40]}]}),
                         "建物 > 格納庫", "前", "building", [], [("参考写真 1", photo())])
    d.resize(1100, 720)
    d.show()
    QTest.qWait(30)
    yield d
    d.close()


def photo():
    p = QPixmap(400, 100)
    p.fill(QColor("#8d5a4a"))
    return p


def send(canvas, kind, at, button, held):
    QApplication.sendEvent(canvas, QMouseEvent(kind, QPointF(at), button, held, Qt.KeyboardModifier.NoModifier))


def stroke(canvas, points):
    """The pointer dragged along plan points."""
    px = [canvas.to_px(*p) for p in points]
    send(canvas, QEvent.Type.MouseButtonPress, px[0], LEFT, LEFT)
    for at in px[1:]:
        send(canvas, QEvent.Type.MouseMove, at, NONE, LEFT)
    send(canvas, QEvent.Type.MouseButtonRelease, px[-1], LEFT, NONE)


def click(canvas, point, button=LEFT):
    at = canvas.to_px(*point)
    send(canvas, QEvent.Type.MouseButtonPress, at, button, button)
    send(canvas, QEvent.Type.MouseButtonRelease, at, button, NONE)


def test_the_pen_draws_the_outline_anew(dialog):
    canvas = dialog.canvas
    dialog.tool_buttons[PEN].click()
    assert "一筆で囲む" in dialog.hint.text() and "置き換わる" in dialog.hint.text()
    stroke(canvas, circle(100, 50, 40, 300))
    canvas.grab()
    assert 8 <= len(dialog.outline) <= 40 and area(dialog.outline) == pytest.approx(math.pi * 1600, rel=0.05)
    # Its corners are moved next; the parts are as they were.
    assert canvas.tool == "select" and [p.id for p in dialog.parts] == ["d"] and dialog.parts[0].at == (190, 30, 14, 40)
    # A press alone draws nothing.
    was = list(dialog.outline)
    dialog.tool_buttons[PEN].click()
    click(canvas, (100, 50))
    assert dialog.outline == was and dialog.problem.isHidden()


def test_boxes_and_circles_added_and_cut(dialog):
    canvas = dialog.canvas
    dialog.tool_buttons[BOX].click()
    room = canvas.frame
    dialog.mode_buttons[ADD].click()
    assert canvas.frame[3] > room[3]  # more room to draw past it
    # Begun a little off the outline's left side: put in line with it.
    stroke(canvas, [(2, 80), (50, 120), (90, 150)])
    assert corners(dialog.outline) == {(0, 0), (200, 0), (200, 100), (90, 100), (90, 150), (0, 150)} and canvas.tool == BOX
    stroke(canvas, [(300, 0), (320, 40)])
    assert "離れているため、足せない" in dialog.problem.text() and not dialog.problem.isHidden() and len(dialog.outline) == 6
    dialog.mode_buttons[CUT].click()
    dialog.tool_buttons[CIRCLE].click()
    assert dialog.problem.isHidden()
    stroke(canvas, [(0, 0), (30, 0)])
    assert len(dialog.outline) > 8 and (0.0, 0.0) not in dialog.outline and (30.0, 0.0) in dialog.outline
    stroke(canvas, [(100, 50), (110, 50)])
    assert "穴のある輪郭" in dialog.problem.text()
    assert dialog.result_plan().outline == tuple(dialog.outline)


def test_the_polygon(dialog):
    canvas = dialog.canvas
    dialog.tool_buttons[POLYGON].click()
    for p in ((0, 0), (120, 0), (120, 60)):
        click(canvas, p)
    canvas.grab()
    # Backspace and Ctrl+Z take the last corner off, Esc all of them (the tool stays), once more leaves the tool.
    QTest.keyClick(canvas, Qt.Key.Key_Backspace)
    dialog.undo()
    assert len(canvas.drawing.points) == 1 and dialog.outline == HALL
    QTest.keyClick(canvas, Qt.Key.Key_Escape)
    assert canvas.drawing.points == [] and canvas.tool == POLYGON and dialog.isVisible()
    # Closed with a double click, a right click, Enter, its first corner.
    closings = {
        "double": lambda: send(canvas, QEvent.Type.MouseButtonDblClick, canvas.to_px(20, 90), LEFT, LEFT),
        "right": lambda: click(canvas, (60, 40), RIGHT),
        "enter": lambda: QTest.keyClick(canvas, Qt.Key.Key_Return),
        "first": lambda: click(canvas, (1, 1)),
    }
    for name, closed in closings.items():
        dialog.outline = list(HALL)
        dialog.canvas.refit()
        dialog.set_tool(POLYGON)
        for p in ((0, 0), (120, 0), (120, 60), (20, 90)):
            click(canvas, p)
        closed()
        assert dialog.outline and corners(dialog.outline) == {(0, 0), (120, 0), (120, 60), (20, 90)}, name
        assert canvas.tool == "select" and dialog.isVisible() and dialog.result() == 0
    dialog.set_tool(POLYGON)
    QTest.keyClick(canvas, Qt.Key.Key_Escape)
    assert canvas.tool == "select" and dialog.isVisible()


def test_undo_and_redo(dialog):
    canvas = dialog.canvas
    ctrl = Qt.KeyboardModifier.ControlModifier
    assert not dialog.undo_button.isEnabled() and not dialog.redo_button.isEnabled()
    # A corner dragged is one step, however many moves it took.
    stroke(canvas, [(0, 0), (-5, -5), (-10, -8), (-20, -10)])
    assert dialog.outline[0] == (-20.0, -10.0) and len(dialog.steps) == 2
    dialog.set_tool("rect")
    stroke(canvas, [(20, 20), (60, 60)])
    assert len(dialog.parts) == 2 and len(dialog.steps) == 3
    # The new part's name is being typed: with nothing typed yet, Ctrl+Z is the plan's.
    dialog.activateWindow()
    QTest.keyClick(dialog.name_input, Qt.Key.Key_Z, ctrl)
    assert len(dialog.parts) == 1 and dialog.chosen == "" and dialog.redo_button.isEnabled()
    QTest.keyClick(canvas, Qt.Key.Key_Z, ctrl)
    assert dialog.outline == HALL and not dialog.undo_button.isEnabled()
    QTest.keyClick(canvas, Qt.Key.Key_Y, ctrl)
    dialog.redo_button.click()
    assert dialog.outline[0] == (-20.0, -10.0) and len(dialog.parts) == 2 and not dialog.redo_button.isEnabled()
    # A name typed, the button pressed: the name is a step too.
    dialog.choose("d")
    dialog.name_input.setText("正面扉")
    dialog.undo_button.click()
    assert dialog.parts[0].name == "大扉" and dialog.name_input.text() == "大扉"
    # A change after going back: what was undone is gone.
    dialog.template_select.setCurrentIndex(dialog.template_select.findData("vehicle"))
    dialog.template_select.activated.emit(dialog.template_select.currentIndex())
    assert corners(dialog.outline) == corners(TEMPLATES["vehicle"][1]) and dialog.template_select.currentIndex() == 0
    assert not dialog.redo_button.isEnabled() and dialog.undo_button.isEnabled()


def test_the_photo_stays_where_it_was_laid(dialog):
    canvas = dialog.canvas
    dialog.photo_select.setCurrentIndex(1)
    laid = canvas.underlay_box()
    assert laid == (0, 25, 200, 75)
    dialog.set_tool(BOX)
    stroke(canvas, [(20, 30), (120, 60)])
    assert corners(dialog.outline) == {(20, 30), (120, 30), (120, 60), (20, 60)} and canvas.underlay_box() == laid
    # Within the outline it is seen (the outline is not filled over it).
    at = canvas.to_px(60, 45)
    dpr = canvas.grab().devicePixelRatio()
    seen = canvas.grab().toImage().pixelColor(int(at.x() * dpr), int(at.y() * dpr))
    assert seen.red() - seen.blue() > 15
    dialog._turn_photo()
    assert canvas.underlay_box() == (75, -50, 125, 150) and canvas.frame[1] < -50
    dialog.photo_select.setCurrentIndex(0)
    assert canvas.underlay is None
    canvas.grab()
