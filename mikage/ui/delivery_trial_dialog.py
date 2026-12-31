"""
「入手時間の試算」 (tsudo, 2026-12-25: 「どの衛星が、どの地上局を使えて、どの処理をされて登録まで行くのかをシミュレーションできれば
おけ」), from 撮像計画's menu and dock: each satellite's way to the registration (its stations, the reception, the steps), and
when each picture of the days looked at would be registered, drawn as a bar of time.

A station unticked is left out of the calculation here; the tables are only read. The targets and the conditions (オフナディア角,
日照 …) are the imaging plan dock's; the days, the satellites and the imaging time of satellites without a TLE are chosen here.
The calculation: core/plan/delivery_trial.py.
"""
from __future__ import annotations

import time
from dataclasses import replace
from typing import Any, Optional

from qgis.PyQt.QtCore import QPointF, QRect, QRectF, Qt, QTime
from qgis.PyQt.QtGui import QBrush, QColor, QPainter, QPalette, QPen, QPixmap
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QMenu,
    QPushButton, QScrollArea, QSplitter, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableWidget, QTableWidgetItem, QTimeEdit,
    QToolButton, QVBoxLayout, QWidget, QWidgetAction,
)

from ..core import classification, time_display
from ..core.esri import EsriError
from ..core.plan.api import (
    assumed_shots, attach, day_clock, deliver_shots, flows_of, js_round, leave_out, minutes_text, OFF_HOURS, path_parts, plan_access,
    RECEIVE, receive_text, Shot, shots_of, span_text, STEP, step_names, stretches, taken_ms, trial_csv, typical, WAIT, wait_text,
    way_lines,
)
from ..core.request.api import system_names
from ..qgis_io.closing import delete_later
from ..qgis_io.tasks import abandon, run_task
from . import theme
from .docks import plain_tip, save_text
from .emphasis import STRONG, emphasize
from .fit import fit_text
from .flow_layout import FlowLayout
from .last_inputs import InputMemory
from .plan_dock.common import DAYS, MAX_ROWS
from .satellite_tree import SatelliteTree
from .table_fill import filling
from .time_edit import MINUTES, NowBoxes, ZoneTimeEdit

HOUR = 3_600_000
#: The colours, on a light and on a dark ground: the reception, then the steps in their order (told apart by every colour vision).
COLOURS = {
    "light": ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"),
    "dark": ("#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"),
}
#: The hours between the bars' marks, the first with few enough of them.
TICKS = (0.25, 0.5, 1, 2, 3, 6, 12, 24)
MOST_TICKS = 8

SHOT = Qt.ItemDataRole.UserRole + 1
HEAD = ("撮像", "衛星", "対象", "地上局", "", "登録（標準）", "登録（長め）", "撮像から（標準）")
IMAGED, SATELLITE, TARGET, STATION, BAR, REGISTERED, LONGER, TAKEN = range(len(HEAD))


def _dark(widget: QWidget) -> bool:
    return widget.palette().color(QPalette.ColorRole.Base).lightness() < 128


def _muted(widget: QWidget) -> QColor:
    colour = QColor(widget.palette().color(QPalette.ColorRole.Text))
    colour.setAlpha(150)
    return colour


