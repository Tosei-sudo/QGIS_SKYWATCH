"""
通知 ▸ チケット (tsudo 2026-12-27): what happened to the tickets one reported, is in charge of or watches (返信・指名・担当・状態・
期限…), from the desk of tickets (core/tickets `notices`, 30 days, 200 at most), newest first; those not read are bold.
Read here is read in 統合データ分析's 「チケット」 too, and the other way round (`notices_read`, `read`).

A double click (「開く」) opens the ticket in 「不具合・要望の連絡」, when that dock is there, else in the browser.

Polled every `POLL_SECONDS` while the 通知 dock is shown (twice that while another tab is chosen or QGIS is not in front).
With the dock closed the plugin asks now and then (`look`, features/tickets.py), so that an answer shows on the toolbar's
「通知」 and in the message bar.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Optional

from qgis.core import Qgis, QgsMessageLog
from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QBrush, QColor, QFont
from qgis.PyQt.QtWidgets import QAbstractItemView, QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget

from ..core import time_display
from ..core.esri import EsriError
from ..qgis_io import qsettings, tickets_io
from ..qgis_io.tasks import run_task
from .docks import plain_label, plain_tip, push_message
from .flow_layout import FlowLayout
from .list_views import column_menus

#: How often the notices are read while the dock is shown (s); the longest wait after polls failing one after another (ms).
POLL_SECONDS = 120
MAX_BACKOFF_MS = 600_000
#: Polls this many times further apart while the list is not looked at.
UNWATCHED_FACTOR = 2
#: The newest notice told in the message bar (ms): those after it are told once, also after QGIS was closed.
TOLD_KEY = "notices/ticketsToldAt"
#: What a notice is about (Notice.kind).
KINDS = {"ASSIGN": "担当", "MENTION": "指名", "COMMENT": "返信", "STATE": "状態", "APPROVAL": "承認", "CREATE": "新規", "CHANGE": "変更", "DUE": "期限"}
COLUMNS = ("日時", "番号", "題名", "できごと", "誰", "内容")


def _what(n: dict[str, Any]) -> str:
    """A notice's text in one line, without what it is about when that stands beside it (「状態」 | 「新規 → 対応中」)."""
    text, about = " ".join((n.get("text") or "").split()), KINDS.get(n.get("kind") or "", "")
    return text[len(about) + 2:] if about and text.startswith(f"{about}: ") else text


