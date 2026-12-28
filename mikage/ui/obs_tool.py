"""
Recording on the map (the viewer's clicks on its overlay): a click gives a
place (or the record or carried-over thing under it), a press on one of this
image's records drags it to a new place (a thing carried over that is chosen
too: carried over where it is let go, tsudo 2026-12-17), and the pointer's
moves feed the line drawn while measuring by two points. The right button
held on a chosen record (or thing carried over) and dragged turns it round
its centre, its front towards the pointer (tsudo 2026-12-17). Esc on the map steps back as Esc in
the dock does (the last point, the area corner, then the form), and Enter on
the map saves the open form (or the area) as Enter in the dock does.

While 「連続」 is on (`stamping()`, ui/obs_many.py), a double click is told
from a click (tsudo, 2026-11-09): the click waits the system's double-click
time and is dropped when the second one comes; a press elsewhere than on a
record and dragged turns what is put down (`turned`). Backspace (or Ctrl+Z)
takes the last put down back (or the last corner of a 不可範囲 being drawn),
＋ / − change how many a row has.

A 不可範囲 drawn as a polygon (tsudo 2026-12-15) is closed by a double click
(its first click added the last corner) or a right click (`closing()`, which
says whether it took it).
"""
from __future__ import annotations

import math
from typing import Callable, Optional

from qgis.core import QgsPointXY
from qgis.gui import QgsMapTool
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtWidgets import QApplication

from ..qgis_io.geometry import place_of
from .obs_overlay import Mark, ObservationOverlay


