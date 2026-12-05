"""
通知 ▸ 依頼 (撮像依頼の承認制 3 本目, tsudo 2026-12-05): what the approving
did that the user should know, from the log of 申請・承認
(`requestStores[].approvals`, TBL_REQUEST_APPROVAL) of the last `DAYS` days,
newest first:

- on the requests they asked for (申請者): 承認・差し戻し・却下, and the
  items a まとめ役 changed (調整);
- in the groups they approve (まとめ役): 申請・出し直し・取り下げ.

Their own actions are not told. Those come in since the tab was last looked
at are bold (the tab's count; the time looked at is kept, so what came while
QGIS was closed is new at the next start, with a line in the message bar).
A double click (「依頼を開く」) opens the request in the 「撮像依頼」 form;
「依頼の承認…」 opens the まとめ役's list.

As 通知 ▸ 建物 (ui/building_feed.py): polled every `POLL_SECONDS` while the
dock is shown (twice that while another tab is chosen or QGIS is not in
front), in a task kept out of the status bar; a poll that fails waits longer
before the next (up to 5 minutes). The groups (and the signed-in person's
portal groups) are read again every 10 minutes.
"""
from __future__ import annotations

import time
from datetime import datetime
from typing import Callable, Optional

from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QFont
from qgis.PyQt.QtWidgets import QAbstractItemView, QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget

from ..core import edit_stamp
from ..core.request.api import (
    AS_APPLICANT, JST, ApprovalNotice, RequestRepository, RequestStoreConfig, approval_notice_text, approval_notices, coordinated,
    needs_approval, unknown_applicants,
)
from ..qgis_io import qsettings
from ..qgis_io.tasks import run_task
from .docks import plain_label, plain_tip
from .flow_layout import FlowLayout
from .list_views import column_menus

DAY_MS = 86_400_000
#: The days of the log read.
DAYS = 14
#: How often the log is read while the dock is shown (s).
POLL_SECONDS = 120
#: The longest wait after polls failing one after another (ms).
MAX_BACKOFF_MS = 300_000
#: Polls this many times further apart while the list is not looked at.
UNWATCHED_FACTOR = 2
#: The groups read again after this long (ms).
GROUPS_FOR_MS = 600_000
#: When the tab was last looked at (ms, the newest notice's time then): those after it are new.
SEEN_KEY = "notices/requestsSeenAt"
COLUMNS = ("日時（日本時間）", "依頼", "依頼グループ", "できごと", "誰", "理由・変更", "いま")


def _now() -> float:
    return time.time() * 1000


def _when(ms: Optional[float]) -> str:
    """日本時間 (as the rest of 撮像依頼)."""
    return datetime.fromtimestamp(ms / 1000, tz=JST).strftime("%m/%d %H:%M") if ms else ""


