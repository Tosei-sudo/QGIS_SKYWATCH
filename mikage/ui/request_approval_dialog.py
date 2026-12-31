"""
「依頼の承認」 (撮像依頼の承認制, tsudo 2026-12-05: 「各組織の現場の末端の人が依頼を
申請して、それぞれのまとめ役が調整承認」): the まとめ役's list of the requests
waiting for them (申請中 in the groups they are まとめ役 of, and those under
them; 差し戻し too when asked), oldest first, with what was asked (新規,
承認後の変更 and the items changed) and how many requests of the same days
overlap each (any group, 有効・申請中: to put together before approving).

The requests are the 「撮像依頼」 dock's (read again with 「最新を取得」); the
log is read for the 変更 column. 承認 takes several at once; 差し戻し… and 却下…
ask one reason for those chosen. 「開く…」 opens a request in the form (to
change it first: 調整, then 承認 there); 「地図で表示」 shows it on the map.
"""
from __future__ import annotations

import math
from typing import Optional

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QBrush, QColor, QStandardItem, QStandardItemModel
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton, QSplitter, QTableView, QVBoxLayout,
    QWidget,
)

from ..core import time_display
from ..core.request.api import (
    APPROVE, NEEDS_REASON, REJECT, REQUEST_PENDING, REQUEST_RETURNED, SEND_BACK, ImagingRequest, asked_text, coordinated,
    jst_day, overlapping, priority_text, waiting_approval,
)
from .docks import plain_label, plain_tip
from .emphasis import emphasize
from .fit import fit_text

COLUMNS = ("チーム", "名前", "依頼者", "申請日時", "期間", "優先度", "種別", "変更", "重なり")
OVERLAP_COLUMNS = ("チーム", "名前", "状態", "期間", "優先度", "種別")


def _period(r: ImagingRequest) -> str:
    if not math.isfinite(r.start) or not math.isfinite(r.end):
        return ""
    return f"{jst_day(r.start):%m/%d}〜{jst_day(r.end):%m/%d}"


def _when(ms: Optional[float]) -> str:
    return time_display.text(ms, "%m/%d %H:%M") if ms else ""


