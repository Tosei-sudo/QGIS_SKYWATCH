"""
The 観測記録 dock (the viewer's observation panel): things seen on the
images recorded image by image, in order of acquisition, as points on the
map, carried over between images, and followed as each thing's flow.

The workings are core.obs.book.ObservationBook; this dock shows it, sends
the map's clicks to it, and runs what an Esri store answers in a task (the
local GeoPackage answers at once, on this thread). Keys work while the dock
has the focus: PageUp / PageDown step through the images, R records by
clicks, L by two to four points, M measures the thing in the form on the map, K a 不可範囲, S 「連続」 and G 「並べる」 (many
alike things as a 見本, ui/obs_many.py), 1–9 pick an activity, Alt+1–5 a
match candidate, Esc steps back.
"""
from __future__ import annotations

import time
from typing import Any, Callable, Optional, Sequence

from qgis.core import QgsProject
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QEventLoop, QStringListModel, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QKeySequence
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QCompleter, QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMenu, QPushButton, QRadioButton, QSizePolicy, QTableWidget, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

try:
    from qgis.PyQt.QtGui import QShortcut
except ImportError:  # Qt 5
    from qgis.PyQt.QtWidgets import QShortcut

from . import theme
from ..core.catalog.api import image_levels
from ..core.obs.api import (
    Observation, ObservationApi, ObservationBook, ObservedImage, OutboxDrafts, RecordQuery, StoreSet, marked_report,
    path_of, report_level, store_sets,
)
from ..qgis_io import image_group, settings, shift_io
from ..qgis_io.users_io import recorder_keeper_of
from ..qgis_io.prefs import observations as obs_prefs
from ..qgis_io.context import PluginContext
from ..qgis_io.image_gaps import ImageGaps
from ..qgis_io.overview_repair import repair as pyramid_repair
from ..qgis_io.listed_layers import ListedLayers
from ..qgis_io.pixel_place import locator as pixel_locator
from ..qgis_io.tasks import error_text, log_line, run_task
from .time_edit import ZoneTimeEdit
from . import shortcuts
from .docks import PluginDock, ask_no, plain_label, plain_tip
from .elided_combo import ElidedCombo, ShortCombo
from .emphasis import LIGHT, emphasize
from .fit import close_hidden_rows
from .flow_layout import FlowLayout
from .form_section import ACTIVITY_HUE, KIND_HUE, FormSection
from .fold import Fold
from .kind_levels import KindLevels
from .level_fields import LevelFields
from .note_assist import NoteAssist
from .org_widgets import OrgField
from .part_editor import PartsEditor
from .parts_chart import PartsChart
from .plan_view import PlanView
from .text_assist_ui import NoteFields, NoteTidy
from .wheel_guard import guard_wheel
from .list_views import ListViews, MenuToolButton, column_menus
from .menu_choice import MenuChoice
from .obs_many import ManyPanel
from .obs_overlay import ObservationOverlay
from .obs_tool import ObservationTool
from .row_buttons import RowButtons
from .obs_dock.activity_rows import ActivityRows
from .obs_dock.ai import AiPart
from .obs_dock.alerts import AlertsPart
from .obs_dock.images import ImagesPart
from .obs_dock.in_view import InViewPart
from .obs_dock.lineup import LineupPart
from .obs_dock.look_only import LookOnlyPart
from .obs_dock.modes import ModesPart
from .obs_dock.map_input import MapInputPart
from .obs_dock.outside import OutsidePart
from .obs_dock.building import BuildingPart
from .obs_dock.organization import OrganizationPart
from .obs_dock.first_confidence import FirstConfidencePart
from .obs_dock.form import FormPart
from .obs_dock.kind_candidates import KindCandidatesPart
from .obs_dock.one_thing import OneThingPart
from .obs_dock.parts import PartsPart
from .obs_dock.records import RecordsPart
from .obs_dock.outputs import OutputsPart
from .obs_dock.table import TablePart
from .obs_dock.thing_removal import TIP as THING_REMOVAL_TIP, ThingRemovalPart
from .obs_dock.doors import DoorsPart
from .obs_dock.drafts import DraftsPart
from .obs_dock.view import ViewPart
from .obs_dock.overlay import OverlayPart
from .obs_dock.ownership import OwnershipPart
from .obs_dock.common import POINT_CHOICES, FlowStrip, _Saved


def read_something(said: Optional[str]) -> bool:
    """book.read_around's result: whether records were read (None: read before, nothing done)."""
    return said is not None


