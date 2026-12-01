"""
記録フォームの「可動部」 (core/obs/parts.py; tsudo 2026-12-01): one row a part of the record's class, with its
states as buttons (pressed again: none), its direction and length (typed, or 「地図で測る」: the root, then the tip)
and its number. With the last record of the thing (継続 from the form: 「フォームのときだけ引き継ぐ」), its values are
filled in and said under the parts, with 「前回と同じ」.
"""
from __future__ import annotations

from typing import Callable, Optional, Sequence

from qgis.PyQt.QtCore import Qt, pyqtSignal
from qgis.PyQt.QtGui import QColor, QIcon, QPixmap
from qgis.PyQt.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QToolButton, QVBoxLayout, QWidget

from ..core.obs.api import PartDef, PartValue, js_round, match_parts as match, part_text as value_text, relative_text
from ..core.util import read_number
from .docks import plain_label

#: Within this (m) a root measured on the map is the record's own place (nothing kept for it).
SAME_ROOT_M = 1.0


def _swatch(color: str) -> QIcon:
    p = QPixmap(10, 10)
    p.fill(QColor(color))
    return QIcon(p)


def _number_text(v: Optional[float]) -> str:
    return "" if v is None else (str(js_round(v)) if abs(v - round(v)) < 1e-9 else f"{v:.1f}")


class _Row:
    """One part's inputs."""

    def __init__(self, d: PartDef):
        self.d = d
        self.state = ""
        self.base: Optional[tuple[float, float]] = None
        self.chips: list[QToolButton] = []
        self.direction: Optional[QLineEdit] = None
        self.length: Optional[QLineEdit] = None
        self.value: Optional[QLineEdit] = None
        self.relative: Optional[QLabel] = None


