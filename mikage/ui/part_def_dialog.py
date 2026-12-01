"""
「可動部の追加・編集」 (分類体系の編集, 2026-12-01; core/obs/parts.py): a movable part of a class: its name, its states
(読点区切り, each with its colour: the default ones in order unless one is chosen), whether its direction and length
are measured (root to tip), and one number with its unit (仰角 °). Only what can be drawn is offered.
"""
from __future__ import annotations

from typing import Optional

from qgis.PyQt.QtGui import QColor, QIcon, QPixmap
from qgis.PyQt.QtWidgets import (
    QCheckBox, QColorDialog, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from ..core.obs.api import DEFAULT_STATE_COLORS, OTHER_STATE_COLOR, PartDef, new_part_id
from .fit import fit_text
from .flow_layout import FlowLayout


def _split(text: str) -> list[str]:
    import re

    return list(dict.fromkeys(w.strip() for w in re.split(r"[,、，\n]", text) if w.strip()))


class PartDefDialog(QDialog):
    """A part added to a class, or one of its parts changed (its id kept)."""

    def __init__(self, part: Optional[PartDef] = None, taken: tuple = (), parent: Optional[QWidget] = None):
        super().__init__(parent)
        fit_text(self)
        self.part = part
        self.taken = set(taken) - ({part.name} if part else set())
        self.setWindowTitle(self.tr("可動部の編集") if part else self.tr("可動部の追加"))
        layout = QVBoxLayout(self)
        note = QLabel(self.tr("この分類（と下位の分類）のモノの動く部分。記録のフォームで、見えたものだけ入力する\n"
                              "（例: クレーン船のブーム＝起立・伏せ・格納／向き・長さ／仰角）"))
        note.setWordWrap(True)
        layout.addWidget(note)
        f = QFormLayout()
        self.name_input = QLineEdit(part.name if part else "")
        self.name_input.setPlaceholderText(self.tr("ブーム"))
        f.addRow(self.tr("名前"), self.name_input)
        self.states_input = QLineEdit("、".join(part.states) if part else "")
        self.states_input.setPlaceholderText(self.tr("起立、伏せ、格納"))
        self.states_input.setToolTip(self.tr("状態の選択肢（読点区切り）。空なら状態は記録しない"))
        self.states_input.textChanged.connect(lambda _t: self._render_colors())
        f.addRow(self.tr("状態"), self.states_input)
        self.colors_box = QWidget()
        self.colors_layout = FlowLayout(self.colors_box)
        f.addRow(self.tr("状態の色"), self.colors_box)
        self.direction_check = QCheckBox(self.tr("向きと長さを記録（地図で 根元 → 先端 をクリック）"))
        self.direction_check.setChecked(bool(part and part.direction))
        f.addRow("", self.direction_check)
        number = QHBoxLayout()
        self.value_input = QLineEdit(part.value_name if part else "")
        self.value_input.setPlaceholderText(self.tr("仰角"))
        self.value_input.setToolTip(self.tr("数値を 1 つ記録するときの名前（空なら記録しない）"))
        self.unit_input = QLineEdit(part.value_unit if part else "")
        self.unit_input.setPlaceholderText("°")
        self.unit_input.setMaximumWidth(self.fontMetrics().horizontalAdvance("0") * 8)
        number.addWidget(self.value_input, 1)
        number.addWidget(QLabel(self.tr("単位")))
        number.addWidget(self.unit_input)
        f.addRow(self.tr("数値"), number)
        layout.addLayout(f)
        self.problem = QLabel()
        self.problem.setStyleSheet("color: #b91c1c;")
        self.problem.hide()
        layout.addWidget(self.problem)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        #: Each state's colour chosen here ('' the default of its place).
        self.colors: dict[str, str] = {s: c for s, c in zip(part.states, part.colors) if c} if part else {}
        self._render_colors()

    def _render_colors(self) -> None:
        self.colors_layout.clear()
        states = _split(self.states_input.text())
        if not states:
            self.colors_layout.addWidget(QLabel(self.tr("（状態なし）")))
            return
        for i, s in enumerate(states):
            color = self.colors.get(s) or (DEFAULT_STATE_COLORS[i] if i < len(DEFAULT_STATE_COLORS) else OTHER_STATE_COLOR)
            b = QPushButton(s)
            b.setToolTip(self.tr("「{s}」の色（地図の線・推移の帯）。クリックで変更").format(s=s))
            swatch = QPixmap(12, 12)
            swatch.fill(QColor(color))
            b.setIcon(QIcon(swatch))
            b.clicked.connect(lambda _on=False, s=s, color=color: self._pick_color(s, color))
            self.colors_layout.addWidget(b)

    def _pick_color(self, state: str, color: str) -> None:
        chosen = QColorDialog.getColor(QColor(color), self, self.tr("「{s}」の色").format(s=state))
        if chosen.isValid():
            self.colors[state] = chosen.name()
            self._render_colors()

    def result_part(self) -> Optional[PartDef]:
        """The part as typed (its id kept, a new one's made), None when it has no name."""
        name = self.name_input.text().strip()
        if not name:
            return None
        states = tuple(_split(self.states_input.text()))
        colors = tuple(self.colors.get(s, "") for s in states)
        return PartDef(name=name[:100], id=self.part.id if self.part and self.part.id else new_part_id(), states=states,
                       colors=colors if any(colors) else (), direction=self.direction_check.isChecked(),
                       value_name=self.value_input.text().strip()[:50], value_unit=self.unit_input.text().strip()[:20])

    def _accept(self) -> None:
        part = self.result_part()
        problem = ""
        if part is None:
            problem = self.tr("名前を入力")
        elif part.name in self.taken:
            problem = self.tr("「{n}」はこの分類にもうある").format(n=part.name)
        elif not part.records():
            problem = self.tr("状態・向き・数値のどれかを入力")
        if problem:
            self.problem.setText(problem)
            self.problem.show()
            return
        self.accept()
