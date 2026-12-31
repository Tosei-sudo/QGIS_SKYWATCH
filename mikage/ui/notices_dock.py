"""
通知: the imaging plan's reminders (撮像計画: a planned shot coming up), newest
first, with 範囲へ移動・既読・削除; 通報 lists the 通報 log table, polled while the
dock is shown (alert_feed); 建物 the buildings' state changes (building_feed);
依頼 what the approving of 撮像依頼 did that the user should know (request_feed);
チケット what happened to one's tickets of チケット管理 (ticket_feed);
ナレッジ the articles that wait for one (knowledge_feed).

The image catalogs' watches and their 新着画像 tab are gone (tsudo, 2026-12-12):
新着画像 is a screen of the 統合データ分析 page in the browser, searched there on
the spot and again every few minutes (core/feed.py, ui/feed_web.py).
"""
from __future__ import annotations

import time
from typing import Callable, Optional

from qgis.core import QgsRectangle
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QFont
from qgis.PyQt.QtWidgets import QAbstractItemView, QApplication, QLabel, QPushButton, QTabWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from ..core.catalog.api import time_text
from ..core.notices import PLAN, Notice, NoticeStore
from ..qgis_io.catalog_io import footprint
from ..qgis_io.geometry import fit_map
from ..qgis_io.tasks import error_text
from .alert_feed import AlertFeed
from .building_feed import BuildingFeed
from .docks import PluginDock, plain_label
from .flow_layout import FlowLayout
from .knowledge_feed import KnowledgeFeed
from .list_views import column_menus
from .request_feed import RequestFeed
from .ticket_feed import TicketFeed

TITLE = "通知"


def _now() -> float:
    return time.time() * 1000


