"""
The form of one imaging request (撮像依頼の登録・編集): name, 依頼グループ, category,
period and repeat, priority (five levels, or 1–1000 behind 「詳細」),
the conditions on satellites, and the area: drawn on the map as a box or
a polygon (any shape, concave too), clicked as a point with a size, or
taken from the selected feature (a polygon as it is: every part, its holes).

It stays open beside the map (not modal) so the area can be drawn.

Given `batch` (「レイヤーから取り込み」), the names and areas (and the
管理番号・識別番号 when attributes give them) are the layer's features: the
form then asks only the rest, once for all of them.

Under the area, one line says how often the satellites can take the request
as written (「撮像機会: 今後 14 日で 9 回（最初 11/13 10:32 ISS）」, red when
never; 改修案 7, chances.form_text), counted in the background a moment after
the area, period or conditions change (not for a batch).

Given `draft_host` (the dock's DraftHost) and while the settings give the
task requestDraft a model, the row 「依頼文」 at the top (ui/request_draft.py):
a pasted text made into the fields' proposal; the items taken are tinted
until touched.
"""
from __future__ import annotations

import math
import time
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Callable, Optional

from qgis.core import QgsPointXY, QgsRectangle, QgsVectorLayer
from qgis.gui import QgsMapToolEmitPoint, QgsMapToolExtent
from qgis.PyQt.QtCore import QDate, QEvent, QObject, Qt, QTime, QTimer
from qgis.PyQt.QtWidgets import (
    QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QFrame, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox, QTabWidget, QTimeEdit, QVBoxLayout, QWidget,
)

from ..qgis_io.closing import delete_later
from . import theme
from ..core.request.api import FORM_DAYS, form_span, form_text
from ..core.request.api import conditions_of, from_area, rings_moved
from ..core.request.api import find_passes
from ..core.request.api import Picked, checks_of, picked, summary, unknown
from ..core.request.api import (
    APPROVE, NEEDS_REASON, PLAIN_STATUSES, REJECT, REQUEST_PENDING, REQUEST_REJECTED, REQUEST_RETURNED, SEND_BACK,
    approval_adjusted, approval_text, approvers, changes_text, conditions_changed, coordinates, needs_approval,
)
from ..core.request.api import (
    ACHIEVES, BY_CLOCK, CATEGORIES, REQUEST_KINDS as KINDS, LOOK_SIDES, ORBIT_DIRS, PRIORITY_LEVELS, TIMES_OF_DAY,
    ImagingRequest, clock_minutes, bbox_of, day_bounds, jst_day, level_of, priority_text, repeat_of, repeat_text, shape_text, square_rings,
    too_long_texts,
)
from ..qgis_io import map_tools
from ..qgis_io.geometry import clicked_place, drawn_box, no_click_text, shape_of, shape_rings, shows_nothing, to_wgs84
from ..qgis_io.tasks import run_task
from .catalog_overlay import DrawTool
from .docks import ask_no, plain_label, plain_tip
from .emphasis import emphasize
from .fit import VerticalScroll, fit_text
from .flow_layout import FlowLayout
from .last_inputs import InputMemory
from .plan_overlay import PlanOverlay
from .request_groups import NO_GROUP_TEXT
from .satellite_tree import SatelliteTree

_WEEKDAYS = "月火水木金土日"
#: How long after the last change the chances are counted again (ms).
CHANCE_DELAY_MS = 700
#: 時間帯 「時刻」's first from … to ((hour, minute) each).
DEFAULT_CLOCK = ((10, 0), (14, 0))
#: A field 依頼文から下書き filled, until it is touched.
DRAFTED_STYLE = "background-color: #fef9c3;"


def _optional(low: float, high: float, suffix: str, decimals: int = 1) -> QDoubleSpinBox:
    """A number that may be left out (its lowest value reads 「指定なし」)."""
    box = QDoubleSpinBox()
    box.setRange(low - 1, high)
    box.setDecimals(decimals)
    box.setSpecialValueText("指定なし")
    box.setValue(low - 1)
    box.setSuffix(suffix)
    return box


def _get(box: QDoubleSpinBox) -> Optional[float]:
    return None if box.value() <= box.minimum() else box.value()


def _set(box: QDoubleSpinBox, v: Optional[float]) -> None:
    box.setValue(box.minimum() if v is None else v)


def _words(text: str) -> list:
    return [w.strip() for w in text.replace("、", ",").split(",") if w.strip()]


class _Unmark(QObject):
    """Takes a field's tint off once it is touched (focused, clicked, typed in)."""

    def __init__(self, marked: dict, unmark: Callable, parent):
        super().__init__(parent)
        self.marked = marked
        self.unmark = unmark

    def eventFilter(self, obj, event):  # noqa: N802 (Qt)
        if event.type() in (QEvent.Type.FocusIn, QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress):
            # A spin box's or a date's line edit is touched, not the box: the field it is in.
            w = obj
            while w is not None and w not in self.marked:
                w = w.parent()
            if w is not None:
                self.unmark(w)
        return False


