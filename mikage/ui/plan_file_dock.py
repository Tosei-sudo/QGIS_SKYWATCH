"""
The 「撮像計画ファイル出力」 dock: the day's work of writing the imaging plan
files from the request ledger (`requestStores`, `requestExports`). It is a
dock of its own, apart from 「撮像依頼」, since those writing the files are
not those registering requests (tsudo, 2026-11-07).

「計算」 reads the ledger and the history rows still open, asks the cloud
forecast for the optical requests, works out the satellites' passes over
them from their orbits (core/request/passes.py) and fits the day's
requests into the passes and the systems' limits. Requests put into one
shot (まとめ) say so in 結果・理由 (tsudo, 2026-11-11), and the time of the
pass is in 撮像時刻. 「地図に表示」 draws the requests shown with their own
areas and, dashed, the shots the files are written with (the outline of
the scenes, a merged row's area), before anything is written. The table
shows every candidate: ticking 採用 or not,
moving rows up and down and ticking a raise are kept and the fitting is
done again. 「書き出し」 writes one file per system (CSV, or JSON checked
against its schema), then the history and the raises taken.
「最適化」 makes the plan worked out better (core/request/optimize.py; tsudo
2027-01-01: 「分けつつ、ステップにして、基本は計算ボタン、計算が終わったら最適化
ボタンにして、日付変えたらまた計算ボタンに戻る」): one button goes from step to
step (`stage`): 計算, 最適化, 止める while it runs, 最適化済み, and 最適化し直す once
the hand changed the plan after it. 「計算し直す」 and 「最適化前の案に戻す」 are
beside it.
「上限シミュレーション…」 tries other daily limits over the coming days
without writing anything (limit_sim_dialog.py).

The table can be narrowed to a system, a satellite series, a 依頼グループ, a
result and words (core/request/view.py): the files of each system are
written by different people, so the system, series and group chosen are
kept (per user). The group only narrows what is shown.
With a system chosen, 「書き出し」 writes that system's file only, with its
history rows and raises (tsudo, 2026-11-09); the requests another system's
person wrote earlier that day stay in that system (pinned, counted in the
status after 計算), and writing stops when someone wrote meanwhile (計算
again). 「すべてのシステム」
writes every system's file, as before.
"""
from __future__ import annotations

import threading
import time
from datetime import date
from typing import Optional

from qgis.core import QgsRectangle
from qgis.PyQt.QtCore import QCoreApplication, QDate, Qt, QTimer
from qgis.PyQt.QtGui import QBrush, QColor, QStandardItem, QStandardItemModel
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QFileDialog, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton,
    QTableView,
)

from . import theme
from ..core.catalog.api import CatalogConfig
from ..core.named_areas import settings_for as named_area_settings
from ..core.request.api import ScheduleRepository
from ..core.request.api import (
    HELD, TAKEN, chance_text, cloud_tip, cover_text, kind_text, merge_text, occurrence_text, pace_text, part_text, pass_text, past_text,
    reason_text, room_text, satellite_name, daily_time_text as time_text,
)
from ..core.request.api import convert_priority, row_rings
from ..core.request.api import look_text
from ..core.request.api import jst_day, priority_text
from ..core.request.api import BOOST, NO_SYSTEM, CandidateFilter, series_choices, shown
from ..core.request.api import RequestStoreConfig
from ..core.request.api import DayPlan
# 計算 and 書き出し themselves (core/request/day_files.py: the dashboards' 入力 part 撮像計画ファイル出力 does the same).
from ..core.request.api import (
    build_files, changed_text, day_text, earlier_line, fit_day, frozen, gather_day, improved_names, improved_text, own_folders, prepare, reset_plan, rows_of, save_written,
    write_files, written_text,
)
from ..core.request.api import plan_chances_text, plan_merged_text, plan_shared_text
from ..qgis_io import settings
from ..qgis_io.prefs import requests as request_prefs
from ..qgis_io.geometry import fit_map
from ..qgis_io.network import get_bytes
from ..qgis_io.request_io import load_schema
from ..qgis_io.tasks import Cancelled, error_text, run_task
from .docks import PluginDock, breakable, plain_label, plain_tip
from .emphasis import emphasize
from .flow_layout import FlowLayout
from .list_views import column_menus
from .memo_column import MEMO, memo_item
from .more_menu import MoreMenu
from .plan_overlay import PlanOverlay
from .time_edit import NowBoxes
from .check_filter import CheckFilter
from .request_groups import GroupFilter

#: 「メモ」: the request's note, hidden until shown from the header's menu (tsudo 2026-11-24).
COLUMNS = ("採用", "システム", "衛星", "撮像時刻", "依頼", "チーム", "区分", "優先度", "雲量", "枚数", "結果・理由", "繰り上げ", MEMO)
#: The column of 結果・理由.
RESULT_COLUMN = COLUMNS.index("結果・理由")
#: The column of 繰り上げ (checked to take the raise).
BOOST_COLUMN = COLUMNS.index("繰り上げ")
#: The steps of the button (`PlanFileDock.stage`), as written on it.
CALCULATE, IMPROVE, STOP, IMPROVED, IMPROVE_AGAIN = "計算", "最適化", "止める", "最適化済み", "最適化し直す"
#: What each says when pointed at.
STAGE_TIPS = {
    CALCULATE: "撮像済みの確認、最新の依頼の取得、雲量予報のあと、その日の依頼を枠に割り当て",
    IMPROVE: "計算した案から撮像をいくつか外して置き直し、優先度の高い依頼がより多く入る案を探す（書き出しは最適化しなくても可能）",
    STOP: "最適化を止めて、その時点の案を使う",
    IMPROVED: "この案は最適化済み。手動で採用・見送り・繰り上げを変えると、もう一度最適化できる",
    IMPROVE_AGAIN: "手動の変更を残したまま、全体をもう一度最適化",
}
#: How 「該当システムなし」 is kept in the settings (an empty value is 「すべてのシステム」).
_NO_SYSTEM_KEPT = "*none*"