class Bars:
    """How the bars are drawn: the hours they span and each step's colour; shared by the column and its heading."""

    def __init__(self):
        self.span = float(HOUR)
        self.names: list[str] = []

    def set(self, shots: list, names: list[str]) -> None:
        self.names = names
        self.span = max([taken_ms(s.delivery, long) for s in shots if s.delivery is not None for long in (False, True)] or [HOUR])
        self.span = max(self.span, HOUR / 2) * 1.02

    def ticks(self) -> list[float]:
        """The hours marked."""
        hours = self.span / HOUR
        gap = next((t for t in TICKS if hours / t <= MOST_TICKS), 24.0 * (int(hours / 24 / MOST_TICKS) + 1))
        return [gap * i for i in range(int(hours / gap) + 1)]

    def x(self, rect: QRect, ms: float) -> float:
        return rect.left() + 8 + (rect.width() - 16) * ms / self.span

    def colour(self, kind: str, step: str, dark: bool) -> QColor:
        colours = COLOURS["dark" if dark else "light"]
        if kind == RECEIVE:
            return QColor(colours[0])
        k = self.names.index(step) + 1 if step in self.names else len(colours)
        # (More steps than colours: grey, told by the row's tip.)
        return QColor(colours[k]) if k < len(colours) else QColor("#8c8c8c")

    def fill(self, p: QPainter, rect: QRectF, kind: str, step: str, dark: bool) -> None:
        """One stretch: the wait for the reception grey, a wait for the working hours hatched."""
        if kind == WAIT:
            p.fillRect(rect, QColor("#4a4a4a" if dark else "#d6d9de"))
        elif kind == OFF_HOURS:
            p.fillRect(rect, QColor("#2c2c2c" if dark else "#f0f1f3"))
            p.fillRect(rect, QBrush(QColor("#a8a8a8" if dark else "#70767e"), Qt.BrushStyle.BDiagPattern))
        else:
            p.fillRect(rect, self.colour(kind, step, dark))


class _BarDelegate(QStyledItemDelegate):
    def __init__(self, bars: Bars, parent=None):
        super().__init__(parent)
        self.bars = bars

    def paint(self, p: QPainter, option: QStyleOptionViewItem, index) -> None:
        super().paint(p, option, index)
        if option.state & QStyle.StateFlag.State_Selected:
            # (Its ground stays plain in the row chosen: the colours are told apart on it.)
            p.fillRect(option.rect, option.palette.color(QPalette.ColorRole.Base))
        shot = index.data(SHOT)
        d = shot.delivery if shot is not None else None
        if d is None:
            return
        dark = option.palette.color(QPalette.ColorRole.Base).lightness() < 128
        ink = option.palette.color(QPalette.ColorRole.Text)
        rect, bars = option.rect, self.bars
        height = min(14, rect.height() - 8)
        top = rect.center().y() - height / 2 + 0.5
        p.save()
        p.setClipRect(rect)
        for kind, step, start, end in stretches(d):
            a, b = bars.x(rect, start - d.imaged), bars.x(rect, end - d.imaged)
            # (A pixel of the ground between two; never thinner than can be seen.)
            bars.fill(p, QRectF(a, top, max(2.0, b - a - 1), height), kind, step, dark)
        usual, long = bars.x(rect, d.registered - d.imaged), bars.x(rect, d.registered_long - d.imaged)
        middle = rect.center().y() + 0.5
        whisker = QColor(ink)
        whisker.setAlpha(140)
        p.setPen(QPen(whisker, 2))
        if long > usual + 1:
            p.drawLine(QPointF(usual, middle), QPointF(long, middle))
        p.setPen(QPen(ink, 2))
        p.drawLine(QPointF(usual, top - 3), QPointF(usual, top + height + 3))
        p.restore()


class _BarHeader(QHeaderView):
    """The table's heading, with the hours over the bars."""

    def __init__(self, bars: Bars, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.bars = bars
        self.setSectionsClickable(True)

    def paintSection(self, p: QPainter, rect: QRect, section: int) -> None:  # noqa: N802 (Qt's name)
        p.save()
        super().paintSection(p, rect, section)
        p.restore()
        if section != BAR:
            return
        p.save()
        p.setClipRect(rect)
        p.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        metrics = p.fontMetrics()
        last = float("-inf")
        for hours in self.bars.ticks():
            text = f"{js_round(hours, 2)} 時間" if hours else "0"
            x, w = self.bars.x(rect, hours * HOUR), metrics.boundingRect(text).width() + 2
            left = max(rect.left() + 2, x - w / 2)
            p.drawLine(QPointF(x, rect.bottom() - 4), QPointF(x, rect.bottom()))
            if left > last + 6 and left + w <= rect.right():
                p.drawText(QRectF(left, rect.top(), w + 4, rect.height() - 4), int(Qt.AlignmentFlag.AlignVCenter), text)
                last = left + w
        p.restore()


class _Item(QTableWidgetItem):
    """A cell sorted by a value of its own (UserRole), not by its text."""

    def __init__(self, text: str, value: Any, right: bool = False):
        super().__init__(text)
        self.setData(Qt.ItemDataRole.UserRole, value)
        if right:
            self.setTextAlignment(int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter))

    def __lt__(self, other: QTableWidgetItem) -> bool:
        return self.data(Qt.ItemDataRole.UserRole) < other.data(Qt.ItemDataRole.UserRole)