class TicketFeed(QWidget):
    #: The number of notices not read.
    unseen_changed = pyqtSignal(int)

    def __init__(self, context, parent=None):
        super().__init__(parent)
        self.context = context
        #: The notices as last read, newest first, and how many of them are not read.
        self.rows: list[dict[str, Any]] = []
        self.unread = 0
        #: The time of the last answer (ms, the desk's clock): 「読んだ」 is up to it.
        self.at = 0
        #: 「すべて既読」 was pressed for those up to this time (an answer asked before it comes after it).
        self._read_to = 0
        #: Opens a ticket (id, number): set by the feature.
        self.open_ticket: Callable[[str, str], Any] = lambda _id, _no: None
        #: Shows the list (the message bar's 「開く」 for several): set by the feature.
        self.open_list: Callable[[], Any] = lambda: None
        #: The message bar (set by the dock), and whether someone looks at the list.
        self.message_bar: Optional[Callable[[], object]] = None
        self.watched: Callable[[], bool] = lambda: True
        self.names: dict[str, str] = {}
        self.active = False
        self._closed = self._polling = self._again = False
        self._failures = 0
        self._polled_at = float("-inf")
        self._generation = 0
        self._task = None

        v = QVBoxLayout(self)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels([self.tr(c) for c in COLUMNS])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.go(r))
        v.addWidget(self.table, 1)
        self.table_columns = column_menus("ticket-feed", self.table, self)
        row = FlowLayout()
        for name, text, tip, slot in (
                ("poll_button", self.tr("最新を取得"), self.tr("チケットの知らせの最新を今すぐ取得"), lambda: self.poll(force=True)),
                ("go_button", self.tr("開く"), self.tr("選んだ行のチケットを開く（ダブルクリックでも）"), lambda: self.go(self.table.currentRow())),
                ("read_button", self.tr("すべて既読"), self.tr("知らせをすべて既読に（ブラウザの「チケット」でも既読になる）"), self.read_all)):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.clicked.connect(lambda _on=False, slot=slot: slot())
            setattr(self, name, button)
            row.addWidget(button)
        v.addLayout(row)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(lambda: self.poll())

    # ---- reading -------------------------------------------------------------------------------------------------

    def usable(self) -> bool:
        return tickets_io.usable(self.context)

    def reset(self) -> None:
        """The settings file read again: the list starts over."""
        self._generation += 1
        self.rows, self.unread, self.at, self._read_to = [], 0, 0, 0
        self._failures = 0
        self._polling = self._again = False
        self.timer.stop()
        self.status.setText("")
        self._render()
        self.unseen_changed.emit(0)
        if self.active:
            QTimer.singleShot(0, lambda: self.poll())

    def set_active(self, on: bool) -> None:
        """Polls while the dock is shown (at once when it shows again); stops while hidden."""
        self.active = on
        if not on:
            self.timer.stop()
        elif not self._polling:
            self.poll()

    def looked_at(self) -> None:
        """The tab is looked at again: read now when the last answer is older than the interval."""
        if self.active and not self._closed and not self._polling and time.monotonic() - self._polled_at > POLL_SECONDS:
            self.poll()

    def poll(self, force: bool = False) -> None:
        if self._closed or not self.usable() or not (force or self.active):
            return
        if self._polling:
            self._again = self._again or force
            return
        self._ask(lambda desk: desk.notices({}))

    def look(self, tick: bool = False) -> None:
        """The plugin's look now and then, also with the dock closed; `tick`: 繰り返し and 自動化 whose time has come run too."""
        if self._closed or not self.usable() or self._polling:
            return

        def ask(desk):
            if tick:
                try:
                    desk.tick({})
                except (EsriError, ValueError) as error:  # (another MIKAGE's turn, or the next; the notices are read all the same)
                    QgsMessageLog.logMessage(f"チケットの繰り返しと自動化の確認に失敗: {error}", "MIKAGE", Qgis.MessageLevel.Info)
            return desk.notices({})

        self._ask(ask, quiet=True)

    def _ask(self, ask: Callable[[Any], dict], quiet: bool = False) -> None:
        self.timer.stop()
        self._polling = True
        self._polled_at = time.monotonic()
        context, generation = self.context, self._generation
        want_names = not self.names

        def work(_task):
            desk = tickets_io.desk_of(context)
            return ask(desk), desk.home({}).get("people") or [] if want_names else None

        def done(answer) -> None:
            if sip.isdeleted(self) or generation != self._generation:
                return
            self._polling = False
            self._failures = 0
            notices, people = answer
            if people is not None:
                self.names = {(p.get("user") or "").casefold(): p.get("name") or p.get("user") or "" for p in people}
            self.take(notices)
            self._after()

        def failed(message: str) -> None:
            if sip.isdeleted(self) or generation != self._generation:
                return
            self._polling = False
            self._failures += 1
            if not quiet or self.active:
                self.status.setText(self.tr("チケットの知らせの取得に失敗: {m}").format(m=message))
            self._after()

        self._task = run_task(self.tr("チケットの知らせの確認"), work, done, failed, hidden=True, made_again=True)

    def _after(self) -> None:
        self._task = None
        again, self._again = self._again, False
        if again:
            self.poll(force=True)
        elif self.active and not self._closed:
            wait = POLL_SECONDS * 1000 * (1 if self.watched() else UNWATCHED_FACTOR)
            self.timer.start(min(MAX_BACKOFF_MS, wait * 2 ** min(self._failures, 5)))

    def take(self, notices: dict[str, Any]) -> None:
        """The desk's answer: the list, its count, and the message bar for those not told yet."""
        self.rows = sorted(notices.get("items") or (), key=lambda n: -(n.get("at") or 0))
        self.at = notices.get("at") or 0
        behind = [n for n in self.rows if n.get("unread") and (n.get("at") or 0) <= self._read_to]
        for n in behind:
            n["unread"] = False
        self._count(None if behind else notices.get("unread"))
        self._render()
        self.status.setText(self.tr("自分の報告・担当・ウォッチしているチケットの知らせ {n} 件（{t} 確認）").format(
            n=len(self.rows), t=time_display.now_text("%H:%M:%S")))
        told = self._told_at()
        new = [n for n in self.rows if n.get("unread") and (n.get("at") or 0) > told]
        if new:
            qsettings.set_pref(TOLD_KEY, f"{max(n.get('at') or 0 for n in new):.0f}")
            if not self.watched():
                self._tell(new)

    def _count(self, unread: Optional[int] = None) -> None:
        self.unread = sum(1 for n in self.rows if n.get("unread")) if unread is None else int(unread)
        self.unseen_changed.emit(self.unread)

    @staticmethod
    def _told_at() -> float:
        try:
            return float(qsettings.pref(TOLD_KEY, "0") or 0)
        except ValueError:
            return 0.0

    def _tell(self, new: list) -> None:
        bar = self.message_bar() if self.message_bar else None
        if bar is None:
            return
        first, one = new[0], len({n["ticket"] for n in new}) == 1
        text = self.line(first) if len(new) == 1 else self.tr("知らせ {n} 件").format(n=len(new))
        item = bar.createMessage(self.tr("チケット"), plain_tip(text))
        button = QPushButton(self.tr("開く"), item)
        button.clicked.connect(lambda _on=False: (self.open_ticket(first["ticket"], first.get("no") or "") if one else self.open_list(),
                                                  bar.popWidget(item)))
        item.layout().addWidget(button)
        push_message(bar, item, Qgis.MessageLevel.Info, 15)

    # ---- the list ------------------------------------------------------------------------------------------------

    def person(self, user: str) -> str:
        return self.names.get((user or "").casefold()) or user or ""

    def line(self, n: dict) -> str:
        """「TKT-000128 観測記録の保存…: 返信 鈴木「桁数を…」」, a notice in a line."""
        who = self.person(n.get("by") or "")
        return " ".join(t for t in (n.get("no") or "", (n.get("title") or "") + ":", self.tr(KINDS.get(n.get("kind") or "", "変更")), who, _what(n)) if t)

    def _render(self) -> None:
        bold = QFont(self.table.font())
        bold.setBold(True)
        late = QBrush(QColor("#dc2626"))
        self.table.setRowCount(len(self.rows))
        for r, n in enumerate(self.rows):
            values = (time_display.text(n.get("at"), "%m/%d %H:%M"), n.get("no") or "", n.get("title") or "",
                      self.tr(KINDS.get(n.get("kind") or "", "変更")), self.person(n.get("by") or ""), _what(n))
            for c, text in enumerate(values):
                item = QTableWidgetItem(text)
                if c in (2, 5) and text:
                    item.setToolTip(plain_tip(text))
                if n.get("unread"):
                    item.setFont(bold)
                if c == 3 and n.get("kind") == "DUE":
                    item.setForeground(late)
                self.table.setItem(r, c, item)
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(2, min(self.table.columnWidth(2), 220))
        self.go_button.setEnabled(bool(self.rows))
        self.read_button.setEnabled(self.unread > 0)

    def go(self, r: int) -> bool:
        """The ticket of a row opened (read by that)."""
        if not 0 <= r < len(self.rows):
            return False
        n = self.rows[r]
        self.open_ticket(n["ticket"], n.get("no") or "")
        return True

    def was_read(self, ticket: str) -> None:
        """A ticket was opened (in the dock): its notices are read."""
        mine = [n for n in self.rows if n["ticket"] == ticket and n.get("unread")]
        for n in mine:
            n["unread"] = False
        if mine:
            self._count()
            self._render()

    def read_all(self) -> None:
        """Every notice so far read, here and in the browser."""
        if not self.usable() or not self.at:
            return
        at, context = self.at, self.context
        self._read_to = at
        for n in self.rows:
            n["unread"] = False
        self._count(0)
        self._render()
        run_task(self.tr("チケットの知らせを既読に"), lambda _task: tickets_io.desk_of(context).notices_read({"at": at}), None,
                 lambda m: None if sip.isdeleted(self) else self.status.setText(self.tr("既読の送信に失敗: {m}").format(m=m)), hidden=True)

    def close_down(self) -> None:
        self._closed = True
        self.timer.stop()
        if self._task is not None:
            try:
                self._task.cancel()
            except RuntimeError:
                pass
