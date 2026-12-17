"""
観測記録ドックの地図の印をドラッグ・右ボタンで回す (tsudo 2026-12-17):

- 「選択状態の未継続のやつもドラッグ・アンド・ドロップで、それやったら継続」: a thing carried over (白抜きの印) that is
  chosen (its row, or its form open) dragged is carried over where it is let go, as Enter on its form would; one not
  chosen opens its form as a click does; a press must go the system's drag distance before it drags (a click's
  shake carries nothing over); with 2–4 点 it drags until the rear of 「測って継続」 is clicked.
- 「選択状態で、右クリックホールドでその場で回転」: the right button held on a chosen record with a length turns it round
  its centre, its front towards the pointer: a record keeps the heading, a thing carried over is carried over facing it.
- A record dragged (or turned) while its form is open: what the form has saved there (Enter put it back before).
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.gui import QgsMapMouseEvent  # noqa: E402
from qgis.PyQt.QtCore import QEvent, QPoint, Qt  # noqa: E402
from qgis.PyQt.QtGui import QImage, QKeyEvent, QPainter  # noqa: E402
from qgis.PyQt.QtWidgets import QApplication  # noqa: E402

from mikage.tests.test_qgis_observations import plugin  # noqa: E402,F401 (the fixture)

LEFT, RIGHT, NONE = Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton, Qt.MouseButton.NoButton


def painted(dock) -> None:
    """The marks painted (what a press finds is what was painted)."""
    dock.draw()
    image = QImage(800, 600, QImage.Format.Format_ARGB32)
    painter = QPainter(image)
    dock.overlay.paint(painter)
    painter.end()


def at(dock, lon, lat) -> QPoint:
    p = dock.overlay.to_pixel(lon, lat)
    return QPoint(round(p.x()), round(p.y()))


def event(dock, kind, point: QPoint, button, buttons=None):
    return QgsMapMouseEvent(dock.canvas, kind, point, button, button if buttons is None else buttons)


def press_move_release(dock, start: QPoint, dx: int, dy: int, button=LEFT, before_release=None) -> None:
    tool = dock.tool
    end = QPoint(start.x() + dx, start.y() + dy)
    tool.canvasPressEvent(event(dock, QEvent.Type.MouseButtonPress, start, button))
    tool.canvasMoveEvent(event(dock, QEvent.Type.MouseMove, QPoint(start.x() + dx // 2, start.y() + dy // 2), NONE, button))
    tool.canvasMoveEvent(event(dock, QEvent.Type.MouseMove, end, NONE, button))
    if before_release is not None:
        before_release()
    tool.canvasReleaseEvent(event(dock, QEvent.Type.MouseButtonRelease, end, button, NONE))


def record(dock, lon, lat, name, length="", heading="") -> None:
    dock.map_clicked(lon, lat, None)
    dock.object_input.setText(name)
    dock.kind_input.setText("船舶")
    dock.length_input.setText(length)
    dock.heading_input.setText(heading)
    dock.submit()


def ghost_of(dock, name):
    return next(m for m in dock.scene().marks if m.role == "ghost" and m.label.startswith(name))


def test_a_chosen_thing_carried_over_dragged_is_carried_over_where_let_go(plugin):
    p, iface, dock, layers, _ = plugin
    book = dock.book
    dock.set_active(True)
    record(dock, 139.70, 35.60, "タンカーA", "120", "90")
    record(dock, 139.75, 35.65, "タンカーB")
    dock.step(1)
    a = ghost_of(dock, "タンカーA")
    assert not a.chosen and not dock.can_drag(a)
    painted(dock)
    reach = max(3, QApplication.startDragDistance())
    # Not chosen: a press dragged is a click (its form opens), nothing recorded.
    press_move_release(dock, at(dock, a.lon, a.lat), reach + 20, 0)
    assert dock.form.isVisible() and dock.submit_button.text() == "継続（Enter）" and dock.dragging is None
    assert book.here() == []
    # Chosen now (its form open): a shake under the drag distance is a click still.
    a = ghost_of(dock, "タンカーA")
    assert a.chosen and dock.can_drag(a)
    painted(dock)
    press_move_release(dock, at(dock, a.lon, a.lat), reach - 2, 0)
    assert book.here() == [] and dock.form.isVisible()
    # Dragged: followed on the map, then carried over where it is let go, the rest as before.
    start = at(dock, a.lon, a.lat)

    def under_way():
        assert dock.dragging is not None and dock.dragging[0] == a.key
        assert dock.status.text() == "離した位置で継続（Esc で取消）"
        live = [m for m in dock._live_scene().marks if m.role == "ghost"]
        assert len(live) == 1 and live[0].key == a.key and live[0].chosen
        assert a.key not in [m.key for m in dock._base_scene().marks]

    press_move_release(dock, start, 60, -40, before_release=under_way)
    [here] = book.here()
    assert here.object_name == "タンカーA" and here.length == 120 and here.heading == 90
    assert len(book.flow(here.object_id).observations) == 2 and not dock.form.isVisible() and dock.dragging is None
    put = dock.overlay.to_pixel(here.lon, here.lat)
    assert abs(put.x() - (start.x() + 60)) <= 1 and abs(put.y() - (start.y() - 40)) <= 1
    # Esc while dragging: nothing carried over.
    b = ghost_of(dock, "タンカーB")
    dock.show_row(f"c:{book.flow_by_name('タンカーB').object_id}")
    painted(dock)
    assert ghost_of(dock, "タンカーB").chosen

    def escaped():
        key = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        dock.canvas.keyPressEvent(key)
        assert key.isAccepted() and dock.dragging is None and dock.status.text() == "ドラッグを取り消し"

    press_move_release(dock, at(dock, b.lon, b.lat), 60, 0, before_release=escaped)
    assert [o.object_name for o in book.here()] == ["タンカーA"]
    # Chosen in the list only (no form): dragged, carried over at once.
    painted(dock)
    press_move_release(dock, at(dock, b.lon, b.lat), 0, 50)
    assert sorted(o.object_name for o in book.here()) == ["タンカーA", "タンカーB"]


def test_a_thing_being_measured_as_it_is_carried_over_drags_until_its_rear(plugin):
    p, iface, dock, layers, _ = plugin
    book = dock.book
    dock.set_active(True)
    record(dock, 139.70, 35.60, "タンカーP")
    dock.step(1)
    dock.set_points(3)
    ghost = ghost_of(dock, "タンカーP")
    dock.map_clicked(ghost.lon, ghost.lat, ghost)
    assert dock.measuring == 3
    ghost = ghost_of(dock, "タンカーP")
    assert dock.can_drag(ghost)
    # The rear clicked: no drag any more.
    dock.map_clicked(139.70, 35.5985, ghost)
    assert dock.rear is not None and not dock.can_drag(ghost)
    dock.escape()
    painted(dock)
    press_move_release(dock, at(dock, ghost.lon, ghost.lat), 40, 0)
    [here] = book.here()
    assert here.object_name == "タンカーP" and dock.measuring == 0 and here.lon > ghost.lon


def test_the_right_button_held_on_a_chosen_record_turns_it(plugin):
    p, iface, dock, layers, _ = plugin
    book = dock.book
    dock.set_active(True)
    record(dock, 139.70, 35.60, "タンカーA", "120", "0")
    record(dock, 139.75, 35.65, "点だけ")
    [a] = [o for o in book.here() if o.object_name == "タンカーA"]
    [point] = [o for o in book.here() if o.object_name == "点だけ"]
    mark = next(m for m in dock.scene().marks if m.key == a.id)
    # Not chosen: nothing turns.
    assert not dock.can_rotate(mark)
    painted(dock)
    press_move_release(dock, at(dock, a.lon, a.lat), 80, 0, button=RIGHT)
    assert book.record(a.id).heading == 0 and dock.rotating is None
    # Chosen in the list: its front towards the pointer (east), shown as it turns, kept when let go.
    dock.show_row(f"o:{a.id}")
    painted(dock)
    assert dock.can_rotate(next(m for m in dock.scene().marks if m.key == a.id))

    def under_way():
        assert dock.rotating is not None and dock.rotating[0] == a.id and dock.rotating[1] == pytest.approx(90, abs=1)
        assert dock.status.text() == "向き 090°（離して確定、Esc で取消）"
        [live] = [m for m in dock._live_scene().marks if m.key == a.id]
        assert live.heading == pytest.approx(90, abs=1) and live.ends is not None

    press_move_release(dock, at(dock, a.lon, a.lat), 80, 0, button=RIGHT, before_release=under_way)
    turned = book.record(a.id)
    assert turned.heading == pytest.approx(90, abs=1) and (turned.lon, turned.lat, turned.length) == (a.lon, a.lat, a.length)
    assert dock.status.text() == "タンカーA の向きを修正" and dock.rotating is None
    # Its form open: turned (south) in the form and saved with it, the form closed.
    m = next(m for m in dock.scene().marks if m.key == a.id)
    dock.map_clicked(m.lon, m.lat, m)
    assert dock.submit_button.text() == "更新（Enter）"
    painted(dock)
    press_move_release(dock, at(dock, a.lon, a.lat), 0, 80, button=RIGHT)
    assert book.record(a.id).heading == pytest.approx(180, abs=1) and not dock.form.isVisible()
    # A point (no length) shows no heading: not turned.
    dock.show_row(f"o:{point.id}")
    painted(dock)
    assert not dock.can_rotate(next(m for m in dock.scene().marks if m.key == point.id))
    # Esc while turning: as it was.
    dock.show_row(f"o:{a.id}")
    painted(dock)

    def escaped():
        key = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
        dock.canvas.keyPressEvent(key)
        assert dock.rotating is None and dock.status.text() == "回転を取り消し"

    press_move_release(dock, at(dock, a.lon, a.lat), -80, 0, button=RIGHT, before_release=escaped)
    assert book.record(a.id).heading == pytest.approx(180, abs=1)
    # The next image: a chosen thing carried over turned (west) is carried over facing it, where it was.
    dock.step(1)
    flow = book.flow(a.object_id)
    dock.show_row(f"c:{flow.object_id}")
    painted(dock)
    ghost = ghost_of(dock, "タンカーA")
    assert ghost.chosen and dock.can_rotate(ghost)
    press_move_release(dock, at(dock, ghost.lon, ghost.lat), -80, 0, button=RIGHT)
    [here] = book.here()
    assert here.object_name == "タンカーA" and here.heading == pytest.approx(270, abs=1)
    assert (here.lon, here.lat) == pytest.approx((ghost.lon, ghost.lat), abs=1e-9) and here.length == 120


def test_a_record_dragged_with_its_form_open_stays_where_it_was_put(plugin):
    """Its form kept the place it was opened at: Enter after the drag put the record back."""
    p, iface, dock, layers, _ = plugin
    book = dock.book
    dock.set_active(True)
    record(dock, 139.70, 35.60, "タンカーA")
    [a] = book.here()
    mark = dock.scene().marks[0]
    dock.map_clicked(mark.lon, mark.lat, mark)
    dock.map_dragged(mark, 139.71, 35.61, False)
    dock.map_dragged(mark, 139.71, 35.61, True)
    moved = book.record(a.id)
    assert (moved.lon, moved.lat) == (139.71, 35.61) and not dock.form.isVisible() and dock.dragging is None