class NoticesDock(PluginDock):
    def __init__(self, iface, context, open_settings: Callable[[], None], parent=None):
        super().__init__("SatObsNotices", TITLE, context, open_settings, parent)
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self._store: Optional[NoticeStore] = None
        self._closed = False
        #: Told the number of unread notices whenever it may have changed (the plugin puts it on the toolbar button).
        self.unread_changed: Optional[Callable[[int], None]] = None

        tabs = QTabWidget()
        self.body.addWidget(tabs, 1)

        # 撮像計画: the imaging plan's reminders (features/plan.py: plan.on_reminder).
        page = QWidget()
        v = QVBoxLayout(page)
        self.notices = QTreeWidget()
        self.notices.setHeaderLabels([self.tr("通知"), self.tr("内容"), self.tr("撮像予定"), self.tr("対象")])
        self.notices.setRootIsDecorated(False)
        self.notices.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.notices.itemDoubleClicked.connect(lambda item, column: self.zoom_to_notices([item.data(0, Qt.ItemDataRole.UserRole)], read=True))
        v.addWidget(self.notices, 1)
        # The columns shown, hidden and in order from the header's right-click menu, kept per user.
        self.notices_columns = column_menus("notices", self.notices, self)
        # Wraps at a narrow dock (in a row, the dock at its usual width scrolled sideways).
        row = FlowLayout()
        for text, tip, slot in [
                (self.tr("範囲へ移動"), self.tr("選択した撮像予定の範囲へ地図を移動（ダブルクリックも可）"), self.zoom_to_chosen),
                (self.tr("既読"), self.tr("選択した通知を既読に"), self.mark_chosen_read),
                (self.tr("すべて既読"), self.tr("通知をすべて既読に"), lambda: self.mark(None)),
                (self.tr("削除"), self.tr("選択した通知を一覧から削除"), self.delete_chosen_notices)]:
            button = QPushButton(text)
            button.setToolTip(tip)
            button.clicked.connect(slot)
            row.addWidget(button)
        v.addLayout(row)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        self.plan_tab = tabs.addTab(page, self.tr("撮像計画"))

        # 通報: the 通報 log table, read again every alertReports.live.seconds while the dock is shown.
        self.alerts = AlertFeed(context)
        self.alerts.message_bar = lambda: self.iface.messageBar()
        self.alerts_tab = tabs.addTab(self.alerts, self.tr("通報"))
        # 建物 (建物台帳 段階 3): the buildings whose state became 建設中・解体済み, read again while the dock is shown.
        self.buildings = BuildingFeed(context)
        self.buildings_tab = tabs.addTab(self.buildings, self.tr("建物"))
        tabs.setTabVisible(self.buildings_tab, self.buildings.settings() is not None)
        # 依頼 (撮像依頼の承認制): 承認・差し戻し・却下 of one's requests, 申請 in the groups one approves.
        self.requests = RequestFeed(context)
        self.requests.message_bar = lambda: self.iface.messageBar()
        self.requests_tab = tabs.addTab(self.requests, self.tr("依頼"))
        # チケット (`tickets`): 返信・状態・担当・期限 of the tickets one reported, is in charge of or watches.
        self.tickets = TicketFeed(context)
        self.tickets.message_bar = lambda: self.iface.messageBar()
        self.tickets_tab = tabs.addTab(self.tickets, self.tr("チケット"))
        tabs.setTabVisible(self.tickets_tab, self.tickets.usable())
        # ナレッジ (`knowledge`): 承認待ち・差し戻し・承認・見直しの時期.
        self.knowledge = KnowledgeFeed(context)
        self.knowledge.message_bar = lambda: self.iface.messageBar()
        self.knowledge_tab = tabs.addTab(self.knowledge, self.tr("ナレッジ"))
        tabs.setTabVisible(self.knowledge_tab, self.knowledge.usable())
        self.tabs = tabs
        self._unread = 0
        self._show_requests_tab()
        self.tickets.watched = lambda: self.isVisible() and self.tabs.currentIndex() == self.tickets_tab and \
            QApplication.applicationState() == Qt.ApplicationState.ApplicationActive
        self.tickets.unseen_changed.connect(self._tickets_unseen)
        tabs.currentChanged.connect(lambda i: self.tickets.looked_at() if i == self.tickets_tab else None)
        self.knowledge.watched = lambda: self.isVisible() and self.tabs.currentIndex() == self.knowledge_tab and \
            QApplication.applicationState() == Qt.ApplicationState.ApplicationActive
        self.knowledge.unseen_changed.connect(self._knowledge_unseen)
        tabs.currentChanged.connect(lambda i: (self.knowledge.seen(), self.knowledge.looked_at()) if i == self.knowledge_tab else None)
        self.requests.unseen_changed.connect(self._requests_unseen)
        tabs.currentChanged.connect(lambda i: (self.requests.seen(), self.requests.looked_at()) if i == self.requests_tab else None)
        self.requests.watched = lambda: self.isVisible() and self.tabs.currentIndex() == self.requests_tab and \
            QApplication.applicationState() == Qt.ApplicationState.ApplicationActive
        self.alerts.unseen_changed.connect(self._alerts_unseen)
        self.buildings.unseen_changed.connect(self._buildings_unseen)
        tabs.currentChanged.connect(lambda i: (self.alerts.seen(), self.alerts.looked_at()) if i == self.alerts_tab else None)
        tabs.currentChanged.connect(lambda i: (self.buildings.seen(), self.buildings.looked_at()) if i == self.buildings_tab else None)
        self.buildings.watched = lambda: self.tabs.currentIndex() == self.buildings_tab and \
            QApplication.applicationState() == Qt.ApplicationState.ApplicationActive
        # The 通報 list polled half as often while another tab is chosen or QGIS is not in front (2026-11-19, 200 people).
        self.alerts.watched = lambda: self.tabs.currentIndex() == self.alerts_tab and \
            QApplication.applicationState() == Qt.ApplicationState.ApplicationActive
        QApplication.instance().applicationStateChanged.connect(self._app_state)
        self.visibilityChanged.connect(self._shown_changed)

        context.configChanged.connect(self._config_changed)

    # --- Store ------------------------------------------------------------------------------------

    def store(self) -> NoticeStore:
        gpkg = self.context.gpkg()
        if self._store is None or self._store.gpkg is not gpkg:  # (another one: 練習モード switched on or off)
            self._store = NoticeStore(gpkg)
        return self._store

    def showEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().showEvent(event)
        self._shown_changed(True)

    def hideEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().hideEvent(event)
        self._shown_changed(False)

    def _shown_changed(self, shown: bool) -> None:
        if shown != self.tickets.active:
            self.tickets.set_active(shown and not self._closed)
        if shown != self.knowledge.active:
            self.knowledge.set_active(shown and not self._closed)
            if shown and self.tabs.currentIndex() == self.knowledge_tab:
                self.knowledge.seen()
        if shown != self.requests.active:
            self.requests.set_active(shown and not self._closed)
            if shown and self.tabs.currentIndex() == self.requests_tab:
                self.requests.seen()
        if shown != self.buildings.active:
            self.buildings.set_active(shown and not self._closed)
            if shown and self.tabs.currentIndex() == self.buildings_tab:
                self.buildings.seen()
        if shown == self.alerts.active:
            return
        self.alerts.set_active(shown and not self._closed)
        if shown and self.tabs.currentIndex() == self.alerts_tab:
            self.alerts.seen()

    def _app_state(self, state) -> None:
        if state == Qt.ApplicationState.ApplicationActive and self.tabs.currentIndex() == self.alerts_tab:
            self.alerts.looked_at()
        elif state == Qt.ApplicationState.ApplicationActive and self.tabs.currentIndex() == self.requests_tab:
            self.requests.looked_at()
        elif state == Qt.ApplicationState.ApplicationActive and self.tabs.currentIndex() == self.tickets_tab:
            self.tickets.looked_at()
        elif state == Qt.ApplicationState.ApplicationActive and self.tabs.currentIndex() == self.knowledge_tab:
            self.knowledge.looked_at()

    def _tickets_unseen(self, n: int) -> None:
        """Those not read stay counted until they are opened or 「すべて既読」 (the browser counts the same)."""
        self.tabs.setTabText(self.tickets_tab, self.tr("チケット") + (f"（{n}）" if n else ""))
        self._tell_unread()

    def show_tickets(self) -> None:
        """The dock in front on チケット (the message bar's 「開く」)."""
        self._show_tab(self.tickets_tab)

    def _knowledge_unseen(self, n: int) -> None:
        """Those not looked at yet: none once the tab is (the list stays until they are done)."""
        self.tabs.setTabText(self.knowledge_tab, self.tr("ナレッジ") + (f"（{n}）" if n else ""))
        self._tell_unread()

    def show_knowledge(self) -> None:
        """The dock in front on ナレッジ (the message bar's 「開く」)."""
        self._show_tab(self.knowledge_tab)

    def _show_tab(self, tab: int) -> None:
        self.show()
        self.raise_()
        self.tabs.setCurrentIndex(tab)

    def _tell_unread(self) -> None:
        """The toolbar's 「通知」: the plan's notices, and the tickets' and ナレッジ's not read."""
        if self.unread_changed:
            self.unread_changed(self._unread + sum(feed.unread for feed in (self.tickets, self.knowledge) if feed.usable()))

    def _alerts_unseen(self, n: int) -> None:
        if n and self.isVisible() and self.tabs.currentIndex() == self.alerts_tab:
            # Looked at as they come in: not counted.
            self.alerts.unseen = set()
            n = 0
        self.tabs.setTabText(self.alerts_tab, self.tr("通報") + (f"（{n}）" if n else ""))

    def _show_requests_tab(self) -> None:
        """依頼 shown when a ledger keeps the log of 申請・承認, to those who ask for requests or approve them (担当)."""
        self.tabs.setTabVisible(self.requests_tab, self.requests.store() is not None and (
            self.allows("requests.edit") or self.allows("依頼の承認…")))

    def roles_changed(self) -> None:
        if hasattr(self, "requests_tab"):
            self._show_requests_tab()

    def _requests_unseen(self, n: int) -> None:
        if n and self.isVisible() and self.tabs.currentIndex() == self.requests_tab:
            self.requests.seen()
            n = 0
        self.tabs.setTabText(self.requests_tab, self.tr("依頼") + (f"（{n}）" if n else ""))

    def _buildings_unseen(self, n: int) -> None:
        if n and self.isVisible() and self.tabs.currentIndex() == self.buildings_tab:
            self.buildings.unseen = set()
            n = 0
        self.tabs.setTabText(self.buildings_tab, self.tr("建物") + (f"（{n}）" if n else ""))

    def _config_changed(self) -> None:
        self.alerts.reset()
        self.tabs.setTabVisible(self.buildings_tab, self.buildings.settings() is not None)
        self.buildings.reset()
        self._show_requests_tab()
        self.requests.reset()
        self.tabs.setTabVisible(self.tickets_tab, self.tickets.usable())
        self.tickets.reset()
        self.tabs.setTabVisible(self.knowledge_tab, self.knowledge.usable())
        self.knowledge.reset()
        self.refresh()

    # --- 撮像計画 ---------------------------------------------------------------------------------

    def zone_changed(self) -> None:
        """時刻の表示 changed (日本時間・UTC): the notices drawn again in it (ui/docks.py)."""
        super().zone_changed()
        self.refresh()

    def refresh(self) -> None:
        try:
            notices = self.store().notices()
        except Exception as error:  # noqa: BLE001 (no GeoPackage: nothing listed)
            self.status.setText(error_text(error))
            return
        self.notices.clear()
        bold = QFont()
        bold.setBold(True)
        for n in notices:
            item = QTreeWidgetItem([time_text(n.found, seconds=False), n.text, time_text(n.acquired, seconds=False), n.target])
            item.setData(0, Qt.ItemDataRole.UserRole, n)
            if not n.read:
                for c in range(4):
                    item.setFont(c, bold)
            self.notices.addTopLevelItem(item)
        for c in range(3):
            self.notices.resizeColumnToContents(c)
        unread = sum(1 for n in notices if not n.read)
        self.tabs.setTabText(self.plan_tab, self.tr("撮像計画") + (f"（{unread}）" if unread else ""))
        self._unread = unread
        self._tell_unread()

    def chosen_notices(self) -> list[Notice]:
        return [i.data(0, Qt.ItemDataRole.UserRole) for i in self.notices.selectedItems()]

    def mark(self, ids) -> None:
        self.store().mark_read(ids)
        self.refresh()

    def mark_chosen_read(self) -> None:
        ids = [n.id for n in self.chosen_notices()]
        if ids:
            self.mark(ids)

    def delete_chosen_notices(self) -> None:
        ids = [n.id for n in self.chosen_notices()]
        if ids:
            self.store().delete(ids)
            self.refresh()

    def zoom_to_chosen(self) -> None:
        self.zoom_to_notices(self.chosen_notices(), read=True)

    def zoom_to_notices(self, notices, read: bool = False) -> bool:
        """The map moved to the areas of `notices` (a margin around them; read with `read`); False when none has one."""
        box: Optional[QgsRectangle] = None
        for n in notices:
            g = footprint((n.feature or {}).get("geometry"))
            if g is None:
                continue
            if box is None:
                box = QgsRectangle(g.boundingBox())
            else:
                box.combineExtentWith(g.boundingBox())
        if read and notices:
            self.mark([n.id for n in notices])
        if box is None:
            return False
        if not fit_map(self.canvas, box.buffered(max(box.width(), box.height()) * 0.2 + 0.001)):
            return False
        self.canvas.refresh()
        return True

    def add_plan_notice(self, reminder, text: str, now: Optional[float] = None) -> None:
        """A reminder of the imaging plan as a notice (「撮像計画」)."""
        now = _now() if now is None else now
        self.store().add([Notice(
            id=f"{PLAN}|{reminder.id}", found=now, read=False, text=text, acquired=reminder.time, target=reminder.target,
            feature={"attributes": {}, "geometry": {"rings": reminder.rings} if reminder.rings else None}, title=self.tr("撮像計画"),
        )])
        self.refresh()

    def close_down(self) -> None:
        self.alerts.close_down()
        self.buildings.close_down()
        self.requests.close_down()
        self.tickets.close_down()
        self.knowledge.close_down()
        try:
            QApplication.instance().applicationStateChanged.disconnect(self._app_state)
        except (TypeError, RuntimeError, AttributeError):
            pass
        self._closed = True
