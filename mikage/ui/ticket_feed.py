"""
通知 ▸ チケット (tsudo 2026-12-27): what happened to the tickets one reported, is in charge of or watches (返信・指名・担当・状態・
期限…), and what others were told to know of (新しいチケット, a 自動化's 「知らせる」: TBL_NOTICE, 2026-12-28), from the desk of tickets (core/tickets `notices`, 30 days, 200 at most), newest first; those not read are bold.
Read here is read in 統合データ分析's 「チケット」 too, and the other way round (`notices_read`, `read`).

A double click (「開く」) opens the ticket in 「不具合・要望の連絡」, when that dock is there, else in the browser. When it is
asked: ui/polled_feed.py, and with the dock closed features/tickets.py.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from qgis.PyQt import sip
from qgis.PyQt.QtGui import QBrush, QColor, QFont
from qgis.PyQt.QtWidgets import QTableWidgetItem

from ..core import time_display
from ..qgis_io import qsettings, tickets_io
from ..qgis_io.tasks import run_task
from .docks import plain_tip
from .polled_feed import PolledFeed

#: The newest notice told in the message bar (ms): those after it are told once, also after QGIS was closed.
TOLD_KEY = "notices/ticketsToldAt"
#: What a notice is about (Notice.kind).
KINDS = {"ASSIGN": "担当", "MENTION": "指名", "COMMENT": "返信", "STATE": "状態", "APPROVAL": "承認", "CREATE": "新規", "CHANGE": "変更", "DUE": "期限", "RULE": "知らせ"}


def _what(n: dict[str, Any]) -> str:
    """A notice's text in one line, without what it is about when that stands beside it (「状態」 | 「新規 → 対応中」)."""
    text, about = " ".join((n.get("text") or "").split()), KINDS.get(n.get("kind") or "", "")
    return text[len(about) + 2:] if about and text.startswith(f"{about}: ") else text


class TicketFeed(PolledFeed):
    NAME = "ticket-feed"
    WHAT = "チケットの知らせ"
    COLUMNS = ("日時", "番号", "題名", "できごと", "誰", "内容")

    def __init__(self, context, parent=None):
        super().__init__(context, parent)
        #: The time of the last answer (ms, the desk's clock): 「読んだ」 is up to it.
        self.at = 0
        #: 「すべて既読」 was pressed for those up to this time (an answer asked before it comes after it).
        self._read_to = 0
        #: Opens a ticket (id, number): set by the feature.
        self.open_ticket: Callable[[str, str], Any] = lambda _id, _no: None
        self.names: dict[str, str] = {}
        self.go_button = self.button(self.tr("開く"), self.tr("選んだ行のチケットを開く（ダブルクリックでも）"), lambda: self.go(self.table.currentRow()))
        self.read_button = self.button(self.tr("すべて既読"), self.tr("知らせをすべて既読に（ブラウザの「チケット」でも既読になる）"), self.read_all)

    # ---- reading -------------------------------------------------------------------------------------------------

    def usable(self) -> bool:
        return tickets_io.usable(self.context)

    def forget(self) -> None:
        super().forget()
        self.at = self._read_to = 0

    def question(self) -> Callable[[], Any]:
        context, want_names = self.context, not self.names

        def ask():
            desk = tickets_io.desk_of(context)
            return desk.notices({}), desk.home({}).get("people") or [] if want_names else None

        return ask

    def take(self, answer: Any) -> None:
        """The desk's answer: the list, its count, and the message bar for those not told yet."""
        notices, people = answer
        if people is not None:
            self.names = {(p.get("user") or "").casefold(): p.get("name") or p.get("user") or "" for p in people}
        self.rows = sorted(notices.get("items") or (), key=lambda n: -(n.get("at") or 0))
        self.at = notices.get("at") or 0
        behind = [n for n in self.rows if n.get("unread") and (n.get("at") or 0) <= self._read_to]
        for n in behind:
            n["unread"] = False
        self._count(None if behind else notices.get("unread"))
        self.render_rows()
        said = self.tr("自分あてのチケットの知らせ {n} 件（{t} 確認）").format(n=len(self.rows), t=time_display.now_text("%H:%M:%S"))
        self.status.setText("\n".join(x for x in (said, notices.get("problem") or "") if x))
        told = self._told_at()
        new = [n for n in self.rows if n.get("unread") and (n.get("at") or 0) > told]
        if new:
            qsettings.set_pref(TOLD_KEY, f"{max(n.get('at') or 0 for n in new):.0f}")
            if not self.watched():
                self._tell(new)

    def _count(self, unread: Optional[int] = None) -> None:
        self.count(sum(1 for n in self.rows if n.get("unread")) if unread is None else int(unread))

    @staticmethod
    def _told_at() -> float:
        try:
            return float(qsettings.pref(TOLD_KEY, "0") or 0)
        except ValueError:
            return 0.0

    def _tell(self, new: list) -> None:
        first, one = new[0], len({n["ticket"] for n in new}) == 1
        self.tell(self.tr("チケット"), self.line(first) if len(new) == 1 else self.tr("知らせ {n} 件").format(n=len(new)),
                  (lambda: self.open_ticket(first["ticket"], first.get("no") or "")) if one else lambda: self.open_list())

    # ---- the list ------------------------------------------------------------------------------------------------

    def person(self, user: str) -> str:
        return self.names.get((user or "").casefold()) or user or ""

    def line(self, n: dict) -> str:
        """「TKT-000128 観測記録の保存…: 返信 鈴木「桁数を…」」, a notice in a line."""
        who = self.person(n.get("by") or "")
        return " ".join(t for t in (n.get("no") or "", (n.get("title") or "") + ":", self.tr(KINDS.get(n.get("kind") or "", "変更")), who, _what(n)) if t)

    def render_rows(self) -> None:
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

    def has_unread(self, ticket: str) -> bool:
        return any(n["ticket"] == ticket and n.get("unread") for n in self.rows)

    def was_read(self, ticket: str) -> None:
        """A ticket was opened (in the dock): its notices are read."""
        mine = [n for n in self.rows if n["ticket"] == ticket and n.get("unread")]
        for n in mine:
            n["unread"] = False
        if mine:
            self._count()
            self.render_rows()

    def read_all(self) -> None:
        """Every notice so far read, here and in the browser."""
        if not self.usable() or not self.at:
            return
        at, context = self.at, self.context
        self._read_to = at
        for n in self.rows:
            n["unread"] = False
        self._count(0)
        self.render_rows()
        run_task(self.tr("チケットの知らせを既読に"), lambda _task: tickets_io.desk_of(context).notices_read({"at": at}), None,
                 lambda m: None if sip.isdeleted(self) else self.status.setText(self.tr("既読の送信に失敗: {m}").format(m=m)), hidden=True)