class RequestForm(QDialog):
    """Adds or changes one request; `save(request)` is called with it on 「保存」."""

    def __init__(self, iface, request: ImagingRequest, save: Callable[[ImagingRequest], None],
                 known: Optional[dict] = None, parent=None, satellites: Optional[Callable] = None,
                 batch: Optional[dict] = None, draft_host=None):
        super().__init__(parent or iface.mainWindow())
        fit_text(self)
        #: 「レイヤーから取り込み」: {"items": [(name, rings, 範囲 / 点)], "text": what they are}; None for one request.
        self.batch = batch
        self.iface = iface
        self.canvas = iface.mapCanvas()
        self.request = request
        self.save = save
        self.rings = [list(r) for r in request.rings]
        self._note = ""
        self._closing = False
        self.overlay = PlanOverlay(self.canvas)
        if batch is not None:
            self.setWindowTitle(batch.get("title") or self.tr("レイヤーから取り込み（{n} 件）").format(n=len(batch["items"])))
        else:
            self.setWindowTitle(self.tr("撮像依頼の編集") if request.object_id is not None else self.tr("新しい撮像依頼"))
        self.setModal(False)
        #: The fields 依頼文から下書き filled (their style before), tinted until touched.
        self._marked: dict = {}
        self._unmarker = _Unmark(self._marked, self._unmark, self)
        #: The ledger's names of the 時刻 that its layer lacks (the dock read them with the requests): 「時刻」 not
        #: offered then, rather than refused at the save (tsudo 2026-11-28).
        self.clock_missing = list(getattr(parent, "clock_missing", None) or ())
        #: 撮像依頼の承認制: the groups and the user (who approves, who asks), whether the log is kept, and the log of this
        #: request once read (`show_records`).
        self.approval = dict((known or {}).get("approval") or {})
        self.records: list = []
        self._build(known or {})
        self._fill(request)
        #: 依頼文から下書き (ui/request_draft.py): the row 「依頼文」 at the top, not for a batch.
        self.draft_row = None
        if draft_host is not None and batch is None:
            from .request_draft import RequestDraftRow

            self.draft_row = RequestDraftRow(self, draft_host.context.text_assist, draft_host)
            self._fields.insertRow(0, self.draft_row.label, self.draft_row.widget)
        self._fit()
        self.extent_tool = QgsMapToolExtent(self.canvas)
        self.extent_tool.extentChanged.connect(self._extent_drawn)
        self.point_tool = QgsMapToolEmitPoint(self.canvas)
        self.point_tool.canvasClicked.connect(self._point_clicked)
        # 地図で多角形: a click adds a corner, a double or right click closes it, Esc starts again.
        self.draw_tool = DrawTool(self.canvas, self._polygon_drawn)
        self.finished.connect(self._closed)
        # 撮像機会 (改修案 7): worked out again a moment after the area, period or conditions change.
        self._sats: list = []
        self._chance_task = None
        self._chance_again = False
        self._chance_timer = QTimer(self)
        self._chance_timer.setSingleShot(True)
        self._chance_timer.setInterval(CHANCE_DELAY_MS)
        self._chance_timer.timeout.connect(self._count_chances)
        for signal in (self.start.dateChanged, self.end.dateChanged, self.category.currentTextChanged,
                       self.repeat_kind.currentTextChanged, self.every.valueChanged, self.kind.currentTextChanged,
                       self.look.currentTextChanged, self.orbit.currentTextChanged, self.time_of_day.currentTextChanged,
                       self.clock_from.timeChanged, self.clock_to.timeChanged, self.ona_min.valueChanged, self.ona_max.valueChanged, self.inc_min.valueChanged, self.inc_max.valueChanged,
                       self.resolution.valueChanged, *(b.toggled for b in self.weekdays)):
            signal.connect(self._chances_changed)
        #: The size of a clicked point's area last used (入力の初期値の記憶).
        self.memory = InputMemory("request_form", {"size": self.size})
        self.memory.restore()
        if satellites is None:
            self._no_catalog(self.tr("衛星カタログなし。名前で入力"))
        else:
            self._note = self.tr("衛星カタログを取得中…")
            self._names_changed()
            satellites(self._satellites_read, lambda m: self._no_catalog(self.tr("衛星カタログの取得に失敗: {m}。名前で入力").format(m=m)))
        if batch is not None:
            self._as_batch(batch)

    # --- Building -----------------------------------------------------------------------------

    def _build(self, known: dict) -> None:
        # The fields scroll when the window is shorter than they are (the satellite tree makes the form tall).
        outer = QVBoxLayout(self)
        # Tabs 基本・条件 (tsudo 2026-12-01, 同時に出る UI を減らす, as 観測記録): what to take, when and where on
        # 基本, where it opens; the satellites and the angles on 条件, named 「条件 2」 with how many are set.
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        outer.addWidget(self.tabs, 1)
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 6, 0, 0)
        # As wide as the fields (the satellite tree and the rows of choices widen them after the window opens).
        scroll = VerticalScroll()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(body)
        self.tabs.addTab(scroll, self.tr("基本"))
        self._body = body
        form = QFormLayout()
        self._fields = form
        self._build_basic(form, known)
        self._build_period(form)
        self._build_priority(form, layout)
        self._build_conditions(known)
        self._build_area(known, layout)
        self._build_people(layout, outer)

    def _build_basic(self, form: QFormLayout, known: dict) -> None:
        """基本: what is asked for and where it stands."""
        self.name = QLineEdit()
        form.addRow(self.tr("名前"), self.name)
        numbers = QHBoxLayout()
        self.management_no = QLineEdit()
        self.management_no.setToolTip(self.tr("管理番号（任意の文字。システム向けのファイルにも出力可能）"))
        self.identification_no = QLineEdit()
        self.identification_no.setToolTip(self.tr("識別番号（管理番号とは別の任意の文字。システム向けのファイルにも出力可能）"))
        numbers.addWidget(self.management_no, 1)
        numbers.addWidget(QLabel(self.tr("識別番号")))
        numbers.addWidget(self.identification_no, 1)
        form.addRow(self.tr("管理番号"), numbers)
        # 依頼グループ: one of the table's groups in use (known["groupTable"]), or typed when there is no table.
        self.group = QComboBox()
        self.group.setToolTip(self.tr("だれの依頼か（チーム）。撮像依頼・撮像計画ファイル出力・撮像予定の一覧をチームで絞り込める"))
        self._group_table = bool(known.get("groupTable"))
        if self._group_table:
            # (グループなし is not offered to the people of a group whose requests are approved: 自分のグループで出す)
            if known.get("noGroup", True):
                self.group.addItem(self.tr(NO_GROUP_TEXT), "")
            for name in known.get("groups", []):
                self.group.addItem(name, name)
        else:
            self.group.setEditable(True)
            self.group.addItem("", "")
            for name in known.get("groups", []):
                self.group.addItem(name, name)
            self.group.lineEdit().setPlaceholderText(self.tr("チームなし（チームの表がないので入力）"))
        self.group.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.group.setMinimumContentsLength(16)
        group_row = QHBoxLayout()
        group_row.addWidget(self.group)
        group_row.addStretch(1)
        form.addRow(self.tr("チーム"), group_row)
        row = QHBoxLayout()
        self.category = QComboBox()
        self.category.addItems(CATEGORIES)
        self.category.currentTextChanged.connect(self._category_changed)
        self.achieve = QComboBox()
        self.achieve.addItems(ACHIEVES)
        self.achieve.setToolTip(self.tr("毎回: 対象の日ごとに撮像。期間内1回: 期間内に 1 回撮れれば完了"))
        self.status = QComboBox()
        # 申請中・差し戻し・却下 come with 申請 and 承認 (core/request/approval.py), not chosen here.
        self.status.addItems(PLAIN_STATUSES)
        for w, label in ((self.category, "区分"), (self.achieve, "達成条件"), (self.status, "状態")):
            row.addWidget(QLabel(self.tr(label)))
            row.addWidget(w)
        row.addStretch(1)
        form.addRow(row)
        # 撮像依頼の承認制: where the request stands (申請中, 差し戻し and why…) and what まとめ役 changed.
        self.approval_label = plain_label(QLabel())
        self.approval_label.setWordWrap(True)
        self.approval_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        form.addRow(self.approval_label)
        self.group.currentIndexChanged.connect(lambda _i: self._update_approval())

    def _build_period(self, form: QFormLayout) -> None:
        """期間 and 回数."""
        period = QHBoxLayout()
        self.start = QDateEdit()
        self.end = QDateEdit()
        for d in (self.start, self.end):
            d.setCalendarPopup(True)
            d.setDisplayFormat("yyyy-MM-dd")
        period.addWidget(self.start)
        period.addWidget(QLabel("〜"))
        period.addWidget(self.end)
        period.addWidget(QLabel(self.tr("（日本時間）")))
        period.addStretch(1)
        form.addRow(self.tr("期間"), period)

        self.repeat_row = QWidget()
        repeat = QHBoxLayout(self.repeat_row)
        repeat.setContentsMargins(0, 0, 0, 0)
        self.repeat_kind = QComboBox()
        self.repeat_kind.addItems(["毎日", "曜日", "間隔"])
        self.repeat_kind.currentTextChanged.connect(self._repeat_changed)
        repeat.addWidget(self.repeat_kind)
        self.weekdays = []
        for c in _WEEKDAYS:
            box = QCheckBox(c)
            self.weekdays.append(box)
            repeat.addWidget(box)
        self.every = QSpinBox()
        self.every.setRange(2, 365)
        self.every.setSuffix(self.tr(" 日ごと"))
        repeat.addWidget(self.every)
        repeat.addStretch(1)
        form.addRow(self.tr("繰り返し"), self.repeat_row)
        # 1 日の回数 (tsudo, 2026-11-11: 「n回以上、m回以下」): n shots make the day count, up to m where there is room.
        times = QHBoxLayout()
        self.times_min = QSpinBox()
        self.times_min.setRange(1, 24)
        self.times_min.setSuffix(self.tr(" 回以上"))
        self.times_min.setToolTip(self.tr("その日にこの回数撮れたら達成（別々のパスで）"))
        self.times_max = QSpinBox()
        self.times_max.setRange(0, 24)
        self.times_max.setSpecialValueText(self.tr("下限と同じ"))
        self.times_max.setSuffix(self.tr(" 回以下"))
        self.times_max.setToolTip(self.tr("下限を超える回は、他の依頼を置いたあとの空いた枠で出す。空欄（0）なら下限と同じ回数だけ"))
        self.times_gap = _optional(0, 24, self.tr(" 時間"), 1)
        self.times_gap.setSpecialValueText(self.tr("間隔 1 時間"))
        self.times_gap.setToolTip(self.tr("同じ日の回と回の間の最短の間隔（既定 1 時間: 別のパスになる）"))
        for w, label in ((self.times_min, ""), (self.times_max, "〜"), (self.times_gap, "間隔")):
            if label:
                times.addWidget(QLabel(self.tr(label)))
            times.addWidget(w)
        times.addStretch(1)
        form.addRow(self.tr("1 日の回数"), times)

    def _build_priority(self, form: QFormLayout, layout: QVBoxLayout) -> None:
        """優先度 and what goes with it."""
        prio = QHBoxLayout()
        self.level = QComboBox()
        for name, low, high, value in PRIORITY_LEVELS:
            self.level.addItem(f"{name}（{low}〜{high}）", value)
        self.level.activated.connect(lambda i: self.priority.setValue(self.level.itemData(i)))
        self.detail = QPushButton(self.tr("詳細"))
        self.detail.setCheckable(True)
        self.detail.setToolTip(self.tr("優先度を 1〜1000 の数値で指定（1 ほど高い）"))
        self.priority = QSpinBox()
        self.priority.setRange(1, 1000)
        self.priority.valueChanged.connect(self._priority_changed)
        self.detail.toggled.connect(self.priority.setVisible)
        self.priority_label = QLabel()
        prio.addWidget(self.level)
        prio.addWidget(self.detail)
        prio.addWidget(self.priority)
        prio.addStretch(1)
        form.addRow(self.tr("優先度"), prio)
        form.addRow("", self.priority_label)
        layout.addLayout(form)

    def _build_conditions(self, known: dict) -> None:
        """条件: how it is taken."""
        cond = QWidget()
        cf = QFormLayout(cond)
        cf.setContentsMargins(0, 6, 0, 0)
        kinds = QHBoxLayout()
        self.kind = QComboBox()
        self.kind.addItems(list(KINDS))
        self.look = QComboBox()
        self.look.addItems(LOOK_SIDES)
        self.orbit = QComboBox()
        self.orbit.addItems(ORBIT_DIRS)
        self.time_of_day = QComboBox()
        self.time_of_day.addItems(TIMES_OF_DAY)
        if self.clock_missing:
            item = self.time_of_day.model().item(self.time_of_day.findText(BY_CLOCK))
            if item is not None:
                item.setEnabled(False)
                item.setToolTip(self._no_clock_text())
            self.time_of_day.setToolTip(self._no_clock_text())
        for w, label in ((self.kind, "種別"), (self.look, "観測方向"), (self.orbit, "軌道方向"), (self.time_of_day, "時間帯")):
            kinds.addWidget(QLabel(self.tr(label)))
            kinds.addWidget(w)
        kinds.addStretch(1)
        cf.addRow(kinds)
        # 時間帯 「時刻」: from … to, JST (tsudo 2026-11-26), shown only then.
        self.clock_row = QWidget()
        clock = QHBoxLayout(self.clock_row)
        clock.setContentsMargins(0, 0, 0, 0)
        self.clock_from, self.clock_to = QTimeEdit(QTime(*DEFAULT_CLOCK[0])), QTimeEdit(QTime(*DEFAULT_CLOCK[1]))
        for edit in (self.clock_from, self.clock_to):
            edit.setDisplayFormat("HH:mm")
            edit.setToolTip(self.tr("撮像してよい時刻（日本時間）。パスの時刻がこの間にあるときだけ撮る"))
            edit.timeChanged.connect(self._clock_changed)
        self.clock_note = QLabel()
        clock.addWidget(QLabel(self.tr("時刻（日本時間）")))
        clock.addWidget(self.clock_from)
        clock.addWidget(QLabel("〜"))
        clock.addWidget(self.clock_to)
        clock.addWidget(self.clock_note)
        clock.addStretch(1)
        cf.addRow(self.clock_row)
        self.clock_row.setVisible(False)
        self.time_of_day.currentTextChanged.connect(self._time_of_day_changed)
        # The satellites as in the imaging plan: kind → series → satellite → mode (none checked: any satellite).
        self.tree = SatelliteTree(start_checked=False, whole_satellites=True)
        self.tree.setToolTip(self.tr("チェックなしは衛星を問わない。シリーズ全体なら衛星シリーズ、一部なら衛星（チェック順に優先）、モードの一部ならセンサーモードとして保存"))
        self.tree.changed.connect(self._tree_changed)
        self.tree.tree.setMinimumHeight(170)
        cf.addRow(self.tr("衛星"), self.tree)
        self.picked_label = QLabel()
        self.picked_label.setWordWrap(True)
        self.picked_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.by_hand = QPushButton(self.tr("手入力"))
        self.by_hand.setCheckable(True)
        self.by_hand.setToolTip(self.tr("衛星シリーズ・衛星・センサーモードを名前で直接入力（カンマ区切り）"))
        cf.addRow("", self.picked_label)
        hand_row = QHBoxLayout()
        hand_row.addWidget(self.by_hand)
        hand_row.addStretch(1)
        cf.addRow("", hand_row)
        self.hand = QWidget()
        hf = QFormLayout(self.hand)
        hf.setContentsMargins(0, 0, 0, 0)
        self.series = QLineEdit()
        self.series.setPlaceholderText("、".join(known.get("series", [])[:8]) or self.tr("カンマ区切り"))
        hf.addRow(self.tr("衛星シリーズ"), self.series)
        self.satellites = QLineEdit()
        self.satellites.setPlaceholderText(self.tr("個別に指定する衛星（書いた順に優先、カンマ区切り）"))
        hf.addRow(self.tr("衛星"), self.satellites)
        self.modes = QLineEdit()
        self.modes.setPlaceholderText("、".join(known.get("modes", [])[:8]) or self.tr("センサー・モード（カンマ区切り）"))
        hf.addRow(self.tr("センサー・モード"), self.modes)
        for edit in (self.series, self.satellites, self.modes):
            edit.textChanged.connect(self._names_changed)
            edit.editingFinished.connect(self._names_typed)
        self.hand.setVisible(False)
        self.by_hand.toggled.connect(self.hand.setVisible)
        cf.addRow(self.hand)
        angles = QHBoxLayout()
        self.ona_min, self.ona_max = _optional(0, 89, "°"), _optional(0, 89, "°")
        self.inc_min, self.inc_max = _optional(0, 89, "°"), _optional(0, 89, "°")
        for w, label in ((self.ona_min, "オフナディア角"), (self.ona_max, "〜"), (self.inc_min, "入射角"), (self.inc_max, "〜")):
            angles.addWidget(QLabel(self.tr(label)))
            angles.addWidget(w)
        angles.addStretch(1)
        cf.addRow(angles)
        more = QHBoxLayout()
        self.resolution = _optional(0.01, 1000, " m", 2)
        self.resolution.setToolTip(self.tr("これより細かい分解能の衛星のみ"))
        self.cloud = _optional(0, 100, " %", 0)
        self.cloud.setToolTip(self.tr("光学: 撮像時刻の雲量予報（軌道で詰めない衛星は日中の平均）がどのパスもこの値以上なら出力しない。"
                                 "この値以上のパスは使わない（期間内1回で期限まで 2 日以内は警告付きで出力）"))
        for w, label in ((self.resolution, "分解能"), (self.cloud, "実施しない雲量")):
            more.addWidget(QLabel(self.tr(label)))
            more.addWidget(w)
        more.addStretch(1)
        cf.addRow(more)
        self.systems = QLineEdit()
        self.systems.setPlaceholderText("、".join(known.get("systems", [])) or self.tr("先に試すシステム（カンマ区切り）"))
        cf.addRow(self.tr("優先するシステム"), self.systems)
        cond_note = QLabel(self.tr("空欄・指定なしは問わない"))
        theme.tint(cond_note, "color: palette(placeholder-text);")
        cf.insertRow(0, cond_note)
        cond_scroll = VerticalScroll()
        cond_scroll.setFrameShape(QFrame.Shape.NoFrame)
        cond_scroll.setWidget(cond)
        self._cond_body = cond
        self.tabs.addTab(cond_scroll, self.tr("条件"))
        for combo in (self.kind, self.look, self.orbit, self.time_of_day):
            combo.currentIndexChanged.connect(lambda _i: self._count_conditions())
        for edit in (self.series, self.satellites, self.modes, self.systems):
            edit.textChanged.connect(lambda _t: self._count_conditions())
        for box in (self.ona_min, self.ona_max, self.inc_min, self.inc_max, self.resolution, self.cloud):
            box.valueChanged.connect(lambda _v: self._count_conditions())

    def _build_area(self, known: dict, layout: QVBoxLayout) -> None:
        """範囲."""
        area = QGroupBox(self.tr("範囲"))
        al = QVBoxLayout(area)
        buttons = QHBoxLayout()
        self.box_button = QPushButton(self.tr("地図で矩形"))
        self.box_button.setCheckable(True)
        self.box_button.toggled.connect(lambda on: self._tool(self.extent_tool, on))
        self.polygon_button = QPushButton(self.tr("地図で多角形"))
        self.polygon_button.setCheckable(True)
        self.polygon_button.setToolTip(self.tr("クリックで頂点、ダブルクリックか右クリックで確定（ドラッグなら四角）、Esc でやり直し。凹んだ形もそのまま範囲に"))
        self.polygon_button.toggled.connect(lambda on: self._tool(self.draw_tool, on))
        self.point_button = QPushButton(self.tr("地図で点"))
        self.point_button.setCheckable(True)
        self.point_button.toggled.connect(lambda on: self._tool(self.point_tool, on))
        self.size = QDoubleSpinBox()
        self.size.setRange(0.1, 500)
        self.size.setValue(10)
        self.size.setSuffix(" km")
        self.size.setToolTip(self.tr("点で指定するときの範囲の一辺"))
        self.selected_button = QPushButton(self.tr("選択中の地物"))
        self.selected_button.setToolTip(self.tr("作業中のレイヤーで選択している地物（最初の 1 つ）を範囲に。ポリゴンはその形のまま（すべての部分・穴も）"))
        self.selected_button.clicked.connect(self._from_selection)
        for w in (self.box_button, self.polygon_button, self.point_button, self.size, self.selected_button):
            buttons.addWidget(w)
        buttons.addStretch(1)
        al.addLayout(buttons)
        # The names of the layer's features (or the plan's targets) in a batch: shown as written, never as HTML.
        self.area_label = plain_label(QLabel())
        al.addWidget(self.area_label)
        # 共有の関心地域 (2026-11-24): an area of the named area layer as the request's area, the request linked to it.
        #: The areas (qgis_io/org_areas_io.OrgAreaBook; None without the layer), the area's request saved last.
        self.areas = known.get("areas")
        self.previous: Optional[Callable] = known.get("previous")
        #: The 管理番号 of the area the request is linked to ("" for none).
        self.area_id = ""
        link = FlowLayout()
        self.area_button = QPushButton(self.tr("地域から…"))
        self.area_button.setToolTip(self.tr("地名・共有の関心地域から選んで、その形を範囲に（名前・チーム・優先度も地域のものに。"
                                            "地域とつながり、地域の形が直されたら範囲も合わせる）"))
        self.area_button.clicked.connect(lambda _on=False: self.choose_area())
        self.link_label = plain_label(QLabel())
        self.follow_check = QCheckBox(self.tr("地域の形に合わせる"))
        self.follow_check.setToolTip(self.tr("地域の形が直されたら、この依頼の範囲も合わせる（範囲を手で変えると外れる。"
                                             "入れ直すと範囲を地域の今の形にする）"))
        self.follow_check.clicked.connect(self._follow_clicked)
        self.previous_button = QPushButton(self.tr("前回と同じ条件"))
        self.previous_button.clicked.connect(lambda _on=False: self.same_as_before())
        self.unlink_button = QPushButton(self.tr("紐付けを解除"))
        self.unlink_button.setToolTip(self.tr("地域との紐付けを外す（範囲はそのまま）"))
        self.unlink_button.clicked.connect(lambda _on=False: self.set_link("", False))
        for w in (self.area_button, self.link_label, self.follow_check, self.previous_button, self.unlink_button):
            link.addWidget(w)
        self.link_row = QWidget()
        self.link_row.setLayout(link)
        self.area_button.setVisible(self.areas is not None)
        self.link_row.setVisible(self.areas is not None)
        al.addWidget(self.link_row)
        # 撮像機会 (改修案 7): how often the satellites can take it as written, counted in the background; red when never.
        self.chances_label = plain_label(QLabel())
        self.chances_label.setWordWrap(True)
        self.chances_label.setToolTip(self.tr("現在の範囲・期間・条件で通る衛星のパス（今後 {d} 日まで、雲は見ない）。"
                                              "定点は繰り返しの日だけ数える").format(d=FORM_DAYS))
        self.chances_label.setVisible(False)
        al.addWidget(self.chances_label)
        layout.addWidget(area)

    def _build_people(self, layout: QVBoxLayout, outer: QVBoxLayout) -> None:
        """Who asks, and the buttons."""
        people = QFormLayout()
        self.requester = QLineEdit()
        people.addRow(self.tr("依頼者"), self.requester)
        self.note = QPlainTextEdit()
        self.note.setFixedHeight(54)
        people.addRow(self.tr("メモ"), self.note)
        layout.addLayout(people)
        layout.addStretch(1)
        self.message = plain_label(QLabel())
        theme.tint(self.message, "color: #b91c1c")
        self.message.setWordWrap(True)
        outer.addWidget(self.message)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.save_button = box.button(QDialogButtonBox.StandardButton.Save)
        self.save_button.setText(self.tr("保存"))
        emphasize(self.save_button)
        box.button(QDialogButtonBox.StandardButton.Cancel).setText(self.tr("閉じる"))
        box.accepted.connect(self._save_clicked)
        box.rejected.connect(self.reject)
        # まとめ役 on a request waiting (申請中・差し戻し): 承認 (with what they changed), 差し戻し… and 却下… with a reason.
        self.decision_buttons = {}
        for decision, text, tip in ((APPROVE, "承認", "直した内容で承認し、有効にする（撮像計画ファイルに出る）"),
                                    (SEND_BACK, "差し戻し…", "理由をつけて申請者に戻す（申請者が直して出し直す）"),
                                    (REJECT, "却下…", "理由をつけて却下する（終わり。行は残る）")):
            b = box.addButton(self.tr(text), QDialogButtonBox.ButtonRole.ActionRole)
            b.setToolTip(self.tr(tip))
            b.clicked.connect(lambda _on=False, d=decision: self.decide(d))
            b.setVisible(False)
            self.decision_buttons[decision] = b
        outer.addWidget(box)

    def _fill(self, r: ImagingRequest) -> None:
        self.name.setText(r.name)
        self.category.setCurrentText(r.category)
        self.achieve.setCurrentText(r.achieve)
        if self.status.findText(r.status) < 0:
            self.status.addItem(r.status)
        self.status.setCurrentText(r.status)
        today = jst_day(datetime.now().timestamp() * 1000)
        first = jst_day(r.start) if math.isfinite(r.start) else today
        last = jst_day(r.end) if math.isfinite(r.end) else today + timedelta(days=7)
        self.start.setDate(QDate(first.year, first.month, first.day))
        self.end.setDate(QDate(last.year, last.month, last.day))
        rep = repeat_of(r.repeat)
        self.repeat_kind.setCurrentText(rep.kind)
        for i, box in enumerate(self.weekdays):
            box.setChecked(i in rep.weekdays)
        self.every.setValue(max(2, rep.every))
        self.times_min.setValue(max(1, int(r.times_min or 1)))
        self.times_max.setValue(int(r.times_max or 0))
        _set(self.times_gap, r.times_gap)
        self.priority.setValue(r.priority)
        detailed = r.priority not in [v for *_, v in PRIORITY_LEVELS]
        self.detail.setChecked(detailed)
        self.priority.setVisible(detailed)
        self.kind.setCurrentText(r.kind)
        self.look.setCurrentText(r.look_side)
        self.orbit.setCurrentText(r.orbit_dir)
        self.time_of_day.setCurrentText(r.time_of_day)
        w = r.window
        for edit, minutes, default in ((self.clock_from, w[0] if w else None, DEFAULT_CLOCK[0]),
                                       (self.clock_to, w[1] if w else None, DEFAULT_CLOCK[1])):
            # 24:00 (a day's end) as the last minute.
            edit.setTime(QTime(min(minutes, 1439) // 60, min(minutes, 1439) % 60) if minutes is not None else QTime(*default))
        self._time_of_day_changed(self.time_of_day.currentText())
        self.series.setText(",".join(r.series))
        self.satellites.setText(",".join(r.satellites))
        self.modes.setText(",".join(r.modes))
        _set(self.ona_min, r.off_nadir_min)
        _set(self.ona_max, r.off_nadir_max)
        _set(self.inc_min, r.incidence_min)
        _set(self.inc_max, r.incidence_max)
        _set(self.resolution, r.resolution)
        _set(self.cloud, r.cloud_no_go)
        self.systems.setText(",".join(r.systems))
        self.management_no.setText(r.management_no)
        self.identification_no.setText(r.identification_no)
        self._set_group(r.group)
        self.requester.setText(r.requester)
        self.note.setPlainText(r.note)
        self.shape_kind = r.shape_kind
        self.set_link(r.named_area_id, r.area_follow)
        self._names_typed()
        self._category_changed(r.category)
        self._repeat_changed(rep.kind)
        self._priority_changed(r.priority)
        self._area_changed()
        self._count_conditions()
        self._update_approval()

    # --- 撮像依頼の承認制 -------------------------------------------------------------------------

    def _approval_groups(self) -> list:
        return list(self.approval.get("groups") or [])

    def needs_approval(self) -> bool:
        """Whether the request (in the group chosen) is approved by a まとめ役."""
        return bool(self.approval) and needs_approval(self._approval_groups(), self.group_value())

    def coordinating(self) -> bool:
        """Whether the user is a まとめ役 of the request's group (or of one above)."""
        return bool(self.approval) and coordinates(self._approval_groups(), self.group_value(), self.approval.get("user", ""))

    def _update_approval(self) -> None:
        """The save button's words, the まとめ役's buttons and the line telling where the request stands."""
        if not hasattr(self, "save_button"):
            return
        r = self.request
        new = r.object_id is None or self.batch is not None
        needs, coord = self.needs_approval(), self.coordinating()
        asking = needs and not coord and (new or r.status in (REQUEST_PENDING, REQUEST_RETURNED, "停止", "完了"))
        self.save_button.setText(self.tr("申請") if asking else self.tr("保存"))
        self.save_button.setToolTip(self.tr("まとめ役の承認を申請（承認されるまで撮像計画ファイルに出ない）") if asking else "")
        waiting = not new and coord and r.status in (REQUEST_PENDING, REQUEST_RETURNED)
        for decision, b in self.decision_buttons.items():
            b.setVisible(waiting)
            needs_log = decision in NEEDS_REASON and not self.approval.get("log")
            b.setEnabled(not needs_log)
            if needs_log:
                b.setToolTip(self.tr("承認の記録の表がないので理由は保存不可（管理者に連絡: requestStores[].approvals）"))
        rejected = not new and needs and not coord and r.status == REQUEST_REJECTED
        self.save_button.setEnabled(not rejected)
        lines = []
        if not new:
            text = approval_text(r, self.records)
            if text:
                lines.append(text)
        if needs:
            above = approvers(self._approval_groups(), self.group_value())
            if coord:
                lines.append(self.tr("あなたはこのチームのまとめ役（保存するとそのまま有効）") if new
                             else self.tr("あなたはこのチームのまとめ役"))
            elif new:
                lines.append(self.tr("申請すると「申請中」になり、まとめ役（{g}）が承認すると有効").format(g="・".join(above)))
            elif rejected:
                lines.append(self.tr("却下された依頼は編集不可（新しく依頼する）"))
            if not coord and not new:
                adjusted = approval_adjusted(r, self.records)
                if adjusted:
                    lines.append(self.tr("まとめ役が直した項目: {c}").format(c=changes_text(adjusted)))
        self.approval_label.setText("\n".join(lines))
        self.approval_label.setVisible(bool(lines))
        color = {REQUEST_PENDING: "#b45309", REQUEST_RETURNED: "#b91c1c", REQUEST_REJECTED: "#7f1d1d"}.get(r.status, "#374151")
        theme.tint(self.approval_label, f"color: {color}")

    def show_records(self, records: list) -> None:
        """The log of this request (newest first), read after the form opened."""
        self.records = list(records)
        self._update_approval()

    def ask_reason(self, decision: str) -> Optional[str]:
        """The reason of a 差し戻し or 却下 (shown to the 申請者); None when not given."""
        from qgis.PyQt.QtWidgets import QInputDialog

        text, ok = QInputDialog.getMultiLineText(self, self.tr("{d}の理由").format(d=decision.rstrip("…")),
                                                 self.tr("理由（申請者のフォームと通知に出る）"))
        return text.strip() if ok and text.strip() else None

    def decide(self, decision: str) -> None:
        """承認・差し戻し・却下 by a まとめ役: saved with what the form has (their changes, 調整, go with it)."""
        r = self.value()
        problems = self.problems(r)
        if problems:
            self.message.setText("・".join(problems))
            return
        note = ""
        if decision in NEEDS_REASON:
            note = self.ask_reason(decision)
            if not note:
                self.message.setText(self.tr("{d}の理由を入力").format(d=decision))
                return
        self.message.setText("")
        self.memory.save()
        self.save(r, decision, note)

    def _set_group(self, group: str) -> None:
        """Shows a request's group (one no longer in use, or not in the table, is listed for it)."""
        group = (group or "").strip()
        if not self._group_table:
            self.group.setEditText(group)
            return
        index = next((i for i in range(self.group.count()) if str(self.group.itemData(i) or "").casefold() == group.casefold()), -1)
        if index < 0:
            self.group.addItem(self.tr("{g}（使用停止か、一覧になし）").format(g=group), group)
            index = self.group.count() - 1
        self.group.setCurrentIndex(index)

    def group_value(self) -> str:
        """The group chosen ("" for none)."""
        if self._group_table:
            return str(self.group.currentData() or "").strip()
        return self.group.currentText().strip()

    def _fit(self) -> None:
        """As tall as the fields, but no taller than the screen (the rest scrolls)."""
        want = self._body.sizeHint().expandedTo(self._cond_body.sizeHint())
        screen = self.screen().availableGeometry() if self.screen() else None
        # The fields, the tab bar, the message and the buttons.
        height = want.height() + 110 + self.tabs.tabBar().sizeHint().height()
        if screen is not None:
            height = min(height, int(screen.height() * 0.9))
        self.resize(max(self.sizeHint().width(), want.width() + 40), height)

    # --- Reactions ----------------------------------------------------------------------------

    def _satellites_read(self, sats) -> None:
        if self._closing:
            return
        self.tree.set(list(sats))
        if not self.tree.items():
            self._no_catalog(self.tr("衛星カタログに衛星なし。名前で入力"))
            return
        self._sats = list(sats)
        self._note = ""
        self._names_typed()
        self._chances_changed()

    def _no_catalog(self, text: str) -> None:
        """No satellites to pick from: the names are typed."""
        if self._closing:
            return
        self.tree.setVisible(False)
        self.by_hand.setChecked(True)
        self.by_hand.setVisible(False)
        self._note = text
        self._names_changed()

    def _lists(self) -> Picked:
        return Picked(_words(self.series.text()), _words(self.satellites.text()), _words(self.modes.text()))

    def _names_typed(self) -> None:
        """The names as typed (or as the request has them) shown as checks."""
        names = self._lists()
        listed = self.tree.items()
        if listed:
            self.tree.set_checks(checks_of(listed, names.series, names.satellites, names.modes))
        self._names_changed()

    def _names_changed(self, _text: str = "") -> None:
        names = self._lists()
        lines = [self._note] if self._note else []
        lines.append(self.tr("保存する条件: {s}").format(s=summary(names)))
        listed = self.tree.items()
        if listed:
            odd = unknown(listed, names.series, names.satellites, names.modes)
            odd_names = [*odd.series, *odd.satellites, *odd.modes]
            if odd_names:
                lines.append(self.tr("衛星カタログにない名前（そのまま保存）: {n}").format(n="、".join(odd_names)))
        self.picked_label.setText("\n".join(lines))
        self._chances_changed()

    def _tree_changed(self) -> None:
        """The checks written as the request's series, satellites and modes."""
        self._unmark(self.picked_label)
        p = picked(self.tree.items(), self._lists())
        for edit, names in ((self.series, p.series), (self.satellites, p.satellites), (self.modes, p.modes)):
            edit.blockSignals(True)
            edit.setText(",".join(names))
            edit.blockSignals(False)
        self._names_changed()

    def _time_of_day_changed(self, text: str) -> None:
        self.clock_row.setVisible(text == BY_CLOCK)
        self._clock_changed()
        if text == BY_CLOCK and self.clock_missing:
            self.message.setText(self._no_clock_text())

    def _clock_changed(self, *_args) -> None:
        """「日をまたぐ」 when the end comes before the start (22:00 〜 02:00)."""
        past = self.clock_to.time() < self.clock_from.time()
        self.clock_note.setText(self.tr("（翌日まで。日をまたぐ）") if past else "")

    def _category_changed(self, text: str) -> None:
        self.repeat_row.setEnabled(text == "定点")

    def _repeat_changed(self, kind: str) -> None:
        for box in self.weekdays:
            box.setVisible(kind == "曜日")
        self.every.setVisible(kind == "間隔")

    def _priority_changed(self, p: int) -> None:
        name = level_of(p)
        self.level.blockSignals(True)
        self.level.setCurrentIndex(next(i for i, (n, *_) in enumerate(PRIORITY_LEVELS) if n == name))
        self.level.blockSignals(False)
        boost = self.request.boost
        text = priority_text(p)
        if boost:
            text += self.tr("・繰り上げ {b}（現在 {now}）").format(b=boost, now=priority_text(p - boost))
        self.priority_label.setText(text)

    def _tool(self, tool, on: bool) -> None:
        if on:
            for b, t in ((self.box_button, self.extent_tool), (self.polygon_button, self.draw_tool), (self.point_button, self.point_tool)):
                if t is not tool:
                    b.setChecked(False)
            # (Its button stays pressed while another tool takes the map: it may be given the map back.)
            map_tools.take(self.canvas, tool, turns_off=False)
        else:
            map_tools.forget(self.canvas, tool)
            if self.canvas.mapTool() is tool:
                self.canvas.unsetMapTool(tool)

    def _extent_drawn(self, extent: QgsRectangle) -> None:
        if extent.isEmpty():
            return
        box = None if shows_nothing(self.canvas) else drawn_box(self.canvas.mapSettings().destinationCrs(), extent)
        if box is None:
            self.message.setText(no_click_text(self.canvas))
            return
        self.message.setText("")
        self.set_box(box.xMinimum(), box.yMinimum(), box.xMaximum(), box.yMaximum())

    def set_box(self, w: float, s: float, e: float, n: float) -> None:
        """The area a box (west, south, east, north in longitude / latitude), as when dragged with 「地図で矩形」."""
        self.rings = [[[w, s], [e, s], [e, n], [w, n], [w, s]]]
        self.shape_kind = "範囲"
        self.box_button.setChecked(False)
        self._by_hand()
        self._area_changed()

    def _polygon_drawn(self, corners: list) -> None:
        """A polygon drawn on the map (WGS 84 corners): the area as drawn."""
        self.rings = [[list(p) for p in corners] + [list(corners[0])]]
        self.shape_kind = "範囲"
        self.polygon_button.setChecked(False)
        self._by_hand()
        self._area_changed()

    def _point_clicked(self, point: QgsPointXY, _button=None) -> None:
        p = clicked_place(self.canvas, point)
        if p is None:
            self.message.setText(no_click_text(self.canvas))
            return
        self.message.setText("")
        self.rings = square_rings(p.x(), p.y(), self.size.value())
        self.shape_kind = "点"
        self.point_button.setChecked(False)
        self._by_hand()
        self._area_changed()

    def _from_selection(self) -> None:
        layer = self.iface.activeLayer()
        if not isinstance(layer, QgsVectorLayer) or not layer.selectedFeatureCount():
            self.message.setText(self.tr("作業中のレイヤーで地物を選択"))
            return
        feature = next(layer.getSelectedFeatures())
        shape = shape_of(feature.geometry(), to_wgs84(layer.crs()))
        if shape is None:
            self.message.setText(self.tr("選択した地物に範囲なし"))
            return
        if shape.polygons:
            self.rings = shape_rings(shape)
            self.shape_kind = "範囲"
        else:
            xs = [v[0] for v in shape.vertices]
            ys = [v[1] for v in shape.vertices]
            if len(shape.vertices) == 1:
                self.rings = square_rings(xs[0], ys[0], self.size.value())
                self.shape_kind = "点"
            else:
                w, s, e, n = min(xs), min(ys), max(xs), max(ys)
                self.rings = [[[w, s], [e, s], [e, n], [w, n], [w, s]]]
                self.shape_kind = "範囲"
        self.message.setText("")
        self._by_hand()
        self._area_changed()

    def _as_batch(self, batch: dict) -> None:
        """Names and areas from the layer's features: shown, not asked."""
        self.name.setEnabled(False)
        self.name.setText(batch.get("names", ""))
        for w in (self.box_button, self.polygon_button, self.point_button, self.size, self.selected_button, self.link_row):
            w.hide()
        self.area_label.setText(batch.get("text", ""))
        self.overlay.paint([(rings, "#f59e0b", 2, name) for name, rings, *_rest in batch["items"]])
        # Numbers from the layer's attributes: what is typed here is for the features whose attribute is empty.
        fields = batch.get("fields") or {}
        for key, edit in (("management_no", self.management_no), ("identification_no", self.identification_no)):
            if fields.get(key):
                edit.setPlaceholderText(self.tr("属性「{field}」から").format(field=fields[key]))
                edit.setToolTip(plain_tip(self.tr("属性「{field}」の値で登録。ここに入れた値は属性が空の地物に").format(field=fields[key])))
        self.canvas.refresh()

    def _area_changed(self) -> None:
        self._unmark(self.area_label)
        box = bbox_of(self.rings)
        if box is None:
            self.area_label.setText(self.tr("範囲なし（地図で矩形・多角形・点、または選択中の地物で指定）"))
            self.overlay.unpaint()
        else:
            w, s, e, n = box
            # What it is (矩形 / 多角形（頂点 n）/ 点), so that a polygon is not taken for its box.
            self.area_label.setText(self.tr("{kind}: 経度 {w:.4f}〜{e:.4f}・緯度 {s:.4f}〜{n:.4f}").format(
                kind=shape_text(self.rings, self.shape_kind) or self.shape_kind, w=w, e=e, s=s, n=n))
            self.overlay.paint([(self.rings, "#f59e0b", 2, self.name.text())])
        self.canvas.refresh()
        self._chances_changed()

    # --- 共有の関心地域 ------------------------------------------------------------------------------

    def _area_name(self, area_id: str) -> str:
        area = self.areas.find_id(area_id) if self.areas is not None and area_id and self.areas.areas is not None else None
        return area.name if area is not None else ""

    def set_link(self, area_id: str, follow: bool) -> None:
        """The area the request is linked to ("" for none) and whether its area follows the area's shape."""
        self.area_id = (area_id or "").strip()
        linked = bool(self.area_id)
        self.follow_check.setChecked(linked and follow)
        name = self._area_name(self.area_id)
        self.link_label.setText(self.tr("地域: {name}（{id}）").format(name=name, id=self.area_id) if name and linked
                                else self.tr("地域: {id}").format(id=self.area_id) if linked else "")
        before = self.previous(self.area_id, self.request.id) if linked and self.previous is not None else None
        self.previous_button.setToolTip(plain_tip(self.tr("この地域の前回の依頼「{name}」の条件（区分・達成条件・繰り返し・衛星・角度・雲量など）を入力。"
                                                          "名前・範囲・期間・チーム・優先度はそのまま").format(name=before.name)) if before else "")
        for w in (self.link_label, self.follow_check, self.unlink_button):
            w.setVisible(linked)
        self.previous_button.setVisible(before is not None)
        if self.areas is not None or linked:
            self.link_row.setVisible(self.batch is None)

    def _by_hand(self) -> None:
        """The area drawn or chosen by hand: no longer the area's shape (the link kept, for reference)."""
        if self.area_id and self.follow_check.isChecked():
            self.follow_check.setChecked(False)
            self.message.setText(self.tr("範囲を手で変えたので「地域の形に合わせる」を外した（地域とのつながりは残る）"))

    def _follow_clicked(self, on: bool) -> None:
        """「地域の形に合わせる」 ticked again: the request's area the area's shape as it is now."""
        if not on or not self.area_id or self.areas is None:
            return
        area = self.areas.find_id(self.area_id) if self.areas.areas is not None else None
        if area is None:
            self.message.setText(self.tr("地域 {id} が見つからない（範囲はそのまま。地域があれば次の「計算」で合わせる）").format(id=self.area_id))
            return
        self.message.setText(self.tr("地域の形を取得中…"))
        self.areas.shapes([area], lambda areas: self._take_shape(areas[0]),
                          lambda m: self.message.setText(self.tr("地域の形は取得不可: {m}").format(m=m)))

    def _take_shape(self, area) -> None:
        if self._closing or not self.follow_check.isChecked():
            return
        if not area.rings:
            self.message.setText(self.tr("地域「{name}」に形なし").format(name=area.name))
            return
        moved = rings_moved(self.rings, area.rings)
        self.rings = [[list(p[:2]) for p in ring] for ring in area.rings]
        self.shape_kind = "範囲"
        self._area_changed()
        self.message.setText(self.tr("範囲を地域「{name}」の今の形にした（保存はまだ）").format(name=area.name) if moved else "")

    def choose_area(self):
        """「地域から…」: an area chosen, then its shape (read when not yet) and name in the form."""
        from .area_pick_dialog import AreaPickDialog

        if self.areas is None:
            return None
        dialog = AreaPickDialog(self.areas, self, self.tr("地域から範囲を選択"))

        def chosen() -> None:
            area = dialog.chosen()
            if area is not None:
                self.message.setText(self.tr("地域の形を取得中…"))
                self.areas.shapes([area], lambda areas: self.take_area(areas[0]),
                                  lambda m: self.message.setText(self.tr("地域の形は取得不可: {m}").format(m=m)))

        dialog.accepted.connect(chosen)
        dialog.finished.connect(lambda _r: delete_later(dialog))
        self.area_dialog = dialog
        dialog.open()
        return dialog

    def take_area(self, area) -> None:
        """An organisation's area as the request's: its shape, linked to it; its name (unless one was typed), and for a
        new request its 担当グループ and 重要度 where it has them."""
        if self._closing:
            return
        if not area.rings:
            self.message.setText(self.tr("地域「{name}」に形なし").format(name=area.name))
            return
        r = self.value()
        before = self._area_name(r.named_area_id) if r.named_area_id else ""
        new = from_area(r, area)
        if r.name and r.name != before and r.name != r.id:
            new.name = r.name
        if self.request.object_id is not None:
            new.group, new.priority = r.group, r.priority
        self.rings = [list(x) for x in new.rings]
        self._fill(new)
        self.message.setText("")

    def same_as_before(self) -> None:
        """「前回と同じ条件」: the conditions of the area's request saved last."""
        before = self.previous(self.area_id, self.request.id) if self.area_id and self.previous is not None else None
        if before is None:
            return
        r = conditions_of(self.value(), before)
        self.rings = [list(x) for x in r.rings]
        self._fill(r)
        self.message.setText(self.tr("前回の依頼「{name}」の条件を入力（保存はまだ）").format(name=before.name))

    # --- 依頼文から下書き ----------------------------------------------------------------------------

    def take_draft(self, draft, keys, choice=None, text: str = "", note: bool = True) -> int:
        """
        The items `keys` of a draft (core/text_request.py) and the area chosen
        (an AreaChoice) put in the fields, the rest as it is; the text added
        to the メモ with `note`. Those fields tinted until touched. Nothing is
        saved. The number of items put.
        """
        from ..core.text_request import applied

        r = applied(self.value(), draft, keys, text, note)
        if choice is not None:
            r.rings, r.shape_kind = [list(x) for x in choice.rings], choice.kind
            # A place of the named area layer: the request linked to it (following its shape); else no longer linked.
            area_id = getattr(choice, "area_id", "")
            r.named_area_id, r.area_follow = area_id, bool(area_id)
        self.rings = [list(x) for x in r.rings]
        self._fill(r)
        for widget in self._marked_for(draft, keys, choice is not None, note and bool(text.strip())):
            self._mark(widget)
        return len([k for k in keys if k in draft.values]) + (1 if choice is not None else 0)

    def _marked_for(self, draft, keys, area: bool, note: bool) -> list:
        fields = {
            "name": [self.name], "management_no": [self.management_no], "identification_no": [self.identification_no],
            "status": [self.status], "category": [self.category], "achieve": [self.achieve],
            "repeat": [self.repeat_kind, self.every], "times": [self.times_min, self.times_max], "priority": [self.level],
            "kind": [self.kind], "look_side": [self.look], "orbit_dir": [self.orbit],
            "time_of_day": [self.time_of_day, self.clock_from, self.clock_to],
            "satellites": [self.picked_label, self.series, self.satellites, self.modes], "resolution": [self.resolution],
            "cloud_no_go": [self.cloud], "requester": [self.requester],
        }
        out = []
        for key in keys:
            value = draft.values.get(key)
            if value is None:
                continue
            if key in ("period", "off_nadir", "incidence"):
                low, high = {"period": (self.start, self.end), "off_nadir": (self.ona_min, self.ona_max),
                             "incidence": (self.inc_min, self.inc_max)}[key]
                out += [w for w, side in ((low, value[0]), (high, value[1])) if side is not None]
            else:
                out += fields.get(key, [])
        if area:
            out.append(self.area_label)
        if note:
            out.append(self.note)
        return out

    def _mark(self, widget) -> None:
        if widget not in self._marked:
            self._marked[widget] = theme.written(widget)
            for w in (widget, *widget.findChildren(QWidget)):
                w.installEventFilter(self._unmarker)
        theme.tint(widget, f"{self._marked[widget]} {DRAFTED_STYLE}".strip())

    def _unmark(self, widget) -> None:
        old = self._marked.pop(widget, None) if hasattr(self, "_marked") else None
        if old is not None:
            theme.tint(widget, old)
            for w in (widget, *widget.findChildren(QWidget)):
                w.removeEventFilter(self._unmarker)

    def marked(self) -> list:
        """The fields 依頼文から下書き filled and not touched since."""
        return list(self._marked)

    def satellites_known(self) -> list:
        """The satellites of the catalog (empty until read, or without one)."""
        return list(self._sats)

    # --- 撮像機会 (改修案 7) ------------------------------------------------------------------------

    def _chances_changed(self, *_args) -> None:
        """Something the chances hang on changed: counted again a moment later (not on every key)."""
        timer = getattr(self, "_chance_timer", None)
        if timer is not None and not self._closing and self.batch is None:
            timer.start()

    def _show_chances(self, text: str, red: bool = False) -> None:
        self.chances_label.setText(text)
        theme.tint(self.chances_label, "color: #b91c1c" if red else "color: #4b5563")
        self.chances_label.setVisible(bool(text))

    def _count_chances(self) -> None:
        """The request as the form has it: its passes over the next days, in the background (one at a time)."""
        if self._closing or self.batch is not None or not self._sats:
            return
        if self._chance_task is not None:
            self._chance_again = True
            return
        r = self.value()
        if not r.rings:
            self._show_chances("")
            return
        # Counted whatever its state (a request 中止 for now is asked how often it could be taken).
        r = replace(r, status="有効", id=r.id or "form")
        now = time.time() * 1000
        span = form_span(r, now)
        if span is None:
            self._show_chances(*form_text(r, None, self._sats, None))
            return
        sats = list(self._sats)
        self._show_chances(self.tr("撮像機会を数え中…"))

        def work(task):
            return find_passes([r], span[0], span[1], sats, now, task.isCanceled)

        def finish() -> bool:
            self._chance_task = None
            if self._closing:
                return False
            if self._chance_again:
                self._chance_again = False
                self._chance_timer.start()
            return True

        def done(passes):
            if finish():
                self._show_chances(*form_text(r, passes, sats, span))

        def failed(message):
            if finish():
                self._show_chances(self.tr("撮像機会の集計に失敗（{m}）").format(m=message))

        self._chance_task = run_task(self.tr("撮像機会の計算"), work, done, failed, hidden=True)

    # --- Saving -------------------------------------------------------------------------------

    def value(self) -> ImagingRequest:
        """The request as the form has it."""
        r = self.request
        d0, d1 = self.start.date(), self.end.date()
        from datetime import date

        first, _ = day_bounds(date(d0.year(), d0.month(), d0.day()))
        _, last = day_bounds(date(d1.year(), d1.month(), d1.day()))
        kind = self.repeat_kind.currentText()
        from ..core.request.api import Repeat

        rep = Repeat(kind, frozenset(i for i, b in enumerate(self.weekdays) if b.isChecked()), self.every.value() if kind == "間隔" else 1)
        out = ImagingRequest(**{**r.__dict__})
        out.name = self.name.text().strip()
        out.category, out.achieve, out.status = self.category.currentText(), self.achieve.currentText(), self.status.currentText()
        out.start, out.end = first, last
        out.repeat = repeat_text(rep) if out.category == "定点" else "毎日"
        out.priority = self.priority.value()
        out.times_min = self.times_min.value()
        out.times_max = max(self.times_max.value(), out.times_min) if self.times_max.value() > 0 else None
        out.times_gap = _get(self.times_gap)
        out.kind, out.look_side, out.orbit_dir, out.time_of_day = (self.kind.currentText(), self.look.currentText(),
                                                                    self.orbit.currentText(), self.time_of_day.currentText())
        by_clock = out.time_of_day == BY_CLOCK
        out.time_from = self.clock_from.time().toString("HH:mm") if by_clock else ""
        out.time_to = self.clock_to.time().toString("HH:mm") if by_clock else ""
        out.series, out.satellites, out.modes = _words(self.series.text()), _words(self.satellites.text()), _words(self.modes.text())
        out.off_nadir_min, out.off_nadir_max = _get(self.ona_min), _get(self.ona_max)
        out.incidence_min, out.incidence_max = _get(self.inc_min), _get(self.inc_max)
        out.resolution, out.cloud_no_go = _get(self.resolution), _get(self.cloud)
        out.systems = _words(self.systems.text())
        out.management_no, out.identification_no = self.management_no.text().strip(), self.identification_no.text().strip()
        out.group = self.group_value()
        out.requester, out.note = self.requester.text().strip(), self.note.toPlainText().strip()
        out.rings, out.shape_kind = [list(r) for r in self.rings], self.shape_kind
        out.named_area_id = self.area_id
        out.area_follow = bool(self.area_id) and self.follow_check.isChecked()
        return out

    def problems(self, r: ImagingRequest) -> list:
        out = []
        if not r.name and self.batch is None:
            out.append(self.tr("名前なし"))
        if not r.rings and self.batch is None:
            out.append(self.tr("範囲なし"))
        out += too_long_texts(r)
        if r.end < r.start:
            out.append(self.tr("期間の終わりが始まりより前"))
        if r.category == "定点" and repeat_of(r.repeat).kind == "毎日" and self.repeat_kind.currentText() == "曜日":
            out.append(self.tr("曜日を 1 つ以上選択"))
        for low, high, label in ((r.off_nadir_min, r.off_nadir_max, "オフナディア角"), (r.incidence_min, r.incidence_max, "入射角")):
            if low is not None and high is not None and low > high:
                out.append(self.tr("{label}の下限が上限より大きい").format(label=label))
        if r.time_of_day == BY_CLOCK and self.clock_missing:
            # (one with 時刻 already, or 依頼文から下書き's)
            out.append(self._no_clock_text())
        elif r.time_of_day == BY_CLOCK and clock_minutes(r.time_from) == clock_minutes(r.time_to):
            out.append(self.tr("時刻の始まりと終わりが同じ"))
        return out

    def _no_clock_text(self) -> str:
        return self.tr("「時刻」は使用不可: 台帳に時刻の項目なし（管理者に連絡: {c}）［E704］").format(c="・".join(self.clock_missing))

    def _count_conditions(self) -> None:
        """「条件 3」: how many conditions are set (the satellites one, each pair of angles one)."""
        n = sum([self.kind.currentIndex() > 0, self.look.currentIndex() > 0, self.orbit.currentIndex() > 0,
                 self.time_of_day.currentIndex() > 0,
                 bool(_words(self.series.text()) or _words(self.satellites.text()) or _words(self.modes.text())),
                 _get(self.ona_min) is not None or _get(self.ona_max) is not None,
                 _get(self.inc_min) is not None or _get(self.inc_max) is not None,
                 _get(self.resolution) is not None, _get(self.cloud) is not None, bool(_words(self.systems.text()))])
        self.tabs.setTabText(1, self.tr("条件 {n}").format(n=n) if n else self.tr("条件"))

    def _save_clicked(self) -> None:
        r = self.value()
        problems = self.problems(r)
        if problems:
            self.message.setText("・".join(problems))
            # A problem only with a condition brings 条件 forward (the message is under the tabs).
            conditions = (self.tr("オフナディア角"), self.tr("入射角"), self.tr("時刻"))
            if all(any(c in p for c in conditions) for p in problems):
                self.tabs.setCurrentIndex(1)
            return
        before = self.request
        if (self.batch is None and before.object_id is not None and before.status == "有効" and r.status == "有効"
                and self.needs_approval() and not self.coordinating() and conditions_changed(before, r)):
            # (tsudo 2026-12-05, card 「承認待ちに戻す」)
            if not self.confirm_back():
                return
        self.message.setText("")
        self.memory.save()
        self.save(r)

    def confirm_back(self) -> bool:
        """Asked before an approved request whose conditions were changed goes back to 申請中."""
        return ask_no(self, self.tr("撮像依頼"), self.tr(
            "条件を変えたので、この依頼は「申請中」に戻り、まとめ役が承認するまで撮像計画ファイルに出ない（名前・番号・依頼者・メモだけなら戻らない）"),
            yes=self.tr("申請"))

    def _closed(self, _result=None) -> None:
        self._closing = True
        self._chance_timer.stop()
        if self.draft_row is not None:
            self.draft_row.stop()
        if self._chance_task is not None:
            self._chance_task.cancel()
        for tool in (self.extent_tool, self.point_tool, self.draw_tool):
            map_tools.forget(self.canvas, tool)
            if self.canvas.mapTool() is tool:
                self.canvas.unsetMapTool(tool)
        self.draw_tool.remove()
        self.overlay.remove()
        self.canvas.refresh()