def _now_ms() -> float:
    return time.time() * 1000


def _today() -> QDate:
    today = jst_day(_now_ms())
    return QDate(today.year, today.month, today.day)


class PlanFileDock(PluginDock):
    """The day's candidates, changes by hand, and writing the files."""

    def __init__(self, iface, context, open_settings, satellites, requests_changed=None, parent=None):
        super().__init__("SatObsPlanFiles", QCoreApplication.translate("PlanFileDock", "撮像計画ファイル出力"), context, open_settings, parent)
        self.iface = iface
        self.canvas = iface.mapCanvas()
        #: The requests' areas and the shots on the map (「地図に表示」).
        self.overlay = PlanOverlay(self.canvas)
        #: The candidate chosen in the table (drawn thick, its shot's requests too).
        self.chosen = None
        #: Calls back with the satellites to plan with (the imaging plan's catalog), once they are read.
        self.satellites = satellites
        #: Told when the ledger was read or changed here (the 「撮像依頼」 dock shows it again).
        self.requests_changed = requests_changed or (lambda requests=None: None)
        self.store: Optional[RequestStoreConfig] = None
        self.plan: Optional[DayPlan] = None
        self.task = None
        #: The 上限シミュレーション window, while open.
        self.simulation = None
        self._rendering = False
        #: Set to stop 「最適化」 while it runs; None when it does not.
        self._stop: Optional[threading.Event] = None
        #: What 「計算」 could not read, told again with the plan after 「最適化」.
        self._notes: list = []
        #: The candidates the table shows (row → candidate), after the filters.
        self.shown: list = []
        #: The system and series filters kept from last time, until their choices are there.
        self._kept_filter = request_prefs.plan_file_filter()
        #: The files last written.
        self.paths: list = []
        #: The 依頼グループ of the store's table, as last read (core/request/groups.py).
        self.groups: list = []
        #: The 「計画と実績の照合」 dialog, once opened.
        self.results = None
        #: The 「年間撮像上限」 dialog, while open.
        self.quota_window = None
        self._build()
        context.configChanged.connect(self._config_changed)
        self.visibilityChanged.connect(self._visibility)
        self._config_changed()

    def _visibility(self, visible: bool) -> None:
        if visible:
            self.draw()
        else:
            self.overlay.unpaint()
            self.canvas.refresh()

    def _build(self) -> None:
        layout = self.body
        self.store_choice = QComboBox()
        self.store_choice.setToolTip(self.tr("依頼の保存先"))
        self.store_choice.currentIndexChanged.connect(self._store_chosen)
        layout.addWidget(self.store_choice)
        # Rows of buttons and filters wrap, so that a dock at its usual width shows them all (and 「書き出し」)
        # without scrolling sideways.
        top = FlowLayout()
        top.addWidget(QLabel(self.tr("対象日（日本時間）")))
        self.day = QDateEdit()
        self.day.setCalendarPopup(True)
        self.day.setDisplayFormat("yyyy-MM-dd")
        # (A day worked out stays while its list is shown.)
        self.day_now = NowBoxes(self, (self.day, _today), held=lambda: self.plan is not None)
        top.addWidget(self.day)
        self.run_button = emphasize(QPushButton(self.tr(CALCULATE)))
        self.run_button.clicked.connect(lambda: self.press())
        top.addWidget(self.run_button)
        self.again_button = QPushButton(self.tr("計算し直す"))
        self.again_button.setToolTip(self.tr("同じ日の依頼と雲量予報を読み直して、最初から計算（最適化と手動の変更は消える）"))
        self.again_button.clicked.connect(lambda: self.run())
        self.back_button = QPushButton(self.tr("最適化前の案に戻す"))
        self.back_button.setToolTip(self.tr("「計算」の案に戻す（手動の採用・見送り・繰り上げは残る）"))
        self.back_button.clicked.connect(lambda: self.back())
        for b in (self.again_button, self.back_button):
            b.hide()
            top.addWidget(b)
        # Another day: to be worked out first.
        self.day.dateChanged.connect(lambda _day: self._update_buttons())
        self.sim_button = QPushButton(self.tr("上限シミュレーション…"))
        self.sim_button.setToolTip(self.tr("日ごとの上限や使うシステムを変えたときの枠超過・期限切れを、今後の日数で試算（依頼は変わらない）"))
        self.sim_button.clicked.connect(self.open_simulation)
        self.results_button = QPushButton(self.tr("照合…"))
        self.results_button.setToolTip(self.tr("出力した依頼が撮像されたかを画像カタログと照合（計画と実績の照合）"))
        self.results_button.clicked.connect(lambda: self.show_results())
        self.quota_button = QPushButton(self.tr("年間上限…"))
        self.quota_button.setToolTip(self.tr("センサー・モードごとの年間撮像上限の消費と残り、撮像ごとの「除外」（ノイズ・ジャミングなど）"))
        self.quota_button.clicked.connect(lambda: self.show_quotas())
        # The three that open their own windows in 「ツール ▾」 (tsudo 2026-12-01, 同時に出る UI を減らす).
        self.tools = MoreMenu(self, [self.sim_button, self.results_button, self.quota_button], text=self.tr("ツール"))
        top.addWidget(self.tools.button)
        layout.addLayout(top)
        # Request names and the services' messages: shown as written, never as HTML.
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)
        # What 「最適化」 did to the plan of 「計算」, in a line (the requests by name when pointed at).
        self.improved_line = plain_label(QLabel())
        self.improved_line.setWordWrap(True)
        self.improved_line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.improved_line.hide()
        layout.addWidget(self.improved_line)
        filters = FlowLayout()
        self.system_filter = QComboBox()
        self.system_filter.setToolTip(self.tr("このシステムの依頼のみを表示（見送りは、そのシステムで撮像可能なものも）。次回も同じ選択"))
        self.series_filter = QComboBox()
        self.series_filter.setToolTip(self.tr("この衛星シリーズの依頼のみを表示（採用は割り当てた衛星、見送りは撮像可能な衛星のシリーズ）。次回も同じ選択"))
        # 依頼グループ: only what is shown (the files are written per system, whoever's the requests are).
        self.group_filter = GroupFilter("plan_files")
        self.group_filter.setToolTip(self.tr("チームで絞り込み（チェックしたチームのどれか。表示のみで、書き出しはシステム単位）。次回も同じ選択"))
        # 結果 and 依頼グループ: check boxes, several at once (rows of any of those ticked shown).
        self.result_filter = CheckFilter(
            self.tr("すべての結果"), [(TAKEN, TAKEN, "", "#16a34a"), (HELD, HELD, "", "#9ca3af"),
                                    (self.tr("繰り上げ候補"), BOOST, self.tr("優先度の繰り上げを勧める依頼（未撮像になったもの・期限まで 2 日以内の期間内1回）"), "#b45309")],
            key="plan_files/results", tip=self.tr("この結果の依頼のみを表示（チェックしたもののどれか）。次回も同じ選択"))
        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(self.tr("名前・ID・番号・衛星"))
        self.search.setToolTip(self.tr("名前・依頼 ID・管理番号・識別番号・チーム・割り当てた衛星で絞り込み（空白で区切るとすべてを含むもの）"))
        self.search.setMinimumWidth(160)
        for w in (self.system_filter, self.series_filter, self.group_filter, self.result_filter):
            # Long system or series names do not widen the dock.
            w.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            w.setMinimumContentsLength(14)
            filters.addWidget(w)
        for w in (self.system_filter, self.series_filter):
            w.currentIndexChanged.connect(self._filter_changed)
        for w in (self.group_filter, self.result_filter):
            w.changed.connect(self._filter_changed)
        self.search.textChanged.connect(lambda _text: self.render())
        filters.addWidget(self.search)
        layout.addLayout(filters)
        self.model = QStandardItemModel(self)
        self.model.itemChanged.connect(self._item_changed)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.selectionModel().currentRowChanged.connect(lambda current, _: self._row(current.row()))
        layout.addWidget(self.table, 1)
        # The columns shown, hidden and in order from the header's right-click menu, kept per user.
        self.table_columns = column_menus("plan-files", self.table, self, hidden=(self.tr(MEMO),))
        moves = FlowLayout()
        self.up_button = QPushButton(self.tr("上へ"))
        self.up_button.clicked.connect(lambda: self.move(-1))
        self.down_button = QPushButton(self.tr("下へ"))
        self.down_button.clicked.connect(lambda: self.move(1))
        self.reset_button = QPushButton(self.tr("手動の変更を戻す"))
        self.reset_button.clicked.connect(self.reset)
        for b in (self.up_button, self.down_button, self.reset_button):
            moves.addWidget(b)
        self.on_map = QCheckBox(self.tr("地図に表示"))
        self.on_map.setChecked(True)
        self.on_map.setToolTip(self.tr("表示中の依頼の範囲（採用は緑、まとめは青、見送りは灰）と、書き出す撮像の範囲（破線）を地図に表示。"
                                       "行を選択するとその依頼へ移動し、同じ撮像の依頼も太線で表示"))
        self.on_map.toggled.connect(lambda _on: self.draw())
        moves.addWidget(self.on_map)
        layout.addLayout(moves)
        # What each system has left of its day: a line of its own (beside the buttons it was squeezed to a
        # column one character wide).
        self.room = QLabel()
        self.room.setWordWrap(True)
        layout.addWidget(self.room)
        # What the yearly quotas of the day's satellites have left (年間撮像上限) and how long the satellites with use time
        # limits are used (軌道の使用時間), after the day's fitting.
        self.quota_text = plain_label(QLabel())
        self.quota_text.setWordWrap(True)
        self.quota_text.hide()
        layout.addWidget(self.quota_text)
        # The folders the settings give the systems written (the box below is not used for those: tsudo 2026-12-28).
        self.own_folders = plain_label(QLabel())
        self.own_folders.setWordWrap(True)
        self.own_folders.hide()
        layout.addWidget(self.own_folders)
        out = QHBoxLayout()
        self.folder_label = QLabel(self.tr("出力先"))
        out.addWidget(self.folder_label)
        self.folder = QLineEdit(request_prefs.request_export_folder())
        self.folder.setPlaceholderText(self.tr("出力先が未設定のシステムのフォルダ"))
        out.addWidget(self.folder, 1)
        self.browse_button = QPushButton(self.tr("参照"))
        self.browse_button.clicked.connect(self._browse)
        out.addWidget(self.browse_button)
        #: In the box's place when it is not used.
        self.no_folder = QLabel()
        out.addWidget(self.no_folder, 1)
        self.write_button = emphasize(QPushButton(self.tr("書き出し")))
        self.write_button.setToolTip(self.tr("採用の依頼をシステムごとのファイルに書き出し、出力履歴と繰り上げを保存。"
                                             "システムを選択中ならそのシステムの分のみ（他のシステムのファイル・出力履歴はそのまま）"))
        self.write_button.clicked.connect(lambda: self.write())
        out.addWidget(self.write_button)
        layout.addLayout(out)
        self._update_buttons()

    def show_quotas(self):
        """Opens 「年間撮像上限」 for the chosen store, on the year of the chosen day."""
        if self.store is None:
            return None
        from .quota_dialog import QuotaDialog
        if self.quota_window is not None:
            self.quota_window.close()
        self.quota_window = QuotaDialog(self.context, self.store, self.chosen_day(), self)
        self.quota_window.show()
        self.quota_window.run()
        return self.quota_window

    def show_results(self, run: bool = True):
        """Opens 「計画と実績の照合」 (and follows the history up)."""
        from .plan_results_dialog import PlanResultsDialog
        if self.results is None:
            self.results = PlanResultsDialog(self)
        self.results.show()
        self.results.raise_()
        if run:
            self.results.run()
        return self.results

    def _config_changed(self) -> None:
        stores = self.context.config.request_stores
        self.store_choice.blockSignals(True)
        self.store_choice.clear()
        for s in stores:
            self.store_choice.addItem(s.label)
        self.store_choice.blockSignals(False)
        self.store_choice.setVisible(len(stores) > 1)
        self.store = stores[0] if stores else None
        self._forget()
        self.groups = []
        self.group_filter.set_groups([], ())
        self._fill_systems()
        self._fill_series()
        if self.results is not None:
            self.results.close()
            self.results = None
        if self.quota_window is not None:
            self.quota_window.close()
            self.quota_window = None
        self.render()
        self.status.setText(self.tr("撮像依頼の保存先が未設定（管理者に連絡: requestStores）［E703］") if self.store is None else "")

    def _store_chosen(self, index: int) -> None:
        stores = self.context.config.request_stores
        self.store = stores[index] if 0 <= index < len(stores) else None
        self._forget()
        self.groups = []
        self.group_filter.set_groups([], ())
        self.render()

    # --- Filters --------------------------------------------------------------------------------

    def _fill_systems(self) -> None:
        """The system filter's choices: every system of the settings, and 「該当システムなし」."""
        box = self.system_filter
        was = box.currentData() if box.count() else None
        if was is None and self._kept_filter.get("system"):
            kept = self._kept_filter["system"]
            was = NO_SYSTEM if kept == _NO_SYSTEM_KEPT else kept
        box.blockSignals(True)
        box.clear()
        box.addItem(self.tr("すべてのシステム"), None)
        for s in self.context.config.request_exports:
            box.addItem(s.label if s.label == s.system else f"{s.label}（{s.system}）", s.system)
        box.addItem(self.tr("該当システムなし"), NO_SYSTEM)
        index = box.findData(was) if was is not None else 0
        box.setCurrentIndex(max(0, index))
        box.blockSignals(False)

    def _fill_series(self) -> None:
        """The series filter's choices: those of the day's candidates, and the systems' own."""
        box = self.series_filter
        was = box.currentData() if box.count() else None
        if was is None and self._kept_filter.get("series"):
            was = self._kept_filter["series"]
        box.blockSignals(True)
        box.clear()
        box.addItem(self.tr("すべてのシリーズ"), None)
        names = series_choices(self.plan.candidates if self.plan else [], self.context.config.request_exports)
        if was and was.lower() not in {n.lower() for n in names}:
            names.append(was)
        for name in names:
            box.addItem(name, name)
        index = next((i for i in range(box.count()) if was and str(box.itemData(i) or "").lower() == was.lower()), 0)
        box.setCurrentIndex(index)
        box.blockSignals(False)

    def target(self) -> Optional[str]:
        """The system whose file 「書き出し」 writes: the one chosen, or None for all of them (and for 該当システムなし)."""
        return self.system_filter.currentData() or None

    def candidate_filter(self) -> CandidateFilter:
        """The filters as chosen."""
        return CandidateFilter(system=self.system_filter.currentData(), series=self.series_filter.currentData(),
                               result=tuple(self.result_filter.chosen()), text=self.search.text(),
                               group=self.group_filter.expanded(), mine=self.group_filter.my)

    def _filter_changed(self, _index: int = 0) -> None:
        system, series = self.system_filter.currentData(), self.series_filter.currentData()
        kept = _NO_SYSTEM_KEPT if system == NO_SYSTEM else system or ""
        self._kept_filter = {"system": kept, "series": series or ""}
        request_prefs.set_plan_file_filter(kept, series or "")
        if self.plan is not None and self.task is None and self.plan.target != self.target():
            # What the other systems' people wrote is pinned only when another system is written from here.
            self.plan.target = self.target()
            self.plan.refit()
        self.render()

    def open_simulation(self) -> None:
        """Opens 「上限シミュレーション」 for the chosen store, from the chosen day."""
        if self.store is None:
            return
        from .limit_sim_dialog import LimitSimDialog
        if self.simulation is not None:
            self.simulation.close()
        self.simulation = LimitSimDialog(self.context, self.store, self.satellites, self.chosen_day(), self)
        self.simulation.show()

    def _area_follow(self) -> Optional[tuple]:
        """
        For 地域の形に合わせる before 「計算」: the key its last look is kept
        under, the named area settings, their token, and the layer's last edit
        time and when it was looked at (None without the named area layer).
        """
        areas = named_area_settings(self.context.config)
        if areas is None or self.store is None:
            return None
        key = f"{self.store.url}|{areas.areas.url}"
        return key, areas, None, request_prefs.area_follow_stamp(key)

    def repository(self) -> ScheduleRepository:
        """The store's reads and writes (データ窓口)."""
        return ScheduleRepository(self.context.esri(), self.store, None)

    def written_outside(self) -> None:
        """
        The day's files written from the dashboards' 入力 part 撮像計画ファイル出力: the day worked out here is
        of the history as it was (「計算」 again before writing from here).
        """
        if self.plan is not None and self.task is None:
            note = self.tr("ダッシュボードの「撮像計画ファイル出力」で書き出しあり。ここから書き出す前に再度「計算」が必要")
            text = self.status.text()
            if note not in text:
                self.status.setText(f"{text}。{note}" if text else note)

    def close_all(self) -> None:
        """Stops nothing running but 「最適化」, and forgets the day (when the plugin is unloaded)."""
        self._forget()
        self.chosen = None
        self.overlay.remove()
        if self.simulation is not None:
            self.simulation.close()
            self.simulation = None
        if self.results is not None:
            self.results.close()
            self.results = None
        if self.quota_window is not None:
            self.quota_window.close()
            self.quota_window = None

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, self.tr("出力先"), self.folder.text())
        if folder:
            self.folder.setText(folder)

    def chosen_day(self) -> date:
        d = self.day.date()
        return date(d.year(), d.month(), d.day())

    def catalog(self) -> Optional[CatalogConfig]:
        store, catalogs = self.store, self.context.config.image_catalogs
        if store is None:
            return None
        if store.catalog:
            return next((c for c in catalogs if c.label == store.catalog), None)
        return catalogs[0] if catalogs else None

    def _forget(self) -> None:
        """The day worked out is none any more (and is not made better any further)."""
        self.plan = None
        if self._stop is not None:
            self._stop.set()

    # --- Working out the day --------------------------------------------------------------------

    def stage(self) -> str:
        """The step the day is at, as written on its button: CALCULATE, IMPROVE, STOP, IMPROVED or IMPROVE_AGAIN."""
        plan = self.plan
        if self._stop is not None:
            return STOP
        if plan is None or plan.day != self.chosen_day() or not plan.improvable:
            # (Nothing to improve: no request on a satellite's pass.)
            return CALCULATE
        if plan.kept is None:
            return IMPROVE
        return IMPROVED if plan.settled else IMPROVE_AGAIN

    def press(self) -> None:
        """The button of the step pressed."""
        stage = self.stage()
        if stage == STOP:
            self._stop.set()
            self.run_button.setEnabled(False)
        elif stage == CALCULATE:
            self.run()
        elif stage != IMPROVED:
            self.improve()

    def run(self) -> None:
        """Works the day out (satellites first, then the services in a task)."""
        if self.task is not None or self.store is None:
            return
        self.day_now.refresh()
        self.status.setText(self.tr("衛星カタログを取得中…"))
        self.run_button.setText(self.tr(CALCULATE))
        for b in (self.run_button, self.again_button, self.back_button):
            b.setEnabled(False)
        self.satellites(self._run_with, self._satellites_failed)

    def _satellites_failed(self, message: str) -> None:
        """The satellite catalog could not be read: says why and gives 「計算」 back (#70)."""
        self.status.setText(self.tr("衛星カタログの取得に失敗: {m}").format(m=message))
        self._update_buttons()

    def _run_with(self, sats) -> None:
        store = self.store
        config = self.context.config
        systems = config.request_exports
        day = self.chosen_day()
        repo = self.repository()
        forecast = config.cloud_forecast
        authcfg = settings.auth_for(forecast.url) if forecast else None
        now = _now_ms()
        catalog = self.catalog()
        follow = self._area_follow()
        context = self.context
        self.status.setText(self.tr("依頼と雲量予報を取得中…"))

        def work(task):
            return gather_day(repo, systems, sats, day, now, forecast=forecast, fetch=lambda url: get_bytes(url, authcfg),
                              read_outages=context.read_outages, satellite_names=context.satellite_names, catalog=catalog,
                              follow=follow, cancelled=task.isCanceled, check=task.check, progress=task.progress,
                              stop=(Cancelled,), said=error_text)

        def done(gathered):
            self.task = None
            if store is not self.store:
                # Another ledger chosen (or the settings read again) meanwhile: its day is not this one's to write.
                self.status.setText(self.tr("計算中に撮像依頼の保存先が変わったため、結果を破棄（再度「計算」が必要）"))
                self._update_buttons()
                return
            self.context.set_outages(gathered.outages)
            followed = gathered.followed
            if followed is not None and follow is not None:
                # Kept when nothing was held back (those are tried again at the next 「計算」).
                if followed.stamp is not None and not (followed.result and followed.result.held):
                    request_prefs.set_area_follow_stamp(follow[0], followed.stamp, now)
            if gathered.groups is not None:
                self.groups = gathered.groups
            self.group_filter.set_groups(self.groups, (r.group for r in gathered.requests))
            self.requests_changed(gathered.requests)
            self.plan = fit_day(gathered, day, systems, store.look_ahead_days, self.target())
            self._notes = gathered.notes
            self._fill_series()
            self.render()
            self._tell_day()
            self._update_buttons()

        def failed(message):
            self.task = None
            self.status.setText(self.tr("計算に失敗: {m}").format(m=message))
            self._update_buttons()

        self.task = run_task(self.tr("本日分の計算"), work, done, failed)

    def _tell_day(self) -> None:
        self.status.setText(day_text(self.plan, self._notes, not self.context.config.request_exports))

    def improve(self) -> None:
        """Makes the plan better (「最適化」) in a task; the plan shown stays until the better one is there."""
        plan = self.plan
        if plan is None or self.task is not None or not plan.improvable:
            return
        stop = self._stop = threading.Event()
        said = self.tr("最適化中… {n}%（「止める」でその時点の案を使う）")
        self.status.setText(said.format(n=0))

        def work(task):
            return plan.improved(lambda step, steps: task.progress(100 * step / steps), lambda: stop.is_set() or task.isCanceled())

        def ended():
            self.task = self._stop = None

        def done(kept):
            ended()
            if plan is not self.plan:
                # Another ledger chosen (or the settings read again) meanwhile.
                self._update_buttons()
                return
            # (A system chosen meanwhile: what was written for the others is pinned.)
            plan.target = self.target()
            plan.keep(kept)
            self.render()
            self._tell_day()

        def failed(message):
            ended()
            if plan is self.plan:
                self.status.setText(self.tr("最適化に失敗（案は最適化する前のまま）: {m}").format(m=message))
            self._update_buttons()

        self.task = run_task(self.tr("撮像計画の最適化"), work, done, failed)
        told = [0]

        def tell(percent):
            # By fives: each line told lays the whole dock out again.
            n = int(percent // 5) * 5
            if self._stop is stop and n != told[0]:
                told[0] = n
                self.status.setText(said.format(n=n))

        self.task.progressChanged.connect(tell)
        self._update_buttons()

    def back(self) -> None:
        """「最適化前の案に戻す」: the plan of 「計算」, with the hand's changes."""
        if self.plan is None or self.task is not None or self.plan.kept is None:
            return
        self.plan.keep(None)
        self.render()
        self._tell_day()

    def merged_text(self) -> str:
        """「・まとめ 2 組（5 件）」: requests put into one shot, after a calculation."""
        return plan_merged_text(self.plan)

    def chances_text(self) -> str:
        """「・残りの撮像機会が少なく先に置いた依頼 2 件・晴れる日を待つ依頼 1 件」: what the chances did, after a calculation."""
        return plan_chances_text(self.plan)

    def shared_text(self) -> str:
        """「・分担 2 件（5 回の撮像に）」: areas too big for one shot handed out in shots of several satellites or passes."""
        return plan_shared_text(self.plan)

    # --- The table ------------------------------------------------------------------------------

    def zone_changed(self) -> None:
        """時刻の表示 changed (日本時間・UTC): the list drawn again in it (ui/docks.py)."""
        super().zone_changed()
        self.render()

    def render(self) -> None:
        self._rendering = True
        self.model.clear()
        self.model.setHorizontalHeaderLabels([self.tr(c) for c in COLUMNS])
        plan = self.plan
        chosen = self.candidate_filter()
        self.shown = shown(plan.candidates, chosen) if plan else []
        for c in self.shown:
            self._add_row(c)
        self._rendering = False
        # The day's limits of each system (システムの障害 may make them stricter).
        rooms = (room_text(plan.candidates, plan.systems, plan.sats, plan.day, plan.passes.now if plan.passes is not None else None)
                 if plan else {})
        listed = [s for s in (plan.systems if plan else []) if not chosen.system or s.system == chosen.system]
        total = len(plan.candidates) if plan else 0
        parts = [self.tr("表示 {n}/{m} 件").format(n=len(self.shown), m=total)] if len(self.shown) != total else []
        self.room.setText("　".join(parts + [f"{s.label} {rooms[s.system]}" for s in listed]))
        self._render_limits(plan)
        self.improved_line.setText(improved_text(plan))
        self.improved_line.setToolTip(plain_tip(improved_names(plan)) if plan else "")
        self.improved_line.setVisible(bool(self.improved_line.text()))
        if self.chosen is not None and not any(c is self.chosen for c in self.shown):
            self.chosen = None
        self.draw()
        self._update_buttons()

    def _render_limits(self, plan) -> None:
        """年間上限 and 使用時間 of the day, coloured when little is left."""
        self.quota_text.setText("")
        lines, low = [], False
        if plan is not None and plan.quotas is not None and plan.quotas.usages:
            able = {id(s): s for c in plan.candidates for group in c.able.values() for s in group}
            texts = plan.quotas.texts(able.values())
            lines += [self.tr("年間上限 ") + t + (self.tr("　※残りわずか") if warn else "") for t, warn in texts]
            low = any(warn for _, warn in texts)
        if plan is not None:
            # 軌道の使用時間: each satellite with limits used on the day (its longest pass, its day).
            texts = plan.uses.texts()
            lines += [self.tr("使用時間 ") + t + (self.tr("　※残りわずか") if warn else "") for t, warn in texts]
            low = low or any(warn for _, warn in texts)
        self.quota_text.setText("\n".join(lines))
        theme.tint(self.quota_text, "color: #b45309;" if low else "")
        self.quota_text.setVisible(bool(self.quota_text.text()))

    def _add_row(self, c) -> None:
        """One candidate as a row of the table."""
        r = c.request
        take = QStandardItem()
        take.setCheckable(True)
        take.setCheckState(Qt.CheckState.Checked if c.result == TAKEN else Qt.CheckState.Unchecked)
        take.setToolTip(self.tr("チェックを外すと見送り、入れると枠を超えても採用"))
        prio = f"{priority_text(r.priority)} → {c.priority}"
        if c.system:
            prio += f"（{convert_priority(c.priority, c.system.priority)}）"
        cloud = "" if not (c.weather or c.mixed) else ("—" if c.forecast is None else f"{round(c.forecast)}%")
        reason = reason_text(c) if c.result == HELD else ""
        merged = merge_text(c) if c.result == TAKEN else ""
        note = "・".join(x for x in (reason, past_text(c), merged, part_text(c), cover_text(c), kind_text(c), chance_text(c), look_text(c), pace_text(c), *c.warnings) if x)
        boost = QStandardItem(f"+{c.boost_offer - r.boost}（{c.boost_reason}）" if c.boost_offer is not None else "")
        if c.boost_offer is not None:
            boost.setCheckable(True)
            boost.setCheckState(Qt.CheckState.Checked if c.boost_taken else Qt.CheckState.Unchecked)
            boost.setToolTip(self.tr("チェックで優先度を 100 繰り上げ（書き出しのときに台帳へ保存）"))
        taken = c.result == TAKEN
        scenes = (self.tr("同乗") if c.member else str(c.scenes)) if taken else ""
        times = occurrence_text(c)
        items = [take, *(QStandardItem(t) for t in (
            c.system.label if c.system else "", satellite_name(c), time_text(c.planned) if taken else "",
            f"{r.name}（{times}）" if times else r.name, r.group,
            r.category, prio, cloud, scenes, (c.result + ("：" + note if note else "")))), boost, memo_item(r.note)]
        result = items[RESULT_COLUMN]
        color = QColor("#16a34a" if taken else "#6b7280")
        if taken and merged:
            # Put together with others (まとめ): told apart from the rest.
            color = QColor("#2563eb")
        result.setForeground(QBrush(color))
        if c.warnings:
            result.setForeground(QBrush(QColor("#b45309")))
        tip = pass_text(c) if taken else ""
        if tip:
            for item in items[2:4]:
                item.setToolTip(plain_tip(tip))
        if merged:
            result.setToolTip(plain_tip(merged))
        if c.weather or c.mixed:
            items[COLUMNS.index("雲量")].setToolTip(plain_tip(cloud_tip(c)))
        self.model.appendRow(items)

    # --- The map --------------------------------------------------------------------------------

    def _row(self, row: int) -> None:
        if 0 <= row < len(self.shown):
            self.chosen = self.shown[row]
            self.draw()
            self.zoom()

    def map_polygons(self) -> list:
        """
        What 「地図に表示」 draws: each request shown with its own area (taken
        green, put together blue, held back grey), and the shots of the rows
        taken (the outline of the scenes, dashed; the area a merged row is
        written with). A row a system writes as the rectangle round its area
        (`areaShape` rotatedBox) has that rectangle dashed in amber. The chosen
        one, its shot and the requests in it stand out.
        """
        chosen = self.chosen
        mine = set(map(id, chosen.shots)) if chosen is not None else set()
        # The shots of an area shared out (分担) stand out together: the request's area is drawn once.
        head = (chosen.main or chosen) if chosen is not None else None
        out, shots, boxes = [], {}, []
        for c in sorted(self.shown, key=lambda c: c is chosen or c is head):
            taken = c.result == TAKEN
            if taken and not c.member:
                for s in c.shots:
                    # A shot of an area shared out: the part its row is written with.
                    shots[id(s)] = (s, row_rings(c, c.system.merge_margin)[0] if c.part and c.system else s.area_ring())
                if c.system is not None and c.system.area_shape == "rotatedBox" and not c.part and not c.together and c.request.rings:
                    boxes.append((row_rings(c, c.system.merge_margin, c.system.area_shape), "#d97706", 3 if c is head else 1, "", True))
            if not c.request.rings or c.main is not None:
                continue
            color = ("#2563eb" if c.merged else "#16a34a") if taken else "#9ca3af"
            fellow = taken and bool(mine) and any(id(s) in mine for s in c.shots)
            out.append(([[list(p[:2]) for p in r] for r in c.request.rings], color, 3 if c is head else 2 if fellow else 1,
                        (c.request.name or c.request.id) if c is head else ""))
        out += [([ring], "#7c3aed", 3 if id(s) in mine else 1, "", True) for s, ring in shots.values()]
        return out + boxes

    def draw(self) -> None:
        if not self.on_map.isChecked() or not self.isVisible() or self.plan is None:
            self.overlay.unpaint()
            self.canvas.refresh()
            return
        self.overlay.paint(self.map_polygons())
        self.canvas.refresh()

    def zoom(self) -> None:
        """To the chosen request and its shot."""
        c = self.chosen
        if c is None:
            return
        points = [p[:2] for r in c.request.rings for p in r] + [p for s in c.shots for p in s.area_ring()]
        if not points:
            return
        xs, ys = [p[0] for p in points], [p[1] for p in points]
        box = QgsRectangle(min(xs), min(ys), max(xs), max(ys))
        box = box.buffered(max(box.width(), box.height()) * 0.2 + 0.01)
        if fit_map(self.canvas, box):
            self.canvas.refresh()

    def _item_changed(self, item: QStandardItem) -> None:
        if self.plan is None or self._rendering:
            return
        if not 0 <= item.row() < len(self.shown):
            return
        c = self.shown[item.row()]
        checked = item.checkState() == Qt.CheckState.Checked
        if self.task is not None:
            # Not while writing: the files and history are made from the plan as it was (#84).
            was = c.result == TAKEN if item.column() == 0 else c.boost_taken
            if checked != was:
                self._rendering = True
                item.setCheckState(Qt.CheckState.Checked if was else Qt.CheckState.Unchecked)
                self._rendering = False
            return
        if item.column() == 0:
            c.manual = TAKEN if checked else HELD
        elif item.column() == BOOST_COLUMN:
            c.boost_taken = checked
        else:
            return
        # Not while the model is telling of the change: refitting rebuilds the model.
        QTimer.singleShot(0, lambda: self.refit(c))

    def refit(self, keep=None) -> None:
        self.plan.refit()
        self.render()
        row = next((i for i, c in enumerate(self.shown) if c is keep), -1) if keep is not None else -1
        if row >= 0:
            self.table.selectRow(row)

    def move(self, step: int) -> None:
        """Moves the chosen row up or down past the next row shown (kept as a place in the order; not once improved)."""
        if self.plan is None or self.task is not None or self.plan.kept is not None:
            return
        row = self.table.currentIndex().row()
        rows = self.shown
        if not (0 <= row < len(rows)) or not (0 <= row + step < len(rows)):
            return
        for i, c in enumerate(self.plan.candidates):
            c.rank = float(i)
        a, b = rows[row], rows[row + step]
        a.rank, b.rank = b.rank, a.rank
        self.refit(a)

    def reset(self) -> None:
        if self.plan is None or self.task is not None:
            return
        reset_plan(self.plan)
        self.render()

    def _update_buttons(self) -> None:
        busy = self.task is not None
        has = self.plan is not None and bool(self.plan.candidates)
        stage = self.stage()
        self.run_button.setText(self.tr(stage))
        self.run_button.setToolTip(self.tr(STAGE_TIPS[stage]))
        self.run_button.setEnabled(stage == STOP and not self._stop.is_set() or not busy and self.store is not None and stage != IMPROVED)
        kept = self.plan is not None and self.plan.kept is not None
        self.again_button.setVisible(stage not in (CALCULATE, STOP))
        self.back_button.setVisible(kept and stage != STOP)
        for b in (self.again_button, self.back_button):
            b.setEnabled(not busy)
        self.sim_button.setEnabled(self.store is not None)
        for b in (self.up_button, self.down_button, self.reset_button):
            b.setEnabled(has and not busy and not (kept and b is not self.reset_button))
            if b is not self.reset_button:
                b.setToolTip(self.tr("最適化した案では並び順を使わない（「最適化前の案に戻す」で使用可）") if kept else "")
        target = self.target()
        self.write_button.setEnabled(has and not busy and self.system_filter.currentData() != NO_SYSTEM and any(
            c.to_write and (target is None or c.system.system == target) for c in self.plan.candidates))
        label = next((s.label for s in self.context.config.request_exports if s.system == target), target) if target else ""
        self.write_button.setText(self.tr("{system} を書き出し").format(system=label) if target else self.tr("書き出し"))
        self._show_folders(target)

    def _show_folders(self, target: Optional[str]) -> None:
        """
        Where the files go: the settings' folders of the systems written, and the box 「出力先」 only when some have
        none there (it is theirs alone).
        """
        listed, box = own_folders(self.context.config.request_exports, target)
        text = "\n".join(self.tr("{s} の出力先（システムの設定）: {f}").format(s=s, f=breakable(f)) for s, f in listed)
        self.own_folders.setText(text)
        self.own_folders.setToolTip(plain_tip("\n".join(f"{s}: {f}" for s, f in listed)))
        self.own_folders.setVisible(bool(text))
        self.folder_label.setText(self.tr("他のシステムの出力先") if listed else self.tr("出力先"))
        for w in (self.folder_label, self.folder, self.browse_button):
            w.setVisible(box)
        self.no_folder.setVisible(not box)

    # --- Writing --------------------------------------------------------------------------------

    def write(self, ask: bool = True) -> None:
        """
        Builds the files (schemas read and the day's earlier history counted
        in a task), asks, writes them, then saves the history and raises.
        """
        if self.plan is None or self.task is not None or self.system_filter.currentData() == NO_SYSTEM:
            return
        live = self.plan
        if live.target != self.target():
            # The system chosen while a task ran: fitted for it before writing.
            live.target = self.target()
            live.refit()
            self.render()
        # One copy for the files, the history and the raises, whatever is changed in the table meanwhile (#84).
        plan = frozen(live)
        run = _now_ms()
        repo = self.repository()
        self.status.setText(self.tr("ファイルを作成中…"))

        def work(task):
            return build_files(plan, repo, run, load_schema)

        def done(built):
            self.task = None
            self._update_buttons()
            if built.files is None:
                self.status.setText(changed_text(plan, built.changed, built.gone))
                return
            self._write_files(plan, run, built.files, ask, built.earlier)

        def failed(message):
            self.task = None
            self.status.setText(self.tr("ファイルの作成に失敗: {m}").format(m=message))
            self._update_buttons()

        self.task = run_task(self.tr("出力ファイルの作成"), work, done, failed)
        self._update_buttons()

    def _confirm(self, lines: list, ready) -> Optional[bool]:
        """
        Asks before writing: None to stop, else whether the day's earlier
        history rows (not yet followed up; of the system written) are
        replaced rather than kept.
        """
        if not ready.earlier:
            ok = QMessageBox.question(self, self.tr("書き出し"), plain_tip("\n".join(lines))) == QMessageBox.StandardButton.Yes
            return False if ok else None
        lines = [*lines, "", earlier_line(ready)]
        box = QMessageBox(QMessageBox.Icon.Question, self.tr("書き出し"), plain_tip("\n".join(lines)), parent=self)
        replace = box.addButton(self.tr("置き換えて書き出し"), QMessageBox.ButtonRole.AcceptRole)
        keep = box.addButton(self.tr("追加して書き出し"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(self.tr("取消"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(replace)
        box.exec()
        clicked = box.clickedButton()
        return True if clicked is replace else False if clicked is keep else None

    def _write_files(self, plan: DayPlan, run: float, files: list, ask: bool, earlier: int = 0) -> None:
        # A system split into files (maxPerFile) writes all of them or, when one is not fit (schema …), none.
        fallback = self.folder.text().strip()
        ready = prepare(plan, run, files, fallback, earlier)
        if ready.problem:
            self.status.setText(ready.problem)
            return
        replace = bool(earlier)
        if ask:
            choice = self._confirm(ready.lines, ready)
            if choice is None:
                self.status.setText(self.tr("書き出しを取消"))
                return
            replace = choice
        writing = write_files(plan, ready)
        self.paths = writing.paths
        if fallback:
            request_prefs.set_request_export_folder(fallback)
        repo = self.repository()
        rows = rows_of(plan, run, writing, repo)

        def work(task):
            return save_written(repo, plan, run, rows, writing, replace, earlier)

        def done(result):
            self.task = None
            self.status.setText(written_text(ready, writing, rows, result, bool(repo.store.history)))
            self._update_buttons()
            self.requests_changed()

        def failed(message):
            self.task = None
            self.status.setText(self.tr("ファイルは書き出し済み。出力履歴と繰り上げの保存に失敗（再度「書き出し」で置き換えるとやり直し可能）: {m}").format(m=message))
            self._update_buttons()

        self.task = run_task(self.tr("出力履歴の保存"), work, done, failed)
        self._update_buttons()
