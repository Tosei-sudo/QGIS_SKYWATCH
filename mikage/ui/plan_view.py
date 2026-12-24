"""
平面図 (可動部, 作り直し 2026-12-01; core/obs/parts.py): a class's plan painted, its front to the right: the outline,
each part in its state's colour (記録なし hatched grey, 目印 light grey), a turning part as an arm at its angle (dashed
at rest when none is recorded), a moving part on its rail where it is (hatched where none is recorded, dashed where
the thing's record before had it; its arm at its angle; the rail's named places under it), the part chosen outlined in
blue, a part changed since the thing's record before marked 「!」.

Shown in the record form (ui/part_editor.py: pressed, a part is chosen, pressed again its next state; a turning part's
tip dragged sets its angle, a moving one dragged its position), in 分類体系の編集 and この対象物の流れ (only shown), and under the plan editor's canvas
(ui/plan_editor.py, which draws on it).
"""
from __future__ import annotations

import math
import re
from typing import Collection, Iterable, Mapping, Optional

from qgis.PyQt.QtCore import QEvent, QPointF, QRectF, Qt, pyqtSignal
from qgis.PyQt.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen, QPolygonF
from qgis.PyQt.QtWidgets import QSizePolicy, QToolTip, QWidget

from ..core.obs.api import BACKS, PartDef, PartValue, Plan, angle_text, end_names, pos_text

OUTLINE = "#475569"
OUTLINE_FILL = "#f8fafc"
MARK_FILL = "#e2e8f0"
MARK_LINE = "#94a3b8"
NO_RECORD = "#9ca3af"
NO_RECORD_FILL = "#f3f4f6"
CHOSEN = "#1f6feb"
CHANGED = "#cf222e"
TEXT = "#24292f"
MUTED = "#57606a"
#: Around the plan (px).
MARGIN = 14
#: How near (px) a press is to a turning part's tip, or its arm, to take it.
TIP_SLACK = 12
ARM_SLACK = 8
#: A rail and its named places; the least size (px) of a part on it.
RAIL = "#64748b"
RAIL_TICK = "#cbd5e1"
PLACE = "#7c5cbf"
LEAST_BODY = 11.0
#: The angle dragged goes in steps of this (degrees).
SNAP = 5


def _light(color: str) -> bool:
    c = QColor(color)
    return (0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()) > 170


def _short_name(name: str) -> str:
    """A part's name made short for a small shape: its number (「ハッチ 3」 → 「3」), else its first letter."""
    m = re.search(r"(\d+)\s*$", name)
    return m.group(1) if m else name[:1]


def _segment_distance(p: QPointF, a: QPointF, b: QPointF) -> float:
    dx, dy = b.x() - a.x(), b.y() - a.y()
    length = dx * dx + dy * dy
    t = 0.0 if length == 0 else max(0.0, min(1.0, ((p.x() - a.x()) * dx + (p.y() - a.y()) * dy) / length))
    return math.hypot(p.x() - (a.x() + t * dx), p.y() - (a.y() + t * dy))


