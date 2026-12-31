"""
通知 ▸ 建物 (建物台帳 段階 3, tsudo 2026-11-29 「全部」): the buildings meeting
a geofence of 通報 (`alertReports.geofences`, its active polygons; tsudo
2026-11-30 「通報は、ジオフェンスと当たったら通知ドックをつかおう」) whose state
became one told of (`buildings.notice.states`, 建設中・解体済み) in the last
`notice.days` days, from the changes table (TBL_BUILDING_CHANGE), newest
first, read again every `notice.seconds` while the dock is shown. Those come
in since the tab was looked at are bold (the tab's count); a double click
opens the building in 「建物」. The geofences are read again every 10 minutes.
「通報に追加」 puts the rows chosen in 「通報」's list (tsudo 2026-11-30
「通報の方にも入れようやっぱり」: its 「抽出」 lists them too, core/obs/alert_buildings.py).

As 通知 ▸ 通報 (ui/alert_feed.py): polling, not real time (Esri's REST
services push nothing), in a task kept out of the status bar; a poll that
fails waits longer before the next (up to 5 minutes).
"""
from __future__ import annotations

import time
from typing import Callable, Optional

from qgis.PyQt import sip
from qgis.PyQt.QtCore import Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QFont
from qgis.PyQt.QtWidgets import QAbstractItemView, QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget

from ..core import time_display
from ..core import buildings as bl
from ..core.obs.api import load_geofences
from ..qgis_io.tasks import run_task
from .docks import plain_label, plain_tip
from .flow_layout import FlowLayout
from .list_views import column_menus

DAY_MS = 86_400_000
#: The longest wait after polls failing one after another (ms).
MAX_BACKOFF_MS = 300_000
#: Polls this many times further apart while the list is not looked at.
UNWATCHED_FACTOR = 2
COLUMNS = ("日時", "建物", "ジオフェンス", "前", "後", "確認の根拠", "操作者")
#: The geofences read again after this long (ms).
FENCES_FOR_MS = 600_000


def _now() -> float:
    return time.time() * 1000


def _key(n: bl.StateNotice) -> str:
    c = n.change
    return c.id or f"{c.oid}"