class PartsEditor(QWidget):
    """The 可動部 of the record's class: `measure` (a part's id) when 「地図で測る」 is pressed."""

    measure = pyqtSignal(str)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("partsEditor")
        # Its own frame only (the selector keeps the inputs inside their own borders); drawn for a plain QWidget too.
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet("QWidget#partsEditor { border: 1px solid #d0d7de; border-radius: 4px; }")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 4, 6, 4)
        outer.setSpacing(2)
        self.title = QLabel()
        self.title.setStyleSheet("font-weight: bold;")
        outer.addWidget(self.title)
        self.grid_box = QWidget()
        self.grid = QGridLayout(self.grid_box)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(6)
        self.grid.setVerticalSpacing(2)
        outer.addWidget(self.grid_box)
        self.previous_row = QWidget()
        line = QHBoxLayout(self.previous_row)
        line.setContentsMargins(0, 2, 0, 0)
        self.previous_label = plain_label(QLabel())
        self.previous_label.setWordWrap(True)
        self.previous_label.setStyleSheet("color: #57606a;")
        line.addWidget(self.previous_label, 1)
        self.same_button = QPushButton(self.tr("前回と同じ"))
        self.same_button.setToolTip(self.tr("可動部を前回の記録と同じ値にする（変わっていないとき）"))
        self.same_button.clicked.connect(lambda _on=False: self.use_previous())
        line.addWidget(self.same_button)
        outer.addWidget(self.previous_row)
        self.rows: dict[str, _Row] = {}
        self.defs: list[PartDef] = []
        #: The record's own values of parts its class does not have (kept, not shown).
        self.previous: tuple[PartValue, ...] = ()
        self.heading: Optional[float] = None
        self.front = "前"
        self.on_change: Optional[Callable[[], None]] = None
        self.hide()

    # ---- what is shown -------------------------------------------------------------------------------

    def show_for(self, defs: Sequence[PartDef], values: Sequence[PartValue] = (), title: str = "",
                 previous: Sequence[PartValue] = (), previous_when: str = "", heading: Optional[float] = None, front: str = "前") -> None:
        """
        The parts of a class (none: hidden) with a record's values; `previous` the thing's last record's (said, with
        「前回と同じ」); `heading` the thing's 向き and `front` what its front is called (船首), for 「船首から左 45°」.
        """
        self.defs = [d for d in defs if d.records()]
        self.heading, self.front = heading, front
        self.previous = tuple(previous)
        self._clear()
        self.rows = {}
        if not self.defs:
            self.hide()
            return
        self.title.setText(self.tr("可動部（{c}）").format(c=title) if title else self.tr("可動部"))
        self.title.setToolTip(self.tr("見えた可動部だけ入力（空欄は「記録なし」）"))
        by_id = match(values, self.defs)
        r = 0
        for d in self.defs:
            row = _Row(d)
            self.rows[d.id] = row
            name = QLabel(d.name)
            name.setToolTip(d.summary())
            self.grid.addWidget(name, r, 0, Qt.AlignmentFlag.AlignTop)
            v = by_id.get(d.id)
            if d.states:
                # A line of buttons (a part has a few states; a wrapping layout in the grid was given less than a line).
                chips = QWidget()
                flow = QHBoxLayout(chips)
                flow.setContentsMargins(0, 0, 0, 0)
                flow.setSpacing(4)
                for state in self._states(d, v):
                    b = QToolButton()
                    b.setText(state)
                    b.setIcon(_swatch(d.color_of(state)))
                    b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
                    b.setCheckable(True)
                    b.setToolTip(self.tr("{p}: {s}（もう一度押すと記録なし）").format(p=d.name, s=state))
                    b.clicked.connect(lambda _on=False, row=row, state=state: self._pick(row, state))
                    row.chips.append(b)
                    flow.addWidget(b)
                flow.addStretch(1)
                self.grid.addWidget(chips, r, 1)
                r += 1
            if d.direction:
                line = QWidget()
                h = QHBoxLayout(line)
                h.setContentsMargins(0, 0, 0, 0)
                row.direction = QLineEdit()
                row.direction.setToolTip(self.tr("根元から先端への向き（北から時計回り、°）"))
                row.length = QLineEdit()
                row.length.setToolTip(self.tr("根元から先端までの長さ（m）"))
                for edit in (row.direction, row.length):
                    edit.setMaximumWidth(self.fontMetrics().horizontalAdvance("0") * 8)
                    edit.textEdited.connect(lambda _t, row=row: self._typed(row))
                h.addWidget(QLabel(self.tr("向き")))
                h.addWidget(row.direction)
                h.addWidget(QLabel("°"))
                h.addWidget(QLabel(self.tr("長さ")))
                h.addWidget(row.length)
                h.addWidget(QLabel("m"))
                b = QPushButton(self.tr("地図で測る"))
                b.setToolTip(self.tr("地図で ① 根元 → ② 先端 の順にクリック（向き・長さが入る）"))
                b.clicked.connect(lambda _on=False, pid=d.id: self.measure.emit(pid))
                h.addWidget(b)
                row.relative = plain_label(QLabel())
                row.relative.setStyleSheet("color: #57606a;")
                h.addWidget(row.relative, 1)
                self.grid.addWidget(line, r, 1)
                r += 1
            if d.value_name:
                line = QWidget()
                h = QHBoxLayout(line)
                h.setContentsMargins(0, 0, 0, 0)
                h.addWidget(QLabel(d.value_name))
                row.value = QLineEdit()
                row.value.setMaximumWidth(self.fontMetrics().horizontalAdvance("0") * 8)
                row.value.textEdited.connect(lambda _t: self._changed())
                h.addWidget(row.value)
                if d.value_unit:
                    h.addWidget(QLabel(d.value_unit))
                h.addStretch(1)
                self.grid.addWidget(line, r, 1)
                r += 1
            self._fill(row, v)
        self._render_previous(previous_when)
        self.show()

    def _states(self, d: PartDef, v: Optional[PartValue]) -> list[str]:
        """Its states, and a record's state its class no longer offers (kept until changed)."""
        return [*d.states, *([v.state] if v is not None and v.state and v.state not in d.states else [])]

    def _clear(self) -> None:
        while self.grid.count():
            item = self.grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

    def _fill(self, row: _Row, v: Optional[PartValue]) -> None:
        row.state = v.state if v is not None else ""
        row.base = v.base if v is not None else None
        for b in row.chips:
            b.setChecked(b.text() == row.state)
        if row.direction is not None:
            row.direction.setText(_number_text(v.direction) if v is not None else "")
            row.length.setText(_number_text(v.length) if v is not None else "")
        if row.value is not None:
            row.value.setText(_number_text(v.value) if v is not None else "")
        self._render_relative(row)

    def _render_previous(self, when: str) -> None:
        said = [value_text(v, next((d for d in self.defs if d.id == v.part_id or d.name == v.name), None)) for v in self.previous]
        self.previous_label.setText(self.tr("前回 {w} {v}").format(w=when, v="／".join(said)).replace("  ", " ") if said else "")
        self.previous_row.setVisible(bool(said))

    def _render_relative(self, row: _Row) -> None:
        if row.relative is None:
            return
        d = self._number(row.direction)
        row.relative.setText(relative_text(d, self.heading, self.front) if d is not None and self.heading is not None else "")

    # ---- input ---------------------------------------------------------------------------------------

    def _pick(self, row: _Row, state: str) -> None:
        row.state = "" if row.state == state else state
        for b in row.chips:
            b.setChecked(b.text() == row.state)
        self._changed()

    def _typed(self, row: _Row) -> None:
        if row.direction is not None and not row.direction.text().strip():
            row.base = None
        self._render_relative(row)
        self._changed()

    def _changed(self) -> None:
        if self.on_change is not None:
            self.on_change()

    def set_heading(self, heading: Optional[float]) -> None:
        """The thing's 向き changed (typed or measured): the parts' 「船首から…」 again."""
        self.heading = heading
        for row in self.rows.values():
            self._render_relative(row)

    def set_measured(self, part_id: str, direction: float, length: float, base: Optional[tuple[float, float]]) -> None:
        """A part measured on the map (root to tip); `base` its root when it is not the record's place."""
        row = self.rows.get(part_id)
        if row is None or row.direction is None:
            return
        row.direction.setText(_number_text(round(direction % 360, 1)))
        row.length.setText(_number_text(round(length, 1)))
        row.base = base
        self._render_relative(row)
        self._changed()

    def use_previous(self) -> None:
        """「前回と同じ」: each part as the last record says it (a part it says nothing of: none)."""
        by_id = match(self.previous, self.defs)
        for pid, row in self.rows.items():
            self._fill(row, by_id.get(pid))
        self._changed()

    @staticmethod
    def _number(edit: Optional[QLineEdit]) -> Optional[float]:
        if edit is None or not edit.text().strip():
            return None
        try:
            return read_number(edit.text())
        except ValueError:
            return None

    def unreadable(self) -> Optional[tuple[QLineEdit, str]]:
        """A number typed that cannot be read (its box and what to say), else None."""
        for row in self.rows.values():
            for edit, what in ((row.direction, self.tr("向き")), (row.length, self.tr("長さ")), (row.value, row.d.value_name)):
                if edit is None or not edit.text().strip():
                    continue
                try:
                    read_number(edit.text())
                except ValueError:
                    return edit, self.tr("{p}の{w}は数字で入力（「{t}」は読めない）").format(p=row.d.name, w=what, t=edit.text().strip())
        return None

    def values(self) -> list[PartValue]:
        """What is said of the class's parts (those with nothing said left out)."""
        out = []
        for d in self.defs:
            row = self.rows[d.id]
            direction = self._number(row.direction)
            length = self._number(row.length)
            v = PartValue(d.id, d.name, row.state, None if direction is None else direction % 360,
                          length if length is not None and length > 0 else None, self._number(row.value),
                          row.base if direction is not None else None)
            if v.says():
                out.append(v)
        return out

    def said(self) -> bool:
        """Whether the class has parts shown (the form then says them, none too)."""
        return bool(self.defs) and not self.isHidden()