class PlanView(QWidget):
    """A class's plan (see the module). `interactive`: its parts are chosen, stepped and turned (the record form)."""

    #: A part chosen (its id).
    picked = pyqtSignal(str)
    #: A part chosen pressed again: its next state.
    stepped = pyqtSignal(str)
    #: A turning part's tip dragged: its angle (degrees from the front, clockwise).
    turned = pyqtSignal(str, float)
    #: A moving part dragged along its rail: its position (%).
    slid = pyqtSignal(str, float)
    #: A key on a part: its state ('' 記録なし).
    keyed = pyqtSignal(str, str)

    def __init__(self, parent: Optional[QWidget] = None, interactive: bool = False, max_height: int = 260, min_height: int = 90):
        super().__init__(parent)
        self.plan: Optional[Plan] = None
        self.front = "前"
        self.values: dict[str, PartValue] = {}
        self.changed: set[str] = set()
        #: What the thing's record before said, by part id (a moving part's place then, dashed).
        self.before: dict[str, PartValue] = {}
        self.chosen = ""
        self.interactive = interactive
        self.max_height, self.min_height = max_height, min_height
        #: A trace picture under the plan (the editor's 下絵), with its opacity.
        self.underlay = None
        self._press: Optional[tuple[str, str, QPointF]] = None
        #: A moving part dragged: how far (%) the pointer took it from its middle.
        self._grip = 0.0
        self._dragging = False
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(220)
        if interactive:
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(min_height)

    # ---- what is shown -----------------------------------------------------------------------------------------

    def set_plan(self, plan: Optional[Plan], front: str = "前") -> None:
        self.plan = plan.laid_out() if plan is not None else None
        self.front = front or "前"
        if self.chosen and (self.plan is None or self.plan.part(self.chosen) is None):
            self.chosen = ""
        self._fit_height()
        self.update()

    def set_values(self, values: Mapping[str, PartValue], changed: Iterable[str] = (),
                   before: Optional[Mapping[str, PartValue]] = None) -> None:
        """The parts' values by part id, the parts changed since the thing's record before, and what that one said."""
        self.values = dict(values)
        self.changed = set(changed)
        self.before = dict(before or {})
        self.update()

    def set_chosen(self, part_id: str) -> None:
        self.chosen = part_id or ""
        self.update()

    def parts(self) -> list[PartDef]:
        """The parts that can be chosen (目印 left out), in the plan's order."""
        return [p for p in self.plan.parts if p.records()] if self.plan else []

    # ---- where things are ---------------------------------------------------------------------------------------

    def _top(self) -> float:
        return QFontMetrics(self._small()).height() + 4

    def _small(self) -> QFont:
        f = QFont(self.font())
        f.setPointSizeF(max(7.0, f.pointSizeF() * 0.85))
        return f

    def _bounds(self) -> tuple[float, float, float, float]:
        return self.plan.bounds() if self.plan else (0.0, 0.0, 200.0, 100.0)

    def wanted_height(self, width: int) -> int:
        x0, y0, x1, y1 = self._bounds()
        w = max(1.0, x1 - x0)
        h = (width - 2 * MARGIN) * (y1 - y0) / w + 2 * MARGIN + self._top() + 16
        return int(max(self.min_height, min(self.max_height, h)))

    def _fit_height(self) -> None:
        h = self.wanted_height(max(self.width(), self.minimumWidth()))
        if h != self.height():
            self.setFixedHeight(h)

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().resizeEvent(event)
        self._fit_height()

    def scale(self) -> tuple[float, float, float]:
        """Plan units to pixels: (k, ox, oy), x px = ox + k x."""
        x0, y0, x1, y1 = self._bounds()
        top = self._top()
        k = min((self.width() - 2 * MARGIN) / max(1.0, x1 - x0), (self.height() - 2 * MARGIN - top - 16) / max(1.0, y1 - y0))
        k = max(k, 0.05)
        ox = (self.width() - k * (x1 - x0)) / 2 - k * x0
        oy = top + MARGIN + ((self.height() - top - 2 * MARGIN - 16) - k * (y1 - y0)) / 2 - k * y0
        return k, ox, oy

    def to_px(self, x: float, y: float) -> QPointF:
        k, ox, oy = self.scale()
        return QPointF(ox + k * x, oy + k * y)

    def to_plan(self, p: QPointF) -> tuple[float, float]:
        k, ox, oy = self.scale()
        return ((p.x() - ox) / k, (p.y() - oy) / k)

    def angle_of(self, part: PartDef) -> Optional[float]:
        v = self.values.get(part.id)
        return v.angle if v is not None else None

    def pos_of(self, part: PartDef) -> Optional[float]:
        """A moving part's position as recorded (%); None none."""
        v = self.values.get(part.id)
        return v.pos if v is not None else None

    def mover(self, part: PartDef, pos: Optional[float]) -> QPolygonF:
        """A moving part's box at a position of its rail (px), turned as the rail goes there."""
        x, y, way = part.along(pos)
        c, k, a = self.to_px(x, y), self.scale()[0], math.radians(way)
        w, h = max(LEAST_BODY, part.body[0] * k) / 2, max(LEAST_BODY, part.body[1] * k) / 2
        return QPolygonF([QPointF(c.x() + u * math.cos(a) - v * math.sin(a), c.y() + u * math.sin(a) + v * math.cos(a))
                          for u, v in ((-w, -h), (w, -h), (w, h), (-w, h))])

    def shape_rect(self, part: PartDef) -> QRectF:
        if part.moves:
            return self.mover(part, self.pos_of(part)).boundingRect()
        x0, y0, x1, y1 = part.box()
        a, b = self.to_px(x0, y0), self.to_px(x1, y1)
        return QRectF(a, b).normalized()

    def tip_px(self, part: PartDef) -> QPointF:
        return self.to_px(*part.tip(self.angle_of(part), self.pos_of(part)))

    def pivot_px(self, part: PartDef) -> QPointF:
        """What a part's angle turns round: a turning part's pivot, a moving one's middle."""
        return self.to_px(*part.center()) if not part.moves else self.to_px(*part.along(self.pos_of(part))[:2])

    def part_at(self, pos: QPointF, everything: bool = False) -> tuple[str, str]:
        """The part under a point and where on it ('tip', 'arm', 'body'; a moving one: 'tip', 'mover', and 'rail' with
        `everything`); ('', '') none. `everything`: 目印 too."""
        if self.plan is None:
            return "", ""
        parts = [p for p in self.plan.parts if p.placed() and (everything or p.records())]
        # The chosen one first: two on a rail may stand on each other.
        movers = sorted((p for p in reversed(parts) if p.moves), key=lambda p: p.id != self.chosen)
        for p in movers:
            tip = self.tip_px(p)
            if p.turns and math.hypot(pos.x() - tip.x(), pos.y() - tip.y()) <= TIP_SLACK:
                return p.id, "tip"
        for p in movers:
            box = self.mover(p, self.pos_of(p))
            if box.containsPoint(pos, Qt.FillRule.OddEvenFill) or any(
                    _segment_distance(pos, box[i], box[(i + 1) % 4]) <= 3 for i in range(4)):
                return p.id, "mover"
        for p in movers:
            if p.turns and _segment_distance(pos, self.pivot_px(p), self.tip_px(p)) <= ARM_SLACK:
                return p.id, "arm"
        for p in reversed([p for p in parts if p.turns and not p.moves]):
            pivot, tip = self.pivot_px(p), self.tip_px(p)
            if math.hypot(pos.x() - tip.x(), pos.y() - tip.y()) <= TIP_SLACK:
                return p.id, "tip"
            if _segment_distance(pos, pivot, tip) <= ARM_SLACK:
                return p.id, "arm"
        if everything:
            for p in movers:
                rail = [self.to_px(x, y) for x, y in p.rail()]
                if any(_segment_distance(pos, a, b) <= 6 for a, b in zip(rail, rail[1:])):
                    return p.id, "rail"
        for p in reversed([p for p in parts if not p.turns and not p.moves]):
            r = self.shape_rect(p)
            if p.shape == "circle":
                c = r.center()
                if math.hypot(pos.x() - c.x(), pos.y() - c.y()) <= r.width() / 2 + 3:
                    return p.id, "body"
            elif r.adjusted(-3, -3, 3, 3).contains(pos):
                return p.id, "body"
        return "", ""

    # ---- painting ------------------------------------------------------------------------------------------------

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#ffffff"))
        if self.plan is None:
            p.end()
            return
        self.paint_plan(p)
        p.end()

    def paint_plan(self, p: QPainter) -> None:
        small = self._small()
        p.setFont(small)
        p.setPen(QColor(MUTED))
        top = self._top()
        back = BACKS.get(self.front, "後ろ")
        p.drawText(QRectF(6, 2, self.width() / 2, top), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), f"◀ {back}")
        p.drawText(QRectF(self.width() / 2, 2, self.width() / 2 - 6, top), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                   f"{self.front} ▶")
        if self.underlay is not None:
            self.paint_underlay(p)
        if self.plan.outline:
            poly = QPolygonF([self.to_px(x, y) for x, y in self.plan.outline])
            p.setPen(QPen(QColor(OUTLINE), 2))
            # Over a trace picture only its line: filled, it would hide what is traced.
            p.setBrush(QBrush(QColor(OUTLINE_FILL)) if self.underlay is None else QBrush(Qt.BrushStyle.NoBrush))
            p.drawPolygon(poly)
        parts = [d for d in self.plan.parts if d.placed()]
        movers = [d for d in parts if d.moves]
        for d in [d for d in parts if not d.records()] + [d for d in parts if d.records() and not d.turns and not d.moves]:
            self._paint_shape(p, d)
        # A rail once, however many are on it.
        for d in {d.at: d for d in movers}.values():
            # A place where one stands is named by its label.
            self._paint_rail(p, d, {m.place_at(at) for m in movers if m.at == d.at and (at := self.pos_of(m)) is not None})
        for d in [d for d in parts if d.turns and not d.moves]:
            self._paint_turn(p, d)
        for d in sorted(movers, key=lambda d: d.id == self.chosen):
            self._paint_mover(p, d)
        for d in parts:
            if d.id in self.changed:
                self._paint_changed(p, d)

    def paint_underlay(self, p: QPainter) -> None:
        """The editor's trace picture (ui/plan_editor.py)."""

    def _fill(self, d: PartDef) -> tuple[Optional[str], bool]:
        """A part's colour ('' 目印, None 記録なし) and whether its text is light."""
        if not d.records():
            return "", False
        v = self.values.get(d.id)
        if v is None or not v.state:
            return None, False
        color = d.color_of(v.state)
        return color, not _light(color)

    def _paint_shape(self, p: QPainter, d: PartDef) -> None:
        r = self.shape_rect(d)
        color, light_text = self._fill(d)
        path = QPainterPath()
        if d.shape == "circle":
            path.addEllipse(r)
        else:
            path.addRoundedRect(r, 3, 3)
        if color == "":
            p.setPen(QPen(QColor(MARK_LINE), 1))
            p.setBrush(QBrush(QColor(MARK_FILL)))
            p.drawPath(path)
        elif color is None:
            p.setPen(QPen(QColor(NO_RECORD), 1.2))
            p.setBrush(QBrush(QColor(NO_RECORD_FILL)))
            p.drawPath(path)
            p.setBrush(QBrush(QColor(NO_RECORD), Qt.BrushStyle.BDiagPattern))
            p.drawPath(path)
        else:
            p.setPen(QPen(QColor(color).darker(140), 1.2))
            p.setBrush(QBrush(QColor(color)))
            p.drawPath(path)
        if d.id == self.chosen:
            p.setPen(QPen(QColor(CHOSEN), 3))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
            dashed = QPen(QColor(CHOSEN), 1.2, Qt.PenStyle.DashLine)
            p.setPen(dashed)
            p.drawRoundedRect(r.adjusted(-5, -5, 5, 5), 5, 5)
        self._paint_label(p, d, r, light_text)

    def _label_lines(self, d: PartDef) -> list[str]:
        v = self.values.get(d.id)
        lines = [d.name]
        if d.records():
            said = v.state if v is not None and v.state else ""
            if d.moves and v is not None and v.pos is not None:
                said = "・".join(x for x in (said, pos_text(v.pos, d)) if x)
            if d.turns and v is not None and v.angle is not None:
                said = "・".join(x for x in (said, angle_text(v.angle)) if x)
            if v is not None and v.value is not None and d.value_name:
                said = "・".join(x for x in (said, f"{d.value_name} {v.value:g}{d.value_unit}") if x)
            lines.append(said or "記録なし")
        return lines

    def _paint_label(self, p: QPainter, d: PartDef, r: QRectF, light_text: bool) -> bool:
        """Inside the part: its name and state, else its name, else a short name (「ハッチ 3」 → 「3」), else nothing (its
        colour says the state; the table under the plan and the tip say the rest). Never outside: labels of parts side by
        side would run into each other. Returns whether all of it was written."""
        bold = QFont(self._small())
        bold.setBold(True)
        fm, fb = QFontMetrics(self._small()), QFontMetrics(bold)
        lines = self._label_lines(d)
        tries = [lines, lines[:1]]
        short = _short_name(d.name)
        if short and short != d.name:
            tries.append([short])
        for chosen in tries:
            widest = max([fb.horizontalAdvance(chosen[0])] + [fm.horizontalAdvance(x) for x in chosen[1:]])
            high = fb.height() + fm.height() * (len(chosen) - 1)
            if widest + 4 <= r.width() and high <= r.height() + 2:
                break
        else:
            return False
        p.setPen(QColor("#ffffff") if light_text else QColor(TEXT))
        y = r.center().y() - high / 2
        for i, text in enumerate(chosen):
            f = bold if i == 0 else self._small()
            p.setFont(f)
            h = QFontMetrics(f).height()
            p.drawText(QRectF(r.left(), y, r.width(), h), int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter), text)
            y += h
        return chosen is lines

    def _paint_turn(self, p: QPainter, d: PartDef) -> None:
        pivot = self.to_px(d.at[0], d.at[1])
        tip = self.tip_px(d)
        v = self.values.get(d.id)
        said = v is not None and v.angle is not None
        color = d.color_of(v.state) if v is not None and v.state else ("#334155" if said else NO_RECORD)
        width = max(4.0, min(10.0, self.scale()[0] * 6))
        if d.id == self.chosen:
            p.setPen(QPen(QColor(CHOSEN), width + 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawLine(pivot, tip)
        pen = QPen(QColor(color), width, Qt.PenStyle.SolidLine if said else Qt.PenStyle.DashLine, Qt.PenCapStyle.RoundCap)
        if not said:
            pen.setDashPattern([1.5, 1.2])
        p.setPen(pen)
        p.drawLine(pivot, tip)
        if said and self.plan is not None:
            # The front, dashed, and the arc from it to the arm.
            r = min(36.0, math.hypot(tip.x() - pivot.x(), tip.y() - pivot.y()) * 0.45)
            guide = QPen(QColor(MUTED), 1, Qt.PenStyle.DashLine)
            p.setPen(guide)
            p.drawLine(pivot, QPointF(pivot.x() + r + 10, pivot.y()))
            a = v.angle % 360
            span = a if a <= 180 else a - 360
            p.drawArc(QRectF(pivot.x() - r, pivot.y() - r, 2 * r, 2 * r), 0, int(-span * 16))
        p.setPen(QPen(QColor(color), 2.5))
        p.setBrush(QBrush(QColor("#ffffff")))
        p.drawEllipse(pivot, 6, 6)
        p.setPen(QPen(QColor("#ffffff"), 1.5))
        p.setBrush(QBrush(QColor(color)))
        p.drawEllipse(tip, 5.5 if self.interactive else 4, 5.5 if self.interactive else 4)
        # Its name and state beside the tip, away from the arm.
        bold = QFont(self._small())
        bold.setBold(True)
        p.setFont(bold)
        fm = QFontMetrics(bold)
        text = " ".join(self._label_lines(d))
        if fm.horizontalAdvance(text) > min(180.0, self.width() * 0.45):
            text = d.name  # its state in the table and the tip
        w, h = fm.horizontalAdvance(text) + 6, fm.height()
        dx, dy = tip.x() - pivot.x(), tip.y() - pivot.y()
        x = tip.x() + (8 if dx >= 0 else -8 - w)
        y = tip.y() + (4 if dy >= 0 else -4 - h)
        x = max(2.0, min(self.width() - w - 2, x))
        y = max(self._top(), min(self.height() - h - 2, y))
        p.setPen(QColor(TEXT if said or (v is not None and v.state) else MUTED))
        p.drawText(QRectF(x, y, w, h), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), text)

    def _paint_rail(self, p: QPainter, d: PartDef, stood: Collection[str] = ()) -> None:
        """A rail: two lines with a tick every 10% (a longer one at its ends and its middle), its named places marked."""
        points = [self.to_px(x, y) for x, y in d.rail()]
        gauge = max(2.0, min(4.0, d.body[1] * self.scale()[0] * 0.18))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for i in range(11):
            x, y, way = d.along(i * 10)
            c, a = self.to_px(x, y), math.radians(way + 90)
            half = gauge + (5 if i % 5 == 0 else 2)
            p.setPen(QPen(QColor(RAIL if i % 5 == 0 else RAIL_TICK), 1.6 if i % 10 == 0 else 1.1))
            p.drawLine(QPointF(c.x() - half * math.cos(a), c.y() - half * math.sin(a)),
                       QPointF(c.x() + half * math.cos(a), c.y() + half * math.sin(a)))
        p.setPen(QPen(QColor(RAIL), 1.4))
        for a, b in zip(points, points[1:]):
            length = math.hypot(b.x() - a.x(), b.y() - a.y())
            if length == 0:
                continue
            off = QPointF(-(b.y() - a.y()) / length * gauge, (b.x() - a.x()) / length * gauge)
            p.drawLine(a + off, b + off)
            p.drawLine(a - off, b - off)
        # The named places: a mark on the rail, the name beside it (one that would run into the one before left out: its tip).
        p.setFont(self._small())
        fm = QFontMetrics(self._small())
        taken: list[QRectF] = []
        for name, pos in d.places():
            x, y, way = d.along(pos)
            c, a = self.to_px(x, y), math.radians(way)
            p.setPen(QPen(QColor("#ffffff"), 1))
            p.setBrush(QBrush(QColor(PLACE)))
            p.drawPolygon(QPolygonF([QPointF(c.x(), c.y() - 5), QPointF(c.x() + 5, c.y()), QPointF(c.x(), c.y() + 5), QPointF(c.x() - 5, c.y())]))
            if name in stood:
                continue
            half = max(LEAST_BODY, d.body[1] * self.scale()[0]) / 2 + 3
            w, h = fm.horizontalAdvance(name) + 2, fm.height()
            r = QRectF(c.x() - w / 2, c.y() + half, w, h) if abs(math.cos(a)) >= 0.5 else QRectF(c.x() - half - w, c.y() - h / 2, w, h)
            r.moveLeft(max(2.0, min(self.width() - w - 2, r.left())))
            if any(r.intersects(t) for t in taken):
                continue
            taken.append(r)
            p.setPen(QColor(PLACE))
            p.drawText(r, int(Qt.AlignmentFlag.AlignCenter), name)

    def _paint_mover(self, p: QPainter, d: PartDef) -> None:
        """A moving part on its rail (see the module)."""
        v = self.values.get(d.id)
        pos = self.pos_of(d)
        color, light_text = self._fill(d)
        said = v is not None and v.says()
        if color is None and pos is not None:
            color, light_text = "#334155", True
        box = self.mover(d, pos)
        b = self.before.get(d.id)
        if b is not None and b.pos is not None and (pos is None or abs(b.pos - pos) >= 1):
            p.setPen(QPen(QColor(MARK_LINE), 1.3, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPolygon(self.mover(d, b.pos))
        pivot, tip = self.pivot_px(d), self.tip_px(d)
        if d.turns:
            turned = v is not None and v.angle is not None
            width = max(4.0, min(9.0, self.scale()[0] * 6))
            pen = QPen(QColor(color or NO_RECORD), width, Qt.PenStyle.SolidLine if turned else Qt.PenStyle.DashLine, Qt.PenCapStyle.RoundCap)
            if not turned:
                pen.setDashPattern([1.5, 1.2])
            if d.id == self.chosen:
                p.setPen(QPen(QColor(CHOSEN), width + 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(pivot, tip)
            p.setPen(pen)
            p.drawLine(pivot, tip)
            p.setPen(QPen(QColor("#ffffff"), 1.5))
            p.setBrush(QBrush(QColor(color or NO_RECORD)))
            p.drawEllipse(tip, 5.5 if self.interactive else 4, 5.5 if self.interactive else 4)
        if color:
            p.setPen(QPen(QColor(color).darker(140), 1.2))
            # Without a position its place is not known: its colour (the state) hatched.
            p.setBrush(QBrush(QColor(color)))
            p.drawPolygon(box)
            if pos is None:
                p.setBrush(QBrush(QColor(255, 255, 255, 130), Qt.BrushStyle.BDiagPattern))
                p.drawPolygon(box)
        else:
            p.setPen(QPen(QColor(NO_RECORD), 1.2))
            p.setBrush(QBrush(QColor(NO_RECORD_FILL)))
            p.drawPolygon(box)
            p.setBrush(QBrush(QColor(NO_RECORD), Qt.BrushStyle.BDiagPattern))
            p.drawPolygon(box)
        r = box.boundingRect()
        if d.id == self.chosen:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(CHOSEN), 3))
            p.drawPolygon(box)
            p.setPen(QPen(QColor(CHOSEN), 1.2, Qt.PenStyle.DashLine))
            p.drawRoundedRect(r.adjusted(-5, -5, 5, 5), 5, 5)
        # On a rail not level, the text would leave the turned box.
        level = abs(math.cos(math.radians(2 * d.along(pos)[2]))) > 0.97
        whole = self._paint_label(p, d, r if level else QRectF(r.center().x() - r.height() / 2, r.top(), r.height(), r.height()), light_text)
        if not said or pos is None or whole:
            return
        # Its position over it (beside it on a rail that goes up and down), away from its arm.
        bold = QFont(self._small())
        bold.setBold(True)
        fm = QFontMetrics(bold)
        text = d.place_at(pos) or pos_text(pos)
        w, h = fm.horizontalAdvance(text) + 4, fm.height()
        way = math.radians(d.along(pos)[2])
        gap = 6 if d.id == self.chosen else 2
        if abs(math.cos(way)) >= 0.5:
            over = not (d.turns and tip.y() < pivot.y() - 4)
            at = QRectF(r.center().x() - w / 2, r.top() - h - gap if over else r.bottom() + gap, w, h)
        else:
            right = not (d.turns and tip.x() > pivot.x() + 4)
            at = QRectF(r.right() + gap if right else r.left() - gap - w, r.center().y() - h / 2, w, h)
        at.moveLeft(max(2.0, min(self.width() - w - 2, at.left())))
        at.moveTop(max(0.0, min(self.height() - h, at.top())))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(255, 255, 255, 200)))
        p.drawRoundedRect(at, 2, 2)
        p.setFont(bold)
        p.setPen(QColor(TEXT))
        p.drawText(at, int(Qt.AlignmentFlag.AlignCenter), text)

    def _paint_changed(self, p: QPainter, d: PartDef) -> None:
        if d.moves:
            r = self.shape_rect(d)
            at = QPointF(r.right() + 2, r.bottom())
        elif d.turns:
            at = self.tip_px(d) + QPointF(10, -10)
        else:
            r = self.shape_rect(d)
            at = QPointF(r.right() - 2, r.top() + 2) if d.shape != "circle" else QPointF(r.center().x() + r.width() * 0.35,
                                                                                        r.center().y() - r.height() * 0.35)
        p.setPen(QPen(QColor("#ffffff"), 1.2))
        p.setBrush(QBrush(QColor(CHANGED)))
        p.drawEllipse(at, 7, 7)
        f = QFont(self._small())
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("#ffffff"))
        p.drawText(QRectF(at.x() - 7, at.y() - 7, 14, 14), int(Qt.AlignmentFlag.AlignCenter), "!")

    # ---- the record form's input ---------------------------------------------------------------------------------

    def _pos(self, event) -> QPointF:
        return event.position() if hasattr(event, "position") else QPointF(event.pos())

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt)
        if not self.interactive or event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        pos = self._pos(event)
        pid, where = self.part_at(pos)
        self._press = (pid, where, pos) if pid else None
        self._dragging = False
        part = self.plan.part(pid) if self.plan and pid else None
        if part is not None and where == "mover":
            now = self.pos_of(part)
            self._grip = part.nearest(*self.to_plan(pos)) - (part.stand if now is None else now)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt)
        pos = self._pos(event)
        if self.interactive and self._press is not None and self._press[1] in ("tip", "mover"):
            if not self._dragging and math.hypot(pos.x() - self._press[2].x(), pos.y() - self._press[2].y()) > 3:
                self._dragging = True
                if self._press[0] != self.chosen:
                    self.picked.emit(self._press[0])
            if self._dragging:
                part = self.plan.part(self._press[0]) if self.plan else None
                if part is not None and self._press[1] == "mover":
                    self.slid.emit(part.id, part.snapped(part.nearest(*self.to_plan(pos)) - self._grip))
                elif part is not None:
                    pivot = self.pivot_px(part)
                    a = math.degrees(math.atan2(pos.y() - pivot.y(), pos.x() - pivot.x())) % 360
                    self.turned.emit(part.id, float(round(a / SNAP) * SNAP % 360))
                return
        if self.plan is None:
            return
        pid, where = self.part_at(pos)
        if self.interactive:
            self.setCursor(Qt.CursorShape.SizeAllCursor if where in ("tip", "mover") else Qt.CursorShape.PointingHandCursor if pid
                           else Qt.CursorShape.ArrowCursor)
        tip = self.tip_text(pid, where)
        if tip:
            QToolTip.showText(event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos(), tip, self)
        else:
            QToolTip.hideText()

    def tip_text(self, pid: str, where: str) -> str:
        part = self.plan.part(pid) if self.plan and pid else None
        if part is None:
            return ""
        text = " ".join(self._label_lines(part))
        if not self.interactive:
            return text
        if where == "tip":
            return text + "\nドラッグで角度（{f}から時計回り）".format(f=self.front)
        if where == "mover":
            text += "\nドラッグで位置（0% {a}〜100% {b}）".format(**dict(zip("ab", end_names(part, self.front))))
        if part.states:
            return text + ("\n押すと次の状態" if pid == self.chosen else "\n押すと選択、もう一度押すと次の状態")
        return text

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt)
        if not self.interactive or self._press is None:
            return super().mouseReleaseEvent(event)
        pid = self._press[0]
        dragged = self._dragging
        self._press, self._dragging = None, False
        if dragged:
            return
        if pid == self.chosen:
            self.stepped.emit(pid)
        else:
            self.picked.emit(pid)

    #: The keys the plan takes (keyPressEvent) while it has the focus.
    KEYS = (Qt.Key.Key_Right, Qt.Key.Key_Down, Qt.Key.Key_Left, Qt.Key.Key_Up, Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter,
            Qt.Key.Key_Delete, Qt.Key.Key_Backspace, Qt.Key.Key_0, Qt.Key.Key_1, Qt.Key.Key_2, Qt.Key.Key_3, Qt.Key.Key_4,
            Qt.Key.Key_5, Qt.Key.Key_6, Qt.Key.Key_7, Qt.Key.Key_8, Qt.Key.Key_9)

    def event(self, event) -> bool:
        # Its keys are its own while it has the focus, before the dock's keys of the same (観測記録: 1–9 pick an
        # activity, Backspace takes back a 連続 record): a key that is a shortcut never reached keyPressEvent.
        if (event.type() == QEvent.Type.ShortcutOverride and self.interactive and self.plan is not None and self.parts()
                and event.key() in self.KEYS
                and event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier == Qt.KeyboardModifier.NoModifier):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt)
        if not self.interactive or self.plan is None:
            return super().keyPressEvent(event)
        parts = self.parts()
        if not parts:
            return super().keyPressEvent(event)
        key = event.key()
        ids = [p.id for p in parts]
        at = ids.index(self.chosen) if self.chosen in ids else -1
        if key in (Qt.Key.Key_Right, Qt.Key.Key_Down):
            self.picked.emit(ids[(at + 1) % len(ids)])
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            self.picked.emit(ids[(at - 1) % len(ids)])
        elif key in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter) and at >= 0:
            self.stepped.emit(self.chosen)
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace, Qt.Key.Key_0) and at >= 0:
            self.keyed.emit(self.chosen, "")
        elif Qt.Key.Key_1 <= key <= Qt.Key.Key_9 and at >= 0:
            states = parts[at].states
            n = key - Qt.Key.Key_1
            if n < len(states):
                self.keyed.emit(self.chosen, states[n])
        else:
            return super().keyPressEvent(event)
        event.accept()
