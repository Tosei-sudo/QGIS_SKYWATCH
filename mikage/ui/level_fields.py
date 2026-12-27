"""
機密区分 on a form (core/classification.py): the level to choose, from what the thing has by itself (its image's, its
table's) up, and the kinds of information as boxes to tick, those it has by itself ticked and not to be taken away
(tsudo 2026-12-24 「秘密の営業情報と、秘密の技術情報」; a person raises and adds only). For 観測記録 and 参考情報.
"""
from __future__ import annotations

from typing import Optional

from qgis.PyQt.QtCore import QObject, Qt, pyqtSignal
from qgis.PyQt.QtWidgets import QCheckBox, QComboBox, QWidget

from ..core import classification
from ..qgis_io.closing import delete_later
from . import theme
from .docks import plain_tip
from .flow_layout import FlowLayout


class LevelFields(QObject):
    """The two inputs of a form, each put in a row of it: `select` (the level) and `checks` (the kinds of information)."""

    #: Something chosen by the person.
    changed = pyqtSignal()

    def __init__(self, parent: QWidget, tip: str):
        super().__init__(parent)
        self.tip = tip
        self.select = QComboBox()
        self.select.currentIndexChanged.connect(self._changed)
        self.checks = QWidget()
        self._row = FlowLayout(self.checks)
        self._row.setContentsMargins(0, 0, 0, 0)
        #: By what the column holds (Category.value).
        self.boxes: dict[str, QCheckBox] = {}
        self._opened = ""
        self._filling = False

    def fill(self, floor: str, own: str = "", categories: bool = True, most: str = "") -> None:
        """
        The levels from `floor` (the 区分 it has by itself) up and the kinds of information, `own` (what it has now) chosen;
        `categories`: the store keeps them; `most`: the highest level that may be chosen ("": any).
        """
        s = classification.current()
        least = s.named(floor)
        now = classification.highest([least, s.named(own)])
        self._filling = True
        self.select.clear()
        top = s.find(most)
        for v in s.levels[least.rank if least is not None else 0:]:
            if top is not None and v.rank > max(top.rank, now.rank if now is not None else 0):
                break
            self.select.addItem(v.name, v.value)
            self.select.setItemData(self.select.count() - 1, plain_tip(classification.Marking(v).line), Qt.ItemDataRole.ToolTipRole)
        self.select.setCurrentIndex(max(0, self.select.findData(now.level.value) if now is not None else 0))
        while self._row.count():
            delete_later(self._row.takeAt(0).widget())
        self.boxes = {}
        held = {c.value for c in least.categories} if least is not None else set()
        there = now.categories if now is not None else ()
        for c in dict.fromkeys([*s.categories, *there]) if categories else ():
            box = QCheckBox(c.name)
            box.setChecked(c in there)
            box.setEnabled(c.value not in held)
            if c.value in held:
                box.setToolTip(plain_tip(self.tr("画像か表の区分から。外すことは不可")))
            box.toggled.connect(self._changed)
            self._row.addWidget(box)
            self.boxes[c.value] = box
        self._filling = False
        self._opened = self.value()
        self._render()

    def clear(self) -> None:
        self._filling = True
        self.select.clear()
        for box in self.boxes.values():
            box.setChecked(False)
        self._filling = False
        self._opened = ""

    def value(self) -> str:
        """What is chosen, as a thing keeps it (`classification.join`)."""
        return classification.join(self.select.currentData() or "", ",".join(v for v, box in self.boxes.items() if box.isChecked()))

    def said(self) -> str:
        """What was chosen by hand ('' : left as the form opened)."""
        value = self.value()
        return "" if value == self._opened else value

    def choose(self, value: str) -> None:
        """A 区分 said before (a form opened again), as far as it may still be chosen."""
        said = classification.current().named(value)
        if said is None:
            return
        i = self.select.findData(said.level.value)
        if i >= 0:
            self.select.setCurrentIndex(i)
        chosen = {c.value for c in said.categories}
        for v, box in self.boxes.items():
            if box.isEnabled():
                box.setChecked(v in chosen)

    def raised(self) -> bool:
        """Whether it is above what the thing has by itself."""
        return self.select.currentIndex() > 0 or any(box.isEnabled() and box.isChecked() for box in self.boxes.values())

    def _changed(self, *_args) -> None:
        if not self._filling:
            self._render()
            self.changed.emit()

    def _render(self) -> None:
        now = classification.current().named(self.select.currentData())
        self.select.setToolTip(plain_tip(f"{now.line}\n{self.tip}" if now is not None else self.tip))
        theme.tint(self.select, f"QComboBox {{ border-left: 4px solid {now.color}; }}" if now is not None and now.shown else "")
