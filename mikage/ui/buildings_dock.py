"""
「建物」: the building ledger (core/buildings.py; tsudo 2026-11-29 「ミカゲとして
汎用的に建物を管理したい」), the settings file's `buildings`.

The dock lists the buildings in the map's view (up to `buildings.viewWidth`
wide; read again as the map moves) or those found by their name or id
(「地図の範囲」 off: 「検索」 asks the ledger), and draws their outlines by
their state while it is shown. Choosing one shows its values, where they came
from, the attributes edited by hand, its named areas, openings and its
changes (TBL_BUILDING_CHANGE: who, when, what it was before, what it was seen
on).

Those who plan and those who read the images (`building.edit`) add a building
by drawing its outline (「新規（外形を描く）」), change its values
(「編集…」: name, use — the named areas' categories —, state and when it was
seen, heights, levels, the ground, where the height came from, a note; and
what they were seen on), draw its outline again (「外形を描き直す」), put an
attribute back to its source's value (「出典の値に戻す…」: an import writes
it again) and delete it. What they change is marked as edited by hand, so an
import leaves it (tools/arcgis/import_buildings.py).

「地図で選択」 (and the map's 「ここの建物」) chooses the building under a
click; 見通し's 「建物ドックで開く」 shows its building here.

段階 2 (つながり): the records of 観測記録 at the building (BUILDING_ID: the tab
「観測記録」, opened there by a double click), the chosen building put in an event (「イベントに追加」:
TBL_EVENT_LINK's ITEM_TYPE `building`) and linked to reference infos
(「参考情報に紐付け…」: TBL_REFERENCE_LINK's `building`), both listed under
it; a request made over its outline (「この建物で依頼…」) and the image
catalog searched over it (「この建物の画像」), through the other features'
ports (ui/ports.py).

地域 (tsudo 2026-12-03 「建物ドックに追加しよう。ジオメトリ的に関係があるところを簡単に
紐付けられるように。ただ、重なってなくてもできるようにして」): the chosen building's
named areas (地名・共有の関心地域, TBL_BUILDING_AREA_LINK) in the box 「地域」, added
from the areas near its outline (「＋ 地域…」), changed and taken off there;
「地域にまとめて紐付け…」 links the buildings in and around one area at once
(ui/building_areas.py, core/building_areas.py).

立体 (tsudo 2026-11-30 「じゃおすすめで」, the card 「別ウィンドウ＋読むタブ」): the
tab 「立体」 shows the chosen building's 3D as 見通し makes it (from its
numbers when its roof's shape is set, else its row in TBL_BUILDING_3D, else
a box), where it came from and its LOD; those who edit open 「立体の編集」
(ui/building_3d_window.py) from there, a window of its own that follows the
building chosen here.
"""
from __future__ import annotations

import time
from dataclasses import replace
from typing import Callable, Optional, Sequence

from qgis.core import QgsCoordinateReferenceSystem, QgsProject, QgsRectangle, QgsWkbTypes
from qgis.gui import QgsMapToolEmitPoint, QgsRubberBand
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QDate, Qt, QTimer
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMenu, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from ..qgis_io.closing import delete_later
from . import theme
from ..core import time_display
from ..core import building_3d as b3
from ..core import building_areas as ba
from ..core import building_scene as bscene
from ..core import building_shape as bs
from ..core import buildings as bl
from ..core import events as ev
from ..core.named_areas import category_names, category_tree
from ..core.obs.api import absent_word, away_ids
from ..core.organizations import BUILDING as ORG_BUILDING
from ..core.reference_info import BUILDING as REFERENCE_BUILDING, LinkTarget
from ..qgis_io import building_scene_io as scene_io
from ..qgis_io import map_tools
from ..qgis_io.geometry import clicked_place, fit_map, no_click_text, rings_geometry, view_box
from ..qgis_io.tasks import run_task
from .building_3d_window import Building3DWindow
from .building_areas import AreaLinkField, BulkAreaLinkDialog, save_in_task, saved_text
from .building_view import BuildingView
from .catalog_overlay import DrawTool
from .docks import PluginDock, ask_no, name_cancel, plain_label, plain_tip
from .empty_note import EmptyNote, quoted, why_empty
from .fit import fit_text
from .flow_layout import FlowLayout
from .more_menu import MoreMenu
from .list_views import column_menus
from .org_widgets import OrgField
from .table_fill import filling
from .ports import Ports

TITLE = "建物"
WGS84 = QgsCoordinateReferenceSystem("EPSG:4326")
COLUMNS = ("建物名", "用途", "状態", "高さ", "階数", "建物 ID")
HISTORY_COLUMNS = ("日時", "項目", "前", "後", "確認の根拠", "操作者")
#: The records of 観測記録 at the building (BUILDING_ID).
RECORD_COLUMNS = ("撮像日時", "対象物", "種別", "活動", "画像")
#: The states it went through (段階 3), the oldest first.
STATE_COLUMNS = ("時期", "状態", "確認の根拠", "操作者")
#: The outlines' colours by state ("" and 不明 the last), and the one chosen.
STATE_COLORS = {bl.IN_USE: "#2563eb", bl.BUILDING_UP: "#f59e0b", bl.DEMOLISHED: "#9ca3af", bl.UNKNOWN: "#7c3aed"}
CHOSEN_COLOR = "#f97316"
#: Waits after the map moved before reading the buildings in view (ms).
MOVE_WAIT_MS = 600
#: The sources a hand-added building has (SOURCE).
HAND_SOURCE = "手入力"


def _m_per_degree(lat: float) -> float:
    import math

    return 111_320.0 * max(0.01, math.cos(math.radians(lat)))


def _local_day(ms: Optional[int]) -> str:
    return bl.day_text(ms) if ms is not None else ""


def _local_time(ms: Optional[int]) -> str:
    if ms is None:
        return ""
    return time_display.text(ms)


class BuildingForm(QDialog):
    """「新規」「編集」: one building's values and what they were seen on. Not modal: the map stays to be looked at."""

    def __init__(self, dock: "BuildingsDock", building: bl.LedgerBuilding, before: Optional[bl.LedgerBuilding], parent=None):
        super().__init__(parent)
        fit_text(self)
        self.dock = dock
        self.building = building
        self.before = before
        self.setWindowTitle(self.tr("建物の編集") if before is not None else self.tr("新しい建物"))
        form = QFormLayout(self)
        self.id_label = plain_label(QLabel(building.id))
        self.id_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form.addRow(self.tr("建物 ID"), self.id_label)
        self.name_edit = QLineEdit(building.name)
        self.name_edit.setPlaceholderText(self.tr("例: 第1倉庫"))
        form.addRow(self.tr("建物名"), self.name_edit)
        self.category = QComboBox()
        self.category.setToolTip(self.tr("ネームドエリアの分類（地域のカテゴリー）と同じ一覧"))
        self.category.addItem("", "")
        for depth, c in dock.category_rows():
            self.category.addItem("　" * depth + c.name, c.id)
        if building.category and self.category.findData(building.category) < 0:
            self.category.addItem(dock.category_name(building.category), building.category)
        self.category.setCurrentIndex(max(0, self.category.findData(building.category)))
        form.addRow(self.tr("用途"), self.category)
        state_row = QHBoxLayout()
        self.state = QComboBox()
        self.state.addItem("", "")
        for st in bl.STATES:
            self.state.addItem(st, st)
        self.state.setCurrentIndex(max(0, self.state.findData(building.state)))
        self.has_state_date = QCheckBox(self.tr("確認日"))
        self.state_date = QDateEdit()
        self.state_date.setCalendarPopup(True)
        self.state_date.setDisplayFormat("yyyy-MM-dd")
        day = bl.day_text(building.state_date) if building.state_date is not None else ""
        self.state_date.setDate(QDate.fromString(day, "yyyy-MM-dd") if day else QDate.currentDate())
        self.has_state_date.setChecked(building.state_date is not None)
        self.state_date.setEnabled(self.has_state_date.isChecked())
        self.has_state_date.toggled.connect(self.state_date.setEnabled)
        # A state changed: seen today unless said otherwise.
        self.state.currentIndexChanged.connect(self._state_changed)
        state_row.addWidget(self.state, 1)
        state_row.addWidget(self.has_state_date)
        state_row.addWidget(self.state_date)
        form.addRow(self.tr("状態"), state_row)
        self.height_edit = self._number(building.height, self.tr("m（屋根の頂部まで）"))
        form.addRow(self.tr("高さ"), self.height_edit)
        self.eave_edit = self._number(building.eave, self.tr("m（軒まで。任意）"))
        form.addRow(self.tr("軒の高さ"), self.eave_edit)
        self.levels_edit = self._number(building.levels, self.tr("階（任意）"), count=True)
        form.addRow(self.tr("階数"), self.levels_edit)
        self.base_edit = self._number(building.base, self.tr("m（地面の標高。任意）"))
        form.addRow(self.tr("地面の標高"), self.base_edit)
        self.height_source = QLineEdit(building.height_source)
        self.height_source.setPlaceholderText(self.tr("例: 画像の影から、資料の値、OSM（高さは階数から推定）"))
        form.addRow(self.tr("高さの出典"), self.height_source)
        # The outline: its size, drawn on the map by the dock (「外形を描き直す」).
        self.outline_label = plain_label(QLabel(bl.outline_text(building.rings) or self.tr("なし")))
        form.addRow(self.tr("外形"), self.outline_label)
        self.note_edit = QPlainTextEdit(building.note)
        self.note_edit.setMinimumHeight(50)
        form.addRow(self.tr("メモ"), self.note_edit)
        # What it was seen on (the change rows' 確認のもと and image).
        self.source_edit = QLineEdit(dock.last_source)
        self.source_edit.setPlaceholderText(self.tr("例: 画像 2026-11-28 の判読、〇〇の資料"))
        self.source_edit.setToolTip(self.tr("変更の記録に残る（何を根拠に編集したか）"))
        form.addRow(self.tr("確認の根拠"), self.source_edit)
        self.image_edit = QLineEdit(dock.last_image)
        self.image_edit.setPlaceholderText(self.tr("画像 ID（任意）"))
        form.addRow(self.tr("確認した画像"), self.image_edit)
        self.problem = plain_label(QLabel())
        theme.tint(self.problem, "color: #b91c1c")
        self.problem.setWordWrap(True)
        form.addRow(self.problem)
        self.button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        name_cancel(self.button_box)
        self.button_box.accepted.connect(self._accept)
        self.button_box.rejected.connect(self.reject)
        form.addRow(self.button_box)
        #: Saves the building: `saver(building, source, image, done, failed)`.
        self.saver: Optional[Callable] = None
        self.resize(520, 0)

    def _number(self, value, placeholder: str, count: bool = False) -> QLineEdit:
        e = QLineEdit("" if value is None else (str(int(value)) if count else bl.number_text(value)))
        e.setPlaceholderText(placeholder)
        return e

    def _state_changed(self, _i: int) -> None:
        if self.state.currentData() != (self.before.state if self.before is not None else ""):
            self.has_state_date.setChecked(True)
            self.state_date.setDate(QDate.currentDate())

    def value(self) -> bl.LedgerBuilding:
        b = self.building

        def number(edit: QLineEdit, role: str):
            return bl.value_of(role, edit.text())

        state_date = bl.day_ms(self.state_date.date().toString("yyyy-MM-dd")) if self.has_state_date.isChecked() else None
        return replace(
            b, name=self.name_edit.text().strip(), category=self.category.currentData() or "", state=self.state.currentData() or "",
            state_date=state_date, height=number(self.height_edit, "height"), eave=number(self.eave_edit, "eave"),
            levels=number(self.levels_edit, "levels"), base=number(self.base_edit, "base"),
            height_source=self.height_source.text().strip(), note=self.note_edit.toPlainText().strip())

    def _bad_numbers(self) -> list[str]:
        out = []
        for edit, label in ((self.height_edit, "高さ"), (self.eave_edit, "軒の高さ"), (self.levels_edit, "階数"), (self.base_edit, "地面の標高")):
            t = edit.text().strip()
            if t and bl.value_of("height", t) is None:
                out.append(self.tr("{l}は数で入力").format(l=self.tr(label)))
        return out

    def _accept(self) -> None:
        problems = self._bad_numbers()
        v = self.value()
        problems += bl.check_building(v)
        if problems:
            self.problem.setText("・".join(problems))
            return
        if self.before is not None and not bl.differences(self.before, v):
            self.problem.setText(self.tr("変更なし"))
            return
        if self.saver is None:
            self.accept()
            return
        self.problem.setText(self.tr("保存中…"))
        self.button_box.setEnabled(False)

        def failed(message: str) -> None:
            if sip.isdeleted(self):
                return
            self.button_box.setEnabled(True)
            self.problem.setText(self.tr("保存に失敗: {m}").format(m=message))

        self.saver(v, self.source_edit.text().strip(), self.image_edit.text().strip(),
                   lambda: None if sip.isdeleted(self) else self.accept(), failed)


