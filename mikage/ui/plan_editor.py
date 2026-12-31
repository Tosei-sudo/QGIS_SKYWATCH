"""
「平面図の編集」 (分類体系の編集 ▸ 可動部, 作り直し 2026-12-01; tsudo 「プラグインで描く」; core/obs/parts.py): a class's
plan drawn in the plugin, its front to the right.

- 輪郭: from a template (船・航空機・車両・建物（四角）・なし), or drawn (ペン・四角・丸・多角形: ui/plan_outline.py, 2026-12-24) anew,
  added to the outline there is (足す) or cut off it (削る); then its corners dragged; an edge double-clicked adds a corner,
  a corner right-clicked (or chosen and Delete) is taken off.
- 部品: drawn with 四角・丸・回る部品 (dragged: corner to corner, centre to edge, pivot to tip), then moved and sized by
  their handles; 複製 puts a copy beside one (ハッチ 1 → ハッチ 2), Delete takes it off.
- 移動部品 (2026-12-23): its rail drawn from one end to the other; the part dragged along it is where it is drawn, the
  rail's line dragged moves the rail, its corners are dragged, added with a double click and taken off as the outline's.
  Its ends' names, its length in metres, its named places (定位置: where the part stands now, named), an arm whose angle
  is recorded. A copy stands on the same rail, and what is changed of the rail is changed for all on it.
- Each part's name, its states (a 状態の組 chosen, or typed: 開閉, 起伏, 上げ下げ…, and those the classification uses),
  their colours, one number; a part without states, not turning and without a number is a 目印 (not recorded).
- 下絵: one of the class's reference photos kept locally, or a picture file, under the plan to trace (not saved); it stays where
  it was laid while the outline is drawn on it.
- 元に戻す・やり直し (Ctrl+Z, Ctrl+Y): every change of the outline and the parts, one by one.

The parts keep their ids (a record's values are joined by them): a name changed, a part moved, are the same part.

An individual's own plan (2026-12-23) is drawn from its class's (`base`): the parts not as the class has them now say so
(追加・変更, and those it does not have, drawn dashed: なし), and each can be made the class's again.
"""
from __future__ import annotations

import math
import re
from dataclasses import replace
from typing import Optional, Sequence

from qgis.PyQt.QtCore import QEvent, QPointF, QRectF, QSize, Qt
from qgis.PyQt.QtGui import QBrush, QColor, QFont, QFontMetrics, QIcon, QKeySequence, QPainter, QPen, QPixmap, QPolygonF, QTransform
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QFrame,
    QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QPushButton, QRadioButton, QScrollArea,
    QSizePolicy, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

try:  # Qt 6 moved QShortcut
    from qgis.PyQt.QtGui import QShortcut
except ImportError:
    from qgis.PyQt.QtWidgets import QShortcut

from ..qgis_io.closing import delete_later
from . import theme
from ..core.obs.api import (
    PART_SHAPES, PLAN_LIMIT, PLAN_TEMPLATES, PartDef, PartValue, Plan, PlanDiff, copied_part, end_names, new_part_id, parts_on_rail, plan_diff,
    plan_json, stops_of,
)
from ..core.util import read_number
from ..qgis_io.outline_io import ADD, APART, CUT, HOLE, NEW, NOTHING, OPEN, SAME, SPLIT, drawn_on
from .docks import plain_label, plain_tip
from .fit import fit_text
from .plan_outline import BOX, CIRCLE, OUTLINE_TOOLS, PEN, POLYGON, OutlineDrawing
from .plan_view import CHOSEN, OUTLINE, PlanView, _segment_distance

#: The handles' size (px) and how near a press takes one.
HANDLE = 7
GRAB = 9
#: A part of the class's plan an individual's does not have.
GONE = "#6b7280"
#: The smallest part drawn (plan units); a click makes one of the default size.
SMALLEST = 6.0
DEFAULT_SIZE = {"rect": (48.0, 30.0), "circle": (14.0,), "turn": (50.0,), "rail": (120.0,)}
#: The arm a moving part is given (plan units), and its angle on the plan.
DEFAULT_ARM = (45.0, 90.0)
#: How many plan units an arrow key moves a part (with Shift: 10).
NUDGE = 1.0
#: How many changes 元に戻す goes back.
MOST_STEPS = 200


def _split(text: str) -> list[str]:
    return list(dict.fromkeys(w.strip() for w in re.split(r"[,、，\n]", text) if w.strip()))


def _r(v: float) -> float:
    return float(round(v))


def _shifted(part: PartDef, dx: float, dy: float) -> PartDef:
    """A part moved on the plan (a moving one with its rail)."""
    if part.moves:
        return replace(part, at=tuple(v + (dy if i % 2 else dx) for i, v in enumerate(part.at)))
    return replace(part, at=(part.at[0] + dx, part.at[1] + dy, *part.at[2:]))


