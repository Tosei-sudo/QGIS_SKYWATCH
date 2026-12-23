"""
記録フォームの「可動部」 (作り直し 2026-12-01; core/obs/parts.py): the plan of the record's class (ui/plan_view.py).
A part pressed is chosen, pressed again goes to its next state (then 記録なし); a turning part's tip dragged sets its
angle (from the thing's front); a moving part (移動部品, 2026-12-23) dragged along its rail sets its position. Under the
plan, the chosen part's states as buttons (and 記録なし), its position (typed in % or metres, or one of the rail's named
places pressed), its angle and its number typed, what the thing's record before said of it; then all the parts in a table (部品・今回・前回).

With the thing's record before (継続 from the form; the list's 継続 and 「すべて継続」 copy them as they are since
2026-12-17), its values are filled in; a part changed from it is marked 「!」, counted at the top, with 「前回と同じ」.
"""
from __future__ import annotations

from typing import Callable, Optional, Sequence

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor, QIcon, QPixmap
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QToolButton,
    QVBoxLayout, QWidget,
)

from . import theme
from ..core.obs.api import (
    PartDef, PartValue, Plan, angle_text, js_round, match_parts as match, part_changed, part_text as value_text, pos_note, read_angle,
    read_pos,
)
from ..core.util import read_number
from .docks import plain_label, plain_tip
from .flow_layout import FlowLayout
from .plan_view import NO_RECORD, PlanView


def _swatch(color: Optional[str]) -> QIcon:
    p = QPixmap(10, 10)
    p.fill(QColor(color or "#f3f4f6"))
    return QIcon(p)


def _number_text(v: Optional[float]) -> str:
    return "" if v is None else (str(js_round(v)) if abs(v - round(v)) < 1e-9 else f"{v:.1f}")