class ObservationDock(OutsidePart, DoorsPart, PluginDock):
    """Recording what is seen on the images, image by image."""

    #: A message of the book, from any thread (shown on this one).
    said = pyqtSignal(str)
    #: The records or the classification changed (for the classification editor).
    changed = pyqtSignal()
    #: A server went down or came back, or the work waiting changed (core/offline.py), from any thread.
    offlineChanged = pyqtSignal()
    #: 通報's building changes opened in 「建物」, and the 用途 names (ui/ports.ObservationsPort; set by features/images.py).
    open_building_change: Optional[Callable[[str, str], None]] = None
    building_categories: Optional[Callable[[], dict]] = None
    #: 組織台帳's port (ui/ports.Ports.organizations; set by features/observations.py), None without it.
    organizations: Optional[Callable[[], Any]] = None
    #: The 「イベント」 dock (plugin.py sets it).
    event_linker: Optional[Callable[[], Any]] = None
    #: The 「参考情報」 dock (plugin.py sets it): records and things linked to infos, and their infos listed.
    references: Optional[Callable[[], Any]] = None

    def __init__(self, iface, context: PluginContext, open_settings: Callable[[], None], parent: Optional[QWidget] = None,
                 edit_taxonomy: Optional[Callable[[Optional[list]], None]] = None):
        super().__init__("SatObsObservations", "観測記録", context, open_settings, parent)
        # The parts (ui/obs_dock), each with the states and the widgets it works on; a part asks another one through the dock.
        self.ai_part = AiPart(self)
        self.alerts_part = AlertsPart(self)
        self.building_part = BuildingPart(self)
        self.drafts_part = DraftsPart(self)
        self.first_confidence_part = FirstConfidencePart(self)
        self.form_part = FormPart(self)
        self.images_part = ImagesPart(self)
        self.in_view_part = InViewPart(self)
        self.kind_candidates_part = KindCandidatesPart(self)
        self.lineup_part = LineupPart(self)
        self.look_only_part = LookOnlyPart(self)
        self.map_input_part = MapInputPart(self)
        self.modes_part = ModesPart(self)
        self.one_thing_part = OneThingPart(self)
        self.organization_part = OrganizationPart(self)
        self.outputs_part = OutputsPart(self)
        self.overlay_part = OverlayPart(self)
        self.ownership_part = OwnershipPart(self)
        self.movable_part = PartsPart(self)
        self.records_part = RecordsPart(self)
        self.table_part = TablePart(self)
        self.thing_removal_part = ThingRemovalPart(self)
        self.view_part = ViewPart(self)
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.edit_taxonomy = edit_taxonomy
        self.sets: list[StoreSet] = []
        #: The settings file and its stores when they were last listed (a change picks the first store again).
        self._stores_read: Optional[tuple] = None
        self.books: dict[str, ObservationBook] = {}
        self.book: Optional[ObservationBook] = None
        self.store_set: Optional[StoreSet] = None
        #: The store chosen (its row in store_select): chosen again when 入力に戻る is answered (_store_picked).
        self._store_index = -1
        #: 判読の練習 (ui/exercise_run.py): the one store while an exercise runs (its answers apart from the practice's
        #: records), None: the settings file's; and the store chosen before it, chosen again after.
        self.exercise_store: Optional[StoreSet] = None
        self._store_before = ""
        #: Opens 「送信待ち」 (the status bar's list, ui/outbox_dialog.py); set by the plugin.
        self.open_outbox: Optional[Callable[[], Any]] = None
        #: The image catalog dock (set by the plugin): a record's image not open is opened through it
        #: (開いた画像の履歴, else the catalog asked by the image id), open_image.
        self.catalog: Optional[Callable[[], Any]] = None
        self.active = False
        self._queue: list[tuple] = []
        self._running = False
        self._observer_cache = ""
        #: The books whose records are being read, and what waits for them (by id(book)). The records are read only
        #: once needed (tsudo 2026-11-10): an image chosen here, or something that uses them all (通報, 書き出し…).
        self._reading: set[int] = set()
        #: Books reading the records around their image (one read at a time each), and things whose whole flow is read.
        self._reading_around: set[int] = set()
        self._after_read: dict[int, list] = {}
        self.said.connect(self.show_status)
        #: The images without their files as layers of their footprints (removing one takes its image off the list).
        self.images_part.footprints = ListedLayers(self, self.images_part.footprints_removed)

        self._build()
        # The wheel scrolls the dock (tsudo 2026-12-02, 更新していないのに保存・破棄を聞かれる): scrolling down to the form
        # turned 「確度」 (or the image, the points…) under the pointer, and the form looked typed (wheel_guard).
        self.wheel_guard = guard_wheel(self)
        self.overlay = ObservationOverlay(self.canvas, self.overlay_part.mark_style_select.currentData(),
                                          context.config.observation_map.label_size)
        self.overlay.hide()
        self.tool = ObservationTool(self.canvas, self.overlay, self.map_input_part.map_clicked, self.map_input_part.map_hovered, self.map_input_part.map_dragged,
                                    self.map_input_part.can_drag, self.modes_part.escape,
                                    self.form_part.map_entered, double_clicked=self.many.double_clicked, turned=self.many.turned,
                                    stamping=lambda: self.many.stamping, undo=lambda: self.map_input_part.area_undo() or self.many.undo(),
                                    stepped=self.many.step, closing=self.map_input_part.area_close, rotated=self.map_input_part.map_rotated, can_rotate=self.map_input_part.can_rotate)
        self.tool.deactivated.connect(self.modes_part.tool_gone)
        self.canvas.extentsChanged.connect(self.map_input_part.extent_changed)
        project = QgsProject.instance()
        project.layersAdded.connect(self.images_part.layers_changed)
        project.layersRemoved.connect(self.images_part.layers_changed)
        project.layersWillBeRemoved.connect(self.images_part.image_closing)
        # A layer renamed: an image not from the catalog is shown by its name (操作性点検の再検証 R12).
        project.layerTreeRoot().nameChanged.connect(self.images_part.layer_renamed)
        self.iface.currentLayerChanged.connect(self.images_part.layer_chosen)
        # A group chosen after another (QGIS's active layer none both times: no currentLayerChanged): obs_dock/images.py.
        view = image_group.layer_panel(self.iface)
        self._panel_selection = view.selectionModel() if view is not None else None
        if self._panel_selection is not None:
            self._panel_selection.currentChanged.connect(self.images_part.panel_node_chosen)
        self.images_part.offer_record_on_action()
        context.configChanged.connect(self.reset_stores)
        # 記録者名 read from the people's table (core/users.py) at the start, or chosen in 「担当と個人設定」.
        recorder_keeper_of(context).changed.connect(self._recorder_changed)
        context.configChanged.connect(lambda: self.overlay.set_label_size(self.context.config.observation_map.label_size))
        context.configChanged.connect(self.assignment_bar.reset)
        context.configChanged.connect(self.review_bar.reset)
        context.configChanged.connect(self.reference_line.reset)
        self.visibilityChanged.connect(self.overlay_part.visibility)
        # Others' records read quietly (another image, after a conflict, and every `refreshMinutes`).
        self._refreshing = False
        #: A forced read asked while one was reading: read once more after it.
        self._refresh_again = False
        self._refreshed_at = 0.0
        self._refresh_timer = QTimer(self)
        self._refresh_timer.timeout.connect(lambda: self.refresh(force=True))
        shift_io.signals().moved.connect(self.images_part.image_lined_up)
        # A broken pyramid (qgis_io/overview_repair.py): its layers read the image without it, then with a new one.
        pyramid_repair.switching.connect(self.images_part.pyramid_switching)
        pyramid_repair.switched.connect(self.images_part.pyramid_switched)
        # 画像の欠け (core/obs/gaps.py): the open images' gaps, read in a task (the image read now; the places last asked).
        self.image_gaps = ImageGaps()
        self.reset_stores()
        self.assignment_bar.reset()

    def roles_changed(self) -> None:
        """
        「この PC の記録を消去…」 (cannot be undone): the administrators' (core/roles.py); 「分類体系の編集…」 as its dock;
        recording for those who record (look_only.py).
        """
        self.clear_button.setVisible(self.allows("observations.clear"))
        self.taxonomy_button.setVisible(self.edit_taxonomy is not None and self.allows("分類体系の編集"))
        self.ai_part.ai_drawn, self.ai_part.ai_kept = -1, None  # whether the AI results can be recorded
        self.look_only_part.render_look_only()
        self.view_part.render()

    # ---- building ------------------------------------------------------

    def _button(self, text: str, tip: str = "", slot: Optional[Callable] = None, checkable: bool = False) -> QPushButton:
        b = QPushButton(text)
        b.setToolTip(tip)
        b.setCheckable(checkable)
        b.setAutoDefault(False)
        if slot is not None:
            (b.toggled if checkable else b.clicked).connect(slot)
        return b

    def _completer(self, edit: QLineEdit) -> QStringListModel:
        model = QStringListModel(self)
        completer = QCompleter(model, edit)
        completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        completer.setFilterMode(Qt.MatchFlag.MatchContains)
        edit.setCompleter(completer)
        return model

    def _build(self) -> None:
        b = self.body
        tr = self.tr
        top = QHBoxLayout()
        self.store_select = QComboBox()
        self.store_select.setToolTip(tr("記録の保存先"))
        self.store_select.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.store_select.currentIndexChanged.connect(self._store_picked)
        top.addWidget(self.store_select, 1)
        b.addLayout(top)

        # The image: ◀ ▶ through them, and what is done less often with it under 「画像 ▾」 (tsudo 2026-12-01: the buttons
        # grew with what can be recorded; spread over tabs and menus, the screen stays plain).
        row = QHBoxLayout()
        self.view_part.prev_button = self._button("◀", tr("前の画像（撮像日時の順、PageUp）"), lambda: self.images_part.step(-1))
        # As wide as the dock lets it be, a long image ID shortened in the middle (tsudo 2026-11-25), whole in the list.
        # At least 16 characters: with 24 the row was wider than the dock at its usual width (440 px), which scrolled sideways.
        self.view_part.image_select = ElidedCombo(16)
        self.view_part.image_select.setToolTip(tr("画像"))
        self.view_part.image_select.activated.connect(self.images_part.image_chosen)
        self.view_part.next_button = self._button("▶", tr("次の画像（撮像日時の順、PageDown）"), lambda: self.images_part.step(1))
        # The much used (ui/emphasis.py): going through the images, both ways.
        emphasize(self.view_part.prev_button, LIGHT)
        emphasize(self.view_part.next_button, LIGHT)
        # ◀ ▶ as narrow as their marks: the room is the image's (Qt's buttons are at least 80 pixels wide).
        for w in (self.view_part.prev_button, self.view_part.next_button):
            w.setFixedWidth(max(32, w.fontMetrics().horizontalAdvance(w.text()) + 20))
        self.images_part.image_menu_button = MenuToolButton()
        self.images_part.image_menu_button.setText(tr("画像"))
        self.images_part.image_menu_button.setToolTip(tr("ファイルのない画像の追加・イベントに追加・地図の表示"))
        self.images_part.image_menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.images_part.image_menu = QMenu(self.images_part.image_menu_button)
        self.images_part.image_menu.setToolTipsVisible(True)
        self.images_part.image_menu_button.setMenu(self.images_part.image_menu)
        self.images_part.list_button = self.images_part.image_menu.addAction(tr("ファイルのない画像を一覧に追加…"))
        self.images_part.list_button.setToolTip(tr("ファイルのない画像を一覧に追加（画像 ID と撮像日時で指定）"))
        self.images_part.list_button.setCheckable(True)
        self.images_part.list_button.toggled.connect(self.images_part.toggle_list_form)
        self.view_part.image_event_button = self.images_part.image_menu.addAction(tr("この画像をイベントに追加…"))
        self.view_part.image_event_button.setToolTip(tr("この画像を対応中のイベント（地震対応など）に追加"))
        self.view_part.image_event_button.triggered.connect(lambda _on=False: self.outputs_part.add_image_to_event())
        self.view_part.image_event_button.setVisible(False)
        self.images_part.image_menu.addSeparator()
        self.overlay_part.only = self.images_part.image_menu.addAction(tr("この画像のみ地図に表示"))
        self.overlay_part.only.setToolTip(tr("この画像だけを地図に表示（背景の地図は隠さない）"))
        self.overlay_part.only.setCheckable(True)
        self.overlay_part.only.toggled.connect(self.images_part.apply_only)
        # 「印」: how the records are drawn on the map (filled marks hid what they mark).
        self.overlay_part.mark_style_select = MenuChoice(self.images_part.image_menu.addMenu(tr("地図の記録の印（H）")), self)
        for text, style in ((tr("通常: 塗りつぶした印"), "normal"), (tr("枠のみ: 輪と枠線のみ（画像が透けて見える）"), "outline"),
                            (tr("非表示: 入力中の点とフォームの記録のみ"), "hidden")):
            self.overlay_part.mark_style_select.addItem(text, style)
        self.overlay_part.mark_style_select.setCurrentIndex(max(0, self.overlay_part.mark_style_select.findData(obs_prefs.mark_style())))
        self.overlay_part.mark_style_select.currentIndexChanged.connect(lambda _i: self.overlay_part.set_mark_style(self.overlay_part.mark_style_select.currentData()))
        # Opt-out (tsudo 2026-12-25: 通報と同じ「分類名(名前)」を地図でも, 「オプトアウトにして」): on by default.
        self.overlay_part.class_label_check = self.images_part.image_menu.addAction(tr("地図のラベルに分類名を表示"))
        self.overlay_part.class_label_check.setToolTip(tr("オン（最初）のとき、地図の記録のラベルは、いちばん細かい分類名と名前「いずも型(かが)」。\n"
                                                          "名前のない対象物は分類名だけ。オフのとき、名前だけ。報告書の地図も同じ（PC ごとに記憶）"))
        self.overlay_part.class_label_check.setCheckable(True)
        self.overlay_part.class_label_check.setChecked(obs_prefs.class_in_labels())
        self.overlay_part.class_label_check.toggled.connect(self.overlay_part.set_class_in_labels)
        #: The style 「H」 comes back to from 「非表示」.
        self.overlay_part.shown_style = obs_prefs.mark_style() if obs_prefs.mark_style() != "hidden" else "normal"
        for w in (self.view_part.prev_button, self.view_part.image_select, self.view_part.next_button, self.images_part.image_menu_button):
            row.addWidget(w)
        row.setStretchFactor(self.view_part.image_select, 1)
        b.addLayout(row)
        # 分担: who holds the image (the settings file's assignments).
        from .assignment_bar import AssignmentBar

        self.assignment_bar = AssignmentBar(self)
        b.addWidget(self.assignment_bar)
        # One's 担当 left open by a QGIS closed half way: shown once they are read (tsudo 2026-12-05).
        self.assignment_bar.changed.connect(self.ownership_part.assignments_read)
        # 画像の評価 under it (the settings file's imageReviews): whether the image can be used, per named area. A line
        # of its own: beside 分担 in a narrow dock, the names of those holding the image were cut.
        from .review_bar import ReviewBar

        self.review_bar = ReviewBar(self)
        # 参考情報 beside it (the settings file's referenceInfo): the infos around the image's time and place.
        from .reference_line import ReferenceLine

        self.reference_line = ReferenceLine(self)
        image_lines = QHBoxLayout()
        image_lines.setContentsMargins(0, 0, 0, 0)
        image_lines.addWidget(self.review_bar)
        image_lines.addWidget(self.reference_line)
        image_lines.addStretch(1)
        b.addLayout(image_lines)

        # An image without its file.
        self.images_part.list_form = QGroupBox(tr("ファイルなしの画像"))
        f = QFormLayout(self.images_part.list_form)
        self.images_part.list_id = QLineEdit()
        self.images_part.list_id.setPlaceholderText(tr("例: 外部システムの画像番号"))
        self.images_part.recorded_model = self._completer(self.images_part.list_id)
        self.images_part.list_name = QLineEdit()
        self.images_part.list_name.setPlaceholderText(tr("空欄で画像 ID"))
        # Times in the person's zone (日本時間・UTC, ui/time_edit.py).
        self.images_part.list_time = ZoneTimeEdit()
        self.images_part.list_time.setCalendarPopup(True)
        self.images_part.list_time_known = QCheckBox(tr("撮像日時あり"))
        self.images_part.list_box = QCheckBox(tr("範囲: 地図の表示範囲"))
        self.images_part.list_box.setToolTip(tr("継続候補（白抜きの印）を地図の表示範囲内に限定"))
        f.addRow(tr("画像 ID"), self.images_part.list_id)
        f.addRow(tr("名前"), self.images_part.list_name)
        times = QHBoxLayout()
        times.addWidget(self.images_part.list_time_known)
        times.addWidget(self.images_part.list_time, 1)
        f.addRow(tr("撮像日時"), times)
        f.addRow(self.images_part.list_box)
        note = QLabel(tr("ファイルなしで、背景地図や他の画像の上に記録。地図の枠のレイヤーを削除すると、一覧から除外（記録は残る）"))
        note.setWordWrap(True)
        f.addRow(note)
        actions = QHBoxLayout()
        actions.addWidget(self._button(tr("追加"), "", self.images_part.list_from_form))
        self.images_part.unlist_button = self._button(tr("一覧から除外"), tr("この画像を一覧から除外（記録は残る）"),
                                                      self.images_part.unlist)
        actions.addWidget(self.images_part.unlist_button)
        actions.addWidget(self._button(tr("取消"), "", lambda: self.images_part.list_button.setChecked(False)))
        f.addRow(actions)
        self.images_part.list_id.returnPressed.connect(self.images_part.list_from_form)
        self.images_part.list_form.hide()
        b.addWidget(self.images_part.list_form)

        # The time of an image that does not say.
        self.view_part.time_row = QWidget()
        t = QHBoxLayout(self.view_part.time_row)
        t.setContentsMargins(0, 0, 0, 0)
        t.addWidget(QLabel(tr("撮像日時なし")))
        self.images_part.time_input = ZoneTimeEdit()
        self.images_part.time_input.setCalendarPopup(True)
        t.addWidget(self.images_part.time_input, 1)
        t.addWidget(self._button(tr("入力"), "", self.images_part.set_image_time))
        self.view_part.time_row.hide()
        b.addWidget(self.view_part.time_row)

        # 衛星名 of an image that does not say (tsudo 2026-11-20: images outside the catalog).
        self.view_part.satellite_row = QWidget()
        t = QHBoxLayout(self.view_part.satellite_row)
        t.setContentsMargins(0, 0, 0, 0)
        t.addWidget(QLabel(tr("衛星名なし")))
        self.images_part.satellite_input = QComboBox()
        self.images_part.satellite_input.setEditable(True)
        self.images_part.satellite_input.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.images_part.satellite_input.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.images_part.satellite_input.setToolTip(tr("この画像を撮った衛星（センサー）を選択か入力。"
                                                       "衛星名が空の、この画像の記録と不可範囲にも入力"))
        self.images_part.satellite_input.lineEdit().setPlaceholderText(tr("例: WV03"))
        self.images_part.satellite_input.lineEdit().returnPressed.connect(self.images_part.set_image_satellite)
        t.addWidget(self.images_part.satellite_input, 1)
        t.addWidget(self._button(tr("入力"), "", self.images_part.set_image_satellite))
        self.view_part.satellite_row.hide()
        b.addWidget(self.view_part.satellite_row)

        # No image chosen (tsudo 2026-11-10): only this note. What follows (recording, the lists, the forms) waits
        # for an image, and the records are not read until then.
        self.view_part.idle_note = plain_label(QLabel())
        self.view_part.idle_note.setWordWrap(True)
        self.view_part.idle_note.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        theme.tint(self.view_part.idle_note, "QLabel { color: #57534e; padding: 6px 2px; }")
        self.view_part.idle_note.hide()
        # Two tabs (tsudo 2026-12-01): 「記録」, what is done image by image; 「管理」, the rest (looking back, outputs, settings).
        self.tabs = QTabWidget()
        self.tabs.setObjectName("obsTabs")
        self.tabs.setDocumentMode(True)
        record_page = QWidget()
        rp = QVBoxLayout(record_page)
        rp.setContentsMargins(0, 4, 0, 0)
        rp.addWidget(self.view_part.idle_note, 1)
        self.view_part.work_area = QWidget()
        rp.addWidget(self.view_part.work_area, 1)
        self.record_tab = self.tabs.addTab(record_page, tr("記録"))
        self.manage_page = QWidget()
        self.manage_tab = self.tabs.addTab(self.manage_page, tr("管理"))
        b.addWidget(self.tabs, 1)
        b = QVBoxLayout(self.view_part.work_area)
        b.setContentsMargins(0, 0, 0, 0)

        # Recording: one row (it wraps in a narrow dock), 連続・並べる under 「連続記録 ▾」.
        self.modes_part.record_button = emphasize(self._button(tr("クリック記録"), tr("クリック地点にこの画像の観測を記録（R）"), self.modes_part.record_pressed,
                                                               checkable=True))
        # 「1 点」 in the box, what each takes in its list (as narrow as that: the recording row stays one line).
        self.modes_part.points_select = ShortCombo()
        for n, label in POINT_CHOICES:
            self.modes_part.points_select.addItem(tr(label), n)
        self.modes_part.points_select.setToolTip(tr("記録のクリック数（L で切り替え）\n"
                                                    "1 点: 位置\n"
                                                    "2 点: 後端 → 前端（船首・機首）で中心・長さ・向き\n"
                                                    "3 点: さらに片側の側面（舷側）で幅。左右は同じ幅\n"
                                                    "4 点: さらに両側の側面で幅"))
        self.modes_part.points_select.setCurrentIndex(max(0, self.map_input_part.points - 1))
        self.modes_part.points_select.currentIndexChanged.connect(lambda _i: self.modes_part.set_points(self.modes_part.points_select.currentData()))
        # 不可範囲 (tsudo 2026-11-19): a part of the image under cloud, haze…; the things there are 「不可」, not 消失.
        # (確認範囲 went on 2026-12-05: an image whose 担当 is 完了 was looked over as a whole.)
        self.modes_part.unseen_area_button = self._button(tr("不可範囲"), tr("雲などで判読不可の範囲を記録（K）\n地図のクリックで頂点、ダブルクリック・右クリック・最初の頂点で閉じる\n"
                                                                 "中の前後の画像の対象物は「不可」として記録。消失にはしない"),
                                                          self.modes_part.set_area_mode, checkable=True)
        # Many alike things (ui/obs_many.py): put down as the 見本, under 「連続記録 ▾」 (its menu takes the mode off, as Esc does).
        self.modes_part.many_button = MenuToolButton()
        self.modes_part.many_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.modes_part.many_menu = QMenu(self.modes_part.many_button)
        self.modes_part.many_menu.setToolTipsVisible(True)
        self.modes_part.many_button.setMenu(self.modes_part.many_menu)
        self.modes_part.stamp_button = self.modes_part.many_menu.addAction(tr("連続: 見本と同じものを続けて記録（S）"))
        self.modes_part.stamp_button.setToolTip(tr("見本と同じものを続けて記録（S）\n"
                                                   "ダブルクリック: 見本と同じ向きで記録\n"
                                                   "押してドラッグ: ドラッグした方へ向けて記録\n"
                                                   "Backspace: 1 つ取り消し"))
        self.modes_part.row_button = self.modes_part.many_menu.addAction(tr("並べる: 列・格子に並べて記録（G）"))
        self.modes_part.row_button.setToolTip(tr("見本と同じものを列・格子に並べて記録（G）\n"
                                                 "列の両端（格子はさらに最後の列の始め）をクリックし、数を合わせて Enter"))
        for action, mode in ((self.modes_part.stamp_button, "stamp"), (self.modes_part.row_button, "row")):
            action.setCheckable(True)
            action.toggled.connect(lambda on, m=mode: self.modes_part.set_many_mode(m if on else ""))
        self.modes_part.render_many_button()
        row = FlowLayout()
        row.setContentsMargins(0, 0, 0, 0)
        for w in (self.modes_part.record_button, self.modes_part.points_select, self.modes_part.unseen_area_button, self.modes_part.many_button):
            row.addWidget(w)
        b.addLayout(row)
        # What was there before: carried over or gone, all at once (those in a 不可範囲 on a line of their own).
        row = QHBoxLayout()
        self.view_part.carry_label = QLabel()
        # Its notes (「（範囲外 2 件）」「・選択 2 件」「（画像の欠けの…）」) wrap rather than widen a narrow dock.
        self.view_part.carry_label.setWordWrap(True)
        self.view_part.carry_all_button = self._button(tr("すべて継続"), tr("前後の画像の対象物（白抜きの印）を、この画像でも継続として一括記録。不可範囲内のものは除く"),
                                                       self.records_part.carry_all)
        emphasize(self.view_part.carry_all_button, LIGHT)
        self.view_part.absent_all_button = self._button(tr("すべて消失"), tr("前後の画像の対象物（白抜きの印）を、この画像での消失として一括記録。不可範囲内のものは除く"),
                                                        self.records_part.absent_all)
        # 自動位置補正 (tsudo 2026-12-05): the image moved under the things of the images before (ui/obs_dock/lineup.py).
        self.view_part.lineup_button = self._button(tr("自動位置補正"), tr(
            "この画像のずれを推定して位置ずらし（画像と AI 結果を動かす。継続の記録は動かさない）\n"
            "補正基準: 前後の画像の対象物と AI 結果の並び → 前の画像の模様 → 背景地図（写真・地図の輪郭）\n"
            "戻すにはメッセージの「元に戻す」"), self.lineup_part.auto_lineup)
        self.view_part.unseen_inside_button = self._button("", tr("不可範囲内で記録のない前後の画像の対象物を、この画像で「不可」として一括記録"),
                                                           self.records_part.mark_unseen)
        row.addWidget(self.view_part.carry_label, 1)
        row.addWidget(self.view_part.carry_all_button)
        row.addWidget(self.view_part.absent_all_button)
        row.addWidget(self.view_part.lineup_button)
        b.addLayout(row)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.view_part.unseen_inside_button)
        b.addLayout(row)
        # The image's AI results (tsudo 2026-12-24, ui/obs_dock/ai.py): matched to those things, or new ones.
        self.ai_part.ai_box = QWidget()
        row = QHBoxLayout(self.ai_part.ai_box)
        row.setContentsMargins(0, 0, 0, 0)
        self.ai_part.ai_label = QLabel()
        self.ai_part.ai_label.setWordWrap(True)
        self.ai_part.ai_record_button = emphasize(self._button(tr("新規を記録"), "", lambda: self.ai_part.record_new()), LIGHT)
        self.ai_part.ai_button = MenuToolButton()
        self.ai_part.ai_button.setText(tr("AI"))
        self.ai_part.ai_button.setToolTip(tr("AI の結果の取得し直し・確信度の下限・一致の一括継続・要確認・追加学習"))
        self.ai_part.ai_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.ai_part.ai_menu = QMenu(self.ai_part.ai_button)
        self.ai_part.ai_button.setMenu(self.ai_part.ai_menu)
        self.ai_part.build_ai_menu()
        row.addWidget(self.ai_part.ai_label, 1)
        row.addWidget(self.ai_part.ai_record_button)
        row.addWidget(self.ai_part.ai_button)
        self.ai_part.ai_box.hide()
        b.addWidget(self.ai_part.ai_box)
        self.many = ManyPanel(self)
        b.addWidget(self.many)

        # A 不可範囲.
        self.map_input_part.area_form = QGroupBox(tr("不可範囲（雲など）"))
        f = QFormLayout(self.map_input_part.area_form)
        self.map_input_part.area_range = QLabel()
        self.map_input_part.area_range.setWordWrap(True)
        f.addRow(self.map_input_part.area_range)
        actions = QHBoxLayout()
        actions.addWidget(self._button(tr("表示範囲"), tr("地図の表示範囲を範囲に"), self.map_input_part.area_view))
        self.modes_part.area_image_button = self._button(tr("画像の範囲"), tr("画像の範囲全体を範囲に（画像全体が雲のときなど）"), self.map_input_part.area_image)
        actions.addWidget(self.modes_part.area_image_button)
        f.addRow(actions)
        self.map_input_part.area_note = QLineEdit()
        # Why (雲・霞…, `observationVocabulary.unseenReasons`; another may be typed).
        self.map_input_part.area_reason = QComboBox()
        self.map_input_part.area_reason.setEditable(True)
        self.map_input_part.area_reason.setToolTip(tr("不可の理由（一覧にないものは入力）"))
        f.addRow(tr("理由"), self.map_input_part.area_reason)
        # 文章の手伝い (`textAssist`): 「整える」 beside the field, the proposal under it (tsudo 2026-11-19).
        self.map_input_part.area_note_tidy = NoteTidy(self.map_input_part.area_note, self.context.text_assist, self.context.glossary, lambda: "", lambda: "", self)
        f.addRow(tr("備考"), self.map_input_part.area_note_tidy.row())
        # 備考の単語集 (`glossary`): suggestions while typing, and the other spellings found (tsudo 2026-11-17).
        self.map_input_part.area_note_assist = NoteAssist(self.map_input_part.area_note, self.context.glossary, lambda: "", self, self._note_words)
        f.addRow(self.map_input_part.area_note_assist.notice)
        f.addRow(self.map_input_part.area_note_tidy.panel)
        actions = QHBoxLayout()
        self.map_input_part.area_submit_button = self._button(tr("不可範囲を記録（Enter）"), "", self.map_input_part.submit_area)
        actions.addWidget(self.map_input_part.area_submit_button)
        actions.addWidget(self._button(tr("取消（Esc）"), "", lambda: self.modes_part.set_area_mode(False)))
        f.addRow(actions)
        self.map_input_part.area_note.returnPressed.connect(self.map_input_part.submit_area)
        self.map_input_part.area_reason.lineEdit().returnPressed.connect(self.map_input_part.submit_area)
        self.map_input_part.area_form.hide()
        b.addWidget(self.map_input_part.area_form)

        # The record's form: 「基本」 is all a record needs (Enter saves it from there); 「詳細」 and 「可動部」 hold what is
        # recorded more deeply (tsudo 2026-12-01). It opens on 「基本」; a tab's name counts what is filled in it.
        self.form_part.form = QGroupBox()
        form_box = QVBoxLayout(self.form_part.form)
        self.form_part.form_tabs = QTabWidget()
        self.form_part.form_tabs.setObjectName("obsFormTabs")
        self.form_part.form_tabs.setDocumentMode(True)
        self.form_part.basic_page = QWidget()
        f = QFormLayout(self.form_part.basic_page)
        f.setContentsMargins(0, 6, 0, 0)
        self.form_part.detail_page = QWidget()
        fd = QFormLayout(self.form_part.detail_page)
        fd.setContentsMargins(0, 6, 0, 0)
        self.form_part.parts_page = QWidget()
        fp = QVBoxLayout(self.form_part.parts_page)
        fp.setContentsMargins(0, 6, 0, 0)
        self.form_part.form_tabs.addTab(self.form_part.basic_page, tr("基本"))
        self.form_part.form_tabs.addTab(self.form_part.detail_page, tr("詳細"))
        self.form_part.form_tabs.addTab(self.form_part.parts_page, tr("可動部"))
        form_box.addWidget(self.form_part.form_tabs)
        self.form_part.object_label = QLabel(tr("対象物"))
        self.form_part.object_input = QLineEdit()
        self.form_part.object_input.setPlaceholderText(tr("空欄で新規"))
        self.view_part.objects_model = self._completer(self.form_part.object_input)
        self.form_part.object_input.textEdited.connect(lambda _t: self.form_part.object_typed())
        self.form_part.object_input.editingFinished.connect(self.form_part.object_typed)
        f.addRow(self.form_part.object_label, self.form_part.object_input)
        # An other name of a known individual typed: said, with a button for its own name (one click, never by itself).
        self.form_part.member_hint = QWidget()
        hint = QHBoxLayout(self.form_part.member_hint)
        hint.setContentsMargins(0, 0, 0, 0)
        self.form_part.member_hint_label = plain_label(QLabel())
        self.form_part.member_hint_label.setWordWrap(True)
        hint.addWidget(self.form_part.member_hint_label, 1)
        self.form_part.member_hint_button = self._button("", "", self.form_part.use_member_name)
        hint.addWidget(self.form_part.member_hint_button)
        self.form_part.member_hint.hide()
        f.addRow(self.form_part.member_hint)
        # The name typed written another way than a thing's recorded, or one's of another 大分類 (ui/obs_dock/one_thing.py).
        self.one_thing_part.thing_hint = QWidget()
        hint = QHBoxLayout(self.one_thing_part.thing_hint)
        hint.setContentsMargins(0, 0, 0, 0)
        self.one_thing_part.thing_hint_label = plain_label(QLabel())
        self.one_thing_part.thing_hint_label.setWordWrap(True)
        hint.addWidget(self.one_thing_part.thing_hint_label, 1)
        self.one_thing_part.thing_hint_button = self._button("", "", self.one_thing_part.thing_hint_pressed)
        hint.addWidget(self.one_thing_part.thing_hint_button)
        self.one_thing_part.thing_hint.hide()
        f.addRow(self.one_thing_part.thing_hint)
        self.form_part.candidates_box = QWidget()
        self.form_part.candidates_layout = FlowLayout(self.form_part.candidates_box)
        f.addRow(self.form_part.candidates_box)
        # 長さからの候補 (tsudo 2026-12-02): a new record's classes and individuals by the length measured (form.py).
        self.form_part.size_box = QWidget()
        self.form_part.size_box.setObjectName("obsSizeCandidates")
        self.form_part.size_layout = FlowLayout(self.form_part.size_box)
        f.addRow(self.form_part.size_box)
        self.form_part.size_box.hide()
        self.form_part.kind_input = QLineEdit()
        self.form_part.kind_input.setPlaceholderText("船舶 > 支援船 > 〇〇級")
        self.table_part.kinds_model = self._completer(self.form_part.kind_input)
        self.form_part.kind_input.textEdited.connect(lambda _t: self.form_part.kind_changed())
        # 「候補」 after it and the row of the candidates under it (候補の種別, 2026-12-10; ui/obs_dock/kind_candidates.py).
        # The kind and the activity each in a strip of their colour, the field first and its buttons under it (tsudo
        # 2026-12-25: 「どこが活動の選択で分類がどこかわかりにくくなった」; ui/form_section.py).
        self.form_part.kind_section = FormSection(tr("分類"), KIND_HUE)
        self.form_part.activity_section = FormSection(tr("活動"), ACTIVITY_HUE)
        self.kind_candidates_part.init_kind_candidates(self.form_part.kind_section)
        # One row per level (大分類, 種別, 級…), each with its choices and the chosen one pressed.
        self.form_part.kind_path_box = QWidget()
        self.form_part.kind_path_layout = QVBoxLayout(self.form_part.kind_path_box)
        self.form_part.kind_path_layout.setContentsMargins(0, 0, 0, 0)
        self.form_part.kind_levels = KindLevels(hue=KIND_HUE)
        # The individuals' row (form.py) counted in the captions' width: the buttons stay where they are when it comes.
        self.form_part.kind_levels.more_captions = ("個体",)
        self.form_part.kind_levels.chosen.connect(self.form_part.choose_kind)
        self.kind_candidates_part.wire_kind_candidates()
        self.form_part.kind_path_layout.addWidget(self.form_part.kind_levels)
        # 「組織」 above 大分類 (組織で絞る, 2026-12-02; ui/obs_dock/organization.py).
        self.organization_part.init_org_filter()
        self.form_part.kind_section.add(self.form_part.kind_path_box)
        self.form_part.specs_label = plain_label(QLabel())
        self.form_part.specs_label.setWordWrap(True)
        self.form_part.kind_section.add(self.form_part.specs_label)
        f.addRow(self.form_part.kind_section)
        # The activities by heading (ui/obs_dock/activity_rows.py).
        self.form_part.chips_box = ActivityRows(lambda word: (self.form_part.put_activity(word), self.form_part.settle_held()), hue=ACTIVITY_HUE)
        self.form_part.activity_input = QLineEdit()
        self.form_part.activities_model = self._completer(self.form_part.activity_input)
        self.form_part.activity_input.textEdited.connect(lambda _t: self.form_part.render_chips())
        self.form_part.activity_section.set_field(self.form_part.activity_input)
        self.form_part.activity_section.add(self.form_part.chips_box)
        f.addRow(self.form_part.activity_section)
        self.form_part.confidence_select = QComboBox()
        self.form_part.confidence_select.currentIndexChanged.connect(lambda _i: self.form_part.render_confidence())
        f.addRow(tr("確度"), self.form_part.confidence_select)
        # 可動部 (2026-12-01, 作り直し): the plan of the class, its parts' states and angles (ui/obs_dock/parts.py).
        self.movable_part.parts_editor = PartsEditor()
        fp.addWidget(self.movable_part.parts_editor)
        fp.addStretch(1)
        # Its tab is there while the class has parts (the editor hides itself when it has none), its name counts them.
        self.movable_part.parts_editor.on_change = self.form_part.render_form_tabs
        self.movable_part.parts_editor.installEventFilter(self.form_part)
        # 数量 (tsudo 2026-11-24): how many things of the kind this one record stands for (a group not placed one by one).
        self.form_part.quantity_input = QLineEdit()
        self.form_part.quantity_input.setPlaceholderText("1")
        self.form_part.quantity_input.setMaximumWidth(self.fontMetrics().horizontalAdvance("0") * 9)
        self.form_part.quantity_input.setToolTip(tr("この記録 1 件が表す対象物の数（空欄は 1）\n"
                                                    "同じ種別がまとまって並ぶとき（駐車場の車両 30 台など）に、1 つずつ置かずに 1 件で記録"))
        self.form_part.quantity_input.textEdited.connect(lambda _t: self.form_part.render_form_tabs())
        self.form_part.quantity_label = QLabel(tr("数量"))
        self.form_part.quantity_hint = QLabel(tr("空欄は 1。まとめて 1 件で記録するときの数"))
        theme.tint(self.form_part.quantity_hint, "color: #6b7280;")
        # Wrapped: one line of it made the form (and the dock) wider than a narrow dock, its right edge cut off.
        self.form_part.quantity_hint.setWordWrap(True)
        self.form_part.quantity_row = QWidget()
        quantity_line = QHBoxLayout(self.form_part.quantity_row)
        quantity_line.setContentsMargins(0, 0, 0, 0)
        quantity_line.addWidget(self.form_part.quantity_input)
        quantity_line.addWidget(self.form_part.quantity_hint, 1)
        fd.addRow(self.form_part.quantity_label, self.form_part.quantity_row)
        # 建物 (建物台帳 段階 2, 2026-11-29): the building the record is at (ui/obs_dock/building.py).
        self.building_part.init_building()
        self.building_part.building_label = QLabel(tr("建物"))
        self.building_part.building_row = QWidget()
        building_line = QHBoxLayout(self.building_part.building_row)
        building_line.setContentsMargins(0, 0, 0, 0)
        self.building_part.building_text = plain_label(QLabel())
        self.building_part.building_text.setWordWrap(True)
        self.building_part.building_button = MenuToolButton()
        self.building_part.building_button.setText(tr("選択"))
        self.building_part.building_button.setToolTip(tr("近くの建物から選択・解除（格納庫の前の機体など）"))
        self.building_part.building_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.building_part.building_menu = QMenu(self.building_part.building_button)
        self.building_part.building_menu.aboutToShow.connect(self.building_part.fill_building_menu)
        self.building_part.building_button.setMenu(self.building_part.building_menu)
        building_line.addWidget(self.building_part.building_text, 1)
        building_line.addWidget(self.building_part.building_button)
        fd.addRow(self.building_part.building_label, self.building_part.building_row)
        self.building_part.building_label.hide()
        self.building_part.building_row.hide()
        # 組織 (組織台帳, 2026-11-30): the record's organisation at its image's time (ui/obs_dock/organization.py).
        self.organization_part.record_org_label = QLabel(tr("組織"))
        self.organization_part.record_org = OrgField(lambda: self.organization_part.org_ledger(), add_text=tr("この記録だけ…"))
        fd.addRow(self.organization_part.record_org_label, self.organization_part.record_org)
        self.organization_part.record_org_label.hide()
        self.form_part.length_input = QLineEdit()
        self.form_part.length_input.textEdited.connect(lambda _t: (self.form_part.render_measure(), self.form_part.render_candidates(), self.form_part.render_form_tabs()))
        self.form_part.heading_input = QLineEdit()
        self.form_part.heading_input.setToolTip(tr("北から時計回り、後端→前端"))
        self.form_part.heading_input.textEdited.connect(lambda _t: (self.form_part.render_candidates(), self.form_part.render_form_tabs()))
        self.form_part.width_input = QLineEdit()
        self.form_part.width_input.setToolTip(tr("側面から側面まで（向きに直角）"))
        self.form_part.width_input.textEdited.connect(lambda _t: (self.form_part.render_measure(), self.form_part.render_size_candidates(), self.form_part.render_form_tabs()))
        self.form_part.length_label = QLabel(tr("長さ（m）"))
        self.form_part.heading_label = QLabel(tr("向き（°）"))
        self.form_part.width_label = QLabel(tr("幅（m）"))
        fd.addRow(self.form_part.length_label, self.form_part.length_input)
        fd.addRow(self.form_part.width_label, self.form_part.width_input)
        fd.addRow(self.form_part.heading_label, self.form_part.heading_input)
        # The length and width against the class's 全長・全幅 (_render_measure).
        self.form_part.size_note = plain_label(QLabel())
        self.form_part.size_note.setWordWrap(True)
        fd.addRow(self.form_part.size_note)
        # 「地図で測る」 (tsudo 2026-12-02): a thing carried over (or a record) measured on the map, the form staying open.
        self.form_part.measure_button = QToolButton()
        self.form_part.measure_button.setText(tr("地図で測る"))
        self.form_part.measure_button.setToolTip(tr("地図で後端 → 前端 → 側面をクリックして、長さ・幅・向きを入力（M）\n"
                                                    "点数はドックの点数（1 点のときは 3 点）。▼ で点数を選択\n記録の位置は測った中心に移る"))
        self.form_part.measure_button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.form_part.measure_button.clicked.connect(lambda _on=False: self.map_input_part.measure_form())
        measure_menu = QMenu(self.form_part.measure_button)
        for n, label in ((2, tr("2 点（長さ・向き）")), (3, tr("3 点（＋片側面）")), (4, tr("4 点（＋両側面）"))):
            measure_menu.addAction(label, lambda n=n: self.map_input_part.measure_form(n))
        self.form_part.measure_button.setMenu(measure_menu)
        self.form_part.measure_hint = plain_label(QLabel(tr("2〜4 点の記録では地図から入る。手でも入力可能")))
        self.form_part.measure_hint.setWordWrap(True)
        theme.tint(self.form_part.measure_hint, "color: #6b7280;")
        measure_line = QHBoxLayout()
        measure_line.setContentsMargins(0, 0, 0, 0)
        measure_line.addWidget(self.form_part.measure_button)
        measure_line.addWidget(self.form_part.measure_hint, 1)
        fd.addRow(measure_line)
        self.form_part.note_input = QLineEdit()
        self.form_part.note_tidy = NoteTidy(self.form_part.note_input, self.context.text_assist, self.context.glossary, self.form_part.kind_input.text,
                                            lambda: (path_of(self.form_part.kind_input.text()) or [""])[0], self)
        # 項目の提案 (`textAssist.tasks.noteFields`): the fields read from the 備考, for those still empty (tsudo 2026-11-19).
        self.form_part.note_fields = NoteFields(self.form_part.note_input, self.context.text_assist, self.table_part, self)
        f.addRow(tr("備考"), self.form_part.note_tidy.row(self.form_part.note_fields.button))
        # The classification's individuals and their other names are offered too (never pointed out as other spellings).
        self.form_part.note_assist = NoteAssist(self.form_part.note_input, self.context.glossary, lambda: (path_of(self.form_part.kind_input.text()) or [""])[0], self,
                                                self._note_words)
        f.addRow(self.form_part.note_assist.notice)
        f.addRow(self.form_part.note_tidy.panel)
        f.addRow(self.form_part.note_fields.panel)
        # 機密区分 (tsudo 2026-12-23「観測記録にも」, 2026-12-24「詳細の方に」): its image's, to be raised (ui/obs_dock/form.py _fill_level).
        self.form_part.level_label = QLabel(tr("機密区分"))
        self.form_part.level_fields = LevelFields(self, tr("画像の区分を自動で付ける。画像と表の区分より下は選択不可"))
        self.form_part.level_select = self.form_part.level_fields.select
        self.form_part.level_select.setObjectName("obsLevel")
        self.form_part.level_fields.changed.connect(self.form_part.render_form_tabs)
        fd.addRow(self.form_part.level_label, self.form_part.level_select)
        # Its kinds of information (tsudo 2026-12-24「レベルと、営業情報・技術情報・特許の組み合わせ」).
        self.form_part.category_label = QLabel(tr("情報の種類"))
        fd.addRow(self.form_part.category_label, self.form_part.level_fields.checks)
        for w in (self.form_part.level_label, self.form_part.level_select, self.form_part.category_label, self.form_part.level_fields.checks):
            w.hide()
        # 出どころ (2026-11-27): the AI result a record was made from (SOURCE, AI_LAYER…), shown, never typed.
        self.form_part.origin_label = QLabel(tr("出どころ"))
        self.form_part.origin_text = plain_label(QLabel())
        self.form_part.origin_text.setWordWrap(True)
        self.form_part.origin_text.setToolTip(tr("この記録を作った AI の結果（記録を直しても変わらない）"))
        fd.addRow(self.form_part.origin_label, self.form_part.origin_text)
        # What cannot be read (a number, a part's value): said under the tabs, whichever is open.
        self.form_part.measure_note = plain_label(QLabel())
        self.form_part.measure_note.setWordWrap(True)
        theme.tint(self.form_part.measure_note, "color: #b91c1c;")
        self.form_part.measure_note.hide()
        form_box.addWidget(self.form_part.measure_note)
        actions = QHBoxLayout()
        self.form_part.submit_button = self._button(tr("記録（Enter）"), "", lambda: self.form_part.submit(True))
        self.form_part.absent_button = self._button(tr("消失"), tr("この画像での消失（見当たらず）を記録"), lambda: self.form_part.submit(False))
        # 「不可」 (tsudo 2026-11-19): could not be seen in this image (a cloud, a shadow…); ▼ picks why.
        self.form_part.unseen_button = QToolButton()
        self.form_part.unseen_button.setText(tr("不可"))
        self.form_part.unseen_button.setToolTip(tr("雲や影で、この画像では判読不可のこと（不可）を記録。消失にはしない\n▼ で理由を選択"))
        self.form_part.unseen_button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        self.form_part.unseen_menu = QMenu(self.form_part.unseen_button)
        self.form_part.unseen_button.setMenu(self.form_part.unseen_menu)
        self.form_part.unseen_button.clicked.connect(lambda _on=False: self.form_part.submit(False, unseen=self.form_part.unseen_reason()))
        # The much used (ui/emphasis.py): 「記録」 every time, 「消失」「不可」 often; 「削除」 plain.
        emphasize(self.form_part.submit_button)
        emphasize(self.form_part.absent_button, LIGHT)
        emphasize(self.form_part.unseen_button, LIGHT)
        # Less often (a record changed): 「その他 ▾」.
        self.form_part.form_more_button = MenuToolButton()
        self.form_part.form_more_button.setText(tr("その他"))
        self.form_part.form_more_button.setToolTip(tr("この記録の削除・対象物ごと削除・通報"))
        self.form_part.form_more_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.form_part.form_more_menu = QMenu(self.form_part.form_more_button)
        self.form_part.form_more_menu.setToolTipsVisible(True)
        self.form_part.form_more_button.setMenu(self.form_part.form_more_menu)
        self.form_part.delete_button = self.form_part.form_more_menu.addAction(tr("この記録を削除"))
        self.form_part.delete_button.setToolTip(tr("この記録を削除（「管理 ▸ 削除済みも表示」で復元可能）"))
        self.form_part.delete_button.triggered.connect(lambda _on=False: self.form_part.delete_pending())
        # 対象物ごと削除 (tsudo 2026-12-16): a thing recorded by mistake, with its records on the other images (not 消失).
        self.form_part.remove_thing_button = self.form_part.form_more_menu.addAction(tr("対象物ごと削除…"))
        self.form_part.remove_thing_button.setToolTip(tr(THING_REMOVAL_TIP))
        self.form_part.remove_thing_button.triggered.connect(lambda _on=False: self.thing_removal_part.remove_form_thing())
        self.form_part.alert_button = self.form_part.form_more_menu.addAction(tr("この記録を通報文に追加"))
        self.form_part.alert_button.setToolTip(tr("この記録を通報文に追加（通報の条件に合わなくても）"))
        self.form_part.alert_button.triggered.connect(
            lambda _on=False: self.outputs_part.add_to_alerts([self.form_part.pending[2]]) if self.form_part.pending and self.form_part.pending[2] else None)
        for w in (self.form_part.submit_button, self.form_part.absent_button, self.form_part.unseen_button, self._button(tr("取消（Esc）"), "", self.form_part.close_form),
                  self.form_part.form_more_button):
            actions.addWidget(w)
        actions.setStretchFactor(self.form_part.submit_button, 1)
        form_box.addLayout(actions)
        # The rows shown only sometimes (建物, 組織, 長さ・幅・向き, 備考's proposals, 出どころ…) leave no blank while hidden
        # (Qt 5 kept 6 px for each: 42 px above 備考 for a point, 2026-11-30).
        for rows in (f, fd, self.form_part.kind_section.rows, self.form_part.activity_section.rows):
            close_hidden_rows(rows)
        for edit in (self.form_part.object_input, self.form_part.kind_input, self.form_part.activity_input, self.form_part.quantity_input, self.form_part.length_input, self.form_part.width_input,
                     self.form_part.heading_input, self.form_part.note_input):
            edit.returnPressed.connect(lambda: self.form_part.submit(True))
        # Below the list (added after it): the record chosen there opens under it.
        self.form_part.form.hide()

        # 一時的なオフライン作業 (core/offline.py): said while this store's server cannot be reached.
        self.offline_note = QLabel()
        self.offline_note.setWordWrap(True)
        theme.tint(self.offline_note, "QLabel { background: #dbeafe; color: #1e3a8a; padding: 3px; }")
        self.offline_note.hide()
        b.addWidget(self.offline_note)
        offline = getattr(self.context, "offline", None)
        if offline is not None:
            offline.listeners.append(self._offline_changed)
            self.offlineChanged.connect(self.show_offline)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        b.addWidget(self.status)
        # 送信待ち of this store (kept on this computer, core/offline.py): the records not saved and the work kept
        # offline, in the one list of the status bar: sent, opened in the form, or thrown away.
        self.drafts_part.drafts_button = QPushButton()
        theme.tint(self.drafts_part.drafts_button, "QPushButton { color: #b45309; font-weight: bold; }")
        self.drafts_part.drafts_button.setToolTip(tr("まだ送っていない記録を一覧で表示（送信・修正・破棄）"))
        self.drafts_part.drafts_button.clicked.connect(lambda _on=False: self.drafts_part.open_drafts())
        self.drafts_part.drafts_button.hide()
        b.addWidget(self.drafts_part.drafts_button)

        # The list: this image's records only (tsudo 2026-11-18: the 「モノ」 and 「分類」 tabs went; a thing's
        # flow opens below from its row's 「流れ」, and the classes are edited in 「分類体系の編集」).
        # Its heading (a FlowLayout: in a narrow dock 「自分の記録のみ」 goes under it, rather than the dock scrolling sideways).
        self.records_part.class_filter_row = QWidget()
        row = FlowLayout(self.records_part.class_filter_row, spacing=8)
        row.setContentsMargins(0, 0, 0, 0)
        #: How many records the list shows (「この画像 4 件」, of how many when some are left out).
        self.view_part.count_label = plain_label(QLabel())
        theme.tint(self.view_part.count_label, "font-weight: bold;")
        row.addWidget(self.view_part.count_label)
        # 大分類 (a root of the classification) the list shows.
        roots = QWidget()
        line = QHBoxLayout(roots)
        line.setContentsMargins(0, 0, 0, 0)
        self.records_part.root_filter_label = QLabel(tr("大分類"))
        line.addWidget(self.records_part.root_filter_label)
        self.records_part.root_filter = QComboBox()
        self.records_part.root_filter.setToolTip(tr("一覧に表示する大分類"))
        self.records_part.root_filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.records_part.root_filter.activated.connect(lambda _i: self.records_part.filter_root(self.records_part.root_filter.currentData() or None))
        line.addWidget(self.records_part.root_filter)
        self.view_part.class_filter_label = plain_label(QLabel())
        line.addWidget(self.view_part.class_filter_label)
        unfilter = QToolButton()
        unfilter.setText("×")
        unfilter.setToolTip(tr("分類の絞り込みを解除"))
        unfilter.clicked.connect(lambda: self.records_part.filter_root(None))
        line.addWidget(unfilter)
        self.view_part.unfilter_button = unfilter
        row.addWidget(roots)
        # 「この画像」: only one's own records (記録者 is oneself: the 「記録者」 name or the user name).
        self.view_part.mine_only = QCheckBox(tr("自分の記録のみ"))
        self.view_part.mine_only.setToolTip(tr("自分の記録だけを表示"))
        self.view_part.mine_only.toggled.connect(lambda _on: self.view_part.render())
        row.addWidget(self.view_part.mine_only)
        b.addWidget(self.records_part.class_filter_row)
        self.table_part.table = QTableWidget()
        self.table_part.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        # Ctrl / Shift + click chooses several records, for 「一括編集」.
        self.table_part.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table_part.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table_part.table.verticalHeader().hide()
        self.table_part.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table_part.table.horizontalHeader().setStretchLastSection(True)
        self.table_part.table.cellClicked.connect(self.table_part.row_clicked)
        self.table_part.table.cellDoubleClicked.connect(self.table_part.row_double_clicked)
        #: The rows' 「流れ」「継続」「消失」「復元」「削除」, painted in the last column (no widget per row).
        self.table_part.row_buttons = RowButtons(self.table_part.table)
        b.addWidget(self.table_part.table, 1)
        self.table_part.row_actions: list[tuple[Callable, Optional[Callable]]] = []
        #: The record each row stands for (none for a thing carried over or an area), for 「一括編集」.
        self.table_part.row_records: list[list[Observation]] = []
        #: What each row stands for (`o:` a record, `c:` a thing carried over, `a:` a 不可範囲 or 誤検出),
        #: so the rows chosen stay chosen when the list is shown again (a read in a task, a refresh).
        self.table_part.row_keys: list[str] = []
        #: The list shown last (the image), whose chosen rows are chosen again.
        self.view_part.shown_as: Optional[tuple] = None
        self.table_part.bulk_button = self._button(tr("一括編集…"), tr("選んだ記録（Ctrl・Shift + クリックで複数）の種別・活動・確度をまとめて変更"),
                                                   lambda: self.table_part.bulk_edit())
        self.table_part.bulk_button.hide()
        # The rest of what is done with the records chosen: 「その他 ▾」, also the list's right-click.
        self.outputs_part.chosen_more_button = MenuToolButton()
        self.outputs_part.chosen_more_button.setText(tr("その他"))
        self.outputs_part.chosen_more_button.setToolTip(tr("選んだ記録の削除・対象物ごと削除・通報・イベント・参考情報・まとめ（一覧の右クリックでも同じ）"))
        self.outputs_part.chosen_more_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.table_part.chosen_menu = QMenu(self.outputs_part.chosen_more_button)
        self.table_part.chosen_menu.setToolTipsVisible(True)
        self.outputs_part.chosen_more_button.setMenu(self.table_part.chosen_menu)
        self.outputs_part.chosen_more_button.hide()
        self.table_part.remove_chosen_button = self.table_part.chosen_menu.addAction(tr("選んだ記録を削除…（Delete）"))
        self.table_part.remove_chosen_button.setToolTip(tr("選んだ記録（Ctrl・Shift + クリックで複数）をまとめて削除"))
        self.table_part.remove_chosen_button.triggered.connect(lambda _on=False: self.remove_selected())
        # 対象物ごと削除 (tsudo 2026-12-16): the things of the rows chosen, the white ones (前後の画像の対象物) too.
        self.table_part.remove_things_button = self.table_part.chosen_menu.addAction(tr("対象物ごと削除…"))
        self.table_part.remove_things_button.setToolTip(tr("選んだ行の対象物を、ほかの画像の記録も含めてすべて削除（誤って記録したとき。"
                                                           "いたものがいなくなったときは「消失」）"))
        self.table_part.remove_things_button.triggered.connect(lambda _on=False: self.thing_removal_part.remove_chosen_things())
        self.table_part.remove_things_button.setVisible(False)
        delete_key = QShortcut(QKeySequence(QKeySequence.StandardKey.Delete), self.table_part.table)
        delete_key.setContext(Qt.ShortcutContext.WidgetShortcut)
        delete_key.activated.connect(lambda: self.thing_removal_part.delete_key())
        self.table_part.alert_add_button = self.table_part.chosen_menu.addAction(tr("通報に追加"))
        self.table_part.alert_add_button.setToolTip(tr("選んだ記録を通報文に追加（通報の条件に合わなくても）"))
        self.table_part.alert_add_button.triggered.connect(lambda _on=False: self.outputs_part.add_to_alerts())
        self.table_part.event_add_button = self.table_part.chosen_menu.addAction(tr("イベントに追加…"))
        self.table_part.event_add_button.setToolTip(tr("選んだ記録を対応中のイベント（地震対応など）に追加"))
        self.table_part.event_add_button.triggered.connect(lambda _on=False: self.outputs_part.add_to_event())
        # 参考情報 (referenceInfo.links): the records and their things linked to infos, and their infos listed.
        self.outputs_part.reference_submenu = self.table_part.chosen_menu.addMenu(tr("参考情報"))
        self.outputs_part.reference_submenu.setToolTipsVisible(True)
        self.outputs_part.reference_submenu.aboutToShow.connect(lambda: self.outputs_part.fill_reference_menu(self.outputs_part.reference_submenu))
        self.table_part.reference_button = self.outputs_part.reference_submenu.menuAction()
        self.table_part.reference_button.setToolTip(tr("選んだ記録・その対象物を参考情報に紐付ける、紐付けた参考情報を表示"))
        # まとめ (`textAssist.tasks.summary`): a few sentences on the records chosen (tsudo 2026-11-19).
        self.table_part.summary_button = self.table_part.chosen_menu.addAction(tr("要約…"))
        self.table_part.summary_button.setToolTip(tr("選んだ記録を数文にまとめて下書きを作成（この PC の生成 AI）"))
        self.table_part.summary_button.triggered.connect(lambda _on=False: self.table_part.summarize())
        for action in (self.table_part.remove_chosen_button, self.table_part.alert_add_button, self.table_part.event_add_button, self.table_part.reference_button, self.table_part.summary_button):
            action.setVisible(False)
        self.table_part.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table_part.table.customContextMenuRequested.connect(lambda at: self.table_part.chosen_context_menu(self.table_part.table.viewport().mapToGlobal(at)))
        self.table_part.table.itemSelectionChanged.connect(self.table_part.selection_changed)
        chosen = QHBoxLayout()
        chosen.addWidget(self.table_part.bulk_button)
        chosen.addWidget(self.outputs_part.chosen_more_button)
        chosen.addStretch(1)
        # 「ビュー」: the list's columns and the 大分類 shown, kept under a name (per user). The key is the one
        # 「この画像」 had while there were tabs, so the views saved then still apply.
        self.views = ListViews("observations-0", self.table_part.table, {
            "classes": (lambda: list(self.records_part.class_filter) if self.records_part.class_filter else None, self.records_part.set_class_filter),
        }, None, self)
        chosen.addWidget(self.views.button)
        b.addLayout(chosen)
        b.addWidget(self.form_part.form)

        # The flow of the thing whose 「流れ」 was pressed (pressed again, or ×, it closes).
        self.view_part.flow_box = QGroupBox()
        fl = QVBoxLayout(self.view_part.flow_box)
        head = QHBoxLayout()
        self.view_part.flow_summary = plain_label(QLabel())
        self.view_part.flow_summary.setWordWrap(True)
        head.addWidget(self.view_part.flow_summary, 1)
        self.view_part.flow_close = QToolButton()
        self.view_part.flow_close.setText("×")
        self.view_part.flow_close.setToolTip(tr("流れを閉じる"))
        self.view_part.flow_close.clicked.connect(lambda: self.records_part.choose(None))
        head.addWidget(self.view_part.flow_close, 0, Qt.AlignmentFlag.AlignTop)
        self.view_part.flow_strip = FlowStrip()
        self.view_part.steps_table = QTableWidget(0, 4)
        self.view_part.steps_table.setHorizontalHeaderLabels([tr("期間"), tr("活動"), tr("画像"), tr("移動")])
        self.view_part.steps_table.verticalHeader().hide()
        self.view_part.steps_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view_part.steps_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.view_part.steps_table.horizontalHeader().setStretchLastSection(True)
        self.view_part.steps_table.setToolTip(tr("クリックでその画像へ移動して記録の場所を表示。ダブルクリックで記録を編集"))
        self.view_part.steps_table.cellClicked.connect(self.view_part.step_clicked)
        self.view_part.steps_table.cellDoubleClicked.connect(self.view_part.step_double_clicked)
        self.view_part.steps_columns = column_menus("observation-steps", self.view_part.steps_table, self)
        # 可動部の推移 (2026-12-01): the thing's plan as its latest record says it, and its parts along its images
        # (shown when it has some).
        self.view_part.flow_parts_label = plain_label(QLabel())
        theme.tint(self.view_part.flow_parts_label, "font-weight: bold;")
        self.view_part.flow_plan = PlanView(max_height=150, min_height=80)
        self.view_part.flow_plan.hide()
        self.view_part.flow_parts = PartsChart()
        fl.addLayout(head)
        fl.addWidget(self.view_part.flow_strip)
        fl.addWidget(self.view_part.flow_parts_label)
        fl.addWidget(self.view_part.flow_plan)
        fl.addWidget(self.view_part.flow_parts)
        fl.addWidget(self.view_part.steps_table)
        # 「この対象物の詳細」 (ui/fold.py): closed again when another thing is chosen (records.py `choose`).
        self.records_part.flow_more = Fold(tr("この対象物の詳細"))
        more = QFormLayout(self.records_part.flow_more.body)
        more.setContentsMargins(0, 0, 0, 0)
        self.kind_candidates_part.rename_input = QLineEdit()
        self.records_part.rekind_input = QLineEdit()
        self.records_part.rekind_input.setPlaceholderText("船舶 > 支援船 > 〇〇級")
        self.records_part.rekind_input.setCompleter(QCompleter(self.table_part.kinds_model, self.records_part.rekind_input))
        self.records_part.rekind_input.textChanged.connect(lambda _t: self.records_part.render_rekind())
        # The kind's levels as in the form: a click puts the kind in the field (saved with 「名前・種別の変更」).
        self.records_part.rekind_levels = KindLevels()
        self.records_part.rekind_levels.chosen.connect(self.records_part.rekind_chosen)
        self.view_part.merge_select = QComboBox()
        more.addRow(tr("名前"), self.kind_candidates_part.rename_input)
        # A known individual's name: what the classification says of it (別名・諸元), and a way there.
        self.records_part.flow_member = QWidget()
        fm = QHBoxLayout(self.records_part.flow_member)
        fm.setContentsMargins(0, 0, 0, 0)
        self.records_part.flow_member_label = plain_label(QLabel())
        self.records_part.flow_member_label.setWordWrap(True)
        fm.addWidget(self.records_part.flow_member_label, 1)
        self.records_part.flow_member_button = self._button(tr("分類体系で開く"), tr("この個体を「分類体系の編集」で開く（別名・諸元の編集）"), self.records_part.open_flow_member)
        fm.addWidget(self.records_part.flow_member_button)
        more.addRow(tr("既知の個体"), self.records_part.flow_member)
        # 組織 (2026-11-30): the thing's own (所属不明 linked later), else its individual's.
        self.organization_part.flow_org = OrgField(lambda: self.organization_part.org_ledger(), add_tip=tr("この対象物を組織に紐付ける（個体の組織と違うとき・所属不明だった対象物）"))
        more.addRow(tr("組織"), self.organization_part.flow_org)
        more.addRow(tr("種別"), self.records_part.rekind_input)
        more.addRow(self.records_part.rekind_levels)
        # 候補の種別 (2026-12-10): what its records were read as (A か B), one click each to 同定 (ui/obs_dock/kind_candidates.py).
        self.kind_candidates_part.init_flow_candidates(more)
        # 同定 (tsudo 2026-12-05, 判読と同定): a kind changed here is what the thing was found out to be, written back on its
        # records (each keeps its 判読の種別); why (根拠) and how sure (確度) go to the audit log with it (not reviewed).
        self.records_part.identify_basis = QLineEdit()
        self.records_part.identify_basis.setPlaceholderText(tr("例: 光学画像で艦番号を確認"))
        self.records_part.identify_basis.setToolTip(tr("種別を変えたとき、そう分かった根拠（監査ログに残る）"))
        self.records_part.identify_confidence = QComboBox()
        self.records_part.identify_confidence.setToolTip(tr("同定の確度（記録ごとの判読の確度とは別）"))
        more.addRow(tr("同定の根拠"), self.records_part.identify_basis)
        more.addRow(tr("同定の確度"), self.records_part.identify_confidence)
        # 判読と矛盾: records of the thing read as another branch than the kind typed.
        self.records_part.identify_warning = plain_label(QLabel())
        self.records_part.identify_warning.setWordWrap(True)
        theme.tint(self.records_part.identify_warning, "color: #b45309;")
        self.records_part.identify_warning.hide()
        more.addRow(self.records_part.identify_warning)
        more.addRow(tr("同一の対象物として統合"), self.view_part.merge_select)
        actions = QHBoxLayout()
        actions.addWidget(self._button(tr("名前・種別の変更"), tr("この対象物のすべての記録の名前・種別（同定）を上の値に変える。記録ごとの判読の種別はそのまま"),
                                       self.records_part.rename_chosen))
        actions.addWidget(self._button(tr("統合"), tr("この対象物の記録を、選んだ統合先の対象物の記録にする（同じ対象物を別々に記録していたとき）"),
                                       self._merge_chosen))
        actions.addWidget(self._button(tr("範囲へ移動"), tr("この対象物の記録すべての範囲へ地図を移動"), lambda: self.records_part.fit_flow(self.records_part.chosen_flow())))
        self.thing_removal_part.remove_all_button = self._button(tr("対象物ごと削除…"), tr(THING_REMOVAL_TIP), self.records_part.remove_chosen)
        actions.addWidget(self.thing_removal_part.remove_all_button)
        more.addRow(actions)
        self.records_part.flow_more.opened.connect(lambda on: on and self.records_part.render_rekind())
        fl.addWidget(self.records_part.flow_more)
        self.view_part.flow_box.hide()
        b.addWidget(self.view_part.flow_box)
        # The room the list leaves goes here while a record's form is open: the form stays where it opened (form.py _hold_form).
        b.addStretch(0)
        self.form_part.work_layout = b
        self.form_part.form.installEventFilter(self.form_part)

        # 「管理」 (tsudo 2026-12-01; the 「詳細」 fold under the list before): looking back, outputs and settings.
        manage = QVBoxLayout(self.manage_page)
        manage.setContentsMargins(0, 6, 0, 0)
        look = QGroupBox(tr("閲覧"))
        lv = QVBoxLayout(look)
        # 「自分の記録」 (tsudo 2026-11-18: 過去の自分がどの画像のどの観測結果を作ったのかがわかりにくい).
        self.look_only_part.my_records_button = self._button(tr("自分の記録…"), tr("自分の記録を、画像をまたいで一覧で表示。ダブルクリックで画像を開いて記録を編集"),
                                                             lambda: self.records_part.open_my_records())
        # 「分類なしの記録」 (分類の必須化, tsudo 2026-12-24): those kept before a class was required, put right here.
        self.look_only_part.unclassed_button = self._button(tr("分類なしの記録…"), tr("分類が未選択か、分類体系にない種別の記録を、画像をまたいで一覧で表示して、分類を設定"),
                                                            lambda: self.records_part.open_unclassed())
        self.reload_button = self._button(tr("最新を取得"), tr("最新の記録を取得（他の人の記録も）"), self.reload)
        line = FlowLayout()
        line.addWidget(self.look_only_part.my_records_button)
        line.addWidget(self.look_only_part.unclassed_button)
        line.addWidget(self.reload_button)
        lv.addLayout(line)
        self.view_part.deleted_check = QCheckBox(tr("削除済みも表示"))
        self.view_part.deleted_check.setToolTip(tr("削除した記録と不可範囲も一覧と地図に表示（行の「復元」で削除の取り消しが可能）"))
        self.view_part.deleted_check.toggled.connect(lambda _on: self.view_part.render())
        lv.addWidget(self.view_part.deleted_check)
        manage.addWidget(look)
        self.look_only_part.output_box = out = QGroupBox(tr("出力"))
        line = FlowLayout()
        QVBoxLayout(out).addLayout(line)
        line.addWidget(self._button(tr("報告書…"), tr("期間・分類・確度で絞って報告書を作成（保存・印刷）"), self.outputs_part.open_report))
        line.addWidget(self._button(tr("通報…"), tr("通報の条件に合う記録から通報文を作成"), lambda: self.outputs_part.open_alerts()))
        line.addWidget(self._button(tr("書き出し…"), tr("期間・場所・大分類で絞って、CSV か JSON に保存"), lambda: self.outputs_part.open_export()))
        line.addWidget(self._button(tr("レイヤーとして追加"), tr("記録と対象物の流れを、レイヤーとして地図に追加"), self.outputs_part.to_layers))
        manage.addWidget(out)
        setting = QGroupBox(tr("設定"))
        sf = QFormLayout(setting)
        # The name typed, else the user name (USERNAME, tsudo 2026-11-25): shown as it is written on the records.
        self.observer_input = QLineEdit(settings.recorder_shown())
        self.observer_input.setToolTip(tr("記録に付ける名前。既定は Windows のユーザー名。空欄にするとユーザー名に戻る"))
        self.observer_input.editingFinished.connect(self._observer_typed)
        self.look_only_part.observer_label = QLabel(tr("記録者"))
        sf.addRow(self.look_only_part.observer_label, self.observer_input)
        # tsudo 2026-12-25: 「長くなってもボタンがいい人もいるみたいだから、オプションでリストかボタンもできるように」; the list by default.
        self.form_part.kind_list_radio, self.form_part.kind_buttons_radio = QRadioButton(tr("リスト")), QRadioButton(tr("ボタン"))
        self.form_part.kind_list_radio.setToolTip(tr("選択肢が 16 を超える分類の段は、リストから選ぶ（PC ごとに記憶）"))
        self.form_part.kind_buttons_radio.setToolTip(tr("分類の段は、選択肢がいくつあっても折り返してすべてボタンで並べる。多いほどフォームは縦に長くなる。\n"
                                                        "個体は変わらず 24 個までで、残りは「ほか n ▾」から（PC ごとに記憶）"))
        (self.form_part.kind_buttons_radio if obs_prefs.kind_buttons() else self.form_part.kind_list_radio).setChecked(True)
        self.form_part.kind_buttons_radio.toggled.connect(self.form_part.set_kind_buttons)
        self.look_only_part.kind_way = QWidget()
        way = QHBoxLayout(self.look_only_part.kind_way)
        way.setContentsMargins(0, 0, 0, 0)
        way.addWidget(self.form_part.kind_list_radio)
        way.addWidget(self.form_part.kind_buttons_radio)
        way.addStretch(1)
        self.look_only_part.kind_way_label = QLabel(tr("分類の選択肢が多いとき"))
        sf.addRow(self.look_only_part.kind_way_label, self.look_only_part.kind_way)
        # Opt-out (tsudo 2026-12-15: 「表示範囲の観測記録だけを出す方法があってもいいかも」「設定の中にオプトアウトで」).
        self.in_view_part.in_view_check = QCheckBox(tr("一覧は地図の表示範囲の記録だけ"))
        self.in_view_part.in_view_check.setToolTip(tr("オン（最初）のとき、「記録」タブの一覧は地図に見えている範囲の記録・前後の画像の対象物・不可範囲だけを表示し、"
                                                      "地図を動かすと追従。フォームで開いている記録と選んだ行は範囲の外でも残る。\n"
                                                      "前後の画像の対象物が範囲の外にあるときは「範囲内を継続」「範囲内を消失」になり、範囲内の対象物だけを記録。\n"
                                                      "オフのとき、画像全体を表示（PC ごとに記憶）"))
        self.in_view_part.in_view_check.setChecked(obs_prefs.list_in_view())
        self.in_view_part.in_view_check.toggled.connect(self.in_view_part.set_list_in_view)
        sf.addRow(self.in_view_part.in_view_check)
        # Opt-in (tsudo 2026-12-02: 次の観測記録を作るとき、モノの引き継ぎ…をオプトインにしたい): a new record starts empty.
        self.look_only_part.carry_check = QCheckBox(tr("新規の記録は前回の値から始める"))
        self.look_only_part.carry_check.setToolTip(tr("オンのとき、新規の記録は前回記録した種別・活動・確度から始まる（同じ種類を続けて記録するとき）。"
                                                      "確度は、設定ファイルに初期値があればそちらを優先。\n"
                                                      "オフ（最初）は空から始まる。継続・記録の編集・連続記録には関係しない（PC ごとに記憶）"))
        self.look_only_part.carry_check.setChecked(obs_prefs.carry_last_values())
        self.look_only_part.carry_check.toggled.connect(obs_prefs.set_carry_last_values)
        sf.addRow(self.look_only_part.carry_check)
        # Opt-in (tsudo 2026-12-02: 一回確定したら記録モードが外せるオプションがほしい; 置き場所は管理タブ): recording goes on by default.
        self.look_only_part.stop_after_check = QCheckBox(tr("記録したらクリック記録を止める"))
        self.look_only_part.stop_after_check.setToolTip(tr("オンのとき、フォームで記録・継続・更新（Enter）や消失・不可を確定すると「クリック記録」が止まり、"
                                                           "すぐ地図を移動可能。次の記録は R か「クリック記録」で始める。\n"
                                                           "オフ（最初）は止まらずに次の記録を継続可能。連続・並べるの間は止めない（PC ごとに記憶）"))
        self.look_only_part.stop_after_check.setChecked(obs_prefs.stop_after_record())
        self.look_only_part.stop_after_check.toggled.connect(obs_prefs.set_stop_after_record)
        sf.addRow(self.look_only_part.stop_after_check)
        # Opt-out (tsudo 2026-12-05: 完了を記録したら、観測記録の作成モードから抜けるオプション。オプトアウト): on by default.
        self.look_only_part.stop_after_done_check = QCheckBox(tr("担当を完了したらクリック記録を止める"))
        self.look_only_part.stop_after_done_check.setToolTip(tr("オン（最初）のとき、「点検して完了」で担当を完了すると「クリック記録」が止まり、地図の道具に戻る。"
                                                                "次の画像では R か「クリック記録」で始める。\n"
                                                                "オフのとき、完了しても「クリック記録」は続く（PC ごとに記憶）"))
        self.look_only_part.stop_after_done_check.setChecked(obs_prefs.stop_after_done())
        self.look_only_part.stop_after_done_check.toggled.connect(obs_prefs.set_stop_after_done)
        sf.addRow(self.look_only_part.stop_after_done_check)
        self.taxonomy_button = self._button(tr("分類体系の編集…"), tr("分類体系を編集"),
                                            lambda: self.edit_taxonomy and self.edit_taxonomy(self.records_part.class_filter))
        self.clear_button = self._button(tr("この PC の記録を消去…"), tr("この PC の記録と不可範囲を消去（復元不可）"),
                                         lambda: self.records_part.clear_local())
        line = FlowLayout()
        line.addWidget(self.taxonomy_button)
        line.addWidget(self.clear_button)
        sf.addRow(line)
        manage.addWidget(setting)
        manage.addStretch(1)

        # Keys, while the dock has the focus (changeable in Settings ▸ Keyboard Shortcuts).
        key = shortcuts.dock_key
        key(self, "ObsPreviousImage", "観測記録（ドック内）: 前の画像", "PgUp", lambda: self.images_part.step(-1))
        key(self, "ObsNextImage", "観測記録（ドック内）: 次の画像", "PgDown", lambda: self.images_part.step(1))
        key(self, "ObsSubmit", "観測記録（ドック内）: フォームの記録・更新", "Ctrl+Return", self.form_part.submit_key)
        key(self, "ObsSubmitKeypad", "観測記録（ドック内）: フォームの記録・更新（テンキーの Enter）", "Ctrl+Enter", self.form_part.submit_key)
        key(self, "ObsEscape", "観測記録（ドック内）: 取消・終了", "Esc", self.modes_part.escape)
        key(self, "ObsRecord", "観測記録（ドック内）: 記録の開始・終了", "R", self.images_part.toggle_recording)
        key(self, "ObsPoints", "観測記録（ドック内）: 入力点数の切り替え", "L", lambda: self.modes_part.set_points(self.map_input_part.points % 4 + 1))
        key(self, "ObsMeasureForm", "観測記録（ドック内）: フォームの対象物を地図で測る", "M", lambda: self.map_input_part.measure_form())
        key(self, "ObsUnseenArea", "観測記録（ドック内）: 不可範囲（雲など）の記録", "K", lambda: self.modes_part.set_area_mode(not self.map_input_part.area_mode))
        key(self, "ObsMarks", "観測記録（ドック内）: 地図の印の表示・非表示", "H", self.overlay_part.toggle_marks)
        key(self, "ObsStamp", "観測記録（ドック内）: 連続（見本で続けて記録）", "S", lambda: self.modes_part.stamp_button.setChecked(not self.modes_part.stamp_button.isChecked()))
        key(self, "ObsRow", "観測記録（ドック内）: 並べる（見本を列・格子に）", "G", lambda: self.modes_part.row_button.setChecked(not self.modes_part.row_button.isChecked()))
        key(self, "ObsNextFound", "観測記録（ドック内）: AI の次の要確認へ", "N", lambda: self.ai_part.next_found() if self.ai_part.ai_lists() else None)
        key(self, "ObsUndoMany", "観測記録（ドック内）: 連続・並べるの 1 つ取り消し、不可範囲の頂点の 1 点戻し", "Backspace",
            lambda: self.map_input_part.area_undo() if self.map_input_part.area_mode else self.many.undo() if self.many.mode else None)
        key(self, "ObsRowMore", "観測記録（ドック内）: 並べる数を 1 つ増やす", "+", lambda: self.many.step(1))
        key(self, "ObsRowFewer", "観測記録（ドック内）: 並べる数を 1 つ減らす", "-", lambda: self.many.step(-1))
        for n in range(1, 10):
            key(self, f"ObsActivity{n}", f"観測記録（ドック内）: 活動 {n} 番目", str(n), lambda n=n: self.form_part.chip(n))
        for n in range(1, 6):
            key(self, f"ObsCandidate{n}", f"観測記録（ドック内）: 候補 {n} 番目", f"Alt+{n}", lambda n=n: self.form_part.candidate_key(n))

    def reveal(self, widget: QWidget) -> None:
        """A widget just shown scrolled to, the 「記録」 tab in front when it is there (the form, the 連続・並べる panel…)."""
        if self.view_part.work_area.isAncestorOf(widget) and self.tabs.currentIndex() != self.record_tab:
            self.tabs.setCurrentIndex(self.record_tab)
        if widget is self.form_part.form:
            # The record's form: kept where it opens, then scrolled to (form.py _form_shown), after what Qt shows of it
            # later (the rows filled after it opened are shown by a call of its own, queued after this one: so twice).
            QTimer.singleShot(0, lambda: QTimer.singleShot(0, self.form_part.form_shown))
            return
        super().reveal(widget)

    # ---- the stores ----------------------------------------------------

    def observer_shown(self) -> str:
        url = self.store_set.config.url if self.store_set and self.store_set.config else None
        return settings.recorder_name(url)

    def reset_stores(self) -> None:
        """
        The stores of the settings file (again), the local one last (unless
        `localObservations` is false). The store chosen stays chosen while the
        settings file and its stores are the same; another file, or other
        stores in it, choose its first store (the local one only when there is no other).
        """
        c = self.context
        try:
            self.sets = [self.exercise_store] if self.exercise_store is not None else store_sets(
                c.config.observation_stores, c.config.observation_vocabulary, c.gpkg, c.esri, local=c.config.local_observations)
        except Exception as error:  # noqa: BLE001 (the local GeoPackage could not be opened)
            self.sets = []
            self.show_status(self.tr("保存先の準備に失敗: {e}").format(e=error_text(error)))
        self.books = {}
        self._after_read = {}
        read = (c.source, tuple((s.label, s.config.url if s.config else None) for s in self.sets))
        same, self._stores_read = read == self._stores_read, read
        was = self.store_select.currentText()
        self.store_select.blockSignals(True)
        self.store_select.clear()
        for s in self.sets:
            self.store_select.addItem(s.label)
        i = self.store_select.findText(was) if same else -1
        self.store_select.setCurrentIndex(i if i >= 0 else 0)
        self.store_select.blockSignals(False)
        self.store_select.setVisible(len(self.sets) > 1)
        self._show_observer()
        self._store_chosen(self.store_select.currentIndex())
        self.images_part.fill_satellite_input()

    def use_store(self, store: Optional[StoreSet]) -> None:
        """
        判読の練習: records go to `store` alone while an exercise runs (a store of their own, read afresh); None: the
        settings file's stores again, the one chosen before the exercise chosen again.
        """
        if store is not None and self.exercise_store is None:
            self._store_before = self.store_select.currentText()
        self.form_part.close_form()
        self.modes_part.clear_points()
        self.exercise_store = store
        self.reset_stores()
        if store is None and self._store_before:
            i = self.store_select.findText(self._store_before)
            self._store_before = ""
            if i >= 0 and i != self.store_select.currentIndex():
                self.store_select.setCurrentIndex(i)

    def _book_of(self, s: StoreSet) -> ObservationBook:
        book = self.books.get(s.label)
        if book is None:
            # Who records is read here (QgsSettings, the authentication database), never in a task.
            book = ObservationBook(s.records, s.areas, s.taxonomy, s.vocabulary, observer=lambda: self._observer_cache,
                                   prefs=obs_prefs.SettingsPrefs(), say=self.said.emit,
                                   drafts=OutboxDrafts(self.context.offline))
            book.holds_image = self.ownership_part.holds_image
            book.log = lambda text, label=s.label: log_line(f"{label}: {text}")
            book.image_levels = lambda ids: image_levels(self.context.esri(), self.context.config.image_catalogs, ids)
            self.books[s.label] = book
        return book

    def _store_picked(self, index: int) -> None:
        """
        Another store chosen in the dock: something typed in the form is asked
        about first (操作性点検の再検証 R6, tsudo 2026-11-23); 入力に戻る: the
        store stays as it was.
        """
        if index != self._store_index and 0 <= index < len(self.sets) and not self.images_part.let_form_go(
                self.tr("保存先を「{s}」に切り替える").format(s=self.sets[index].label)):
            self.store_select.blockSignals(True)
            self.store_select.setCurrentIndex(self._store_index)
            self.store_select.blockSignals(False)
            return
        self._store_chosen(index)

    def _store_chosen(self, index: int) -> None:
        self._store_index = index
        if not (0 <= index < len(self.sets)):
            self.book = self.store_set = None
            self.view_part.render()
            return
        self.form_part.close_form()
        if self.many.mode:
            self.modes_part.set_many_mode("")
        self.many.reset()
        self.store_set = self.sets[index]
        self._observer_cache = self.observer_shown()
        self.book = self._book_of(self.store_set)
        # A quiet read of the store before, still reading, does not hold back this one's (it never tells it ended).
        self._refreshing = self._refresh_again = False
        minutes = self.store_set.config.refresh_minutes if self.store_set.config is not None else None
        self._refresh_timer.stop()
        if minutes:
            self._refresh_timer.start(int(minutes * 60 * 1000))
        # Shown (and the records read once an image is chosen: render).
        self.images_part.refresh_images()

    def _show_observer(self) -> None:
        """The 「記録者」 box: the name typed, else the user name (another settings file may name another), unless being typed in."""
        if not self.observer_input.hasFocus() and self.observer_input.text().strip() != settings.recorder_shown():
            self.observer_input.setText(settings.recorder_shown())

    def _observer_typed(self) -> None:
        recorder_keeper_of(self.context).choose(self.observer_input.text())
        if not self.observer_input.text().strip():
            # Left empty: the user name again.
            self.observer_input.setText(settings.recorder_shown())
        self._observer_cache = self.observer_shown()

    def _recorder_changed(self) -> None:
        self._show_observer()
        if self.store_set is not None:
            self._observer_cache = self.observer_shown()

    def set_observer(self, name: str) -> None:
        self.observer_input.setText(name.strip())
        self._observer_typed()

    def observer(self) -> str:
        return self._observer_cache if self.book else ""

    # ---- doing -----------------------------------------------------------

    def show_status(self, message: str) -> None:
        self.status.setText(message)
        if self.view_part.idle:
            self.view_part.render_idle_note()

    def waiting_ids(self) -> set[str]:
        """The records of this store saved offline and waiting to be sent (marked in the lists and on the map)."""
        ids = getattr(self.book.store, "pending_ids", None) if self.book is not None else None
        try:
            return ids() if callable(ids) else set()
        except Exception:  # noqa: BLE001 (the file of offline work unreadable: nothing marked)
            return set()

    def _offline_changed(self) -> None:
        try:
            self.offlineChanged.emit()  # from any thread
        except RuntimeError:
            pass

    def show_offline(self) -> None:
        tr = self.tr
        store = self.book.store if self.book is not None else None
        down = bool(getattr(store, "offline", False))
        n = len(self.waiting_ids())
        sending = len(self.sending_ids())
        if down:
            self.offline_note.setText(tr("オフラインで作業中（最後に取得した記録を表示）。保存した記録は「送信待ち」（青）に保管し、つながったときに送信")
                                      + (tr("（送信待ち {n} 件）").format(n=n) if n else ""))
        elif n:
            self.offline_note.setText(tr("送信待ちの記録 {n} 件（青）。ステータスバーの「送信待ち」から送信").format(n=n)
                                      + (tr("。送信中 {m} 件").format(m=sending) if sending else ""))
        elif sending:
            self.offline_note.setText(tr("送信中の記録 {n} 件（水色、サーバーの返事待ち）。そのまま記録を継続可能").format(n=sending))
        self.offline_note.setVisible(down or bool(n) or bool(sending))
        if not down:
            # Back online: the images recorded on meanwhile taken (分担), then their 担当 shown to be closed.
            self.ownership_part.back_online()

    def say(self, message: str) -> None:
        if self.book is not None:
            self.book.status = message
        self.show_status(message)

    def _place_records(self, book: ObservationBook) -> None:
        """
        How the open images lie on the map now (read here, on the main thread),
        for the records saved next to say where they are in their image's file
        (PIXEL_X・PIXEL_Y・IMAGE_FILE, saved in a task for a shared store).
        """
        try:
            book.locate = pixel_locator(book.images)
        except Exception:  # noqa: BLE001 (never stops a record: saved without its pixels)
            book.locate = None
        self.prepare_gaps(book)

    def prepare_gaps(self, book: ObservationBook) -> bool:
        """
        How the open images' gaps are read (画像の欠け, qgis_io/image_gaps.py),
        their layers as they lie now (here, on the main thread); True when what
        was read on an image no longer holds (a layer moved, a no-data value changed).
        """
        try:
            looks = self.image_gaps.prepare(book.images)
        except Exception:  # noqa: BLE001 (gaps not read: every thing shown)
            book.read_gaps = None
            return False
        forgot = False
        for image_id, look in looks.items():
            forgot = book.gaps.look(image_id, look) or forgot
        book.gaps.keep_only(list(looks))
        book.read_gaps = self.image_gaps
        return forgot

    # ---- 送信中: shown at once, sent behind the screen (a slow server, tsudo 2026-11-28) ----------

    def holds(self) -> bool:
        """Whether a record confirmed is shown at once and sent behind the screen (a shared store's; a local one is saved at once)."""
        s = self.store_set
        return self.book is not None and s is not None and s.remote

    def hold(self, make: Callable[[ObservationBook], Any]) -> Any:
        """
        A record confirmed (`make`: book.hold_submit, book.hold_carry; several:
        book.hold_unseen): listed and drawn now as 送信中, sent in a task
        (send_held); the Held (a list of them), None (empty) when nothing was held.
        """
        book = self.book
        if book is None:
            return None
        self._place_records(book)
        held = make(book)
        if held:
            self.send_held()
        self.view_part.render()
        self.show_offline()
        return held

    def send_held(self) -> None:
        """Sends what is held, in a task before the reads waiting (those confirmed meanwhile go with the next one)."""
        book = self.book
        if book is None or self.store_set is None or not book.ask_send():
            return
        ran: list = []

        def send(b):
            ran.append(True)
            return b.send_held()

        def ended(message: Optional[str]) -> None:
            # Failed, or never run (cancelled while it waited; another store chosen meanwhile too): a send may be asked
            # for again (else nothing held would be sent any more). Sent again now only when it never ran.
            if message is not None and book.send_ended() and not ran and book is self.book:
                self.send_held()

        self.do(self.tr("記録の送信"), send, after=self._held_sent, failed=lambda _m: self.show_offline(), ended=ended)

    def sending_ids(self) -> set[str]:
        """The records confirmed and not taken by the server yet (送信中: marked in the list and on the map)."""
        return self.book.sending_ids() if self.book is not None else set()

    def _held_sent(self, sent) -> None:
        """
        What was sent: the saved ones checked against the 通報 conditions; the
        first one not saved opened in the form again as it was typed (unless
        another form is open), the rest told and kept, as before.
        """
        self.show_offline()
        self.drafts_part.render_drafts()
        if sent.saved and self.alerts_part.alert_watch() is not None:
            self.alerts_part.check_alerts(sent.saved)
        if not sent.lost:
            return
        again = next((x for x in sent.lost if x[0].form is not None), None)
        if again is not None and self.form_part.pending is None and self.book is not None:
            lon, lat, editing, source, values = again[0].form
            self.book.last_draft_id = again[2]
            # About the image it was recorded on (another may be recorded on by now: its record does not go there).
            rec = again[0].record
            image = next((i for i in self.book.images if i.id == rec.image_id), None) or ObservedImage(
                rec.image_id, rec.image_name, rec.image_time, satellite=rec.satellite, level=rec.level)
            self.form_part.restore_form(lon, lat, editing, source, values, image=image)
            self.refresh(force=True)
        n = len(sent.lost)
        self.iface.messageBar().pushWarning(self.tr("観測記録"), plain_tip(self.tr("記録の保存に失敗。送信待ちに保管: {m}").format(
            m=sent.lost[0][1]) + (self.tr("（{n} 件）").format(n=n) if n > 1 else "")))

    def do(self, description: str, work: Callable[[ObservationBook], Any], after: Optional[Callable[[Any], None]] = None,
           watch: bool = False, failed: Optional[Callable[[str], None]] = None, read: bool = False,
           ended: Optional[Callable[[Optional[str]], None]] = None, changed: Optional[Callable[[Any], bool]] = None) -> Any:
        """
        Runs what changes the book: at once for the local store (its result
        returned), else in a task, one after another (None returned; `after`
        gets the result, `failed` the reason when the task fails, while the
        book is still the one recorded on). `read`: it only reads (the
        records around an image, others' changes…): what saves goes before
        the reads still waiting, in its own order (a slow server: a record
        confirmed does not wait behind them, 2026-11-28). `ended`: told once
        it is over (None, or why it failed), whatever book is recorded on then.
        `changed`: whether a result changed the book (else the dock is not
        drawn again after it: the records around an image asked twice, read
        once; 2026-12-15, about 70 ms of a stopped screen each with 300 records).
        """
        book, s = self.book, self.store_set
        if book is None or s is None:
            return None
        self._place_records(book)
        if watch and self.alerts_part.alert_watch() is not None:
            work, after = self.alerts_part.watching(work, after)
        if not s.remote:
            result = work(book)
            if ended is not None:
                ended(None)
            if after is not None:
                after(result)
            self.view_part.render()
            return result.result if isinstance(result, _Saved) else result
        item = (description, work, after, book, failed, read, ended, changed)
        if read:
            self._queue.append(item)
        else:
            at = next((i for i, x in enumerate(self._queue) if x[5]), len(self._queue))
            self._queue.insert(at, item)
        self._next()
        return None

    def _next(self) -> None:
        if self._running or not self._queue:
            return
        description, work, after, book, failed, _read, ended, changed = self._queue.pop(0)
        self._running = True

        def finish(result=None, message: Optional[str] = None) -> None:
            self._running = False
            if ended is not None:
                ended(message)
            if message is not None:
                self.say(self.tr("{d}に失敗: {m}").format(d=description, m=message))
                if failed is not None and book is self.book:
                    failed(message)
            elif book is self.book and after is not None:
                after(result)
            if book is self.book and (message is not None or changed is None or changed(result)):
                self.view_part.render()
            self._next()

        run_task(description, lambda task: work(book), lambda r: finish(r), lambda m: finish(message=m))

    def run_now(self, description: str, work: Callable[[ObservationBook], Any]) -> Any:
        """
        Runs what changes the book and waits for it (for scripts): at once for
        the local store, else in a task while QGIS keeps answering.
        """
        book, s = self.book, self.store_set
        if book is None or s is None:
            raise RuntimeError("観測記録は使用不可")
        self._place_records(book)
        if not s.remote:
            try:
                return work(book)
            finally:
                self.view_part.render()
        got: dict[str, Any] = {}
        loop = QEventLoop()

        def done(result) -> None:
            got["result"] = result
            loop.quit()

        def failed(message: str) -> None:
            got["error"] = message
            loop.quit()

        run_task(description, lambda task: work(book), done, failed)
        if not got:
            loop.exec()
        self.view_part.render()
        if "error" in got:
            raise RuntimeError(f"{description}に失敗: {got['error']}")
        return got.get("result")

    def report_html(self, options) -> str:
        """The report with its map drawn and its 機密区分 (waits for the map; for scripts)."""
        from .obs_report_dialog import ReportMap

        book = self.book
        # What the report holds (a shared store: asked of it for the period and class).
        self.run_now(self.tr("報告書の記録の取得"), lambda b: b.read_for_report(options))
        selection = book.report_selection(options)
        url: dict[str, Optional[str]] = {}
        if options.map and (selection.records or selection.areas):
            loop = QEventLoop()
            kinds = list(dict.fromkeys([*book.vocabulary.kinds, *(t.path[0] for t in book.taxonomy())]))

            def done(data_url, _image) -> None:
                url["map"] = data_url
                loop.quit()

            # Kept until drawn (its job goes with it).
            drawer = ReportMap(self.canvas, selection.records, selection.areas if options.areas else [], kinds, done, self.say)
            drawer.start()
            if not url:
                loop.exec()
        return marked_report(book.report(options, url.get("map")), report_level(selection, options))

    def api(self) -> ObservationApi:
        """The observations for scripts (plugin.api)."""
        return ObservationApi(lambda: self.book, self.run_now, self.report_html)

    def zone_changed(self) -> None:
        """時刻の表示 changed (日本時間・UTC): the images, records and flows drawn again in it (ui/docks.py)."""
        super().zone_changed()
        self.view_part.render()

    def reload(self) -> None:
        """
        Reads the records again from the store (and which are reported).
        Records not read yet (no image chosen, nothing has asked for them)
        are left until needed.
        """
        book = self.book
        if book is None or (not book.loaded and book.current is None):
            return
        self.read_records()

    def read_records(self, then: Optional[Callable[[], Any]] = None) -> None:
        """Reads the records, areas and classification (one read at a time per store); `then` once read."""
        book = self.book
        if book is None:
            return
        key = id(book)
        if then is not None:
            waiting = self._after_read.setdefault(key, [])
            if then not in waiting:
                waiting.append(then)
        if key in self._reading:
            return
        self._reading.add(key)
        reading = self._reading

        def work(b: ObservationBook):
            try:
                return b.reload()
            finally:
                reading.discard(key)

        def after(_r) -> None:
            self.alerts_part.refresh_reported()
            # A form being typed when QGIS closed half way: kept as a record not saved (tsudo 2026-12-05).
            if book is self.book:
                self.ownership_part.restore_backup()
            for f in self._after_read.pop(key, []):
                f()

        def failed(_message: str) -> None:
            reading.discard(key)
            self._after_read.pop(key, None)

        self.do(self.tr("観測記録の取得"), work, after=after, failed=failed, read=True)

    def read_around(self) -> None:
        """The records around the image recorded now (a shared store), read in a task when not read yet."""
        book = self.book
        if book is None or not book.needs_around() or id(book) in self._reading_around:
            return
        key = id(book)
        reading = self._reading_around
        reading.add(key)

        def work(b: ObservationBook):
            try:
                return b.read_around()
            finally:
                reading.discard(key)

        # (book.read_around says nothing, None, when the records were read already.)
        self.do(self.tr("まわりの記録の取得"), work, failed=lambda _m: reading.discard(key), read=True, changed=read_something)

    def fetch(self, description: str, work: Callable[[ObservationBook], Any], then: Callable[[Any], None],
              failed: Optional[Callable[[str], None]] = None, changed: Optional[Callable[[Any], bool]] = None) -> None:
        """
        Reads what a feature needs of the records (`work(book)`: book.fetch and the like, scope.py) and
        gives it to `then`: at once for the local store, else in a task (`failed` gets the reason when it fails).
        `changed`: as do's.
        """
        if self.book is None:
            if failed is not None:
                failed(self.tr("観測記録の保存先なし"))
            return
        self.do(description, work, after=then, failed=failed, read=True, changed=changed)

    def with_records(self, ids: Sequence[str], then: Callable[[], Any]) -> bool:
        """
        Whether the records of `ids` are here to be used now (book.record): a
        shared store's are asked of it first, as they are now (then `then`
        runs, and False is returned); a local store's once read.
        """
        book = self.book
        ids = tuple(dict.fromkeys(i for i in ids if i))
        if book is None or not ids:
            return True
        if not book.scoped:
            return self.records_ready(then)
        self.fetch(self.tr("観測記録の取得"), lambda b: b.fetch(RecordQuery(ids=ids)), lambda _r: then(), lambda _m: None)
        return False

    def records_ready(self, again: Optional[Callable[[], Any]] = None) -> bool:
        """
        Whether the book is read (the classification, and the records: all of
        the local store's; a shared store's around the image recorded on, the
        rest asked per feature with `fetch`): read only once needed, so the
        first time it is read now. True at once for the local store (read at
        once); else False, and `again` runs once it is read.
        """
        book, s = self.book, self.store_set
        if book is None or s is None or book.loaded:
            return True
        if not s.remote:
            self.read_records()
            return True
        self.read_records(again)
        return False

    def read_now(self) -> Optional[ObservationBook]:
        """The book with its records read, waiting for them when not read yet (scripts, 「CSV で保存」, 「レイヤーとして追加」)."""
        book = self.book
        if book is not None and not book.loaded:
            self.run_now(self.tr("観測記録の取得"), lambda b: b.reload())
            self.alerts_part.refresh_reported()
        return self.book

    #: The least time between two quiet reads on another image (s): flipping through images asks once.
    REFRESH_GAP = 30

    def refresh(self, force: bool = False) -> None:
        """
        Reads quietly what others saved since the last read (an Esri store;
        only the records with a newer 更新日時 when the layer has one). Asked
        on another image (at most every REFRESH_GAP s), after a save that
        found someone else's change, when a record is opened to change, and
        every `refreshMinutes`. A record open in the form that someone else
        changed meanwhile is filled again when nothing was typed yet, else
        told.
        """
        book, s = self.book, self.store_set
        if book is None or s is None or not s.remote or not book.loaded:
            return
        if self._refreshing:
            # One is reading already, maybe from before what this asks for (a change saved just now, a record
            # opened to change): read once more after it, not dropped.
            self._refresh_again = self._refresh_again or force
            return
        if not force and time.monotonic() - self._refreshed_at < self.REFRESH_GAP:
            return
        self._refreshing = True
        self._refresh_again = False
        self._refreshed_at = time.monotonic()

        def finished() -> bool:
            """Whether to read once more (asked while this one read)."""
            self._refreshing = False
            again, self._refresh_again = self._refresh_again, False
            return again and self.book is book

        def done(said) -> None:
            again = finished()
            if said and self.book is book:
                self._editing_changed()  # may read again itself (the form opened again)
            if again and not self._refreshing:
                self.refresh(force=True)

        def failed(_message: str) -> None:
            finished()  # (a later refresh tries again)

        self.do(self.tr("他の人の記録の取得"), lambda b: b.refresh(), after=done, failed=failed, read=True)

    def _editing_changed(self) -> None:
        """The record open in the form, if someone else changed it: filled again (nothing typed yet) or told."""
        if self.form_part.pending is None or self.form_part.pending[2] is None or self.book is None:
            return
        editing = self.form_part.pending[2]
        now = self.book.record(editing.id)
        if now is None or now == editing:
            return
        who = now.updated_by or now.recorded_by or self.tr("他の人")
        if not self.form_part.draft_id and self.form_part.filled is not None and self.form_part.form_values() == self.form_part.filled:
            self.form_part.open_form(now.lon, now.lat, editing=now)
            self.iface.messageBar().pushInfo(self.tr("観測記録"), plain_tip(self.tr("開いている記録を {who} さんが更新。最新の内容を表示").format(who=who)))
        else:
            self.iface.messageBar().pushWarning(self.tr("観測記録"), plain_tip(self.tr(
                "開いている記録を {who} さんが更新。このまま「更新」しても上書きしない（Esc で閉じて開き直すと最新の内容）").format(who=who)))

    def _note_words(self) -> tuple:
        """The known individuals' names and other names for 備考's suggestions (none without a book)."""
        return self.book.note_words() if self.book is not None else ()

    def reload_taxonomy(self) -> None:
        """Reads the classification again from the store (others may have changed it), and the 備考's glossary."""
        self.do(self.tr("分類の取得"), lambda b: b.reload_taxonomy(), read=True)
        self.context.glossary.read(force=True)

    def _merge_chosen(self) -> None:
        flow = self.records_part.chosen_flow()
        into = self.view_part.merge_select.currentData()
        if flow is None or not into:
            return
        other = self.book.flow(into)
        if other is None:
            return
        text = self.tr("「{a}」の記録 {n} 件を「{b}」に統合。元に戻すには 1 件ずつ修正が必要").format(
            a=flow.name, n=len(flow.observations), b=self.view_part.merge_select.currentText())
        both = self.one_thing_part.both_on(flow, other)
        if both:
            text += "\n" + self.tr("両方の記録がある画像が {n} 枚（統合すると、同じ対象物の記録が 1 画像に 2 件。どちらかの削除が必要）").format(n=both)
        if ask_no(self, self.tr("統合"), text, yes=self.tr("統合")):
            self.one_thing_part.merge_things(flow, other)

    def ask_remove(self, records: list[Observation]) -> bool:
        """Asks before deleting the chosen records (取消 by default)."""
        things = len({o.object_id for o in records})
        what = self.tr("選んだ記録 {n} 件（対象物 {m} 件）を削除").format(n=len(records), m=things)
        how = (self.tr("この保存先では完全に消え、復元不可") if self.book.removes_for_good()
               else self.tr("「管理 ▸ 削除済みも表示」で復元可能"))
        return ask_no(self, self.tr("選んだ記録の削除"), what + "\n\n" + how, yes=self.tr("削除"))

    def remove_selected(self, records: Optional[list[Observation]] = None, ask: bool = True) -> Any:
        """Deletes the chosen records (a thing's row: all its records) after asking; what went through and what not is told."""
        book = self.book
        records = self.table_part.selected_records() if records is None else records
        if book is None or not records:
            return None
        if not self.ownership_part.owns(self.ownership_part.image_of_records(records), lambda: self.remove_selected(records, ask), records=records):
            return None
        if ask and not self.ask_remove(records):
            return None
        ids = [o.id for o in records]
        return self.do(self.tr("選んだ記録の削除"), lambda b: b.remove_many(ids))

    def close_down(self) -> None:
        """Called when the plugin unloads."""
        self.overlay_part.dock_closed()
        self.ai_part.follow_ai(None)
        self.ai_part.ai_timer.stop()
        self.modes_part.use_tool(False)
        project = QgsProject.instance()
        self.images_part.withdraw_record_on_action()
        for signal, slot in ((project.layersAdded, self.images_part.layers_changed), (project.layersRemoved, self.images_part.layers_changed),
                             (project.layersWillBeRemoved, self.images_part.image_closing),
                             (project.layerTreeRoot().nameChanged, self.images_part.layer_renamed),
                             (self.iface.currentLayerChanged, self.images_part.layer_chosen), (self.canvas.extentsChanged, self.map_input_part.extent_changed),
                             (self.context.configChanged, self.reset_stores), (self.context.configChanged, self.assignment_bar.reset),
                             (self.context.configChanged, self.review_bar.reset),
                             (self.context.configChanged, self.reference_line.reset),
                             (shift_io.signals().moved, self.images_part.image_lined_up),
                             (pyramid_repair.switching, self.images_part.pyramid_switching),
                             (pyramid_repair.switched, self.images_part.pyramid_switched)):
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        if self._panel_selection is not None and not sip.isdeleted(self._panel_selection):
            try:
                self._panel_selection.currentChanged.disconnect(self.images_part.panel_node_chosen)
            except (TypeError, RuntimeError):
                pass
        self.images_part.lineup_timer.stop()
        self.in_view_part.view_timer.stop()
        self.view_part.gaps_timer.stop()
        # The images' readers let go of (their files closed, whatever still holds the dock).
        self.image_gaps.forget()
        self.images_part.footprints.close()
        if self.outputs_part.alerts is not None:
            try:
                self.context.configChanged.disconnect(self.outputs_part.alerts.reset)
            except (TypeError, RuntimeError):
                pass
            self.outputs_part.alerts.close()
        if self.outputs_part.handover is not None:
            try:
                self.context.configChanged.disconnect(self.outputs_part.handover.reset)
            except (TypeError, RuntimeError):
                pass
            self.outputs_part.handover.close()
        if self.records_part.my_records is not None:
            self.records_part.my_records.close()
        if self.records_part.unclassed is not None:
            self.records_part.unclassed.close()
        if self.outputs_part.parts_board is not None:
            self.outputs_part.parts_board.close()
        scene = self.canvas.scene()
        if scene is not None:
            scene.removeItem(self.overlay)