class PlanCanvas(PlanView):
    """The editor's plan: drawn on (see the module). Its dialog keeps the plan; the canvas changes it and says so."""

    def __init__(self, dialog: "PlanEditorDialog"):
        super().__init__(interactive=False)
        self.dialog = dialog
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.tool = "select"
        #: The plan's frame (kept while dragging, so that it does not jump).
        self.frame: tuple[float, float, float, float] = (0.0, 0.0, 300.0, 120.0)
        self.vertex = -1
        self._drag: Optional[dict] = None
        #: What is being drawn of the outline (ui/plan_outline.py).
        self.drawing = OutlineDrawing(self)
        self.underlay_pixmap: Optional[QPixmap] = None
        self.underlay_turn = 0
        #: Where the 下絵 lies (plan units: its middle and its longer side): where the outline was when it was chosen.
        self.underlay_at = (0.0, 0.0, 200.0)
        #: The 下絵 as last drawn (its turn, its size), so that a large photo is not made small at every move of the pen.
        self._underlay_drawn: Optional[tuple[int, QSize, QPixmap]] = None
        self.setMinimumWidth(480)
        # As high as the window has room for (a plan only shown is as high as it needs): more to draw on, and it does not move
        # under the pointer when the plan becomes higher.
        self.setMinimumHeight(320)
        self.setMaximumHeight(16777215)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def _fit_height(self) -> None:
        """The window's (see above)."""

    def dragging(self) -> bool:
        """Whether something is being dragged (a change not done yet)."""
        return self._drag is not None

    # ---- the frame and the shapes as drawn -------------------------------------------------------------------------

    def refit(self) -> None:
        """The frame around the plan, with room to draw beside it."""
        if self.plan is None:
            return
        boxes = [self.plan.bounds(), *(d.box() for d in self.dialog.diff.gone)]
        if self.underlay is not None:
            boxes.append(self.underlay_box())
        x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
        x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
        # 足す draws past the outline: more room round it.
        beside = self.drawing.active() and self.dialog.outline_mode() == ADD
        pad = max(20.0, (0.4 if beside else 0.12) * max(x1 - x0, y1 - y0))
        self.frame = (x0 - pad, y0 - pad, x1 + pad, y1 + pad)
        self.update()

    def _bounds(self):
        return self.frame

    def show_plan(self, plan: Plan, front: str, refit: bool = False) -> None:
        self.plan = plan
        self.front = front
        # Each part drawn in its first state (a turning part at rest), its name and what it records written on it.
        self.values = {p.id: PartValue(p.id, p.name, p.states[0] if p.states else "", p.rest if p.turns else None,
                                       pos=p.stand if p.moves else None)
                       for p in plan.parts if p.records()}
        if refit:
            self.refit()
        self.update()

    def _label_lines(self, d: PartDef) -> list[str]:
        if not d.records():
            return [d.name, "目印"]
        bits = ["・".join(d.states)] if d.states else []
        if d.moves:
            bits.append("位置")
        if d.turns:
            bits.append("角度")
        if d.value_name:
            bits.append(d.value_name)
        return [d.name, "／".join(bits)]

    def set_underlay(self, pixmap: Optional[QPixmap], turn: int = 0) -> None:
        """The 下絵 laid as long as the outline is now (None: taken off); it stays there while the outline is drawn on it."""
        self.underlay = self.underlay_pixmap = pixmap if pixmap is not None and not pixmap.isNull() else None
        self.underlay_turn = turn
        self._underlay_drawn = None
        x0, y0, x1, y1 = self.dialog.outline_box()
        self.underlay_at = ((x0 + x1) / 2, (y0 + y1) / 2, max(1.0, x1 - x0, y1 - y0))
        self.refit()

    def turn_underlay(self) -> None:
        self.underlay_turn = (self.underlay_turn + 90) % 360
        self.refit()

    def underlay_box(self) -> tuple[float, float, float, float]:
        """What the 下絵 covers (plan units)."""
        cx, cy, longer = self.underlay_at
        pw, ph = max(1, self.underlay_pixmap.width()), max(1, self.underlay_pixmap.height())
        if self.underlay_turn % 180:
            pw, ph = ph, pw
        w, h = longer * pw / max(pw, ph), longer * ph / max(pw, ph)
        return (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)

    def paint_underlay(self, p: QPainter) -> None:
        x0, y0, x1, y1 = self.underlay_box()
        box = QRectF(self.to_px(x0, y0), self.to_px(x1, y1))
        dpr = self.devicePixelRatioF()
        size = QSize(max(1, round(box.width() * dpr)), max(1, round(box.height() * dpr)))
        if self._underlay_drawn is None or self._underlay_drawn[:2] != (self.underlay_turn, size):
            pix = self.underlay_pixmap
            if self.underlay_turn:
                pix = pix.transformed(QTransform().rotate(self.underlay_turn))
            self._underlay_drawn = (self.underlay_turn, size, pix.scaled(
                size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation))
        pix = self._underlay_drawn[2]
        p.setOpacity(0.45)
        p.drawPixmap(box, pix, QRectF(pix.rect()))
        p.setOpacity(1.0)

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.fillRect(self.rect(), QColor("#ffffff"))
        if self.plan is None:
            p.end()
            return
        self.paint_plan(p)
        # The outline's corners.
        for i, (x, y) in enumerate(self.plan.outline):
            at = self.to_px(x, y)
            p.setPen(QPen(QColor(OUTLINE), 1.2))
            p.setBrush(QBrush(QColor(CHOSEN if i == self.vertex else "#ffffff")))
            p.drawRect(QRectF(at.x() - 4, at.y() - 4, 8, 8))
        # The chosen part's handles.
        self._paint_base(p)
        for _kind, at in self._handles():
            p.setPen(QPen(QColor(CHOSEN), 1.2))
            p.setBrush(QBrush(QColor("#ffffff")))
            p.drawRect(QRectF(at.x() - HANDLE / 2, at.y() - HANDLE / 2, HANDLE, HANDLE))
        # A part being drawn.
        d = self._drag
        if d is not None and d["kind"] == "new":
            p.setPen(QPen(QColor(CHOSEN), 1.5, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            a, b = self.to_px(*d["start"]), self.to_px(*d["now"])
            if self.tool == "rect":
                p.drawRect(QRectF(a, b).normalized())
            elif self.tool == "circle":
                r = math.hypot(b.x() - a.x(), b.y() - a.y())
                p.drawEllipse(a, r, r)
            else:
                p.drawLine(a, b)
                p.drawEllipse(a, 5, 5)
        self.drawing.paint(p)
        p.end()

    def _paint_base(self, p: QPainter) -> None:
        """An individual's plan beside its class's: the parts it does not have (and the chosen one's place there) dashed, and
        what each is (追加・変更・なし) over it."""
        diff = self.dialog.diff
        if not diff:
            return
        was = self.dialog.base_part(self.chosen)
        for d in [*diff.gone, *([was] if was is not None and any(x.id == was.id for x, _ in diff.changed) else [])]:
            chosen = d.id == self.chosen and d in diff.gone
            p.setPen(QPen(QColor(CHOSEN if chosen else GONE), 1.6 if chosen else 1.2, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            if d.moves:
                # Its rail too, where the plan has none there now.
                if all(x.at != d.at for x in self.plan.parts):
                    p.drawPolyline(QPolygonF([self.to_px(x, y) for x, y in d.rail()]))
                p.drawPolygon(self.mover(d, None))
            if d.turns:
                p.drawLine(*self._arm(d))
            elif d.shape == "circle":
                p.drawEllipse(self.shape_rect(d))
            elif not d.moves:
                p.drawRoundedRect(self.shape_rect(d), 3, 3)
        for d, word in [*((d, "added") for d in diff.added), *((d, "changed") for d, _ in diff.changed), *((d, "gone") for d in diff.gone)]:
            self._paint_mark(p, d, word)

    def _arm(self, d: PartDef) -> tuple[QPointF, QPointF]:
        """A turning part's arm (a moving one's) as the plan has it: from what it turns round to its tip."""
        return self.to_px(*d.center()), self.to_px(*d.tip(d.rest))

    def _paint_mark(self, p: QPainter, d: PartDef, word: str) -> None:
        """「追加」「変更」「なし」 over the middle of a part's upper side (over a turning one's pivot; under a moving one, its position
        being written over it): clear of the handles."""
        text, color = self.dialog.marks[word]
        font = QFont(self._small())
        p.setFont(font)
        fm = QFontMetrics(font)
        w, h = fm.horizontalAdvance(text) + 8, fm.height()
        if d.moves:
            r = self.mover(d, None).boundingRect()
            x, y = r.center().x(), min(self.height() - h - 1.0, r.bottom() - 4)
        elif d.turns:
            pivot = self.to_px(*d.center())
            x, y = pivot.x(), pivot.y() - h - 8
        else:
            r = self.shape_rect(d)
            x, y = r.center().x(), r.top() - h + 4
        box = QRectF(max(1.0, min(self.width() - w - 1.0, x - w / 2)), max(1.0, y), w, h)
        p.setPen(QPen(QColor("#ffffff"), 1))
        p.setBrush(QBrush(QColor(color)))
        p.drawRoundedRect(box, h / 2, h / 2)
        p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text)

    def _gone_at(self, pos: QPointF) -> str:
        """The class's part the individual does not have under a point (its id), '' none."""
        for d in reversed(self.dialog.diff.gone):
            if d.turns and _segment_distance(pos, *self._arm(d)) <= GRAB:
                return d.id
            if self.mover(d, None).containsPoint(pos, Qt.FillRule.OddEvenFill) if d.moves else (
                    not d.turns and self.shape_rect(d).contains(pos)):
                return d.id
        return ""

    def _handles(self) -> list[tuple[str, QPointF]]:
        part = self.plan.part(self.chosen) if self.plan else None
        if part is None or not part.placed():
            return []
        if part.shape == "rect":
            r = self.shape_rect(part)
            return [("tl", r.topLeft()), ("tr", r.topRight()), ("bl", r.bottomLeft()), ("br", r.bottomRight())]
        if part.shape == "circle":
            c = self.to_px(part.at[0], part.at[1])
            k = self.scale()[0]
            return [("radius", QPointF(c.x() + part.at[2] * k, c.y()))]
        if part.shape == "rail":
            box = self.mover(part, part.stand)
            return ([("tip", self.to_px(*part.tip(part.rest)))] if part.turns else []) + [
                (f"rail{i}", self.to_px(x, y)) for i, (x, y) in enumerate(part.rail())] + [("body", QPointF(box[2]))]
        return [("tip", self.to_px(*part.tip(part.rest)))]

    # ---- the mouse ---------------------------------------------------------------------------------------------------

    def _plan_at(self, pos: QPointF) -> tuple[float, float]:
        x, y = self.to_plan(pos)
        return (_r(x), _r(y))

    def _near(self, pos: QPointF, at: QPointF) -> bool:
        return abs(pos.x() - at.x()) <= GRAB and abs(pos.y() - at.y()) <= GRAB

    def _vertex_at(self, pos: QPointF) -> int:
        for i, (x, y) in enumerate(self.plan.outline if self.plan else ()):
            if self._near(pos, self.to_px(x, y)):
                return i
        return -1

    def _edge_at(self, pos: QPointF) -> int:
        """The outline's edge near a point (its first corner's index), -1 none."""
        pts = list(self.plan.outline if self.plan else ())
        for i in range(len(pts)):
            a, b = self.to_px(*pts[i]), self.to_px(*pts[(i + 1) % len(pts)])
            if _segment_distance(pos, a, b) <= 6:
                return i
        return -1

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt)
        if self.plan is None:
            return
        pos = self._pos(event)
        self.setFocus()
        if event.button() == Qt.MouseButton.RightButton:
            if self.drawing.points:
                self.drawing.close()
            else:
                self._context(pos, event)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self.drawing.active():
            self.drawing.press(pos)
            return
        at = self._plan_at(pos)
        if self.tool != "select":
            self._drag = {"kind": "new", "start": at, "now": at}
            return
        for kind, h in self._handles():
            if self._near(pos, h):
                self._drag = {"kind": kind, "part": self.plan.part(self.chosen), "start": at}
                return
        i = self._vertex_at(pos)
        if i >= 0:
            self.vertex = i
            self.dialog.choose("")
            self._drag = {"kind": "vertex", "index": i, "start": at, "was": self.plan.outline[i]}
            self.update()
            return
        pid, where = self.part_at(pos, everything=True)
        if pid:
            self.vertex = -1
            self.dialog.choose(pid)
            part = self.plan.part(pid)
            # A moving part goes along its rail; its rail pressed is moved with all on it.
            along = part.moves and where != "rail"
            self._drag = {"kind": "stand" if along else "move", "part": part, "start": at,
                          "grip": part.nearest(*self.to_plan(pos)) - part.stand if along else 0.0}
            return
        self.vertex = -1
        self.dialog.choose(self._gone_at(pos))
        self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt)
        pos = self._pos(event)
        if self.drawing.active():
            self.setCursor(Qt.CursorShape.CrossCursor)
            self.drawing.move(pos)
            return
        d = self._drag
        if d is None or self.plan is None:
            if self.plan is not None and self.tool == "select":
                handle = any(self._near(pos, h) for _k, h in self._handles()) or self._vertex_at(pos) >= 0
                self.setCursor(Qt.CursorShape.SizeAllCursor if handle else Qt.CursorShape.PointingHandCursor
                               if self.part_at(pos, everything=True)[0] else Qt.CursorShape.ArrowCursor)
            else:
                self.setCursor(Qt.CursorShape.CrossCursor)
            return
        at = self._plan_at(pos)
        if d["kind"] == "new":
            d["now"] = at
            self.update()
            return
        dx, dy = at[0] - d["start"][0], at[1] - d["start"][1]
        if d["kind"] == "vertex":
            x, y = d["was"]
            self.dialog.move_vertex(d["index"], (x + dx, y + dy))
            return
        part: PartDef = d["part"]
        if d["kind"] == "move":
            self.dialog.put_part(_shifted(part, dx, dy))
        elif d["kind"] == "stand":
            self.dialog.put_part(replace(part, stand=part.snapped(part.nearest(*self.to_plan(pos)) - d["grip"])))
        elif d["kind"].startswith("rail"):
            i = 2 * int(d["kind"][4:])
            moved = replace(part, at=(*part.at[:i], *at, *part.at[i + 2:]))
            if moved.placed():
                self.dialog.put_part(moved)
        elif d["kind"] == "body":
            # Half its size each way from its middle, along the rail and across it.
            x, y, way = part.along(part.stand)
            a = math.radians(way)
            u, v = at[0] - x, at[1] - y
            self.dialog.put_part(replace(part, body=(max(4.0, _r(2 * abs(u * math.cos(a) + v * math.sin(a)))),
                                                     max(4.0, _r(2 * abs(v * math.cos(a) - u * math.sin(a)))))))
        elif d["kind"] in ("tl", "tr", "bl", "br"):
            x, y, w, h = part.at
            left, top, right, bottom = x, y, x + w, y + h
            if "l" in d["kind"]:
                left += dx
            else:
                right += dx
            if "t" in d["kind"]:
                top += dy
            else:
                bottom += dy
            left, right = min(left, right - 2), max(right, left + 2)
            top, bottom = min(top, bottom - 2), max(bottom, top + 2)
            self.dialog.put_part(replace(part, at=(left, top, right - left, bottom - top)))
        elif d["kind"] == "radius":
            cx, cy, _r0 = part.at
            self.dialog.put_part(replace(part, at=(cx, cy, max(2.0, _r(math.hypot(at[0] - cx, at[1] - cy))))))
        elif d["kind"] == "tip":
            px, py = part.center()
            length = max(4.0, _r(math.hypot(at[0] - px, at[1] - py)))
            rest = round(math.degrees(math.atan2(at[1] - py, at[0] - px)) / 5) * 5 % 360
            self.dialog.put_part(replace(part, arm=length, rest=float(rest)) if part.moves
                                 else replace(part, at=(px, py, length), rest=float(rest)))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt)
        if self.drawing.active():
            if event.button() == Qt.MouseButton.LeftButton:
                self.drawing.release(self._pos(event))
            return
        d, self._drag = self._drag, None
        if d is None or self.plan is None:
            return
        if d["kind"] == "new":
            self.dialog.add_drawn(self.tool, d["start"], d["now"])
            self.dialog.set_tool("select")
        self.dialog.remember()
        self.refit()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 (Qt)
        if self.plan is not None and self.tool == POLYGON and event.button() == Qt.MouseButton.LeftButton:
            self.drawing.close()
            return
        if self.plan is None or self.tool != "select":
            return
        pos = self._pos(event)
        i = self._edge_at(pos)
        if i >= 0 and self._vertex_at(pos) < 0:
            self.dialog.insert_vertex(i + 1, self._plan_at(pos))
            self.vertex = i + 1
            return
        pid, where = self.part_at(pos, everything=True)
        if where == "rail":
            self._drag = None
            self.dialog.choose(pid)
            self.dialog.insert_rail_corner(self._plan_at(pos))

    def _context(self, pos: QPointF, event) -> None:
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        i = self._vertex_at(pos)
        pid, _where = self.part_at(pos, everything=True)
        corner = next((int(k[4:]) for k, h in self._handles() if k.startswith("rail") and self._near(pos, h)), -1)
        chosen = self.plan.part(self.chosen) if self.plan else None
        if corner >= 0 and chosen is not None and len(chosen.rail()) > 2:
            menu.addAction(self.tr("レールのこの角を削除"), lambda: self.dialog.remove_rail_corner(corner))
        elif i >= 0:
            menu.addAction(self.tr("この角を削除"), lambda: self.dialog.remove_vertex(i))
        elif pid or self._gone_at(pos):
            self.dialog.choose(pid or self._gone_at(pos))
            if pid:
                menu.addAction(self.tr("複製して並べる"), self.dialog.copy_part)
                if self.dialog.shares_rail():
                    menu.addAction(self.tr("別のレールに分ける"), self.dialog.split_rail)
                menu.addAction(self.dialog.remove_button.text(), self.dialog.remove_part)
            if self.dialog.restorable():
                menu.addAction(self.tr("分類と同じに戻す"), self.dialog.restore_part)
        else:
            return
        menu.exec(event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos())

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt)
        key = event.key()
        if self.drawing.key(key):
            return
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            if self.vertex >= 0:
                self.dialog.remove_vertex(self.vertex)
            elif self.chosen:
                self.dialog.remove_part()
            return
        moves = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0), Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}
        if key in moves and self.chosen and self.plan is not None:
            step = 10 * NUDGE if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else NUDGE
            part = self.plan.part(self.chosen)
            dx, dy = moves[key]
            if part is not None and part.placed():
                self.dialog.put_part(_shifted(part, dx * step, dy * step))
            return
        if key == Qt.Key.Key_Escape and self.tool != "select":
            self.dialog.set_tool("select")
            return
        super().keyPressEvent(event)


