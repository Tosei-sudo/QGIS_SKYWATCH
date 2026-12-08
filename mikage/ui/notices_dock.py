"""
通知: the images the watches found (and the imaging plan's reminders),
newest first, with 開く・移動・既読・削除, and the watches themselves (on or
off, renamed, their area changed, deleted, when last checked and why a check failed). The
watches are checked when QGIS starts and every `watchInterval` minutes, in
a task; a check finding new images says so in the message bar. Every image
matching a watch is listed, those already there when it was set too (read,
「設定前から」; core/catalog/watch.py). The tab 通報 lists the 通報 log table,
polled while the dock is shown (alert_feed); 建物 the buildings' state changes
(building_feed); 依頼 what the approving of 撮像依頼 did that the user should
know (request_feed).
"""
from __future__ import annotations

import time
from dataclasses import replace
from typing import Callable, Optional

from qgis.core import Qgis, QgsRectangle
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtGui import QFont
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QApplication, QDialog, QHBoxLayout, QInputDialog, QLabel, QPushButton, QTabWidget, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from ..core.catalog.api import CatalogConfig
from ..core.catalog.api import PathError
from ..core.catalog.api import CatalogSearch, time_text
from ..core.catalog.api import listed_image, read_catalog_layer, record_of
from ..core.image_joins import joined_listed
from ..core.catalog.api import (
    MAX_SEEN, CatalogWatch, WatchNotice, add_areas, areas_of, conditions_text, new_watch, replace_areas,
)
from ..core.catalog.api import Checked, WatchStore, check_due, check_one
from ..qgis_io.overviews_io import queue as overview_queue
from ..qgis_io.catalog_io import (
    Cancelled, RecordImages, add_or_choose, footprint, mark_scene, open_joined, open_located, open_record,
)
from ..qgis_io.image_joins_io import head_of, keeper_of, missing_scenes, units_of
from ..qgis_io.geometry import fit_map
from ..qgis_io.tasks import error_text, run_task
from .alert_feed import AlertFeed
from .building_feed import BuildingFeed
from .docks import PluginDock, ask_no, plain_label, plain_tip
from .flow_layout import FlowLayout
from .list_views import column_menus
from .request_feed import RequestFeed
from .watch_dialog import PointWatchDialog, WatchAreaDialog, WatchDialog

TITLE = "通知"
PLAN = "plan"
#: The newest notices listed in the dock (all of them are on the 新着画像 page): with the images there before a
#: watch was set there can be tens of thousands, too many for a list rebuilt each time one is read.
DOCK_ROWS = 2000


def _now() -> float:
    return time.time() * 1000