class PartsEditor(QWidget):
    """The 可動部 of the record's class on its plan (see the module)."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("partsEditor")
        # Its own frame only (the selector keeps the inputs inside their own borders); drawn for a plain QWidget too.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        theme.tint(self, "QWidget#partsEditor { border: 1px solid #d0d7de; border-radius: 4px; }")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 4, 6, 4)
        outer.setSpacing(3)
        head = QHBoxLayout()
        self.title = QLabel()
        self.title.setWordWrap(True)  # an individual's name can be long, the form is narrow
        theme.tint(self.title, "font-weight: bold;")
        head.addWidget(self.title, 1)
        self.same_button = QPushButton(self.tr("前回と同じ"))
        self.same_button.setToolTip(self.tr("可動部を前回の記録と同じにする（変わったところだけ押し直す）"))
        self.same_button.clicked.connect(lambda _on=False: self.use_previous())
        head.addWidget(self.same_button)
        outer.addLayout(head)
        # 「前回 11-28 から変わった 2」 on a line of its own (the form is narrow).
        self.changed_label = plain_label(QLabel())
        theme.tint(self.changed_label, "color: #cf222e;")
        self.changed_label.hide()
        outer.addWidget(self.changed_label)
        self.plan_view = PlanView(interactive=True)
        self.plan_view.setToolTip(self.tr("部品を押して選び、もう一度押すと次の状態。回る部品は先端をドラッグして角度。移動部品はレールに沿ってドラッグして位置。"
                                          "キー: ←→ 部品、Space 次の状態、1〜9 状態、0 記録なし"))
        self.plan_view.picked.connect(self.choose)
        self.plan_view.stepped.connect(self.step)
        self.plan_view.turned.connect(self._dragged)
        self.plan_view.slid.connect(self._slid)
        self.plan_view.keyed.connect(self.set_state)
        outer.addWidget(self.plan_view)
        # The chosen part: its states, its angle, its number, what was said before.
        self.chosen_box = QWidget()
        cl = QVBoxLayout(self.chosen_box)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(2)
        self.chips_box = QWidget()
        self.chips = FlowLayout(self.chips_box)
        cl.addWidget(self.chips_box)
        # A moving part's position on its rail, and the rail's named places (定位置) to press.
        self.pos_row = QWidget()
        pr = QHBoxLayout(self.pos_row)
        pr.setContentsMargins(0, 0, 0, 0)
        pr.addWidget(QLabel(self.tr("位置")))
        self.pos_input = QLineEdit()
        self.pos_input.setMaximumWidth(self.fontMetrics().horizontalAdvance("0") * 10)
        self.pos_input.textEdited.connect(lambda _t: self._typed())
        pr.addWidget(self.pos_input)
        pr.addWidget(QLabel("%"))
        self.pos_text = plain_label(QLabel())
        self.pos_text.setWordWrap(True)
        theme.tint(self.pos_text, "color: #57606a;")
        pr.addWidget(self.pos_text, 1)
        cl.addWidget(self.pos_row)
        self.places_box = QWidget()
        self.places = FlowLayout(self.places_box)
        cl.addWidget(self.places_box)
        self.angle_row = QWidget()
        ar = QHBoxLayout(self.angle_row)
        ar.setContentsMargins(0, 0, 0, 0)
        ar.addWidget(QLabel(self.tr("角度")))
        self.angle_input = QLineEdit()
        self.angle_input.setMaximumWidth(self.fontMetrics().horizontalAdvance("0") * 10)
        self.angle_input.setToolTip(self.tr("前から時計回りの角度（°）。「右 30」「左 45」「前」「後ろ」でも入力可能"))
        self.angle_input.textEdited.connect(lambda _t: self._typed())
        ar.addWidget(self.angle_input)
        ar.addWidget(QLabel("°"))
        self.angle_text = plain_label(QLabel())
        theme.tint(self.angle_text, "color: #57606a;")
        ar.addWidget(self.angle_text, 1)
        cl.addWidget(self.angle_row)
        self.value_row = QWidget()
        vr = QHBoxLayout(self.value_row)
        vr.setContentsMargins(0, 0, 0, 0)
        self.value_label = QLabel()
        vr.addWidget(self.value_label)
        self.value_input = QLineEdit()
        self.value_input.setMaximumWidth(self.fontMetrics().horizontalAdvance("0") * 10)
        self.value_input.textEdited.connect(lambda _t: self._typed())
        vr.addWidget(self.value_input)
        self.value_unit = QLabel()
        vr.addWidget(self.value_unit)
        vr.addStretch(1)
        cl.addWidget(self.value_row)
        self.before_label = plain_label(QLabel())
        theme.tint(self.before_label, "color: #57606a;")
        cl.addWidget(self.before_label)
        outer.addWidget(self.chosen_box)
        # Every part: 部品・今回・前回 (a row pressed chooses its part).
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels([self.tr("部品"), self.tr("今回"), self.tr("前回")])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._table_chosen)
        outer.addWidget(self.table)
        self.plan: Optional[Plan] = None
        self.defs: list[PartDef] = []
        #: What is said of each part (by part id).
        self.current: dict[str, PartValue] = {}
        #: What the thing's record before said (by part id), and of parts its class does not have (kept, not shown).
        self.before: dict[str, PartValue] = {}
        self.previous: tuple[PartValue, ...] = ()
        self.previous_when = ""
        self.front = "前"
        self.chosen = ""
        self._filling = False
        self.on_change: Optional[Callable[[], None]] = None
        self.hide()

    # ---- what is shown -------------------------------------------------------------------------------------------

    def show_for(self, plan: Optional[Plan], values: Sequence[PartValue] = (), title: str = "",
                 previous: Sequence[PartValue] = (), previous_when: str = "", front: str = "前") -> None:
        """
        The plan of a class (none, or no part recorded: hidden) with a record's values; `previous` the thing's last
        record's (said, with 「前回と同じ」); `front` what its front is called (船首).
        """
        self.plan = plan
        self.defs = plan.recorded() if plan is not None else []
        self.front = front or "前"
        self.previous = tuple(previous)
        self.previous_when = previous_when
        if not self.defs:
            self.current, self.before, self.chosen = {}, {}, ""
            self.hide()
            return
        self.title.setText(self.tr("可動部（{c}）").format(c=title) if title else self.tr("可動部"))
        self.title.setToolTip(self.tr("見えた部品だけ入力（入れていない部品は「記録なし」）"))
        self.current = match(values, self.defs)
        self.before = match(self.previous, self.defs)
        if self.chosen not in {d.id for d in self.defs}:
            self.chosen = self.defs[0].id
        self.plan_view.set_plan(plan, self.front)
        self.plan_view.set_chosen(self.chosen)
        self.same_button.setVisible(bool(self.before))
        self._render()
        self.show()

    def _changed_ids(self) -> set[str]:
        return {d.id for d in self.defs if part_changed(self.current.get(d.id), self.before.get(d.id))}

    def _render(self) -> None:
        """The plan's values, the chosen part's inputs, the table and the count of changes."""
        changed = self._changed_ids()
        self.plan_view.set_values(self.current, changed, self.before)
        when = f" {self.previous_when}" if self.previous_when else ""
        self.changed_label.setText(self.tr("前回{w}から変わった {n}").format(w=when, n=len(changed)) if changed else "")
        self.changed_label.setVisible(bool(changed))
        self._render_chosen()
        self._render_table(changed)

    def _part(self, part_id: str) -> Optional[PartDef]:
        return next((d for d in self.defs if d.id == part_id), None)

    def _render_chosen(self) -> None:
        d = self._part(self.chosen)
        self.chosen_box.setVisible(d is not None)
        if d is None:
            return
        v = self.current.get(d.id)
        self.chips.clear()
        name = QLabel(d.name)
        theme.tint(name, "font-weight: bold;")
        self.chips.addWidget(name)
        state = v.state if v is not None else ""
        if d.states:
            for i, s in enumerate([*d.states, *([state] if state and state not in d.states else [])]):
                self.chips.addWidget(self._chip(d, s, s == state, f"{i + 1}"))
            self.chips.addWidget(self._chip(d, "", not state, "0"))
        self._filling = True
        self.pos_row.setVisible(d.moves)
        if d.moves and not self.pos_input.hasFocus():
            self.pos_input.setText(_number_text(v.pos) if v is not None and v.pos is not None else "")
        self._render_pos(d, v)
        self.angle_row.setVisible(d.turns)
        if d.turns:
            if not self.angle_input.hasFocus():
                self.angle_input.setText(_number_text(v.angle) if v is not None and v.angle is not None else "")
            self.angle_text.setText(angle_text(v.angle, self.front) if v is not None and v.angle is not None
                                    else self.tr("記録なし（平面図で先端をドラッグ）"))
        self.value_row.setVisible(bool(d.value_name))
        if d.value_name:
            self.value_label.setText(d.value_name)
            self.value_unit.setText(d.value_unit)
            if not self.value_input.hasFocus():
                self.value_input.setText(_number_text(v.value) if v is not None and v.value is not None else "")
        self._filling = False
        b = self.before.get(d.id)
        when = f" {self.previous_when}" if self.previous_when else ""
        self.before_label.setText(self.tr("前回{w}: {v}").format(w=when, v=value_text(b, d, with_name=False)) if b is not None else "")
        self.before_label.setVisible(b is not None)

    def _render_pos(self, d: PartDef, v: Optional[PartValue]) -> None:
        """What is said beside a moving part's position, and the rail's named places (the one it is at pressed)."""
        self.places.clear()
        places = d.places() if d.moves else []
        self.places_box.setVisible(bool(places))
        if not d.moves:
            return
        pos = v.pos if v is not None else None
        self.pos_text.setText(pos_note(pos, d, self.front))
        self.pos_input.setToolTip(self.tr("レールの端からの位置（0〜100%）。") + (
            self.tr("「156 m」のように m でも入力可能。") if d.length_m > 0 else "") + self.tr("平面図で部品をドラッグしても入る"))
        if not places:
            return
        self.places.addWidget(QLabel(self.tr("定位置")))
        at = d.place_at(pos) if pos is not None else ""
        for name, place in places:
            b = QToolButton()
            b.setText(name)
            b.setCheckable(True)
            b.setChecked(name == at)
            b.setToolTip(plain_tip(self.tr("{p}: {s}（{n}%）").format(p=d.name, s=name, n=_number_text(place))))
            # Pressed again: no position.
            b.clicked.connect(lambda on=False, pid=d.id, x=place: self.set_pos(pid, x if on else None))
            self.places.addWidget(b)

    def _chip(self, d: PartDef, state: str, on: bool, key: str) -> QToolButton:
        b = QToolButton()
        b.setText(state or self.tr("記録なし"))
        b.setIcon(_swatch(d.color_of(state) if state else NO_RECORD))
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        b.setCheckable(True)
        b.setChecked(on)
        b.setToolTip(plain_tip(self.tr("{p}: {s}（キー {k}）").format(p=d.name, s=state or self.tr("記録なし"), k=key)))
        b.clicked.connect(lambda _on=False, pid=d.id, s=state: self.set_state(pid, s))
        return b

    def _render_table(self, changed: set[str]) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.defs))
        for r, d in enumerate(self.defs):
            v, b = self.current.get(d.id), self.before.get(d.id)
            now = value_text(v, d, with_name=False) if v is not None else self.tr("記録なし")
            cells = [d.name, now + ("  !" if d.id in changed else ""), value_text(b, d, with_name=False) if b is not None else ""]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c == 1:
                    item.setIcon(_swatch(d.color_of(v.state) if v is not None and v.state else NO_RECORD))
                    if d.id in changed:
                        item.setForeground(QColor("#cf222e"))
                    elif v is None:
                        item.setForeground(QColor("#57606a"))
                if c == 2:
                    item.setForeground(QColor("#57606a"))
                self.table.setItem(r, c, item)
            if d.id == self.chosen:
                self.table.selectRow(r)
        self.table.resizeColumnToContents(0)
        rows = min(len(self.defs), 8)
        self.table.setFixedHeight(self.table.horizontalHeader().height() + sum(self.table.rowHeight(r) for r in range(rows)) + 4)
        self.table.setColumnHidden(2, not self.before)
        self.table.blockSignals(False)

    # ---- input ---------------------------------------------------------------------------------------------------

    def choose(self, part_id: str) -> None:
        """A part chosen (on the plan, in the table)."""
        if self._part(part_id) is None:
            return
        self.chosen = part_id
        self.plan_view.set_chosen(part_id)
        self._render_chosen()
        self._render_table(self._changed_ids())

    def _table_chosen(self) -> None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if rows and rows[0].row() < len(self.defs):
            self.choose(self.defs[rows[0].row()].id)

    def step(self, part_id: str) -> None:
        """A part pressed again: its next state (after the last, 記録なし; then the first)."""
        d = self._part(part_id)
        if d is None or not d.states:
            return
        v = self.current.get(part_id)
        order = [*d.states, ""]
        now = v.state if v is not None else ""
        self.set_state(part_id, order[(order.index(now) + 1) % len(order)] if now in order else order[0])

    def _put(self, d: PartDef, state: Optional[str] = None, angle=..., value=..., pos=...) -> None:
        v = self.current.get(d.id) or PartValue(d.id, d.name)
        v = PartValue(d.id, d.name, v.state if state is None else state, v.angle if angle is ... else angle,
                      v.value if value is ... else value, v.pos if pos is ... else pos)
        if v.says():
            self.current[d.id] = v
        else:
            self.current.pop(d.id, None)

    def set_state(self, part_id: str, state: str) -> None:
        d = self._part(part_id)
        if d is None:
            return
        self.chosen = part_id
        self.plan_view.set_chosen(part_id)
        self._put(d, state=state)
        self._render()
        self._changed()

    def _dragged(self, part_id: str, angle: float) -> None:
        d = self._part(part_id)
        if d is None or not d.turns:
            return
        self.chosen = part_id
        self.plan_view.set_chosen(part_id)
        self._put(d, angle=angle % 360)
        self._render()
        self._changed()

    def _slid(self, part_id: str, pos: float) -> None:
        self.set_pos(part_id, pos)

    def set_pos(self, part_id: str, pos: Optional[float]) -> None:
        """A moving part's position (dragged, a named place pressed; None 記録なし)."""
        d = self._part(part_id)
        if d is None or not d.moves:
            return
        if self.pos_input.hasFocus():
            self.pos_input.clearFocus()  # (what is typed there is not kept over what is dragged)
        self.chosen = part_id
        self.plan_view.set_chosen(part_id)
        self._put(d, pos=pos)
        self._render()
        self._changed()

    def _typed(self) -> None:
        """The position, the angle or the number typed (one that cannot be read is said when saving)."""
        if self._filling:
            return
        d = self._part(self.chosen)
        if d is None:
            return
        angle = value = pos = ...
        if d.moves:
            try:
                pos = read_pos(self.pos_input.text(), d)
            except ValueError:
                pos = ...
        if d.turns:
            try:
                angle = read_angle(self.angle_input.text())
            except ValueError:
                angle = ...
        if d.value_name:
            try:
                value = read_number(self.value_input.text())
            except ValueError:
                value = ...
        self._put(d, angle=angle, value=value, pos=pos)
        changed = self._changed_ids()
        self.plan_view.set_values(self.current, changed, self.before)
        v = self.current.get(d.id)
        self._render_pos(d, v)
        if d.turns:
            self.angle_text.setText(angle_text(v.angle, self.front) if v is not None and v.angle is not None else "")
        when = f" {self.previous_when}" if self.previous_when else ""
        self.changed_label.setText(self.tr("前回{w}から変わった {n}").format(w=when, n=len(changed)) if changed else "")
        self.changed_label.setVisible(bool(changed))
        self._render_table(changed)
        self._changed()

    def _changed(self) -> None:
        if self.on_change is not None:
            self.on_change()

    def use_previous(self) -> None:
        """「前回と同じ」: each part as the record before says it (a part it says nothing of: none)."""
        self.current = dict(self.before)
        self._render()
        self._changed()

    def unreadable(self) -> Optional[tuple[QLineEdit, str]]:
        """The chosen part's position, angle or number typed that cannot be read (its box and what to say), else None."""
        d = self._part(self.chosen)
        if d is None or self.isHidden():
            return None
        if d.moves and self.pos_input.text().strip():
            try:
                read_pos(self.pos_input.text(), d)
            except ValueError:
                return self.pos_input, (self.tr("{p}の位置は 0〜100 の数字（「156 m」なども可、全長 {m} m まで）で入力（「{t}」は読み込み不可）")
                                        if d.length_m > 0 else self.tr("{p}の位置は 0〜100 の数字で入力（「{t}」は読み込み不可）")).format(
                    p=d.name, t=self.pos_input.text().strip(), m=_number_text(d.length_m))
        if d.turns and self.angle_input.text().strip():
            try:
                read_angle(self.angle_input.text())
            except ValueError:
                return self.angle_input, self.tr("{p}の角度は数字（「右 30」なども可）で入力（「{t}」は読み込み不可）").format(
                    p=d.name, t=self.angle_input.text().strip())
        if d.value_name and self.value_input.text().strip():
            try:
                read_number(self.value_input.text())
            except ValueError:
                return self.value_input, self.tr("{p}の{w}は数字で入力（「{t}」は読み込み不可）").format(
                    p=d.name, w=d.value_name, t=self.value_input.text().strip())
        return None

    def values(self) -> list[PartValue]:
        """What is said of the class's parts (those with nothing said left out), in the plan's order."""
        return [self.current[d.id] for d in self.defs if d.id in self.current and self.current[d.id].says()]

    def said(self) -> bool:
        """Whether the class has parts shown (the form then says them, none too)."""
        return bool(self.defs) and not self.isHidden()