class BuildingFeed(QWidget):
    #: The number of changes come in since the tab was last looked at.
    unseen_changed = pyqtSignal(int)

    def __init__(self, context, parent=None):
        super().__init__(parent)
        self.context = context
        #: The changes told of, newest first, as last read.
        self.rows: list[bl.StateNotice] = []
        #: Those come in since the tab was last looked at (shown bold), by change id.
        self.unseen: set[str] = set()
        #: Opens a building in 「建物」 by its id (set by the 建物 feature).
        self.open_building: Optional[Callable[[str], None]] = None
        #: Puts changes in 「通報」's list (set where 観測記録 is, features/images.py); None: no 「通報に追加」.
        self.to_alerts: Optional[Callable[[list], None]] = None
        #: Whether someone looks at the list (set by the dock): else polls are twice as far apart.
        self.watched: Callable[[], bool] = lambda: True
        self.active = False
        self._closed = False
        self._polling = False
        self._again = False
        self._first = True
        self._failures = 0
        self._polled_at = 0.0
        self._settings: Optional[bl.BuildingSettings] = None
        self._task = None
        #: 通報's geofences as last read, their source, and when (ms).
        self._fences: Optional[list] = None
        self._fences_of = None
        self._fences_at = 0.0

        v = QVBoxLayout(self)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels([self.tr(c) for c in COLUMNS])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.go(r))
        v.addWidget(self.table, 1)
        self.table_columns = column_menus("building-feed", self.table, self)
        row = FlowLayout()
        self.poll_button = QPushButton(self.tr("最新を取得"))
        self.poll_button.setToolTip(self.tr("建物の変更記録の最新を今すぐ取得"))
        self.poll_button.clicked.connect(lambda: self.poll(force=True))
        self.go_button = QPushButton(self.tr("建物ドックで開く"))
        self.go_button.setToolTip(self.tr("選択した行の建物をドック「建物」で開く（ダブルクリックも可）"))
        self.go_button.clicked.connect(lambda: self.go(self.table.currentRow()))
        self.alert_button = QPushButton(self.tr("通報に追加"))
        self.alert_button.setToolTip(self.tr("選択した行（未選択の場合はすべて）を「通報」の一覧に追加（通報文の作成）"))
        self.alert_button.clicked.connect(lambda _on=False: self.add_to_alerts())
        self.alert_button.hide()
        for b in (self.poll_button, self.go_button, self.alert_button):
            row.addWidget(b)
        v.addLayout(row)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        v.addWidget(self.status)

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(lambda: self.poll())

    # --- Settings ---------------------------------------------------------------------------------

    def settings(self) -> Optional[bl.BuildingSettings]:
        """The ledger's settings when the tab is used: its changes table, `notice` not false, and 通報's geofences."""
        s = self.context.config.buildings
        if s is None or s.changes is None or s.notice is None or self.fences_source() is None:
            return None
        return s

    def fences_source(self):
        """通報's geofences (`alertReports.geofences`); None when not set."""
        a = self.context.config.alert_reports
        return a.geofences if a is not None else None

    def interval_ms(self) -> int:
        s = self.settings()
        return int(s.notice.seconds * 1000) if s is not None else 0

    def reset(self) -> None:
        """The settings file read again: the list starts over."""
        self._settings = None
        self._fences, self._fences_of = None, None
        self.rows, self.unseen = [], set()
        self._first = True
        self._failures = 0
        self.timer.stop()
        self._render()
        s = self.settings()
        self.status.setText("" if s is None or s.notice.seconds > 0 else self.tr("自動更新なし（組織の設定）。「最新を取得」で取得"))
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
        interval = self.interval_ms()
        if not self.active or self._closed or interval <= 0:
            return
        if not self.watched():
            interval *= UNWATCHED_FACTOR
        if self._failures:
            interval = min(MAX_BACKOFF_MS, max(interval, interval * 2 ** self._failures))
        self.timer.start(interval)

    def looked_at(self) -> None:
        """The tab is looked at again: polled now when the last poll is older than the interval."""
        interval = self.interval_ms()
        if not self.active or self._closed or interval <= 0 or self._polling or self._failures:
            return
        due = self._polled_at + interval / 1000 - time.monotonic()
        if due <= 0:
            self.poll()
        elif self.timer.isActive() and self.timer.remainingTime() > due * 1000:
            self.timer.start(int(due * 1000))

    def poll(self, force: bool = False) -> None:
        """Reads the state changes of the last days (in a hidden task)."""
        if self._closed or self.context.loading:
            return
        s = self.settings()
        if s is None:
            return
        if self._polling:
            self._again = self._again or force
            return
        if not force and (not self.active or (s.notice.seconds <= 0 and not self._first)):
            return
        self.timer.stop()
        self._settings = s
        client = self.context.esri()
        since = int(_now() - s.notice.days * DAY_MS)
        source = self.fences_source()
        kept = self._fences if self._fences_of is source and _now() - self._fences_at < FENCES_FOR_MS else None
        self._polling = True
        self._polled_at = time.monotonic()

        def work(_task):
            why = bl.notices_possible(client, s)
            if why:
                return why, [], kept
            fences = kept if kept is not None else load_geofences(client, source)
            return "", bl.state_notices(client, s, since, fences=fences), fences

        def done(result) -> None:
            if sip.isdeleted(self):
                return
            self._polling = False
            if self._settings is not s or self.context.config.buildings is not s:
                self._after()
                return
            self._failures = 0
            why, found, fences = result
            if fences is not kept:
                self._fences, self._fences_of, self._fences_at = fences, source, _now()
            known = {_key(n) for n in self.rows}
            new = {_key(n) for n in found} - known
            first, self._first = self._first, False
            if not first:
                self.unseen |= new
            self.unseen &= {_key(n) for n in found}
            changed = [_key(n) for n in found] != [_key(n) for n in self.rows] or any(
                a.label != b.label for a, b in zip(found, self.rows))
            self.rows = found
            if changed or first:
                self._render()
            if why:
                self.status.setText(self.tr("建物の状態の通知は使用不可: {m}（管理者に連絡）［E703］").format(m=why))
            else:
                self.status.setText(self.tr("ジオフェンスに該当する建物で{states}になったもの {n} 件（{d:g} 日以内、{t} 確認{every}）").format(
                    states="・".join(s.notice.states), n=len(found), d=s.notice.days, t=time_display.now_text("%H:%M:%S"),
                    every=self.tr("、{s:g} 秒ごと").format(s=s.notice.seconds) if s.notice.seconds > 0 else "")
                    + ("" if fences else self.tr("。有効なジオフェンスなし")))
            self.unseen_changed.emit(len(self.unseen))
            self._after()

        def failed(message: str) -> None:
            if sip.isdeleted(self):
                return
            self._polling = False
            if self._settings is s:
                self._failures += 1
                self.status.setText(self.tr("建物の変更記録の取得に失敗: {m}").format(m=message))
            self._after()

        self._task = run_task(self.tr("建物の状態の確認"), work, done, failed, hidden=True)

    def _after(self) -> None:
        self._task = None
        again, self._again = self._again, False
        if again:
            self.poll(force=True)
        else:
            self._next()

    # --- The list ---------------------------------------------------------------------------------

    def _render(self) -> None:
        bold = QFont()
        bold.setBold(True)
        self.table.setRowCount(len(self.rows))
        for r, n in enumerate(self.rows):
            c = n.change
            when = time_display.text(c.at) if c.at else ""
            name = n.label + ("" if n.building is not None else self.tr("（台帳から削除済み）"))
            values = (when, name, "・".join(n.fences), c.old, c.new, c.source + (f"（{c.image}）" if c.image else ""), c.by)
            for col, v in enumerate(values):
                item = QTableWidgetItem(v)
                item.setData(Qt.ItemDataRole.UserRole, c.building)
                if _key(n) in self.unseen:
                    item.setFont(bold)
                if col in (1, 2, 5) and v:
                    item.setToolTip(plain_tip(f"{v}（{c.building}）" if col == 1 else v))
                self.table.setItem(r, col, item)
        self.table.resizeColumnsToContents()
        self.go_button.setEnabled(bool(self.rows))
        self.alert_button.setVisible(self.to_alerts is not None)
        self.alert_button.setEnabled(bool(self.rows))

    def seen(self) -> None:
        """The tab looked at: the changes come in are no longer new (bold stays until the next render)."""
        if self.unseen:
            self.unseen = set()
            self.unseen_changed.emit(0)
            self._render()

    def go(self, r: int) -> None:
        if 0 <= r < len(self.rows) and self.open_building is not None:
            self.open_building(self.rows[r].change.building)

    def chosen(self) -> list[bl.StateNotice]:
        """The rows selected, else all the list."""
        picked = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self.rows[r] for r in picked if r < len(self.rows)] or list(self.rows)

    def add_to_alerts(self) -> bool:
        """「通報に追加」: the rows chosen to 「通報」's list (as added by hand: reported whatever the conditions)."""
        rows = self.chosen()
        if self.to_alerts is None or not rows:
            return False
        self.to_alerts(rows)
        return True

    def close_down(self) -> None:
        self._closed = True
        self.timer.stop()
        if self._task is not None:
            try:
                self._task.cancel()
            except RuntimeError:
                pass
