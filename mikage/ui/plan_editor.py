"""
「平面図の編集」 (分類体系の編集 ▸ 可動部, 作り直し 2026-12-01; tsudo 「プラグインで描く」; core/obs/parts.py): a class's
plan drawn in the plugin, its front to the right.

- 輪郭: from a template (船・航空機・車両・建物（四角）・なし), then its corners dragged; an edge double-clicked adds a
  corner, a corner right-clicked (or chosen and Delete) is taken off.
- 部品: drawn with 四角・丸・回る部品 (dragged: corner to corner, centre to edge, pivot to tip), then moved and sized by
  their handles; 複製 puts a copy beside one (ハッチ 1 → ハッチ 2), Delete takes it off.
- Each part's name, its states (a 状態の組 chosen, or typed: 開閉, 起伏, 上げ下げ…, and those the classification uses),
  their colours, one number; a part without states, not turning and without a number is a 目印 (not recorded).
- 下絵: one of the class's reference photos kept locally, or a picture file, under the plan to trace (not saved).

The parts keep their ids (a record's values are joined by them): a name changed, a part moved, are the same part.

An individual's own plan (2026-12-23) is drawn from its class's (`base`): the parts not as the class has them now say so
(追加・変更, and those it does not have, drawn dashed: なし), and each can be made the class's again.
"""
from __future__ import annotations

import math
import re
from dataclasses import replace
from typing import Optional, Sequence

from qgis.PyQt.QtCore import QPointF, QRectF, Qt
from qgis.PyQt.QtGui import QBrush, QColor, QFont, QFontMetrics, QIcon, QPainter, QPen, QPixmap, QTransform
from qgis.PyQt.QtWidgets import (
    QButtonGroup, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMenu, QPushButton, QToolButton, QVBoxLayout, QWidget,
)

from . import theme
from ..core.obs.api import (
    PART_SHAPES, PLAN_LIMIT, PLAN_TEMPLATES, PartDef, PartValue, Plan, PlanDiff, copied_part, new_part_id, plan_diff, plan_json,
)
from .docks import plain_label, plain_tip
from .fit import fit_text
from .plan_view import CHOSEN, OUTLINE, PlanView, _segment_distance

#: The handles' size (px) and how near a press takes one.
HANDLE = 7
GRAB = 9
#: A part of the class's plan an individual's does not have.
GONE = "#6b7280"
#: The smallest part drawn (plan units); a click makes one of the default size.
SMALLEST = 6.0
DEFAULT_SIZE = {"rect": (48.0, 30.0), "circle": (14.0,), "turn": (50.0,)}
#: How many plan units an arrow key moves a part (with Shift: 10).
NUDGE = 1.0


def _split(text: str) -> list[str]:
    return list(dict.fromkeys(w.strip() for w in re.split(r"[,、，\n]", text) if w.strip()))


def _r(v: float) -> float:
    return float(round(v))