class NoticesDock(PluginDock):
    def __init__(self, iface, context, open_settings: Callable[[], None], parent=None):
        super().__init__("SatObsNotices", TITLE, context, open_settings, parent)
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self._store: Optional[WatchStore] = None
        self._checking = False
        #: A check asked for while one runs (None: none; else whether forced), run when that one ends.
        self._again: Optional[bool] = None
        self._closed = False
        #: Told the number of unread notices whenever it may have changed (the plugin puts it on the toolbar button).
        self.unread_changed: Optional[Callable[[int], None]] = None
        #: Opens an image of a notice with the image catalog dock's folder dialog (set by the plugin).
        self.choose_folder = None
        #: Which of a record's images to open (the image catalog dock's); all without it.
        self.choose_images = None
        #: The area drawn in the image catalog dock (its ring, WGS 84; set by the plugin), offered by 「範囲の変更…」.
        self.drawn_area: Optional[Callable[[], Optional[list]]] = None
        #: Told the notices (newest first) whenever the lists are read again (the 新着画像 page beside the map).
        self.refreshed: list[Callable[[list], None]] = []
        #: Shows the 新着画像 page (set by the plugin): the message bar's 「見る」 when new images came.
        self.show_feed: Optional[Callable[[], None]] = None
        self._tasks: list = []

        tabs = QTabWidget()
        self.body.addWidget(tabs, 1)

        page = QWidget()
        v = QVBoxLayout(page)
        self.notices = QTreeWidget()
        self.notices.setHeaderLabels([self.tr("発見"), self.tr("監視"), self.tr("画像 ID"), self.tr("撮像日時"), self.tr("センサー")])
        self.notices.setRootIsDecorated(False)
        self.notices.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.notices.itemDoubleClicked.connect(lambda item, column: self.open_notices([item.data(0, Qt.ItemDataRole.UserRole)]))
        v.addWidget(self.notices, 1)
        self.more = plain_label(QLabel())
        self.more.setWordWrap(True)
        self.more.hide()
        v.addWidget(self.more)
        # The columns shown, hidden and in order from the header's right-click menu, kept per user.
        self.notices_columns = column_menus("notices", self.notices, self)
        # Wraps at a narrow dock (in a row, the dock at its usual width scrolled sideways).
        row = FlowLayout()
        for text, tip, slot in [
                (self.tr("開く"), self.tr("選んだ新着画像をレイヤーとして開く（ダブルクリックでも）。画像ファイルなしのカタログの画像は、ファイルなしで観測記録へ"), lambda: self.open_notices(self.chosen_notices())),
                (self.tr("範囲へ移動"), self.tr("選んだ新着画像の範囲へ地図を移動"), self.zoom_to_chosen),
                (self.tr("既読"), self.tr("選んだ新着画像を既読に"), self.mark_chosen_read),
                (self.tr("すべて既読"), self.tr("一覧の新着画像をすべて既読に"), lambda: self.mark(None)),
                (self.tr("削除"), self.tr("選んだ新着画像を一覧から除外（画像そのものは残る）"), self.delete_chosen_notices)]:
            button = QPushButton(text)
            button.setToolTip(tip)
            button.clicked.connect(slot)
            row.addWidget(button)
        v.addLayout(row)
        tabs.addTab(page, self.tr("新着画像"))

        page = QWidget()
        v = QVBoxLayout(page)
        self.watches = QTreeWidget()
        self.watches.setHeaderLabels([self.tr("名前"), self.tr("条件"), self.tr("最終確認"), self.tr("失敗の理由")])
        self.watches.setRootIsDecorated(False)
        self.watches.itemChanged.connect(self._watch_toggled)
        v.addWidget(self.watches, 1)
        self.watches_columns = column_menus("notice-watches", self.watches, self)
        row = QHBoxLayout()
        for text, tip, slot in [
                (self.tr("名前の変更"), "", self.rename_chosen),
                (self.tr("範囲の変更…"), self.tr("選んだ監視の範囲を、レイヤーの今の形や表示範囲で置き換え（新しい範囲にすでにある画像は既読で表示）"),
                 self.change_chosen_area),
                (self.tr("削除"), "", self.delete_chosen_watch),
                (self.tr("今すぐ確認"), "", lambda: self.check(force=True))]:
            button = QPushButton(text)
            if tip:
                button.setToolTip(tip)
            button.clicked.connect(slot)
            row.addWidget(button)
        v.addLayout(row)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        v.addWidget(self.status)
        tabs.addTab(page, self.tr("監視条件"))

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
        self.tabs = tabs
        self._show_requests_tab()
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

        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.check())
        context.configChanged.connect(self._config_changed)

    # --- Store ------------------------------------------------------------------------------------

    def store(self) -> WatchStore:
        gpkg = self.context.gpkg()
        if self._store is None or self._store.gpkg is not gpkg:  # (another one: 練習モード switched on or off)
            self._store = WatchStore(gpkg)
        return self._store

    def showEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().showEvent(event)
        self._shown_changed(True)

    def hideEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().hideEvent(event)
        self._shown_changed(False)

    def _shown_changed(self, shown: bool) -> None:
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
        minutes = self.context.config.watch_interval
        self.timer.start(int(minutes * 60 * 1000))
        self.refresh()
        # At start (and after the settings change): the watches due are checked.
        QTimer.singleShot(0, lambda: self.check())

    def _start(self, description: str, work, done, failed=None) -> None:
        task = run_task(description, work, done, failed or (lambda m: self.status.setText(self.tr("{what}に失敗: {m}").format(what=description, m=m))))
        self._tasks.append(task)
        task.taskCompleted.connect(lambda: self._tasks.remove(task) if task in self._tasks else None)
        task.taskTerminated.connect(lambda: self._tasks.remove(task) if task in self._tasks else None)

    def catalog_for(self, watch: CatalogWatch) -> Optional[CatalogConfig]:
        """The settings file's catalog of a watch (same URL): its token and field names as they are now."""
        return next((c for c in self.context.config.image_catalogs if c.url == watch.catalog.url), None)

    def _ask_for(self, client):
        def ask_for(watch: CatalogWatch):
            current = self.catalog_for(watch)
            catalog = current or watch.catalog
            token = None
            return replace(watch, catalog=catalog), lambda url, params: client.ask(url, params, token)

        return ask_for

    # --- Checking ---------------------------------------------------------------------------------

    def check(self, force: bool = False) -> None:
        """
        Checks the watches due (every enabled one when `force`) in a task. Asked
        while a check runs, it runs once that one ends (a watch added or the
        catalog changed meanwhile is not left until the next round).
        """
        if self._checking:
            self._again = bool(self._again) or force
            return
        if self.context.loading or self._closed:
            return
        try:
            store = self.store()
        except Exception as error:  # noqa: BLE001 (no GeoPackage: nothing to check)
            self.status.setText(error_text(error))
            return
        if not any(w.enabled for w in store.watches()):
            return
        self._checking = True
        client = self.context.esri()
        ask_for = self._ask_for(client)
        interval = self.context.config.watch_interval * 60 * 1000

        def work(task):
            return check_due(store, ask_for, interval, force, cancelled=task.isCanceled)

        def done(checked: Checked) -> None:
            self._checking = False
            self.refresh()
            self._say_new(checked)
            self.status.setText(self.tr("確認済み（{t}）").format(t=time_text(_now())))
            self._check_again()

        def failed(message: str) -> None:
            self._checking = False
            self.refresh()
            self.status.setText(self.tr("新着画像の確認に失敗: {m}").format(m=message))
            self._check_again()

        self._start(self.tr("新着画像の確認"), work, done, failed)

    def _say_new(self, checked: Checked) -> None:
        """
        「新着画像 n 件」 in the message bar (and the images already there that
        were listed, how many left out), with 「見る」 (the 新着画像 page) when the plugin has it.
        """
        parts = []
        if checked.new:
            parts.append(self.tr("新着画像 {n} 件").format(n=checked.new))
        if checked.earlier:
            parts.append(self.tr("監視の設定前からある画像 {n} 件を一覧に（既読）").format(n=checked.earlier))
        if checked.left:
            parts.append(self.tr("設定前からある画像のうち古い {n} 件は、多すぎるため一覧に未表示（範囲や条件で絞ると表示）").format(n=checked.left))
        if not parts:
            return
        bar = self.iface.messageBar()
        text = " ・ ".join(parts)
        if self.show_feed is None:
            bar.pushInfo(TITLE, text)
            return
        widget = bar.createMessage(TITLE, text)
        button = QPushButton(self.tr("表示"))
        button.setToolTip(self.tr("新着画像を地図の場所の大きな画面（カード）で表示"))

        def look() -> None:
            self.show_feed()
            try:
                bar.popWidget(widget)
            except RuntimeError:  # closed meanwhile
                pass

        button.clicked.connect(look)
        widget.layout().addWidget(button)
        bar.pushWidget(widget, Qgis.MessageLevel.Info, 10)

    def _check_again(self) -> None:
        again, self._again = self._again, None
        if again is not None:
            self.check(force=again)

    # --- Lists ------------------------------------------------------------------------------------

    def refresh(self) -> None:
        try:
            store = self.store()
            notices, watches = store.notices(), store.watches()
        except Exception as error:  # noqa: BLE001
            self.status.setText(error_text(error))
            return
        self.notices.clear()
        bold = QFont()
        bold.setBold(True)
        before = self.tr("設定前から")
        for n in notices[:DOCK_ROWS]:
            item = QTreeWidgetItem([before if n.earlier else time_text(n.found), n.watch_name, n.image_id, time_text(n.acquired), n.sensor])
            item.setData(0, Qt.ItemDataRole.UserRole, n)
            if not n.read:
                for c in range(5):
                    item.setFont(c, bold)
            self.notices.addTopLevelItem(item)
        self.more.setText(self.tr("新しい {shown} 件を表示（全 {n} 件。すべては「新着画像」の画面で）").format(
            shown=f"{DOCK_ROWS:,}", n=f"{len(notices):,}"))
        self.more.setVisible(len(notices) > DOCK_ROWS)
        self.watches.blockSignals(True)
        self.watches.clear()
        for w in watches:
            last = time_text(w.last_checked) if w.last_checked is not None else self.tr("未確認")
            if w.past is not None and w.last_checked is not None:
                last += self.tr("（設定前からある画像はまだ）")
            elif w.past_left:
                last += self.tr("（設定前からある古い {n} 件は多すぎて未表示）").format(n=f"{w.past_left:,}")
            item = QTreeWidgetItem([w.name, conditions_text(w.catalog, w.conditions, w.areas, area_layer=w.area_layer), last, w.last_error or ""])
            item.setData(0, Qt.ItemDataRole.UserRole, w.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(0, Qt.CheckState.Checked if w.enabled else Qt.CheckState.Unchecked)
            # Layer names and SQL conditions shown as they are (a tooltip reads text that looks like HTML as HTML).
            item.setToolTip(1, plain_tip(item.text(1)))
            self.watches.addTopLevelItem(item)
        self.watches.blockSignals(False)
        for c in range(4):
            self.notices.resizeColumnToContents(c)
        if self.unread_changed:
            self.unread_changed(sum(1 for n in notices if not n.read))
        for told in list(self.refreshed):
            told(notices)

    def chosen_notices(self) -> list[WatchNotice]:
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
            self.store().delete_notices(ids)
            self.refresh()

    def zoom_to_chosen(self) -> None:
        if self.zoom_to_notices(self.chosen_notices()):
            self.mark_chosen_read()

    def complete(self, notices) -> list:
        """`notices` with their images (those of the lists are without; see WatchStore.notices)."""
        try:
            return self.store().complete(list(notices))
        except Exception:  # noqa: BLE001 (the GeoPackage gone: those that have them)
            return [n for n in notices if n.complete]

    def zoom_to_notices(self, notices) -> bool:
        """The map moved to the footprints of `notices` (a margin around them); False when none has one."""
        box: Optional[QgsRectangle] = None
        for n in self.complete(notices):
            g = footprint(n.feature.get("geometry"))
            if g is None:
                continue
            if box is None:
                box = QgsRectangle(g.boundingBox())
            else:
                box.combineExtentWith(g.boundingBox())
        if box is None:
            return False
        if not fit_map(self.canvas, box.buffered(max(box.width(), box.height()) * 0.2 + 0.001)):
            return False
        self.canvas.refresh()
        return True

    #: The 「観測記録」 dock (plugin.py sets it): the images of a catalog without image files go there.
    observations: Optional[Callable[[], object]] = None

    def open_notices(self, notices, later: Optional[Callable[[list], object]] = None) -> list:
        """
        Opens the images of notices as raster layers (the imaging plan's
        notices are moved to); those of a catalog without image files
        (`imageFiles: false`) go to 観測記録 without their files. A scene of a
        joined image (結合画像) opens the joined image: when its joined image or
        that's other scenes are to be read first (a task), [] at once and
        `later(layers)` once opened.
        """
        layers, problems = [], []
        notices = self.complete(notices)
        keeper = keeper_of(self.context)
        found = []
        for n in notices:
            if n.kind == PLAN:
                continue
            catalog = self.catalog_of_notice(n)
            if catalog is None:
                problems.append(self.tr("{id} のカタログは現在は使われていない（管理者に連絡: imageCatalogs）").format(id=n.image_id))
                continue
            found.append((catalog, record_of(n.feature, catalog.fields)))
        records = [r for _c, r in found]
        ids = [(r.id or "").strip() for r in records if (r.id or "").strip()]
        scenes = getattr(self, "_scenes_read", {})
        if ids and not keeper.shared and not keeper.fresh(ids):
            keeper.lookup(ids)  # (this PC's file: at once)
        if ids and not getattr(self, "_joins_ready", False) and (not keeper.fresh(ids) or missing_scenes(keeper, records, scenes)):
            client = self.context.esri()
            asks: dict[int, tuple] = {}
            for c, r in found:
                asks.setdefault(id(c), (c, []))[1].append(r)

            def work(task):
                out = {}
                for c, rs in asks.values():
                    out.update(keeper.scenes_for(client, c, rs, task.isCanceled))
                return out

            def read(out) -> None:
                self._scenes_read = out
                keeper.changed.emit()
                self._joins_ready = True
                try:
                    opened = self.open_notices(notices)
                finally:
                    self._joins_ready = False
                if later is not None:
                    later(opened)

            def failed(message: str) -> None:
                text = self.tr("結合画像の表を読めないので開かない（結合されたシーンを 1 枚ずつ開くと記録が分かれる）: {m}").format(m=message)
                self.status.setText(text)
                self.iface.messageBar().pushWarning(TITLE, plain_tip(text))

            self._start(self.tr("結合画像の確認"), work, read, failed)
            return []
        by_catalog: dict[int, tuple] = {}
        for c, r in found:
            by_catalog.setdefault(id(c), (c, []))[1].append(r)
        units = [(catalog, join, rs) for catalog, rs_of in by_catalog.values() for join, rs in units_of(keeper, rs_of, scenes) if rs]
        # Their raw data in another system: recorded on without their files.
        without = [(join, rs) for catalog, join, rs in units if not catalog.image_files]
        for catalog, join, rs in units:
            if catalog.image_files and self._open_unit(join, rs, catalog, layers, problems) is Cancelled:
                break
        if without:
            listed = [i for i in (listed_image(rs[0]) if join is None else joined_listed(join, rs) for join, rs in without) if i is not None]
            dock = self.observations() if self.observations else None
            if not listed or dock is None or dock.list_catalog_images(listed) is None:
                problems.append(self.tr("ファイルのない画像 {n} 件の観測記録への追加に失敗（画像 ID か記録の保存先なし）").format(n=len(without)))
        if any(n.kind == PLAN for n in notices):
            self.zoom_to_notices([n for n in notices if n.kind == PLAN])
        self.mark([n.id for n in notices])
        if problems:
            self.iface.messageBar().pushWarning(TITLE, plain_tip(" / ".join(problems)))
        return layers

    def _open_unit(self, join, rs, catalog, layers: list, problems: list):
        """One image of open_notices opened (a joined image: all its scenes); Cancelled when a choice was cancelled."""
        record = rs[0] if join is None else head_of(join, rs)
        try:
            if join is None:
                opened = open_record(record, catalog, self.context.config.path_mappings, self.choose_folder or (lambda m: None),
                                     self.choose_images, problems, names=self.context.known_names())
            else:
                opened = open_joined(join, rs, catalog, self.context.config.path_mappings, self.choose_folder or (lambda m: None),
                                     self.choose_images, problems, names=self.context.known_names())
        except Cancelled:
            return Cancelled
        except PathError as error:
            problems.append(str(error))
            return None
        # An image open already: chosen rather than added twice (操作性点検 3).
        opened, there = add_or_choose(opened, record)
        overview_queue.request(opened, self.context.config.overviews, self.iface.messageBar())
        layers += opened + there
        return None

    def catalog_of_notice(self, notice) -> Optional[CatalogConfig]:
        """The settings file's catalog of a notice: its watch's, else the one of the same name."""
        watch = self.store().watch(notice.watch_id)
        return (self.catalog_for(watch) if watch else None) or next(
            (c for c in self.context.config.image_catalogs if c.label == notice.catalog_label), None)

    def open_notice_files(self, notice, where: RecordImages, files: Optional[list[str]] = None) -> list:
        """
        Some files of a notice's image, found already (新着画像のカードの「画像ファイル」):
        opened as raster layers like 「開く」 (read; why not in the message bar).
        """
        catalog = self.catalog_of_notice(notice)
        problems: list[str] = []
        opened: list = []
        notice = next(iter(self.complete([notice])), notice)
        if catalog is None:
            problems.append(self.tr("{id} のカタログは現在は使われていない（管理者に連絡: imageCatalogs）").format(id=notice.image_id))
        else:
            record = record_of(notice.feature, catalog.fields)
            try:
                opened = open_located(record, catalog, where, files, problems)
            except PathError as error:
                problems.append(str(error))
            join = keeper_of(self.context).of((record.id or "").strip())
            if join is not None and opened:
                # A scene of a joined image (結合画像) as read: its files the joined image's (its records on that image).
                for layer in opened:
                    mark_scene(layer, join.id, record.id.strip())
                record = head_of(join, [record])
            if opened:
                added, there = add_or_choose(opened, record)
                overview_queue.request(added, self.context.config.overviews, self.iface.messageBar())
                opened = added + there
        self.mark([notice.id])
        if problems:
            self.iface.messageBar().pushWarning(TITLE, plain_tip(" / ".join(problems)))
        return opened

    def _chosen_watch_id(self) -> Optional[str]:
        item = self.watches.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item else None

    def _watch_toggled(self, item: QTreeWidgetItem, column: int) -> None:
        watch = self.store().watch(item.data(0, Qt.ItemDataRole.UserRole))
        if watch is None:
            return
        on = item.checkState(0) == Qt.CheckState.Checked
        if on != watch.enabled:
            self.store().put_watch(replace(watch, enabled=on))

    def rename_chosen(self) -> None:
        watch = self.store().watch(self._chosen_watch_id() or "")
        if watch is None:
            return
        name, ok = QInputDialog.getText(self, self.tr("名前の変更"), self.tr("監視の名前"), text=watch.name)
        if ok and name.strip():
            self.store().put_watch(replace(watch, name=name.strip()))
            self.refresh()

    def change_chosen_area(self) -> None:
        """
        「範囲の変更…」: the chosen watch over another area (a layer's shape as
        it is now, the map's extent, …). The images registered lately over it
        are noted first, in a task (the area stays as it was when the catalog
        cannot be asked), then those already there are listed by a check.
        """
        watch = self.store().watch(self._chosen_watch_id() or "")
        if watch is None:
            self.status.setText(self.tr("範囲を変える監視を一覧で選択"))
            return
        dialog = WatchAreaDialog(watch, self.canvas, self.drawn_area() if self.drawn_area else None, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        areas, origin = dialog.chosen()
        client = self.context.esri()
        asked, ask = self._ask_for(client)(watch)
        store = self.store()

        def work(task):
            changed = replace_areas(asked, areas, ask, area_layer=origin)
            current = store.watch(watch.id)
            if current is None:
                return False
            # A check may have run meanwhile: what it saw is kept too.
            store.put_watch(replace(current, areas=changed.areas, area_layer=changed.area_layer, past=changed.past,
                                    seen=list(dict.fromkeys(current.seen + changed.seen))[-MAX_SEEN:]))
            return True

        def done(kept) -> None:
            self.refresh()
            if kept:
                self.status.setText(self.tr("監視「{name}」の範囲を変更").format(name=watch.name))
                self.check()  # the images already over the new area listed

        self._start(self.tr("監視の範囲の変更"), work, done)

    def delete_chosen_watch(self) -> None:
        watch_id = self._chosen_watch_id()
        watch = self.store().watch(watch_id or "")
        if watch is None:
            return
        if ask_no(self, self.tr("監視の削除"),
                  self.tr("監視「{name}」を削除。条件と新着画像の一覧も消え、復元できない（画像そのものは残る）").format(name=watch.name), yes=self.tr("削除")):
            self.store().delete_watch(watch_id)
            self.refresh()

    # --- New watches ------------------------------------------------------------------------------

    def add_watch(self, catalog: CatalogConfig, types: dict, conditions: CatalogSearch, areas: list, name: str,
                  area_layer: Optional[dict] = None) -> CatalogWatch:
        """
        Keeps a new watch (`area_layer`: the layer its areas were copied from)
        and checks it once in a task: every image matching it already there
        listed (read, not announced), those to come notified.
        """
        watch = new_watch(name, CatalogConfig.from_json(catalog.to_json()), types, conditions, areas, area_layer=area_layer)
        self.store().put_watch(watch)
        self.refresh()
        client = self.context.esri()
        ask_for = self._ask_for(client)
        store = self.store()

        def work(task):
            return check_one(store, watch, ask_for, cancelled=task.isCanceled)

        def done(checked: Checked) -> None:
            self.refresh()
            error = (checked.failed or {}).get(watch.name)
            if error:
                self.status.setText(self.tr("監視「{name}」の初回の確認に失敗: {m}").format(name=watch.name, m=error))
                return
            self.status.setText(self.tr("監視「{name}」を追加（条件に合う画像 {n} 件）").format(name=watch.name, n=checked.earlier))
            self._say_new(checked)

        self._start(self.tr("新着画像の監視の追加"), work, done)
        return watch

    def watch_conditions(self, catalog: CatalogConfig, types: dict, conditions: CatalogSearch, drawn: Optional[list] = None,
                         area: Optional[str] = None, layer=None, selected_only: Optional[bool] = None) -> None:
        """
        「この条件で監視…」 of the image catalog: `drawn` the area drawn there,
        `area` the kind of area searched (offered first; the area drawn when
        not told), `layer` / `selected_only` the layer searched over (the
        active layer and its chosen features otherwise).
        """
        if layer is None:
            layer, selected_only = self.iface.activeLayer(), None
        dialog = WatchDialog(catalog, conditions, self.canvas, layer, self, drawn, area, selected_only)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        areas, origin = dialog.chosen()
        self.add_watch(catalog, types, conditions, areas, dialog.name.text().strip() or catalog.label, area_layer=origin)
        self.show()
        self.raise_()

    def watch_point(self, lon: float, lat: float) -> None:
        """「この地点の新着画像を監視…」 of the map's right-click menu."""
        catalogs = list(self.context.config.image_catalogs)
        dialog = PointWatchDialog(lon, lat, catalogs, self.store().watches(), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        area = areas_of([[lon, lat]], [])
        watch_id = dialog.chosen_watch()
        self.show()
        self.raise_()
        if watch_id:
            watch = self.store().watch(watch_id)
            if watch is None:
                return
            client = self.context.esri()
            asked, ask = self._ask_for(client)(watch)
            store = self.store()

            def work(task):
                more = add_areas(asked, area, ask)
                current = store.watch(watch.id) or watch
                store.put_watch(replace(current, areas=more.areas, seen=more.seen, past=more.past))

            def added(_r) -> None:
                self.refresh()
                self.status.setText(self.tr("監視「{name}」に地点を追加").format(name=watch.name))
                self.check()  # the images already over the point listed

            self._start(self.tr("監視への地点の追加"), work, added)
            return
        catalog = dialog.chosen_catalog()
        if catalog is None:
            return
        name = dialog.name.text().strip()
        client = self.context.esri()
        token = None
        self._start(self.tr("画像カタログの確認"), lambda task: read_catalog_layer(client, catalog, token),
                    lambda info: self.add_watch(catalog, info.types, CatalogSearch(), area, name))

    # --- The imaging plan's reminders -------------------------------------------------------------

    def add_plan_notice(self, reminder, text: str, now: Optional[float] = None) -> None:
        """A reminder of the imaging plan as a notice (「撮像計画」)."""
        now = _now() if now is None else now
        self.store().add_notices([WatchNotice(
            id=f"{PLAN}|{reminder.id}", watch_id=PLAN, watch_name=self.tr("撮像計画"), catalog_label="", found=now, read=False,
            image_id=text, acquired=reminder.time, sensor=reminder.target,
            feature={"attributes": {}, "geometry": {"rings": reminder.rings} if reminder.rings else None}, kind=PLAN,
        )], replace_existing=True)
        self.refresh()

    def close_down(self) -> None:
        # Tasks left running (a request waiting on the network) stop with the dock.
        for task in list(self._tasks):
            task.cancel()
        self.timer.stop()
        self.alerts.close_down()
        self.buildings.close_down()
        self.requests.close_down()
        try:
            QApplication.instance().applicationStateChanged.disconnect(self._app_state)
        except (TypeError, RuntimeError, AttributeError):
            pass
        # A check still waiting to start (the plugin unloaded right after showing the dock) finds the store closed.
        self._closed = True
