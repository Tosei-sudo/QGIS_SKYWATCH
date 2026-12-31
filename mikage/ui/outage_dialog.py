"""
「衛星・システムの障害情報」 (tsudo, 2026-11-16; systems 2026-11-24): the
outages of the satellites and of the systems requests are handed to
(`satelliteOutages`, core/plan/outages.py) in a list, and their form. A row
names a satellite (its sensor, mode) or a system: then 撮像停止 is
受付停止, and the system's daily limits (件数・枚数) are offered.

The list shows those not recovered (予定・発生中・見込み超過) first, the
recovered ones too on 「復旧済みも表示」 (they are never deleted: the
history). 新規・編集・復旧・削除 are for the imaging planners
(`outages.edit`); the others only look. Each save goes to the table in a task,
and the outages read again are handed to the context so that the plan, the
satellite tree and the schedule show them at once.

Times are Japan's (as the plugin's days), whatever the PC's zone.
"""
from __future__ import annotations

import dataclasses
import time
from typing import Callable, Optional, Sequence

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QBrush, QColor, QStandardItem, QStandardItemModel
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateTimeEdit, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGridLayout,
    QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox, QTableView, QVBoxLayout, QWidget,
)

from . import theme
from ..core.plan.api import plain
from ..core.plan.api import (
    DIRECTIONS, ONGOING, OVERDUE, PLANNED, RECOVERED, Outage, check_outage, delete_outages, load_outages, new_id, save_outage,
    takes_systems, when_text,
)
from .time_edit import ZoneTimeEdit
from ..qgis_io.tasks import error_text, run_task
from .docks import ask_no, name_cancel, plain_label, plain_tip
from .fit import fit_text
from .list_views import column_menus

COLUMNS = ("状態", "対象", "センサー・モード", "発生", "復旧見込み", "復旧", "影響", "理由", "メモ")
#: What a row names (the form's 「対象」).
SATELLITE, SYSTEM = "衛星", "システム"
STATUS_COLORS = {ONGOING: "#c2410c", OVERDUE: "#b91c1c", PLANNED: "#b45309", RECOVERED: "#6b7280"}
#: The feature of 新規・編集・復旧・削除 (core/roles.FEATURES).
EDIT = "outages.edit"
#: The longest texts (the table's lengths cut them anyway).
REASON_MAX, OTHER_MAX = 1000, 1000


def now_ms() -> float:
    return time.time() * 1000


def _time_edit(ms: float) -> ZoneTimeEdit:
    """A date-time box in the person's zone (日本時間・UTC, ui/time_edit.py; the PC's zone never comes in)."""
    e = ZoneTimeEdit(ms)
    e.setCalendarPopup(True)
    return e


def _ms(edit: ZoneTimeEdit) -> float:
    """The moment of a box of `_time_edit` (seconds dropped)."""
    ms = edit.ms()
    return float(ms - ms % 60_000)


def _choices(sats: Sequence) -> dict:
    """name → {sensor → [modes]} of the satellites known (and each series, under its own name, with no sensor)."""
    out: dict = {}
    for s in sats:
        sensors = out.setdefault(s.name, {})
        modes = sensors.setdefault(s.sensor or "", [])
        if s.mode and s.mode not in modes:
            modes.append(s.mode)
    for s in sats:
        if s.series and plain(s.series) not in {plain(n) for n in out}:
            out.setdefault(s.series, {})
    return out


#: The limits only a system's outage has (it has a satellite's impacts too, on each of its satellites).
SYSTEM_LIMITS = ("orders_per_day", "scenes_per_day")


