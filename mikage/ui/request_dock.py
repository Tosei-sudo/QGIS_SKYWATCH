"""
The 「撮像依頼」 dock: the imaging request ledger (`requestStores`). It lists
the requests (filtered by category, status and 依頼グループ) and shows them on the map;
requests are added and changed in a form; 「レイヤーから取り込み…」 takes the
areas and names of a layer's features and asks the rest once in the form
(or reads every item from a layer written out by 「レイヤーとして追加」) (docs/imaging-requests.md). The day's files are
written in a dock of its own, 「撮像計画ファイル出力」 (plan_file_dock.py). Every request to the service runs in a QgsTask.

撮像依頼の承認制 (2026-12-05, core/request/approval.py): every save made here
goes through `settle` (a 申請者's request in a group with まとめ役 is 申請中
until approved; the まとめ役's own go at once), and its action is added to
the log (`requestStores[].approvals`). まとめ役 see 「承認待ち n 件」, which
opens 「依頼の承認」 (ui/request_approval_dialog.py).
"""
from __future__ import annotations

import math
import time
from dataclasses import replace
from functools import cached_property
from typing import TYPE_CHECKING, Callable, Optional

from qgis.core import QgsProject, QgsRectangle, QgsVectorLayer
from qgis.PyQt.QtCore import QCoreApplication, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QBrush, QColor, QStandardItem, QStandardItemModel
from qgis.PyQt.QtGui import QCursor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QComboBox, QHeaderView, QLabel, QMenu, QPushButton, QTableView,
)

from ..core import edit_stamp
from ..core.esri import ConflictError, EsriError
from ..core.request.api import RequestChange, RequestRepository
from ..core.request.api import requests_of_plan
from ..core.request.api import first_group, offered
from ..core.request.api import (
    APPROVE, NotAllowed, PLAIN_STATUSES, REQUEST_PENDING, coordinated, direct, own_choices, same, save_sure, settle, waiting_approval,
)
from ..core.request.api import remembered, with_remembered
from ..core.request.api import REQUEST_KINDS as KINDS, STATUSES, ImagingRequest, jst_day, priority_text, window_text
from ..core.plan.api import kinds as kinds_in_use
from ..core.request.api import code_text, field_roles, request_of_row, row_problems
from ..core.request.api import (RequestStoreConfig, new_request_id, waiting_ids)
from ..core.request.api import from_area, previous_for
from ..core.request.api import FOLLOW_CHANGED, FOLLOW_SKIP, FOLLOW_UPDATE, follow_area, follows
from ..qgis_io.closing import delete_later
from ..qgis_io.geometry import fit_map
from ..qgis_io.org_areas_io import LAYER_PROPERTY as ORG_LAYER_PROPERTY
from ..qgis_io.request_layers import layer_rows, requests_layer
from ..qgis_io.tasks import run_task
from . import last_inputs
from .docks import SENDING_ROW, PluginDock, ask_no, menu_text, plain_label, plain_tip
from .emphasis import emphasize
from .flow_layout import FlowLayout
from .check_filter import CheckFilter
from .list_views import ListViews
from .more_menu import MoreMenu
from .memo_column import MEMO, memo_item
from .plan_overlay import PlanOverlay
from .request_groups import NO_GROUP_TEXT, GroupFilter

if TYPE_CHECKING:
    from .request_draft import DraftHost

STATUS_COLORS = {"有効": "#2563eb", "停止": "#6b7280", "完了": "#16a34a", "申請中": "#d97706", "差し戻し": "#dc2626",
                 "却下": "#7f1d1d"}
#: The list's columns; 「時間帯」 (任意・昼・夜 or its 時刻 「10:00〜14:00」) and 「メモ」 (the request's note) hidden until shown
#: from the header's menu. 「地域」: the organisation's area it was made from (共有の関心地域), ↻ when its area follows the area's shape.
TIME_OF_DAY = "時間帯"
COLUMNS = ("名前", "地域", "チーム", "管理番号", "識別番号", "区分", "達成条件", "期間", "優先度", "種別", TIME_OF_DAY, "状態", MEMO)
_STATUS = COLUMNS.index("状態")
#: The 「地域」 filter's first entries: every request, and those not made from an area.
ALL_AREAS, NO_AREA = "", "<地域なし>"
#: The mark of a request whose area follows its area's shape (地域の形に合わせる).
FOLLOW_MARK = "↻ "
#: The mark of a request whose area is not its area's (its area's shape changed, or the area is stopped or gone).
CHANGED_MARK = "⚠ "


def _now_ms() -> float:
    return time.time() * 1000


def _period(r: ImagingRequest) -> str:
    if not (math.isfinite(r.start) and math.isfinite(r.end)):
        return ""
    a, b = jst_day(r.start), jst_day(r.end)
    return f"{a.isoformat()}〜{b.isoformat()[5:] if a.year == b.year else b.isoformat()}"


def group_value(values: dict) -> dict:
    """The bulk edit's values, 「（グループなし）」 as no group."""
    if values.get("group") == NO_GROUP_TEXT:
        values = {**values, "group": ""}
    return values


