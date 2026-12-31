"""
「イベント」: an earthquake, a flood, an accident … and what was done for it
— its images, observation records and imaging requests — kept together
(core/events.py; the events and their links are in Esri, the settings file's
`events`).

The dock lists the events (対応中 first; 終了 ones on demand) with how many
items each holds. 「新規…」「編集…」 ask the name, kind, status, period, area and
note; 「終了」 closes an event (its end set to now when it had none) and
「再開」 opens it again. Below, the chosen event's items by type: open them
(an image as a raster layer, a record in 「観測記録」, a request in 「撮像依頼」),
take them out of the event, set their note. 「地図に表示」 adds the event's
area, its images' footprints and its records' points as layers;
「画像を検索」 searches the image catalog over the event's area and period;
「書き出し…」 writes its items as CSV and 「概要をコピー」 copies a few lines.

Items come in from the other docks (「イベントに追加」 in 画像カタログ,
観測記録, 撮像依頼 and 建物): a menu of the open events, the one chosen here first.
And from here (「紐付け…」 under the items, tsudo 2026-12-28): a menu of what those
docks have chosen of the tab's type. An item can be in several events.

The tab 「参考情報」 (the settings file's `referenceInfo.links`) lists the
infos linked to the event (ui/reference_dock.py, through its port):
「紐付け…」 links more, 「参考情報で表示」 lists them in 「参考情報」,
「外す」 takes a link away.
"""
from __future__ import annotations

from typing import Callable, Optional, Sequence

from qgis.core import QgsFeature, QgsGeometry, QgsPointXY, QgsProject, QgsRectangle, QgsVectorLayer
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QPoint, Qt
from qgis.PyQt.QtGui import QBrush, QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMenu, QPlainTextEdit, QPushButton, QTableWidget,
    QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from ..qgis_io.closing import delete_later
from . import theme
from ..core import audit, classification, errors
from ..core.catalog.api import record_of
from ..core.esri import quote
from ..core.organizations import EVENT as ORG_EVENT
from ..core.events import (
    CLOSED, LISTED, OPEN, STATUSES, TYPE_LABELS, TYPES, Event, EventLink, LinkItem, add_links, counts, delete_event,
    export_csv, is_url, level_of, load_events, load_links, matches, new_event, remove_links, save_event, set_link_note, set_status, summary_text,
)
from ..qgis_io import image_group
from ..qgis_io.catalog_io import Cancelled, PathError, add_or_choose, footprint, layer_area, open_joined, open_record, tell_opened
from ..qgis_io.image_joins_io import head_of, keeper_of, units_of
from ..qgis_io.geometry import fit_map, to_wgs84, view_box
from ..qgis_io.pinned_layers import top_index
from ..qgis_io.plan_layer import make_field
from ..qgis_io.open_ahead import Ask
from ..qgis_io.overviews_io import queue as overview_queue
from .time_edit import ZoneTimeEdit
from ..core import time_display
from ..qgis_io.tasks import run_task
from .docks import SENDING_ROW, PluginDock, ask_no, menu_text, name_cancel, plain_tip
from .empty_note import EmptyNote, quoted, why_empty
from .ports import Ports
from .fit import fit_text
from .link_menu import LinkChoice, link_menu, pop_up
from .list_views import column_menus
from .flow_layout import FlowLayout
from .more_menu import MoreMenu
from .opening_ahead import Openings
from .org_widgets import OrgField
from .table_fill import filling

TITLE = "イベント"


def _local(ms: Optional[int]) -> str:
    """A time on the screens, in the person's zone (日本時間・UTC, core/time_display.py)."""
    return "" if ms is None else time_display.text(ms)


def _time_edit(ms: Optional[int]) -> ZoneTimeEdit:
    """A time box in the person's zone (now when None)."""
    e = ZoneTimeEdit(ms)
    e.setCalendarPopup(True)
    return e


def _box_ring(box: QgsRectangle) -> list:
    x0, y0, x1, y1 = box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum()
    return [[x0, y0], [x0, y1], [x1, y1], [x1, y0], [x0, y0]]


def _same_url(a: str, b: str) -> bool:
    return a.split("?", 1)[0].rstrip("/").lower() == b.split("?", 1)[0].rstrip("/").lower()


class EventForm(QDialog):
    """「新規」「編集」: the name, kind, status, period, area and note of an event."""

    def __init__(self, dock: "EventsDock", event: Optional[Event], kinds: Sequence[str], parent=None):
        super().__init__(parent)
        fit_text(self)
        self.dock = dock
        self.event = event
        self.rings = [list(r) for r in event.rings] if event and event.rings else None
        self.setWindowTitle(self.tr("イベントの編集") if event else self.tr("新しいイベント"))
        form = QFormLayout(self)
        self.name = QLineEdit(event.name if event else "")
        self.name.setPlaceholderText(self.tr("例: 2026年11月 〇〇沖地震"))
        form.addRow(self.tr("名前"), self.name)
        self.kind = QComboBox()
        self.kind.setEditable(True)
        for k in kinds:
            self.kind.addItem(k)
        self.kind.setCurrentText(event.kind if event else "")
        form.addRow(self.tr("種別"), self.kind)
        self.status = QComboBox()
        self.status.addItems(list(STATUSES))
        self.status.setCurrentText(event.status if event else OPEN)
        form.addRow(self.tr("状態"), self.status)
        self.has_start = QCheckBox(self.tr("開始日時"))
        self.has_start.setChecked(event is None or event.start is not None)
        self.start = _time_edit(event.start if event else None)
        self.start.setEnabled(self.has_start.isChecked())
        self.has_start.toggled.connect(self.start.setEnabled)
        self.has_end = QCheckBox(self.tr("終了日時"))
        self.end = _time_edit(event.end if event else None)
        self.has_end.setChecked(bool(event and event.end is not None))
        self.end.setEnabled(self.has_end.isChecked())
        self.has_end.toggled.connect(self.end.setEnabled)
        period = QHBoxLayout()
        period.addWidget(self.has_start)
        period.addWidget(self.start, 1)
        period.addWidget(QLabel("〜"))
        period.addWidget(self.has_end)
        period.addWidget(self.end, 1)
        form.addRow(self.tr("期間"), period)
        area = QHBoxLayout()
        self.area_text = QLabel()
        area.addWidget(self.area_text, 1)
        for text, tip, slot in [
            (self.tr("地図の表示範囲"), self.tr("現在の地図の表示範囲を範囲に設定"), lambda: self.use_extent()),
            (self.tr("選択地物"), self.tr("アクティブなレイヤーの選択地物（ポリゴンはそのまま、他は外接矩形）を範囲に設定"), self.use_selection),
            (self.tr("消去"), self.tr("範囲なし"), lambda: self.set_rings(None)),
        ]:
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            area.addWidget(b)
        form.addRow(self.tr("範囲"), area)
        self.note = QPlainTextEdit(event.note if event else "")
        self.note.setPlaceholderText(self.tr("経緯、対応方針、引き継ぎ事項など"))
        self.note.setMinimumHeight(80)
        form.addRow(self.tr("メモ"), self.note)
        self.problem = QLabel()
        theme.tint(self.problem, "color: #b91c1c")
        form.addRow(self.problem)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        name_cancel(buttons)
        self.button_box = buttons
        #: Saves the values: `saver(values, done, failed)`; the form closes on `done` (the dock's: at once, the save
        #: then goes behind and the form opens again when it does not go; a slow server, tsudo 2026-11-28).
        self.saver: Optional[Callable] = None
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        self.set_rings(self.rings)
        self.resize(560, 0)

    def set_rings(self, rings: Optional[list]) -> None:
        self.rings = rings or None
        if not self.rings:
            self.area_text.setText(self.tr("なし"))
            return
        g = footprint({"rings": self.rings})
        b = g.boundingBox() if g is not None else None
        self.area_text.setText(self.tr("あり（{x0:.3f}〜{x1:.3f}, {y0:.3f}〜{y1:.3f}）").format(
            x0=b.xMinimum(), x1=b.xMaximum(), y0=b.yMinimum(), y1=b.yMaximum()) if b else self.tr("あり"))

    def use_extent(self, quiet: bool = False) -> None:
        """The map's view as the area; none (and why, unless `quiet`) when the map shows nothing yet (QGIS just started)."""
        box = view_box(self.dock.iface.mapCanvas())
        if box.isNull():
            if not quiet:
                self.problem.setText(self.tr("地図に表示中のものなし（画像かレイヤーを開くと指定可能）"))
            return
        self.problem.setText("")
        self.set_rings([_box_ring(box)])

    def use_selection(self) -> None:
        layer = self.dock.iface.activeLayer()
        shape = layer_area(layer, True)
        if shape is None:
            self.problem.setText(self.tr("アクティブなレイヤーに選択地物なし"))
            return
        self.problem.setText("")
        if shape.get("rings"):
            self.set_rings(shape["rings"])
            return
        coords = [p for path in shape.get("paths", []) for p in path] + list(shape.get("points", []))
        xs, ys = [p[0] for p in coords], [p[1] for p in coords]
        pad = 0.005 if max(xs) - min(xs) < 1e-6 or max(ys) - min(ys) < 1e-6 else 0
        self.set_rings([_box_ring(QgsRectangle(min(xs) - pad, min(ys) - pad, max(xs) + pad, max(ys) + pad))])

    def values(self) -> dict:
        return {
            "name": self.name.text().strip(), "kind": self.kind.currentText().strip(), "status": self.status.currentText(),
            "start": self.start.ms() if self.has_start.isChecked() else None,
            "end": self.end.ms() if self.has_end.isChecked() else None,
            "note": self.note.toPlainText().strip(), "rings": self.rings,
        }

    def _accept(self) -> None:
        v = self.values()
        if not v["name"]:
            self.problem.setText(self.tr("名前を入力"))
            return
        if v["end"] is not None and v["start"] is not None and v["end"] < v["start"]:
            self.problem.setText(self.tr("終了日時が開始日時より前"))
            return
        if self.saver is None:
            self.accept()
            return
        self.problem.setText(self.tr("保存中…"))
        self.button_box.setEnabled(False)

        def failed(message: str) -> None:
            # Kept open with what was typed: a save that did not go through loses nothing.
            if sip.isdeleted(self):
                return
            self.button_box.setEnabled(True)
            self.problem.setText(self.tr("保存に失敗: {m}").format(m=message))

        # Closed meanwhile (Esc): the answer has no form to close.
        self.saver(v, lambda: None if sip.isdeleted(self) else self.accept(), failed)