class RequestFeed(QWidget):
    #: The number of notices come in since the tab was last looked at.
    unseen_changed = pyqtSignal(int)

    def __init__(self, context, parent=None):
        super().__init__(parent)
        self.context = context
        #: The notices, newest first, as last read.
        self.rows: list[ApprovalNotice] = []
        #: Those come in since the tab was last looked at (shown bold), by key.
        self.unseen: set[str] = set()
        #: The 「撮像依頼」 dock (set by the plugin): its store when it keeps a log, opening a request, 「依頼の承認…」.
        self.requests_dock: Callable[[], object] = lambda: None
        #: The message bar (set by the dock): new notices said there when the tab is not looked at.
        self.message_bar: Optional[Callable[[], object]] = None
        #: Whether someone looks at the list (set by the dock): else polls are twice as far apart.
        self.watched: Callable[[], bool] = lambda: True
        #: Whether the user approves any group (as last read): 「依頼の承認…」 shown.
        self.coordinating = False
        self.active = False
        self._closed = False
        self._polling = False
        self._again = False
        self._first = True
        self._failures = 0
        self._polled_at = 0.0
        self._store: Optional[RequestStoreConfig] = None
        self._task = None
        #: The groups as last read, their store, and when (ms).
        self._groups: Optional[list] = None
        self._groups_of = None
        self._groups_at = 0.0

        v = QVBoxLayout(self)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels([self.tr(c) for c in COLUMNS])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.go(r))
        v.addWidget(self.table, 1)
        self.table_columns = column_menus("request-feed", self.table, self)
        row = FlowLayout()
        self.poll_button = QPushButton(self.tr("最新を取得"))
        self.poll_button.setToolTip(self.tr("承認の記録の最新を今すぐ取得"))
        self.poll_button.clicked.connect(lambda: self.poll(force=True))
        self.go_button = QPushButton(self.tr("依頼を開く"))
        self.go_button.setToolTip(self.tr("選んだ行の依頼を撮像依頼の入力画面で開く（ダブルクリックでも）"))
        self.go_button.clicked.connect(lambda: self.go(self.table.currentRow()))
        self.approvals_button = QPushButton(self.tr("依頼の承認…"))
        self.approvals_button.setToolTip(self.tr("自分がまとめ役のグループの申請中の依頼を一覧で見て、承認・差し戻し・却下"))
        self.approvals_button.clicked.connect(lambda _on=False: self.open_approvals())
        self.approvals_button.hide()
        for b in (self.poll_button, self.go_button, self.approvals_button):
            row.addWidget(b)
        v.addLayout(row)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        v.addWidget(self.status)

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(lambda: self.poll())

    # --- Settings ---------------------------------------------------------------------------------

    def store(self) -> Optional[RequestStoreConfig]:
        """
        The ledger whose log is read: the 「撮像依頼」 dock's when it keeps one,
        else the first that does (None: no store keeps a log, the tab not used).
        """
        dock = self.requests_dock()
        chosen = getattr(dock, "store", None) if dock is not None else None
        if chosen is not None and chosen.approvals and chosen.groups:
            return chosen
        return next((s for s in self.context.config.request_stores if s.approvals and s.groups), None)

    def reset(self) -> None:
        """The settings file read again: the list starts over."""
        self._store = None
        self._groups, self._groups_of = None, None
        self.rows, self.unseen = [], set()
        self._first = True
        self._failures = 0
        self.timer.stop()
        self._render()
        self.status.setText("")
        self.unseen_changed.emit(0)
        if self._polling:
            self._again = True
        elif self.active:
            QTimer.singleShot(0, lambda: self.poll())

    def set_active(self, on: bool) -> None:
        """Polls while the dock is shown (at once when it shows again); stops while hidden."""
        self.active = on
        if not on:
            self.timer.stop()
        elif not self._polling:
            self.poll()

    # --- Polling ----------------------------------------------------------------------------------

    def _next(self) -> None:
        if not self.active or self._closed:
            return
        interval = POLL_SECONDS * 1000
        if not self.watched():
            interval *= UNWATCHED_FACTOR
        if self._failures:
            interval = min(MAX_BACKOFF_MS, max(interval, interval * 2 ** self._failures))
        self.timer.start(interval)

    def looked_at(self) -> None:
        """The tab is looked at again: polled now when the last poll is older than the interval."""
        if not self.active or self._closed or self._polling or self._failures:
            return
        due = self._polled_at + POLL_SECONDS - time.monotonic()
        if due <= 0:
            self.poll()
        elif self.timer.isActive() and self.timer.remainingTime() > due * 1000:
            self.timer.start(int(due * 1000))

    def poll(self, force: bool = False) -> None:
        """Reads the log of the last days and the groups (in a hidden task)."""
        if self._closed or self.context.loading:
            return
        store = self.store()
        if store is None:
            return
        if self._polling:
            self._again = self._again or force
            return
        if not force and not self.active:
            return
        self.timer.stop()
        self._store = store
        repo = RequestRepository(self.context.esri(), store, None)
        user = edit_stamp.user_name()
        since = _now() - DAYS * DAY_MS
        kept = self._groups if self._groups_of is store and _now() - self._groups_at < GROUPS_FOR_MS else None
        self._polling = True
        self._polled_at = time.monotonic()

        def work(task):
            groups = kept
            if groups is None:
                groups, _note = repo.read_groups(task.isCanceled)
            groups = groups or []
            records = repo.load_records(cancelled=task.isCanceled, since=since)
            asked = unknown_applicants(records, user)
            earlier = repo.load_records(asked, task.isCanceled) if asked else []
            return groups, approval_notices(records, groups, user, earlier), user

        def done(result) -> None:
            if sip.isdeleted(self):
                return
            self._polling = False
            if self._store is not store or self.store() is not store:
                self._after()
                return
            self._failures = 0
            groups, found, user = result
            if groups is not kept:
                self._groups, self._groups_of, self._groups_at = groups, store, _now()
            self.coordinating = bool(coordinated(groups, user))
            first, self._first = self._first, False
            seen_at = self.seen_at()
            known = {n.key for n in self.rows}
            new = {n.key for n in found if (n.record.at or 0) > seen_at and (first or n.key not in known)}
            self.unseen = (self.unseen | new) & {n.key for n in found}
            self.rows = found
            self._render()
            self._say(user, groups, found)
            if new and not self.watched():
                self._tell(len(new))
            self.unseen_changed.emit(len(self.unseen))
            self._after()

        def failed(message: str) -> None:
            if sip.isdeleted(self):
                return
            self._polling = False
            if self._store is store:
                self._failures += 1
                self.status.setText(self.tr("承認の記録の取得に失敗: {m}").format(m=message))
            self._after()

        self._task = run_task(self.tr("撮像依頼の承認の確認"), work, done, failed, hidden=True)

    def _after(self) -> None:
        self._task = None
        again, self._again = self._again, False
        if again:
            self.poll(force=True)
        else:
            self._next()

    def _say(self, user: str, groups: list, found: list) -> None:
        own = any(needs_approval(groups, g.name) for g in groups)
        if not own:
            text = self.tr("承認の要る依頼グループがない（まとめ役のいるグループがない）")
        else:
            text = self.tr("あなたの申請への承認・差し戻し・却下と、まとめ役のグループの申請 {n} 件（{d} 日以内、{t} 確認、{s} 秒ごと）").format(
                n=len(found), d=DAYS, t=datetime.now(JST).strftime("%H:%M:%S"), s=POLL_SECONDS)
        if not user.strip():
            text = self.tr("ユーザー名が分からないので、自分あての知らせを選べない（管理者に連絡: editTracking）")
        self.status.setText(text)

    def _tell(self, n: int) -> None:
        bar = self.message_bar() if self.message_bar else None
        if bar is not None:
            bar.pushInfo(self.tr("撮像依頼"), self.tr("承認の知らせ {n} 件（通知 ▸ 依頼）").format(n=n))

    # --- The list ---------------------------------------------------------------------------------

    def _render(self) -> None:
        bold = QFont()
        bold.setBold(True)
        self.table.setRowCount(len(self.rows))
        for r, n in enumerate(self.rows):
            rec = n.record
            values = (_when(rec.at), rec.name, rec.group, rec.action, rec.actor, approval_notice_text(n), n.now)
            for col, v in enumerate(values):
                item = QTableWidgetItem(v)
                item.setData(Qt.ItemDataRole.UserRole, rec.request_id)
                if n.key in self.unseen:
                    item.setFont(bold)
                if col == 1:
                    item.setToolTip(plain_tip(self.tr("あなたの申請した依頼") if n.told_as == AS_APPLICANT
                                              else self.tr("あなたがまとめ役のグループの依頼")))
                elif col == 5 and v:
                    item.setToolTip(plain_tip(v))
                self.table.setItem(r, col, item)
        self.table.resizeColumnsToContents()
        self.go_button.setEnabled(bool(self.rows))
        self.approvals_button.setVisible(self.coordinating)

    def seen_at(self) -> float:
        try:
            return float(qsettings.pref(SEEN_KEY, "0") or 0)
        except ValueError:
            return 0.0

    def seen(self) -> None:
        """The tab looked at: the notices come in are no longer new (bold stays until the next render)."""
        newest = max((n.record.at or 0 for n in self.rows), default=0)
        if newest > self.seen_at():
            qsettings.set_pref(SEEN_KEY, f"{newest:.0f}")
        if self.unseen:
            self.unseen = set()
            self.unseen_changed.emit(0)
            self._render()

    def go(self, r: int) -> bool:
        """The request of a row opened in the 「撮像依頼」 form."""
        dock = self.requests_dock()
        if not (0 <= r < len(self.rows)) or dock is None:
            return False
        dock.open_request(self.rows[r].record.request_id)
        return True

    def open_approvals(self) -> bool:
        dock = self.requests_dock()
        opener = getattr(dock, "approval_window", None) if dock is not None else None
        if opener is None:
            return False
        opener()
        return True

    def close_down(self) -> None:
        self._closed = True
        self.timer.stop()
        if self._task is not None:
            try:
                self._task.cancel()
            except RuntimeError:
                pass