class ObservationTool(QgsMapTool):
    """
    `clicked(lon, lat, mark)` on a click (`mark`: the record or carried-over
    thing hit, else None), `hovered(lon, lat)` on moves, `dragged(mark, lon,
    lat, done)` while a record (or a thing carried over) is dragged,
    `rotated(mark, lon, lat, done)` while one is turned with the right button
    (its front towards `lon`, `lat`), `escaped()` on Esc and `entered()` on
    Enter while the map has the focus (`entered` says whether it took the key);
    `can_drag(mark)` and `can_rotate(mark)` say whether that one may move or
    turn now; `nowhere()` on a click off the earth the map shows (a UTM map
    zoomed far out), which does nothing else.
    """

    def __init__(self, canvas, overlay: ObservationOverlay, clicked: Callable[[float, float, Optional[Mark]], None],
                 hovered: Callable[[float, float], None], dragged: Callable[[Mark, float, float, bool], None],
                 can_drag: Callable[[Mark], bool], escaped: Optional[Callable[[], None]] = None,
                 entered: Optional[Callable[[], bool]] = None,
                 double_clicked: Optional[Callable[[float, float, Optional[Mark]], None]] = None,
                 turned: Optional[Callable[[float, float, float, float, bool], None]] = None,
                 stamping: Optional[Callable[[], bool]] = None, undo: Optional[Callable[[], bool]] = None,
                 stepped: Optional[Callable[[int], bool]] = None, closing: Optional[Callable[[], bool]] = None,
                 rotated: Optional[Callable[[Mark, float, float, bool], None]] = None,
                 can_rotate: Optional[Callable[[Mark], bool]] = None, nowhere: Optional[Callable[[], None]] = None):
        super().__init__(canvas)
        self.overlay = overlay
        self._clicked, self._hovered, self._dragged, self._can_drag = clicked, hovered, dragged, can_drag
        self._escaped = escaped
        self._entered = entered
        self._double_clicked, self._turned, self._stamping = double_clicked, turned, stamping
        self._undo, self._stepped, self._closing = undo, stepped, closing
        self._rotated, self._can_rotate = rotated, can_rotate
        self._nowhere = nowhere
        #: The last place the pointer was at: where a record dragged off the earth stays.
        self._at: Optional[QgsPointXY] = None
        self._press: Optional[tuple] = None
        self._drag: Optional[Mark] = None
        #: The right button held on a chosen record: (x, y, mark, turning yet).
        self._turn: Optional[list] = None
        self._turning = False
        #: A click waiting to be told from a double click: (lon, lat, mark).
        self._waiting: Optional[tuple] = None
        self._click_timer = QTimer()
        self._click_timer.setSingleShot(True)
        self._click_timer.timeout.connect(self._click_waited)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def _lon_lat(self, event) -> Optional[QgsPointXY]:
        """The place under the pointer; None off the earth the map shows, or on a map that shows nothing yet."""
        canvas = self.canvas()
        p = None if canvas.extent().isNull() else place_of(canvas.mapSettings().destinationCrs(), event.mapPoint())
        if p is not None:
            self._at = p
        return p

    def _hit(self, x: float, y: float) -> Optional[Mark]:
        # A record or carried-over thing first, then what is being put down (its places; not the corners'
        # marks over the first and last of a row, nor the one following the pointer while 連続).
        # An AI result that is none of them (`ai`) after those: it may lie over one.
        return self.overlay.hit(x, y) or self.overlay.hit(x, y, ("ai",)) or self.overlay.hit(x, y, ("slot",), keyed=True)

    def _stamps(self) -> bool:
        return self._stamping is not None and self._stamping()

    def _drag_reach(self, mark: Mark) -> float:
        """
        How far (px) a press on a mark goes before it is a drag: a record a few
        px; a thing carried over the system's drag distance, as a click there
        opens its form and a drag records it (a click's shake does not).
        """
        return max(3.0, float(QApplication.startDragDistance())) if mark.role == "ghost" else 3.0

    def canvasPressEvent(self, event) -> None:  # noqa: N802 (QGIS's name)
        if event.button() == Qt.MouseButton.RightButton:
            # The right button held on a chosen record: it turns once the pointer moves (a right click stays one).
            x, y = event.pos().x(), event.pos().y()
            mark = self.overlay.hit(x, y) if self._press is None else None
            ok = mark is not None and mark.key and self._rotated is not None and self._can_rotate is not None and self._can_rotate(mark)
            self._turn = [x, y, mark, False] if ok else None
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        p = self._lon_lat(event)
        if p is None:
            self._press = None
            if self._nowhere is not None:
                self._nowhere()
            return
        x, y = event.pos().x(), event.pos().y()
        # Checked areas lie under the records: only marks are hit.
        self._press = (x, y, self._hit(x, y), p)
        self._drag = None
        self._turning = False

    def canvasMoveEvent(self, event) -> None:  # noqa: N802
        p = self._lon_lat(event)
        if p is None:
            return
        turn = self._turn
        if turn is not None and self._press is None:
            x, y, mark, turning = turn
            if not turning and math.hypot(event.pos().x() - x, event.pos().y() - y) > max(3.0, float(QApplication.startDragDistance())):
                turn[3] = turning = True
                self.canvas().setCursor(Qt.CursorShape.SizeAllCursor)
            if turning:
                self._rotated(mark, p.x(), p.y(), False)
                return
        press = self._press
        if press is not None:
            x, y, mark, start = press
            far = math.hypot(event.pos().x() - x, event.pos().y() - y)
            if self._drag is None and not self._turning:
                if mark is not None and mark.role in ("obs", "ghost") and mark.key and self._can_drag(mark):
                    if far > self._drag_reach(mark):
                        self._drag = mark
                        self.canvas().setCursor(Qt.CursorShape.ClosedHandCursor)
                elif far > 3 and self._turned is not None and self._stamps():
                    # 連続: what is put down at the press turns to the pointer.
                    self._turning = True
                    self._cancel_click()
            if self._drag is not None:
                self._dragged(self._drag, p.x(), p.y(), False)
                return
            if self._turning:
                self._turned(start.x(), start.y(), p.x(), p.y(), False)
                return
        else:
            over = self.overlay.hit(event.pos().x(), event.pos().y(), ("obs", "ghost", "ai"))
            self.canvas().setCursor(Qt.CursorShape.PointingHandCursor if over else Qt.CursorShape.CrossCursor)
        self._hovered(p.x(), p.y())

    def canvasReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton:
            turn, self._turn = self._turn, None
            if turn is not None and turn[3]:
                # A record turned: its heading kept where the pointer is let go.
                self.canvas().setCursor(Qt.CursorShape.CrossCursor)
                p = self._lon_lat(event) or self._at
                self._rotated(turn[2], p.x(), p.y(), True)
            elif self._press is None and self._closing is not None:
                # A right click: the polygon being drawn closed (nothing else takes it).
                self._closing()
            return
        if event.button() != Qt.MouseButton.LeftButton or self._press is None:
            return
        press, self._press = self._press, None
        p = self._lon_lat(event) or self._at
        if self._drag is not None:
            mark, self._drag = self._drag, None
            self.canvas().setCursor(Qt.CursorShape.CrossCursor)
            self._dragged(mark, p.x(), p.y(), True)
            return
        if self._turning:
            self._turning = False
            self._turned(press[3].x(), press[3].y(), p.x(), p.y(), True)
            return
        if self._double_clicked is not None and self._stamps():
            # A double click may follow: the click waits for it.
            self._waiting = (p.x(), p.y(), press[2])
            self._click_timer.start(max(100, QApplication.doubleClickInterval()))
            return
        self._clicked(p.x(), p.y(), press[2])

    def canvasDoubleClickEvent(self, event) -> None:  # noqa: N802
        # Qt sends the second press of a double click as this alone (its release follows, with no press).
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if not self._stamps():
            # The polygon being drawn closed (its first click added the last corner); its release does nothing.
            if self._closing is not None and self._closing():
                self._press = None
            return
        if self._double_clicked is None:
            return
        self._cancel_click()
        self._press = None
        p = self._lon_lat(event)
        if p is None:
            return
        self._double_clicked(p.x(), p.y(), self._hit(event.pos().x(), event.pos().y()))

    def _cancel_click(self) -> None:
        self._click_timer.stop()
        self._waiting = None

    def _click_waited(self) -> None:
        waiting, self._waiting = self._waiting, None
        if waiting is not None:
            self._clicked(*waiting)

    def deactivate(self) -> None:
        self._cancel_click()
        self._turning = False
        self._turn = None
        super().deactivate()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        # The dock's Esc key works only while the dock has the focus; on the map it comes here.
        if key == Qt.Key.Key_Escape and self._escaped is not None and not event.isAutoRepeat():
            # A record being dragged (or turned) stays as it was (the dock forgets the drag), a turn is dropped.
            self._drag = self._press = self._turn = None
            self._turning = False
            self._cancel_click()
            self.canvas().setCursor(Qt.CursorShape.CrossCursor)
            self._escaped()
            event.accept()
        elif (self._undo is not None and (key == Qt.Key.Key_Backspace or (key == Qt.Key.Key_Z and event.modifiers() & Qt.KeyboardModifier.ControlModifier))
              and self._press is None and self._undo()):
            event.accept()
        elif (self._stepped is not None and key in (Qt.Key.Key_Plus, Qt.Key.Key_Minus, Qt.Key.Key_Equal)
              and self._stepped(-1 if key == Qt.Key.Key_Minus else 1)):
            event.accept()
        elif (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._entered is not None
              and not event.isAutoRepeat() and self._press is None and self._entered()):
            # The form (or the area) saved; with nothing open the key goes on to QGIS.
            event.accept()
        else:
            event.ignore()