class DeliveryTrialDialog(QDialog):
    """The satellites' ways to the registration, and the pictures' times."""

    def __init__(self, context, plan_dock, parent=None):
        super().__init__(parent)
        fit_text(self)
        self.context = context
        #: 撮像計画: its targets, conditions and satellites.
        self.plan_dock = plan_dock
        self.task = None
        #: Asked for again while calculating (a station ticked meanwhile).
        self._again = False
        self.flows: list = []
        self.shots: list[Shot] = []
        #: The stations unticked: (Flow.key, station ID).
        self.without: set[tuple] = set()
        #: The passes over the stations found so far, by TLE.
        self.contacts: dict = {}
        self.notes: list[str] = []
        self.results: dict[int, tuple[QLabel, QLabel]] = {}
        self.bars = Bars()
        self.setObjectName("SatObsDeliveryTrial")
        self.setWindowTitle(self.tr("入手時間の試算"))
        self.resize(1300, 780)
        self._build()
        self.memory = InputMemory("delivery_trial", {"days": self.days})
        self.memory.restore()
        self.memory.watch()
        time_display.on_change(self._zone_changed)

    # --- The screen -------------------------------------------------------------------------------

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        top = FlowLayout(spacing=8)

        def pair(label: str, *widgets: QWidget) -> QWidget:
            box = QWidget()
            row = QHBoxLayout(box)
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(QLabel(label))
            for w in widgets:
                row.addWidget(w)
            top.addWidget(box)
            return box

        self.target = QComboBox()
        self.target.setMinimumWidth(180)
        self.target.setToolTip(self.tr("撮像計画ドックの対象。オフナディア角・日照などの条件も撮像計画ドックの値で計算"))
        pair(self.tr("対象"), self.target)
        self.start = ZoneTimeEdit(fmt=MINUTES)
        self.start.setCalendarPopup(True)
        self.start_now = NowBoxes(self, (self.start, lambda: None))
        self.days = QComboBox()
        for d in DAYS:
            self.days.addItem(self.tr("{n} 日").format(n=d), d)
        self.days.setCurrentIndex(DAYS.index(14))
        pair(self.tr("期間"), self.start, QLabel(self.tr("から")), self.days)
        self.tree = SatelliteTree(remember_as="delivery_trial", whole_satellites=True)
        self.tree.setMinimumSize(340, 380)
        self.tree.changed.connect(self._count_satellites)
        self.satellites = QToolButton()
        self.satellites.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.satellites.setToolTip(self.tr("試算する衛星を選択（TLE のない衛星も選択可）"))
        menu = QMenu(self.satellites)
        holder = QWidgetAction(menu)
        holder.setDefaultWidget(self.tree)
        menu.addAction(holder)
        self.satellites.setMenu(menu)
        pair(self.tr("衛星"), self.satellites)
        self.assumed = QTimeEdit(QTime(10, 0))
        self.assumed.setDisplayFormat("HH:mm")
        self.assumed.setToolTip(self.tr("TLE のない衛星は撮像の時刻を計算できないため、期間の初日のこの時刻に撮像したものとして計算"))
        self.assumed_box = pair(self.tr("TLE のない衛星の撮像時刻"), self.assumed)
        self.run_button = emphasize(QPushButton(self.tr("計算")), STRONG)
        self.run_button.setDefault(True)
        self.run_button.clicked.connect(lambda: self.run())
        top.addWidget(self.run_button)
        self.csv_button = QPushButton(self.tr("CSV で保存"))
        self.csv_button.setToolTip(self.tr("撮像機会ごとの見込みを CSV で保存"))
        self.csv_button.setAutoDefault(False)
        self.csv_button.clicked.connect(lambda: self.save_csv())
        top.addWidget(self.csv_button)
        layout.addLayout(top)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.status)

        split = QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        upper = QWidget()
        column = QVBoxLayout(upper)
        column.setContentsMargins(0, 0, 0, 0)
        heading = QLabel("<b>{a}</b>　{b}".format(a=self.tr("衛星ごとの流れ"), b=self.tr("地上局のチェックを外すと、その局なしで計算（登録内容は変わらない）")))
        heading.setWordWrap(True)
        column.addWidget(heading)
        self.flow_area = QScrollArea()
        self.flow_area.setWidgetResizable(True)
        self.flow_area.setMinimumHeight(110)
        column.addWidget(self.flow_area, 1)
        split.addWidget(upper)

        lower = QWidget()
        column = QVBoxLayout(lower)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(QLabel("<b>{a}</b>　{b}".format(a=self.tr("撮像機会ごとの見込み"), b=self.tr("目盛りは撮像からの時間"))))
        self.legend = QWidget()
        FlowLayout(self.legend, spacing=12)
        column.addWidget(self.legend)
        self.table = QTableWidget(0, len(HEAD))
        self.table.setHorizontalHeader(_BarHeader(self.bars, self.table))
        self.table.setHorizontalHeaderLabels([self.tr(h) if h else "" for h in HEAD])
        self.table.setItemDelegateForColumn(BAR, _BarDelegate(self.bars, self.table))
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setMinimumHeight(140)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(BAR, QHeaderView.ResizeMode.Stretch)
        header.setMinimumSectionSize(60)
        header.setSortIndicator(IMAGED, Qt.SortOrder.AscendingOrder)
        self.table.verticalHeader().setDefaultSectionSize(self.table.fontMetrics().height() + 10)
        self.table.itemSelectionChanged.connect(self._show_path)
        column.addWidget(self.table, 1)
        self.path = QLabel()
        self.path.setWordWrap(True)
        self.path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.path.setMinimumHeight(self.path.fontMetrics().height() * 2 + 4)
        column.addWidget(self.path)
        split.addWidget(lower)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        split.setSizes([270, 400])
        layout.addWidget(split, 1)
        self._count_satellites()
        self._render()

    def open_for(self) -> None:
        """Shown with the imaging plan's targets as they are now, and calculated."""
        dock = self.plan_dock
        dock.list_targets()
        self.target.clear()
        for i in range(dock.target.count()):
            # (Moving targets are planned hour by hour, in their dock only.)
            if dock.target.itemData(i) != "moving":
                self.target.addItem(dock.target.itemText(i), dock.target.itemData(i))
        self.target.setCurrentIndex(max(0, self.target.findData(dock.target.currentData())))
        self.show()
        self.raise_()
        self.run()

    def _count_satellites(self) -> None:
        on, every = self.tree.choice.tally()
        self.satellites.setText(self.tr("{on} / {all} 機").format(on=on, all=every))
        self.assumed_box.setVisible(any(not s.tle1 for s in self.tree.checked()))

    # --- Calculating --------------------------------------------------------------------------------

    def run(self) -> None:
        """Reads the tables again and calculates the satellites chosen over the targets and the days."""
        if self.task is not None:
            return
        self._running(True)
        self.status.setText(self.tr("衛星カタログを取得中…"))
        self.plan_dock.load_catalog(self._calculate, self._failed)

    def _running(self, on: bool) -> None:
        self.run_button.setEnabled(not on)
        self.csv_button.setEnabled(not on and bool(self.shots))

    def _failed(self, message: str) -> None:
        self.task = None
        self._running(False)
        self.status.setText(self.tr("計算の取消") if message == "取消" else self.tr("計算に失敗: {m}").format(m=message))

    def _targets(self) -> Any:
        """The imaging plan's targets of the choice here, or why there are none."""
        dock = self.plan_dock
        at = dock.target.findData(self.target.currentData())
        if at >= 0 and at != dock.target.currentIndex():
            dock.target.setCurrentIndex(at)
        if dock.target.currentData() == "click" and not dock.clicked:
            return self.tr("対象の地点が未指定。撮像計画ドックの「地図で指定」で地点を指定するか、対象にレイヤーを選択")
        return dock.targets()

    def _assumed_ms(self, start: float) -> float:
        """The first moment from the start on that has the time of day given for the satellites without a TLE."""
        day, at = time_display.at(start), self.assumed.time()
        ms = time_display.ms_at(day.year, day.month, day.day, at.hour(), at.minute())
        return float(ms if ms >= start - 60_000 else ms + 24 * HOUR)

    def _calculate(self) -> None:
        dock = self.plan_dock
        self.tree.set([*dock.catalog_sats, *dock.pasted(), *dock.orbitless])
        self._count_satellites()
        # (Those with an orbit first: the plan's numbers are theirs.)
        chosen = sorted(self.tree.checked(), key=lambda s: not s.tle1)
        if not chosen:
            self._running(False)
            self.status.setText(self.tr("衛星が未選択"))
            return
        targets = self._targets()
        self.start_now.refresh()
        start = float(self.start.ms())
        options = replace(dock.plan_options(), start=start, end=start + self.days.currentData() * 24 * HOUR)
        assumed, without = self._assumed_ms(start), set(self.without)
        client, systems = self.context.esri(), system_names(self.context.config.request_exports)
        abandon(self.task)
        self.status.setText(self.tr("計算中…"))

        def work(task):
            def progress(share: float) -> None:
                task.check()
                task.progress(share * 100)

            network, problem = self.context.read_network(client, task.isCanceled, anew=True)
            task.check()
            if network is None:
                raise EsriError(problem or self.tr("地上局の表が未設定（管理者に連絡: groundStations）"))
            notes = [problem] if problem else []
            flows, of = flows_of(chosen, network, systems)
            notes += network.problems
            # Only satellites with a station are planned.
            planned = [i for i, sat in enumerate(chosen) if sat.tle1 and flows[of[i]].routes]
            shots: list[Shot] = []
            if planned and not isinstance(targets, str):
                outages, _problem = self.context.read_outages(client, task.isCanceled)
                sats = attach([chosen[i] for i in planned], outages, systems)
                result = plan_access(sats, targets, options, lambda share: progress(share * 0.8))
                leave_out(result, sats, time.time() * 1000)
                notes += result.problems
                shots = shots_of(result.opportunities, targets, [of[i] for i in planned])
            shots += assumed_shots(flows, assumed)
            contacts: dict = {}
            deliver_shots(shots, flows, without, contacts, lambda share: progress(0.8 + share * 0.2))
            return flows, shots, contacts, notes

        def done(found) -> None:
            self.task = None
            self.flows, self.shots, self.contacts, self.notes = found
            if isinstance(targets, str):
                self.notes.insert(0, targets)
            self._running(False)
            self._render()
            if self._again:
                self._deliver()

        self.task = run_task(self.tr("入手時間の試算"), work, done, self._failed)

    def _tick(self, flow, station: str, on: bool) -> None:
        """A station of a satellite ticked or not: calculated again with the passes already found."""
        (self.without.discard if on else self.without.add)((flow.key, station))
        self._deliver()

    def _deliver(self) -> None:
        if self.task is not None:
            self._again = True
            return
        self._again = False
        shots, flows, without, contacts = [replace(s) for s in self.shots], self.flows, set(self.without), self.contacts

        def work(task):
            deliver_shots(shots, flows, without, contacts, lambda _share: task.check())

        def done(_none) -> None:
            self.task = None
            if flows is self.flows:
                self.shots = shots
                self._running(False)
                self._render_results()
            if self._again:
                self._deliver()

        self.task = run_task(self.tr("入手時間の試算"), work, done, self._failed, hidden=True)

    # --- Showing ----------------------------------------------------------------------------------------

    def _render(self) -> None:
        """Everything: the ways, the legend, the pictures."""
        self.bars.set(self.shots, step_names(self.flows))
        self._render_flows()
        self._render_legend()
        self._render_results()

    def _box(self, title: str, *lines: str, colour: Optional[QColor] = None) -> QFrame:
        """A stop of a satellite's way: its name in bold, what is told of it under it, its colour at its left."""
        box = QFrame()
        box.setObjectName("stop")
        line = _muted(box)
        edge = f"border-left: 4px solid {colour.name()};" if colour is not None else ""
        theme.tint(box, f"QFrame#stop {{ border: 1px solid rgba({line.red()},{line.green()},{line.blue()},90); border-radius: 4px; {edge} }}")
        inside = QVBoxLayout(box)
        inside.setContentsMargins(8, 4, 8, 4)
        inside.setSpacing(1)
        inside.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        if title:
            head = QLabel()
            head.setTextFormat(Qt.TextFormat.PlainText)
            head.setText(title)
            font = head.font()
            font.setBold(True)
            head.setFont(font)
            inside.addWidget(head)
        for text in lines:
            if text:
                inside.addWidget(self._note(text))
        return box

    def _note(self, text: str) -> QLabel:
        label = QLabel()
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText(text)
        palette = label.palette()
        palette.setColor(QPalette.ColorRole.WindowText, _muted(label))
        label.setPalette(palette)
        return label

    def _system_label(self, code: str) -> str:
        return next((s.label for s in self.context.config.request_exports if s.system == code), code)

    def _render_flows(self) -> None:
        """One line a satellite (more when its stations' pictures go through other steps), the same step in one column."""
        body = QWidget()
        grid = QGridLayout(body)
        grid.setContentsMargins(8, 6, 8, 6)
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(6)
        self.results = {}
        dark, names = _dark(self), self.bars.names
        last = 6 + 2 * len(names)
        row = 0
        for i, flow in enumerate(self.flows):
            if not flow.routes:
                continue
            system = self._system_label(flow.system) if flow.system else self.tr("システムなし")
            for k, (steps, routes) in enumerate(flow.lines()):
                if k == 0:
                    grid.addWidget(self._box(flow.name, "・".join([flow.kind, system, *([self.tr("TLE なし")] if flow.orbitless else [])])), row, 0)
                grid.addWidget(QLabel("→"), row, 1)
                stations = self._box("")
                for route in routes:
                    box = QCheckBox(route.station.name.replace("&", "&&"))
                    box.setChecked((flow.key, route.station.id) not in self.without)
                    box.setToolTip(plain_tip("\n".join(t for t in (
                        self.tr("最低仰角 {e}°").format(e=js_round(route.station.min_elevation)), route.station.operator, route.station.note,
                        self.tr("この衛星だけに登録された地上局") if route.link.satellite else self.tr("システムに登録された地上局")) if t)))
                    box.toggled.connect(lambda on, f=flow, s=route.station.id: self._tick(f, s, on))
                    stations.layout().addWidget(box)
                    if flow.orbitless:
                        stations.layout().addWidget(self._note(wait_text(route)))
                grid.addWidget(stations, row, 2)
                grid.addWidget(QLabel("→"), row, 3)
                grid.addWidget(self._box(self.tr("受信"), receive_text(routes), colour=self.bars.colour(RECEIVE, "", dark)), row, 4)
                by_name = {s.name: s for s in steps}
                for n, name in enumerate(names):
                    step = by_name.get(name)
                    # (A step not gone through: the arrow goes on under it.)
                    grid.addWidget(QLabel("→"), row, 5 + 2 * n)
                    if step is not None:
                        box = self._box(name, minutes_text(step), step.hours_text(), colour=self.bars.colour(STEP, name, dark))
                        if step.source:
                            box.setToolTip(plain_tip(self.tr("統計の出典: {s}").format(s=step.source)))
                        grid.addWidget(box, row, 6 + 2 * n)
                grid.addWidget(QLabel("→"), row, last - 1)
                grid.addWidget(self._box(self.tr("登録")), row, last)
                if k == 0:
                    result = QWidget()
                    column = QVBoxLayout(result)
                    column.setContentsMargins(10, 0, 0, 0)
                    column.setSpacing(0)
                    head, value = self._note(""), QLabel()
                    font = value.font()
                    font.setBold(True)
                    font.setPointSizeF(font.pointSizeF() * 1.25)
                    value.setFont(font)
                    column.addWidget(head)
                    column.addWidget(value)
                    grid.addWidget(result, row, last + 1)
                    self.results[i] = (head, value)
                row += 1
        none = [flow.name for flow in self.flows if not flow.routes]
        if none:
            label = self._note(self.tr("下ろせる地上局なし: {names}").format(names="、".join(none)))
            label.setWordWrap(True)
            grid.addWidget(label, row, 0, 1, last + 2)
            row += 1
        if not self.flows:
            grid.addWidget(self._note(self.tr("「計算」を押すと、衛星ごとに地上局と処理の工程を表示")), row, 0, 1, last + 2)
            row += 1
        grid.setColumnStretch(last + 2, 1)
        grid.setRowStretch(row, 1)
        self.flow_area.setWidget(body)

    def _render_legend(self) -> None:
        layout = self.legend.layout()
        while layout.count():
            delete_later(layout.takeAt(0).widget())
        dark = _dark(self)
        ink = self.palette().color(QPalette.ColorRole.Text)
        entries = [(WAIT, "", self.tr("受信が始まるまで")), (RECEIVE, "", self.tr("受信")), *((STEP, n, n) for n in self.bars.names)]
        if any(r.steps and any(s.hours or s.weekdays for s in r.steps) for f in self.flows for r in f.routes):
            entries.append((OFF_HOURS, "", self.tr("稼働時間を待つ")))
        entries += [("usual", "", self.tr("登録（標準）")), ("long", "", self.tr("長めにかかったとき"))]
        for kind, step, text in entries:
            picture = QPixmap(22, 12)
            picture.fill(Qt.GlobalColor.transparent)
            p = QPainter(picture)
            if kind == "usual":
                p.fillRect(QRectF(10, 0, 2, 12), ink)
            elif kind == "long":
                whisker = QColor(ink)
                whisker.setAlpha(140)
                p.fillRect(QRectF(0, 5, 22, 2), whisker)
            else:
                self.bars.fill(p, QRectF(0, 0, 22, 12), kind, step, dark)
            p.end()
            entry = QWidget()
            row = QHBoxLayout(entry)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(4)
            swatch, name = QLabel(), QLabel()
            swatch.setPixmap(picture)
            name.setTextFormat(Qt.TextFormat.PlainText)
            name.setText(text)
            row.addWidget(swatch)
            row.addWidget(name)
            layout.addWidget(entry)

    def _render_results(self) -> None:
        """The satellites' times and the pictures' rows."""
        self.bars.set(self.shots, self.bars.names)
        for i, (head, value) in self.results.items():
            flow = self.flows[i]
            a, b = typical(self.shots, i).text() if flow.used(self.without) else ("", self.tr("使用する地上局なし"))
            head.setText(a)
            head.setVisible(bool(a))
            value.setText(b)
        chosen = self.chosen()
        table = self.table
        table.setSortingEnabled(False)
        table.blockSignals(True)
        shown = self.shots[:MAX_ROWS]
        with filling(table):
            table.setRowCount(len(shown))
            bold = table.font()
            bold.setBold(True)
            never = float("inf")
            for row, shot in enumerate(shown):
                flow, d = self.flows[shot.flow], shot.delivery
                imaged = time_display.text(shot.imaged, "%m/%d %H:%M")
                if shot.assumed:
                    imaged = (self.tr("{t}（仮定）") if d is None or d.waited else self.tr("受信 {t}（仮定）")).format(t=imaged)
                cells = [
                    _Item(imaged, shot.imaged), _Item(flow.name, flow.name), _Item(shot.target, shot.target),
                    _Item(d.station.name if d else self.tr("24 時間以内の受信なし"), d.station.name if d else ""),
                    _Item("", taken_ms(d) if d else never),
                    _Item(day_clock(d.registered, d.imaged) if d else "—", d.registered if d else never, True),
                    _Item(day_clock(d.registered_long, d.imaged) if d else "—", d.registered_long if d else never, True),
                    _Item(span_text(taken_ms(d)) if d else "—", taken_ms(d) if d else never, True),
                ]
                cells[REGISTERED].setFont(bold)
                tip = plain_tip("\n".join([self.tr("標準"), *way_lines(d), "", self.tr("長め"), *way_lines(d, long=True)])) if d else ""
                for column, cell in enumerate(cells):
                    cell.setData(SHOT, shot)
                    if tip:
                        cell.setToolTip(tip)
                    table.setItem(row, column, cell)
        table.setColumnHidden(TARGET, len({s.target for s in self.shots if not s.assumed}) < 2)
        table.setSortingEnabled(True)
        table.blockSignals(False)
        self._choose(chosen)
        table.horizontalHeader().viewport().update()
        self.csv_button.setEnabled(self.task is None and bool(self.shots))
        self._tell()

    def _tell(self) -> None:
        if not self.flows:
            return
        n, flows = len(self.shots), len({s.flow for s in self.shots})
        text = self.tr("撮像機会 {n} 回・衛星 {s} 機（オフナディア角・日照などの条件は撮像計画ドックの値）").format(n=n, s=flows)
        if n > MAX_ROWS:
            text += self.tr("。表示は先頭 {m} 回（CSV はすべて）").format(m=MAX_ROWS)
        if self.notes:
            text += "。" + "、".join(self.notes[:3]) + (self.tr(" ほか {n} 件").format(n=len(self.notes) - 3) if len(self.notes) > 3 else "")
        self.status.setText(text)
        self.status.setToolTip(plain_tip("\n".join(self.notes)) if len(self.notes) > 3 else "")
        classification.hold("入手時間の試算", {f.level for f in self.flows} if self.isVisible() else ())

    def chosen(self) -> Optional[Shot]:
        """The picture whose row is chosen."""
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() is not None else []
        item = self.table.item(rows[0].row(), 0) if rows else None
        return item.data(SHOT) if item is not None else None

    def _choose(self, shot: Optional[Shot]) -> None:
        """The row of the picture chosen before (the same satellite, target and time), else the first."""
        rows = range(self.table.rowCount())
        same = (lambda s: (s.flow, s.target, s.imaged))
        at = next((r for r in rows if shot is not None and same(self.table.item(r, 0).data(SHOT)) == same(shot)), 0)
        if self.table.rowCount():
            self.table.selectRow(at)
        self._show_path()

    def _show_path(self) -> None:
        shot = self.chosen()
        self.path.setText("" if shot is None else "　→　".join(path_parts(shot, self.flows[shot.flow].name)))

    def _zone_changed(self) -> None:
        try:
            self._render_results()
        except RuntimeError:  # (its window closed)
            time_display.forget(self._zone_changed)

    # --- Out -----------------------------------------------------------------------------------------------

    def save_csv(self, path: Optional[str] = None) -> None:
        if not self.shots:
            return
        level = classification.of_items("delivery-trial-csv", {self.flows[s.flow].level for s in self.shots})
        if not path:
            day = time_display.day_text(self.start.ms()).replace("-", "")
            path, _ = QFileDialog.getSaveFileName(self, self.tr("CSV で保存"), classification.file_name(f"delivery-trial_{day}.csv", level),
                                                  self.tr("CSV (*.csv)"))
        if not path:
            return
        failed = save_text(path, trial_csv(self.shots, self.flows, self._system_label), newline="", what="delivery-trial-csv", level=level)
        self.status.setText(self.tr("CSV は保存不可: {m}").format(m=failed) if failed
                            else self.tr("撮像機会 {n} 件を CSV で保存").format(n=len(self.shots)))

    def hideEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        super().hideEvent(event)
        classification.hold("入手時間の試算", ())

    def done(self, result: int) -> None:
        # (Its answer dropped: opened again before it has stopped, the window calculates anew.)
        abandon(self.task)
        self.task = None
        self._running(False)
        super().done(result)