class PlanCanvas(PlanView):
    """The editor's plan: drawn on (see the module). Its dialog keeps the plan; the canvas changes it and says so."""

    def __init__(self, dialog: "PlanEditorDialog"):
        super().__init__(interactive=False, max_height=560, min_height=320)
        self.dialog = dialog
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.tool = "select"
        #: The plan's frame (kept while dragging, so that it does not jump).
        self.frame: tuple[float, float, float, float] = (0.0, 0.0, 300.0, 120.0)
        self.vertex = -1
        self._drag: Optional[dict] = None
        self.underlay_pixmap: Optional[QPixmap] = None
        self.underlay_turn = 0
        self.setMinimumWidth(480)

    # ---- the frame and the shapes as drawn -------------------------------------------------------------------------

    def refit(self) -> None:
        """The frame around the plan, with room to draw beside it."""
        if self.plan is None:
            return
        boxes = [self.plan.bounds(), *(d.box() for d in self.dialog.diff.gone)]
        x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
        x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
        pad = max(20.0, 0.12 * max(x1 - x0, y1 - y0))
        self.frame = (x0 - pad, y0 - pad, x1 + pad, y1 + pad)
        self._fit_height()
        self.update()

    def _bounds(self):
        return self.frame

    def show_plan(self, plan: Plan, front: str, refit: bool = False) -> None:
        self.plan = plan
        self.front = front
        # Each part drawn in its first state (a turning part at rest), its name and what it records written on it.
        self.values = {p.id: PartValue(p.id, p.name, p.states[0] if p.states else "", p.rest if p.turns else None)
                       for p in plan.parts if p.records()}
        if refit:
            self.refit()
        self.update()

    def _label_lines(self, d: PartDef) -> list[str]:
        if not d.records():
            return [d.name, "目印"]
        bits = ["・".join(d.states)] if d.states else []
        if d.turns:
            bits.append("角度")
        if d.value_name:
            bits.append(d.value_name)
        return [d.name, "／".join(bits)]

    def paint_underlay(self, p: QPainter) -> None:
        pix = self.underlay_pixmap
        if pix is None or pix.isNull():
            return
        if self.underlay_turn:
            pix = pix.transformed(QTransform().rotate(self.underlay_turn))
        x0, y0, x1, y1 = self.dialog.outline_box()
        a, b = self.to_px(x0, y0), self.to_px(x1, y1)
        box = QRectF(a, b).normalized()
        w = box.width()
        h = w * pix.height() / max(1, pix.width())
        p.setOpacity(0.45)
        p.drawPixmap(QRectF(box.center().x() - w / 2, box.center().y() - h / 2, w, h), pix, QRectF(pix.rect()))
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
            r = self.shape_rect(d)
            if d.turns:
                p.drawLine(self.to_px(d.at[0], d.at[1]), self.to_px(*d.tip(d.rest)))
            elif d.shape == "circle":
                p.drawEllipse(r)
            else:
                p.drawRoundedRect(r, 3, 3)
        for d, word in [*((d, "added") for d in diff.added), *((d, "changed") for d, _ in diff.changed), *((d, "gone") for d in diff.gone)]:
            self._paint_mark(p, d, word)

    def _paint_mark(self, p: QPainter, d: PartDef, word: str) -> None:
        """「追加」「変更」「なし」 over the middle of a part's upper side (over a turning one's pivot): clear of the handles."""
        text, color = self.dialog.marks[word]
        font = QFont(self._small())
        p.setFont(font)
        fm = QFontMetrics(font)
        w, h = fm.horizontalAdvance(text) + 8, fm.height()
        at = self.to_px(d.at[0], d.at[1])
        if not d.turns:
            at = QPointF(self.shape_rect(d).center().x(), self.shape_rect(d).top())
        box = QRectF(max(1.0, min(self.width() - w - 1.0, at.x() - w / 2)), max(1.0, at.y() - h - (8 if d.turns else -4)), w, h)
        p.setPen(QPen(QColor("#ffffff"), 1))
        p.setBrush(QBrush(QColor(color)))
        p.drawRoundedRect(box, h / 2, h / 2)
        p.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text)

    def _gone_at(self, pos: QPointF) -> str:
        """The class's part the individual does not have under a point (its id), '' none."""
        for d in reversed(self.dialog.diff.gone):
            if d.turns:
                if _segment_distance(pos, self.to_px(d.at[0], d.at[1]), self.to_px(*d.tip(d.rest))) <= GRAB:
                    return d.id
            elif self.shape_rect(d).contains(pos):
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
            self._context(pos, event)
            return
        if event.button() != Qt.MouseButton.LeftButton:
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
        pid, _where = self.part_at(pos, everything=True)
        if pid:
            self.vertex = -1
            self.dialog.choose(pid)
            self._drag = {"kind": "move", "part": self.plan.part(pid), "start": at}
            return
        self.vertex = -1
        self.dialog.choose(self._gone_at(pos))
        self.update()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt)
        pos = self._pos(event)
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
            self.dialog.put_part(replace(part, at=(part.at[0] + dx, part.at[1] + dy, *part.at[2:])))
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
            px, py, _length = part.at
            length = max(4.0, _r(math.hypot(at[0] - px, at[1] - py)))
            rest = round(math.degrees(math.atan2(at[1] - py, at[0] - px)) / 5) * 5 % 360
            self.dialog.put_part(replace(part, at=(px, py, length), rest=float(rest)))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt)
        d, self._drag = self._drag, None
        if d is None or self.plan is None:
            return
        if d["kind"] == "new":
            self.dialog.add_drawn(self.tool, d["start"], d["now"])
            self.dialog.set_tool("select")
        self.refit()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 (Qt)
        if self.plan is None or self.tool != "select":
            return
        pos = self._pos(event)
        i = self._edge_at(pos)
        if i >= 0 and self._vertex_at(pos) < 0:
            self.dialog.insert_vertex(i + 1, self._plan_at(pos))
            self.vertex = i + 1

    def _context(self, pos: QPointF, event) -> None:
        menu = QMenu(self)
        i = self._vertex_at(pos)
        pid, _where = self.part_at(pos, everything=True)
        if i >= 0:
            menu.addAction(self.tr("この角を削除"), lambda: self.dialog.remove_vertex(i))
        elif pid or self._gone_at(pos):
            self.dialog.choose(pid or self._gone_at(pos))
            if pid:
                menu.addAction(self.tr("複製して並べる"), self.dialog.copy_part)
                menu.addAction(self.dialog.remove_button.text(), self.dialog.remove_part)
            if self.dialog.restorable():
                menu.addAction(self.tr("分類と同じに戻す"), self.dialog.restore_part)
        else:
            return
        menu.exec(event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos())

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt)
        key = event.key()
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
                self.dialog.put_part(replace(part, at=(part.at[0] + dx * step, part.at[1] + dy * step, *part.at[2:])))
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
        self.marks = {"added": (self.tr("追加"), "#1a7f37"), "changed": (self.tr("変更"), "#9a6700"), "gone": (self.tr("なし"), GONE)}
        layout = QVBoxLayout(self)

        bar = QHBoxLayout()
        bar.addWidget(QLabel(self.tr("輪郭のひな形")))
        self.template_select = QComboBox()
        for key, (label, _pts) in PLAN_TEMPLATES.items():
            self.template_select.addItem(label, key)
        self.template_select.setCurrentIndex(max(0, self.template_select.findData(template)))
        bar.addWidget(self.template_select)
        use = QPushButton(self.tr("この輪郭を適用"))
        use.setToolTip(self.tr("輪郭をひな形に置き換える（部品はそのまま）"))
        use.clicked.connect(self._use_template)
        bar.addWidget(use)
        bar.addSpacing(16)
        self.tools = QButtonGroup(self)
        self.tool_buttons: dict[str, QToolButton] = {}
        for key, text, tip in (("select", self.tr("選択"), self.tr("部品・輪郭の角を選んで動かす（角のつまみで大きさ）")),
                               ("rect", self.tr("□ 四角"), self.tr("ドラッグで四角い部品（ドア・ハッチ・ランプ）を描く")),
                               ("circle", self.tr("○ 丸"), self.tr("中心から外へドラッグで丸い部品（砲塔の台座など）を描く")),
                               ("turn", self.tr("／ 回転部品"), self.tr("回る中心から先端へドラッグで回る部品（ブーム・砲身・アンテナ）を描く"))):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.setCheckable(True)
            self.tools.addButton(b)
            b.clicked.connect(lambda _on=False, k=key: self.set_tool(k))
            self.tool_buttons[key] = b
            bar.addWidget(b)
        bar.addSpacing(16)
        bar.addWidget(QLabel(self.tr("下絵")))
        self.photo_select = QComboBox()
        self.photo_select.setToolTip(self.tr("なぞるための写真（保存はされない）"))
        self.photo_select.addItem(self.tr("なし"), None)
        for i, (title, _pix) in enumerate(self.photos):
            self.photo_select.addItem(title, i)
        self.photo_select.addItem(self.tr("ファイルから…"), "file")
        self.photo_select.currentIndexChanged.connect(self._photo_chosen)
        bar.addWidget(self.photo_select)
        turn = QToolButton()
        turn.setText(self.tr("↻ 回転"))
        turn.setToolTip(self.tr("下絵を 90° 回す"))
        turn.clicked.connect(self._turn_photo)
        bar.addWidget(turn)
        bar.addStretch(1)
        layout.addLayout(bar)
        # An individual's: how it differs from its class's, and the outline made the class's again.
        self.base_box = QWidget()
        row = QHBoxLayout(self.base_box)
        row.setContentsMargins(0, 0, 0, 0)
        self.base_label = plain_label(QLabel())
        self.base_label.setWordWrap(True)
        self.base_label.setToolTip(plain_tip(self.tr("この個体の平面図は写し（分類の平面図をあとで直しても変わらない）。違いは、分類の今の平面図と比べたもの")))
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
        side.addWidget(self.part_list, 1)
        row = QHBoxLayout()
        self.copy_button = QPushButton(self.tr("複製して並べる"))
        self.copy_button.setToolTip(self.tr("同じ状態の部品を横に作る（ハッチ 1 → ハッチ 2）"))
        self.copy_button.clicked.connect(self.copy_part)
        self.remove_button = QPushButton(self.tr("削除"))
        self.remove_button.clicked.connect(self.remove_part)
        row.addWidget(self.copy_button)
        row.addWidget(self.remove_button)
        side.addLayout(row)
        self.restore_button = QPushButton(self.tr("分類と同じに戻す"))
        self.restore_button.setToolTip(self.tr("選んだ部品を、分類の平面図のとおりに戻す"))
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
        self.set_select = QComboBox()
        self.set_select.setToolTip(self.tr("よく使う状態の組（一度作った組もここに出る）"))
        self.set_select.activated.connect(self._set_chosen)
        form.addRow(self.tr("状態の組"), self.set_select)
        self.states_input = QLineEdit()
        self.states_input.setPlaceholderText(self.tr("開、閉、半開"))
        self.states_input.setToolTip(self.tr("状態の選択肢（読点区切り）。空で状態は記録しない"))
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
        self.value_input.setToolTip(self.tr("数値を 1 つ記録するときの名前（空なら記録しない）"))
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
        side.addWidget(self.form_box)
        holder = QWidget()
        holder.setLayout(side)
        holder.setFixedWidth(330)
        body.addWidget(holder)
        layout.addLayout(body, 1)

        hint = QLabel(self.tr("部品はドラッグで動かし、角のつまみで大きさ（回る部品は先端で長さと置いたときの向き）。"
                              "輪郭の角はドラッグ、辺のダブルクリックで角を足し、右クリックで消す。←↑→↓ で少し動かす"))
        hint.setWordWrap(True)
        theme.tint(hint, "color: #57606a;")
        layout.addWidget(hint)
        self.problem = plain_label(QLabel())
        theme.tint(self.problem, "color: #b91c1c;")
        self.problem.setWordWrap(True)
        layout.addWidget(self.problem)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.set_tool("select")
        self._render(refit=True)
        self.choose(next((p.id for p in self.parts if p.records()), self.parts[0].id if self.parts else ""))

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
            problems.append(self.tr("同じ名前の部品がある: {n}").format(n="・".join(twice)))
        if size > PLAN_LIMIT:
            problems.append(self.tr("平面図が大きすぎて共有の分類テーブルに入らない（{s} / {m} 文字。部品を減らすか名前を短く）").format(
                s=size, m=PLAN_LIMIT))
        self.problem.setText("\n".join(problems))
        self.problem.setVisible(bool(problems))
        return not problems

    def _accept(self) -> None:
        self._name_typed()
        self._states_typed()
        self._value_typed()
        if self._check():
            self.accept()

    # ---- the outline -----------------------------------------------------------------------------------------------

    def _use_template(self) -> None:
        key = self.template_select.currentData()
        self.outline = list(PLAN_TEMPLATES.get(key, PLAN_TEMPLATES["none"])[1])
        self.canvas.vertex = -1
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
        self.canvas.tool = key
        for k, b in self.tool_buttons.items():
            b.setChecked(k == key)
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
        else:
            length = far if far >= SMALLEST else DEFAULT_SIZE["turn"][0]
            rest = round(math.degrees(math.atan2(y1 - y0, x1 - x0)) / 5) * 5 % 360 if far >= SMALLEST else 0
            part = PartDef(self._free_name(self.tr("回る部品")), new_part_id(), ("起立", "伏せ"), shape="turn", at=(x0, y0, length),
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
        self.parts = [part if p.id == part.id else p for p in self.parts]
        self._render()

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
        """「分類と同じに戻す」: the chosen part as the class has it; one the individual did not have, back in its place."""
        was = self.base_part(self.chosen)
        if was is None:
            return
        if self._part() is not None:
            self.parts = [was if p.id == was.id else p for p in self.parts]
        else:
            before = [p.id for p in self.base.parts]
            before = set(before[:before.index(was.id)])
            at = max((i + 1 for i, p in enumerate(self.parts) if p.id in before), default=0)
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
            self._clear_colors()
            gone = self.base_part(self.chosen)
            self.part_note.setText(self.tr("「{p}」はこの個体にない部品（分類の平面図にはある）").format(p=gone.name) if gone is not None
                                   else self.tr("部品を選択、または上の □ ○ ／ で描画"))
            return
        self.name_input.setText(part.name)
        self.shape_label.setText(PART_SHAPES.get(part.shape, ""))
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
        notes = [self.tr("分類と違うところ: {w}").format(w="・".join(what)) for p, what in self.diff.changed if p.id == part.id]
        if part.turns:
            notes.append(self.tr("角度を記録する（{f}から時計回り。右 90° が対象物の右）").format(f=self.front))
        if not part.records():
            notes.append(self.tr("状態も数値もない部品は目印（記録しない。居住区など）"))
        self.part_note.setText("\n".join(notes))

    def _clear_colors(self) -> None:
        while self.colors_layout.count():
            item = self.colors_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()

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
            self.canvas.underlay_pixmap = pix
        elif isinstance(data, int) and 0 <= data < len(self.photos):
            self.canvas.underlay_pixmap = self.photos[data][1]
        else:
            self.canvas.underlay_pixmap = None
        self.canvas.underlay = self.canvas.underlay_pixmap
        self.canvas.update()

    def _turn_photo(self) -> None:
        self.canvas.underlay_turn = (self.canvas.underlay_turn + 90) % 360
        self.canvas.update()
