"""
「所属の文字から紐付け…」 (組織台帳, tsudo 2026-11-30: the known individuals'
「所属」 moves to the organisation links; the text is kept): each 所属 written
as text, the individuals that have it, and the organisation of that name
(core/organizations.match_texts: its name, English name or other name,
width and case aside). A line whose organisation is not found (or several
are) gets one chosen, or made with 「新しい組織…」. 「紐付ける」 links the
individuals of the lines ticked as 所属 (出典 「所属の文字から」).
"""
from __future__ import annotations

from typing import Callable, Optional

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QHeaderView, QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ..core.organizations import MEMBER, OrgLink, TextMatch, match_texts
from .docks import name_cancel, plain_label
from .fit import fit_text
from .org_widgets import OrgPickDialog

COLUMNS = ("所属の文字", "個体", "組織")
SOURCE = "所属の文字から"


class AffiliationDialog(QDialog):
    """
    The 所属 texts of the individuals ([(key, label, text)]: key is the
    MEMBER_ID, or "" for one without an id yet, which `give_ids(keys, done,
    failed)` gives first) matched to organisations; `linked` once saved.
    """

    def __init__(self, ledger, members: list, give_ids: Callable[[list, Callable[[dict], None], Callable[[str], None]], None],
                 parent=None, countries: Callable[[], list] = lambda: []):
        super().__init__(parent)
        fit_text(self)
        self.setWindowTitle(self.tr("所属の文字から紐付け"))
        self.resize(620, 420)
        self.ledger = ledger
        self.give_ids = give_ids
        self.countries = countries
        self.linked = 0
        self.lines: list[TextMatch] = match_texts(ledger.book, members) if ledger.book is not None else []
        #: The organisation of each line (its index): found, or chosen here.
        self.orgs: dict[int, str] = {i: m.found.id for i, m in enumerate(self.lines) if m.found is not None}
        layout = QVBoxLayout(self)
        note = plain_label(QLabel(self.tr(
            "既知の個体の「所属」（文字）を、組織台帳の組織への紐付け（関係「所属」）にする。文字はそのまま残る。"
            "名前・英語名・別名が同じ組織を探して入れてある。ないものは「選ぶ…」で選ぶか新しく足す。")))
        note.setWordWrap(True)
        layout.addWidget(note)
        self.table = QTableWidget(len(self.lines), len(COLUMNS))
        self.table.setHorizontalHeaderLabels([self.tr(c) for c in COLUMNS])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for i, m in enumerate(self.lines):
            text = QTableWidgetItem(m.text)
            text.setFlags(text.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            text.setCheckState(Qt.CheckState.Checked if i in self.orgs else Qt.CheckState.Unchecked)
            self.table.setItem(i, 0, text)
            names = "、".join(label for _k, label in m.members[:8]) + (self.tr(" ほか {n} 件").format(n=len(m.members) - 8) if len(m.members) > 8 else "")
            self.table.setItem(i, 1, QTableWidgetItem(self.tr("{n} 件: {names}").format(n=len(m.members), names=names)))
            button = QPushButton()
            button.clicked.connect(lambda _on=False, i=i: self.choose(i))
            self.table.setCellWidget(i, 2, button)
        self.table.resizeColumnToContents(0)
        layout.addWidget(self.table, 1)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.buttons = name_cancel(QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel))
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("紐付ける"))
        self.buttons.accepted.connect(self.save)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.render()
        if not self.lines:
            self.status.setText(self.tr("紐付けていない「所属」の文字はない"))

    def render(self) -> None:
        book = self.ledger.book
        for i, m in enumerate(self.lines):
            button = self.table.cellWidget(i, 2)
            org = self.orgs.get(i)
            if org and book is not None:
                button.setText(book.label(org))
            elif len(m.orgs) > 1:
                button.setText(self.tr("同じ名前が {n} 組織: 選ぶ…").format(n=len(m.orgs)))
            else:
                button.setText(self.tr("選ぶ…（台帳にない）"))
        # The organisation's name in full on its button.
        widest = max((self.table.cellWidget(i, 2).sizeHint().width() for i in range(len(self.lines))), default=0)
        self.table.setColumnWidth(2, max(widest + 8, self.table.horizontalHeader().sectionSizeHint(2)))
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(bool(self.chosen()))

    def choose(self, i: int) -> None:
        picker = OrgPickDialog(self.ledger, self, self.tr("「{t}」の組織").format(t=self.lines[i].text), countries=self.countries)
        picker.search.setText(self.lines[i].text if not self.lines[i].orgs else "")
        if picker.exec() and picker.chosen() is not None:
            self.orgs[i] = picker.chosen().id
            self.table.item(i, 0).setCheckState(Qt.CheckState.Checked)
            self.render()

    def chosen(self) -> list[tuple[TextMatch, str]]:
        """The lines ticked that have an organisation."""
        out = []
        for i, m in enumerate(self.lines):
            item = self.table.item(i, 0)
            if item is not None and item.checkState() == Qt.CheckState.Checked and self.orgs.get(i):
                out.append((m, self.orgs[i]))
        return out

    def save(self) -> None:
        chosen = self.chosen()
        if not chosen:
            return
        self.buttons.setEnabled(False)
        self.status.setText(self.tr("紐付けています…"))
        missing = [key for m, _o in chosen for key, _label in m.members if not _has_id(key)]

        def failed(message: str) -> None:
            self.buttons.setEnabled(True)
            self.status.setText(message)

        def link(ids: dict) -> None:
            links = [OrgLink(org, MEMBER, ids.get(key, key), label=label, kind="所属", source=SOURCE)
                     for m, org in chosen for key, label in m.members if _has_id(ids.get(key, key))]

            def done(saved: list) -> None:
                self.linked = len(saved)
                self.accept()

            self.ledger.save_links(links, done, failed)

        if missing:
            self.give_ids(missing, link, failed)
        else:
            link({})


def _has_id(key: Optional[str]) -> bool:
    """Whether a member key is its MEMBER_ID (the others are 「分類\\0名前」, before one is given)."""
    return bool(key) and "\0" not in key