class EventsDock(PluginDock):
    """「イベント」."""

    def __init__(self, iface, context, open_settings: Callable[[], None], ports: Ports, parent=None):
        super().__init__("SatObsEvents", "イベント", context, open_settings, parent)
        self.iface = iface
        self.canvas = iface.mapCanvas()
        #: The other features' ports (ui/ports.py): 画像カタログ, 観測記録 (whatever the roles) and 撮像依頼.
        self.catalog = ports.catalog
        self.observation_port = ports.observations
        self.requests = ports.requests
        #: 建物 (ui/buildings_dock.py): a building in an event shown there.
        self.buildings = ports.buildings
        #: 参考情報 (ui/reference_dock.py): the infos linked to the events (the tab 「参考情報」).
        self.references = ports.references
        #: The infos linked to each event read, [(link, info)] by event id.
        self.reference_rows: dict[str, list] = {}
        #: Every event and every link, as read last (None: not read yet).
        self.events: Optional[list[Event]] = None
        self.links: list[EventLink] = []
        self.shown: list[Event] = []
        self.task = None
        self._then: list[Callable[[], None]] = []
        self._failed: list[Callable[[str], None]] = []
        #: Why the last reading failed ("" once read), said in the empty list.
        self.failure = ""
        self._tasks: list = []
        #: The images over the network asked for, read before they are opened.
        self._openings = Openings(context, self.say, self._choose_images)
        #: Read again when the running reload ends (the event id to choose, or True).
        self._again = None
        #: Events saved and not answered yet (送信中: listed as typed, kept over a read), by id.
        self.sending: dict[str, Event] = {}
        #: The event form opened last (_form).
        self.form: Optional[EventForm] = None

        self.note = QLabel()
        self.note.setWordWrap(True)
        self.body.addWidget(self.note)
        top = QHBoxLayout()
        self.status_filter = QComboBox()
        self.status_filter.addItem(self.tr("対応中"), OPEN)
        self.status_filter.addItem(self.tr("終了"), CLOSED)
        self.status_filter.addItem(self.tr("すべて"), "")
        self.status_filter.currentIndexChanged.connect(lambda _i: self.render())
        self.search = QLineEdit()
        self.search.setPlaceholderText(self.tr("名前・種別・メモで絞り込み"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _t: self.render())
        self.reload_button = QPushButton(self.tr("最新を取得"))
        self.reload_button.clicked.connect(lambda: self.reload())
        top.addWidget(self.status_filter)
        top.addWidget(self.search, 1)
        top.addWidget(self.reload_button)
        self.body.addLayout(top)

        self.table = QTableWidget(0, 5 + len(TYPES))
        self.table.setHorizontalHeaderLabels([self.tr("名前"), self.tr("種別"), self.tr("状態"), self.tr("開始"), self.tr("終了"),
                                              *(TYPE_LABELS[t] for t in TYPES)])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._event_chosen)
        self.table.cellDoubleClicked.connect(lambda _r, _c: self.edit())
        self.body.addWidget(self.table, 1)
        self.empty = EmptyNote(self.table)
        # The columns shown, hidden and in order from the header's right-click menu, kept per user.
        self.table_columns = column_menus("events", self.table, self)

        self.buttons: dict[str, QPushButton] = {}
        flow = FlowLayout()
        for key, text, tip, slot in [
            ("new", self.tr("新規…"), self.tr("イベントを作成（現在の地図の表示範囲が範囲の初期値）"), self.create),
            ("edit", self.tr("編集…"), self.tr("名前・種別・状態・期間・範囲・メモを変更"), self.edit),
            ("close", self.tr("終了"), self.tr("終了に変更（終了日時が空なら現在）。終了したイベントは追加先に表示されない"), self.toggle_status),
            ("delete", self.tr("削除"), self.tr("イベントと紐付けを削除（画像・記録・依頼そのものは残る）"), self.delete),
            ("zoom", self.tr("範囲へ移動"), self.tr("イベントの範囲へ地図を移動"), self.zoom),
            ("map", self.tr("地図に表示"), self.tr("範囲・画像の範囲・観測記録の位置をレイヤーとして追加"), self.show_on_map),
            ("search", self.tr("画像を検索"), self.tr("イベントの範囲・期間で画像カタログを検索"), self.search_images),
            ("export", self.tr("書き出し…"), self.tr("項目の一覧を CSV で保存"), self.export),
            ("summary", self.tr("概要をコピー"), self.tr("名前・状態・期間・件数・メモをクリップボードへ"), self.copy_summary),
        ]:
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _on=False, slot=slot: slot())
            self.buttons[key] = b
        # On the row (tsudo 2026-12-01, 同時に出る UI を減らす): 新規・編集・範囲へ移動; the rest in 「その他 ▾」 and the list's right-click.
        self.more = MoreMenu(self, [self.buttons[k] if k else None for k in ("close", "delete", None, "map", "search", None, "export", "summary")])
        for key in ("new", "edit", "zoom"):
            flow.addWidget(self.buttons[key])
        flow.addWidget(self.more.button)
        self.more.add_to(self.table, [self.buttons["edit"], self.buttons["zoom"]])
        holder = QWidget()
        holder.setLayout(flow)
        self.body.addWidget(holder)

        self.event_note = QLabel()
        # Names and notes are other people's text: never read as HTML.
        self.event_note.setTextFormat(Qt.TextFormat.PlainText)
        self.event_note.setWordWrap(True)
        self.event_note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.body.addWidget(self.event_note)
        # 組織 (組織台帳, 2026-11-30): the organisations of the event (関与), saved at once.
        self.org_box = QGroupBox(self.tr("組織"))
        ob = QVBoxLayout(self.org_box)
        ob.setContentsMargins(6, 2, 6, 2)
        self.org_field = OrgField(ports.organizations, add_tip=self.tr("このイベントを組織に紐付け（関与など）"))
        ob.addWidget(self.org_field)
        self.org_box.hide()
        self.body.addWidget(self.org_box)
        self.tabs = QTabWidget()
        self.item_tables: dict[str, QTableWidget] = {}
        self.item_columns: dict = {}
        for t in TYPES:
            table = QTableWidget(0, 5)
            table.setHorizontalHeaderLabels([self.tr("名前"), self.tr("日時"), self.tr("メモ"), self.tr("追加者"), self.tr("追加日時")])
            table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
            table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            table.verticalHeader().hide()
            table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
            table.horizontalHeader().setStretchLastSection(True)
            table.cellDoubleClicked.connect(lambda _r, _c, t=t: self.open_items(t))
            table.itemSelectionChanged.connect(self._update_buttons)
            self.item_tables[t] = table
            self.item_columns[t] = column_menus(f"event-items-{t}", table, self)
            self.tabs.addTab(table, TYPE_LABELS[t])
        # 参考情報 (referenceInfo.links): its own tab after the items' (not an item of the event's link table).
        self.reference_table = QTableWidget(0, 5)
        self.reference_table.setHorizontalHeaderLabels([self.tr("出来事の日時"), self.tr("題名"), self.tr("出典"), self.tr("確度"),
                                                        self.tr("紐付け者")])
        self.reference_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.reference_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.reference_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.reference_table.verticalHeader().hide()
        self.reference_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.reference_table.horizontalHeader().setStretchLastSection(True)
        self.reference_table.itemSelectionChanged.connect(self._update_buttons)
        self.reference_table.cellDoubleClicked.connect(lambda _r, _c: self.show_references())
        self.reference_tab = self.tabs.addTab(self.reference_table, self.tr("参考情報"))
        self.body.addWidget(self.tabs, 1)
        items = QHBoxLayout()
        for key, text, tip, slot in [
            ("open", self.tr("開く"), self.tr("画像はレイヤーとして開く、記録は「観測記録」、依頼は「撮像依頼」、建物は「建物」で表示"),
             lambda: self.open_items(self.current_type())),
            ("catalog", self.tr("カタログで表示"), self.tr("このイベントの画像を画像カタログの一覧に表示"), self.show_in_catalog),
            ("item_note", self.tr("メモ…"), self.tr("選択した項目のメモ（このイベントでの扱い）"), self.edit_item_note),
            ("unlink", self.tr("イベントから除外"), self.tr("選択した項目をこのイベントから除外（項目そのものは残る）"), self.unlink),
        ]:
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _on=False, slot=slot: slot())
            self.buttons[key] = b
        for key, text, tip, slot in [
            ("ref_link", self.tr("紐付け…"), "", self.link_here),
            ("ref_show", self.tr("参考情報で表示"), self.tr("このイベントの参考情報を「参考情報」ドックに表示"), self.show_references),
            ("ref_unlink", self.tr("紐付けを解除"), self.tr("選択した参考情報とこのイベントの紐付けを解除（参考情報そのものは残る）"), self.unlink_references),
        ]:
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _on=False, slot=slot: slot())
            self.buttons[key] = b
        # Under the items: 開く・紐付け (参考情報: 紐付け・参考情報で表示); the rest in 「その他 ▾」 and the lists' right-click.
        self.item_more = MoreMenu(self, [self.buttons[k] for k in ("catalog", "item_note", "unlink", "ref_unlink")])
        for key in ("open", "ref_link", "ref_show"):
            items.addWidget(self.buttons[key])
        items.addWidget(self.item_more.button)
        for t in TYPES:
            self.item_more.add_to(self.item_tables[t], [self.buttons["open"], self.buttons["ref_link"]])
        self.item_more.add_to(self.reference_table, [self.buttons["ref_show"], self.buttons["ref_link"]])
        items.addStretch(1)
        self.body.addLayout(items)
        self.tabs.currentChanged.connect(lambda _i: self._update_buttons())
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        self.body.addWidget(self.status)

        self.visibilityChanged.connect(lambda on: self.reload() if on and self.events is None and self.settings else None)
        context.configChanged.connect(self._config_changed)
        self._config_changed()

    # ---- state ---------------------------------------------------------------------------------

    @property
    def settings(self):
        return self.context.config.events

    def _config_changed(self) -> None:
        self.events, self.links, self.failure = None, [], ""
        self.reference_rows = {}
        refs = self.context.config.reference_info
        self.tabs.setTabVisible(self.reference_tab, refs is not None and refs.links is not None)
        if self.task is None:
            self._then, self._failed = [], []
        s = self.settings
        self.note.setText("" if s else self.tr("イベントは使用不可（管理者に連絡: events）［E703］"))
        self.note.setVisible(s is None)
        self.render()
        if s is not None and self.isVisible():
            self.reload()

    def say(self, text: str) -> None:
        self.status.setText(text)

    def chosen(self) -> Optional[Event]:
        rows = self.table.selectionModel().selectedRows()
        r = rows[0].row() if rows else -1
        return self.shown[r] if 0 <= r < len(self.shown) else None

    def choose(self, event_id: str) -> None:
        for i, e in enumerate(self.shown):
            if e.id == event_id:
                self.table.selectRow(i)
                return

    def show_event(self, event_id: str) -> None:
        """An event chosen (組織's linked items), the dock in front: read first when it is not listed."""
        self.show()
        self.raise_()
        if any(e.id == event_id for e in self.shown):
            self.choose(event_id)
        else:
            self.reload(keep=event_id)

    def current_type(self) -> str:
        """The type of the items' tab in front ('' for 「参考情報」)."""
        i = self.tabs.currentIndex()
        return TYPES[i] if 0 <= i < len(TYPES) else ""

    def links_of(self, event: Optional[Event], type_: Optional[str] = None) -> list[EventLink]:
        if event is None:
            return []
        return [x for x in self.links if x.event_id == event.id and (type_ is None or x.type == type_)]

    def chosen_links(self, type_: Optional[str] = None) -> list[EventLink]:
        type_ = type_ or self.current_type()
        table = self.item_tables.get(type_)
        if table is None:
            return []
        shown = self.links_of(self.chosen(), type_)
        rows = sorted({i.row() for i in table.selectionModel().selectedRows()})
        return [shown[r] for r in rows if 0 <= r < len(shown)]

    def open_events(self) -> list[Event]:
        return [e for e in self.events or [] if e.open]

    # ---- tasks ---------------------------------------------------------------------------------

    def _start(self, description: str, work, done, failed=None) -> None:
        def fail(message: str) -> None:
            self._update_buttons()
            self.say(self.tr("{what}に失敗: {m}").format(what=description, m=message))

        def finish(result) -> None:
            done(result)
            self._update_buttons()

        self.say(self.tr("{what}中…").format(what=description))
        task = run_task(description, work, finish, failed or fail)
        self._tasks.append(task)
        task.taskCompleted.connect(lambda: self._tasks.remove(task) if task in self._tasks else None)
        task.taskTerminated.connect(lambda: self._tasks.remove(task) if task in self._tasks else None)

    def reload(self, then: Optional[Callable[[], None]] = None, keep: Optional[str] = None,
               failed: Optional[Callable[[str], None]] = None) -> None:
        """
        Reads the events and links again (in a task), then lists them (the
        event chosen stays chosen); `then` once read, `failed` with the reason when they cannot be.
        """
        s = self.settings
        if s is None:
            return
        if then is not None:
            self._then.append(then)
        if failed is not None:
            self._failed.append(failed)
        if self.task is not None:
            # Asked while one runs (after an add, or another settings file): read again once it ends.
            self._again = keep or self._again or True
            return
        self._again = None
        chosen = keep or (self.chosen().id if self.chosen() else None)
        client = self.context.esri()
        token = None
        link_token = None

        def work(_task):
            return load_events(client, s, token), load_links(client, s, None, link_token)

        def done(result) -> None:
            self.task = None
            if s is not self.settings or self._again:
                again = self._again
                self.reload(keep=again if isinstance(again, str) else chosen)
                return
            events, self.links = result
            self.failure = ""
            # Being saved from here: as typed until the layer answers.
            self.events = [self.sending.get(e.id, e) for e in events] + [e for i, e in self.sending.items() if i not in {x.id for x in events}]
            self.reference_rows = {}
            self.render()
            if chosen:
                self.choose(chosen)
            n = len(self.open_events())
            self.say(self.tr("対応中 {n} 件・全 {m} 件").format(n=n, m=len(self.events)))
            waiting, self._then, self._failed = self._then, [], []
            for f in waiting:
                f()

        def not_read(message: str) -> None:
            self.task = None
            if s is not self.settings or self._again:
                self.reload()
                return
            told, self._then, self._failed, self.failure = self._failed, [], [], message
            self.empty.say(self._why_empty())
            self.say(self.tr("イベントの取得に失敗: {m}").format(m=message))
            self._update_buttons()
            for f in told:
                f(message)

        self.task = True
        self.empty.say(self._why_empty())
        self._start(self.tr("イベントの取得"), work, done, not_read)

    # ---- showing -------------------------------------------------------------------------------

    def zone_changed(self) -> None:
        """時刻の表示 changed (日本時間・UTC): the list drawn again in it (ui/docks.py)."""
        super().zone_changed()
        self.render()

    def render(self) -> None:
        chosen = self.chosen()
        status, text = self.status_filter.currentData(), self.search.text()
        self.shown = [e for e in self.events or [] if matches(e, text, status or "")]
        c = counts(self.links)
        self.table.blockSignals(True)
        with filling(self.table):
            self.table.setRowCount(len(self.shown))
            for i, e in enumerate(self.shown):
                n = c.get(e.id, {})
                late = self.tr("（送信中）") if e.id in self.sending else ""
                for j, v in enumerate([e.name + late, e.kind, e.status, _local(e.start), _local(e.end), *(str(n.get(t, 0)) for t in TYPES)]):
                    item = QTableWidgetItem(v)
                    if late:
                        item.setBackground(QBrush(QColor(SENDING_ROW)))
                        item.setToolTip(self.tr("送信中（サーバーの応答待ち。操作はそのまま継続可能）"))
                    if j >= 5:
                        item.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))
                    self.table.setItem(i, j, item)
        self.empty.say(self._why_empty())
        self.table.blockSignals(False)
        if chosen is not None:
            self.choose(chosen.id)
        self._event_chosen()

    def _why_empty(self) -> str:
        status = self.tr("状態「{s}」").format(s=self.status_filter.currentText()) if self.status_filter.currentData() else ""
        return why_empty(self.tr("イベント"), missing="" if self.settings is not None else self.tr("イベントは使用不可（管理者に連絡）"),
                         read=self.events is not None, loading=self.task is not None, failure=self.failure, total=len(self.events or []),
                         narrowed=(status, quoted(self.search.text())), none=self.tr("イベントの登録なし（「新規…」で作成）"))

    def _event_chosen(self) -> None:
        e = self.chosen()
        if e is None:
            self.event_note.setText("")
        else:
            lines = [f"{e.name}{('（' + e.kind + '）') if e.kind else ''}　{e.status}"]
            if e.note:
                lines.append(e.note)
            self.event_note.setText("\n".join(lines))
        if e is not None:
            self.org_field.set_item(ORG_EVENT, e.id, e.name)
        self.org_box.setVisible(e is not None and self.org_field.usable())
        for t in TYPES:
            links = self.links_of(e, t)
            table = self.item_tables[t]
            table.blockSignals(True)
            with filling(table):
                table.setRowCount(len(links))
                for i, x in enumerate(links):
                    for j, v in enumerate([x.label or x.item_id, _local(x.time), x.note, x.linked_by, _local(x.linked_at)]):
                        item = QTableWidgetItem(v)
                        item.setToolTip(plain_tip(f"{x.item_id}\n{x.source}" if j == 0 else v))
                        table.setItem(i, j, item)
            table.blockSignals(False)
            self.tabs.setTabText(TYPES.index(t), f"{TYPE_LABELS[t]}（{len(links)}）" if e else TYPE_LABELS[t])
        self._render_references()
        if e is not None and e.id not in self.reference_rows:
            self.read_references(e)
        self._update_buttons()

    def _update_buttons(self) -> None:
        ready = self.settings is not None and self.events is not None and self.task is None
        e = self.chosen()
        for key in ("edit", "close", "delete", "export", "summary"):
            # One being saved (送信中): changed once the layer has it (a second add of a new one is not sent meanwhile).
            self.buttons[key].setEnabled(ready and e is not None and (key in ("export", "summary") or e.id not in self.sending))
        self.buttons["new"].setEnabled(ready)
        self.buttons["close"].setText(self.tr("再開") if e is not None and not e.open else self.tr("終了"))
        has_area = e is not None and bool(e.rings)
        self.buttons["zoom"].setEnabled(has_area)
        self.buttons["map"].setEnabled(e is not None)
        self.buttons["search"].setEnabled(e is not None)
        chosen = bool(self.chosen_links()) if e is not None else False
        on_references = self.tabs.currentIndex() == self.reference_tab
        for key in ("open", "item_note", "unlink"):
            self.buttons[key].setEnabled(ready and chosen if key != "open" else chosen)
            self.buttons[key].setVisible(not on_references)
        port = self.references() if self.references else None
        for key in ("ref_show", "ref_unlink"):
            self.buttons[key].setVisible(on_references)
        link = self.buttons["ref_link"]
        if on_references:
            link.setEnabled(e is not None and port is not None and port.can_link())
            link.setToolTip(self.tr("参考情報を選択してこのイベントに紐付け（新規登録も可能）"))
        else:
            # As 「イベントに追加」 of the other docks: into an event 対応中, there already.
            link.setEnabled(ready and e is not None and e.open and e.id not in self.sending)
            link.setToolTip(self.tr("他の画面で選択した{what}をこのイベントに追加").format(what=TYPE_LABELS[self.current_type()]) if e is None or e.open
                            else self.tr("終了したイベントには追加不可（「再開」で対応中に戻すと可能）"))
        self.buttons["ref_show"].setEnabled(e is not None and bool(self.reference_rows.get(e.id)))
        self.buttons["ref_unlink"].setEnabled(e is not None and bool(self.chosen_references()))
        self.buttons["catalog"].setVisible(self.current_type() == "image")
        self.buttons["catalog"].setEnabled(bool(self.links_of(e, "image")))
        self.reload_button.setEnabled(self.settings is not None and self.task is None)

    # ---- events --------------------------------------------------------------------------------

    def _kinds(self) -> list[str]:
        used = [e.kind for e in self.events or []]
        return self.settings.kind_choices(used) if self.settings else list(dict.fromkeys(k for k in used if k))

    def create(self) -> Optional[EventForm]:
        if self.settings is None:
            return None
        event_id = new_event("").id
        form = self._form(None, lambda v: Event(id=event_id, **v))
        form.use_extent(quiet=True)
        return form

    def edit(self) -> Optional[EventForm]:
        e = self.chosen()
        if e is None or self.settings is None:
            return None
        return self._form(e, lambda v: Event(id=e.id, oid=e.oid, created_by=e.created_by, **v))

    def _form(self, shown: Optional[Event], make: Callable[[dict], Event], then: Optional[Callable[[Event], None]] = None,
              problem: str = "", new: Optional[bool] = None, original: Optional[Event] = None) -> EventForm:
        """
        An event's form (`shown`: what it starts with, None for a new one; `make`: the event of its values). 「保存」
        closes it at once and the event is saved behind (a slow server, tsudo 2026-11-28); `then` with it once saved.
        Not saved: the form opens again as it was typed, why told. Of an event there already only what was changed in the
        form is saved (`original`: as the form showed it first).
        """
        form = EventForm(self, shown, self._kinds(), self)
        if new if new is not None else shown is None:
            form.setWindowTitle(self.tr("新しいイベント"))
        if problem:
            form.problem.setText(problem)
        first = original if original is not None else make(form.values()) if shown is not None and shown.oid is not None else None

        def saver(v, done, _failed) -> None:
            event = make(v)
            done()
            self.save(event, then, lambda m: self._form(event, make, then, self.tr("保存に失敗: {m}").format(m=m),
                                                        new=shown is None if new is None else new, original=first), first)

        form.saver = saver
        form.finished.connect(lambda _r: delete_later(form))
        form.open()
        self.form = form
        return form

    def save(self, event: Event, then: Optional[Callable[[Event], None]] = None, failed: Optional[Callable[[str], None]] = None,
             original: Optional[Event] = None) -> None:
        """
        Saves the event (in a task): listed now as 送信中 and chosen; once saved, only it is put in the list (the
        events are not read again). Not saved: the list as it was, `failed` with why. With `original` only what differs
        from it is written (what someone else changed meanwhile stays).
        """
        s = self.settings
        client, token = self.context.esri(), None
        before = next((x for x in self.events or [] if x.id == event.id), None)
        if self.events is not None:
            self.events = [event if x.id == event.id else x for x in self.events] if before is not None else [*self.events, event]
        self.sending[event.id] = event
        if self.status_filter.currentData() and event.status != self.status_filter.currentData():
            self.status_filter.setCurrentIndex(self.status_filter.findData(""))
        self.render()
        self.choose(event.id)

        def put(kept: Optional[Event]) -> None:
            if self.sending.get(event.id) is event:
                self.sending.pop(event.id)
            if s is not self.settings or self.events is None:
                return
            if kept is None:
                self.events = [x for x in self.events if x.id != event.id]
            elif any(x.id == kept.id for x in self.events):
                self.events = [kept if x.id == kept.id else x for x in self.events]
            else:
                self.events = [*self.events, kept]
            self.render()

        def done(saved: Event) -> None:
            put(saved)
            self.say(self.tr("「{n}」を保存").format(n=saved.name))
            if then:
                then(saved)

        def fail(message: str) -> None:
            put(before)
            self._update_buttons()
            self.say(self.tr("イベントの保存に失敗: {m}").format(m=message))
            if failed is not None:
                failed(message)

        self._start(self.tr("イベントの保存"), lambda _t: save_event(client, s, event, token, original), done, fail)

    def toggle_status(self) -> None:
        e = self.chosen()
        if e is None:
            return
        s = self.settings
        client, token = self.context.esri(), None
        status = OPEN if not e.open else CLOSED

        def done(saved: Event) -> None:
            if self.status_filter.currentData():
                self.status_filter.setCurrentIndex(self.status_filter.findData(""))
            self.reload(lambda: self.say(self.tr("「{n}」を{s}に").format(n=saved.name, s=saved.status)), keep=saved.id)

        self._start(self.tr("イベントの状態の変更"), lambda _t: set_status(client, s, e, status, token=token), done)

    def delete(self, confirm: bool = True) -> None:
        e = self.chosen()
        if e is None:
            return
        n = len(self.links_of(e))
        if confirm and not ask_no(self, TITLE, self.tr("「{name}」を削除（復元不可）\n紐付け {n} 件も削除。画像・記録・依頼そのものは残る")
                                  .format(name=e.name, n=n), yes=self.tr("削除")):
            return
        s = self.settings
        client, token = self.context.esri(), None
        link_token = None
        self._start(self.tr("イベントの削除"), lambda _t: delete_event(client, s, e, token, link_token),
                    lambda removed: self.reload(lambda: self.say(self.tr("「{name}」を削除（紐付け {n} 件）").format(name=e.name, n=removed))))

    # ---- items ---------------------------------------------------------------------------------

    def link_items(self, event_ids: Sequence[str], items: Sequence[LinkItem], then: Optional[Callable[[int, int], None]] = None) -> None:
        """Puts items in events (in a task); says how many went in and how many were there already."""
        s = self.settings
        if s is None or not items or not event_ids:
            return
        client, token = self.context.esri(), None
        names = [e.name for e in self.events or [] if e.id in event_ids]

        def done(result) -> None:
            added, skipped = result
            text = self.tr("「{e}」に {n} 件を追加").format(e="」「".join(names), n=added)
            if skipped:
                text += self.tr("（{k} 件は追加済み）").format(k=skipped)
            self.iface.messageBar().pushSuccess(TITLE, plain_tip(text))
            self.reload(lambda: (self.say(text), then(added, skipped) if then else None), keep=event_ids[0] if len(event_ids) == 1 else None)

        self._start(self.tr("イベントへの追加"), lambda _t: add_links(client, s, list(event_ids), list(items), token=token), done)

    def offer(self, anchor: QWidget, items: Callable[[], Sequence[LinkItem]]) -> Optional[QMenu]:
        """
        「イベントに追加」 of the other docks: a menu of the open events (the
        one chosen here first) at `anchor`, and 「新規…」.
        """
        if self.settings is None:
            return None
        if self.events is None:
            self.reload(lambda: self.offer(anchor, items))
            return None
        menu = QMenu(anchor)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        chosen = self.chosen()
        listed = sorted(self.open_events(), key=lambda e: e is not chosen)
        for e in listed:
            action = menu.addAction(menu_text(e.name) + (self.tr("（選択中）") if e is chosen else ""))
            action.triggered.connect(lambda _on=False, e=e: self.link_items([e.id], list(items())))
        if not listed:
            menu.addAction(self.tr("対応中のイベントなし")).setEnabled(False)
        menu.addSeparator()
        create = menu.addAction(self.tr("新規…"))
        create.triggered.connect(lambda: self._create_then_link(items))
        menu.popup(anchor.mapToGlobal(QPoint(0, anchor.height())))
        self._menu = menu
        return menu

    def link_choices(self, type_: str) -> list[LinkChoice]:
        """What the other docks have chosen of a type (「紐付け…」's lines)."""
        catalog, records, requests, buildings = (port() if port else None for port in
                                                 (self.catalog, self.observation_port, self.requests, self.buildings))
        choices = {
            "image": [(catalog, "event_items", self.tr("画像カタログで選択した画像"), self.tr("画像カタログの一覧で選択")),
                      (records, "image_event_items", self.tr("観測記録の画像"), self.tr("「観測記録」で画像を選択"))],
            "observation": [(records, "event_items", self.tr("観測記録で選択した記録"), self.tr("「観測記録」の一覧で選択"))],
            "request": [(requests, "event_items", self.tr("撮像依頼で選択した依頼"), self.tr("「撮像依頼」の一覧で選択"))],
            "building": [(buildings, "event_items", self.tr("建物で選択した建物"), self.tr("「建物」の一覧で選択"))],
        }
        return [LinkChoice(what, getattr(dock, items), how) for dock, items, what, how in choices.get(type_, []) if dock is not None]

    def link_here(self):
        """「紐付け…」: what the other docks have chosen of the tab's type into the event (a menu); on 「参考情報」, infos."""
        type_ = self.current_type()
        if not type_:
            return self.link_references()
        e = self.chosen()
        choices = self.link_choices(type_)
        if e is None or not choices:
            return None

        def link(items: list) -> None:
            buildings = self.buildings() if self.buildings else None
            told = [x.item_id for x in items if x.type == "building"]
            self.link_items([e.id], items, lambda _added, _skipped: buildings.links_changed(told) if buildings is not None and told else None)

        self._menu = pop_up(link_menu(self.buttons["ref_link"], choices, link), self.buttons["ref_link"])
        return self._menu

    def with_open_events(self, then: Callable[[list], None]) -> None:
        """`then` with the events 対応中, the one chosen here first (read first when not read; [] when they cannot be)."""
        if self.settings is None:
            then([])
        elif self.events is None:
            self.reload(lambda: then(self._open_first()), failed=lambda _m: then([]))
        else:
            then(self._open_first())

    def _open_first(self) -> list[Event]:
        chosen = self.chosen()
        return sorted((e for e in self.open_events() if e.id not in self.sending), key=lambda e: chosen is None or e.id != chosen.id)

    def references_changed(self, event_ids: Sequence[str]) -> None:
        """Infos linked to these events (or taken off) in 参考情報: the chosen one's tab read again."""
        for i in event_ids:
            self.reference_rows.pop(i, None)
        e = self.chosen()
        if e is not None and e.id in event_ids:
            self.read_references(e)

    def _create_then_link(self, items: Callable[[], Sequence[LinkItem]]) -> None:
        chosen = list(items())
        event_id = new_event("").id
        form = self._form(None, lambda v: Event(id=event_id, **v), lambda saved: self.link_items([saved.id], chosen))
        form.use_extent(quiet=True)
        self.show()
        self.raise_()

    def unlink(self, confirm: bool = True) -> None:
        links = self.chosen_links()
        if not links:
            return
        if confirm and not ask_no(self, TITLE, self.tr("選択した {n} 件をこのイベントから除外（項目そのものは残る）").format(n=len(links)),
                                  yes=self.tr("除外")):
            return
        s = self.settings
        client, token = self.context.esri(), None
        self._start(self.tr("イベントから除外"), lambda _t: remove_links(client, s, links, token),
                    lambda n: self.reload(lambda: self.say(self.tr("{n} 件を除外").format(n=n))))

    def edit_item_note(self, note: Optional[str] = None) -> None:
        links = self.chosen_links()
        if not links:
            return
        if note is None:
            note, ok = QInputDialog.getText(self, TITLE, self.tr("メモ（選択した {n} 件）").format(n=len(links)), text=links[0].note)
            if not ok:
                return
        s = self.settings
        client, token = self.context.esri(), None
        self._start(self.tr("メモの保存"), lambda _t: set_link_note(client, s, links, note.strip(), token),
                    lambda n: self.reload(lambda: self.say(self.tr("{n} 件のメモを保存").format(n=n))))

    # ---- 参考情報 ------------------------------------------------------------------------------

    def read_references(self, event: Event, then: Optional[Callable[[], None]] = None) -> bool:
        """The infos linked to the event (in a task, through 「参考情報」), shown in the tab."""
        port = self.references() if self.references else None
        if port is None:
            return False

        def done(rows) -> None:
            self.reference_rows[event.id] = rows
            self._render_references()
            self._update_buttons()
            if then:
                then()

        return port.infos_for_items([("event", event.id)], done,
                                    lambda m: self.say(self.tr("参考情報の取得に失敗: {m}").format(m=m)))

    def _render_references(self) -> None:
        from ..core.reference_info import local_text, source_text

        e = self.chosen()
        rows = self.reference_rows.get(e.id, []) if e is not None else []
        table = self.reference_table
        table.blockSignals(True)
        with filling(table):
            table.setRowCount(len(rows))
            for i, (link, info) in enumerate(rows):
                for j, v in enumerate((local_text(info.time), info.title, source_text(info), info.reliability, link.linked_by)):
                    item = QTableWidgetItem(v)
                    if j == 1 and info.summary:
                        item.setToolTip(plain_tip(info.summary))
                    table.setItem(i, j, item)
        table.blockSignals(False)
        known = e is not None and e.id in self.reference_rows
        self.tabs.setTabText(self.reference_tab, self.tr("参考情報（{n}）").format(n=len(rows)) if known else self.tr("参考情報"))

    def chosen_references(self) -> list:
        e = self.chosen()
        rows = self.reference_rows.get(e.id, []) if e is not None else []
        picked = sorted({i.row() for i in self.reference_table.selectionModel().selectedRows()})
        return [rows[r] for r in picked if 0 <= r < len(rows)]

    def link_references(self):
        """「紐付け…」: infos chosen in 「参考情報」's window (or a new one) linked to the event."""
        from ..core.reference_info import EVENT, LinkTarget

        e = self.chosen()
        port = self.references() if self.references else None
        if e is None or port is None:
            return None
        return port.offer_link([LinkTarget(EVENT, e.id, e.name)], self, lambda: self.read_references(e))

    def show_references(self) -> None:
        e = self.chosen()
        port = self.references() if self.references else None
        if e is not None and port is not None:
            port.show_for_items([("event", e.id)], self.tr("イベント「{n}」").format(n=e.name))

    def unlink_references(self, confirm: bool = True) -> None:
        e = self.chosen()
        rows = self.chosen_references()
        port = self.references() if self.references else None
        if e is None or not rows or port is None:
            return
        if confirm and not ask_no(self, TITLE, self.tr("選択した参考情報 {n} 件とこのイベントの紐付けを解除（参考情報そのものは残る）").format(n=len(rows)),
                                  yes=self.tr("紐付けを解除")):
            return
        port.unlink([link for link, _info in rows], lambda: self.read_references(e))

    # ---- opening the items ---------------------------------------------------------------------

    def _catalog_for(self, source: str):
        catalogs = self.context.config.image_catalogs
        return next((c for c in catalogs if _same_url(c.url, source)), None) or next((c for c in catalogs if c.label == source), None)

    def is_local(self, x: EventLink) -> bool:
        """An image link not of a catalog: opened by hand (its path) or listed without its file."""
        return x.type == "image" and self._catalog_for(x.source) is None and not is_url(x.source)

    def _known_images(self) -> dict:
        """The images the plugin knows without a catalog, by id: the project's raster layers and the images listed in 「観測記録」."""
        from ..qgis_io.obs_images import open_images

        dock = self._observation_dock()
        book = dock.book if dock else None
        out = {i.id: i for i in (book.images if book else []) if not i.file}
        try:
            out.update({i.id: i for i in open_images()})
        except Exception:  # noqa: BLE001 (a layer that cannot be read is left out)
            pass
        return out

    def _open_local(self, links: Sequence[EventLink]) -> list[str]:
        """Opens image links not of a catalog: the layer already open is shown, else the file is opened; what could not be."""
        import os

        from qgis.core import QgsRasterLayer

        from ..qgis_io.obs_images import image_layer, image_layers, observed_image, set_manual_time

        project = QgsProject.instance()
        known = self._known_images()
        problems: list[str] = []
        shown = []
        #: The last image shown: chosen in the layer panel (its group for one of several files, image_group).
        last: list = []
        for x in links:
            image = known.get(x.item_id)
            layers = image_layers(image, project) if image else []
            layer = layers[0] if layers else None
            if layer is None and x.source not in ("", LISTED) and os.path.isfile(x.source):
                layer = image_layer(x.source, os.path.basename(x.source), image_id=x.item_id)
                if not layer.isValid():
                    problems.append(self.tr("読み込み不可の画像: {p}").format(p=x.source))
                    continue
                if x.time is not None and observed_image(layer).time is None:
                    set_manual_time(layer, x.time)
                project.addMapLayer(layer)
                tell_opened([layer])
                overview_queue.request([layer], self.context.config.overviews, self.iface.messageBar())
            if len(layers) > 1:
                shown += layers
                last = layers
            elif isinstance(layer, QgsRasterLayer):
                shown.append(layer)
                last = [layer]
            elif image is not None and not image.file:
                problems.append(self.tr("{n} はファイルなしの画像（「観測記録」で選択）").format(n=x.label or x.item_id))
            else:
                problems.append(self.tr("ファイルが見つからない画像: {n}").format(n=x.source if x.source not in ("", LISTED) else x.label or x.item_id))
        if shown:
            image_group.choose(self.iface, last)
            box: Optional[QgsRectangle] = None
            for layer in shown:
                b = self._wgs84_box(layer)
                if b is None:
                    continue
                if box is None:
                    box = QgsRectangle(b)
                else:
                    box.combineExtentWith(b)
            if box is not None:
                self._fit(box)
        return problems

    @staticmethod
    def _wgs84_box(layer) -> Optional[QgsRectangle]:
        try:
            return to_wgs84(layer.crs()).transformBoundingBox(layer.extent())
        except Exception:  # noqa: BLE001
            return None

    def _fetch_images(self, links: Sequence[EventLink], done: Callable[[list], None], joined: bool = False) -> None:
        """
        The catalog records of image links (in a task): [(catalog, [records])], and why some are missing. `joined`
        (to open them): their joined images (結合画像) read too, with those's other scenes (`_scenes_read`).
        """
        groups: dict[int, tuple] = {}
        missing: list[str] = []
        links = [x for x in links if not self.is_local(x)]
        if not links:
            done([])
            return
        for x in links:
            c = self._catalog_for(x.source)
            if c is None:
                missing.append(x.label or x.item_id)
                continue
            groups.setdefault(id(c), (c, []))[1].append(x.item_id)
        client = self.context.esri()
        asks = [(c, ids, None) for c, ids in groups.values()]
        keeper = keeper_of(self.context)

        def work(task):
            out, scenes = [], {}
            for c, ids, token in asks:
                id_field = c.fields.get("id")
                info = client.layer(c.url, token)
                records = []
                for i in range(0, len(ids), 100):
                    where = f"{id_field} IN ({','.join(quote(v) for v in ids[i:i + 100])})"
                    for f in client.query_all(c.url, where, token, limit=10_000):
                        records.append(record_of(f, c, info.object_id_field))
                out.append((c, records))
                if joined:
                    scenes.update(keeper.scenes_for(client, c, records, task.isCanceled))
            return out, scenes

        def finished(answer) -> None:
            result, scenes = answer
            #: The scenes of the joined images of those opened, read with them.
            self._scenes_read = scenes
            found = {r.id for _c, rs in result for r in rs}
            gone = missing + [x.label or x.item_id for x in links if self._catalog_for(x.source) and x.item_id not in found]
            if gone:
                self.say(self.tr("カタログに見つからない画像: {g}").format(g="、".join(gone[:5]) + ("…" if len(gone) > 5 else "")))
            done(result)

        self._start(self.tr("画像の取得"), work, finished)

    def open_items(self, type_: str, links: Optional[Sequence[EventLink]] = None) -> None:
        links = list(links if links is not None else self.chosen_links(type_))
        if not links:
            return
        if type_ == "image":
            local = [x for x in links if self.is_local(x)]
            problems = self._open_local(local) if local else []
            if problems:
                self.iface.messageBar().pushWarning(TITLE, plain_tip(" / ".join(problems)))
            if len(local) < len(links):
                self._fetch_images(links, self._open_images, joined=True)
            elif len(local) > len(problems):
                self.say(self.tr("画像 {n} 枚を表示").format(n=len(local) - len(problems)))
        elif type_ == "observation":
            self._open_observations(links)
        elif type_ == "building":
            self._open_buildings(links)
        else:
            self._open_requests(links)

    #: The 「観測記録」 dock (plugin.py sets it): the images of a catalog without image files go there.
    observations: Optional[Callable[[], object]] = None

    def _open_images(self, result) -> None:
        """The images read from the catalogs opened, those over the network once a task has read them (ui/opening_ahead.py)."""
        keeper = keeper_of(self.context)
        asks = [Ask(catalog, r) for catalog, records in result if catalog.image_files
                for _join, rs in units_of(keeper, records, getattr(self, "_scenes_read", None)) for r in rs]
        if self._openings.ready(asks, lambda: self._open_images(result)):
            self._open_images_now(result)

    def _choose_images(self, record, files: list, more: bool) -> Optional[list]:
        catalog_dock = self.catalog()
        return catalog_dock.choose_images(record, files, more) if catalog_dock else files

    def _open_images_now(self, result) -> None:
        catalog_dock = self.catalog()
        keeper = keeper_of(self.context)
        problems: list[str] = []
        opened = 0
        without = []
        for catalog, records in result:
            if not catalog.image_files:
                # Their raw data is in another system: recorded on without their files.
                without += records
                continue
            # A scene of a joined image (結合画像): the joined image (every scene, as the catalog's 開く).
            for join, rs in units_of(keeper, records, getattr(self, "_scenes_read", None)):
                if not rs:
                    continue
                record = rs[0] if join is None else head_of(join, rs)
                opening = open_record if join is None else (lambda _r, *a, join=join, rs=rs, **k: open_joined(join, rs, *a, **k))
                try:
                    layers = opening(record, catalog, self.context.config.path_mappings,
                                     catalog_dock.choose_folder if catalog_dock else (lambda m: None),
                                     catalog_dock.choose_images if catalog_dock else None, problems,
                                     names=self.context.known_names())
                except Cancelled:
                    self.say(self.tr("取消"))
                    return
                except PathError as error:
                    problems.append(str(error))
                    continue
                # An image open already: chosen rather than added twice (操作性点検 3).
                layers, there = add_or_choose(layers, record)
                overview_queue.request(layers, self.context.config.overviews, self.iface.messageBar())
                opened += len(layers) + len(there)
        listed = 0
        if without:
            from ..qgis_io.catalog_io import listed_record
            from ..qgis_io.image_joins_io import joined_image

            images = [i for i in (listed_record(rs[0]) if join is None else joined_image(join, rs)
                                  for join, rs in units_of(keeper, without, getattr(self, "_scenes_read", None)) if rs)
                      if i is not None]
            dock = self.observations() if self.observations else None
            if images and dock is not None and dock.list_catalog_images(images) is not None:
                listed = len(images)
            else:
                problems.append(self.tr("ファイルのない画像 {n} 件の観測記録への追加に失敗（画像 ID か記録の保存先なし）").format(n=len(without)))
        if problems:
            self.iface.messageBar().pushWarning(TITLE, plain_tip(" / ".join(problems)))
        said = [self.tr("画像 {n} 枚を表示").format(n=opened) if opened else "",
                self.tr("ファイルなしの画像 {n} 件を観測記録へ追加").format(n=listed) if listed else ""]
        # None opened: why, not 「画像の取得中…」 left (sequence audit 2026-12-16).
        self.say("、".join(x for x in said if x) or (self.tr("画像は表示不可: {p}").format(p=problems[0] + ("…" if len(problems) > 1 else ""))
                                                   if problems else self.tr("表示する画像なし")))

    def show_in_catalog(self) -> None:
        links = [x for x in self.links_of(self.chosen(), "image") if not self.is_local(x)]
        if not links:
            self.say(self.tr("カタログの画像なし（カタログ外・ファイルなしの画像のみ）"))
            return

        def done(result) -> None:
            dock = self.catalog()
            if dock is None or not result:
                return
            catalog, records = max(result, key=lambda cr: len(cr[1]))
            dock.show_event_records(catalog, records,
                                    self.tr("イベント「{e}」の画像 {n} 件").format(e=self.chosen().name if self.chosen() else "", n=len(records)))

        self._fetch_images(links, done)

    def _observation_dock(self):
        return self.observation_port()

    def _open_observations(self, links: Sequence[EventLink]) -> None:
        dock = self._observation_dock()
        if dock is None:
            return
        if not dock.with_records([x.item_id for x in links], lambda: self._open_read(links)):
            # Not read yet (asked of a shared store, or no image chosen in 「観測記録」): opened once they are.
            self.say(self.tr("観測記録を取得中…"))
            return
        self._open_read(links)

    def _open_read(self, links: Sequence[EventLink]) -> None:
        dock = self._observation_dock()
        book = dock.book if dock is not None else None
        found = [book.record(x.item_id) for x in links] if book else []
        found = [o for o in found if o is not None]
        if not found:
            sources = {x.source for x in links}
            self.say(self.tr("現在の保存先に記録なし（保存先: {s}）。観測記録ドックで保存先を切り替えて再実行").format(s="、".join(sorted(sources)) or "?"))
            return
        dock.show()
        dock.raise_()
        dock.open_record(found[0])
        if len(found) < len(links):
            self.say(self.tr("{n} 件は現在の保存先になし（別の保存先か削除済み）").format(n=len(links) - len(found)))

    def _open_requests(self, links: Sequence[EventLink]) -> None:
        dock = self.requests()
        if dock is None:
            return
        dock.show()
        dock.raise_()
        ids = [x.item_id for x in links]

        def select() -> None:
            dock.select(ids)
            missing = len(ids) - len(dock.selected())
            if missing:
                self.say(self.tr("{n} 件は台帳の一覧になし（別の台帳か削除済み、絞り込み中）").format(n=missing))

        if not dock.loaded:
            dock.reload(select)
        else:
            select()

    def _open_buildings(self, links: Sequence[EventLink]) -> None:
        port = self.buildings() if self.buildings else None
        if port is None:
            self.say(self.tr("建物台帳は使用不可（管理者に連絡: buildings）"))
            return
        port.show_building(links[0].item_id)
        if len(links) > 1:
            self.say(self.tr("建物は 1 棟ずつ開く（{n} 棟を選択中）").format(n=len(links)))

    # ---- the map -------------------------------------------------------------------------------

    def _fit(self, box: QgsRectangle) -> None:
        pad = max(box.width(), box.height()) * 0.1 + 0.001
        if fit_map(self.canvas, box.buffered(pad)):
            self.canvas.refresh()

    def zoom(self) -> None:
        e = self.chosen()
        g = footprint({"rings": e.rings}) if e and e.rings else None
        if g is not None:
            self._fit(g.boundingBox())

    def show_on_map(self) -> None:
        """The event's area, its images' footprints and its records' points as layers in a group 「イベント: 名前」."""
        e = self.chosen()
        if e is None:
            return
        dock = self._observation_dock()
        observations = self.links_of(e, "observation")
        if dock is not None and observations and not dock.with_records([x.item_id for x in observations], lambda: self._show_read(e)):
            # The records' points come from 「観測記録」 (asked of a shared store, or no image chosen there yet): shown once read.
            self.say(self.tr("観測記録を取得中…"))
            return
        self._show_read(e)

    def _show_read(self, e: Event) -> None:
        images = self.links_of(e, "image")
        if images:
            self._fetch_images(images, lambda result: self._add_layers(e, result))
        else:
            self._add_layers(e, [])

    def _add_layers(self, e: Event, image_result) -> list:
        project = QgsProject.instance()
        root = project.layerTreeRoot()
        name = self.tr("イベント: {n}").format(n=e.name)
        old = root.findGroup(name)
        if old is not None:
            for layer_id in old.findLayerIds():
                project.removeMapLayer(layer_id)
            root.removeChildNode(old)
        group = root.insertGroup(top_index(root), name)
        layers = []
        box: Optional[QgsRectangle] = None

        def grow(b: QgsRectangle) -> None:
            nonlocal box
            if box is None:
                box = QgsRectangle(b)
            else:
                box.combineExtentWith(b)

        def add(layer: QgsVectorLayer) -> None:
            layer.updateExtents()
            project.addMapLayer(layer, False)
            group.addLayer(layer)
            layers.append(layer)

        g = footprint({"rings": e.rings}) if e.rings else None
        if g is not None:
            area = QgsVectorLayer("MultiPolygon?crs=EPSG:4326", self.tr("範囲"), "memory")
            area.dataProvider().addAttributes([make_field("name", "string"), make_field("status", "string")])
            area.updateFields()
            f = QgsFeature(area.fields())
            f.setGeometry(g)
            f.setAttributes([e.name, e.status])
            area.dataProvider().addFeatures([f])
            area.renderer().symbol().setOpacity(0.35)
            add(area)
            grow(g.boundingBox())
        footprints = [(r.id, r.sensor, footprint(r.geometry)) for _c, rs in image_result for r in rs]
        known = self._known_images()
        for x in self.links_of(e, "image"):
            image = known.get(x.item_id) if self.is_local(x) else None
            if image is not None and image.box:
                w, s_, east, n = image.box
                fg = QgsGeometry.fromRect(QgsRectangle(w, s_, east, n))
                fg.convertToMultiType()
                footprints.append((x.item_id, self.tr("カタログ外"), fg))
        footprints = [(i, sensor, fg) for i, sensor, fg in footprints if fg is not None]
        if footprints:
            layer = QgsVectorLayer("MultiPolygon?crs=EPSG:4326", self.tr("画像の範囲"), "memory")
            layer.dataProvider().addAttributes([make_field("image_id", "string"), make_field("sensor", "string")])
            layer.updateFields()
            feats = []
            for image_id, sensor, fg in footprints:
                f = QgsFeature(layer.fields())
                f.setGeometry(fg)
                f.setAttributes([image_id, sensor])
                feats.append(f)
                grow(fg.boundingBox())
            layer.dataProvider().addFeatures(feats)
            symbol = layer.renderer().symbol()
            symbol.setOpacity(0.6)
            symbol.symbolLayer(0).setBrushStyle(Qt.BrushStyle.NoBrush)
            add(layer)
        dock = self._observation_dock()
        book = dock.book if dock else None
        records = [book.record(x.item_id) for x in self.links_of(e, "observation")] if book else []
        records = [o for o in records if o is not None]
        if records:
            layer = QgsVectorLayer("Point?crs=EPSG:4326", self.tr("観測記録"), "memory")
            layer.dataProvider().addAttributes([make_field(n, "string") for n in ("obs_id", "object", "kind", "activity", "image")])
            layer.updateFields()
            feats = []
            for o in records:
                f = QgsFeature(layer.fields())
                f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(o.lon, o.lat)))
                f.setAttributes([o.id, o.object_name, o.kind, o.activity, o.image_name or o.image_id])
                feats.append(f)
                grow(QgsRectangle(o.lon, o.lat, o.lon, o.lat))
            layer.dataProvider().addFeatures(feats)
            add(layer)
        missing = len(self.links_of(e, "observation")) - len(records)
        if box is not None:
            self._fit(box)
        text = self.tr("「{n}」をレイヤー {k} 枚で表示").format(n=e.name, k=len(layers))
        if missing:
            text += self.tr("（観測記録 {m} 件は現在の保存先になく表示なし）").format(m=missing)
        self.say(text)
        return layers

    def search_images(self) -> None:
        """The image catalog searched over the event's area (its outline, or its extent) and period."""
        e = self.chosen()
        dock = self.catalog()
        if e is None or dock is None:
            return
        # (The catalog's period boxes read days in the person's zone.)
        day = lambda ms: time_display.day_text(ms) if ms is not None else ""  # noqa: E731
        if e.rings:
            ring = e.rings[0] if len(e.rings) == 1 else None
            if ring is None:
                g = footprint({"rings": e.rings})
                ring = _box_ring(g.boundingBox()) if g is not None else None
            dock.search_area_period(day(e.start), day(e.end), [tuple(p[:2]) for p in ring] if ring else None)
        else:
            # No area: anywhere (not whatever area the catalog had before).
            dock.search_area_period(day(e.start), day(e.end), anywhere=True)

    # ---- export --------------------------------------------------------------------------------

    def export(self, path: Optional[str] = None) -> Optional[str]:
        e = self.chosen()
        if e is None:
            return None
        level = level_of(e, self.links)
        if path is None:
            safe = "".join(ch if ch not in '\\/:*?"<>|' else "_" for ch in e.name)
            path, _f = QFileDialog.getSaveFileName(self, self.tr("イベントの項目を保存"), classification.file_name(f"{safe}.csv", level),
                                                   self.tr("CSV (*.csv)"))
            if not path:
                return None
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                f.write(export_csv(e, self.links))
        except OSError as error:
            reason, said = errors.describe(error)
            self.say(self.tr("保存に失敗: {m}").format(m=reason))
            audit.error("file-save", path, reason, detail={"what": "event-csv", "said": said})
            return None
        audit.record("export", "event-csv", path, count=len(self.links_of(e)), detail=classification.detail(level, {"event": e.name}), file=path)
        self.say(self.tr("{n} 件を保存: {p}").format(n=len(self.links_of(e)), p=path))
        return path

    def copy_summary(self) -> str:
        e = self.chosen()
        if e is None:
            return ""
        level = level_of(e, self.links)
        text = classification.text(summary_text(e, self.links), level)
        QApplication.clipboard().setText(text)
        audit.record("copy", "event-summary", detail=classification.detail(level, {"event": e.name}), text=text)
        self.say(self.tr("概要をコピー"))
        return text

    def close_down(self) -> None:
        for task in list(self._tasks):
            task.cancel()
