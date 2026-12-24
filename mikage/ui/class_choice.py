"""
A class of the classification to choose from (分類の必須化, tsudo 2026-12-24: 「分類の選択は必須に」): a drop-down of all
the classes, narrowed by what is typed; the window that asks which class each of an AI model's own class names
(「ship」) is, before its results are recorded; and the one that asks which class the records of a 大分類 deleted go to.
"""
from __future__ import annotations

from typing import Optional, Sequence

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QLabel, QVBoxLayout, QWidget

from ..core.obs.api import kind_of
from .docks import name_cancel
from .fit import fit_text
from .kind_levels import KindLevels, LevelsScroll
from .pick_list import SearchCombo


def class_combo(taxa: Sequence, blank: str, chosen: str = "", parent: Optional[QWidget] = None) -> SearchCombo:
    """All the classes in a drop-down (typed to narrow it), `blank` first for none of them."""
    combo = SearchCombo("", parent)
    combo.addItem(blank, "")
    for t in taxa:
        combo.addItem(kind_of(t.path), kind_of(t.path))
    combo.setCurrentIndex(max(0, combo.findData(chosen)))
    combo.setMinimumContentsLength(18)
    return combo


class ClassNamesDialog(QDialog):
    """Which class each name (with how many results have it) is; one left blank is left out."""

    def __init__(self, names: Sequence[tuple[str, int]], taxa: Sequence, parent: Optional[QWidget] = None):
        super().__init__(parent)
        fit_text(self)
        self.setWindowTitle(self.tr("分類の選択"))
        lay = QVBoxLayout(self)
        head = QLabel(self.tr("分類体系にないクラス。どの分類として記録するか選択（大分類だけでも可）"))
        head.setWordWrap(True)
        lay.addWidget(head)
        form = QFormLayout()
        self.combos: dict[str, SearchCombo] = {}
        for name, count in names:
            label = QLabel(self.tr("{name}（{n} 件）").format(name=name or self.tr("クラスなし"), n=count))
            label.setTextFormat(Qt.TextFormat.PlainText)
            self.combos[name] = class_combo(taxa, self.tr("（取り込まない）"), parent=self)
            form.addRow(label, self.combos[name])
        lay.addLayout(form)
        lay.addStretch(1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        name_cancel(self.buttons)
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("取り込み"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)

    def chosen(self) -> dict[str, str]:
        """The classes chosen, by name."""
        return {name: combo.currentData() for name, combo in self.combos.items() if combo.currentData()}


class ClassPickDialog(QDialog):
    """One class chosen by its levels (大分類 alone too), for what `text` says."""

    def __init__(self, title: str, text: str, taxa: Sequence, yes: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        fit_text(self)
        self.setWindowTitle(title)
        self.kind = ""
        self._taxa = list(taxa)
        lay = QVBoxLayout(self)
        head = QLabel(text)
        head.setTextFormat(Qt.TextFormat.PlainText)
        head.setWordWrap(True)
        lay.addWidget(head)
        self.levels = KindLevels()
        self.levels.chosen.connect(self.choose)
        lay.addWidget(LevelsScroll(self.levels))
        lay.addStretch(1)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        name_cancel(self.buttons)
        self.go = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.go.setText(yes)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self.choose([])
        self.resize(max(self.sizeHint().width(), 440), self.sizeHint().height())

    def choose(self, path: Sequence[str]) -> None:
        self.kind = kind_of(list(path))
        self.levels.render(self._taxa, self.kind)
        self.go.setEnabled(bool(self.kind))


def ask_class(parent: Optional[QWidget], title: str, text: str, taxa: Sequence, yes: str) -> str:
    """Asks for one class: its kind, '' when cancelled."""
    dialog = ClassPickDialog(title, text, taxa, yes, parent)
    return dialog.kind if dialog.exec() else ""


def ask_class_names(parent: Optional[QWidget], names: Sequence[tuple[str, int]], taxa: Sequence) -> Optional[dict[str, str]]:
    """Asks which class each name is: the classes by name (one not chosen is not in it), None when cancelled."""
    dialog = ClassNamesDialog(names, taxa, parent)
    return dialog.chosen() if dialog.exec() else None