class BuildingsDock(PluginDock):
    """「建物」."""

    def __init__(self, iface, context, open_settings: Callable[[], None], ports: Ports, parent=None):
        super().__init__("SatObsBuildings", "建物", context, open_settings, parent)
        self.iface = iface
        self.canvas = iface.mapCanvas()
        #: 共有の関心地域: the categories (用途) and the names of the named areas.
        self.org_areas = ports.org_areas
        #: The categories' ids as last heard from there.
        self._category_ids: set[str] = set()
        #: The other features' ports (ui/ports.py): イベント, 参考情報, 撮像依頼 and 画像カタログ (つながり).
        self.events_port = ports.events
        self.references = ports.references
        self.requests = ports.requests
        self.catalog = ports.catalog
        #: 観測記録 (its port): the records at the building (the tab 「観測記録」).
        self.observations = ports.observations
        #: 影から高さ (its port): 「立体の編集」 takes its last height as the ridge.
        self.shadow = ports.shadow
        #: SAR シミュレーション (offer_sar_sim): `simulate(lon, lat, name)` for 「この建物の周辺を SAR シミュレーション」.
        self._sar_sim_with = None
        #: The buildings listed (in view or found), as read; those shown after the words and the state.
        self.buildings: list[bl.LedgerBuilding] = []
        self.shown: list[bl.LedgerBuilding] = []
        #: Where the list came from: "view" (the map's view: its box) or "search" (its words).
        self.listed_for: tuple = ("", None)
        #: Each building's changes, openings and named areas (its rows of TBL_BUILDING_AREA_LINK, 外した too), read as it is chosen.
        self.changes: dict[str, list[bl.BuildingChange]] = {}
        self.openings: dict[str, list] = {}
        self.links: dict[str, list[ba.AreaLink]] = {}
        #: 「地域にまとめて紐付け…」 (made when opened) and its saving.
        self.bulk_dialog: Optional[BulkAreaLinkDialog] = None
        self.bulk_task = None
        #: Each building's rows in TBL_BUILDING_3D (b3.ThreeDRow, faces about its centre), read as it is chosen.
        self.three_d: dict[str, list] = {}
        #: 「立体の編集」 (made when first opened) and the building the tab 「立体」 was last fitted to.
        self.shape_window: Optional[Building3DWindow] = None
        self._shape_for = ""
        #: 「3D マップで表示」 reading the buildings (True while it does).
        self.scene_task = None
        #: Each building's events (their names) and reference infos ([(link, info)]), read as it is chosen.
        self.event_names: dict[str, list[str]] = {}
        self.infos: dict[str, list] = {}
        #: Each building's records (観測記録), the newest image first, read as it is chosen.
        self.records_of: dict[str, list] = {}
        self.read_task = None
        #: Why nothing is read for the list now (the map too wide, no words to search), and the last reading's failure: said in the empty list.
        self.held = self.failure = ""
        self._read_again = False
        self._tasks: list = []
        self._form: Optional[BuildingForm] = None
        #: What the last change was seen on (the form starts with it).
        self.last_source = ""
        self.last_image = ""
        #: A building to choose once listed (見通し's 「建物ドックで開く」, the map's 「ここの建物」).
        self._want: str = ""
        self._build_head()
        self._build_table()
        self._build_actions()
        self._build_details(ports)
        self._build_map(context)

    def _build_head(self) -> None:
        """What is said, and the words and the states listed."""
        self.note = plain_label(QLabel())
        self.note.setWordWrap(True)
        self.body.addWidget(self.note)
        top = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText(self.tr("建物名・ID・用途・状態で絞り込み（Enter で台帳を検索）"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.render())
        self.search.returnPressed.connect(lambda: self.find())
        self.state_filter = QComboBox()
        self.state_filter.addItem(self.tr("すべての状態"), "")
        for st in bl.STATES:
            self.state_filter.addItem(st, st)
        self.state_filter.currentIndexChanged.connect(lambda _i: self.render())
        self.in_view = QCheckBox(self.tr("地図の範囲"))
        self.in_view.setChecked(True)
        self.in_view.setToolTip(self.tr("地図の範囲の建物を表示（地図を動かすと再取得）。オフにすると検索した建物を表示"))
        self.in_view.toggled.connect(self._in_view_toggled)
        self.reload_button = QPushButton(self.tr("最新を取得"))
        self.reload_button.clicked.connect(lambda: self.reload())
        top.addWidget(self.search, 1)
        top.addWidget(self.state_filter)
        top.addWidget(self.in_view)
        top.addWidget(self.reload_button)
        self.body.addLayout(top)

    def _build_table(self) -> None:
        """The list."""
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels([self.tr(c) for c in COLUMNS])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._chosen_changed)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self.edit())
        self.body.addWidget(self.table, 1)
        self.empty = EmptyNote(self.table)
        self.table_columns = column_menus("buildings", self.table, self)

    def _build_actions(self) -> None:
        """What is done with the building chosen."""
        self.buttons: dict[str, QPushButton] = {}
        flow = FlowLayout()
        for key, text, tip, slot in [
            ("new", self.tr("新規（外形を描く）"), self.tr("地図で外形を描いて建物を追加（クリックで角、ダブルクリックか右クリックで閉じる。ドラッグなら四角。Esc で取消）"),
             self.create),
            ("edit", self.tr("編集…"), self.tr("建物名・用途・状態・高さ・階数・メモを編集（編集した項目は取り込みで上書きされない）"), self.edit),
            ("redraw", self.tr("外形を描き直す"), self.tr("地図で外形を描き直す（前の外形は変更の記録に残る）"), self.redraw),
            ("revert", self.tr("出典の値に戻す…"), self.tr("手動で編集した項目を、編集前の出典（取り込み）の値に戻す。次の取り込みで上書きされる"),
             self.offer_revert),
            ("delete", self.tr("削除"), self.tr("建物を台帳から削除（名前と外形は変更の記録に残る）"), self.delete),
            ("zoom", self.tr("地図へ"), self.tr("建物の外形へ地図を移動"), self.zoom),
            ("pick", self.tr("地図で選択"), self.tr("地図をクリックしてその建物を選択（Esc か再度押すと終了）"), None),
        ]:
            b = QPushButton(text)
            b.setToolTip(tip)
            if slot is not None:
                b.clicked.connect(lambda _on=False, slot=slot: slot())
            self.buttons[key] = b
        self.buttons["pick"].setCheckable(True)
        self.buttons["pick"].toggled.connect(self._pick_mode)
        # つながり (段階 2): the other features with this building.
        for key, text, tip, slot in [
            ("event", self.tr("イベントに追加"), self.tr("選択した建物をイベントに追加（イベントのタブ「建物」から表示可能）"), self.offer_event),
            ("reference", self.tr("参考情報に紐付け…"), self.tr("参考情報を選択してこの建物に紐付け（新規登録も可能）"), self.link_reference),
            ("references", self.tr("参考情報を表示"), self.tr("この建物に紐付けた参考情報を「参考情報」ドックに表示"), self.show_references),
            ("areas", self.tr("地域にまとめて紐付け…"), self.tr("地域を 1 つ選択し、その中と周辺の建物をまとめて地域に紐付け"),
             self.link_area_buildings),
            ("request", self.tr("撮像依頼…"), self.tr("建物の外形を範囲にして撮像依頼のフォームを開く"), self.request_here),
            ("images", self.tr("この建物の画像"), self.tr("建物の外形で画像カタログを検索（期間は指定なし）"), self.search_images),
            ("sar", self.tr("この建物の周辺を SAR シミュレーション"),
             self.tr("建物周辺の 400 m 四方を範囲にして「SAR シミュレーション」を開く"), self.sar_sim_here),
        ]:
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _on=False, slot=slot: slot())
            self.buttons[key] = b
        # On the row (tsudo 2026-12-01, 同時に出る UI を減らす): 新規・編集・地図へ; the rest in 「その他 ▾」 and the list's right-click.
        self.more = MoreMenu(self, [self.buttons[k] if k else None for k in
                                    ("redraw", "revert", "delete", None, "pick", None, "event", "reference", "references", "areas", "request",
                                     "images", "sar")])
        for key in ("new", "edit", "zoom"):
            flow.addWidget(self.buttons[key])
        flow.addWidget(self.more.button)
        self.more.add_to(self.table, [self.buttons["edit"], self.buttons["zoom"]])
        holder = QWidget()
        holder.setLayout(flow)
        self.body.addWidget(holder)
        self.detail = plain_label(QLabel())
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.body.addWidget(self.detail)

    def _build_details(self, ports: Ports) -> None:
        """Its 組織, 地域, 変化, 開口部… and 立体."""
        # 組織 (組織台帳, 2026-11-30): who uses or runs the building (使用・管理), saved at once.
        self.org_box = QGroupBox(self.tr("組織"))
        ob = QVBoxLayout(self.org_box)
        ob.setContentsMargins(6, 2, 6, 2)
        self.org_field = OrgField(ports.organizations, add_tip=self.tr("この建物を組織に紐付け（使用・管理など）"))
        ob.addWidget(self.org_field)
        self.org_box.hide()
        self.body.addWidget(self.org_box)
        # 地域 (2026-12-03): the named areas (地名・共有の関心地域) it is linked to; ＋・編集・外す for those who edit, saved at once.
        self.area_box = QGroupBox(self.tr("地域"))
        ab = QVBoxLayout(self.area_box)
        ab.setContentsMargins(6, 2, 6, 2)
        self.area_field = AreaLinkField(self)
        ab.addWidget(self.area_field)
        self.area_box.hide()
        self.body.addWidget(self.area_box)
        self.lower_tabs = QTabWidget()
        self.history = QTableWidget(0, len(HISTORY_COLUMNS))
        self.history.setHorizontalHeaderLabels([self.tr(c) for c in HISTORY_COLUMNS])
        self.history.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.history.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.history.verticalHeader().hide()
        self.history.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.history.horizontalHeader().setStretchLastSection(True)
        self.history.setMinimumHeight(110)
        self.history_tab = self.lower_tabs.addTab(self.history, self.tr("変更の記録"))
        self.states = QTableWidget(0, len(STATE_COLUMNS))
        self.states.setHorizontalHeaderLabels([self.tr(c) for c in STATE_COLUMNS])
        self.states.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.states.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.states.verticalHeader().hide()
        self.states.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.states.horizontalHeader().setStretchLastSection(True)
        self.states.setToolTip(self.tr("状態の推移（古い順）。時期は状態を変更したときの確認日（ない場合は変更した日）"))
        self.states_tab = self.lower_tabs.addTab(self.states, self.tr("状態の推移"))
        self.records = QTableWidget(0, len(RECORD_COLUMNS))
        self.records.setHorizontalHeaderLabels([self.tr(c) for c in RECORD_COLUMNS])
        self.records.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.records.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.records.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.records.verticalHeader().hide()
        self.records.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.records.horizontalHeader().setStretchLastSection(True)
        self.records.setToolTip(self.tr("この建物の観測記録（ダブルクリックで「観測記録」に開く）"))
        self.records.cellDoubleClicked.connect(lambda r, _c: self.open_record(r))
        self.records_tab = self.lower_tabs.addTab(self.records, self.tr("観測記録"))
        # 立体: the 3D as 見通し makes it (見るだけ), and 「立体の編集…」 for those who edit.
        shape = QWidget()
        shape_layout = QVBoxLayout(shape)
        shape_layout.setContentsMargins(0, 0, 0, 0)
        self.shape_view = BuildingView(editable=False)
        self.shape_view.setMinimumHeight(180)
        shape.setMinimumHeight(240)
        self.shape_view.setToolTip(self.tr("ドラッグで回転・ホイールで拡大・縮小（表示のみ。編集は「立体の編集…」）"))
        shape_layout.addWidget(self.shape_view, 1)
        shape_row = QHBoxLayout()
        self.shape_facts = plain_label(QLabel())
        self.shape_facts.setWordWrap(True)
        self.shape_facts.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        shape_row.addWidget(self.shape_facts, 1)
        self.shape_button = QPushButton(self.tr("立体の編集…"))
        self.shape_button.setToolTip(self.tr("屋根の形・棟と軒の高さ・棟の向き・扉や窓を、別の画面で図のドラッグか数値の入力で編集"))
        self.shape_button.clicked.connect(lambda: self.open_shape())
        shape_row.addWidget(self.shape_button, 0, Qt.AlignmentFlag.AlignTop)
        self.map3d_button = QPushButton(self.tr("3D マップで表示"))
        self.map3d_button.setToolTip(self.tr("地図の範囲の建物を、QGIS の 3D マップビューで画像の上に立体で表示（表示のみ。3D の表の形、"
                                             "なければ台帳の外形と高さ）"))
        self.map3d_button.clicked.connect(lambda: self.show_3d_map())
        shape_row.addWidget(self.map3d_button, 0, Qt.AlignmentFlag.AlignTop)
        shape_layout.addLayout(shape_row)
        self.shape_tab = self.lower_tabs.addTab(shape, self.tr("立体"))
        self.body.addWidget(self.lower_tabs)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        self.body.addWidget(self.status)

    def _build_map(self, context) -> None:
        """The outlines on the map, and the tool that draws one."""
        # The outlines listed, by state, and the one chosen (while the dock is shown).
        self.bands = {state: self._band(color, 1, QColor(color).lighter(150), 940) for state, color in STATE_COLORS.items()}
        self.bands[bl.DEMOLISHED].setLineStyle(Qt.PenStyle.DashLine)
        self.chosen_band = self._band(CHOSEN_COLOR, 3, QColor(249, 115, 22, 40), 945)
        self.draw_tool: Optional[DrawTool] = None
        #: What the outline drawn is for: a new building (None) or one drawn again.
        self._drawing_for: Optional[bl.LedgerBuilding] = None
        self.pick_tool = QgsMapToolEmitPoint(self.canvas)
        self.pick_tool.canvasClicked.connect(self._picked)
        self.canvas.mapToolSet.connect(self._tool_changed)
        self._move_timer = QTimer(self)
        self._move_timer.setSingleShot(True)
        self._move_timer.setInterval(MOVE_WAIT_MS)
        self._move_timer.timeout.connect(self._view_moved)
        self.canvas.destinationCrsChanged.connect(self.draw)
        self.canvas.extentsChanged.connect(self._extent_changed)
        self.visibilityChanged.connect(self._visibility)
        self._book_connected = None
        context.configChanged.connect(self._config_changed)
        self._config_changed()

    def _band(self, color: str, width: int, fill: QColor, z: float) -> QgsRubberBand:
        band = QgsRubberBand(self.canvas, QgsWkbTypes.GeometryType.PolygonGeometry)
        band.setStrokeColor(QColor(color))
        f = QColor(fill)
        f.setAlpha(min(f.alpha(), 50))
        band.setFillColor(f)
        band.setWidth(width)
        band.setZValue(z)
        return band

    # ---- state ---------------------------------------------------------------------------------

    @property
    def settings(self) -> Optional[bl.BuildingSettings]:
        return self.context.config.buildings

    def _config_changed(self) -> None:
        self.buildings, self.shown, self.listed_for = [], [], ("", None)
        self.held = self.failure = ""
        self.changes, self.openings, self.links, self.three_d = {}, {}, {}, {}
        self.event_names, self.infos, self.records_of = {}, {}, {}
        self._shape_for = ""
        s = self.settings
        self.note.setText("" if s else self.tr("建物台帳は使用不可（管理者に連絡: buildings）［E703］"))
        self.note.setVisible(s is None)
        self._show_tabs()
        self.render()
        if s is not None and self.isVisible():
            self.reload()

    def _show_tabs(self) -> None:
        """The tabs under the details: 「変更の記録」 with the change table, 「観測記録」 with 観測記録, 「立体」 with the 3D."""
        s = self.settings
        history = s is not None and s.changes is not None
        records = s is not None and self._observations_port() is not None
        self.lower_tabs.setTabVisible(self.history_tab, history)
        self.lower_tabs.setTabVisible(self.states_tab, history)
        self.lower_tabs.setTabVisible(self.records_tab, records)
        self.lower_tabs.setTabVisible(self.shape_tab, s is not None)
        self.lower_tabs.setVisible(s is not None)

    def _observations_port(self):
        return self.observations() if self.observations else None

    def roles_changed(self) -> None:
        self._show_tabs()
        self._update_buttons()

    def _visibility(self, on: bool) -> None:
        book = self.area_book()
        if on and book is not None:
            book.want()
            changed = getattr(book, "changed", None)
            if changed is not None and self._book_connected is not book:
                changed.connect(self._areas_changed)
                self._book_connected = book
        if on and self.settings is not None and not self.listed_for[0]:
            self.reload()
        if not on:
            self.buttons["pick"].setChecked(False)
            self._stop_drawing()
        self.draw()

    def _areas_changed(self) -> None:
        if sip.isdeleted(self):
            return
        ids = {c.id for c in self.categories()}
        gone, self._category_ids = self._category_ids - ids, ids
        if any(b.category in gone for b in self.buildings):
            self.reload()  # an id changed in 「地域・建物のカテゴリー」: the buildings have the new one now
        self.render()

    def _extent_changed(self) -> None:
        if self.isVisible() and self.in_view.isChecked() and self.settings is not None:
            self._move_timer.start()

    def _view_moved(self) -> None:
        if self.isVisible() and self.in_view.isChecked() and self.listed_for != ("view", self._view_box()):
            self.reload()

    def _in_view_toggled(self, on: bool) -> None:
        if on:
            self.reload()
        elif self.search.text().strip():
            self.find()
        else:
            self._hold(("search", ""), self.tr("建物名か ID を入力して Enter（台帳を検索）"))

    def say(self, text: str) -> None:
        self.status.setText(text)

    def _guiding(self) -> bool:
        """Whether the status line says how to go on on the map (an outline drawn, a building picked): a reading says nothing over it."""
        return self.draw_tool is not None or self.buttons["pick"].isChecked()

    def area_book(self):
        return self.org_areas() if self.org_areas else None

    def categories(self) -> list:
        book = self.area_book()
        return list(getattr(book, "categories", None) or []) if book is not None else []

    def category_rows(self) -> list:
        """The categories (用途) in tree order with their depth, the inactive left out."""
        return [(d, c) for d, c in category_tree(self.categories()) if c.active]

    def category_name(self, category_id: str) -> str:
        if not category_id:
            return ""
        return category_names(self.categories()).get(category_id.casefold(), category_id)

    def area_name(self, area_id: str) -> str:
        book = self.area_book()
        a = book.find_id(area_id) if book is not None and area_id else None
        return a.name if a is not None else area_id

    def chosen(self) -> Optional[bl.LedgerBuilding]:
        rows = self.table.selectionModel().selectedRows()
        r = rows[0].row() if rows else -1
        return self.shown[r] if 0 <= r < len(self.shown) else None

    def choose(self, building_id: str) -> bool:
        for i, b in enumerate(self.shown):
            if b.id == building_id:
                self.table.selectRow(i)
                self.table.scrollToItem(self.table.item(i, 0))
                return True
        return False

    # ---- reading -------------------------------------------------------------------------------

    def _view_box(self) -> Optional[tuple]:
        box = view_box(self.canvas)
        if box.isEmpty():
            return None
        return round(box.xMinimum(), 7), round(box.yMinimum(), 7), round(box.xMaximum(), 7), round(box.yMaximum(), 7)

    def _start(self, description: str, work, done, failed=None, hidden: bool = False) -> None:
        def fail(message: str) -> None:
            self._update_buttons()
            self.say(self.tr("{what}に失敗: {m}").format(what=description, m=message))

        def finish(result) -> None:
            done(result)
            self._update_buttons()

        if not hidden:
            self.say(self.tr("{what}中…").format(what=description))
        task = run_task(description, work, finish, failed or fail, hidden=hidden)
        self._tasks.append(task)
        task.taskCompleted.connect(lambda: self._tasks.remove(task) if task in self._tasks else None)
        task.taskTerminated.connect(lambda: self._tasks.remove(task) if task in self._tasks else None)

    def reload(self, then: Optional[Callable[[], None]] = None) -> None:
        """The buildings in the map's view (「地図の範囲」) or found by the words, read again in a task."""
        s = self.settings
        if s is None:
            return
        if not self.in_view.isChecked():
            self.find(then)
            return
        box = self._view_box()
        if box is None:
            if not self.buildings:
                self._hold(("", None), self.tr("地図に表示中のものなし（画像かレイヤーを開くと、範囲の建物を表示）"))
            return
        lat = (box[1] + box[3]) / 2
        width = (box[2] - box[0]) * _m_per_degree(lat)
        if width > s.view_width:
            self._hold(("view", box), self.tr("地図を拡大すると建物を表示（幅 {w:g} km まで。現在は {n:,.0f} km）。名前か ID で検索する場合は「地図の範囲」を外す")
                       .format(w=s.view_width / 1000, n=width / 1000))
            return
        self._read(self.tr("建物の取得"), ("view", box), lambda client: bl.load_in_box(client, s, box), then)

    def find(self, then: Optional[Callable[[], None]] = None) -> None:
        """「地図の範囲」 off: the ledger searched for the words (name, id)."""
        s = self.settings
        text = self.search.text().strip()
        if s is None:
            return
        if self.in_view.isChecked():
            # In view: the words filter the list (Enter searches the ledger: 「地図の範囲」 comes off).
            if not text:
                return
            self.in_view.blockSignals(True)
            self.in_view.setChecked(False)
            self.in_view.blockSignals(False)
        if not text:
            hint = self.tr("建物名か ID を入力して Enter（台帳を検索）")
            if self.buildings:
                self.say(hint)
            else:
                self._hold(("search", ""), hint)
            return
        self._read(self.tr("建物の検索"), ("search", text), lambda client: bl.search_buildings(client, s, text), then)

    def _hold(self, key: tuple, why: str) -> None:
        """Nothing to read for the list now: emptied, and why in it (EmptyNote)."""
        self.buildings, self.listed_for, self.held, self.failure = [], key, why, ""
        self.render()
        if not self._guiding():
            self.say("")

    def _why_empty(self) -> str:
        """Why the list has no building, for the list itself (a narrow dock hides the line at the foot)."""
        (by, key), state = self.listed_for, self.state_filter.currentData()
        if self.held:
            return self.held
        reading = self.read_task is not None
        none = (self.tr("「{t}」に該当する建物なし（台帳の建物名・ID を検索）").format(t=key) if by == "search" else
                self.tr("地図の範囲に建物なし（名前か ID で検索する場合は「地図の範囲」を外す）"))
        return why_empty(self.tr("建物"), missing="" if self.settings is not None else self.tr("建物台帳は使用不可（管理者に連絡）"),
                         read=bool(by) and not reading and not self.failure, loading=reading, failure=self.failure, total=len(self.buildings),
                         narrowed=(quoted(self.search.text()) if by == "view" else "", self.tr("状態「{s}」").format(s=state) if state else ""), none=none)

    def _read(self, description: str, key: tuple, work, then=None) -> None:
        self.held = ""
        if self.read_task is not None:
            self._read_again = True
            return
        self._read_again, self.failure = False, ""
        s = self.settings
        client = self.context.esri()
        chosen = self._want or (self.chosen().id if self.chosen() else "")

        def done(found) -> None:
            self.read_task = None
            if self._read_again:
                self.reload(then)
                return
            if s is not self.settings:
                return
            if self.held:  # meanwhile the map got too wide, or the words were taken out: not what the list is for now
                return
            self.buildings, self.listed_for = list(found), key
            self.render()
            if chosen:
                self.choose(chosen)
                if self._want == chosen and self.chosen() is not None:
                    self._want = ""
            extra = self.tr("（{n} 棟まで）").format(n=len(found)) if len(found) >= (bl.MOST if key[0] == "view" else bl.MOST_FOUND) else ""
            if not self._guiding():
                self.say(self.tr("{n} 棟{extra}").format(n=len(found), extra=extra))
            if then:
                then()

        def failed(message: str) -> None:
            self.read_task = None
            if self._read_again:
                self.reload(then)
                return
            self.failure = message
            self.say(self.tr("{what}に失敗: {m}").format(what=description, m=message))
            self.empty.say(self._why_empty())
            self._update_buttons()

        self.read_task = True
        self.empty.say(self._why_empty())
        self._start(description, lambda _t: work(client), done, failed, hidden=key[0] == "view")

    def _read_details(self, b: bl.LedgerBuilding) -> None:
        """The chosen building's changes, openings and named areas (in a task), shown under the list."""
        s = self.settings
        if s is None or b.id in self.changes:
            return
        client = self.context.esri()
        self.changes[b.id] = []
        events = self.context.config.events
        self._read_infos(b)
        self._read_records(b)

        def work(_task):
            problems = []
            changes, openings, links, names, three_d = [], [], [], [], []
            try:
                changes = bl.load_changes(client, s, b.id)
            except Exception as error:  # noqa: BLE001 (an Esri error or a table not there: said, the rest still shown)
                problems.append(self.tr("変更の記録: {e}").format(e=error))
            try:
                openings = bl.load_openings_of(client, s, b.id)
            except Exception as error:  # noqa: BLE001
                problems.append(self.tr("開口部: {e}").format(e=error))
            if s.area_links is not None:
                try:
                    links = ba.load_links(client, s, [b.id]).get(b.id, [])
                except Exception as error:  # noqa: BLE001
                    problems.append(self.tr("地域: {e}").format(e=error))
            if s.three_d is not None:
                try:
                    three_d = b3.load_3d(client, s, b.id, b.centre)
                except Exception as error:  # noqa: BLE001
                    problems.append(self.tr("3D: {e}").format(e=error))
            if events is not None:
                try:
                    names = self._events_of(client, events, b.id)
                except Exception as error:  # noqa: BLE001
                    problems.append(self.tr("イベント: {e}").format(e=error))
            return changes, openings, links, names, three_d, problems

        def done(result) -> None:
            if s is not self.settings:
                return
            changes, openings, links, names, three_d, problems = result
            self.changes[b.id], self.openings[b.id], self.links[b.id] = changes, openings, links
            self.three_d[b.id] = three_d
            self.event_names[b.id] = names
            if self.chosen() is not None and self.chosen().id == b.id:
                self._show_detail()
                if problems:
                    self.say("・".join(problems))
                self._update_buttons()

        def failed(message: str) -> None:
            self.changes.pop(b.id, None)
            self.say(self.tr("建物の記録の取得に失敗: {m}").format(m=message))

        self._start(self.tr("建物の記録の取得"), work, done, failed, hidden=True)

    @staticmethod
    def _events_of(client, events: ev.EventSettings, building_id: str) -> list[str]:
        """The names of the events a building is in (the open ones first)."""
        links = ev.load_links(client, events, item_type="building", item_ids=[building_id])
        if not links:
            return []
        found = ev.load_events(client, events, ids=[x.event_id for x in links])
        return [e.name + ("" if e.open else "（終了）") for e in sorted(found, key=lambda e: not e.open)]

    def _read_records(self, b: bl.LedgerBuilding) -> None:
        """The records of 観測記録 at the building (its port, from the store chosen there), in the tab 「観測記録」."""
        port = self._observations_port()
        s = self.settings
        if port is None:
            return

        def done(found: list) -> None:
            if sip.isdeleted(self) or s is not self.settings:
                return
            self.records_of[b.id] = list(found)
            if self.chosen() is not None and self.chosen().id == b.id:
                self._show_detail()

        def failed(message: str) -> None:
            if sip.isdeleted(self):
                return
            book = port.book
            if book is not None and not book.keeps_building():
                # A store without BUILDING_ID: no tab (as without 観測記録), said once in its tip.
                self.lower_tabs.setTabVisible(self.records_tab, False)
                self.lower_tabs.setVisible(self.lower_tabs.isTabVisible(self.history_tab))
                self.lower_tabs.setToolTip(message)
                return
            self.say(self.tr("観測記録: {m}").format(m=message))

        port.records_of_building(b.id, done, failed)

    def open_record(self, row: int) -> None:
        """A record of the tab 「観測記録」 opened in 「観測記録」 (its image opened first when not open)."""
        b = self.chosen()
        found = self.records_of.get(b.id, []) if b is not None else []
        port = self._observations_port()
        if not 0 <= row < len(found) or port is None:
            return
        o = found[row]

        def show() -> None:
            book = port.book
            record = book.record(o.id) if book is not None else None
            if record is None:
                self.say(self.tr("観測記録が見つからない（削除済みか、保存先が変更済み）"))
                return
            port.show()
            port.raise_()
            port.open_record(record)

        if port.with_records([o.id], show):
            show()

    def _references_port(self):
        return self.references() if self.references else None

    def _read_infos(self, b: bl.LedgerBuilding) -> None:
        """The reference infos linked to the building (参考情報's port, in its task), shown under it."""
        port = self._references_port()
        if port is None or not port.can_link():
            return
        s = self.settings

        def done(rows) -> None:
            if sip.isdeleted(self) or s is not self.settings:
                return
            self.infos[b.id] = list(rows)
            if self.chosen() is not None and self.chosen().id == b.id:
                self._show_detail()
                self._update_buttons()

        port.infos_for_items([(REFERENCE_BUILDING, b.id)], done, lambda _m: None)

    # ---- showing -------------------------------------------------------------------------------

    def zone_changed(self) -> None:
        """時刻の表示 changed (日本時間・UTC): the list drawn again in it (ui/docks.py)."""
        super().zone_changed()
        self.render()

    def render(self) -> None:
        chosen = self.chosen()
        words = self.search.text().strip() if self.listed_for[0] == "view" else ""
        state = self.state_filter.currentData() or ""
        names = category_names(self.categories())
        self.shown = [b for b in self.buildings if (not words or bl.matches(b, words, names)) and (not state or b.state == state)]
        self.table.blockSignals(True)
        with filling(self.table):
            self.table.setRowCount(len(self.shown))
            for i, b in enumerate(self.shown):
                values = (b.name or self.tr("（名前なし）"), self.category_name(b.category), b.state, b.height_text(),
                          "" if b.levels is None else str(b.levels), b.id)
                for j, v in enumerate(values):
                    item = QTableWidgetItem(v)
                    if j == 0 and b.manual:
                        item.setToolTip(plain_tip(self.tr("手動で編集した項目: {f}").format(f=self._manual_text(b))))
                    if b.demolished:
                        item.setForeground(QColor("#6b7280"))
                    self.table.setItem(i, j, item)
        self.empty.say(self._why_empty())
        self.table.blockSignals(False)
        if chosen is not None:
            self.choose(chosen.id)
        self._chosen_changed()

    def _manual_text(self, b: bl.LedgerBuilding) -> str:
        fields = self.settings.ledger.fields if self.settings is not None else bl.DEFAULT_BUILDING_FIELDS
        out = []
        for name in b.manual:
            if name == bl.SHAPE:
                out.append(self.tr("外形"))
                continue
            role = next((r for r, n in fields.items() if n.upper() == name), "")
            out.append(self.tr(bl.LABELS.get(role, name)))
        return "・".join(out)

    def _chosen_changed(self) -> None:
        b = self.chosen()
        if b is not None:
            self._read_details(b)
        self._show_detail()
        if b is not None:
            self.org_field.set_item(ORG_BUILDING, b.id, b.label)
        self.org_box.setVisible(b is not None and self.org_field.usable())
        self.area_box.setVisible(b is not None and self.area_field.usable())
        self._update_buttons()
        self.draw()
        # 「立体の編集」 open: it follows the building chosen (asking first about changes not saved).
        w = self.shape_window
        if b is not None and w is not None and not sip.isdeleted(w) and w.isVisible() and (w.building is None or w.building.id != b.id) \
                and w.loading != b.id and self.allows(bl.EDIT):
            w.open_building(b)

    def detail_lines(self, b: bl.LedgerBuilding) -> list[str]:
        """What is shown under the list for a building."""
        lines = [f"{b.label}（{b.id}）"]
        use = self.category_name(b.category)
        if use:
            lines.append(self.tr("用途: {u}").format(u=use))
        if b.state:
            day = _local_day(b.state_date)
            lines.append(self.tr("状態: {s}").format(s=b.state) + (self.tr("（{d} 確認）").format(d=day) if day else ""))
        fields = self.settings.ledger.fields if self.settings is not None else bl.DEFAULT_BUILDING_FIELDS
        steps = bl.state_timeline(b, self.changes.get(b.id, []), fields)
        if len(steps) > 1:
            lines.append(self.tr("状態の推移: {s}").format(s=" → ".join(st.state for st in steps)))
        height = b.height_text()
        if height:
            lines.append(self.tr("高さ: {h}").format(h=height) + (self.tr("（{s}）").format(s=b.height_source) if b.height_source else ""))
        if b.levels is not None:
            lines.append(self.tr("階数: {n}").format(n=b.levels))
        if b.base is not None:
            lines.append(self.tr("地面の標高: {m} m").format(m=bl.number_text(b.base)))
        outline = bl.outline_text(b.rings)
        if outline:
            lines.append(self.tr("外形: {o}").format(o=outline))
        if b.manual:
            lines.append(self.tr("手動で編集した項目: {f}（取り込みで上書きしない）").format(f=self._manual_text(b)))
        if b.source:
            lines.append(self.tr("出典: {s}").format(s=b.source) + (f"（{_local_day(b.source_date)}）" if b.source_date else ""))
        openings = self.openings.get(b.id)
        if openings:
            lines.append(self.tr("開口部: {o}").format(o="、".join(f"{o.name or o.kind}（{o.state}）" if o.state else (o.name or o.kind)
                                                             for o in openings)))
        names = self.event_names.get(b.id)
        if names:
            lines.append(self.tr("イベント: {e}").format(e="、".join(names)))
        infos = self.infos.get(b.id)
        if infos:
            titles = [info.title for _link, info in infos]
            lines.append(self.tr("参考情報: {n} 件（{t}）").format(n=len(titles), t="、".join(titles[:3]) + ("…" if len(titles) > 3 else "")))
        if b.note:
            lines.append(self.tr("メモ: {n}").format(n=b.note))
        if b.updated_by or b.created_by:
            lines.append(self.tr("更新: {w} {t}").format(w=b.updated_by or b.created_by, t=_local_time(b.updated_at or b.created_at)))
        return lines

    def _show_detail(self) -> None:
        b = self.chosen()
        self.detail.setText("" if b is None else "\n".join(self.detail_lines(b)))
        self.area_field.set_building(b, self.links.get(b.id) if b is not None else None)
        records = self.records_of.get(b.id, []) if b is not None else []
        with filling(self.records):
            self.records.setRowCount(len(records))
            # 「消失」 the first time a thing was not there after a sighting, 「不在」 otherwise (not come yet, still away; 2026-12-18).
            early = away_ids(records)
            for i, o in enumerate(records):
                values = (_local_time(o.image_time), o.object_name or o.object_id, o.kind, o.activity if o.present else self.tr(absent_word(o.id in early)),
                          o.image_name or o.image_id)
                for j, v in enumerate(values):
                    item = QTableWidgetItem(v)
                    if j in (1, 2, 4) and v:
                        item.setToolTip(plain_tip(v))
                    self.records.setItem(i, j, item)
        self.lower_tabs.setTabText(self.records_tab, self.tr("観測記録（{n}）").format(n=len(records)) if records else self.tr("観測記録"))
        self._show_shape(b)
        changes = self.changes.get(b.id, []) if b is not None else []
        fields = self.settings.ledger.fields if self.settings is not None else bl.DEFAULT_BUILDING_FIELDS
        steps = bl.state_timeline(b, changes, fields) if b is not None else []
        with filling(self.states):
            self.states.setRowCount(len(steps))
            for i, st in enumerate(steps):
                values = (_local_day(st.since) or self.tr("（不明）"), st.state + (self.tr("（現在）") if st.now else ""),
                          st.source + (f"（{st.image}）" if st.image else ""), st.by)
                for j, v in enumerate(values):
                    item = QTableWidgetItem(v)
                    if j == 2 and v:
                        item.setToolTip(plain_tip(v))
                    self.states.setItem(i, j, item)
        with filling(self.history):
            self.history.setRowCount(len(changes))
            for i, c in enumerate(changes):
                values = (_local_time(c.at), self.tr(c.what(fields)), c.old, c.new, c.source + (f"（{c.image}）" if c.image else ""), c.by)
                for j, v in enumerate(values):
                    item = QTableWidgetItem(v)
                    if j in (2, 3, 4) and v:
                        item.setToolTip(plain_tip(v))
                    self.history.setItem(i, j, item)

    def _show_shape(self, b: Optional[bl.LedgerBuilding]) -> None:
        """The tab 「立体」: the building's 3D as 見通し makes it, and where it came from."""
        if b is None:
            self._shape_for = ""
            self.shape_view.set_faces([], [], empty_text=self.tr("建物を選択すると立体を表示"))
            self.shape_facts.setText("")
            return
        rows = self.three_d.get(b.id)
        model = b3.model_of(b, self.openings.get(b.id) or [], rows or [])
        faces, lod = b3.shown_faces(b, rows or [], model, self.openings.get(b.id) or [])
        fit = self._shape_for != b.id
        self._shape_for = b.id
        if model is None:
            empty = self.tr("外形なし（「外形を描き直す」で描く）")
        elif not faces:
            empty = self.tr("高さがないため立体なし（「立体の編集…」で高さを入力）")
        else:
            empty = ""
        self.shape_view.set_faces(faces, model.outer if model is not None else [], fit=fit, empty_text=empty)
        lines = [self.tr("形状の出典: {s}").format(s=self.tr(b3.shape_source(b, rows or []))) + (self.tr("・LOD {n}").format(n=lod) if faces else "")]
        roof = bs.shape_key(b.roof_shape)
        if roof:
            way = self.tr("（棟の向き {d}°）").format(d=bl.number_text(b.roof_direction)) if roof in bs.DIRECTED and b.roof_direction is not None \
                else ""
            lines.append(self.tr("屋根: {r}").format(r=self.tr(bs.ROOF_NAMES[roof])) + way)
        height = b.height_text()
        gap = b3.height_gap(b, rows or [])
        if gap is not None:
            lines.append(self.tr("高さ: 台帳 {a} m・3D {b} m（3D はそのまま表示）").format(a=bl.number_text(gap[0]), b=bl.number_text(gap[1])))
        elif height:
            lines.append(self.tr("高さ: {h}").format(h=height))
        openings = self.openings.get(b.id)
        if openings:
            lines.append(self.tr("開口部: {n} 件").format(n=len(openings)))
        if rows is None and self.settings is not None and self.settings.three_d is not None:
            lines.append(self.tr("3D の表を読み込み中…"))
        self.shape_facts.setText("　".join(lines))

    def shadow_height(self) -> Optional[tuple]:
        """「影から高さ」's last height and the image it was on (its port), None without one."""
        port = self.shadow() if self.shadow else None
        return port.last_height() if port is not None else None

    def open_shape(self) -> Optional[Building3DWindow]:
        """「立体の編集…」: the window for the chosen building (made the first time)."""
        b = self.chosen()
        if b is None or self.settings is None or self.denied(bl.EDIT):
            return None
        if self.shape_window is None or sip.isdeleted(self.shape_window):
            self.shape_window = Building3DWindow(self, self)
        self.shape_window.open_building(b)
        return self.shape_window

    def show_3d_map(self) -> None:
        """
        「3D マップで表示」: the buildings of the map's view as QGIS 3D faces
        (core/building_scene.py, read in a task), in QGIS's 3D map view.
        """
        s = self.settings
        if s is None or self.scene_task is not None:
            return
        if not scene_io.three_d_ready():
            self.say(self.tr("この QGIS には 3D マップビューなし"))
            return
        box = self._view_box()
        if box is None:
            return
        lat = (box[1] + box[3]) / 2
        width = (box[2] - box[0]) * _m_per_degree(lat)
        if width > s.view_width:
            self.say(self.tr("地図を拡大すると 3D マップで表示可能（幅 {w:g} km まで。現在は {n:,.0f} km）")
                     .format(w=s.view_width / 1000, n=width / 1000))
            return
        client = self.context.esri()

        def work(task):
            return bscene.load_scene(client, s, box, cancelled=task.isCanceled if task is not None else None)

        def done(scene: bscene.Scene) -> None:
            self.scene_task = None
            if sip.isdeleted(self) or s is not self.settings:
                return
            if not scene.pieces:
                self.say("・".join([self.tr("地図の範囲に立体で表示可能な建物なし"), *scene.problems]))
                return
            moved = scene_io.make_projected(self.canvas, QgsProject.instance(), (box[0] + box[2]) / 2, lat)
            layer = scene_io.show_pieces(scene.pieces)
            problem = scene_io.open_view(self.iface.mainWindow() if self.iface is not None else None, scene_io.box_of(layer))
            said = [self.tr("3D マップ: {t}").format(t=scene.text()), moved, problem, *scene.problems]
            self.say("。".join(x for x in said if x))

        def failed(message: str) -> None:
            self.scene_task = None
            self._update_buttons()
            self.say(self.tr("3D マップの建物の読み込みに失敗: {m}").format(m=message))

        self.scene_task = True
        self._start(self.tr("3D マップの建物の読み込み"), work, done, failed)

    # ---- 地域 (建物と地域の紐付け) ------------------------------------------------------------------

    def links_read(self, building_id: str, rows: list) -> None:
        """A building's rows of TBL_BUILDING_AREA_LINK as read again (after the box 「地域」 saved): shown when it is chosen."""
        self.links[building_id] = list(rows)
        b = self.chosen()
        if b is not None and b.id == building_id:
            self.area_field.set_building(b, self.links[building_id])

    def link_area_buildings(self, area=None) -> Optional[BulkAreaLinkDialog]:
        """「地域にまとめて紐付け…」: one area's buildings (in it and around it), linked to it when 「紐付け」 is pressed."""
        s, book = self.settings, self.area_book()
        if s is None or s.area_links is None or book is None or book.settings is None or self.denied(bl.EDIT):
            return None
        d = self.bulk_dialog
        if d is not None and not sip.isdeleted(d) and d.isVisible():
            if area is not None:
                d.set_area(area)
            d.raise_()
            return d
        if area is None:
            # The chosen building's 所属 first (the area most likely meant), else none chosen yet.
            b = self.chosen()
            first = next((x for x in self.links.get(b.id, []) if x.kind == ba.IN), None) if b is not None else None
            area = book.find_id(first.area) if first is not None else None
        d = BulkAreaLinkDialog(book, lambda: self.settings, self.context.esri, self.canvas, area, self)
        d.accepted.connect(lambda: self._save_bulk(d))
        self.bulk_dialog = d
        d.show()
        return d

    def _save_bulk(self, dialog: BulkAreaLinkDialog) -> None:
        s = self.settings
        edits, ids = dialog.edits(), dialog.building_ids()
        if s is None or not edits:
            return
        area = dialog.area.name if dialog.area is not None else ""

        def done(result) -> None:
            self.bulk_task = None
            saved, rows = result
            if sip.isdeleted(self):
                return
            for bid in ids:
                self.links[bid] = rows.get(bid, [])
            b = self.chosen()
            if b is not None and b.id in self.links:
                self.area_field.set_building(b, self.links[b.id])
            self.say(self.tr("「{a}」に {n} 棟: {t}").format(a=area, n=len(ids), t=self.tr(saved_text(saved))))
            self._update_buttons()

        def failed(message: str) -> None:
            self.bulk_task = None
            if sip.isdeleted(self):
                return
            self.say(self.tr("紐付けの保存に失敗: {m}").format(m=message))
            self._update_buttons()

        self.bulk_task = save_in_task(self.context.esri(), s, edits, ids, done, failed)
        self.say(self.tr("紐付けを保存中…"))
        self._update_buttons()

    def shape_saved(self, saved: b3.ShapeSaved) -> None:
        """「立体の編集」 saved: the building listed again with its values, its records read again."""
        b = saved.building
        self._put(b)
        for cache in (self.changes, self.openings, self.three_d):
            cache.pop(b.id, None)
        self.choose(b.id)
        self._chosen_changed()
        self.say(saved.text())

    def _update_buttons(self) -> None:
        s = self.settings
        ready = s is not None
        edits = ready and self.allows(bl.EDIT)
        b = self.chosen()
        self.buttons["new"].setVisible(edits)
        self.buttons["edit"].setVisible(edits)
        self.buttons["redraw"].setVisible(edits)
        self.buttons["revert"].setVisible(edits)
        self.buttons["delete"].setVisible(edits)
        self.buttons["new"].setEnabled(ready)
        for key in ("edit", "redraw", "delete"):
            self.buttons[key].setEnabled(b is not None)
        self.buttons["revert"].setEnabled(b is not None and bool(b.manual))
        self.buttons["zoom"].setEnabled(b is not None and bool(b.rings))
        self.buttons["pick"].setEnabled(ready)
        self.reload_button.setEnabled(ready)
        has_outline = b is not None and bool(bl.clean_rings(b.rings))
        events = self.events_port() if self.events_port else None
        self.buttons["event"].setVisible(ready and events is not None and self.context.config.events is not None)
        self.buttons["event"].setEnabled(b is not None)
        references = self._references_port()
        linkable = ready and references is not None and references.can_link()
        self.buttons["reference"].setVisible(linkable)
        self.buttons["reference"].setEnabled(b is not None)
        self.buttons["references"].setVisible(linkable)
        self.buttons["references"].setEnabled(b is not None and bool(self.infos.get(b.id)))
        book = self.area_book()
        self.buttons["areas"].setVisible(edits and s.area_links is not None and book is not None and book.settings is not None)
        self.buttons["areas"].setEnabled(self.bulk_task is None)
        self.area_field.update_buttons()
        self.buttons["request"].setVisible(ready and (self.requests() if self.requests else None) is not None and self.allows("requests.edit"))
        self.buttons["request"].setEnabled(has_outline)
        self.buttons["images"].setVisible(ready and (self.catalog() if self.catalog else None) is not None)
        self.buttons["images"].setEnabled(has_outline)
        self.buttons["sar"].setVisible(self._sar_sim_with is not None)
        self.buttons["sar"].setEnabled(b is not None and bool(b.centre))
        self.shape_button.setVisible(edits)
        self.shape_button.setEnabled(has_outline)
        self.map3d_button.setEnabled(ready and self.scene_task is None)

    def draw(self) -> None:
        """The outlines listed, by state, and the one chosen (while the dock is shown)."""
        bands = [*self.bands.values(), self.chosen_band]
        for band in bands:
            if not sip.isdeleted(band):
                band.reset(QgsWkbTypes.GeometryType.PolygonGeometry)
        if not self.isVisible() or sip.isdeleted(self.chosen_band):
            return
        for b in self.shown:
            if b.rings:
                self.bands.get(b.state, self.bands[bl.UNKNOWN]).addGeometry(rings_geometry(b.rings), WGS84, False)
        for band in self.bands.values():
            band.updatePosition()
            band.update()
        chosen = self.chosen()
        if chosen is not None and chosen.rings:
            self.chosen_band.addGeometry(rings_geometry(chosen.rings), WGS84)

    # ---- choosing on the map -------------------------------------------------------------------

    def _pick_mode(self, on: bool) -> None:
        if on:
            self._stop_drawing()
            map_tools.take(self.canvas, self.pick_tool)
            self.say(self.tr("地図で建物をクリック（Esc かボタンで終了）"))
        else:
            map_tools.give_back(self.canvas, self.pick_tool)

    def _tool_changed(self, new_tool, _old=None) -> None:
        if new_tool is not self.pick_tool and self.buttons["pick"].isChecked():
            self.buttons["pick"].blockSignals(True)
            self.buttons["pick"].setChecked(False)
            self.buttons["pick"].blockSignals(False)
        if self.draw_tool is not None and new_tool is not self.draw_tool:
            self._stop_drawing(give_back=False)

    def _picked(self, point, _button=None) -> None:
        p = clicked_place(self.canvas, point)
        if p is None:
            self.say(no_click_text(self.canvas))
            return
        self.building_at(p.x(), p.y())

    def building_at(self, lon: float, lat: float) -> None:
        """The building holding a point chosen (the smallest; the map's 「ここの建物」, 「地図で選択」)."""
        self.show()
        self.raise_()
        s = self.settings
        if s is None:
            return
        here = bl.holding(self.shown, lon, lat)
        if here is not None:
            self.choose(here.id)
            return
        client = self.context.esri()

        def done(found: list) -> None:
            if not found:
                self.say(self.tr("ここに建物なし（台帳）"))
                return
            self.show_building(found[0].id, found[0])

        self._start(self.tr("ここの建物の取得"), lambda _t: bl.buildings_at(client, s, lon, lat), done)

    def show_building(self, building_id: str, known: Optional[bl.LedgerBuilding] = None) -> None:
        """A building shown and chosen (見通し's 「建物ドックで開く」): listed with those in view when it is there, else on its own."""
        self.show()
        self.raise_()
        if self.choose(building_id):
            return
        s = self.settings
        if s is None:
            return

        def listed(b: Optional[bl.LedgerBuilding]) -> None:
            if b is None:
                self.say(self.tr("台帳に {i} なし").format(i=building_id))
                return
            if b.rings and self.in_view.isChecked():
                # The map to it: the buildings around it read, it chosen.
                self._want = b.id
                if not any(x.id == b.id for x in self.buildings):
                    self.buildings = [*self.buildings, b]
                self._zoom_to(b)
                self.render()
                self.choose(b.id)
                return
            self.in_view.blockSignals(True)
            self.in_view.setChecked(False)
            self.in_view.blockSignals(False)
            self.buildings, self.listed_for, self.held = [b], ("search", b.id), ""
            self.render()
            self.choose(b.id)

        if known is not None:
            listed(known)
            return
        client = self.context.esri()
        self._start(self.tr("建物の取得"), lambda _t: next(iter(bl.load_by_ids(client, s, [building_id])), None), listed)

    def show_change(self, change_id: str, building_id: str = "") -> None:
        """The building of a change shown and chosen (通報's row of a building's state change: its CHANGE_ID)."""
        if building_id:
            self.show_building(building_id)
            return
        s = self.settings
        self.show()
        self.raise_()
        if s is None or s.changes is None:
            self.say(self.tr("建物の変更記録の設定なし（管理者に連絡: buildings.changes）"))
            return
        client = self.context.esri()

        def found(c: Optional[bl.BuildingChange]) -> None:
            if c is None:
                self.say(self.tr("建物の変更記録に {i} なし").format(i=change_id))
                return
            self.show_building(c.building)

        self._start(self.tr("建物の取得"), lambda _t: bl.load_change(client, s, change_id), found)

    def zoom(self) -> None:
        b = self.chosen()
        if b is not None:
            self._zoom_to(b)

    def _zoom_to(self, b: bl.LedgerBuilding) -> None:
        pts = [p for r in bl.clean_rings(b.rings) for p in r]
        if not pts:
            return
        w, s, e, n = min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)
        pad = max(e - w, n - s, 0.0005)
        if fit_map(self.canvas, QgsRectangle(w - pad, s - pad, e + pad, n + pad)):
            self.canvas.refresh()

    # ---- つながり (段階 2) ----------------------------------------------------------------------

    def _what(self, b: bl.LedgerBuilding) -> str:
        return b.name or b.id

    def offer_event(self):
        """「イベントに追加」: the open events' menu (イベント's port) for the chosen building."""
        b = self.chosen()
        port = self.events_port() if self.events_port else None
        if b is None or port is None:
            return None

        def items() -> list:
            # Read again once added (the detail's 「イベント」).
            self.changes.pop(b.id, None)
            QTimer.singleShot(1500, lambda: None if sip.isdeleted(self) else self._read_details(b))
            return self.event_items(b)

        return port.offer(self.buttons["event"], items)

    def event_items(self, building: Optional[bl.LedgerBuilding] = None) -> list:
        """The chosen building (or `building`) as an item of an event, [] for none."""
        b = building or self.chosen()
        s = self.settings
        return [ev.LinkItem("building", b.id, self._what(b), source=s.ledger.url if s is not None else "")] if b is not None else []

    def links_changed(self, building_ids: Sequence[str]) -> None:
        """These buildings linked from イベント or 参考情報: the chosen one's detail read again."""
        for i in building_ids:
            self.changes.pop(i, None)
        b = self.chosen()
        if b is not None and b.id in building_ids:
            self._read_details(b)

    def link_reference(self):
        """「参考情報に紐付け…」: infos chosen (or a new one) linked to the chosen building."""
        b = self.chosen()
        port = self._references_port()
        if b is None or port is None:
            return None
        return port.offer_link([LinkTarget(REFERENCE_BUILDING, b.id, self._what(b))], self, lambda: self._read_infos(b))

    def show_references(self) -> None:
        b = self.chosen()
        port = self._references_port()
        if b is not None and port is not None:
            port.show_for_items([(REFERENCE_BUILDING, b.id)], self.tr("建物「{b}」の参考情報").format(b=self._what(b)))

    def request_here(self):
        """「この建物で依頼…」: 撮像依頼's form with a new request over the chosen building's outline."""
        b = self.chosen()
        port = self.requests() if self.requests else None
        if b is None or port is None or not bl.clean_rings(b.rings):
            return None
        return port.request_from_outline(b.name or self.tr("建物 {i}").format(i=b.id), [list(r) for r in bl.clean_rings(b.rings)],
                                         self.tr("建物 {i}").format(i=b.id))

    def offer_sar_sim(self, simulate) -> None:
        """「この建物の周辺を SAR シミュレーション」 shown: `simulate(lon, lat, name)` (SAR シミュレーション's dock)."""
        self._sar_sim_with = simulate
        self._update_buttons()

    def sar_sim_here(self) -> None:
        b = self.chosen()
        if b is None or not b.centre or self._sar_sim_with is None:
            return
        self._sar_sim_with(float(b.centre[0]), float(b.centre[1]), b.name or b.id)

    def search_images(self) -> None:
        """「この建物の画像」: the image catalog searched over the chosen building's outline (any time)."""
        b = self.chosen()
        port = self.catalog() if self.catalog else None
        rings = bl.clean_rings(b.rings) if b is not None else []
        if port is None or not rings:
            return
        port.search_area_period("", "", [[list(p[:2]) for p in ring] for ring in rings])

    # ---- drawing an outline --------------------------------------------------------------------

    def _start_drawing(self, for_building: Optional[bl.LedgerBuilding]) -> None:
        self.buttons["pick"].setChecked(False)
        self._stop_drawing()
        self._drawing_for = for_building
        self.draw_tool = DrawTool(self.canvas, self._drawn)
        map_tools.take(self.canvas, self.draw_tool)
        self.say(self.tr("地図で外形を描く: クリックで角、ダブルクリックか右クリックで閉じる。ドラッグなら四角（Esc で描き直し）"))

    def _stop_drawing(self, give_back: bool = True) -> None:
        tool, self.draw_tool = self.draw_tool, None
        if tool is None:
            return
        if give_back:
            map_tools.give_back(self.canvas, tool)
        map_tools.forget(self.canvas, tool)
        try:
            tool.remove()
        except RuntimeError:
            pass
        delete_later(tool)

    def _drawn(self, corners: list) -> None:
        """An outline drawn: the form of a new building with it, or of the building drawn again."""
        target = self._drawing_for
        # Closed after this click is handled (the tool's own release is still on its way).
        QTimer.singleShot(0, self._stop_drawing)
        rings = [[(float(x), float(y)) for x, y in corners]]
        if target is None:
            b = bl.LedgerBuilding(id=bl.new_building_id(), state=bl.IN_USE, state_date=int(time.time() * 1000), source=HAND_SOURCE,
                                  source_date=int(time.time() * 1000), rings=rings)
            self._open_form(b, None)
        else:
            self._open_form(replace(target, rings=rings), target)

    # ---- the form ------------------------------------------------------------------------------

    def _open_form(self, building: bl.LedgerBuilding, before: Optional[bl.LedgerBuilding]) -> Optional[BuildingForm]:
        if self.settings is None or self.denied(bl.EDIT):
            return None
        if self._form is not None and not sip.isdeleted(self._form):
            self._form.close()
        form = BuildingForm(self, building, before, self)

        def saver(value: bl.LedgerBuilding, source: str, image: str, done, failed) -> None:
            self.last_source, self.last_image = source, image
            self.save(value, before, source, image, lambda _saved: done(), failed)

        form.saver = saver
        form.finished.connect(lambda _r: (delete_later(form), setattr(self, "_form", None) if self._form is form else None))
        self._form = form
        form.show()
        return form

    def create(self) -> None:
        """「新規（外形を描く）」: the outline drawn on the map, then the form."""
        if self.settings is None or self.denied(bl.EDIT):
            return
        self.show()
        self._start_drawing(None)

    def edit(self) -> Optional[BuildingForm]:
        b = self.chosen()
        if b is None or self.denied(bl.EDIT):
            return None
        return self._open_form(b, b)

    def redraw(self) -> None:
        b = self.chosen()
        if b is None or self.denied(bl.EDIT):
            return
        self._start_drawing(b)

    def save(self, building: bl.LedgerBuilding, before: Optional[bl.LedgerBuilding], source: str = "", image: str = "",
             then: Optional[Callable[[bl.Saved], None]] = None, failed: Optional[Callable[[str], None]] = None) -> None:
        """Saves a building (in a task) and its changes; listed and chosen once saved."""
        s = self.settings
        client = self.context.esri()

        def done(saved: bl.Saved) -> None:
            if s is not self.settings:
                return
            self._put(saved.building)
            self.changes.pop(saved.building.id, None)
            self.choose(saved.building.id)
            self._chosen_changed()
            n = len(saved.changes)
            text = self.tr("「{b}」を保存（変更の記録 {n} 件）").format(b=saved.building.label, n=n)
            if saved.problem:
                text += self.tr("。{p}").format(p=saved.problem)
            self.say(text)
            if then:
                then(saved)

        def fail(message: str) -> None:
            self._update_buttons()
            self.say(self.tr("建物の保存に失敗: {m}").format(m=message))
            if failed is not None:
                failed(message)

        self._start(self.tr("建物の保存"), lambda _t: bl.save_building(client, s, building, before, source, image), done, fail)

    def _put(self, b: Optional[bl.LedgerBuilding], gone: str = "") -> None:
        if gone:
            self.buildings = [x for x in self.buildings if x.id != gone]
        elif b is not None:
            if any(x.id == b.id for x in self.buildings):
                self.buildings = [b if x.id == b.id else x for x in self.buildings]
            else:
                self.buildings = [*self.buildings, b]
        self.render()

    # ---- putting back, deleting ----------------------------------------------------------------

    def offer_revert(self, anchor=None) -> Optional[QMenu]:
        """「出典の値に戻す…」: a menu of the attributes edited by hand."""
        b = self.chosen()
        if b is None or not b.manual or self.denied(bl.EDIT):
            return None
        menu = QMenu(self)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        fields = self.settings.ledger.fields
        for name in b.manual:
            if name == bl.SHAPE:
                label = self.tr("外形")
            else:
                role = next((r for r, n in fields.items() if n.upper() == name), "")
                label = self.tr(bl.LABELS.get(role, name))
            menu.addAction(label, lambda name=name: self.revert(name))
        button = anchor or self.buttons["revert"]
        menu.popup(button.mapToGlobal(button.rect().bottomLeft()))
        self._menu = menu
        return menu

    def revert(self, attribute: str, confirm: bool = True) -> None:
        """An attribute (or SHAPE) back to its source's value, no longer marked as edited by hand."""
        b = self.chosen()
        s = self.settings
        if b is None or s is None or self.denied(bl.EDIT):
            return
        changes = self.changes.get(b.id)
        found = bl.source_value(changes or [], attribute)
        what = self.tr("外形") if attribute == bl.SHAPE else self._manual_text(replace(b, manual=(attribute,)))
        if found is not None:
            text = self.tr("「{b}」の{w}を出典の値（{v}）に戻す。次の取り込みで上書きされる").format(
                b=b.label, w=what, v=found.old or self.tr("空"))
        else:
            text = self.tr("「{b}」の{w}は編集前の値の記録なし。手動編集の印のみ解除（次の取り込みで上書きされる）").format(b=b.label, w=what)
        if confirm and not ask_no(self, TITLE, text, yes=self.tr("戻す")):
            return
        client = self.context.esri()

        def done(saved: bl.Saved) -> None:
            self._put(saved.building)
            self.changes.pop(saved.building.id, None)
            self.choose(saved.building.id)
            self._chosen_changed()
            self.say(self.tr("「{b}」の{w}を出典の値に復元").format(b=saved.building.label, w=what)
                     + (self.tr("。{p}").format(p=saved.problem) if saved.problem else ""))

        self._start(self.tr("出典の値に戻す"), lambda _t: bl.revert_value(client, s, b, attribute, changes), done)

    def delete(self, confirm: bool = True) -> None:
        b = self.chosen()
        s = self.settings
        if b is None or s is None or self.denied(bl.EDIT):
            return
        if confirm and not ask_no(self, TITLE, self.tr("「{b}」を台帳から削除（名前と外形は変更の記録に残る。3D・開口部・地名の紐付けはそのまま）")
                                  .format(b=b.label), yes=self.tr("削除")):
            return
        client = self.context.esri()

        def done(saved: bl.Saved) -> None:
            self._put(None, gone=b.id)
            self.changes.pop(b.id, None)
            self.say(self.tr("「{b}」を削除").format(b=b.label) + (self.tr("。{p}").format(p=saved.problem) if saved.problem else ""))

        self._start(self.tr("建物の削除"), lambda _t: bl.delete_building(client, s, b, self.last_source), done)

    # ---- closing -------------------------------------------------------------------------------

    def keyPressEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        if event.key() == Qt.Key.Key_Escape and self.buttons["pick"].isChecked():
            self.buttons["pick"].setChecked(False)
            return
        super().keyPressEvent(event)

    def close_down(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        self._move_timer.stop()
        if self._form is not None and not sip.isdeleted(self._form):
            self._form.close()
        if self.shape_window is not None and not sip.isdeleted(self.shape_window):
            self.shape_window.close_down()
        self._stop_drawing()
        map_tools.give_back(self.canvas, self.pick_tool)
        map_tools.forget(self.canvas, self.pick_tool)
        for band in [*self.bands.values(), self.chosen_band]:
            try:
                scene = band.scene()
                if scene is not None:
                    scene.removeItem(band)
            except RuntimeError:
                pass
        for signal, slot in ((self.canvas.destinationCrsChanged, self.draw), (self.canvas.extentsChanged, self._extent_changed),
                             (self.canvas.mapToolSet, self._tool_changed)):
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass

