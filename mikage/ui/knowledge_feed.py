"""
通知 ▸ ナレッジ (docs/features/knowledge.md 「通知」): what waits for one in ナレッジ, from the desk of articles (core/knowledge
`notices`): 承認待ち (to its 管理人), one's own 差し戻し and 承認されて公開, and articles past their 見直しの時期. They are made from the
tables each time and go when they are done, so nothing is marked as read there: those not yet looked at in this QGIS are bold and
counted (their ids kept, so that what came while QGIS was closed is new at the next start).

A double click (「開く」) opens the article in 統合データ分析's 「ナレッジ」, where it is approved, written again or checked. When it
is asked: ui/polled_feed.py, and with the dock closed features/knowledge.py.
"""
from __future__ import annotations

from typing import Any, Callable

from qgis.PyQt.QtGui import QBrush, QColor, QFont
from qgis.PyQt.QtWidgets import QTableWidgetItem

from ..core import edition, time_display
from ..qgis_io import knowledge_io, qsettings, training_io
from .docks import plain_tip
from .polled_feed import PolledFeed

#: The notices looked at, and those told in the message bar (their ids, of those there still are).
SEEN_KEY, TOLD_KEY = "notices/knowledgeSeen", "notices/knowledgeTold"
#: What a notice is about.
KINDS = {"WAITING": "承認待ち", "RETURNED": "差し戻し", "APPROVED": "承認されて公開", "REVIEW": "見直しの時期"}


def _kept(key: str) -> frozenset:
    return frozenset(filter(None, str(qsettings.pref(key, "") or "").split("|")))


class KnowledgeFeed(PolledFeed):
    NAME = "knowledge-feed"
    WHAT = "ナレッジの知らせ"
    COLUMNS = ("日時", "できごと", "記事", "誰", "内容")

    def __init__(self, context, parent=None):
        super().__init__(context, parent)
        #: Whether the roles in use have 「knowledge.manage」, and what opens an article (its id): set by the feature.
        self.manages: Callable[[], bool] = lambda: False
        self.open_article: Callable[[str], Any] = lambda _id: None
        #: The ids of those not looked at before the last answer (bold).
        self.new: frozenset = frozenset()
        self._answered = False
        self.go_button = self.button(self.tr("開く"), self.tr("選んだ行の記事をブラウザの「ナレッジ」で開く（ダブルクリックでも）"),
                                     lambda: self.go(self.table.currentRow()))

    # ---- reading -------------------------------------------------------------------------------------------------

    def usable(self) -> bool:
        """(Not while practising: the sample's articles wait for nobody.)"""
        return knowledge_io.usable(self.context) and not edition.training_only() and training_io.active() is None

    def forget(self) -> None:
        super().forget()
        self.new, self._answered = frozenset(), False

    def question(self) -> Callable[[], Any]:
        context, manager = self.context, self.manages()

        def ask():
            desk = knowledge_io.desk_of(context, manager)
            items, people = desk.notices()["items"], desk.people()
            return [{**n, "who": people.name(n["by"]) if n["by"] else ""} for n in items]

        return ask

    def take(self, answer: Any) -> None:
        """The desk's answer: the list, those not looked at yet, and the message bar for those not told yet."""
        self.rows, self._answered = answer, True
        ids = [n["id"] for n in self.rows]
        self.new = frozenset(ids) - _kept(SEEN_KEY)
        self.render_rows()
        self.status.setText(self.tr("自分が見る記事 {n} 件（{t} 確認）。用が済むと一覧から消える").format(n=len(ids), t=time_display.now_text("%H:%M:%S")))
        told = _kept(TOLD_KEY)
        if told != frozenset(ids):
            qsettings.set_pref(TOLD_KEY, "|".join(ids))
        if self.watched():
            self.seen()
            return
        self.count(len(self.new))
        fresh = [n for n in self.rows if n["id"] in self.new - told]
        if fresh:
            one = len({n["article"] for n in fresh}) == 1
            self.tell(self.tr("ナレッジ"), self.line(fresh[0]) if len(fresh) == 1 else self.tr("知らせ {n} 件").format(n=len(fresh)),
                      (lambda: self.open_article(fresh[0]["article"])) if one else lambda: self.open_list())

    def seen(self) -> None:
        """The list looked at: none counted any more (those that were new stay bold until the next answer)."""
        if not self._answered:
            return
        ids = [n["id"] for n in self.rows]
        if _kept(SEEN_KEY) != frozenset(ids):
            qsettings.set_pref(SEEN_KEY, "|".join(ids))
        self.count(0)

    # ---- the list ------------------------------------------------------------------------------------------------

    def what(self, n: dict) -> str:
        """A notice's text in one line, without what it is about (「差し戻し」 | 「表の 2 行目の出典を足す」)."""
        text, about = " ".join((n.get("text") or "").split()), KINDS.get(n["kind"], "")
        return text[len(about):].lstrip(": ") if about and text.startswith(about) else text

    def line(self, n: dict) -> str:
        """「コンテナ船と貨物船の見分け方: 差し戻し 鈴木 表の 2 行目の…」, a notice in a line."""
        return " ".join(t for t in (f"{n['title']}:", self.tr(KINDS.get(n["kind"], "知らせ")), n["who"], self.what(n)) if t)

    def render_rows(self) -> None:
        bold = QFont(self.table.font())
        bold.setBold(True)
        back = QBrush(QColor("#dc2626"))
        self.table.setRowCount(len(self.rows))
        for r, n in enumerate(self.rows):
            for c, text in enumerate((time_display.text(n["at"], "%m/%d %H:%M"), self.tr(KINDS.get(n["kind"], "知らせ")), n["title"], n["who"], self.what(n))):
                item = QTableWidgetItem(text)
                if c in (2, 4) and text:
                    item.setToolTip(plain_tip(text))
                if n["id"] in self.new:
                    item.setFont(bold)
                if c == 1 and n["kind"] == "RETURNED":
                    item.setForeground(back)
                self.table.setItem(r, c, item)
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(2, min(self.table.columnWidth(2), 260))
        self.go_button.setEnabled(bool(self.rows))

    def go(self, r: int) -> bool:
        if not 0 <= r < len(self.rows):
            return False
        self.open_article(self.rows[r]["article"])
        return True
