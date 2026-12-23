"""
通知 ▸ 通報: the rows of the 通報 log table (`alertReports.table`) of the
last `live.days` days, newest first, read again every `live.seconds` while
the dock is shown.

Esri's REST services push nothing, so this is polling, not real time: each
poll is one small request for the object ids (then the new rows by their
ids), in a task kept out of the status bar. A poll that fails waits longer
before the next (up to 5 minutes); one that works goes back to the interval.

「メールを作成」 (with `alertReports.mail`): the rows chosen as a new mail in
the default mail program (core/obs/alert_mail.py); sent from there.
"""
from __future__ import annotations

import time
from typing import Callable, Optional

from qgis.PyQt.QtCore import Qt, QTimer, QUrl, pyqtSignal
from qgis.PyQt.QtGui import QDesktopServices, QFont
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QApplication, QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from ..core import audit, classification, edit_stamp
from ..core.obs.api import build_mail
from ..core.obs.api import AlertLogRepository, AlertSettings, LogRow, Moment
from ..core.time_zone import format_time
from ..core.time_zone import UTC
from ..qgis_io import training_io
from ..qgis_io.tasks import run_task
from .docks import plain_label, plain_tip
from .flow_layout import FlowLayout
from .list_views import column_menus

DAY_MS = 86_400_000
#: The longest wait after polls failing one after another (ms).
MAX_BACKOFF_MS = 300_000
#: Polls this many times further apart while the list is not looked at.
UNWATCHED_FACTOR = 2
COLUMNS = ("通報日時", "フォーマット", "通報者", "通報文", "記録ID")


def _now() -> float:
    return time.time() * 1000


