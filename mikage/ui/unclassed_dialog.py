"""
「分類なしの記録」 (分類の必須化, tsudo 2026-12-24; 管理 ▸ 閲覧): the records kept before a class was required, thing by
thing over every image, to give each its class. The candidate (core/obs/unclassed.py: the thing's other records, the
class of its name, the known individual, the 対象物 of the same name to merge it into) is taken in one press for the
rows chosen; else a class is chosen by its levels. Nothing changes by itself.

A double click opens the thing's latest record without a class in the form, its image opened first.
"""
from __future__ import annotations

from typing import Callable, Optional

from qgis.PyQt.QtCore import QTimer, Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QDialog, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
    QWidget,
)

from ..core import time_display
from ..core.obs.api import UnclassedThing, kind_of
from . import theme
from .docks import ask_no, plain_label
from .fit import fit_text
from .kind_levels import KindLevels, LevelsScroll
from .list_views import column_menus

#: More rows than this set at once are asked first.
ASK_OVER = 20


class UnclassedDialog(QDialog):
    def __init__(self, dock, parent: Optional[QWidget] = None):
        super().__init__(parent)
        fit_text(self)
        self.dock = dock
        self.setWindowTitle(self.tr("分類なしの記録"))
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.setModal(False)
        self.resize(860, 560)
        #: The things listed, one a row.
        self.things: list[UnclassedThing] = []
        #: The class chosen for the rows chosen ('' none).
        self.kind = ""
        self._asked = 0
        #: The store's book they were read from (another store chosen in the dock since: read again, nothing set).
        self._book = None
        self._build()

    # ---- building ------------------------------------------------------------------------------

    def _build(self) -> None:
        tr = self.tr
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.summary = plain_label(QLabel())
        self.summary.setWordWrap(True)
        row.addWidget(self.summary, 1)
        self.reload_button = self._button(tr("最新を取得"), tr("すべての画像から、分類なしの記録を再検索"), lambda: self.reload())
        row.addWidget(self.reload_button)
        layout.addLayout(row)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels([tr("対象物"), tr("現在の種別"), tr("記録"), tr("画像"), tr("最後の撮像日時"), tr("候補")])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setToolTip(tr("クリックで選択、Ctrl・Shift + クリックで複数。ダブルクリックで画像を開き、記録をフォームで表示"))
        self.table.itemSelectionChanged.connect(self._chosen_changed)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.open_row(r))
        layout.addWidget(self.table, 1)
        self.columns = column_menus("unclassed", self.table, self)

        self.box = QGroupBox(tr("選択した対象物の分類"))
        lay = QVBoxLayout(self.box)
        self.levels = KindLevels()
        self.levels.chosen.connect(self.choose_kind)
        lay.addWidget(LevelsScroll(self.levels))
        layout.addWidget(self.box)

        row = QHBoxLayout()
        self.set_button = self._button("", tr("上で選択した分類を、選択した対象物のすべての記録に設定"), lambda: self.set_kind())
        self.take_button = self._button("", tr("選択した行の「候補」のとおりに、分類を設定（同じ名前の対象物があれば統合）"), lambda: self.take_candidates())
        self.open_button = self._button(tr("開いて確認"), tr("画像を開き（開いていなければ前回のファイルか画像カタログから）、記録をフォームで表示"),
                                        lambda: self.open_row(self.table.currentRow()))
        for b in (self.set_button, self.take_button, self.open_button):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self._button(tr("閉じる"), "", self.close))
        layout.addLayout(row)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        theme.tint(self.status, "color: #555555;")
        layout.addWidget(self.status)
        self._chosen_changed()

    def _button(self, text: str, tip: str, slot: Callable) -> QPushButton:
        b = QPushButton(text)
        b.setToolTip(tip)
        b.setAutoDefault(False)
        b.clicked.connect(lambda _on=False: slot())
        return b

    # ---- what is listed ------------------------------------------------------------------------

    def show_again(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        self.reload()

    def reload(self) -> None:
        """Looks for them again over every image (a shared store: in a task)."""
        book = self._book = self.dock.book
        self._asked += 1
        asked = self._asked
        if book is None:
            self._take([], self.tr("保存先が未設定（管理者に連絡: observationStores）［E703］"))
            return
        self.summary.setText(self.tr("分類なしの記録を検索中…"))

        def done(things) -> None:
            if asked == self._asked and self.dock.book is book:
                self._take(list(things or []))

        def failed(message: str) -> None:
            if asked == self._asked:
                self._take([], self.tr("分類なしの記録の検索に失敗: {m}").format(m=message))

        self.dock.fetch(self.tr("分類なしの記録の検索"), lambda b: b.unclassed_things(), done, failed)

    def _take(self, things: list[UnclassedThing], note: str = "") -> None:
        self.things = things
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(things))
        for r, t in enumerate(things):
            kinds = "・".join(k or self.tr("（なし）") for k in t.kinds)
            for c, text in enumerate((t.name, kinds, str(t.records), str(t.images), time_display.text(t.last), t.candidate)):
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                self.table.setItem(r, c, item)
        self.table.resizeColumnsToContents()
        n = sum(t.records for t in things)
        self.summary.setText(note or (self.tr("分類なし・分類体系にない種別の記録 {n} 件（対象物 {k}、うち候補あり {c}）").format(
            n=n, k=len(things), c=sum(1 for t in things if t.candidate)) if things else self.tr("分類なしの記録なし")))
        self.kind = ""
        self._chosen_changed()

    # ---- the rows chosen -----------------------------------------------------------------------

    def chosen(self) -> list[UnclassedThing]:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [self.things[r] for r in rows if r < len(self.things)]

    def _chosen_changed(self) -> None:
        chosen = self.chosen()
        self._render_levels()
        ready = [t for t in chosen if t.candidate]
        self.set_button.setText(self.tr("選択した {n} 件に設定").format(n=len(chosen)))
        self.set_button.setEnabled(bool(chosen and self.kind))
        self.take_button.setText(self.tr("候補のとおりに設定（{n} 件）").format(n=len(ready)))
        self.take_button.setEnabled(bool(ready))
        self.open_button.setEnabled(len(chosen) == 1)

    def _render_levels(self) -> None:
        book = self.dock.book
        self.box.setEnabled(bool(self.chosen()))
        if book is None:
            self.levels.clear()
            return
        self.levels.render(book.offered_taxonomy(), self.kind)

    def choose_kind(self, path: list) -> None:
        self.kind = kind_of(list(path))
        self._chosen_changed()

    # ---- what is done --------------------------------------------------------------------------

    def _sure(self, n: int, what: str) -> bool:
        if self.dock.book is not self._book:
            self.status.setText(self.tr("保存先が変わったため、一覧を取得し直し"))
            self.reload()
            return False
        return n <= ASK_OVER or ask_no(self, self.tr("分類なしの記録"), what, yes=self.tr("設定"))

    def _done(self, saved) -> None:
        # What the dock says of it, then the list as it is now (the rest).
        self.status.setText(self.dock.status.text())
        if saved is not None:
            QTimer.singleShot(0, self.reload)

    def set_kind(self) -> None:
        """The class chosen set on every record of the things chosen."""
        chosen, kind = self.chosen(), self.kind
        if not chosen or not kind or not self._sure(len(chosen), self.tr("選択した {n} の対象物の記録すべてを「{k}」に変更").format(n=len(chosen), k=kind)):
            return
        kinds = {t.object_id: kind for t in chosen}
        self.dock.do(self.tr("分類の設定"), lambda b: b.class_things(kinds), self._done, failed=self.status.setText)

    def take_candidates(self) -> None:
        """The candidates of the things chosen: their class set, or merged into the 対象物 of the same name."""
        ready = [t for t in self.chosen() if t.candidate]
        if not ready or not self._sure(len(ready), self.tr("選択した {n} の対象物を「候補」のとおりに設定").format(n=len(ready))):
            return
        self.dock.do(self.tr("分類の設定"), lambda b: b.take_candidates(ready), self._done, failed=self.status.setText)

    def open_row(self, row: int) -> None:
        if 0 <= row < len(self.things):
            self.dock.open_record(self.things[row].latest)