class OutageForm(QDialog):
    """One outage: what it hits, why, when, and its impacts."""

    def __init__(self, sats: Sequence, outage: Optional[Outage] = None, parent=None, systems: Sequence[str] = (),
                 takes_systems: bool = True):
        super().__init__(parent)
        fit_text(self)
        self.original = outage
        self.choices = _choices(sats)
        self.series = {s.series for s in sats if s.series} - {s.name for s in sats}
        self.setWindowTitle(self.tr("新しい衛星・システムの障害") if outage is None else self.tr("衛星・システムの障害の編集"))
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.form_layout = form
        layout.addLayout(form)
        # 対象: a satellite, or (with systems in the settings and the table's SYSTEM_NAME) a system.
        self.kind = QComboBox()
        self.kind.addItems([self.tr(SATELLITE), self.tr(SYSTEM)])
        self.kind.setToolTip(self.tr("衛星の障害か、システム（発注先）の受付停止・臨時の上限か"))
        offered = bool(systems) and takes_systems
        self.kind.setEnabled(offered or bool(outage and outage.for_system))
        if not takes_systems:
            self.kind.setToolTip(self.tr("障害情報の表にシステムの項目なし（管理者に連絡: SYSTEM_NAME）"))
        form.addRow(self.tr("対象"), self.kind)
        self.system = QComboBox()
        self.system.setEditable(True)
        self.system.addItems(list(systems))
        self.system.setToolTip(self.tr("撮像計画ファイルを出力するシステム。その衛星すべてに適用"))
        self.system.setCurrentText(outage.system if outage else "")
        form.addRow(self.tr("システム"), self.system)
        self.satellite = QComboBox()
        self.satellite.setEditable(True)
        for name in self.choices:
            self.satellite.addItem(name)
            if name in self.series:
                self.satellite.setItemData(self.satellite.count() - 1, self.tr("シリーズ名: そのシリーズの全機"), Qt.ItemDataRole.ToolTipRole)
        self.satellite.setToolTip(self.tr("衛星カタログの名前（ID・別名でも）。シリーズ名ならそのシリーズの全機"))
        self.satellite.setCurrentText(outage.satellite if outage else "")
        form.addRow(self.tr("衛星"), self.satellite)
        self.sensor = QComboBox()
        self.sensor.setEditable(True)
        self.sensor.setToolTip(self.tr("このセンサーのみの場合に選択（空欄は全センサー）"))
        form.addRow(self.tr("センサー"), self.sensor)
        self.mode = QComboBox()
        self.mode.setEditable(True)
        self.mode.setToolTip(self.tr("このモードのみの場合に選択（空欄は全モード）"))
        form.addRow(self.tr("モード"), self.mode)
        self.satellite.currentTextChanged.connect(lambda _=None: self._fill_sensors())
        self.sensor.currentTextChanged.connect(lambda _=None: self._fill_modes())
        self._fill_sensors(outage.sensor if outage else "", outage.mode if outage else "")
        self.reason = QLineEdit(outage.reason if outage else "")
        self.reason.setMaxLength(REASON_MAX)
        self.reason.setPlaceholderText(self.tr("姿勢制御の不具合、電力不足、計画停止 など"))
        form.addRow(self.tr("理由"), self.reason)
        now = now_ms()
        self.start = _time_edit(outage.start if outage else now)
        form.addRow(self.tr("発生日時"), self.start)
        self.expected, self.no_expected = self._optional_time(outage.expected if outage else None, self.tr("未定"), now, True)
        form.addRow(self.tr("復旧見込み"), self._row(self.expected, self.no_expected))
        self.recovered, self.has_recovered = self._optional_time(outage.recovered if outage else None, self.tr("復旧済み"), now, False)
        form.addRow(self.tr("復旧日時"), self._row(self.recovered, self.has_recovered))
        layout.addWidget(self._impacts(outage))
        self.kind.setCurrentIndex(1 if outage is not None and outage.for_system else 0)
        self.kind.currentIndexChanged.connect(lambda _i: self._kind_changed())
        self._kind_changed()
        notes = QFormLayout()
        self.other = QLineEdit(outage.other if outage else "")
        self.other.setMaxLength(OTHER_MAX)
        self.other.setToolTip(self.tr("計算には使用せず、注意として表示する影響（画質の低下など）"))
        notes.addRow(self.tr("その他の影響"), self.other)
        self.note = QPlainTextEdit(outage.note if outage else "")
        self.note.setFixedHeight(60)
        notes.addRow(self.tr("メモ"), self.note)
        layout.addLayout(notes)
        self.problem = plain_label(QLabel())
        theme.tint(self.problem, "color: #b91c1c")
        self.problem.setWordWrap(True)
        layout.addWidget(self.problem)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        name_cancel(buttons)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(self.tr("保存"))
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        #: The outage edited as the form was filled: only what is changed from it is saved (None for a new one).
        self.first = self.outage() if outage is not None and outage.object_id is not None else None

    def _optional_time(self, ms: Optional[float], label: str, now: float, inverted: bool) -> tuple[QDateTimeEdit, QCheckBox]:
        """A time box and its check box (`inverted`: ticked means no time, as 「未定」)."""
        edit = _time_edit(ms if ms is not None else now)
        box = QCheckBox(label)
        box.setChecked((ms is None) == inverted)
        box.toggled.connect(lambda on: edit.setEnabled(on != inverted))
        edit.setEnabled(box.isChecked() != inverted)
        return edit, box

    @property
    def for_system(self) -> bool:
        return self.kind.currentIndex() == 1

    def _show_row(self, field: QWidget, on: bool) -> None:
        field.setVisible(on)
        label = self.form_layout.labelForField(field)
        if label is not None:
            label.setVisible(on)

    def _kind_changed(self) -> None:
        """衛星: its sensor and mode; システム: the system, 受付停止 and its daily limits."""
        system = self.for_system
        self._show_row(self.system, system)
        for w in (self.satellite, self.sensor, self.mode):
            self._show_row(w, not system)
        self.stop.setText(self.tr("受付停止") if system else self.tr("撮像停止"))
        self.stop.setToolTip(self.tr("このシステムには出力しない（その衛星すべての、期間中の撮像機会を使用しない）") if system
                             else self.tr("この衛星（センサー・モード）の撮像機会を使用しない"))
        # A system's outage has the daily limits of the system besides a satellite's impacts (on each of its satellites).
        for key in SYSTEM_LIMITS:
            box, spin = self.limits[key]
            box.setVisible(system)
            spin.setVisible(system)

    @staticmethod
    def _row(*widgets) -> QWidget:
        w = QWidget()
        row = QHBoxLayout(w)
        row.setContentsMargins(0, 0, 0, 0)
        for x in widgets:
            row.addWidget(x)
        row.addStretch(1)
        return w

    def _impacts(self, o: Optional[Outage]) -> QGroupBox:
        group = QGroupBox(self.tr("影響（複数選択）"))
        grid = QGridLayout(group)
        self.stop = QCheckBox(self.tr("撮像停止"))
        self.stop.setToolTip(self.tr("この衛星（センサー・モード）の撮像機会を使用しない"))
        self.stop.setChecked(bool(o and o.stop))
        grid.addWidget(self.stop, 0, 0, 1, 3)
        grid.addWidget(QLabel(self.tr("使用不可の方向")), 1, 0)
        self.directions: dict = {}
        for k, (role, asc, side, label) in enumerate(DIRECTIONS):
            box = QCheckBox(self.tr(label))
            box.setToolTip(self.tr("チェックした軌道の向き・観測方向の撮像機会を使用しない（「昇交の左のみ撮像可能」は他の 3 つをチェック）"))
            box.setChecked(bool(o and (asc, side) in o.closed))
            self.directions[(asc, side)] = box
            grid.addWidget(box, 1 + k // 2, 1 + k % 2)
        self.limits: dict = {}
        rows = (
            ("orders_per_day", self.tr("1 日の件数の上限"), QSpinBox, (1, 9999, 1), self.tr(" 件")),
            ("scenes_per_day", self.tr("1 日の枚数の上限"), QSpinBox, (1, 9999, 1), self.tr(" 枚")),
            ("max_off_nadir", self.tr("オフナディア角の上限"), QDoubleSpinBox, (0.1, 90.0, 20.0), " °"),
            ("max_per_day", self.tr("1 日の撮像回数の上限"), QSpinBox, (1, 999, 1), self.tr(" 回")),
            ("scenes_per_pass", self.tr("1 パスのシーン数の上限"), QSpinBox, (1, 999, 1), self.tr(" シーン")),
            ("min_interval", self.tr("撮像間隔の下限"), QDoubleSpinBox, (0.1, 1440.0, 10.0), self.tr(" 分")),
        )
        for k, (key, label, kind, (low, high, default), suffix) in enumerate(rows):
            box = QCheckBox(label)
            if key in ("orders_per_day", "scenes_per_day"):
                box.setToolTip(self.tr("期間にかかる日（日本時間）は、組織の設定の上限とこの値の小さいほう"))
            spin = kind()
            spin.setRange(low, high)
            if isinstance(spin, QDoubleSpinBox):
                spin.setDecimals(1)
            spin.setSuffix(suffix)
            value = getattr(o, key) if o else None
            spin.setValue(value if value is not None else default)
            box.setChecked(value is not None)
            spin.setEnabled(box.isChecked())
            box.toggled.connect(spin.setEnabled)
            self.limits[key] = (box, spin)
            grid.addWidget(box, 3 + k, 0)
            grid.addWidget(spin, 3 + k, 1)
        self.no_night = QCheckBox(self.tr("夜間は撮像不可"))
        self.no_night.setToolTip(self.tr("撮像の場所で太陽が地平線より下の撮像機会を使用しない"))
        self.no_night.setChecked(bool(o and o.no_night))
        grid.addWidget(self.no_night, 3 + len(rows), 0, 1, 3)
        return group

    def _fill_sensors(self, sensor: Optional[str] = None, mode: Optional[str] = None) -> None:
        keep = self.sensor.currentText() if sensor is None else sensor
        sensors = self._sensors_of(self.satellite.currentText())
        self.sensor.blockSignals(True)
        self.sensor.clear()
        self.sensor.addItem("")
        self.sensor.setItemData(0, self.tr("（全センサー）"), Qt.ItemDataRole.ToolTipRole)
        self.sensor.addItems([s for s in sensors if s])
        self.sensor.setCurrentText(keep)
        self.sensor.blockSignals(False)
        self._fill_modes(mode)

    def _fill_modes(self, mode: Optional[str] = None) -> None:
        keep = self.mode.currentText() if mode is None else mode
        sensors = self._sensors_of(self.satellite.currentText())
        chosen = self.sensor.currentText().strip()
        modes = [m for s, ms in sensors.items() if not chosen or plain(s) == plain(chosen) for m in ms]
        self.mode.clear()
        self.mode.addItem("")
        self.mode.setItemData(0, self.tr("（全モード）"), Qt.ItemDataRole.ToolTipRole)
        self.mode.addItems(list(dict.fromkeys(modes)))
        self.mode.setCurrentText(keep)

    def _sensors_of(self, name: str) -> dict:
        key = plain(name)
        return next((v for n, v in self.choices.items() if plain(n) == key), {})

    def outage(self) -> Outage:
        """The outage as the form says (with the id and object id of the one edited)."""
        o = self.original
        limits = {key: (spin.value() if box.isChecked() else None) for key, (box, spin) in self.limits.items()}
        for key in ("max_per_day", "scenes_per_pass", "orders_per_day", "scenes_per_day"):
            if limits[key] is not None:
                limits[key] = int(limits[key])
        system = self.for_system
        if not system:
            for key in SYSTEM_LIMITS:
                limits[key] = None
        values = dict(
            satellite="" if system else self.satellite.currentText().strip(),
            sensor="" if system else self.sensor.currentText().strip(),
            mode="" if system else self.mode.currentText().strip(),
            system=self.system.currentText().strip() if system else "",
            reason=self.reason.text().strip(), start=_ms(self.start),
            expected=None if self.no_expected.isChecked() else _ms(self.expected),
            recovered=_ms(self.recovered) if self.has_recovered.isChecked() else None,
            stop=self.stop.isChecked(), closed=frozenset(k for k, box in self.directions.items() if box.isChecked()),
            no_night=self.no_night.isChecked(), other=self.other.text().strip(), note=self.note.toPlainText().strip(), **limits,
        )
        if o is None:
            return Outage(id=new_id(), **values)
        return dataclasses.replace(o, **values)

    def _accept(self) -> None:
        problems = check_outage(self.outage())
        if problems:
            self.problem.setText("、".join(problems))
            return
        self.accept()


class OutageDialog(QDialog):
    """The outages of the table: the list, and 新規・編集・復旧・削除 for those who plan."""

    def __init__(self, context, satellites: Callable[[], list], allows: Callable[[str], bool] = lambda _f: True, parent=None):
        super().__init__(parent)
        fit_text(self)
        self.context = context
        self.satellites = satellites
        self.allows = allows
        self.task = None
        self.outages: list[Outage] = list(context.known_outages())
        #: Whether the table has SYSTEM_NAME (read with the outages; until then assumed).
        self.takes_systems = True
        #: The outages the table shows (row → Outage).
        self.shown: list[Outage] = []
        #: What was just saved, said again once read again.
        self.note = ""
        #: The form opened last (新規・編集, or shown again when it could not be saved).
        self.form_shown: Optional[OutageForm] = None
        self.setWindowTitle(self.tr("衛星・システムの障害情報"))
        self.resize(1000, 520)
        self._build()
        self.render()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        self.show_recovered = QCheckBox(self.tr("復旧済みも表示"))
        self.show_recovered.setToolTip(self.tr("復旧した障害（履歴）も一覧に表示"))
        self.show_recovered.toggled.connect(lambda _on: self.render())
        top.addWidget(self.show_recovered)
        top.addStretch(1)
        self.reload_button = QPushButton(self.tr("最新を取得"))
        self.reload_button.clicked.connect(lambda: self.run())
        top.addWidget(self.reload_button)
        layout.addLayout(top)
        self.status = plain_label(QLabel())
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)
        self.model = QStandardItemModel(self)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.selectionModel().selectionChanged.connect(lambda *_: self._update_buttons())
        self.table.doubleClicked.connect(lambda _i: self.edit())
        layout.addWidget(self.table, 1)
        self.columns = column_menus("outages", self.table, self)
        row = QHBoxLayout()
        self.add_button = QPushButton(self.tr("新規…"))
        self.add_button.setToolTip(self.tr("衛星の障害か、システムの受付停止・臨時の上限を登録"))
        self.add_button.clicked.connect(lambda: self.add())
        self.edit_button = QPushButton(self.tr("編集…"))
        self.edit_button.clicked.connect(lambda: self.edit())
        self.recover_button = QPushButton(self.tr("復旧"))
        self.recover_button.setToolTip(self.tr("選択した障害の復旧日時を現在の日時に変更（あとで「編集…」で修正可能）"))
        self.recover_button.clicked.connect(lambda: self.recover())
        self.delete_button = QPushButton(self.tr("削除…"))
        self.delete_button.setToolTip(self.tr("誤って登録した障害を削除（復旧した障害は削除せずに「復旧」）"))
        self.delete_button.clicked.connect(lambda: self.delete())
        for b in (self.add_button, self.edit_button, self.recover_button, self.delete_button):
            row.addWidget(b)
        row.addStretch(1)
        close = QPushButton(self.tr("閉じる"))
        close.clicked.connect(self.close)
        row.addWidget(close)
        layout.addLayout(row)
        self._update_buttons()

    @property
    def source(self):
        return self.context.config.satellite_outages

    # --- Reading ----------------------------------------------------------------------------------

    def run(self) -> None:
        """Reads the table again."""
        if self.task is not None:
            return
        if self.source is None:
            self.status.setText(self.tr("衛星の障害情報の表が未設定（管理者に連絡: satelliteOutages）［E703］"))
            return
        source, client, token = self.source, self.context.esri(), None
        self.status.setText(self.tr("衛星の障害情報を取得中…"))

        def work(task):
            outages = load_outages(client, source, token, task.isCanceled)
            return outages, takes_systems(client.layer(source.url, token), source)

        def done(result):
            self.task = None
            outages, self.takes_systems = result
            self.outages = list(outages)
            self.context.set_outages(self.outages)
            self.render()

        def failed(message):
            self.task = None
            self.note = ""
            self.status.setText(self.tr("取得に失敗: {m}").format(m=message))
            self._update_buttons()

        self.task = run_task(self.tr("衛星の障害情報の取得"), work, done, failed)
        self._update_buttons()

    # --- Showing ----------------------------------------------------------------------------------

    def render(self) -> None:
        now = now_ms()
        chosen = {o.id for o in self.selected()}
        self.model.clear()
        self.model.setHorizontalHeaderLabels([self.tr(c) for c in COLUMNS])
        order = {ONGOING: 0, OVERDUE: 0, PLANNED: 1, RECOVERED: 2}
        everything = sorted(self.outages, key=lambda o: (order[o.status(now)], -o.start, o.target))
        self.shown = [o for o in everything if self.show_recovered.isChecked() or o.open(now)]
        for o in self.shown:
            status = o.status(now)
            part = "" if o.for_system else (" ".join(x for x in (o.sensor, o.mode) if x) or self.tr("（全部）"))
            target = self.tr("システム: {s}").format(s=o.system) if o.for_system else o.target
            cells = [status, target, part, when_text(o.start), when_text(o.expected), when_text(o.recovered, ""),
                     o.impact_text(), o.reason, o.note]
            items = [QStandardItem(c) for c in cells]
            items[0].setForeground(QBrush(QColor(STATUS_COLORS[status])))
            items[0].setToolTip(plain_tip(o.short_text(now)))
            for k in (COLUMNS.index("影響"), COLUMNS.index("理由"), COLUMNS.index("メモ")):
                items[k].setToolTip(plain_tip(cells[k]))
            self.model.appendRow(items)
        for r, o in enumerate(self.shown):
            if o.id in chosen:
                self.table.selectRow(r)
        opened = sum(1 for o in self.outages if o.open(now))
        text = self.tr("復旧していない障害 {n} 件（全 {m} 件）").format(n=opened, m=len(self.outages))
        if self.source is None:
            text = self.tr("衛星の障害情報の表が未設定（管理者に連絡: satelliteOutages）［E703］")
        self.status.setText("。".join(t for t in (self.note, text) if t))
        self.note = ""
        self._update_buttons()

    def selected(self) -> list[Outage]:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [self.shown[r] for r in rows if 0 <= r < len(self.shown)]

    def _update_buttons(self) -> None:
        editing = self.allows(EDIT) and self.source is not None
        for b in (self.add_button, self.edit_button, self.recover_button, self.delete_button):
            b.setVisible(editing)
        idle = self.task is None
        chosen = self.selected()
        now = now_ms()
        self.reload_button.setEnabled(idle and self.source is not None)
        self.add_button.setEnabled(idle)
        self.edit_button.setEnabled(idle and len(chosen) == 1)
        self.recover_button.setEnabled(idle and any(o.recovered is None and o.start <= now for o in chosen))
        self.delete_button.setEnabled(idle and bool(chosen))

    # --- 新規・編集・復旧・削除 --------------------------------------------------------------------

    def form(self, outage: Optional[Outage] = None) -> OutageForm:
        systems = [s.system for s in self.context.config.request_exports]
        return OutageForm(self.satellites(), outage, self, systems, self.takes_systems)

    def _open(self, outage: Optional[Outage], what: str, first: Optional[Outage] = None, problem: str = "") -> OutageForm:
        """
        The form, saved when accepted; not saved (the server says no, nobody answers), it opens again as it was typed
        with why (`first`: the outage as it was read, `problem`: what it said).
        """
        form = self.form(outage)
        if first is not None:
            form.first = first
        if outage is not None and outage.object_id is None:
            form.setWindowTitle(self.tr("新しい衛星・システムの障害"))
        form.problem.setText(problem)

        def save() -> None:
            typed = form.outage()
            self._save([typed], what, [form.first], lambda why: self._open(typed, what, form.first, why))

        form.accepted.connect(save)
        form.open()
        self.form_shown = form
        return form

    def add(self) -> Optional[OutageForm]:
        if not self.allows(EDIT) or self.task is not None or self.source is None:
            return None
        return self._open(None, self.tr("障害を登録"))

    def edit(self) -> Optional[OutageForm]:
        chosen = self.selected()
        if len(chosen) != 1 or not self.allows(EDIT) or self.task is not None or self.source is None:
            return None
        return self._open(chosen[0], self.tr("障害を更新"))

    def recover(self) -> None:
        now = float(int(now_ms()) // 60_000 * 60_000)
        chosen = [o for o in self.selected() if o.recovered is None and o.start <= now]
        if chosen and self.allows(EDIT):
            self._save([dataclasses.replace(o, recovered=now) for o in chosen], self.tr("{n} 件を復旧に").format(n=len(chosen)), chosen)

    def delete(self, ask: bool = True) -> None:
        chosen = self.selected()
        if not chosen or not self.allows(EDIT) or self.task is not None or self.source is None:
            return
        names = "、".join(o.target for o in chosen[:5]) + (self.tr(" 他 {n} 件").format(n=len(chosen) - 5) if len(chosen) > 5 else "")
        if ask and not ask_no(self, self.tr("障害の削除"), self.tr(
                "選択した {n} 件の障害（{names}）を削除（復元不可）。復旧した障害は、削除せず「復旧」にすると履歴に残る").format(
                n=len(chosen), names=names), yes=self.tr("削除")):
            return
        source, client, token = self.source, self.context.esri(), None

        def work(task):
            return delete_outages(client, source, chosen, token)

        def done(result):
            self.task = None
            gone, problems = result
            self.note = "。".join(t for t in (self.tr("{n} 件を削除").format(n=len(gone)), "、".join(problems[:3])) if t)
            self.run()

        def failed(message):
            self.task = None
            self.status.setText(self.tr("削除に失敗: {m}").format(m=message))
            self._update_buttons()

        self.task = run_task(self.tr("衛星の障害情報の削除"), work, done, failed)
        self._update_buttons()

    def _save(self, outages: list[Outage], what: str, originals: Sequence[Optional[Outage]],
              again: Optional[Callable[[str], object]] = None) -> None:
        """Saves the outages, of each only what differs from its `originals` (as read); `again` with why when none was."""
        if self.task is not None or self.source is None:
            return
        source, client, token = self.source, self.context.esri(), None

        def work(task):
            saved, problems = [], []
            for o, was in zip(outages, originals):
                try:
                    saved.append(save_outage(client, source, o, token, was))
                except Exception as error:  # noqa: BLE001 (each outage on its own; told)
                    problems.append(f"{o.target}: {error_text(error)}")
            return saved, problems

        def done(result):
            self.task = None
            saved, problems = result
            if not saved and again is not None:
                self.note = self.tr("保存に失敗")
                self.run()
                again(self.tr("保存に失敗: {m}").format(m="、".join(problems[:3])))
                return
            text = what if len(saved) == len(outages) else self.tr("{what}（{n}/{m} 件）").format(what=what, n=len(saved), m=len(outages))
            self.note = "。".join(t for t in (text, "、".join(problems[:3])) if t)
            self.run()

        def failed(message):
            self.task = None
            self.status.setText(self.tr("保存に失敗: {m}").format(m=message))
            self._update_buttons()

        self.task = run_task(self.tr("衛星の障害情報の保存"), work, done, failed)
        self._update_buttons()