class RequestDock(PluginDock):
    """The imaging requests of the ledger."""

    #: The ledger was read (共有の関心地域 counts each area's requests again).
    read_done = pyqtSignal()

    def __init__(self, iface, context, open_settings, satellites: Callable, parent=None):
        super().__init__("SatObsRequests", QCoreApplication.translate("RequestDock", "撮像依頼"), context, open_settings, parent)
        self.iface = iface
        self.canvas = iface.mapCanvas()
        #: Calls back with the satellites to plan with (the imaging plan's catalog), once they are read.
        self.satellites = satellites
        self.overlay = PlanOverlay(self.canvas)
        self.store: Optional[RequestStoreConfig] = None
        self.requests: list[ImagingRequest] = []
        self.shown: list[ImagingRequest] = []
        self.chosen: Optional[ImagingRequest] = None
        self.task = None
        #: Saves waiting for the task running (a slow server, tsudo 2026-11-28: queued, not refused): (what, work, done, failed).
        self._writes: list[tuple] = []
        #: Requests saved from here and not answered yet (送信中: shown in the list as typed): id → what the ledger has
        #: (None: nothing yet), listed again when a save does not go; and how many saves of each are not answered.
        self.sending: dict[str, Optional[ImagingRequest]] = {}
        self._unanswered: dict[str, int] = {}
        #: Of the requests saved from here: the 更新日時 each save replaced → the one it left. A save queued behind one
        #: of the same request, made from what that one showed, is based on what it left (not someone else's change).
        self._stamps: dict[str, tuple[Optional[float], Optional[float], Optional[int]]] = {}
        self.form = None
        self.import_dialog = None
        self._loaded = False
        #: The 依頼グループ of the store's table (core/request/groups.py), and whether the table was read.
        self.groups: list = []
        self.groups_read = False
        #: Opens 「依頼の承認」 (features/requests.py; None in a small assembly).
        self.approval_window: Optional[Callable] = None
        #: The ledger's names of the 時刻 (時間帯 「時刻」) its layer lacks, read with the requests (None: not known yet):
        #: the form does not offer 「時刻」 then (tsudo 2026-11-28; it was refused only at the save, E704).
        self.clock_missing: Optional[list[str]] = None
        self._build()
        context.configChanged.connect(self._config_changed)
        self.visibilityChanged.connect(self._visibility)
        self._config_changed()

    @cached_property
    def draft_host(self) -> "DraftHost":
        """依頼文から下書き on the form (ui/request_draft.py): the named areas, the ledger, the batch for several places."""
        from .request_draft import DraftHost  # (read with the first form, not at QGIS's start)

        return DraftHost(self.context, lambda: self.requests, self._draft_batch)

    @property
    def loaded(self) -> bool:
        """Whether the ledger was read (先読み and 「撮像計画ファイル出力」 ask)."""
        return self._loaded

    def _build(self) -> None:
        # Rows of filters and buttons wrap, so that a dock at its usual width shows them all without scrolling sideways.
        top = FlowLayout()
        self.store_choice = QComboBox()
        self.store_choice.setToolTip(self.tr("依頼の保存先"))
        self.store_choice.currentIndexChanged.connect(self._store_chosen)
        top.addWidget(self.store_choice)
        self.category_filter = QComboBox()
        self.category_filter.addItems([self.tr("すべての区分"), "定点", "臨時"])
        # 状態 and 依頼グループ: check boxes, several at once (rows of any of those ticked shown).
        self.status_filter = CheckFilter(self.tr("すべての状態"), [(s, s) for s in STATUSES], key="requests/status",
                                         tip=self.tr("この状態の依頼のみを表示（チェックしたもののどれか）。次回も同じ選択"))
        self.group_filter = GroupFilter("requests")
        # 地域: the requests of one organisation's area (共有の関心地域), or those of none; shown once a request has one.
        self.area_filter = QComboBox()
        self.area_filter.setToolTip(self.tr("この地域（共有の関心地域）から作成した依頼のみを表示"))
        self.area_filter.addItem(self.tr("すべての地域"), ALL_AREAS)
        self.area_filter.setVisible(False)
        self.area_filter.currentIndexChanged.connect(lambda _: self.render())
        self.category_filter.currentIndexChanged.connect(lambda _: self.render())
        for c in (self.category_filter, self.status_filter, self.group_filter, self.area_filter):
            top.addWidget(c)
        # 「依頼グループ…」: the groups of the table listed, added and changed (2026-11-23); shown while there is a table.
        self.groups_button = QPushButton(self.tr("チーム…"))
        self.groups_button.setToolTip(self.tr("チームの一覧を表示。依頼する人と撮像計画の担当は、チームの作成・名前やメンバーの変更も可能"))
        self.groups_button.clicked.connect(lambda: self.group_editor() if self.group_editor else None)
        top.addWidget(self.groups_button)
        # 撮像依頼の承認制: the requests waiting for this user's approval (まとめ役 only), opening 「依頼の承認」.
        self.approvals_button = QPushButton(self.tr("承認待ち"))
        self.approvals_button.setToolTip(self.tr("自分がまとめ役のチームの申請中の依頼を一覧で表示して、承認・差し戻し・却下"))
        self.approvals_button.clicked.connect(lambda: self.approval_window() if self.approval_window else None)
        self.approvals_button.setVisible(False)
        top.addWidget(self.approvals_button)
        for c in (self.status_filter, self.group_filter):
            c.changed.connect(self.render)
        self.body.addLayout(top)
        # Request names (others' text) and the services' messages: shown as written, never as HTML.
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.body.addWidget(self.status)
        self.model = QStandardItemModel(self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        # Ctrl / Shift + click chooses several, for 「一括編集」.
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.selectionModel().currentRowChanged.connect(lambda current, _: self._row(current.row()))
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._update_buttons())
        self.table.doubleClicked.connect(lambda _: self.edit())
        self.body.addWidget(self.table, 1)
        # 「ビュー」: the columns and the filters kept under a name (per user). 「メモ」 hidden until shown (tsudo 2026-11-24),
        # 「時間帯」 too (most requests: 任意).
        self.views = ListViews("requests", self.table, {"category": self.category_filter, "status": self.status_filter,
                                                        "group": self.group_filter, "area": self.area_filter}, None, self,
                               hidden=(self.tr(TIME_OF_DAY), self.tr(MEMO)))
        top.addWidget(self.views.button)

        edit = FlowLayout()
        self.new_button = emphasize(QPushButton(self.tr("新規…")))
        self.new_button.clicked.connect(lambda: self.edit(new=True))
        self.edit_button = QPushButton(self.tr("編集…"))
        self.edit_button.clicked.connect(lambda: self.edit())
        self.delete_button = QPushButton(self.tr("削除"))
        self.delete_button.setToolTip(self.tr("選択した依頼を保存先から削除"))
        self.delete_button.clicked.connect(self._delete_clicked)
        self.bulk_button = QPushButton(self.tr("一括編集…"))
        self.bulk_button.setToolTip(self.tr("選択した依頼（Ctrl・Shift + クリックで複数）の優先度・状態・種別をまとめて変更"))
        self.bulk_button.clicked.connect(lambda: self.bulk_edit())
        self.reload_button = QPushButton(self.tr("最新を取得"))
        self.reload_button.clicked.connect(lambda: self.reload())
        self.event_button = QPushButton(self.tr("イベントに追加"))
        self.event_button.setToolTip(self.tr("選択した依頼を対応中のイベント（地震対応など）に追加"))
        self.event_button.clicked.connect(lambda: self.add_to_event())
        self.import_button = QPushButton(self.tr("レイヤーから取り込み…"))
        self.import_button.setToolTip(self.tr("レイヤーと名前・管理番号・識別番号の属性を選択し、地物の範囲と名前・番号で依頼を登録。"
                                              "期間・優先度・衛星などは入力画面でまとめて指定"))
        self.import_button.clicked.connect(lambda: self.import_layer())
        #: The side of a point feature's square last used.
        self.point_km = 10.0
        self.export_button = QPushButton(self.tr("レイヤーとして追加"))
        self.export_button.setToolTip(self.tr("一覧に表示中の依頼を一時レイヤーとして追加（区分で「定点」を選択すると定点のみ）"))
        self.export_button.clicked.connect(lambda: self.export_layer())
        # 地域の形に合わせる: what MIKAGE did to the requests' areas when their areas' shapes changed (shown with the table).
        self.changes_button = QPushButton(self.tr("範囲の変更記録…"))
        self.changes_button.setToolTip(self.tr("地域の形が変わって依頼の範囲を合わせた記録。合わせた変更の取り消しが可能"))
        self.changes_button.clicked.connect(lambda: self.area_changes())
        # One row (tsudo 2026-12-01, 同時に出る UI を減らす): 新規・編集・最新を取得; the rest in 「その他 ▾」 and the list's right-click.
        self.more = MoreMenu(self, [self.bulk_button, self.delete_button, None, self.event_button, self.changes_button, None,
                                    self.import_button, self.export_button])
        for b in (self.new_button, self.edit_button, self.reload_button, self.more.button):
            edit.addWidget(b)
        self.body.addLayout(edit)
        self.more.add_to(self.table, [self.edit_button])

        self._update_buttons()

    # --- Stores ---------------------------------------------------------------------------------

    def _config_changed(self) -> None:
        stores = self.context.config.request_stores
        self.store_choice.blockSignals(True)
        self.store_choice.clear()
        for s in stores:
            self.store_choice.addItem(s.label)
        self.store_choice.blockSignals(False)
        self.store_choice.setVisible(len(stores) > 1)
        self.store = stores[0] if stores else None
        self.requests, self.chosen, self._loaded = [], None, False
        self._forget_sending()
        self.clock_missing = None
        self.groups, self.groups_read = [], False
        self.render()
        if self.store is None:
            self.status.setText(self.tr("撮像依頼の保存先が未設定（管理者に連絡: requestStores）［E703］"))
        elif self.isVisible():
            self.reload()

    def _visibility(self, visible: bool) -> None:
        if visible and self.store is not None and not self._loaded:
            self.reload()
        if not visible:
            self.overlay.unpaint()
            self.canvas.refresh()
        else:
            # (isVisible() may still say no while the dock's tab is being brought up.)
            self.draw(shown=True)

    def _store_chosen(self, index: int) -> None:
        stores = self.context.config.request_stores
        self.store = stores[index] if 0 <= index < len(stores) else None
        self.chosen, self._loaded = None, False
        self._forget_sending()
        self.clock_missing = None
        self.groups, self.groups_read = [], False
        self.reload()

    def _forget_sending(self) -> None:
        """
        Another ledger (or the settings read again): the saves of the one left are not this one's to show as
        送信中 (their answers go to no list: _save). Its requests are read again when chosen again.
        """
        self.sending.clear()
        self._unanswered.clear()
        self._stamps.clear()

    def _start(self, what: str, work, done, failed=None, wait: bool = False) -> bool:
        """
        Runs `work` in a task (`done` with its result, `failed` with why). One at a time: a read is refused while
        another task runs or a save waits (False: tried again, _again); a save (`wait`) waits its turn, before the reads.
        """
        if self.task is not None or (self._writes and not wait):
            if wait:
                self._writes.append((what, work, done, failed))
                return True
            return False

        def finish(result):
            self.task = None
            self._update_buttons()
            try:
                done(result)
            finally:
                self._next_write()

        def fail(message):
            self.task = None
            self._update_buttons()
            try:
                (failed or self.status.setText)(message)
            finally:
                self._next_write()

        self.task = run_task(what, work, finish, fail)
        self._update_buttons()
        return True

    def _next_write(self) -> None:
        if self.task is None and self._writes:
            self._start(*self._writes.pop(0), wait=True)

    def _again(self, call: Callable[[], None]) -> None:
        """
        `call` in 300 ms (a task of the dock's runs now), on a timer of the dock's own: gone with it. QTimer.singleShot's
        ran after the plugin was unloaded meanwhile (RuntimeError: the dock was deleted).
        """
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(call)
        timer.timeout.connect(timer.deleteLater)
        timer.start(300)

    def repository(self) -> RequestRepository:
        """The store's reads and writes (データ窓口)."""
        return RequestRepository(self.context.esri(), self.store, None)

    def reload(self, then: Optional[Callable[[], None]] = None, failed: Optional[Callable[[str], None]] = None) -> None:
        """Reads the ledger again (`then` once read, `failed` with the reason when it cannot be)."""
        store = self.store
        if store is None:
            return
        self.status.setText(self.tr("{label} から依頼を取得中…").format(label=store.label))
        repo = self.repository()

        def work(task):
            requests = repo.load_requests(task.isCanceled)
            groups, note = repo.read_groups(task.isCanceled)
            try:
                clock = repo.clock_missing()  # (the layer's names, as just read)
            except EsriError:
                clock = None  # not known: refused at the save as before
            return requests, groups, note, clock

        def done(result):
            if store is not self.store:
                return
            requests, groups, note, clock = result
            # Being saved from here (read before it went): as typed until the ledger answers.
            shown = {r.id: r for r in self.requests if r.id in self.sending}
            requests = [shown.pop(r.id, r) for r in requests] + list(shown.values())
            self.requests, self._loaded = requests, True
            self.clock_missing = clock
            self._shapes_asked = False
            if groups is not None:
                self.groups, self.groups_read = groups, True
            self.group_filter.set_groups(self.groups, (r.group for r in requests))
            self._update_buttons()
            chosen = self.chosen.id if self.chosen else None
            self.chosen = next((r for r in requests if r.id == chosen), None)
            self.render()
            active = sum(1 for r in requests if r.status == "有効")
            text = self.tr("{label}: {n} 件（有効 {a} 件）").format(label=store.label, n=len(requests), a=active)
            pending = sum(1 for r in requests if r.status == REQUEST_PENDING)
            if pending:
                text += self.tr("。申請中 {p} 件").format(p=pending)
            self.status.setText(text + (f"。{note}" if note else ""))
            self.read_done.emit()
            if then:
                then()

        def not_read(m):
            self.status.setText(self.tr("取得に失敗: {m}").format(m=m))
            if failed:
                failed(m)

        if not self._start(self.tr("撮像依頼の取得"), work, done, not_read):
            self._again(lambda: self.reload(then, failed))

    # --- The list -------------------------------------------------------------------------------

    def zone_changed(self) -> None:
        """時刻の表示 changed (日本時間・UTC): the list drawn again in it (ui/docks.py)."""
        super().zone_changed()
        self.render()

    def render(self) -> None:
        # Requests put in from elsewhere (the 「撮像計画ファイル出力」 dock's read): their groups listed too.
        self.group_filter.set_groups(self.groups, (r.group for r in self.requests), force=False)
        cat = self.category_filter.currentText()
        # Those chosen in the list (several with Ctrl / Shift) and still shown stay chosen (操作性点検の再検証, tsudo
        # 2026-11-23: one filtered out let go of the others too).
        was_selected = {r.id for r in self.selected()} if self.shown else set()
        self._fill_areas()
        area = self.area_filter.currentData() or ALL_AREAS
        self.shown = [r for r in self.requests if (self.category_filter.currentIndex() == 0 or r.category == cat)
                      and self.status_filter.passes(r.status) and self.group_filter.passes(r.group)
                      and (area == ALL_AREAS or (r.named_area_id.strip().upper() or NO_AREA) == area)]
        if self.chosen is not None and not any(r is self.chosen for r in self.shown):
            # Filtered out: no longer the one 「編集…」「削除」 act on, unseen (操作性点検 9, tsudo 2026-11-23);
            # another one chosen with it and still shown is.
            self.chosen = next((r for r in self.shown if r.id in was_selected), None)
        self.model.clear()
        self.model.setHorizontalHeaderLabels([self.tr(h) for h in COLUMNS])
        chosen_row = -1
        try:
            # Saved while the ledger could not be reached, waiting to be sent (core/offline.py): marked blue.
            waiting = waiting_ids(self.context.esri(), self.store) if self.store is not None else set()
        except Exception:  # noqa: BLE001
            waiting = set()
        marks = self.area_marks()
        for i, r in enumerate(self.shown):
            prio = priority_text(r.effective) + (f"・繰上 {r.boost}" if r.boost else "")
            mark = marks.get(r.id)
            late = self.tr("（送信中）") if r.id in self.sending else self.tr("（送信待ち）") if r.id in waiting else ""
            items = [QStandardItem(t) for t in (r.name + late,
                                                (CHANGED_MARK if mark else "") + self.area_text(r),
                                                r.group, r.management_no, r.identification_no,
                                                r.category + (f"（{r.repeat}）" if r.category == "定点" else ""),
                                                r.achieve, _period(r), prio, r.kind, window_text(r), r.status)] + [memo_item(r.note)]
            items[_STATUS].setForeground(QBrush(QColor(STATUS_COLORS.get(r.status, "#2563eb"))))
            if r.note:
                items[0].setToolTip(plain_tip(r.note))
            if r.named_area_id:
                tip = self.tr("地域の管理番号 {id}（{how}）").format(
                    id=r.named_area_id, how=self.tr("範囲は地域の形に合わせる") if r.area_follow else self.tr("範囲は依頼のもの"))
                if mark is not None:
                    tip += "\n" + self.mark_text(mark)
                    items[1].setForeground(QBrush(QColor("#b45309")))
                items[1].setToolTip(plain_tip(tip))
            if r.id in self.sending:
                for item in items:
                    item.setBackground(QBrush(QColor(SENDING_ROW)))
                items[0].setToolTip(self.tr("送信中（台帳の応答待ち。そのまま操作を継続可能）"))
            elif r.id in waiting:
                for item in items:
                    item.setBackground(QBrush(QColor("#dbeafe")))
                items[0].setToolTip(self.tr("送信待ち（未送信）"))
            self.model.appendRow(items)
            if r is self.chosen:
                chosen_row = i
        sel = self.table.selectionModel()
        sel.blockSignals(True)
        if chosen_row >= 0:
            self.table.selectRow(chosen_row)
        for i, r in enumerate(self.shown):
            if r.id in was_selected and i != chosen_row:
                sel.select(self.model.index(i, 0), sel.SelectionFlag.Select | sel.SelectionFlag.Rows)
        sel.blockSignals(False)
        self.draw()
        self._update_buttons()

    # --- 共有の関心地域 (the organisation's areas) ---------------------------------------------------

    #: The organisation's areas (qgis_io/org_areas_io.OrgAreaBook, ports.OrgAreasPort): features/requests.py sets it.
    org_areas: Callable[[], object] = staticmethod(lambda: None)

    def area_book(self):
        """The organisation's areas (None without the named area layer); its changes shown in the list."""
        book = self.org_areas()
        if book is None or getattr(book, "settings", None) is None:
            return None
        if getattr(self, "_watched_book", None) is not book:
            self._watched_book = book
            book.changed.connect(self._areas_changed)
        return book

    def _areas_changed(self) -> None:
        self._shapes_asked = False
        try:
            if self.isVisible() and any(r.named_area_id for r in self.requests):
                self.render()
        except RuntimeError:  # the dock is gone
            pass

    def area_name(self, area_id: str) -> str:
        """An area's name as read (its 管理番号 while the areas are not read, or when it is not there)."""
        book = self.area_book()
        if not area_id:
            return ""
        area = book.find_id(area_id) if book is not None and book.areas is not None else None
        return area.name if area is not None and area.name else area_id

    def area_text(self, r: ImagingRequest) -> str:
        """The 「地域」 column: the area's name, ↻ when the request's area follows its shape."""
        if not r.named_area_id:
            return ""
        return (FOLLOW_MARK if r.area_follow else "") + self.area_name(r.named_area_id)

    def area_marks(self) -> dict:
        """
        The requests whose area is not their area's (地域の形に合わせる), by id
        (core/request/area_follow.Follow): its shape changed (and it was not
        followed yet, or the request does not follow it), or the area is
        stopped, gone, or its 管理番号 on two rows. The areas' shapes are read
        once when they are not (the list shown again then).
        """
        linked = [r for r in self.requests if r.named_area_id and r.status in ("有効", "停止", "申請中", "差し戻し")]
        book = self.area_book() if linked else None
        if book is None or book.areas is None:
            return {}
        ids = {r.named_area_id.strip().upper() for r in linked}
        rows: dict[str, list] = {}
        for a in book.areas:
            key = (a.id or "").strip().upper()
            if key in ids:
                rows.setdefault(key, []).append(a)
        missing = [a for found in rows.values() for a in found if a.rings is None]
        if missing and not self._shapes_asked:
            self._shapes_asked = True
            book.shapes(missing, lambda _areas: self.render(), lambda _m: None)
            return {}
        return {f.request.id: f for f in follows(linked, rows, ids)}

    #: Whether the shapes of the requests' areas were asked for (once per read of the ledger).
    _shapes_asked = False

    def mark_text(self, f) -> str:
        if f.action == FOLLOW_UPDATE:
            return self.tr("地域「{name}」の形が変わった（次の「計算」か、共有の関心地域で地域を保存した時に合わせる）").format(name=f.area_name)
        return f.reason if f.action in (FOLLOW_SKIP, FOLLOW_CHANGED) else ""

    def follow_area(self, area_id, then: Optional[Callable[[object], None]] = None, show: bool = True) -> bool:
        """
        An area saved in 共有の関心地域 with a new shape (`area_id`: its
        管理番号, or a list of them: 取り込み): its requests (of the
        store chosen) take it at once (有効・停止 ones following it; logged),
        the list read again and what was done shown (`show`); `then(result)`
        once done (core/request/area_follow.FollowResult). False when there is
        nothing to do it with.
        """
        from ..core.named_areas import settings_for

        store, areas = self.store, settings_for(self.context.config)
        if store is None or areas is None or not area_id:
            return False
        repo = self.repository()
        area_token = None

        def work(task):
            return follow_area(repo.client, store, repo.token, areas, area_id, _now_ms(), area_token, task.isCanceled)

        def done(result):
            if then:
                then(result)
            if not (result.saved or result.held or result.skipped or result.changed):
                return
            self.reload(lambda: self.status.setText("。".join(t for t in (result.text(), *result.problems) if t)))
            if show:
                self.show_follow(result)

        def failed(message):
            self.status.setText(self.tr("地域の形への調整に失敗: {m}").format(m=message))
            if then:
                then(None)

        if not self._start(self.tr("地域の形に合わせる"), work, done, failed):
            self._again(lambda: self.follow_area(area_id, then, show))
        return True

    def show_follow(self, result):
        """What `follow_area` did, in 「範囲の変更記録」's window (a 更新 can be undone there)."""
        from .area_follow_dialog import AreaChangeDialog, result_changes

        rows = result_changes(result, _now_ms(), edit_stamp.user_name())
        if not rows:
            return None
        self.follow_dialog = AreaChangeDialog(self, rows, self.tr("地域の形に合わせた依頼"), self.tr(
            "地域の形の変更に合わせて、紐付いた依頼の範囲を変更（有効・停止のうち、「地域の形に合わせる」がオンの依頼）。保留は次の「計算」で再試行"
            "。「更新」は取り消し可能"))
        self.follow_dialog.show()
        return self.follow_dialog

    def area_changes(self):
        """「範囲の変更記録…」: the change table's rows, the newest first."""
        from .area_follow_dialog import AreaChangeDialog

        if self.store is None or not self.store.area_changes:
            return None
        self.changes_dialog = AreaChangeDialog(self)
        self.changes_dialog.show()
        return self.changes_dialog

    def _fill_areas(self) -> None:
        """The 「地域」 filter's entries: the areas of the requests read (shown once one has an area)."""
        ids = sorted({r.named_area_id.strip().upper() for r in self.requests if r.named_area_id.strip()})
        if ids:
            book = self.area_book()
            if book is not None and book.areas is None:
                book.want()
        wanted = [(ALL_AREAS, self.tr("すべての地域"))]
        if ids:
            wanted.append((NO_AREA, self.tr("（地域なし）")))
            wanted += sorted(((i, self.area_name(i)) for i in ids), key=lambda x: (x[1].casefold(), x[0]))
        have = [(self.area_filter.itemData(i), self.area_filter.itemText(i)) for i in range(self.area_filter.count())]
        if have != wanted:
            current = self.area_filter.currentData() or ALL_AREAS
            self.area_filter.blockSignals(True)
            self.area_filter.clear()
            for data, text in wanted:
                self.area_filter.addItem(text, data)
            index = self.area_filter.findData(current)
            self.area_filter.setCurrentIndex(index if index >= 0 else 0)
            self.area_filter.blockSignals(False)
        self.area_filter.setVisible(bool(ids))

    def previous_of(self, area_id: str, leave: str = "") -> Optional[ImagingRequest]:
        """The area's request saved last (「前回と同じ条件」), but `leave`."""
        return previous_for(self.requests, area_id, leave)

    def requests_from_areas(self, areas: list):
        """
        「撮像依頼…」 of 共有の関心地域: the form with a request of each area
        (its name, shape, 担当グループ and 重要度, linked to it and following its
        shape); several in one form, saved one each. The dock in front.
        """
        if self.store is None or self.denied("requests.edit") or not areas:
            if self.store is None:
                self.status.setText(self.tr("撮像依頼の保存先が未設定（管理者に連絡: requestStores）［E703］"))
            return None
        self.show()
        self.raise_()
        book = self.area_book()
        if book is not None and any(a.rings is None for a in areas):
            self.status.setText(self.tr("地域の形を取得中…"))
            book.shapes(list(areas), self._open_area_form,
                        lambda m: self.status.setText(self.tr("地域の形は取得不可: {m}").format(m=m)))
            return None
        return self._open_area_form(list(areas))

    def request_from_outline(self, name: str, rings: list, note: str = ""):
        """
        「この建物で依頼…」 of 建物: the form with a new request over a
        building's outline (its name, the outline as 範囲, the note saying
        which building), the dock in front.
        """
        if self.store is None or self.denied("requests.edit") or not rings:
            if self.store is None:
                self.status.setText(self.tr("撮像依頼の保存先が未設定（管理者に連絡: requestStores）［E703］"))
            return None
        self.show()
        self.raise_()
        base = self.new_request()
        ring_list = [[list(p[:2]) for p in ring] for ring in rings]
        self.edit(new=True, request=replace(base, name=name or base.name, rings=ring_list, shape_kind="範囲",
                                            note="\n".join(x for x in (base.note, note) if x)))
        return self.form

    def _open_area_form(self, areas: list):
        from .request_form import RequestForm

        areas = [a for a in areas if a.rings]
        if not areas:
            self.status.setText(self.tr("地域に形なし（地名のレイヤーで形を設定してから操作）"))
            return None
        self.status.setText("")
        if len(areas) == 1:
            self.edit(new=True, request=from_area(self.new_request(), areas[0]))
            return self.form
        if self.form is not None:
            self.form.close()
        template = self.new_request()
        items = []
        for a in areas:
            own = from_area(template, a)
            items.append((own.name, own.rings, "範囲", {"own": {"group": own.group, "priority": own.priority},
                                                         "link": {"named_area_id": own.named_area_id, "area_follow": True}}))
        names = "、".join(a.name for a in areas[:3]) + ("…" if len(areas) > 3 else "")
        batch = {"items": items, "names": names, "title": self.tr("地域から撮像依頼（{n} 件）").format(n=len(areas)),
                 "text": self.tr("共有の関心地域 {n} 件（地域ごとに 1 件。名前と範囲は地域のもので、地域の形に合わせる。"
                                 "チーム・優先度は、ここで変えなければ地域の担当チーム・重要度）").format(n=len(areas))}
        self.form = RequestForm(self.iface, template, lambda t: self._save_batch(t, items, template), self.known(), self,
                                satellites=self.satellites, batch=batch)
        self.form.show()
        return self.form

    def request_at(self, lon: float, lat: float) -> bool:
        """「この地域で撮像依頼…」 on the map: the areas there (the smallest first), one chosen when they overlap."""
        book = self.area_book()
        if book is None or self.store is None:
            missing = [(x, key) for x, key, ok in ((self.tr("地名のレイヤー"), "namedAreas", book is not None),
                                                   (self.tr("撮像依頼の保存先"), "requestStores", self.store is not None)) if not ok]
            self.iface.messageBar().pushInfo(self.tr("撮像依頼"), self.tr("地域から撮像依頼は作成不可: {m}なし（管理者に連絡: {keys}）").format(
                m="・".join(x for x, _key in missing), keys="・".join(key for _x, key in missing)))
            return False
        if self.denied("requests.edit"):
            return False

        def found(areas: list) -> None:
            if not areas:
                self.iface.messageBar().pushInfo(self.tr("撮像依頼"), self.tr("この地点に地名・共有の関心地域なし"))
                return
            if len(areas) == 1:
                self.requests_from_areas(areas)
                return
            menu = QMenu(self)
            menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            for a in areas[:15]:
                label = a.name + (f"（{a.kind}）" if a.kind else "") + ("" if a.is_interest else self.tr("・地名"))
                action = menu.addAction(menu_text(label))
                action.triggered.connect(lambda _on=False, a=a: self.requests_from_areas([a]))
            self.area_menu = menu
            menu.popup(QCursor.pos())

        return book.at_point(lon, lat, found, lambda m: self.iface.messageBar().pushWarning(
            self.tr("撮像依頼"), self.tr("地点の地域は取得不可: {m}").format(m=m)))

    def _row(self, row: int) -> None:
        if 0 <= row < len(self.shown):
            self.chosen = self.shown[row]
            self.draw()
            self.zoom()
            self._update_buttons()

    def draw(self, shown: Optional[bool] = None) -> None:
        """The listed requests' areas on the map (the chosen one thicker, with its name), while the dock is shown."""
        if not (self.isVisible() if shown is None else shown):
            # Read while closed (「先読み」): the areas are drawn when the dock is opened, not on the map meanwhile.
            if self.overlay.painted():
                self.overlay.unpaint()
                self.canvas.refresh()
            return
        polygons = []
        for r in self.shown:
            if r.rings:
                chosen = r is self.chosen
                polygons.append((r.rings, STATUS_COLORS.get(r.status, "#2563eb"), 3 if chosen else 1, r.name if chosen else ""))
        self.overlay.paint(polygons)
        self.canvas.refresh()

    def zoom(self) -> None:
        box: Optional[QgsRectangle] = None
        for r in ([self.chosen] if self.chosen else self.shown):
            for ring in r.rings:
                for x, y in ring:
                    if box is None:
                        box = QgsRectangle(x, y, x, y)
                    else:
                        box.combineExtentWith(x, y)
        if box is None:
            return
        box = box.buffered(max(box.width(), box.height()) * 0.2 + 0.01)
        if fit_map(self.canvas, box):
            self.canvas.refresh()

    def _update_buttons(self) -> None:
        ready = self.store is not None and self.task is None
        # Saves wait their turn (a slow server, tsudo 2026-11-28): adding, changing and deleting are not held back by a task.
        writes = self.store is not None
        self.reload_button.setEnabled(ready)
        self.new_button.setEnabled(writes)
        # Only once the ledger was read: what is new is told by it (#72).
        self.import_button.setEnabled(ready and self._loaded)
        self.edit_button.setEnabled(writes and self.chosen is not None)
        self.delete_button.setEnabled(writes and self.chosen is not None)
        self.bulk_button.setEnabled(writes and bool(self.selected()))
        self.event_button.setVisible(self.context.config.events is not None)
        self.event_button.setEnabled(bool(self.selected()))
        self.groups_button.setVisible(self.store is not None and bool(self.store.groups))
        self._show_waiting()
        self.export_button.setEnabled(bool(self.shown))
        self.changes_button.setVisible(self.store is not None and bool(self.store.area_changes))

    # --- 撮像依頼の承認制 ---------------------------------------------------------------------------

    def user(self) -> str:
        return edit_stamp.user_name()

    def waiting(self) -> list[ImagingRequest]:
        """The requests waiting for this user's approval (申請中 in the groups they are まとめ役 of)."""
        return waiting_approval(self.requests, self.groups, self.user()) if self.groups else []

    def _show_waiting(self) -> None:
        """「承認待ち n 件」 for まとめ役 (of any group of the table)."""
        coordinator = bool(self.groups) and bool(coordinated(self.groups, self.user()))
        n = len(self.waiting()) if coordinator else 0
        self.approvals_button.setVisible(coordinator)
        self.approvals_button.setText(self.tr("承認待ち {n} 件").format(n=n) if n else self.tr("承認待ちなし"))

    def _before(self, request: ImagingRequest) -> Optional[ImagingRequest]:
        """The request as the ledger has it (as last read or saved from here); None for a new one."""
        if request.object_id is None:
            return None
        kept = self.sending.get(request.id) if request.id in self.sending else None
        return kept or next((r for r in self.requests if r.id == request.id and r.id not in self.sending), None)

    def settled(self, request: ImagingRequest, before: Optional[ImagingRequest], decision: Optional[str] = None,
                note: str = ""):
        """`approval.settle` with the store's groups and this user (NotAllowed when the save may not be made)."""
        return settle(request, before, self.groups, self.user(), _now_ms(), decision, note)

    def add_records(self, repo: RequestRepository, records: list) -> str:
        """Adds the actions to the log (in a task); "" or why they could not be kept."""
        records = [r for r in records if r is not None]
        if not records or self.store is None or not self.store.approvals:
            return ""
        try:
            repo.add_records(records)
        except Exception as error:  # noqa: BLE001 (the request is saved; the log told missing)
            return self.tr("承認の記録は保存不可（{e}）").format(e=error)
        return ""

    def read_records(self, ids: list, then: Callable[[list], None]) -> None:
        """The log of the requests of `ids` read in a task (nothing without a log)."""
        if self.store is None or not self.store.approvals or not ids:
            return
        repo = self.repository()
        run_task(self.tr("承認の記録の取得"), lambda task: repo.load_records(ids, task.isCanceled), then, lambda _m: None)

    def decide(self, requests: list, decision: str, note: str = "", then: Optional[Callable[[str], None]] = None) -> bool:
        """
        承認・差し戻し・却下 of several requests (「依頼の承認」): each settled
        as the ledger has it, saved together, logged; `then` gets what became of it.
        """
        if self.store is None or not requests:
            return False
        todo, records, refused = [], {}, []
        for r in requests:
            try:
                s = self.settled(replace(r), self._before(r) or r, decision, note)
            except NotAllowed as error:
                refused.append(f"{r.name}: {error}")
                continue
            todo.append(self._based(s.request))
            records[r.id] = s.record
        repo = self.repository()

        def work(task):
            out = save_sure(repo, todo, _now_ms(), task.isCanceled, task.progress)
            problem = self.add_records(repo, [records.get(x.id) for x in out.saved])
            return len(out.saved), [f"{x.name}: {e}" for x, e in out.failed] + refused, problem

        def done(result):
            saved, failed, problem = result
            text = self.tr("{d}: {n} 件").format(d=decision, n=saved)
            if failed:
                text += self.tr("（失敗 {m} 件: {list}）").format(m=len(failed), list="、".join(failed[:3]))
            if problem:
                text += "。" + problem
            self.reload(lambda: (self.status.setText(text), then(text) if then else None))

        if not todo:
            text = "、".join(refused)
            self.status.setText(text)
            if then:
                then(text)
            return False
        self.status.setText(self.tr("{n} 件を{d}中…").format(n=len(todo), d=decision))
        return self._start(self.tr("撮像依頼の承認"), work, done, lambda m: (self.status.setText(m), then(m) if then else None),
                           wait=True)

    def roles_changed(self) -> None:
        """Adding, changing and deleting requests: for those who ask for images or plan (core/roles.py)."""
        editing = self.allows("requests.edit")
        for b in (self.new_button, self.edit_button, self.delete_button, self.bulk_button, self.import_button):
            b.setVisible(editing)
        if not editing and self.form is not None:
            try:
                self.form.close()
            except RuntimeError:  # closed and deleted already
                pass

    # --- Adding, changing, deleting -------------------------------------------------------------

    def known(self) -> dict:
        """
        Names the form offers as hints: the systems, and the series and modes
        of the requests; the 依頼グループ to choose from (those of the table in
        use: `groupTable`), or else those of the requests (typed freely).
        """
        table = self.groups_read and self.store is not None and self.store.groups is not None
        # 撮像依頼の承認制: the people of a group whose requests are approved put theirs in their own groups only.
        own = own_choices(self.groups, self.user()) if table else None
        return {
            "systems": [s.system for s in self.context.config.request_exports],
            "series": sorted({s for r in self.requests for s in r.series}),
            "modes": sorted({m for r in self.requests for m in r.modes}),
            "groups": (own if own is not None else offered(self.groups)) if table
            else sorted({r.group for r in self.requests if r.group}, key=str.casefold),
            "groupTable": table,
            "noGroup": own is None,
            "approval": {"groups": list(self.groups), "user": self.user(),
                         "log": self.store is not None and bool(self.store.approvals)} if table else None,
            # 共有の関心地域: 「地域から…」 and 「前回と同じ条件」.
            "areas": self.area_book(), "previous": self.previous_of,
        }

    def new_request(self) -> ImagingRequest:
        """
        A new request started from the conditions last saved (入力の初期値の記憶);
        its チーム the user's 主たるチーム while it is in use (2026-12-09), else
        the one last saved while it is in use, else the user's own group.
        """
        from ..qgis_io import users_io

        base = with_remembered(ImagingRequest(id=new_request_id()), last_inputs.read("request"))
        table = self.groups_read and self.store is not None and self.store.groups is not None
        base.group = first_group(self.groups, edit_stamp.user_name(), base.group, table, users_io.stored())
        own = own_choices(self.groups, self.user()) if table else None
        if own is not None and not any(same(base.group, n) for n in own):
            # (撮像依頼の承認制: one of their own groups, the one they are directly in first)
            base.group = next((n for n in direct(self.groups, self.user()) if any(same(n, o) for o in own)), own[0] if own else "")
        return base

    def edit(self, new: bool = False, request: Optional[ImagingRequest] = None) -> None:
        """Opens the form for a new request, or the chosen one."""
        from .request_form import RequestForm

        if self.store is None or self.denied("requests.edit"):
            return
        if self.form is not None:
            self.form.close()
        if new or (request is None and self.chosen is None):
            # A new request starts from the conditions last saved (入力の初期値の記憶).
            base = request or self.new_request()
        else:
            base = request or self.chosen
        self.form = RequestForm(self.iface, base, self._save, self.known(), self, self.satellites, draft_host=self.draft_host)
        self.form.show()
        if base.object_id is not None:
            form = self.form

            def shown(records):
                try:
                    if self.form is form:
                        form.show_records(records)
                except RuntimeError:  # closed meanwhile
                    pass

            self.read_records([base.id], shown)

    def _draft_batch(self, template: ImagingRequest, items: list, names: str):
        """
        依頼文から下書き with several places: one request per place (its name
        and area), the rest as the form had it, looked over in the batch form.
        """
        from .request_form import RequestForm

        if self.store is None or self.denied("requests.edit"):
            return None
        if self.form is not None:
            self.form.close()
        batch = {"items": items, "names": names, "title": self.tr("依頼文から {n} 件").format(n=len(items)),
                 "text": self.tr("依頼文の地名 {n} 件（地名ごとに 1 件。名前と範囲は地名ごと、他の項目はここで全件に）").format(n=len(items))}
        self.form = RequestForm(self.iface, template, lambda t: self._save_batch(t, items), self.known(), self,
                                satellites=self.satellites, batch=batch)
        self.form.show()
        return self.form

    def _save(self, request: ImagingRequest, decision: Optional[str] = None, note: str = "") -> None:
        """
        「保存」 on the form: closed now and the request listed as typed (送信中), saved in a task after those
        waiting (a slow server, tsudo 2026-11-28); only it is put in the list once saved (the ledger is not read
        again). Not saved: the list as it was and the form open again with it, why told. 撮像依頼の承認制: its
        status as `settle` leaves it (`decision`: the まとめ役's 承認・差し戻し・却下, `note` its reason), the action logged.
        """
        store, form = self.store, self.form
        if store is None:
            return
        try:
            settled = self.settled(request, self._before(request), decision, note)
        except NotAllowed as error:
            if form is not None:
                form.message.setText(str(error))
            else:
                self.status.setText(str(error))
            return
        request, record = settled.request, settled.record
        repo = self.repository()
        last_inputs.write("request", remembered(request))
        at = next((i for i, r in enumerate(self.requests) if r.id == request.id), None)
        if request.id not in self.sending:
            self.sending[request.id] = self.requests[at] if at is not None else None
        self._unanswered[request.id] = self._unanswered.get(request.id, 0) + 1
        shown = replace(request)
        self.requests = [*self.requests[:at], shown, *self.requests[at + 1:]] if at is not None else [*self.requests, shown]
        self.chosen = shown
        if form is not None:
            form.accept()
        self.render()
        self.status.setText(self.tr("「{name}」を保存中…").format(name=request.name))
        sent = replace(request)
        base = sent.updated
        clashed = []

        def work(task):
            try:
                saved = repo.save_request(self._based(sent), _now_ms())
            except ConflictError as error:
                clashed.append(error)
                raise
            return saved, self.add_records(repo, [record])

        def done(result):
            saved, problem = result
            if store is not self.store:
                return
            self._stamps[saved.id] = (base, saved.updated, saved.object_id)
            self._settle(saved.id, saved, shown, saved)
            said = {REQUEST_PENDING: self.tr("「{name}」を申請（まとめ役の承認待ち）"), "差し戻し": self.tr("「{name}」を差し戻し"),
                    "却下": self.tr("「{name}」を却下")}.get(saved.status, self.tr("「{name}」を保存"))
            if decision == APPROVE:
                said = self.tr("「{name}」を承認")
            self.status.setText(said.format(name=saved.name) + (f"。{problem}" if problem else ""))
            self._show_waiting()
            self.read_done.emit()  # the ledger's requests changed (as read): the org tab's count…

        def failed(message):
            text = self.tr("「{name}」の保存に失敗: {m}").format(name=request.name, m=message)
            if store is not self.store:
                # Another ledger chosen meanwhile: its form would save to that one; what was typed is told, not lost silently.
                self.iface.messageBar().pushWarning(self.tr("撮像依頼"), plain_tip(
                    text + self.tr("（保存先「{s}」。もう一度登録が必要）").format(s=store.label)))
                return
            self._settle(request.id, self.sending.get(request.id), shown)
            if clashed:
                # The list read again: opened anew from it, the form starts from what the other person left. From the
                # list as it was, each save was refused again (ありえない操作の検証, 2026-12-28).
                text += (self.tr("（一覧は最新）") if clashed[0].code == "E302" else
                         self.tr("（一覧は最新。このフォームを閉じ、「編集…」で開き直して変更）"))
                self.reload(then=lambda: self.status.setText(text))
            self.status.setText(text)
            try:
                open_ = self.form is not None and self.form.isVisible()
            except RuntimeError:  # closed and deleted already
                open_ = False
            if not open_:
                # As the save left it (what it was based on, and the try whose answer was lost: saved again, that try
                # found on the ledger is not taken for someone else's change).
                self.edit(request=sent)
                if self.form is not None:
                    self.form.message.setText(text)
            else:
                self.iface.messageBar().pushWarning(self.tr("撮像依頼"), plain_tip(text + self.tr("（もう一度登録が必要）")))

        self._start(self.tr("撮像依頼の保存"), work, done, failed, wait=True)

    def _based(self, request: ImagingRequest) -> ImagingRequest:
        """A save made from what an earlier save of the same request showed: based on what that one left (in the task)."""
        stamp = self._stamps.get(request.id)
        if stamp is not None and request.updated == stamp[0]:
            request.updated, request.object_id = stamp[1], stamp[2] if stamp[2] is not None else request.object_id
        return request

    def _settle(self, request_id: str, kept: Optional[ImagingRequest], shown: ImagingRequest,
                saved: Optional[ImagingRequest] = None) -> None:
        """
        A save answered: `kept` (what the ledger has; None: none) listed for the one shown while it went (unless
        a later 「保存」 of it shows now); `saved`: what it saved, what a later save of it goes back to when that fails.
        """
        at = next((i for i, r in enumerate(self.requests) if r is shown), None)
        if at is not None:
            self.requests = [*self.requests[:at], *([kept] if kept is not None else []), *self.requests[at + 1:]]
            if self.chosen is shown:
                self.chosen = kept
        left = self._unanswered.get(request_id, 1) - 1
        if left > 0:
            self._unanswered[request_id] = left
            if saved is not None:
                self.sending[request_id] = saved
        else:
            self._unanswered.pop(request_id, None)
            self.sending.pop(request_id, None)
        self.render()

    def _delete_clicked(self) -> None:
        r = self.chosen
        if r is None or self.denied("requests.edit"):
            return
        if not ask_no(self, self.tr("撮像依頼の削除"), self.tr("「{name}」を削除。他の人の一覧からも消え、復元不可").format(name=r.name),
                      yes=self.tr("削除")):
            return
        repo = self.repository()
        store = self.store

        def done(count):
            if store is not self.store:
                return
            # Only it goes from the list (the ledger is not read again).
            self.requests = [x for x in self.requests if x.id != r.id]
            if self.chosen is not None and self.chosen.id == r.id:
                self.chosen = None
            self.render()
            gone = self.tr("「{name}」を削除").format(name=r.name) if count else self.tr("「{name}」は台帳になし（他の人が削除済み）").format(name=r.name)
            self.status.setText(gone)
            self.read_done.emit()

        self.status.setText(self.tr("「{name}」を削除中…").format(name=r.name))
        self._start(self.tr("撮像依頼の削除"), lambda task: repo.delete_request(self._based(replace(r))), done,
                    lambda m: self.status.setText(self.tr("削除に失敗: {m}").format(m=m)), wait=True)

    def selected(self) -> list[ImagingRequest]:
        """The requests chosen in the list (several with Ctrl / Shift)."""
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [self.shown[r] for r in rows if 0 <= r < len(self.shown)]

    #: The 「イベント」 dock (plugin.py sets it).
    event_linker: Optional[Callable[[], object]] = None
    #: Opens 「依頼グループ」 (features/requests.py sets it).
    group_editor: Optional[Callable[[], object]] = None

    def event_items(self) -> list:
        """The chosen requests as items of an event."""
        from ..core.events import LinkItem

        url = self.store.url if self.store else ""
        return [LinkItem("request", r.id, label=r.name or r.id, time=int(r.start) if math.isfinite(r.start) else None, source=url)
                for r in self.selected()]

    def add_to_event(self):
        events = self.event_linker() if self.event_linker else None
        return events.offer(self.event_button, self.event_items) if events and self.selected() else None

    def open_request(self, request_id: str) -> None:
        """
        通知 ▸ 依頼's 「依頼を開く」: the dock shown, the ledger read again and
        the request chosen and opened in the form (as it is now).
        """
        self.show()
        self.raise_()

        def go() -> None:
            r = next((x for x in self.requests if x.id == request_id), None)
            if r is None:
                self.status.setText(self.tr("その依頼は台帳になし（削除済み）"))
                return
            self.chosen = r
            self.select([r.id])
            self.edit(request=r)

        self.reload(go)

    def select(self, ids) -> None:
        """Chooses the listed requests of these ids."""
        ids = set(ids)
        sel = self.table.selectionModel()
        sel.clearSelection()
        for i, r in enumerate(self.shown):
            if r.id in ids:
                sel.select(self.model.index(i, 0), sel.SelectionFlag.Select | sel.SelectionFlag.Rows)
        self._update_buttons()

    def bulk_edit(self):
        """Asks what to set on the chosen requests, then saves it on each."""
        from .bulk_edit_dialog import BulkEditDialog, BulkField

        chosen = self.selected()
        if not chosen or self.store is None or self.denied("requests.edit"):
            return None
        first = chosen[0]
        fields = [
            BulkField("priority", self.tr("優先度"), priority=True, value=first.priority,
                      tip=self.tr("1 が最も高い（最優先 1〜200・高・中・低・最低）"), extra=("reset_boost", self.tr("繰り上げも解除"))),
            BulkField("status", self.tr("状態"), choices=PLAIN_STATUSES,
                      value=first.status if first.status in PLAIN_STATUSES else PLAIN_STATUSES[0]),
            BulkField("kind", self.tr("種別"), choices=tuple(KINDS), value=first.kind),
        ]
        known = self.known()
        if known["groupTable"]:
            # (撮像依頼の承認制: the people of a group whose requests are approved choose among their own groups only)
            if known["noGroup"]:
                choices, value = (NO_GROUP_TEXT, *offered(self.groups, first.group)), first.group or NO_GROUP_TEXT
            else:
                choices = tuple(known["groups"])
                value = first.group if first.group in choices else (choices[0] if choices else "")
            fields.append(BulkField("group", self.tr("チーム"), choices=choices, value=value))
        else:
            fields.append(BulkField("group", self.tr("チーム"), words=known["groups"], value=first.group,
                                    tip=self.tr("空欄でチームなし")))
        dialog = BulkEditDialog(self.tr("撮像依頼の一括編集"), self.tr("選択した依頼 {n} 件").format(n=len(chosen)), fields, self)
        dialog.accepted.connect(lambda: self.apply_bulk(chosen, RequestChange(**group_value(dialog.values()))))
        dialog.finished.connect(lambda _r: delete_later(dialog))
        dialog.open()
        return dialog

    def apply_bulk(self, chosen: list[ImagingRequest], change: RequestChange) -> bool:
        """Saves a change on each request (in a task): each one checked against the ledger, the failures told by name."""
        problems = change.problems()
        if change.empty or problems:
            self.status.setText("、".join(problems) or self.tr("変更する項目なし"))
            return False
        repo = self.repository()
        ids = [r.id for r in chosen]
        self.status.setText(self.tr("{n} 件を変更中（{what}）…").format(n=len(chosen), what=change.text()))
        # 撮像依頼の承認制: each changed request as the approving leaves it (an approved one whose conditions a 申請者
        # changed: 申請中 again), its action logged.
        records = {}

        def settle_one(before, after):
            s = self.settled(after, before)
            records[after.id] = s.record
            return s.request

        def work(task):
            result = repo.apply_change([self._based(replace(r)) for r in chosen], change, _now_ms, task.isCanceled, task.progress,
                                       settle_one)
            return result, self.add_records(repo, [records.get(r.id) for r in result.saved])

        def done(out):
            result, problem = out
            self.reload(lambda: (self.select(ids), self.status.setText(result.text() + (f"。{problem}" if problem else ""))))

        # Waits its turn behind the saves before it (a slow server, tsudo 2026-11-28: not refused).
        return self._start(self.tr("撮像依頼の一括編集"), work, done,
                           lambda m: self.status.setText(self.tr("一括編集に失敗: {m}").format(m=m)), wait=True)

    # --- Layers ---------------------------------------------------------------------------------

    def export_layer(self) -> Optional[QgsVectorLayer]:
        """Adds the requests listed as a scratch layer."""
        if not self.shown:
            return None
        cat = self.category_filter.currentText() if self.category_filter.currentIndex() else ""
        layer = requests_layer(self.shown, self.tr("撮像依頼") + (f"（{cat}）" if cat else ""))
        QgsProject.instance().addMapLayer(layer)
        self.status.setText(self.tr("{n} 件をレイヤー「{name}」として追加").format(n=len(self.shown), name=layer.name()))
        return layer

    def import_layer(self, layer: Optional[QgsVectorLayer] = None):
        """Asks which layer and which attribute names the requests (「レイヤーから取り込み…」), then opens the form for the rest."""
        from .layer_import_dialog import LayerImportDialog

        if self.denied("requests.edit"):
            return None
        if not self._loaded or self.store is None:
            self.status.setText(self.tr("先に依頼の一覧を取得してから取り込み"))
            return None
        active = layer or self.iface.activeLayer()
        dialog = LayerImportDialog(active if isinstance(active, QgsVectorLayer) and active.isSpatial() else None, self.point_km, self)

        def chosen():
            layer = dialog.chosen_layer()
            self.point_km = dialog.point_km.value()
            if layer is None:
                return
            selected = dialog.selected_only.isChecked()
            if dialog.full.isChecked():
                self.import_rows(layer, selected=selected)
            else:
                fields = dialog.fields()
                self.take_layer(layer, fields["name"], selected, fields["management_no"], fields["identification_no"])

        def gone(_result) -> None:
            if self.import_dialog is dialog:
                self.import_dialog = None
            delete_later(dialog)

        dialog.accepted.connect(chosen)
        dialog.finished.connect(gone)
        #: The question of 「レイヤーから取り込み…」 while it is open (チュートリアル points at it).
        self.import_dialog = dialog
        dialog.open()
        return dialog

    def take_layer(self, layer: QgsVectorLayer, name_field: str = "", selected: bool = False,
                   management_field: str = "", identification_field: str = ""):
        """Opens the form for the features of a layer: their areas, names (`name_field`) and 管理番号・識別番号 (the
        attributes named) as they are, the rest asked once (a number a feature lacks: the one typed in the form)."""
        from .request_form import RequestForm

        if self.denied("requests.edit"):
            return None

        if self.store is None:
            return None
        rows = layer_rows(layer, selected and layer.selectedFeatureCount() > 0, self.point_km)
        # The plugin's 「共有の関心地域」 layer: each request linked to its area (and following its shape).
        org_layer = bool(layer.customProperty(ORG_LAYER_PROPERTY))
        items, skipped = [], 0
        for i, (values, rings, kind) in enumerate(rows):
            if not rings:
                skipped += 1
                continue
            name = values.get(name_field) if name_field else None
            name = str(name).strip() if name not in (None, "") else ""
            numbers = {"management_no": code_text(values.get(management_field)) if management_field else "",
                       "identification_no": code_text(values.get(identification_field)) if identification_field else ""}
            area_id = code_text(values.get("id")) if org_layer else ""
            if area_id:
                numbers["link"] = {"named_area_id": area_id, "area_follow": True}
            items.append((name or f"{layer.name()} {i + 1}", rings, kind, numbers))
        if not items:
            self.status.setText(self.tr("取り込める地物なし（範囲のない地物のみ）"))
            return None
        if self.form is not None:
            self.form.close()
        base = self.new_request()
        base.category, base.achieve = "定点", "毎回"
        names = "、".join(n for n, *_rest in items[:3]) + ("…" if len(items) > 3 else "")
        text = self.tr("レイヤー「{layer}」の地物 {n} 件（名前: {field}").format(
            layer=layer.name(), n=len(items), field=name_field or self.tr("レイヤー名と連番"))
        if management_field:
            text += self.tr("・管理番号: {field}").format(field=management_field)
        if identification_field:
            text += self.tr("・識別番号: {field}").format(field=identification_field)
        text += self.tr("）")
        if skipped:
            text += self.tr("・範囲のない地物 {k} 件は除く").format(k=skipped)
        batch = {"items": items, "text": text, "names": names,
                 "fields": {"management_no": management_field, "identification_no": identification_field}}
        self.form = RequestForm(self.iface, base, lambda template: self._save_batch(template, items), self.known(), self,
                                satellites=self.satellites, batch=batch)
        self.form.show()
        return self.form

    def from_plan(self, ops: list, sats: list, targets: list, fill: Optional[dict] = None):
        """
        臨時 requests from the 「撮像計画」 dock's opportunities (one per target:
        its area, the days and satellites of those chosen), opened in the form
        to look over and save; several targets in one form, saved one each.
        `fill`: fields set on each (見通し's orbit direction, look side, incidence and note).
        """
        from .request_form import RequestForm

        if self.denied("requests.edit"):
            return None

        if self.store is None:
            self.status.setText(self.tr("撮像依頼の保存先が未設定（管理者に連絡: requestStores）［E703］"))
            return None
        base = self.new_request()
        made = requests_of_plan(ops, sats, targets, new_request_id, self.point_km, base, fill)
        if not made:
            return None
        if len(made) == 1:
            self.edit(new=True, request=made[0])
            return self.form
        if self.form is not None:
            self.form.close()
        # One form for all of them: the days from the first to the last, the satellites of all. What the form
        # leaves as it was is each target's own (its days, satellites, modes, kind); the shots go in each note.
        kinds = {r.kind for r in made}
        template = replace(made[0], start=min(r.start for r in made), end=max(r.end for r in made),
                           satellites=list(dict.fromkeys(s for r in made for s in r.satellites)),
                           modes=list(dict.fromkeys(m for r in made for m in r.modes)),
                           kind=made[0].kind if len(kinds) == 1 else "任意", note="")
        own_kind = kinds_in_use().named(template.kind)
        if own_kind is None or not own_kind.clouds:
            template.cloud_no_go = None
        own = ("start", "end", "satellites", "modes", "kind", "cloud_no_go")
        items = [(r.name, r.rings, r.shape_kind, {"own": {k: getattr(r, k) for k in own}, "note": r.note}) for r in made]
        names = "、".join(r.name for r in made[:3]) + ("…" if len(made) > 3 else "")
        batch = {"items": items, "names": names, "title": self.tr("撮像計画から臨時依頼（{n} 件）").format(n=len(made)),
                 "text": self.tr("撮像計画の対象 {n} 件（対象ごとに 1 件。範囲は対象のもの。期間・衛星・モード・種別は、"
                                 "ここで変えなければ対象ごとの撮像機会のもの。撮像の一覧は各件の備考に）").format(n=len(made))}
        self.form = RequestForm(self.iface, template, lambda t: self._save_batch(t, items, template), self.known(), self,
                                satellites=self.satellites, batch=batch)
        self.form.show()
        return self.form

    def _save_batch(self, template: ImagingRequest, items: list, first: Optional[ImagingRequest] = None) -> None:
        """
        Saves one request per feature: the form's items, the feature's name and
        area. An item's `own` values stand where the form still has what it
        opened with (`first`); its `note` follows the form's.
        """
        repo = self.repository()
        form = self.form
        todo = []
        for name, rings, kind, numbers in items:
            r = ImagingRequest(**{**template.__dict__})
            r.id, r.object_id = new_request_id(), None
            r.name, r.rings, r.shape_kind = name, [list(x) for x in rings], kind
            # The feature's own numbers; one it lacks is the form's.
            r.management_no = numbers.get("management_no") or template.management_no
            r.identification_no = numbers.get("identification_no") or template.identification_no
            for key, value in (numbers.get("own") or {}).items():
                if first is not None and getattr(template, key) == getattr(first, key):
                    setattr(r, key, value)
            # Made from an organisation's area: linked to it (地域の管理番号, 地域の形に合わせる).
            for key, value in (numbers.get("link") or {}).items():
                setattr(r, key, value)
            r.note = "\n".join(x for x in (template.note, numbers.get("note") or "") if x)
            todo.append(r)
        # 撮像依頼の承認制: each new request as the approving leaves it (申請中 for a 申請者).
        records = {}
        for i, r in enumerate(todo):
            s = self.settled(r, None)
            todo[i], records[r.id] = s.request, s.record

        def work(task):
            # Together (a few requests to the ledger), each one checked and reported on its own.
            out = save_sure(repo, todo, _now_ms(), task.isCanceled, task.progress)
            problem = self.add_records(repo, [records.get(r.id) for r in out.saved])
            return len(out.saved), [f"{r.name}: {error}" for r, error in out.failed], problem, sum(
                1 for r in out.saved if r.status == REQUEST_PENDING)

        def done(result):
            saved, failed, problem, pending = result
            last_inputs.write("request", remembered(template))
            if form is not None:
                form.accept()
            self.reload(lambda: self.status.setText(
                self.tr("{n} 件を取り込み").format(n=saved)
                + (self.tr("（申請中 {p} 件: まとめ役の承認待ち）").format(p=pending) if pending else "")
                + (self.tr("（失敗 {m} 件: {list}）").format(m=len(failed), list="、".join(failed[:3])) if failed else "")
                + (f"。{problem}" if problem else "")))

        self._start(self.tr("撮像依頼の取り込み"), work, done,
                    lambda m: form.message.setText(self.tr("取り込みに失敗: {m}").format(m=m)) if form else self.status.setText(m), wait=True)

    def import_rows(self, layer: Optional[QgsVectorLayer] = None, ask: bool = True, selected: Optional[bool] = None) -> None:
        """Takes in the features of a layer with every item from its attributes (as 「レイヤーとして追加」 writes them):
        new ones added, those with a known 依頼ID changed."""
        if self.denied("requests.edit"):
            return
        layer = layer or self.iface.activeLayer()
        if not isinstance(layer, QgsVectorLayer) or not layer.isSpatial():
            self.status.setText(self.tr("取り込むレイヤー（ポリゴンか点）を作業中のレイヤーに選択"))
            return
        if not self._loaded or self.store is None:
            self.status.setText(self.tr("先に依頼の一覧を取得してから取り込み"))
            return
        selected = layer.selectedFeatureCount() > 0 if selected is None else selected and layer.selectedFeatureCount() > 0
        rows = layer_rows(layer, selected, self.point_km)
        roles = field_roles([f.name() for f in layer.fields()])
        by_id = {r.id: r for r in self.requests}
        requests, skipped, kept = [], [], []
        seen: set = set()
        for i, (values, rings, kind) in enumerate(rows):
            rid = values.get(roles["id"]) if "id" in roles else None
            key = str(rid).strip() if rid not in (None, "") else None
            if key is not None and key in seen:
                # The same id twice in the layer: the first one only (#72).
                skipped.append(f"{i + 1} 行目: 依頼 ID {key} が重複")
                continue
            existing = by_id.get(key) if key is not None else None
            r = request_of_row(values, roles, rings, kind, existing)
            problems = row_problems(r)
            if problems:
                skipped.append(f"{i + 1} 行目: {'・'.join(problems)}")
            else:
                if key is not None:
                    seen.add(key)
                requests.append(r)
                kept.append((values, rings, kind, key))
        if not requests:
            self.status.setText(self.tr("取り込める地物なし（{why}）").format(why="、".join(skipped[:3]) or self.tr("地物なし")))
            return
        changed = sum(1 for r in requests if r.object_id is not None)
        if ask:
            text = self.tr("「{layer}」の{which} {n} 件を撮像依頼として取り込み（新規 {new} 件・上書き {old} 件）").format(
                layer=layer.name(), which=self.tr("選択中の地物") if selected else self.tr("地物"), n=len(requests),
                new=len(requests) - changed, old=changed)
            if skipped:
                text += "\n" + self.tr("取り込まないもの: {list}").format(list="、".join(skipped[:5]))
            if not ask_no(self, self.tr("レイヤーから取り込み"), text, yes=self.tr("取り込み")):
                return
        repo = self.repository()
        groups, user = list(self.groups), self.user()

        def work(task):
            # The ledger as it is now (not as the dock last read it): ids already there are changed, not added again (#72).
            fresh = {r.id: r for r in repo.load_requests(task.isCanceled)}
            todo, records, refused = [], {}, []
            for values, rings, kind, key in kept:
                existing = fresh.get(key) if key is not None else None
                r = request_of_row(values, roles, rings, kind, existing)
                if existing is not None:
                    r.updated = existing.updated
                # 撮像依頼の承認制: as a save from the form (a 申請者's rows 申請中; a 却下 one not changed).
                try:
                    s = settle(r, existing, groups, user, _now_ms())
                except NotAllowed as error:
                    refused.append(f"{r.name}: {error}")
                    continue
                todo.append(s.request)
                records[r.id] = s.record
            out = save_sure(repo, todo, _now_ms(), task.isCanceled, task.progress)
            problem = self.add_records(repo, [records.get(r.id) for r in out.saved])
            return len(out.saved), [f"{r.name}: {error}" for r, error in out.failed] + refused + ([problem] if problem else [])

        def done(result):
            saved, failed = result
            self.reload(lambda: self.status.setText(
                self.tr("{n} 件を取り込み").format(n=saved) + (self.tr("（失敗 {m} 件: {list}）").format(m=len(failed), list="、".join(failed[:3])) if failed else "")
                + (self.tr("・取り込まなかったもの {k} 件").format(k=len(skipped)) if skipped else "")))

        # A save: waits its turn behind the task running (a read, a slow server), not dropped without a word.
        self.status.setText(self.tr("{n} 件を取り込み中…").format(n=len(requests)))
        self._start(self.tr("撮像依頼の取り込み"), work, done,
                    lambda m: self.status.setText(self.tr("取り込みに失敗: {m}").format(m=m)), wait=True)

    def close_all(self) -> None:
        """Closes the form and takes the areas off the map (when the plugin is unloaded)."""
        if self.form is not None:
            self.form.close()
            delete_later(self.form)
        self.form = None
        self.overlay.remove()