class PlanEditorDialog(QDialog):
    """A class's (or an individual's: `base` its class's, said by `base_name`) plan drawn (see the module): `result_plan()`
    once accepted."""

    def __init__(self, plan: Optional[Plan], class_name: str, front: str, template: str, state_sets: Sequence[tuple[str, tuple]],
                 photos: Sequence[tuple[str, QPixmap]] = (), parent: Optional[QWidget] = None, base: Optional[Plan] = None,
                 base_name: str = ""):
        super().__init__(parent)
        fit_text(self)
        self.setWindowTitle(self.tr("平面図の編集（{c}）").format(c=class_name))
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.resize(1100, 720)
        self.front = front
        self.state_sets = list(state_sets)
        self.photos = list(photos)
        start = plan if plan is not None else Plan(PLAN_TEMPLATES.get(template, PLAN_TEMPLATES["building"])[1], ())
        self.outline: list[tuple[float, float]] = list(start.outline)
        self.parts: list[PartDef] = list(start.laid_out().parts)
        self.chosen = ""
        self.base = base.laid_out() if base is not None else None
        #: How the plan drawn differs from `base` now (nothing without one).
        self.diff = PlanDiff()
        #: The outline and the parts after each change, and which of them is shown (元に戻す・やり直し).
        self.steps: list[tuple[tuple, tuple]] = []
        self.step = -1
        self.marks = {"added": (self.tr("追加"), "#1a7f37"), "changed": (self.tr("変更"), "#9a6700"), "gone": (self.tr("なし"), GONE)}
        layout = QVBoxLayout(self)

        layout.addLayout(self._tool_rows())
        # An individual's: how it differs from its class's, and the outline made the class's again.
        self.base_box = QWidget()
        row = QHBoxLayout(self.base_box)
        row.setContentsMargins(0, 0, 0, 0)
        self.base_label = plain_label(QLabel())
        self.base_label.setWordWrap(True)
        self.base_label.setToolTip(plain_tip(self.tr("この個体の平面図は写し（分類の平面図を後から編集しても変わらない）。違いは、分類の現在の平面図との比較")))
        row.addWidget(self.base_label, 1)
        self.outline_button = QPushButton(self.tr("輪郭を分類と同じに戻す"))
        self.outline_button.clicked.connect(lambda _on=False: self.restore_outline())
        row.addWidget(self.outline_button)
        self.base_name = base_name
        self.base_box.setVisible(self.base is not None)
        layout.addWidget(self.base_box)

        body = QHBoxLayout()
        self.canvas = PlanCanvas(self)
        body.addWidget(self.canvas, 1)
        side = QVBoxLayout()
        side.addWidget(QLabel(self.tr("部品")))
        self.part_list = QListWidget()
        self.part_list.currentRowChanged.connect(self._list_chosen)
        self.part_list.setMinimumHeight(4 * self.fontMetrics().height() + 24)
        self.part_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.part_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side.addWidget(self.part_list, 1)
        row = QHBoxLayout()
        self.copy_button = QPushButton(self.tr("複製して並べる"))
        self.copy_button.setToolTip(self.tr("同じ状態の部品を横に作成（ハッチ 1 → ハッチ 2）"))
        self.copy_button.clicked.connect(self.copy_part)
        self.remove_button = QPushButton(self.tr("削除"))
        self.remove_button.clicked.connect(self.remove_part)
        row.addWidget(self.copy_button)
        row.addWidget(self.remove_button)
        side.addLayout(row)
        self.restore_button = QPushButton(self.tr("分類と同じに戻す"))
        self.restore_button.setToolTip(self.tr("選択した部品を、分類の平面図のとおりに戻す"))
        self.restore_button.clicked.connect(lambda _on=False: self.restore_part())
        self.restore_button.setVisible(self.base is not None)
        side.addWidget(self.restore_button)
        self.form_box = QWidget()
        form = QFormLayout(self.form_box)
        self.name_input = QLineEdit()
        self.name_input.editingFinished.connect(self._name_typed)
        form.addRow(self.tr("名前"), self.name_input)
        self.shape_label = QLabel()
        form.addRow(self.tr("形"), self.shape_label)
        self._rail_form(form)
        self.set_select = QComboBox()
        self.set_select.setToolTip(self.tr("よく使う状態の組（一度作成した組もここに表示）"))
        self.set_select.activated.connect(self._set_chosen)
        form.addRow(self.tr("状態の組"), self.set_select)
        self.states_input = QLineEdit()
        self.states_input.setPlaceholderText(self.tr("開、閉、半開"))
        self.states_input.setToolTip(self.tr("状態の選択肢（読点区切り）。空欄なら状態は記録しない"))
        self.states_input.editingFinished.connect(self._states_typed)
        form.addRow(self.tr("状態"), self.states_input)
        self.colors_box = QWidget()
        # Three a row (a grid, so the form row grows with them).
        self.colors_layout = QGridLayout(self.colors_box)
        self.colors_layout.setContentsMargins(0, 0, 0, 0)
        self.colors_layout.setSpacing(4)
        form.addRow(self.tr("色"), self.colors_box)
        number = QHBoxLayout()
        self.value_input = QLineEdit()
        self.value_input.setPlaceholderText(self.tr("仰角"))
        self.value_input.setToolTip(self.tr("数値を 1 つ記録するときの名前（空欄なら記録しない）"))
        self.value_input.editingFinished.connect(self._value_typed)
        self.unit_input = QLineEdit()
        self.unit_input.setPlaceholderText("°")
        self.unit_input.setMaximumWidth(self.fontMetrics().horizontalAdvance("0") * 6)
        self.unit_input.editingFinished.connect(self._value_typed)
        number.addWidget(self.value_input, 1)
        number.addWidget(QLabel(self.tr("単位")))
        number.addWidget(self.unit_input)
        form.addRow(self.tr("数値"), number)
        self.part_note = plain_label(QLabel())
        self.part_note.setWordWrap(True)
        theme.tint(self.part_note, "color: #57606a;")
        form.addRow(self.part_note)
        # A moving part has more rows than a small screen holds: the form scrolls.
        self.form_scroll = QScrollArea()
        self.form_scroll.setWidgetResizable(True)
        self.form_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.form_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.form_scroll.setWidget(self.form_box)
        side.addWidget(self.form_scroll, 4)
        holder = QWidget()
        holder.setLayout(side)
        holder.setFixedWidth(370)
        body.addWidget(holder)
        layout.addLayout(body, 1)

        self.hint = plain_label(QLabel())
        self.hint.setWordWrap(True)
        self.hint.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        # As high for each tool's words as for the longest: the canvas stays where it is.
        self.hint.setMinimumHeight(2 * self.fontMetrics().lineSpacing() + 4)
        theme.tint(self.hint, "color: #57606a;")
        layout.addWidget(self.hint)
        self.problem = plain_label(QLabel())
        theme.tint(self.problem, "color: #b91c1c;")
        self.problem.setWordWrap(True)
        layout.addWidget(self.problem)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for keys, slot in (("Ctrl+Z", self.undo), ("Ctrl+Y", self.redo), ("Ctrl+Shift+Z", self.redo)):
            QShortcut(QKeySequence(keys), self, slot)
        for edit in self.form_box.findChildren(QLineEdit):
            edit.installEventFilter(self)
        self.mode_buttons[NEW].setChecked(True)
        self.set_tool("select")
        self._render(refit=True)
        self.choose(next((p.id for p in self.parts if p.records()), self.parts[0].id if self.parts else ""))

    def _tool_rows(self) -> QGridLayout:
        """選択, and beside it a row for the outline's tools and one for the parts'."""
        rows = QGridLayout()
        rows.setHorizontalSpacing(12)
        rows.setVerticalSpacing(6)
        rows.setColumnStretch(2, 1)
        self.tools = QButtonGroup(self)
        self.tool_buttons: dict[str, QToolButton] = {}

        def tool(key: str, text: str, tip: str) -> QToolButton:
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setCheckable(True)
            self.tools.addButton(b)
            b.clicked.connect(lambda _on=False: self.set_tool(key))
            self.tool_buttons[key] = b
            return b

        def head(text: str) -> QLabel:
            label = QLabel(text)
            font = QFont(label.font())
            font.setBold(True)
            label.setFont(font)
            return label

        select = tool("select", self.tr("選択"), self.tr("部品・輪郭の角を選択して移動（角のつまみで大きさを変更）"))
        select.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding)
        select.setMinimumWidth(self.fontMetrics().horizontalAdvance(select.text()) + 24)
        rows.addWidget(select, 0, 0, 2, 1)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.template_select = QComboBox()
        self.template_select.setToolTip(self.tr("輪郭をひな形に置き換え（部品はそのまま）"))
        self.template_select.addItem(self.tr("ひな形…"), None)
        for key, (label, _pts) in PLAN_TEMPLATES.items():
            self.template_select.addItem(label, key)
        self.template_select.activated.connect(self._use_template)
        bar.addWidget(self.template_select)
        bar.addSpacing(8)
        for key, text, tip in ((PEN, self.tr("✎ ペン"), self.tr("一筆で囲んで輪郭を描く。離すと閉じて、角に整う")),
                               (BOX, self.tr("□ 四角"), self.tr("角から反対の角へドラッグで輪郭を描く")),
                               (CIRCLE, self.tr("○ 丸"), self.tr("中心から外へドラッグで輪郭を描く（円形のタンクなど）")),
                               (POLYGON, self.tr("⬠ 多角形"), self.tr("クリックで頂点、ダブルクリックか右クリックで確定、Esc でやり直し"))):
            bar.addWidget(tool(key, text, tip))
        bar.addSpacing(8)
        self.modes = QButtonGroup(self)
        self.mode_buttons: dict[str, QRadioButton] = {}
        for key, text, tip in ((NEW, self.tr("描き直す"), self.tr("描いた形を新しい輪郭に設定（部品はそのまま）")),
                               (ADD, self.tr("追加"), self.tr("描いた形を現在の輪郭に追加して 1 つに結合（L 字の建物など）。重ねて描く")),
                               (CUT, self.tr("切り取り"), self.tr("現在の輪郭から、描いた形の分を切り取り（切り欠き）"))):
            r = QRadioButton(text)
            r.setToolTip(tip)
            self.modes.addButton(r)
            self.mode_buttons[key] = r
            r.toggled.connect(lambda on: self._mode_chosen() if on else None)
            bar.addWidget(r)
        bar.addStretch(1)
        self.undo_button, self.redo_button = QToolButton(), QToolButton()
        for b, text, tip, slot in ((self.undo_button, self.tr("↶ 元に戻す"), self.tr("輪郭と部品の変更を 1 つ戻す（Ctrl+Z）"), self.undo),
                                   (self.redo_button, self.tr("↷ やり直し"), self.tr("戻した変更をやり直し（Ctrl+Y）"), self.redo)):
            b.setText(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _on=False, slot=slot: slot())
            bar.addWidget(b)
        rows.addWidget(head(self.tr("輪郭")), 0, 1)
        rows.addLayout(bar, 0, 2)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        for key, text, tip in (("rect", self.tr("□ 四角"), self.tr("ドラッグで四角い部品（ドア・ハッチ・ランプ）を描く")),
                               ("circle", self.tr("○ 丸"), self.tr("中心から外へドラッグで丸い部品（砲塔の台座など）を描く")),
                               ("turn", self.tr("／ 回転部品"), self.tr("回転の中心から先端へドラッグで回転部品（ブーム・砲身・アンテナ）を描く")),
                               ("rail", self.tr("⇔ 移動部品"), self.tr("レールの端から端へドラッグで、レールの上を動く移動部品（門型クレーン・移動屋根・スライド扉）を描く"))):
            bar.addWidget(tool(key, text, tip))
        bar.addSpacing(16)
        bar.addWidget(QLabel(self.tr("下絵")))
        self.photo_select = QComboBox()
        self.photo_select.setToolTip(self.tr("なぞるための写真（保存はされない）。選択時の輪郭の大きさに合わせて配置"))
        self.photo_select.addItem(self.tr("なし"), None)
        for i, (title, _pix) in enumerate(self.photos):
            self.photo_select.addItem(title, i)
        self.photo_select.addItem(self.tr("ファイルから…"), "file")
        self.photo_select.currentIndexChanged.connect(self._photo_chosen)
        bar.addWidget(self.photo_select)
        turn = QToolButton()
        turn.setText(self.tr("↻ 回転"))
        turn.setToolTip(self.tr("下絵を 90° 回転"))
        turn.clicked.connect(self._turn_photo)
        bar.addWidget(turn)
        bar.addStretch(1)
        rows.addWidget(head(self.tr("部品")), 1, 1)
        rows.addLayout(bar, 1, 2)
        return rows

    def _mode_chosen(self) -> None:
        """描き直す・足す・削る: said under the canvas, and its room (what is being drawn stays)."""
        self._show_hint()
        self.canvas.refit()

    def _show_hint(self) -> None:
        """How the tool chosen is used."""
        tool = self.canvas.tool
        words = {
            "select": self.tr("部品はドラッグで移動、角のつまみで大きさを変更（回転部品は先端で長さと向きを変更）。移動部品はレールの上を動き、レールの線をドラッグするとレールごと動く。"
                              "輪郭・レールの角はドラッグ、線のダブルクリックで角を追加、右クリックで削除。←↑→↓ で少しずつ移動"),
            PEN: self.tr("輪郭を一筆で囲む。離すと始点とつながって閉じ、角に整う（角は後から 1 つずつ修正可能）"),
            BOX: self.tr("輪郭の四角を、角から反対の角へドラッグで描く"),
            CIRCLE: self.tr("輪郭の丸を、中心から外へドラッグで描く"),
            POLYGON: self.tr("輪郭の頂点をクリック。ダブルクリック・右クリック・Enter・始点のクリックで確定、Backspace で 1 つ戻り、Esc でやり直し"),
        }
        how = {NEW: self.tr("現在の輪郭と置き換え"), ADD: self.tr("現在の輪郭に重ねて描くと 1 つに結合"), CUT: self.tr("現在の輪郭から、描いた分を切り取り")}
        text = words.get(tool, self.tr("平面図の上をドラッグで部品を描く（クリックのみなら既定の大きさ）。Esc で選択に戻る"))
        self.hint.setText(f"{text}。{how[self.outline_mode()]}" if tool in OUTLINE_TOOLS else text)

    def _rail_form(self, form: QFormLayout) -> None:
        """A moving part's own rows: its rail's ends, length and named places, its arm (hidden for the other shapes)."""
        self.end_inputs = (QLineEdit(), QLineEdit())
        ends = QHBoxLayout()
        for edit, percent in zip(self.end_inputs, ("0%", "100%")):
            edit.setToolTip(self.tr("レールの {p} の端の名前（陸側・海側、閉・開など。空欄なら船首側・船尾側のような向き）").format(p=percent))
            edit.editingFinished.connect(self._rail_typed)
            ends.addWidget(QLabel(percent))
            ends.addWidget(edit, 1)
        self.length_input = QLineEdit()
        self.length_input.setMaximumWidth(self.fontMetrics().horizontalAdvance("0") * 9)
        self.length_input.setToolTip(self.tr("レールの実際の長さ（m）。入力すると位置を m でも表示・入力可能。空欄なら % のみ"))
        self.length_input.editingFinished.connect(self._rail_typed)
        length = QHBoxLayout()
        length.addWidget(self.length_input)
        length.addWidget(QLabel(self.tr("m（空欄なら % のみ）")), 1)
        self.stop_table = QTableWidget(0, 2)
        self.stop_table.setHorizontalHeaderLabels([self.tr("名前"), "%"])
        self.stop_table.verticalHeader().setVisible(False)
        self.stop_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.stop_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.stop_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.stop_table.setColumnWidth(1, self.fontMetrics().horizontalAdvance("0") * 7)
        self.stop_table.setToolTip(self.tr("名前を付けた位置（格納位置など）。記録のフォームにボタンで表示。ダブルクリックで名前と位置を編集"))
        self.stop_table.cellChanged.connect(lambda _r, _c: self._stops_typed())
        self.add_stop_button = QPushButton(self.tr("＋ 現在の位置"))
        self.add_stop_button.setToolTip(self.tr("平面図で部品のある位置を定位置に追加"))
        self.add_stop_button.clicked.connect(lambda _on=False: self.add_stop())
        self.remove_stop_button = QPushButton(self.tr("削除"))
        self.remove_stop_button.clicked.connect(lambda _on=False: self.remove_stop())
        stops = QVBoxLayout()
        stops.setSpacing(2)
        stops.addWidget(self.stop_table)
        row = QHBoxLayout()
        row.addWidget(self.add_stop_button)
        row.addWidget(self.remove_stop_button)
        stops.addLayout(row)
        self.arm_check = QCheckBox(self.tr("腕の向き（角度）も記録"))
        self.arm_check.setToolTip(self.tr("レールの上で回る腕（クレーンのブームなど）。平面図で先端をドラッグして長さと向き"))
        self.arm_check.toggled.connect(self._arm_toggled)
        self._rail_rows: list[tuple[QLabel, QWidget]] = []
        for text, content in ((self.tr("端の名前"), ends), (self.tr("全長"), length), (self.tr("定位置"), stops), (self.tr("腕"), self.arm_check)):
            box = content
            if not isinstance(content, QWidget):
                box = QWidget()
                content.setContentsMargins(0, 0, 0, 0)
                box.setLayout(content)
            label = QLabel(text)
            form.addRow(label, box)
            self._rail_rows.append((label, box))

    # ---- the plan --------------------------------------------------------------------------------------------------

    def result_plan(self) -> Optional[Plan]:
        """The plan drawn; None when it has neither an outline nor a part."""
        if len(self.outline) < 3 and not self.parts:
            return None
        return Plan(tuple((_r(x), _r(y)) for x, y in self.outline) if len(self.outline) >= 3 else (), tuple(self.parts))

    def outline_box(self) -> tuple[float, float, float, float]:
        return Plan(tuple(self.outline), ()).outline_box()

    def _plan(self) -> Plan:
        return Plan(tuple(self.outline) if len(self.outline) >= 3 else (), tuple(self.parts))

    def _render(self, refit: bool = False) -> None:
        if self.base is not None:
            self.diff = plan_diff(self._plan(), self.base)
            self.base_label.setText(self.tr("分類「{c}」の平面図との違い: {d}").format(c=self.base_name, d=self.diff.text() or self.tr("なし")))
            self.outline_button.setVisible(self.diff.outline)
        self.canvas.show_plan(self._plan(), self.front, refit=refit)
        self.canvas.set_chosen(self.chosen)
        self._render_list()
        self._check()
        if not self.canvas.dragging():
            self.remember()

    def _render_list(self) -> None:
        self.part_list.blockSignals(True)
        self.part_list.clear()
        said = {**{p.id: self.marks["added"] for p in self.diff.added}, **{p.id: self.marks["changed"] for p, _ in self.diff.changed}}
        for p in self.parts:
            word, color = said.get(p.id, ("", ""))
            item = QListWidgetItem((f"［{word}］" if word else "") + f"{p.name}　{PART_SHAPES.get(p.shape, '')}・{p.summary()}")
            if word:
                item.setForeground(QColor(color))
            self.part_list.addItem(item)
        for p in self.diff.gone:
            word, color = self.marks["gone"]
            item = QListWidgetItem(f"［{word}］{p.name}")
            item.setForeground(QColor(color))
            self.part_list.addItem(item)
        self.part_list.setCurrentRow(self._row_of(self.chosen))
        self.part_list.blockSignals(False)

    def _row_of(self, part_id: str) -> int:
        """A part's row in the list: the plan's, then the class's it does not have; -1 none."""
        return next((i for i, p in enumerate([*self.parts, *self.diff.gone]) if p.id == part_id), -1) if part_id else -1

    def _check(self) -> bool:
        """Whether the plan can be kept (said under the canvas)."""
        names = [p.name for p in self.parts]
        twice = sorted({n for n in names if names.count(n) > 1})
        size = len(plan_json(self.result_plan()))
        problems = []
        if twice:
            problems.append(self.tr("部品の名前が重複: {n}").format(n="・".join(twice)))
        if size > PLAN_LIMIT:
            problems.append(self.tr("平面図のデータが過大のため、共有の分類体系の表に保存不可（{s} / {m} 文字。部品を減らすか名前を短くする）").format(
                s=size, m=PLAN_LIMIT))
        self.problem.setText("\n".join(problems))
        self.problem.setVisible(bool(problems))
        return not problems

    def _typed(self) -> None:
        """What is typed in the form taken (its fields say so only when left)."""
        self._name_typed()
        self._states_typed()
        self._value_typed()
        self._rail_typed()

    def _accept(self) -> None:
        self._typed()
        if self._check():
            self.accept()

    # ---- 元に戻す・やり直し ------------------------------------------------------------------------------------------

    def remember(self) -> None:
        """The plan as it is now, a step of its own when it is not the last one's (a drag: once let go)."""
        now = (tuple(self.outline), tuple(self.parts))
        if not 0 <= self.step < len(self.steps) or self.steps[self.step] != now:
            self.steps = [*self.steps[:self.step + 1], now][-MOST_STEPS:]
            self.step = len(self.steps) - 1
        self.undo_button.setEnabled(self.step > 0)
        self.redo_button.setEnabled(self.step < len(self.steps) - 1)

    def undo(self) -> None:
        """「元に戻す」: the change before (while a 多角形 is drawn, its last corner)."""
        if self.canvas.dragging() or self.canvas.drawing.held or self.canvas.drawing.back():
            return
        self._typed()
        self._go(self.step - 1)

    def redo(self) -> None:
        if not (self.canvas.dragging() or self.canvas.drawing.points):
            self._typed()
            self._go(self.step + 1)

    def _go(self, step: int) -> None:
        if not 0 <= step < len(self.steps):
            return
        self.step = step
        outline, parts = self.steps[step]
        self.outline, self.parts = list(outline), list(parts)
        self.canvas.vertex = -1
        if self._part() is None and self.base_part(self.chosen) is None:
            self.chosen = ""
        self._render(refit=True)
        self.choose(self.chosen)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt)
        """Ctrl+Z in a field of the form with nothing typed to take back is the plan's."""
        if event.type() == QEvent.Type.ShortcutOverride and isinstance(obj, QLineEdit):
            keys = QKeySequence.StandardKey
            if (event.matches(keys.Undo) and not obj.isUndoAvailable()) or (event.matches(keys.Redo) and not obj.isRedoAvailable()):
                event.ignore()
                return True
        return super().eventFilter(obj, event)

    # ---- the outline -----------------------------------------------------------------------------------------------

    def _use_template(self, _i: int = 0) -> None:
        """「ひな形…」: the outline one of the templates'."""
        key = self.template_select.currentData()
        self.template_select.setCurrentIndex(0)
        if key is None:
            return
        self.outline = list(PLAN_TEMPLATES[key][1])
        self.canvas.vertex = -1
        self._render(refit=True)

    def outline_mode(self) -> str:
        """How what is drawn of the outline is put on it (描き直す・足す・削る)."""
        return next((k for k, r in self.mode_buttons.items() if r.isChecked()), NEW)

    def outline_drawn(self, shape: Sequence[tuple[float, float]]) -> None:
        """A shape drawn with one of the outline's tools (its corners) put on it, or why it cannot be said."""
        how = self.outline_mode()
        outline, why = drawn_on(self.outline, shape, how)
        if why:
            self.problem.setText({
                OPEN: self.tr("囲まれた形なし（線で囲んで描く）"),
                APART: self.tr("現在の輪郭と離れているため、追加不可（重ねて描く）"),
                SPLIT: self.tr("輪郭が 2 つに分かれるため、切り取り不可（輪郭は 1 つながりの形）"),
                HOLE: self.tr("中に穴のある輪郭は作成不可（輪郭は 1 本の線）"),
                NOTHING: self.tr("輪郭が残らないため、切り取り不可") if self.outline else self.tr("切り取る輪郭なし（「描き直す」で描く）"),
                SAME: self.tr("現在の輪郭の中のため、追加しても変化なし") if how == ADD else self.tr("現在の輪郭と重なっていないため、切り取っても変化なし"),
            }[why])
            self.problem.show()
            return
        self.outline = outline
        self.canvas.vertex = -1
        # Drawn anew, its corners are moved next; added to or cut, more may follow.
        if how == NEW:
            self.set_tool("select")
        self._render(refit=True)

    def move_vertex(self, i: int, at: tuple[float, float]) -> None:
        if 0 <= i < len(self.outline):
            self.outline[i] = (_r(at[0]), _r(at[1]))
            self._render()

    def insert_vertex(self, i: int, at: tuple[float, float]) -> None:
        self.outline.insert(i, at)
        self._render()

    def remove_vertex(self, i: int) -> None:
        if 0 <= i < len(self.outline) and len(self.outline) > 3:
            del self.outline[i]
            self.canvas.vertex = -1
            self._render()
        elif len(self.outline) <= 3:
            self.problem.setText(self.tr("輪郭の角は 3 つ未満に削減不可（輪郭をなくすなら、ひな形の「なし」）"))
            self.problem.show()

    # ---- the parts ---------------------------------------------------------------------------------------------------

    def set_tool(self, key: str) -> None:
        self.canvas.drawing.clear()
        self.canvas.tool = key
        for k, b in self.tool_buttons.items():
            b.setChecked(k == key)
        self._show_hint()
        self._check()  # what was said of the tool before is over
        self.canvas.refit()
        if key != "select":
            self.canvas.setFocus()  # its keys (Esc, Enter, Backspace), not the window's
        self.canvas.setCursor(Qt.CursorShape.ArrowCursor if key == "select" else Qt.CursorShape.CrossCursor)

    def _free_name(self, stem: str) -> str:
        taken = {p.name for p in self.parts}
        k = 1
        while f"{stem} {k}" in taken:
            k += 1
        return f"{stem} {k}"

    def add_drawn(self, shape: str, start: tuple[float, float], end: tuple[float, float]) -> None:
        """A part drawn (a click: one of the default size there)."""
        (x0, y0), (x1, y1) = start, end
        far = math.hypot(x1 - x0, y1 - y0)
        if shape == "rect":
            if abs(x1 - x0) < SMALLEST or abs(y1 - y0) < SMALLEST:
                w, h = DEFAULT_SIZE["rect"]
                at: tuple = (x0 - w / 2, y0 - h / 2, w, h)
            else:
                at = (min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0))
            part = PartDef(self._free_name(self.tr("部品")), new_part_id(), ("開", "閉"), shape="rect", at=at)
        elif shape == "circle":
            part = PartDef(self._free_name(self.tr("部品")), new_part_id(), ("開", "閉"), shape="circle",
                           at=(x0, y0, far if far >= SMALLEST / 2 else DEFAULT_SIZE["circle"][0]))
        elif shape == "rail":
            if far < SMALLEST:
                half = DEFAULT_SIZE["rail"][0] / 2
                x0, y0, x1, y1 = x0 - half, y0, x0 + half, y0
            part = PartDef(self._free_name(self.tr("移動部品")), new_part_id(), shape="rail", at=(x0, y0, x1, y1))
        else:
            length = far if far >= SMALLEST else DEFAULT_SIZE["turn"][0]
            rest = round(math.degrees(math.atan2(y1 - y0, x1 - x0)) / 5) * 5 % 360 if far >= SMALLEST else 0
            part = PartDef(self._free_name(self.tr("回転部品")), new_part_id(), ("起立", "伏せ"), shape="turn", at=(x0, y0, length),
                           rest=float(rest))
        self.parts.append(replace(part, at=tuple(_r(v) for v in part.at)))
        self.chosen = part.id
        self._render()
        self.choose(part.id)
        self.name_input.setFocus()
        self.name_input.selectAll()

    def put_part(self, part: PartDef) -> None:
        """A part changed (moved, sized, renamed…): its id kept."""
        part = replace(part, at=tuple(_r(v) for v in part.at)) if part.placed() else part
        old = next((p for p in self.parts if p.id == part.id), None)
        if old is None:
            return
        # The rail of a moving part: changed for all on it.
        self.parts = parts_on_rail(self.parts, old, part)
        self._render()

    # ---- a moving part's rail ------------------------------------------------------------------------------------

    def shares_rail(self) -> bool:
        """Whether another part is on the chosen one's rail."""
        part = self._part()
        return part is not None and part.moves and any(p.moves and p.id != part.id and p.at == part.at for p in self.parts)

    def split_rail(self) -> None:
        """「別のレールに分ける」: the chosen part on a rail of its own, beside the one it was on."""
        part = self._part()
        if part is None or not self.shares_rail():
            return
        off = part.body[1] + 6
        x0, y0, x1, y1 = part.at[0], part.at[1], part.at[-2], part.at[-1]
        moved = _shifted(part, 0, off) if abs(x1 - x0) >= abs(y1 - y0) else _shifted(part, off, 0)
        self.parts = [moved if p.id == part.id else p for p in self.parts]
        self._render(refit=True)

    def insert_rail_corner(self, at: tuple[float, float]) -> None:
        """A corner added to the chosen part's rail where its line was double-clicked."""
        part = self._part()
        if part is None or not part.moves:
            return
        rail = part.rail()
        pos = part.nearest(*at) / 100 * part.rail_length()
        k = 1
        while k < len(rail) - 1 and pos > math.dist(rail[k - 1], rail[k]):
            pos -= math.dist(rail[k - 1], rail[k])
            k += 1
        rail.insert(k, at)
        self.put_part(replace(part, at=tuple(c for p in rail for c in p)))

    def remove_rail_corner(self, i: int) -> None:
        part = self._part()
        if part is None or not part.moves or len(part.rail()) <= 2 or not 0 <= i < len(part.rail()):
            return
        fewer = replace(part, at=(*part.at[:2 * i], *part.at[2 * i + 2:]))
        if fewer.placed():
            self.put_part(fewer)

    def _rail_typed(self) -> None:
        """The names of the rail's ends and its length."""
        part = self._part()
        if part is None or not part.moves:
            return
        ends = tuple(e.text().strip()[:50] for e in self.end_inputs)
        try:
            length = max(0.0, read_number(self.length_input.text()) or 0.0)
        except ValueError:
            length = part.length_m
            self.length_input.setText(f"{length:g}" if length else "")
        if (ends, length) != (part.ends, part.length_m):
            self.put_part(replace(part, ends=ends, length_m=length))
            self._render_form()

    def _arm_toggled(self, on: bool) -> None:
        part = self._part()
        if part is None or not part.moves or on == (part.arm > 0):
            return
        self.put_part(replace(part, arm=DEFAULT_ARM[0] if on else 0.0, rest=DEFAULT_ARM[1] if on else 0.0))
        self.canvas.refit()
        self._render_form()

    def add_stop(self) -> None:
        """「＋ 現在の位置」: a 定位置 where the part stands on the plan, its name typed at once."""
        part = self._part()
        if part is None or not part.moves:
            return
        at = next((i for i, (_n, p) in enumerate(part.stops) if abs(p - part.stand) < 1), None)
        if at is None:
            taken, k = {n for n, _ in part.stops}, 1
            while self.tr("定位置 {k}").format(k=k) in taken:
                k += 1
            name = self.tr("定位置 {k}").format(k=k)
            self.put_part(replace(part, stops=stops_of([*part.stops, (name, part.stand)])))
            self._render_form()
            part = self._part()
            at = next((i for i, (n, _p) in enumerate(part.stops) if n == name), None)
        if at is not None:
            self.stop_table.setCurrentCell(at, 0)
            self.stop_table.editItem(self.stop_table.item(at, 0))

    def remove_stop(self) -> None:
        part, r = self._part(), self.stop_table.currentRow()
        if part is None or not 0 <= r < len(part.stops):
            return
        self.put_part(replace(part, stops=tuple(s for i, s in enumerate(part.stops) if i != r)))
        self._render_form()

    def _stops_typed(self) -> None:
        """A 定位置's name or position typed (one that cannot be read, or without a name, is as it was)."""
        part = self._part()
        if part is None or not part.moves or self.stop_table.rowCount() != len(part.stops):
            return
        stops = []
        for r, (name, pos) in enumerate(part.stops):
            typed = self.stop_table.item(r, 0).text().strip()
            try:
                at = read_number(self.stop_table.item(r, 1).text().replace("%", "").replace("％", ""))
            except ValueError:
                at = None
            others = {s for i, (s, _p) in enumerate(part.stops) if i != r}
            stops.append((typed if typed and typed not in others else name, at if at is not None and 0 <= at <= 100 else pos))
        self.put_part(replace(part, stops=stops_of(stops)))
        self._render_form()

    def _render_rail(self, part: Optional[PartDef]) -> None:
        """The moving part's own rows of the form."""
        moves = part is not None and part.moves
        for label, box in self._rail_rows:
            label.setVisible(moves)
            box.setVisible(moves)
        if not moves:
            return
        for edit, name, usual in zip(self.end_inputs, part.ends, end_names(replace(part, ends=("", "")), self.front)):
            edit.setText(name)
            edit.setPlaceholderText(usual)
        self.length_input.setText(f"{part.length_m:g}" if part.length_m else "")
        self.arm_check.blockSignals(True)
        self.arm_check.setChecked(part.arm > 0)
        self.arm_check.blockSignals(False)
        t = self.stop_table
        t.blockSignals(True)
        t.setRowCount(len(part.stops))
        for r, (name, pos) in enumerate(part.stops):
            t.setItem(r, 0, QTableWidgetItem(name))
            t.setItem(r, 1, QTableWidgetItem(f"{pos:g}"))
        t.blockSignals(False)
        rows = min(max(1, len(part.stops)), 4)
        t.setFixedHeight(t.horizontalHeader().sizeHint().height() + rows * t.verticalHeader().defaultSectionSize() + 4)
        self.remove_stop_button.setEnabled(bool(part.stops))

    def choose(self, part_id: str) -> None:
        self.chosen = part_id
        self.canvas.set_chosen(part_id)
        if part_id:
            self.canvas.vertex = -1
        self.part_list.blockSignals(True)
        self.part_list.setCurrentRow(self._row_of(part_id))
        self.part_list.blockSignals(False)
        self._render_form()

    def _list_chosen(self, row: int) -> None:
        rows = [*self.parts, *self.diff.gone]
        if 0 <= row < len(rows):
            self.choose(rows[row].id)

    def _part(self) -> Optional[PartDef]:
        return next((p for p in self.parts if p.id == self.chosen), None)

    def copy_part(self) -> None:
        part = self._part()
        if part is None:
            return
        copy = copied_part(part, [p.name for p in self.parts])
        at = next(i for i, p in enumerate(self.parts) if p.id == part.id)
        self.parts.insert(at + 1, copy)
        self._render(refit=True)
        self.choose(copy.id)

    def remove_part(self) -> None:
        part = self._part()
        if part is None:
            return
        self.parts = [p for p in self.parts if p.id != part.id]
        # A part of the class's plan stays in the list (なし), chosen: one press brings it back.
        self.chosen = part.id if self.base_part(part.id) is not None else ""
        self._render()
        self.choose(self.chosen)

    def base_part(self, part_id: str) -> Optional[PartDef]:
        """A part as the class's plan has it (an individual's plan drawn), else None."""
        return self.base.part(part_id) if self.base is not None and part_id else None

    def restorable(self) -> bool:
        """Whether the chosen part is not as the class has it (変更・なし)."""
        return any(p.id == self.chosen for p in (*self.diff.gone, *(p for p, _ in self.diff.changed)))

    def restore_part(self) -> None:
        """「分類と同じに戻す」: the chosen part as the class has it (a moving one's rail for all on it); one the individual did
        not have, back in its place (a moving one on the rail as the others of it have it now)."""
        was = self.base_part(self.chosen)
        if was is None:
            return
        now = self._part()
        if now is not None:
            self.parts = parts_on_rail(self.parts, now, was)
        else:
            before = [p.id for p in self.base.parts]
            before = set(before[:before.index(was.id)])
            at = max((i + 1 for i, p in enumerate(self.parts) if p.id in before), default=0)
            for mate in self.parts:
                on_class = self.base_part(mate.id)
                if on_class is not None and on_class.moves and mate.moves:
                    was = parts_on_rail([was], on_class, mate)[0]
            self.parts.insert(at, was)
        self._render()
        self.choose(was.id)

    def restore_outline(self) -> None:
        """The outline as the class has it."""
        if self.base is not None:
            self.outline = list(self.base.outline)
            self.canvas.vertex = -1
            self._render(refit=True)

    # ---- the chosen part's form ------------------------------------------------------------------------------------

    def _render_form(self) -> None:
        part = self._part()
        self.form_box.setEnabled(part is not None)
        self.copy_button.setEnabled(part is not None)
        self.remove_button.setEnabled(part is not None)
        self.remove_button.setText(self.tr("この個体になし") if self.base_part(self.chosen) is not None else self.tr("削除"))
        self.restore_button.setEnabled(self.restorable())
        if part is None:
            for edit in (self.name_input, self.states_input, self.value_input, self.unit_input):
                edit.setText("")
            self.shape_label.setText("")
            self._render_rail(None)
            self._clear_colors()
            gone = self.base_part(self.chosen)
            self.part_note.setText(self.tr("「{p}」はこの個体にない部品（分類の平面図にはある）").format(p=gone.name) if gone is not None
                                   else self.tr("部品を選択、または上の「部品」の □ ○ ／ ⇔ で描画"))
            return
        self.name_input.setText(part.name)
        self.shape_label.setText(PART_SHAPES.get(part.shape, ""))
        self._render_rail(part)
        self.set_select.blockSignals(True)
        self.set_select.clear()
        self.set_select.addItem(self.tr("選択…"), None)
        for label, states in self.state_sets:
            self.set_select.addItem(label if "・".join(states) == label else f"{label}（{'・'.join(states)}）", list(states))
        self.set_select.blockSignals(False)
        self.states_input.setText("、".join(part.states))
        self.value_input.setText(part.value_name)
        self.unit_input.setText(part.value_unit)
        self._render_colors(part)
        notes = [self.tr("分類との違い: {w}").format(w="・".join(what)) for p, what in self.diff.changed if p.id == part.id]
        if part.moves:
            notes.append(self.tr("レール上の位置（0〜100%）を記録する"))
        if part.turns:
            notes.append(self.tr("角度を記録する（{f}から時計回り。右 90° が対象物の右）").format(f=self.front))
        if not part.records():
            notes.append(self.tr("状態も数値もない部品は目印（記録しない。居住区など）"))
        self.part_note.setText("\n".join(notes))

    def _clear_colors(self) -> None:
        while self.colors_layout.count():
            item = self.colors_layout.takeAt(0)
            if item.widget() is not None:
                delete_later(item.widget())

    def _render_colors(self, part: PartDef) -> None:
        self._clear_colors()
        if not part.states:
            self.colors_layout.addWidget(QLabel(self.tr("（状態なし）")), 0, 0)
            return
        for i, s in enumerate(part.states):
            color = part.color_of(s)
            b = QPushButton(s)
            b.setToolTip(plain_tip(self.tr("「{s}」の色。クリックで変更").format(s=s)))
            swatch = QPixmap(12, 12)
            swatch.fill(QColor(color))
            b.setIcon(QIcon(swatch))
            b.clicked.connect(lambda _on=False, s=s, color=color: self._pick_color(s, color))
            self.colors_layout.addWidget(b, i // 3, i % 3)

    def _pick_color(self, state: str, color: str) -> None:
        part = self._part()
        if part is None:
            return
        chosen = QColorDialog.getColor(QColor(color), self, self.tr("「{s}」の色").format(s=state))
        if not chosen.isValid():
            return
        colors = list(part.colors) + [""] * (len(part.states) - len(part.colors))
        colors[part.states.index(state)] = chosen.name()
        self.put_part(replace(part, colors=tuple(colors)))
        self._render_colors(self._part())

    def _name_typed(self) -> None:
        part = self._part()
        name = self.name_input.text().strip()[:100]
        if part is None or not name or name == part.name:
            if part is not None and not name:
                self.name_input.setText(part.name)
            return
        self.put_part(replace(part, name=name))

    def _set_chosen(self, _i: int) -> None:
        states = self.set_select.currentData()
        part = self._part()
        if part is None or not states:
            return
        self.states_input.setText("、".join(states))
        self._states_typed()
        self.set_select.setCurrentIndex(0)

    def _states_typed(self) -> None:
        part = self._part()
        if part is None:
            return
        states = tuple(_split(self.states_input.text()))
        if states == part.states:
            return
        keep = {s: c for s, c in zip(part.states, part.colors) if c}
        colors = tuple(keep.get(s, "") for s in states)
        self.put_part(replace(part, states=states, colors=colors if any(colors) else ()))
        self._render_form()

    def _value_typed(self) -> None:
        part = self._part()
        if part is None:
            return
        name, unit = self.value_input.text().strip()[:50], self.unit_input.text().strip()[:20]
        if (name, unit if name else "") != (part.value_name, part.value_unit):
            self.put_part(replace(part, value_name=name, value_unit=unit if name else ""))
            self._render_form()

    # ---- 下絵 ---------------------------------------------------------------------------------------------------------

    def _photo_chosen(self, _i: int) -> None:
        data = self.photo_select.currentData()
        if data == "file":
            path, _ = QFileDialog.getOpenFileName(self, self.tr("下絵の画像"), "", self.tr("画像 (*.png *.jpg *.jpeg *.gif *.webp *.bmp)"))
            pix = QPixmap(path) if path else QPixmap()
            if pix.isNull():
                self.photo_select.setCurrentIndex(0)
                return
            self.canvas.set_underlay(pix)
        else:
            self.canvas.set_underlay(self.photos[data][1] if isinstance(data, int) and 0 <= data < len(self.photos) else None)

    def _turn_photo(self) -> None:
        if self.canvas.underlay is not None:
            self.canvas.turn_underlay()
