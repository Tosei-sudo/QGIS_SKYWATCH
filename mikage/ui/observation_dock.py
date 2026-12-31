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
from qgis.PyQt.QtCore import QEventLoop, QTimer, pyqtSignal
from qgis.PyQt.QtWidgets import (
    QComboBox, QHBoxLayout, QLabel,
    QSizePolicy, QTabWidget, QVBoxLayout, QWidget,
)

from . import theme
from ..core.catalog.api import image_levels
from ..core.obs.api import (
    Observation, ObservationApi, ObservationBook, ObservedImage, OutboxDrafts, RecordQuery, StoreSet, marked_report,
    report_level, store_sets,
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
from . import shortcuts
from .docks import PluginDock, ask_no, plain_label, plain_tip
from .wheel_guard import guard_wheel
from .obs_many import ManyPanel
from .obs_overlay import ObservationOverlay
from .obs_tool import ObservationTool
from .obs_dock.ai import AiPart
from .obs_dock.alerts import AlertsPart
from .obs_dock.images import ImagesPart
from .obs_dock.in_view import InViewPart
from .obs_dock.lineup import LineupPart
from .obs_dock.look_only import LookOnlyPart
from .obs_dock.modes import ModesPart
from .obs_dock.manage import ManagePart
from .obs_dock.map_input import MapInputPart
from .obs_dock.outside import OutsidePart
from .obs_dock.building import BuildingPart
from .obs_dock.organization import OrganizationPart
from .obs_dock.first_confidence import FirstConfidencePart
from .obs_dock.form import FormPart
from .obs_dock.kind_candidates import KindCandidatesPart
from .obs_dock.knowledge import KnowledgePart
from .obs_dock.one_thing import OneThingPart
from .obs_dock.parts import PartsPart
from .obs_dock.records import RecordsPart
from .obs_dock.outputs import OutputsPart
from .obs_dock.table import TablePart
from .obs_dock.thing_removal import ThingRemovalPart
from .obs_dock.doors import DoorsPart
from .obs_dock.drafts import DraftsPart
from .obs_dock.view import ViewPart
from .obs_dock.overlay import OverlayPart
from .obs_dock.ownership import OwnershipPart
from .obs_dock.common import _Saved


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
    #: ナレッジ's port (ui/ports.Ports.knowledge; set by features/knowledge.py), None without it: 「見分け方」 and 「実例に追加」.
    knowledge: Optional[Callable[[], Any]] = None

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
        self.knowledge_part = KnowledgePart(self)
        self.lineup_part = LineupPart(self)
        self.look_only_part = LookOnlyPart(self)
        self.manage_part = ManagePart(self)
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
                                    stepped=self.many.step, closing=self.map_input_part.area_close, rotated=self.map_input_part.map_rotated, can_rotate=self.map_input_part.can_rotate,
                                    nowhere=self.map_input_part.map_nowhere)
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
        self.manage_part.clear_button.setVisible(self.allows("observations.clear"))
        self.manage_part.taxonomy_button.setVisible(self.edit_taxonomy is not None and self.allows("分類体系の編集"))
        self.ai_part.ai_drawn, self.ai_part.ai_kept = -1, None  # whether the AI results can be recorded
        self.look_only_part.render_look_only()
        self.view_part.render()

    # ---- building ------------------------------------------------------

    def _build(self) -> None:
        """
        The widgets, from the top down. Each part builds what is its own (`build_…`, called here only), in this order.
        """
        b = self.body
        self._build_store(b)
        self.images_part.build_image_row(b)
        self._build_image_lines(b)
        self.images_part.build_list_form(b)
        self.images_part.build_missing_rows(b)
        self._build_tabs(b)

        # The 「記録」 tab: recording, the list, and the record or the thing opened from it.
        b = QVBoxLayout(self.view_part.work_area)
        b.setContentsMargins(0, 0, 0, 0)
        self.modes_part.build_record_row(b)
        self.view_part.build_carry_rows(b)
        self.ai_part.build_ai_row(b)
        self.many = ManyPanel(self)
        b.addWidget(self.many)
        self.map_input_part.build_area_form(b)
        self.form_part.build_form()
        self._build_status(b)
        self.drafts_part.build_drafts_button(b)
        self.view_part.build_heading(b)
        self.table_part.build_table(b)
        # The form under the list: the record chosen there opens under it.
        b.addWidget(self.form_part.form)
        self.view_part.build_flow(b)
        # The room the list leaves goes here while a record's form is open: the form stays where it opened (form.py _hold_form).
        b.addStretch(0)
        self.form_part.watch(b)

        self.manage_part.build_tab(self.manage_page)
        self._build_keys()

    def _build_store(self, b: QVBoxLayout) -> None:
        """Where the records are kept."""
        tr = self.tr
        top = QHBoxLayout()
        self.store_select = QComboBox()
        self.store_select.setToolTip(tr("記録の保存先"))
        self.store_select.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.store_select.currentIndexChanged.connect(self._store_picked)
        top.addWidget(self.store_select, 1)
        b.addLayout(top)

    def _build_image_lines(self, b: QVBoxLayout) -> None:
        """What is said of the image under it: 分担, 画像の評価 and 参考情報."""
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

    def _build_tabs(self, b: QVBoxLayout) -> None:
        """「記録」 and 「管理」."""
        tr = self.tr
        record_page = self.view_part.build_record_page()
        # Two tabs (tsudo 2026-12-01): 「記録」, what is done image by image; 「管理」, the rest (looking back, outputs, settings).
        self.tabs = QTabWidget()
        self.tabs.setObjectName("obsTabs")
        self.tabs.setDocumentMode(True)
        self.record_tab = self.tabs.addTab(record_page, tr("記録"))
        self.manage_page = QWidget()
        self.manage_tab = self.tabs.addTab(self.manage_page, tr("管理"))
        b.addWidget(self.tabs, 1)

    def _build_status(self, b: QVBoxLayout) -> None:
        """What is said of the store and of what was done."""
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

    def _build_keys(self) -> None:
        """Keys, while the dock has the focus (changeable in Settings ▸ Keyboard Shortcuts)."""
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
                c.config.observation_stores, c.config.observation_vocabulary, c.gpkg, c.esri, local=c.config.local_observations,
                changes=c.config.data_changes)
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
        if not self.manage_part.observer_input.hasFocus() and self.manage_part.observer_input.text().strip() != settings.recorder_shown():
            self.manage_part.observer_input.setText(settings.recorder_shown())

    def observer_typed(self) -> None:
        recorder_keeper_of(self.context).choose(self.manage_part.observer_input.text())
        if not self.manage_part.observer_input.text().strip():
            # Left empty: the user name again.
            self.manage_part.observer_input.setText(settings.recorder_shown())
        self._observer_cache = self.observer_shown()

    def _recorder_changed(self) -> None:
        self._show_observer()
        if self.store_set is not None:
            self._observer_cache = self.observer_shown()

    def set_observer(self, name: str) -> None:
        self.manage_part.observer_input.setText(name.strip())
        self.observer_typed()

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
            self.offline_note.setText(tr("オフラインで作業中（最後に取得した記録を表示）。保存した記録は「送信待ち」（青）に保管し、接続の回復後に送信")
                                      + (tr("（送信待ち {n} 件）").format(n=n) if n else ""))
        elif n:
            self.offline_note.setText(tr("送信待ちの記録 {n} 件（青）。ステータスバーの「送信待ち」から送信").format(n=n)
                                      + (tr("。送信中 {m} 件").format(m=sending) if sending else ""))
        elif sending:
            self.offline_note.setText(tr("送信中の記録 {n} 件（水色、サーバーの応答待ち）。そのまま記録を継続可能").format(n=sending))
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
        Reads the records again from the store (and which are reported, and who holds the image).
        Records not read yet (no image chosen, nothing has asked for them)
        are left until needed.
        """
        book = self.book
        if book is None or (not book.loaded and book.current is None):
            return
        self.read_records()
        # Who holds the image too: the line under it stayed as read when the image was shown.
        if book.current is not None:
            self.assignment_bar.reload_image(book.current.id)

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
                self._editing_changed()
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
        self.do(self.tr("周辺の記録の取得"), work, failed=lambda _m: reading.discard(key), read=True, changed=read_something)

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
        now = self.book.changed_since(editing)
        if now is None:
            return
        who = now.updated_by or now.recorded_by or self.tr("他の人")
        if not self.form_part.draft_id and self.form_part.filled is not None and self.form_part.form_values() == self.form_part.filled:
            self.form_part.open_form(now.lon, now.lat, editing=now)
            self.iface.messageBar().pushInfo(self.tr("観測記録"), plain_tip(self.tr("開いている記録を {who} さんが更新。最新の内容を表示").format(who=who)))
        else:
            self.iface.messageBar().pushWarning(self.tr("観測記録"), plain_tip(self.tr(
                "開いている記録を {who} さんが更新。このまま「更新」しても上書きしない（Esc で閉じて開き直すと最新の内容）").format(who=who)))

    def note_words(self) -> tuple:
        """The known individuals' names and other names for 備考's suggestions (none without a book)."""
        return self.book.note_words() if self.book is not None else ()

    def reload_taxonomy(self) -> None:
        """Reads the classification again from the store (others may have changed it), and the 備考's glossary."""
        self.do(self.tr("分類の取得"), lambda b: b.reload_taxonomy(), read=True)
        self.context.glossary.read(force=True)

    def ask_remove(self, records: list[Observation]) -> bool:
        """Asks before deleting the chosen records (取消 by default)."""
        things = len({o.object_id for o in records})
        what = self.tr("選択した記録 {n} 件（対象物 {m} 件）を削除").format(n=len(records), m=things)
        how = (self.tr("この保存先では完全に削除され、復元不可") if self.book.removes_for_good()
               else self.tr("「管理 ▸ 削除済みも表示」で復元可能"))
        return ask_no(self, self.tr("選択した記録の削除"), what + "\n\n" + how, yes=self.tr("削除"))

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
        return self.do(self.tr("選択した記録の削除"), lambda b: b.remove_many(ids))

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
