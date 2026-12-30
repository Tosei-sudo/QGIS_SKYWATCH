"""
「記録の確認」 (tsudo 2026-12-05, 観測記録の品質保証; core/obs/reviews.py):
the review queue of the store recorded on, in a window of its own
(観測記録 ▸ 記録の確認…).

- The list: 確認待ち・確認中 (the queue), 自分に差し戻し, 確認済み, or all;
  each row a review (an image × 地域; 外部判読: an image × its system), who
  is reviewed, its state, since when, by whom.
- Chosen: its records, what 点検 said, why it was sent back. A click on a
  record shows it on its image.
- 「確認する」 takes it (確認中); one's own work too, after a warning (it
  is then kept as reviewed by oneself). 「確認済み」 or 「差し戻し」 (why,
  required) with a word on each record (指摘); 「確認をやめる」 puts it
  back in the queue. Those reviewed see what was sent back to them.
- 「記事を引用」 (tsudo 2026-12-30, docs/features/knowledge.md): an article of
  ナレッジ in the 指摘 of the record chosen, else in the reason; those cited
  are links under the records, also for whom it was sent back to.

Taking and deciding is for those who record (`reviews.decide` = 観測記録;
tsudo 2026-12-05: no separate reviewer role), everyone when no role is ticked.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout,
)

from ..core import time_display
from ..core.obs.api import reviews as rv
from .docks import plain_label
from .fit import fit_text
from .knowledge_cite import CiteButton, CitedLine

#: The lists offered.
OPEN, RETURNED, DONE, ALL = "open", "returned", "done", "all"
CHOICES = [(OPEN, "確認待ち・確認中"), (RETURNED, "自分に差し戻し"), (DONE, "確認済み"), (ALL, "すべて")]
#: The rows' colours by state.
STATE_COLORS = {rv.WAITING: "#fef3c7", rv.REVIEWING: "#dbeafe", rv.RETURNED: "#fee2e2", rv.DONE: "#dcfce7"}
FINDING_COLUMN = 4


class ReviewDialog(QDialog):
    def __init__(self, dock, parent=None):
        super().__init__(parent)
        self.dock = dock
        self.setWindowTitle(self.tr("記録の確認"))
        self.setModal(False)
        self.resize(900, 620)
        #: The reviews listed, and the one chosen (as read last).
        self.reviews: list = []
        self.chosen = None
        #: The chosen review's records, in the order of the lower list.
        self.rows: list = []
        #: ナレッジ's articles followed (qgis_io/knowledge_shelf.KnowledgeShelf).
        self._shelf: Any = None
        #: Asked before taking one's own work (tests answer it).
        self.ask_self: Callable[[Any], bool] = self._ask_self
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.which = QComboBox()
        for key, text in CHOICES:
            self.which.addItem(self.tr(text), key)
        self.which.currentIndexChanged.connect(lambda _i: self.reload())
        top.addWidget(plain_label(QLabel(self.tr("表示"))))
        top.addWidget(self.which)
        top.addStretch(1)
        self.reload_button = QPushButton(self.tr("再読み込み"))
        self.reload_button.clicked.connect(self.reload)
        top.addWidget(self.reload_button)
        layout.addLayout(top)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels([self.tr(t) for t in ("対象", "対象者", "状態", "確認待ちから", "確認者")])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        # 対象 takes what is left; the others as wide as what they say (確認待ちから was cut to 「2026-12-05 …」).
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._chosen_changed)
        layout.addWidget(self.table, 2)
        self.detail = plain_label(QLabel())
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        self.records = QTableWidget(0, 5)
        self.records.setHorizontalHeaderLabels([self.tr(t) for t in ("名前", "種別", "活動", "記録者", "指摘")])
        self.records.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.records.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.records.horizontalHeader().setSectionResizeMode(FINDING_COLUMN, QHeaderView.ResizeMode.Stretch)
        self.records.setToolTip(self.tr("クリックでその記録を地図で表示。「指摘」の欄に記録ごとの指摘を書き込み可能（確認中のとき）"))
        self.records.cellClicked.connect(self._record_clicked)
        self.records.itemChanged.connect(lambda _item: self._render_cited())
        layout.addWidget(self.records, 2)
        self.cited_line = CitedLine(self.dock.knowledge_part.port, self)
        layout.addWidget(self.cited_line)
        line = QHBoxLayout()
        self.note_input = QLineEdit()
        self.note_input.setPlaceholderText(self.tr("差し戻しの理由・確認のメモ"))
        self.note_input.textChanged.connect(lambda _text: self._render_cited())
        line.addWidget(self.note_input, 1)
        self.cite_button = CiteButton(self.dock.knowledge_part.port, self._cited_kinds, self.cite)
        self.cite_button.setToolTip(self.tr("ナレッジの記事を、選択した記録の「指摘」に引用（記録の選択がなければ、理由の欄に）"))
        line.addWidget(self.cite_button)
        layout.addLayout(line)
        buttons = QHBoxLayout()
        self.take_button = QPushButton(self.tr("確認する"))
        self.take_button.setToolTip(self.tr("この確認を取る（確認中）。ほかの人は取れなくなる"))
        self.take_button.clicked.connect(self.take)
        self.done_button = QPushButton(self.tr("確認済み"))
        self.done_button.clicked.connect(self.finish)
        self.return_button = QPushButton(self.tr("差し戻し"))
        self.return_button.setToolTip(self.tr("理由を書いて、記録した人に戻す"))
        self.return_button.clicked.connect(self.send_back)
        self.release_button = QPushButton(self.tr("確認をやめる"))
        self.release_button.setToolTip(self.tr("確認待ちに戻す（ほかの人が取得可能）"))
        self.release_button.clicked.connect(self.release)
        self.open_button = QPushButton(self.tr("画像を開く"))
        self.open_button.clicked.connect(self.open_image)
        close = QPushButton(self.tr("閉じる"))
        close.clicked.connect(self.close)
        for b in (self.take_button, self.done_button, self.return_button, self.release_button, self.open_button):
            buttons.addWidget(b)
        buttons.addStretch(1)
        buttons.addWidget(close)
        layout.addLayout(buttons)
        self._render_buttons()
        fit_text(self)

    # ---- reading ------------------------------------------------------------------------------

    def show_again(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()
        self._want_articles()
        self.reload()

    def _book(self):
        book = self.dock.book
        return book if book is not None and book.reviews is not None else None

    def reload(self) -> None:
        book = self._book()
        if book is None:
            self.reviews = []
            self._render()
            self.status.setText(self.tr("この保存先では記録の確認をしない（設定ファイルの observationStores[].reviews）"))
            return
        which = self.which.currentData()
        f = book.reviews.config.fields
        where = {OPEN: f"{f['state']} IN ('{rv.WAITING}','{rv.REVIEWING}')", DONE: f"{f['state']} = '{rv.DONE}'"}.get(which, "1=1")
        self.status.setText(self.tr("読み込み中…"))
        self.dock.do(self.tr("確認の記録の取得"), lambda b: b.reviews.find(where), after=self._loaded,
                     failed=lambda m: self.status.setText(self.tr("読み込み不可: {m}").format(m=m)), read=True)

    def _loaded(self, reviews) -> None:
        rows = list(reviews or [])
        if self.which.currentData() == RETURNED:
            rows = self.dock.book.returned_to(rows, self.dock.my_names()) if self.dock.book is not None else []
        keep = self.chosen.id if self.chosen is not None else None
        self.reviews = rows
        self.status.setText(self.tr("{n} 件").format(n=len(rows)))
        self._render(keep)

    def _render(self, keep: Optional[str] = None) -> None:
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        for r in self.reviews:
            i = self.table.rowCount()
            self.table.insertRow(i)
            since = time_display.text(r.submitted_at) if r.submitted_at else ""
            cells = [r.label, "・".join(r.subjects), r.state + (self.tr("（本人）") if r.self_review else ""), since, r.reviewer]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if r.state in STATE_COLORS:
                    from qgis.PyQt.QtGui import QColor

                    item.setBackground(QColor(STATE_COLORS[r.state]))
                self.table.setItem(i, c, item)
        self.table.blockSignals(False)
        row = next((i for i, r in enumerate(self.reviews) if r.id == keep), None)
        if row is not None:
            self.table.selectRow(row)
        else:
            self.chosen = None
            self._show_records([])
        self._render_buttons()

    def _chosen_changed(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        self.chosen = self.reviews[rows[0].row()] if rows and rows[0].row() < len(self.reviews) else None
        self._render_buttons()
        r = self.chosen
        if r is None:
            self._show_records([])
            return
        ids = list(r.record_ids)
        self.dock.do(self.tr("確認する記録の取得"), lambda b: b.read_ids(ids), after=lambda found, r=r: self._shown(r, found), read=True)

    def _shown(self, review, found) -> None:
        if self.chosen is None or self.chosen.id != review.id:
            return
        self._show_records(list(found or []))

    def _show_records(self, records: list) -> None:
        r = self.chosen
        self.rows = records
        # (The articles cited are looked for once, below, not with each cell put in.)
        self.records.blockSignals(True)
        self.records.setRowCount(0)
        for o in records:
            i = self.records.rowCount()
            self.records.insertRow(i)
            kind = o.kind + (f"（判読: {o.read_kind}）" if o.read_kind and o.read_kind != o.kind else "")
            cells = [o.object_name, kind, o.activity, o.recorded_by or "", (r.findings.get(o.id, "") if r is not None else "")]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text or "")
                if c != FINDING_COLUMN:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.records.setItem(i, c, item)
        self.records.blockSignals(False)
        self.detail.setText(self._detail(r))
        self._render_cited()

    def _detail(self, r) -> str:
        if r is None:
            return ""
        lines = []
        if r.check_notes:
            # (What 点検 keeps already starts 「点検: 」: not said twice.)
            notes = r.check_notes.replace("\n", " / ")
            lines.append(notes if notes.startswith("点検") else self.tr("点検: {n}").format(n=notes))
        if r.note:
            lines.append(self.tr("メモ: {n}").format(n=r.note.replace("\n", " / ")))
        if r.previous:
            lines.append(self.tr("差し戻しのあとの再提出"))
        if r.self_review or (r.state == rv.REVIEWING and r.reviewed_by_self(self.dock.my_names())):
            lines.append(self.tr("注意: 確認される本人による確認"))
        return "\n".join(lines)

    # ---- the articles of ナレッジ cited ---------------------------------------------------------------

    def _want_articles(self) -> None:
        port = self.dock.knowledge_part.port()
        if port is not None and self._shelf is not port.shelf:
            self._shelf = port.shelf
            port.shelf.changed.connect(self._render_cited)
        if port is not None:
            port.shelf.want()
        self.cite_button.setVisible(port is not None)

    def _record_row(self) -> int:
        """The record chosen in the lower list (-1: none)."""
        rows = self.records.selectionModel().selectedRows()
        return rows[0].row() if rows and rows[0].row() < len(self.rows) else -1

    def _cited_kinds(self) -> list:
        """The classes of the record chosen (the one it was read as too), else of all the review's."""
        row = self._record_row()
        return list(dict.fromkeys(k for o in (self.rows[row:row + 1] if row >= 0 else self.rows) for k in (o.kind, o.read_kind) if k))

    def cite(self, text: str) -> None:
        """An article cited: in the 指摘 of the record chosen, else in the reason."""
        item = self.records.item(self._record_row(), FINDING_COLUMN)
        if item is not None:
            item.setText(" ".join(t for t in (item.text().strip(), text) if t))
        else:
            self.note_input.setText(" ".join(t for t in (self.note_input.text().strip(), text) if t))

    def _render_cited(self) -> None:
        """「記事: …」: those cited in the review's words and in what is being written."""
        r = self.chosen
        self.cited_line.show_cited([*((r.note or "", r.check_notes or "") if r is not None else ()), self.note_input.text(), *self.findings().values()])

    # ---- the buttons -----------------------------------------------------------------------------

    def _mine(self, name: str) -> bool:
        from ..core.obs.api import is_mine

        return bool(name) and is_mine(name, self.dock.my_names())

    def _render_buttons(self) -> None:
        r = self.chosen
        decide = self.dock.allows("reviews.decide") if hasattr(self.dock, "allows") else True
        holding = r is not None and r.state == rv.REVIEWING and self._mine(r.reviewer)
        self.take_button.setEnabled(r is not None and decide and r.state == rv.WAITING)
        for b in (self.done_button, self.return_button, self.release_button):
            b.setEnabled(holding)
        self.cite_button.setEnabled(holding)
        self.open_button.setEnabled(r is not None and bool(r.image_id))
        self.records.setEditTriggers(QAbstractItemView.EditTrigger.AllEditTriggers if holding
                                     else QAbstractItemView.EditTrigger.NoEditTriggers)

    def _ask_self(self, review) -> bool:
        answer = QMessageBox.question(
            self, self.tr("記録の確認"),
            self.tr("自分の記録の確認になる。確認者が本人だったことは確認の記録に残る。続けますか？"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def findings(self) -> dict:
        out = {}
        for i, o in enumerate(self.rows):
            item = self.records.item(i, FINDING_COLUMN)
            text = item.text().strip() if item is not None else ""
            if text:
                out[o.id] = text
        return out

    def _act(self, label: str, work: Callable[[Any], Any], done: str) -> None:
        def after(_result) -> None:
            self.status.setText(done)
            self.note_input.clear()
            self.reload()
            try:
                self.dock.render()
            except Exception:  # noqa: BLE001 (the list is drawn again with the next change)
                pass

        self.dock.do(label, work, after=after, failed=lambda m: self.status.setText(self.tr("{l}に失敗: {m}").format(l=label, m=m)))

    def take(self) -> None:
        r = self.chosen
        if r is None:
            return
        own = r.reviewed_by_self(self.dock.my_names())
        if own and not self.ask_self(r):
            return
        self._act(self.tr("確認の開始"), lambda b: b.take_review(r, own), self.tr("確認中: {l}").format(l=r.label))

    def finish(self) -> None:
        r, findings, note = self.chosen, self.findings(), self.note_input.text().strip()
        if r is None:
            return
        self._act(self.tr("確認済み"), lambda b: b.finish_review(r, findings, note), self.tr("確認済み: {l}").format(l=r.label))

    def send_back(self) -> None:
        r, findings, note = self.chosen, self.findings(), self.note_input.text().strip()
        if r is None:
            return
        if not note:
            self.status.setText(self.tr("差し戻しの理由を入力"))
            self.note_input.setFocus()
            return
        self._act(self.tr("差し戻し"), lambda b: b.return_review(r, note, findings), self.tr("差し戻し: {l}").format(l=r.label))

    def release(self) -> None:
        r = self.chosen
        if r is not None:
            self._act(self.tr("確認をやめる"), lambda b: b.release_review(r), self.tr("確認待ちに戻した: {l}").format(l=r.label))

    def open_image(self) -> None:
        """「画像を開く」: the chosen review's image, the map on its first record there (its records not read yet: the image)."""
        r = self.chosen
        if r is None or not r.image_id:
            return
        first = next((o for o in self.rows if o.image_id == r.image_id), None)
        self._show(r.image_id, r.image_name, first)

    def _record_clicked(self, row: int, _col: int) -> None:
        if 0 <= row < len(self.rows):
            o = self.rows[row]
            self._show(o.image_id, o.image_name, o)

    def _show(self, image_id: str, name: str, o) -> None:
        """
        An image of the review gone to, the map on the record `o` (None: the
        image only). An image not open is opened (as 「自分の記録」 does: the
        files of last time, else the catalog, else listed without its file),
        tsudo 2026-12-05 「画像を開く」 only moved the map then. A 担当 with
        one's records not 完了, or a form typed, asks first as ever.
        """
        book = self.dock.book
        if book is None:
            return
        if not image_id or any(e.id == image_id for e in book.images):
            if o is not None:
                self.dock.go_to_record(o, quiet=True)
            elif image_id and (book.current is None or book.current.id != image_id):
                self.dock.images_part.go_to(image_id)
            return
        then = (lambda: self.dock.go_to_record(o, quiet=True)) if o is not None else None
        self.dock.open_image(image_id, name, o.image_time if o is not None else None, then=then)
