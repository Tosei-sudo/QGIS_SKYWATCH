"""
A tab of 通知 that is a list of what one is to know, asked of a desk (通知 ▸ チケット: ui/ticket_feed.py, 通知 ▸ ナレッジ:
ui/knowledge_feed.py): the table and its row of buttons, when it is asked again, and the line in the message bar.

Polled every `POLL_SECONDS` while the 通知 dock is shown (twice that while another tab is chosen or QGIS is not in front); a
poll that fails waits longer before the next. With the dock closed the feature asks now and then (`look`), so that what is new
shows on the toolbar's 「通知」 and in the message bar.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Optional

from qgis.core import Qgis
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QTimer, pyqtSignal
from qgis.PyQt.QtWidgets import QAbstractItemView, QLabel, QPushButton, QTableWidget, QVBoxLayout, QWidget

from ..qgis_io.tasks import run_task
from .docks import plain_label, plain_tip, push_message
from .flow_layout import FlowLayout
from .list_views import column_menus

#: How often the notices are read while the dock is shown (s); the longest wait after polls failing one after another (ms).
POLL_SECONDS = 120
MAX_BACKOFF_MS = 600_000
#: Polls this many times further apart while the list is not looked at.
UNWATCHED_FACTOR = 2


class PolledFeed(QWidget):
    """What each tab says: `NAME` (its columns kept under it), `WHAT` (what is asked for, as told), `COLUMNS`, and the methods below."""

    #: The number of notices not read.
    unseen_changed = pyqtSignal(int)

    NAME = ""
    WHAT = ""
    COLUMNS: tuple[str, ...] = ()

    def __init__(self, context, parent=None):
        super().__init__(parent)
        self.context = context
        #: The notices as last read, newest first, and how many of them are not read.
        self.rows: list[dict[str, Any]] = []
        self.unread = 0
        #: Shows the list (the message bar's 「開く」 for several): set by the feature.
        self.open_list: Callable[[], Any] = lambda: None
        #: The message bar (set by the dock), and whether someone looks at the list.
        self.message_bar: Optional[Callable[[], object]] = None
        self.watched: Callable[[], bool] = lambda: True
        self.active = False
        self._closed = self._polling = self._again = False
        self._failures = 0
        self._polled_at = float("-inf")
        self._generation = 0
        self._task = None

        v = QVBoxLayout(self)
        self.table = QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels([self.tr(c) for c in self.COLUMNS])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.go(r))
        v.addWidget(self.table, 1)
        self.table_columns = column_menus(self.NAME, self.table, self)
        self.buttons = FlowLayout()
        v.addLayout(self.buttons)
        self.poll_button = self.button(self.tr("最新を取得"), self.tr("{what}の最新を今すぐ取得").format(what=self.WHAT), lambda: self.poll(force=True))
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(lambda: self.poll())

    def button(self, text: str, tip: str, slot: Callable[[], Any]) -> QPushButton:
        """A button under the list."""
        button = QPushButton(text)
        button.setToolTip(tip)
        button.clicked.connect(lambda _on=False: slot())
        self.buttons.addWidget(button)
        return button

    # ---- each tab's own ------------------------------------------------------------------------------------------

    def usable(self) -> bool:
        """Whether the settings file has what it asks."""
        raise NotImplementedError

    def question(self) -> Callable[[], Any]:
        """What asks the desk, called in a task (what it takes from the screen is taken here, on the main thread)."""
        raise NotImplementedError

    def take(self, answer: Any) -> None:
        """The answer, on the main thread: the list, its count and what is told."""
        raise NotImplementedError

    def go(self, r: int) -> bool:
        """A row opened (a double click, 「開く」)."""
        raise NotImplementedError

    def row_meant(self) -> int:
        """The row 「開く」 opens: the one chosen, else the top one (with one notice in the list nobody chooses it first)."""
        return max(0, self.table.currentRow())

    def forget(self) -> None:
        """The list starts over (the settings file read again)."""
        self.rows, self.unread = [], 0

    def render_rows(self) -> None:
        """The table as `rows` are."""
        raise NotImplementedError

    # ---- reading -------------------------------------------------------------------------------------------------

    def reset(self) -> None:
        """The settings file read again: the list starts over."""
        self._generation += 1
        self.forget()
        self._failures = 0
        self._polling = self._again = False
        self.timer.stop()
        self.status.setText("")
        self.render_rows()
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
        self._ask()

    def look(self) -> None:
        """The plugin's look now and then, also with the dock closed."""
        if self._closed or not self.usable() or self._polling:
            return
        self._ask(quiet=True)

    def _ask(self, quiet: bool = False) -> None:
        self.timer.stop()
        self._polling = True
        self._polled_at = time.monotonic()
        generation, ask = self._generation, self.question()

        def done(answer) -> None:
            if sip.isdeleted(self) or generation != self._generation:
                return
            self._polling = False
            self._failures = 0
            self.take(answer)
            self._after()

        def failed(message: str) -> None:
            if sip.isdeleted(self) or generation != self._generation:
                return
            self._polling = False
            self._failures += 1
            if not quiet or self.active:
                self.status.setText(self.tr("{what}の取得に失敗: {m}").format(what=self.WHAT, m=message))
            self._after()

        self._task = run_task(self.tr("{what}の確認").format(what=self.WHAT), lambda _task: ask(), done, failed, hidden=True, made_again=True)

    def _after(self) -> None:
        self._task = None
        again, self._again = self._again, False
        if again:
            self.poll(force=True)
        elif self.active and not self._closed:
            wait = POLL_SECONDS * 1000 * (1 if self.watched() else UNWATCHED_FACTOR)
            self.timer.start(min(MAX_BACKOFF_MS, wait * 2 ** min(self._failures, 5)))

    def fit_columns(self, long: int, widest: int) -> None:
        """The columns as wide as their texts (the `long` one at most `widest`), the last to the table's edge."""
        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)  # (else it keeps its text's width once shown)
        self.table.resizeColumnsToContents()
        self.table.setColumnWidth(long, min(self.table.columnWidth(long), widest))
        header.setStretchLastSection(True)

    def count(self, unread: int) -> None:
        self.unread = unread
        self.unseen_changed.emit(unread)

    def tell(self, title: str, text: str, opened: Callable[[], Any]) -> None:
        """What is new in the message bar, with 「開く」."""
        bar = self.message_bar() if self.message_bar else None
        if bar is None:
            return
        item = bar.createMessage(title, plain_tip(text))
        button = QPushButton(self.tr("開く"), item)
        button.clicked.connect(lambda _on=False: (opened(), bar.popWidget(item)))
        item.layout().addWidget(button)
        push_message(bar, item, Qgis.MessageLevel.Info, 15)

    def close_down(self) -> None:
        self._closed = True
        self.timer.stop()
        if self._task is not None:
            try:
                self._task.cancel()
            except RuntimeError:
                pass