class RequestApprovalDialog(QDialog):
    """The requests waiting for this user's approval, and 承認・差し戻し・却下 of those chosen."""

    def __init__(self, dock, parent=None):
        super().__init__(parent)
        fit_text(self)
        #: The 「撮像依頼」 dock: its requests, groups, saves (`decide`), form and map.
        self.dock = dock
        self.records: list = []
        self.rows: list[ImagingRequest] = []
        self.overlaps: list[ImagingRequest] = []
        #: The reason typed for requests that could not be saved: offered again.
        self.reason = ""
        self.setWindowTitle(self.tr("依頼の承認"))
        self.resize(940, 560)
        self._build()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.returned = QCheckBox(self.tr("差し戻し中も表示"))
        self.returned.setToolTip(self.tr("申請者に差し戻して、再申請を待っている依頼も表示"))
        self.returned.toggled.connect(lambda _on: self.render())
        layout.addWidget(self.returned)
        split = QSplitter(Qt.Orientation.Vertical)
        self.model = QStandardItemModel(self)
        self.table = self._table(self.model)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._chosen())
        self.table.doubleClicked.connect(lambda _i: self.open())
        split.addWidget(self.table)
        lower = QWidget()
        lower_layout = QVBoxLayout(lower)
        lower_layout.setContentsMargins(0, 0, 0, 0)
        self.overlap_label = plain_label(QLabel())
        lower_layout.addWidget(self.overlap_label)
        self.overlap_model = QStandardItemModel(self)
        self.overlap_table = self._table(self.overlap_model)
        self.overlap_table.doubleClicked.connect(lambda i: self.show_on_map(self.overlaps[i.row()]) if 0 <= i.row() < len(self.overlaps) else None)
        lower_layout.addWidget(self.overlap_table)
        split.addWidget(lower)
        split.setSizes([340, 160])
        layout.addWidget(split, 1)
        row = QHBoxLayout()
        self.open_button = QPushButton(self.tr("開く…"))
        self.open_button.setToolTip(self.tr("選択した依頼を入力画面で開く（修正してから承認可能。修正した項目は申請者に表示）"))
        self.open_button.clicked.connect(lambda: self.open())
        self.map_button = QPushButton(self.tr("地図で表示"))
        self.map_button.clicked.connect(lambda: self.show_on_map())
        self.approve_button = emphasize(QPushButton(self.tr("承認")))
        self.approve_button.setToolTip(self.tr("選択した依頼を承認して有効に変更（撮像計画ファイルの出力対象）"))
        self.approve_button.clicked.connect(lambda: self.decide(APPROVE))
        self.return_button = QPushButton(self.tr("差し戻し…"))
        self.return_button.setToolTip(self.tr("理由を付けて申請者に戻す（申請者が修正して再申請）"))
        self.return_button.clicked.connect(lambda: self.decide(SEND_BACK))
        self.reject_button = QPushButton(self.tr("却下…"))
        self.reject_button.setToolTip(self.tr("理由を付けて却下（以降の編集・再申請は不可。行は残る）"))
        self.reject_button.clicked.connect(lambda: self.decide(REJECT))
        for b in (self.open_button, self.map_button, self.approve_button, self.return_button, self.reject_button):
            row.addWidget(b)
        row.addStretch(1)
        self.reload_button = QPushButton(self.tr("最新を取得"))
        self.reload_button.clicked.connect(lambda: self.run())
        row.addWidget(self.reload_button)
        close = QPushButton(self.tr("閉じる"))
        close.clicked.connect(self.close)
        row.addWidget(close)
        layout.addLayout(row)
        self._update_buttons()

    def _table(self, model: QStandardItemModel) -> QTableView:
        t = QTableView()
        t.setModel(model)
        t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        t.verticalHeader().hide()
        t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        t.horizontalHeader().setStretchLastSection(True)
        return t

    # --- Reading ----------------------------------------------------------------------------------

    def run(self) -> None:
        """Reads the ledger again (the dock's) and the log of the requests waiting."""
        if self.dock.store is None:
            self.status.setText(self.tr("撮像依頼の保存先が未設定（管理者に連絡: requestStores）［E703］"))
            return
        self.status.setText(self.tr("依頼を取得中…"))
        self.dock.reload(self._read, lambda m: self.status.setText(self.tr("取得に失敗: {m}").format(m=m)))

    def _read(self) -> None:
        self.render()
        ids = [r.id for r in self.waiting()]

        def got(records):
            try:
                self.records = list(records)
                self.render()
            except RuntimeError:  # closed meanwhile
                pass

        self.dock.read_records(ids, got)

    def waiting(self) -> list[ImagingRequest]:
        statuses = (REQUEST_PENDING, REQUEST_RETURNED) if self.returned.isChecked() else (REQUEST_PENDING,)
        return waiting_approval(self.dock.requests, self.dock.groups, self.dock.user(), statuses) if self.dock.groups else []

    # --- Showing ----------------------------------------------------------------------------------

    def render(self) -> None:
        chosen = {r.id for r in self.selected()}
        self.rows = self.waiting()
        self.model.clear()
        self.model.setHorizontalHeaderLabels([self.tr(c) for c in COLUMNS])
        for r in self.rows:
            n = len(overlapping(r, self.dock.requests))
            cells = [r.group, r.name, r.requester, _when(r.updated), _period(r), priority_text(r.priority), r.kind,
                     asked_text(self.records, r.id), str(n) if n else ""]
            items = [QStandardItem(c) for c in cells]
            if r.status == REQUEST_RETURNED:
                for item in items:
                    item.setForeground(QBrush(QColor("#dc2626")))
                items[1].setToolTip(self.tr("差し戻し中（申請者の出し直し待ち）"))
            items[7].setToolTip(plain_tip(cells[7]))
            items[8].setToolTip(self.tr("同じ時期に範囲が重なる他の依頼（有効・申請中。他のチームも）"))
            self.model.appendRow(items)
        for i, r in enumerate(self.rows):
            if r.id in chosen:
                self.table.selectRow(i)
        if not (self.dock.groups and coordinated(self.dock.groups, self.dock.user())):
            text = self.tr("まとめ役を務めるチームなし（チームのまとめ役は「チーム…」で撮像計画の担当が設定）")
        elif self.rows:
            text = self.tr("承認待ち {n} 件（古い順）。選択して承認・差し戻し・却下。修正してから承認するときは「開く…」").format(n=len(self.rows))
        else:
            text = self.tr("承認待ちの依頼なし")
        if self.dock.store is not None and not self.dock.store.approvals:
            text += self.tr("。承認の記録の表がないため、差し戻し・却下は不可（管理者に連絡: requestStores[].approvals）")
        self.status.setText(text)
        self._chosen()

    def selected(self) -> list[ImagingRequest]:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [self.rows[r] for r in rows if 0 <= r < len(self.rows)]

    def _chosen(self) -> None:
        """The requests that overlap the one chosen (of the same days, any group)."""
        chosen = self.selected()
        self.overlap_model.clear()
        self.overlap_model.setHorizontalHeaderLabels([self.tr(c) for c in OVERLAP_COLUMNS])
        self.overlaps = overlapping(chosen[0], self.dock.requests) if len(chosen) == 1 else []
        for r in self.overlaps:
            self.overlap_model.appendRow([QStandardItem(c) for c in (r.group, r.name, r.status, _period(r), priority_text(r.priority), r.kind)])
        if len(chosen) == 1:
            self.overlap_label.setText(self.tr("「{name}」と同じ時期に範囲が重なる依頼: {n} 件（ダブルクリックで地図に表示）").format(
                name=chosen[0].name, n=len(self.overlaps)) if self.overlaps else self.tr("「{name}」と同じ時期に範囲が重なる依頼なし").format(
                name=chosen[0].name))
        else:
            self.overlap_label.setText(self.tr("依頼を 1 件選択すると、同じ時期に範囲が重なる依頼を表示"))
        self._update_buttons()

    def _update_buttons(self) -> None:
        chosen = self.selected()
        log = self.dock.store is not None and bool(self.dock.store.approvals)
        self.open_button.setEnabled(len(chosen) == 1)
        self.map_button.setEnabled(len(chosen) == 1)
        self.approve_button.setEnabled(bool(chosen))
        for b in (self.return_button, self.reject_button):
            b.setEnabled(bool(chosen) and log)

    # --- Acting -----------------------------------------------------------------------------------

    def open(self) -> None:
        chosen = self.selected()
        if len(chosen) == 1:
            self.dock.edit(request=chosen[0])

    def show_on_map(self, request: Optional[ImagingRequest] = None) -> None:
        r = request or next(iter(self.selected()), None)
        if r is None:
            return
        self.dock.chosen = r
        self.dock.draw()
        self.dock.zoom()

    def ask_reason(self, decision: str, n: int) -> Optional[str]:
        """One reason for the requests chosen (shown to each 申請者); None when not given."""
        from qgis.PyQt.QtWidgets import QInputDialog

        text, ok = QInputDialog.getMultiLineText(self, self.tr("{d}の理由").format(d=decision),
                                                 self.tr("理由（{n} 件の申請者のフォームに表示）").format(n=n), self.reason)
        return text.strip() if ok and text.strip() else None

    def decide(self, decision: str) -> bool:
        chosen = self.selected()
        if not chosen:
            return False
        note = ""
        if decision in NEEDS_REASON:
            note = self.ask_reason(decision, len(chosen))
            if not note:
                self.status.setText(self.tr("{d}の理由を入力").format(d=decision))
                return False
        self.status.setText(self.tr("{n} 件を{d}中…").format(n=len(chosen), d=decision))

        def then(text: str) -> None:
            try:
                self.render()
                still = {r.id for r in self.rows if r.status == REQUEST_PENDING}
                self.reason = note if any(r.id in still for r in chosen) else ""
                self.status.setText(text + "。" + self.status.text())
            except RuntimeError:
                pass

        return self.dock.decide(chosen, decision, note, then)
