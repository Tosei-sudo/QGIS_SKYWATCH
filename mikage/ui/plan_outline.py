"""
輪郭を自分で描く (tsudo 2026-12-24: 「分類体系の平面図、輪郭を自分で四角やらペンやらで、書きたい」): the tools of the plan editor
(ui/plan_editor.py) that draw the outline on its canvas.

- ペン: drawn round in one go; let go, it is closed and thinned to its corners.
- 四角: from corner to corner. 丸: from its middle outwards.
- 多角形: a click a corner; a double click, a right click, Enter or its first corner closes it, Backspace takes the last corner
  off, Esc begins again (as the polygons drawn on the map).

With 足す and 削る a corner near the column or the row of one of the outline's is put in line with it. What was drawn goes to
the dialog (`outline_drawn`), which puts it on the outline (qgis_io/outline_io.py).
"""
from __future__ import annotations

import math
from typing import Optional

from qgis.PyQt.QtCore import QPointF, Qt
from qgis.PyQt.QtGui import QColor, QPainter, QPen, QPolygonF

from ..core.obs.api import plan_aligned, plan_box, plan_circle, plan_corners
from ..qgis_io.outline_io import CUT, NEW, enclosed

PEN, BOX, CIRCLE, POLYGON = "outline-pen", "outline-rect", "outline-circle", "outline-polygon"
#: The tools here (the others of the editor draw parts).
OUTLINE_TOOLS = (PEN, BOX, CIRCLE, POLYGON)
#: What is drawn, and what is cut off.
DRAWN, CUT_OFF = "#1f6feb", "#cf222e"
#: How far (px) the hand shakes with ペン; how near a corner is put in line with another; how near a press takes the first corner.
SHAKE = 3.0
ALIGN = 6.0
GRAB = 9.0
#: The least drawn (px): less is a press, not a shape.
LEAST = 8.0


class OutlineDrawing:
    """What is being drawn of the outline on the editor's canvas (`canvas`: ui/plan_editor.py PlanCanvas)."""

    def __init__(self, canvas):
        self.canvas = canvas
        #: ペン: every point; the others: the corners put down (四角・丸: where it began), plan units.
        self.points: list[tuple[float, float]] = []
        self.now: Optional[tuple[float, float]] = None
        #: The button held (ペン・四角・丸).
        self.held = False

    def active(self) -> bool:
        return self.canvas.tool in OUTLINE_TOOLS

    def clear(self) -> None:
        self.points, self.now, self.held = [], None, False
        self.canvas.update()

    # ---- where the pointer is ------------------------------------------------------------------------------------------

    def _at(self, pos: QPointF) -> tuple[float, float]:
        """A corner put down there: in line with the outline's corners (unless it is drawn anew) and its own."""
        x, y = self.canvas.to_plan(pos)
        if self.canvas.tool == CIRCLE:
            return round(x), round(y)
        others = list(self.canvas.plan.outline) if self.canvas.dialog.outline_mode() != NEW else []
        if self.canvas.tool == POLYGON:
            others += self.points
        x, y = plan_aligned((x, y), others, ALIGN / self.canvas.scale()[0])
        return round(x), round(y)

    def _near_first(self, pos: QPointF) -> bool:
        if len(self.points) < 3:
            return False
        first = self.canvas.to_px(*self.points[0])
        return math.hypot(pos.x() - first.x(), pos.y() - first.y()) <= GRAB

    # ---- the mouse and the keys ------------------------------------------------------------------------------------------

    def press(self, pos: QPointF) -> None:
        if self.canvas.tool == POLYGON:
            if self._near_first(pos):
                self.close()
                return
            at = self._at(pos)
            if not self.points or at != self.points[-1]:
                self.points.append(at)
            self.now = at
        else:
            at = self.canvas.to_plan(pos) if self.canvas.tool == PEN else self._at(pos)
            self.points, self.now, self.held = [at], at, True
        self.canvas.update()

    def move(self, pos: QPointF) -> None:
        if not self.points:
            return
        if self.canvas.tool == PEN:
            self.now = self.canvas.to_plan(pos)
            if self.now != self.points[-1]:
                self.points.append(self.now)
        else:
            self.now = self._at(pos)
        self.canvas.update()

    def release(self, pos: QPointF) -> None:
        """ペン・四角・丸 let go: drawn (多角形 is closed by `close`)."""
        if not self.held:
            return
        self.move(pos)
        shape, k = self.shape(), self.canvas.scale()[0]
        self.clear()
        xs, ys = [p[0] for p in shape], [p[1] for p in shape]
        if shape and max(max(xs) - min(xs), max(ys) - min(ys)) * k >= LEAST:
            self.canvas.dialog.outline_drawn(shape)

    def close(self) -> None:
        """多角形 closed, once it has three corners."""
        shape = list(self.points)
        if len(shape) >= 3:
            self.clear()
            self.canvas.dialog.outline_drawn(shape)

    def back(self) -> bool:
        """The last corner of the 多角形 taken off (whether there was one)."""
        if self.canvas.tool != POLYGON or not self.points:
            return False
        self.points.pop()
        self.canvas.update()
        return True

    def key(self, key: int) -> bool:
        """A key while drawing: whether it was for this."""
        if key == Qt.Key.Key_Escape and self.points:
            self.clear()
            return True
        if self.canvas.tool == POLYGON and self.points:
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.close()
                return True
            if key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
                return self.back()
        return False

    # ---- the shape -------------------------------------------------------------------------------------------------------

    def shape(self) -> list[tuple[float, float]]:
        """The corners of what is drawn so far."""
        if not self.points or self.now is None:
            return []
        tool, first = self.canvas.tool, self.points[0]
        if tool == PEN:
            return plan_corners(enclosed(self.points), SHAKE / self.canvas.scale()[0]) if len(self.points) >= 3 else []
        if tool == BOX:
            return plan_box(first, self.now)
        if tool == CIRCLE:
            return plan_circle(*first, math.dist(first, self.now))
        return list(self.points)

    def paint(self, p: QPainter) -> None:
        if not self.points or self.now is None:
            return
        color = QColor(CUT_OFF if self.canvas.dialog.outline_mode() == CUT else DRAWN)
        fill = QColor(color)
        fill.setAlpha(36)
        tool = self.canvas.tool
        px = [self.canvas.to_px(*q) for q in ([*self.points, self.now] if tool == POLYGON else self.points if tool == PEN else self.shape())]
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawPolygon(QPolygonF(px))
        p.setBrush(Qt.BrushStyle.NoBrush)
        dashed = QPen(color, 1.4, Qt.PenStyle.DashLine)
        if tool in (PEN, POLYGON):
            p.setPen(QPen(color, 2.4 if tool == PEN else 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            p.drawPolyline(QPolygonF(px))
            p.setPen(dashed)
            p.drawLine(px[-1], px[0])
            p.setPen(QPen(color, 1.6))
            p.setBrush(QColor("#ffffff"))
            for at in px[:1] if tool == PEN else px[:-1]:
                p.drawEllipse(at, 4, 4)
        else:
            p.setPen(dashed)
            p.drawPolygon(QPolygonF(px))