class AlertFeed(QWidget):
    #: The number of rows come in since the tab was last looked at.
    unseen_changed = pyqtSignal(int)

    def __init__(self, context, parent=None):
        super().__init__(parent)
        self.context = context
        self.rows: dict[int, LogRow] = {}
        #: Object ids come in since the tab was last looked at (shown bold).
        self.unseen: set[int] = set()
        #: Records newly in the log (the observation dock highlights them), and told when some left it.
        self.on_reported: Optional[Callable[[set], None]] = None
        self.on_removed: Optional[Callable[[], None]] = None
        #: Opens a record by id (the observation dock's; set by the plugin).
        self.open_record: Optional[Callable[[str], None]] = None
        #: Opens the building of a building's state change in 「建物」 by the change's id (set where 建物 is).
        self.open_change: Optional[Callable[[str], None]] = None
        #: Opens 「通報記録」 of the alert dialog (set by the plugin).
        self.open_log: Optional[Callable[[], None]] = None
        #: QGIS's message bar (set by the dock): what 「メールを作成」 has to say outlives the next poll's status.
        self.message_bar: Optional[Callable[[], object]] = None
        #: Whether someone looks at the list (its tab chosen, QGIS in front; set by the dock): else polls are twice as far apart.
        self.watched: Callable[[], bool] = lambda: True
        #: When the last poll started (time.monotonic()).
        self._polled_at = 0.0
        self.active = False
        self._closed = False
        self._polling = False
        self._again = False
        self._first = True
        self._failures = 0
        self._client = None
        self._settings: Optional[AlertSettings] = None
        self._task = None

        v = QVBoxLayout(self)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels([self.tr(c) for c in COLUMNS])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.cellDoubleClicked.connect(lambda r, c: self.go(r))
        v.addWidget(self.table, 1)
        # The columns shown, hidden and in order from the header's right-click menu, kept per user.
        self.table_columns = column_menus("alert-feed", self.table, self)
        # Wraps onto a second line in a narrow dock (five buttons).
        row = FlowLayout()
        buttons = {}
        for key, text, tip, slot in [
                ("poll", self.tr("最新を取得"), self.tr("通報の表の最新を今すぐ取得"), lambda: self.poll(force=True)),
                ("go", self.tr("記録へ移動"), self.tr("選んだ行の観測記録を開く（建物の状態の変化は建物ドックで。ダブルクリックでも）"), lambda: self.go(self.table.currentRow())),
                ("copy", self.tr("選択をコピー"), self.tr("選んだ行の通報文をクリップボードへ（選んでいなければ一覧すべて）"), self.copy),
                ("mail", self.tr("メールを作成"),
                 self.tr("選んだ行の通報文（選んでいなければ一覧すべて）から、既定のメールソフトでメールを作成。"
                         "送信はメールソフトで（添付は不可）"), lambda: self.mail()),
                ("log", self.tr("通報記録の確認…"), self.tr("期間・フォーマットで絞って一覧、削除（再通報可に）"), lambda: self.open_log and self.open_log())]:
            button = QPushButton(text)
            button.setToolTip(tip)
            button.clicked.connect(slot)
            row.addWidget(button)
            buttons[key] = button
        # Only with alertReports.mail (the addresses and the subject are the settings').
        self.mail_button = buttons["mail"]
        self.mail_button.setVisible(self._mail_settings() is not None)
        v.addLayout(row)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        v.addWidget(self.status)

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(lambda: self.poll())

    # --- Settings ---------------------------------------------------------------------------------

    def settings(self) -> Optional[AlertSettings]:
        s = self.context.config.alert_reports
        return s if s is not None and s.table is not None else None

    def _mail_settings(self):
        s = self.settings()
        return s.mail if s is not None else None

    def interval_ms(self) -> int:
        s = self.settings()
        return int(s.live.seconds * 1000) if s else 0

    def reset(self) -> None:
        """The settings file read again: the list starts over (another table, field names or token)."""
        self._client = None
        self._settings = None
        self.rows, self.unseen = {}, set()
        self._first = True
        self._failures = 0
        self.timer.stop()
        self._render()
        s = self.settings()
        self.mail_button.setVisible(self._mail_settings() is not None)
        if s is None:
            self.status.setText(self.tr("通報の表が未設定のため使用不可（管理者に連絡: alertReports.table）［E703］"))
        elif s.live.seconds <= 0:
            self.status.setText(self.tr("自動更新なし（組織の設定）。「最新を取得」で取得"))
        else:
            self.status.setText("")
        if self._polling:
            # The poll under way is of the settings before (dropped when it ends): read again then, not a period later.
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
        interval = self.interval_ms()
        if not self.active or self._closed or interval <= 0:
            return
        if not self.watched():
            # The tab not looked at (another tab, QGIS behind other windows): half as often (2026-11-19, 200 people).
            interval *= UNWATCHED_FACTOR
        if self._failures:
            interval = min(MAX_BACKOFF_MS, max(interval, interval * 2 ** self._failures))
        self.timer.start(interval)

    def looked_at(self) -> None:
        """The tab is looked at again: polled now when the last poll is older than the interval, else at the interval."""
        interval = self.interval_ms()
        if not self.active or self._closed or interval <= 0 or self._polling or self._failures:
            return
        due = self._polled_at + interval / 1000 - time.monotonic()
        if due <= 0:
            self.poll()
        elif self.timer.isActive() and self.timer.remainingTime() > due * 1000:
            self.timer.start(int(due * 1000))

    def poll(self, force: bool = False) -> None:
        """Asks the log table for what changed since the last poll (in a hidden task)."""
        if self._closed or self.context.loading:
            return
        s = self.settings()
        if s is None:
            return
        if self._polling:
            self._again = self._again or force
            return
        # Without the interval (live: false), the list is read once when first shown, then by hand.
        if not force and (not self.active or (s.live.seconds <= 0 and not self._first)):
            return
        self.timer.stop()
        if self._client is None or self._settings is not s:
            self._client, self._settings = self.context.esri(), s
        repo = AlertLogRepository(self._client, s, None)
        known = set(self.rows)
        since = _now() - s.live.days * DAY_MS if s.live.days > 0 else None
        self._polling = True
        self._polled_at = time.monotonic()

        def done(changes) -> None:
            self._polling = False
            if self._settings is not s:  # the settings changed meanwhile: that poll is dropped
                self._after()
                return
            self._failures = 0
            gone = {i for i in changes.gone if i in self.rows}
            removed = [self.rows.pop(i) for i in gone]
            self.unseen -= gone
            for row in changes.added:
                if row.oid is not None:
                    self.rows[row.oid] = row
            new = [r for r in changes.added if r.oid is not None]
            if not self._first and new:
                self.unseen |= {r.oid for r in new}
            first, self._first = self._first, False
            if new or removed or first:
                self._render()
            if new and self.on_reported:
                self.on_reported({r.obs_id for r in new if r.obs_id})
            if removed and self.on_removed and any((r.reported_at or 0) >= (since or 0) for r in removed):
                self.on_removed()
            self.status.setText(self.tr("通報 {n} 件（{t} 確認{every}）").format(
                n=len(self.rows), t=format_time(_now(), "%H:%M:%S", self._zone()),
                every=self.tr("、{s:g} 秒ごと").format(s=s.live.seconds) if s.live.seconds > 0 else ""))
            self.unseen_changed.emit(len(self.unseen))
            self._after()

        def failed(message: str) -> None:
            self._polling = False
            if self._settings is s:  # (of the settings before: not counted, nor said)
                self._failures += 1
                self.status.setText(self.tr("通報の取得に失敗: {m}").format(m=message))
            self._after()

        self._task = run_task(self.tr("通報の確認"), lambda _t: repo.poll_log(known, since), done, failed, hidden=True)

    def _after(self) -> None:
        self._task = None
        again, self._again = self._again, False
        if again:
            self.poll(force=True)
        else:
            self._next()

    # --- The list ---------------------------------------------------------------------------------

    def _zone(self):
        s = self.settings()
        fmt = s.format() if s else None
        return fmt.time_zone if fmt else UTC

    def shown(self) -> list[LogRow]:
        return sorted(self.rows.values(), key=lambda r: (-(r.reported_at or 0), -(r.oid or 0)))

    def _render(self) -> None:
        zone = self._zone()
        bold = QFont()
        bold.setBold(True)
        rows = self.shown()
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            when = "" if row.reported_at is None else str(format_time(row.reported_at, "%Y-%m-%d %H:%M:%S", zone))
            for c, v in enumerate((when, row.format, row.reported_by, row.text, row.obs_id)):
                item = QTableWidgetItem(v)
                item.setData(Qt.ItemDataRole.UserRole, row.oid)
                if row.oid in self.unseen:
                    item.setFont(bold)
                if c == 3:
                    item.setToolTip(plain_tip(v))
                elif c == 4 and row.building_change:
                    item.setToolTip(self.tr("建物の状態の変化（変更 ID）。「記録へ移動」で建物ドック"))
                self.table.setItem(r, c, item)
        self.table.resizeColumnsToContents()

    def seen(self) -> None:
        """The tab looked at: the rows come in are no longer new (bold stays until the next render)."""
        if self.unseen:
            self.unseen = set()
            self.unseen_changed.emit(0)
            self._render()

    def go(self, r: int) -> None:
        rows = self.shown()
        if not (0 <= r < len(rows) and rows[r].obs_id):
            return
        if rows[r].building_change:
            # A building's state change (its CHANGE_ID): the building in 「建物」.
            if self.open_change:
                self.open_change(rows[r].obs_id)
        elif self.open_record:
            self.open_record(rows[r].obs_id)

    def chosen(self) -> list[LogRow]:
        """The rows selected, else all the list (as shown)."""
        rows = self.shown()
        picked = sorted({i.row() for i in self.table.selectedIndexes()})
        return [rows[r] for r in picked if r < len(rows)] or rows

    def copy(self) -> None:
        chosen = self.chosen()
        text = "".join(r.text + "\r\n" for r in chosen)
        QApplication.clipboard().setText(text)
        audit.record("copy", "alert-feed", count=len(chosen), detail=classification.detail(classification.of_items("alert-feed", (r.level for r in chosen))), text=text)
        self.status.setText(self.tr("{n} 行をクリップボードへコピー").format(n=len(chosen)))

    def mail(self) -> None:
        """A new mail of the rows chosen in the default mail program (the whole text on the clipboard when cut)."""
        s = self.settings()
        if s is None or s.mail is None:
            return
        rows = self.chosen()
        if not rows:
            self.status.setText(self.tr("メールにする通報なし"))
            return
        draft = build_mail(s, rows, Moment(now=_now(), user=edit_stamp.user_name()))
        m = s.mail
        if training_io.active() is not None:
            # 練習モード: shown, the mail program not opened (nothing practised leaves the computer); not audited.
            from .training_mode import PracticeMail

            PracticeMail(self.window(), m.to, m.cc, m.bcc, draft.subject, draft.text).exec()
            self.status.setText(self.tr("練習モードなので、メールの中身を画面に表示（{n} 件）").format(n=draft.total))
            return
        opened = bool(QDesktopServices.openUrl(QUrl.fromEncoded(draft.url.encode("ascii"))))
        if draft.cut or not opened:
            QApplication.clipboard().setText(draft.text)
        audit.record("mail", "alert-feed", ", ".join(m.to), result="ok" if opened else "error", count=len(rows),
                     detail=classification.detail(classification.of_items("alert-feed", (r.level for r in rows)), {
                         "cc": ", ".join(m.cc), "bcc": ", ".join(m.bcc), "subject": draft.subject, "inBody": draft.shown,
                         "linkLength": len(draft.url)}),
                     error="" if opened else "メールソフトの起動に失敗", text=draft.text)
        notes = []
        if not opened:
            notes.append(self.tr("メールソフトの起動に失敗（既定のメールソフトが未設定か、リンクの長さが上限超過）。本文 {n} 件をクリップボードへコピー。"
                                 "メールに貼り付けて送信").format(n=draft.total))
        elif draft.cut:
            notes.append(self.tr("本文が長いので {n} 件のうち {k} 件だけ入力。全文をクリップボードへコピー。メールの本文に貼り付けて送信").format(n=draft.total, k=draft.shown))
        if draft.too_long:
            notes.append(self.tr("件名と宛先だけで長さの上限（{n} 文字）を超過（管理者に連絡: alertReports.mail.maxLength）［E701］").format(n=m.max_length))
        if draft.replaced:
            notes.append(self.tr("{e} で書き込み不可の文字は ? に置き換え").format(e=m.encoding))
        if not notes:
            self.status.setText(self.tr("メールソフトに {n} 件のメールを作成（送信はメールソフトで）").format(n=draft.total))
            return
        text = " / ".join(notes)
        self.status.setText(text)
        bar = self.message_bar() if self.message_bar else None
        if bar is not None:
            if opened and not draft.too_long:
                bar.pushInfo(self.tr("通報のメール"), plain_tip(text))
            else:
                bar.pushWarning(self.tr("通報のメール"), plain_tip(text))

    def close_down(self) -> None:
        self._closed = True
        self.timer.stop()
        if self._task is not None:
            try:
                self._task.cancel()
            except RuntimeError:
                pass
