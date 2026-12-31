"""
「上の分類名も表示」 of 「分類体系の編集」 (tsudo 2026-12-26): a check box a level of the branch (「級」「派生型」), for the levels
whose classes are called with the class above (「〇〇級 改良型(かが)」 for a 派生型 「改良型」: core/obs/thing_title.py), and
a line that shows a class of the branch as it is called with them.
"""
from __future__ import annotations

from typing import Optional, Sequence

from qgis.PyQt.QtCore import pyqtSignal
from qgis.PyQt.QtWidgets import QCheckBox, QLabel, QVBoxLayout, QWidget

from . import theme
from .docks import plain_label, plain_tip
from .flow_layout import FlowLayout


class ParentNameLevels(QWidget):
    """The boxes of the levels typed (the 大分類 has nothing above it), and the example under them."""

    #: A box checked or unchecked by the person.
    changed = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self._row = QWidget()
        self._boxes_layout = FlowLayout(self._row)
        lay.addWidget(self._row)
        self.note = plain_label(QLabel())
        self.note.setWordWrap(True)
        theme.tint(self.note, "color: #57606a;")
        lay.addWidget(self.note)
        self.boxes: list[QCheckBox] = []
        #: The boxes' levels.
        self._names: list[str] = []
        self._levels: list[str] = []
        self._usable = True

    def chosen(self) -> list[str]:
        """The levels checked, from the top."""
        return [name for name, box in zip(self._names, self.boxes) if box.isChecked()]

    def show_for(self, levels: Sequence[str], chosen: Sequence[str], usable: bool = True) -> None:
        """The boxes of a class's levels (`usable` False: shown, not to be changed)."""
        self._levels, self._usable = list(levels), usable
        self._draw(set(chosen))

    def follow(self, levels: Sequence[str]) -> None:
        """The levels typed again: a box stays checked under its name, or in its place when only the name there changed."""
        if list(levels) == self._levels:
            return
        before, checked = self._levels, set(self.chosen())
        same = len(levels) == len(before)
        self._levels = list(levels)
        self._draw({n for i, n in enumerate(levels) if n in checked or same and before[i] in checked and before[i] not in levels})

    def _draw(self, chosen: set) -> None:
        self._boxes_layout.clear()
        self.boxes = []
        self._names = list(dict.fromkeys(self._levels[1:]))
        for name in self._names:
            box = QCheckBox(name.replace("&", "&&"))
            box.setChecked(name in chosen)
            box.setEnabled(self._usable)
            box.setToolTip(plain_tip(self.tr("「{n}」の分類を、上の分類の名前を付けて表示する（通報・地図・報告書・書き出し）。"
                                             "「改良型」のように、それだけでは何の型か判別できない名前の階層に使用").format(n=name)))
            box.toggled.connect(lambda _on: self.changed.emit())
            self._boxes_layout.addWidget(box)
            self.boxes.append(box)
        self._row.setVisible(bool(self.boxes))
