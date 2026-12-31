"""
「可動部の状態」 (観測記録 ▸ 可動部の状態…; tsudo 2026-12-01, 平面図で記録する形に作り直し; core/obs/part_stats.py): the
movable parts of a class's things over a period, in the view or anywhere:

- いまの一覧: a thing a row, a part a column: its latest record's state (and angle), in the state's colour, 「●」
  where it changed from the thing's record before (a double click opens the record);
- 状態の推移: of one part, how many things were in each state per day or week (stacked bars, 記録なし hatched), and
  how far each state's count of the latest day is from 平常 (the 8 days before it; 急増 in red);
- 変わった記録: the records whose part changed (its state, its position by 10% of its rail or more, its angle by 30° or
  more, its number).

The records are those of the class and below in the period (and the 30 days before it, for what a part was before
the first change), asked of a shared store in a task, a local store's from those read.
"""
from __future__ import annotations

import math
import time
from typing import Optional

from qgis.PyQt.QtCore import QPointF, QRectF, Qt
from qgis.PyQt.QtGui import QBrush, QColor, QFont, QPainter, QPen
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton, QScrollArea, QSizePolicy,
    QTabWidget, QTableWidget, QTableWidgetItem, QToolTip, QVBoxLayout, QWidget,
)

from . import theme
from ..core.obs.api import Observation, PartDef, RecordQuery
from ..core import time_display
from ..core.obs.api import (
    PART_UNITS as UNITS, NowRow, PartBoard, angle_text, classes_with_parts, kind_of, now_table,
    part_board, part_changes, part_text, pos_text,
)
from ..core.dashboard import BASELINE
from ..qgis_io.tasks import run_task
from .docks import plain_label, plain_tip
from .fit import fit_text

NO_RECORD = "#9ca3af"
GRID = "#d0d7de"
TEXT = "#24292f"
MUTED = "#57606a"
SURGE = "#cf222e"

LEFT = 44
RIGHT = 14
BARS_H = 150
SPARK_W = 110
DAY = 86_400_000
#: The periods offered (days).
PERIODS = ((7, "7 日"), (30, "30 日"), (90, "90 日"), (365, "1 年"))
#: How far before the period the records are read (what a part was before its first change in it).
LOOK_BACK = 30 * DAY


def _day(t: float, unit: str) -> str:
    d = time_display.at(t)
    return f"{d.month}/{d.day}" + ("〜" if unit == "week" else "")


def _brush(color: Optional[str]) -> QBrush:
    """A state's fill: its colour; 記録なし (None) hatched grey."""
    if color is None:
        return QBrush(QColor(NO_RECORD), Qt.BrushStyle.BDiagPattern)
    return QBrush(QColor(color))


class BoardChart(QWidget):
    """The board's pictures (see the module): bars and 平常との差."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.board: Optional[PartBoard] = None
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(420)
        self._bars: list[tuple[QRectF, int]] = []
        self.setFixedHeight(0)

    def set_board(self, board: Optional[PartBoard]) -> None:
        self.board = board if board is not None and board.starts else None
        self.setFixedHeight(self._height() if self.board else 0)
        self.update()

    # ---- the layout ------------------------------------------------------------------------------

    def _line(self) -> int:
        return self.fontMetrics().height() + 2

    def _legend_rows(self, width: float) -> list[list[tuple[str, Optional[str], float]]]:
        fm = self.fontMetrics()
        rows: list[list] = [[]]
        x = 8.0
        for s in self.board.states:
            w = 14 + fm.horizontalAdvance(s) + 12
            if rows[-1] and x + w > width - RIGHT:
                rows.append([])
                x = 8.0
            rows[-1].append((s, self.board.color_of(s), x))
            x += w
        return rows

    def _bars_h(self) -> int:
        line = self._line()
        return line + len(self._legend_rows(max(self.width(), 420))) * line + 10 + BARS_H + line + 12

    def _trends_h(self) -> int:
        return (self._line() + len(self.board.trends) * (self._line() + 4) + 12) if self.board.trends else 0

    def _height(self) -> int:
        return self._bars_h() + self._trends_h()

    @staticmethod
    def _trend_text(t) -> str:
        return f"直近 {t.latest}・平常 {t.normal:.1f}・差 {t.change:+.1f}"

    def resizeEvent(self, event) -> None:  # noqa: N802 (Qt)
        super().resizeEvent(event)
        if self.board is not None:
            h = self._height()
            if h != self.height():
                self.setFixedHeight(h)

    # ---- drawing ---------------------------------------------------------------------------------

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt)
        if self.board is None:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        y = self._draw_bars(p, 0)
        if self.board.trends:
            self._draw_trends(p, y)
        p.end()

    def _title(self, p: QPainter, y: float, text: str, x: float = 0) -> float:
        font = QFont(self.font())
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor(TEXT))
        p.drawText(QRectF(x + 8, y, self.width() - x - 16, self._line()), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
        p.setFont(self.font())
        return y + self._line()

    def _draw_bars(self, p: QPainter, y: float) -> float:
        b = self.board
        unit = UNITS[b.unit]
        y = self._title(p, y, f"状態ごとの対象物の数（{unit}ごと。1 対象物 1 {unit} 1 件）")
        line = self._line()
        for row in self._legend_rows(self.width()):
            for text, color, x in row:
                p.fillRect(QRectF(x, y + line / 2 - 5, 10, 10), _brush(color))
                p.setPen(QPen(QColor(MUTED), 0.6))
                p.drawRect(QRectF(x, y + line / 2 - 5, 10, 10))
                p.setPen(QColor(TEXT))
                p.drawText(QRectF(x + 14, y, 400, line), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
            y += line
        top, bottom = y + 10, y + 10 + BARS_H
        n = len(b.starts)
        most = max((b.total(i) for i in range(n)), default=0) or 1
        left, right = LEFT, self.width() - RIGHT
        p.setPen(QPen(QColor(GRID), 1))
        for k in (0, 0.5, 1):
            yy = bottom - (bottom - top) * k
            p.drawLine(QPointF(left, yy), QPointF(right, yy))
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(0, yy - line / 2, left - 6, line), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       f"{most * k:g}" if k != 0.5 or most >= 2 else "")
            p.setPen(QPen(QColor(GRID), 1))
        step = (right - left) / n
        gap = min(3.0, step * 0.2)
        self._bars = []
        for i in range(n):
            x = left + i * step
            base = bottom
            for s in b.states:
                c = b.counts[s][i]
                if not c:
                    continue
                h = (bottom - top) * c / most
                rect = QRectF(x + gap / 2, base - h, max(1.0, step - gap), h)
                p.fillRect(rect, _brush(b.color_of(s)))
                base -= h
            self._bars.append((QRectF(x, top, step, bottom - top), i))
        # The dates below: as many as fit.
        fm = self.fontMetrics()
        every = max(1, math.ceil((fm.horizontalAdvance("12/31〜") + 10) / step))
        p.setPen(QColor(MUTED))
        for i in range(0, n, every):
            x = left + i * step
            p.drawText(QRectF(x - 2, bottom + 2, step * every, line), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       _day(b.starts[i], b.unit))
        return bottom + line + 12

    def _draw_trends(self, p: QPainter, y: float) -> float:
        b = self.board
        unit = UNITS[b.unit]
        y = self._title(p, y, f"平常との差（直近の 1 {unit}と、その前の {BASELINE} {unit}の平均）")
        line = self._line()
        fm = self.fontMetrics()
        name_w = max((fm.horizontalAdvance(t.key) for t in b.trends), default=40) + 24
        for t in b.trends:
            p.fillRect(QRectF(8, y + line / 2 - 5, 10, 10), _brush(b.color_of(t.key)))
            p.setPen(QColor(TEXT))
            p.drawText(QRectF(22, y, name_w, line), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, t.key)
            # The counts of the steps, the latest the dot.
            x0, w = 8 + name_w, SPARK_W
            top, h = y + 2, line - 2
            most = max(max(t.counts), 1)
            points = [QPointF(x0 + w * k / max(1, len(t.counts) - 1), top + h - h * c / most) for k, c in enumerate(t.counts)]
            p.setPen(QPen(QColor(GRID), 1, Qt.PenStyle.DashLine))
            normal_y = top + h - h * t.normal / most
            p.drawLine(QPointF(x0, normal_y), QPointF(x0 + w, normal_y))
            p.setPen(QPen(QColor(MUTED), 1.4))
            for a, c in zip(points, points[1:]):
                p.drawLine(a, c)
            p.setBrush(QColor(SURGE if t.surge else TEXT))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(points[-1], 3, 3)
            text = self._trend_text(t)
            p.setPen(QColor(TEXT))
            x = x0 + w + 12
            p.drawText(QRectF(x, y, fm.horizontalAdvance(text) + 4, line), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
            if t.surge:
                x += fm.horizontalAdvance(text) + 10
                font = QFont(self.font())
                font.setBold(True)
                p.setFont(font)
                p.setPen(QColor(SURGE))
                p.drawText(QRectF(x, y, 80, line), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "急増")
                p.setFont(self.font())
            y += line + 4
        return y + 12

    def tip_at(self, pos: QPointF) -> str:
        """What a bar holds (its counts by state)."""
        b = self.board
        if b is None:
            return ""
        for rect, i in self._bars:
            if rect.contains(pos):
                said = "\n".join(f"{s} {b.counts[s][i]}" for s in b.states if b.counts[s][i])
                return f"{_day(b.starts[i], b.unit).rstrip('〜')}{'の週' if b.unit == 'week' else ''}: {b.total(i)} 件\n{said}".strip()
        return ""

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 (Qt)
        text = self.tip_at(event.position() if hasattr(event, "position") else QPointF(event.pos()))
        if text:
            QToolTip.showText(event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos(), text, self)
        else:
            QToolTip.hideText()


class PartsBoardDialog(QDialog):
    """「可動部の状態」 (see the module); one kept by the 観測記録 dock."""

    def __init__(self, dock, parent: Optional[QWidget] = None):
        super().__init__(parent)
        fit_text(self)
        self.dock = dock
        self.setWindowTitle(self.tr("可動部の状態"))
        self.setWindowFlag(Qt.WindowType.Window, True)
        self.setModal(False)
        self.resize(860, 760)
        self.board: Optional[PartBoard] = None
        self.rows: list[NowRow] = []
        self.changes: list = []
        #: The records read last (the part chosen is counted again from them), and the period.
        self.records: list[Observation] = []
        self._period: tuple[float, float] = (0.0, 0.0)
        self._asked = 0
        layout = QVBoxLayout(self)

        filters = QHBoxLayout()
        self.class_select = QComboBox()
        self.class_select.setToolTip(self.tr("平面図のある分類（その分類以下の記録を集計）"))
        self.class_select.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.period_select = QComboBox()
        for days, text in PERIODS:
            self.period_select.addItem(self.tr("直近 {t}").format(t=text), days)
        self.period_select.setCurrentIndex(1)
        self.view_check = QCheckBox(self.tr("表示範囲のみ"))
        self.view_check.setToolTip(self.tr("地図に表示している範囲の記録のみを集計（変更後は「集計」を押す）"))
        self.count_button = QPushButton(self.tr("集計"))
        self.count_button.setToolTip(self.tr("記録を再取得して集計"))
        filters.addWidget(QLabel(self.tr("分類")))
        filters.addWidget(self.class_select)
        filters.addWidget(self.period_select)
        filters.addWidget(self.view_check)
        filters.addStretch(1)
        filters.addWidget(self.count_button)
        layout.addLayout(filters)

        self.summary = plain_label(QLabel())
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        self.tabs = QTabWidget()
        # いまの一覧: a thing a row, a part a column.
        now = QWidget()
        nl = QVBoxLayout(now)
        note = QLabel(self.tr("各対象物の期間内の最後の記録。● は前の記録から変わった部品（ダブルクリックで記録を開く）"))
        note.setWordWrap(True)
        theme.tint(note, "color: #57606a;")
        nl.addWidget(note)
        self.now_grid = QTableWidget(0, 0)
        self.now_grid.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.now_grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.now_grid.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.now_grid.verticalHeader().setVisible(False)
        nl.addWidget(self.now_grid, 1)
        self.tabs.addTab(now, self.tr("現在の状態"))
        # 状態の推移: of one part.
        trend = QWidget()
        tl = QVBoxLayout(trend)
        choose = QHBoxLayout()
        self.part_select = QComboBox()
        self.part_select.setToolTip(self.tr("推移を表示する部品"))
        self.unit_select = QComboBox()
        self.unit_select.addItem(self.tr("自動"), "")
        for key, text in UNITS.items():
            self.unit_select.addItem(self.tr("{u}ごと").format(u=text), key)
        choose.addWidget(QLabel(self.tr("部品")))
        choose.addWidget(self.part_select)
        choose.addWidget(self.unit_select)
        choose.addStretch(1)
        tl.addLayout(choose)
        self.chart = BoardChart()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.chart)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        tl.addWidget(scroll, 1)
        self.tabs.addTab(trend, self.tr("状態の推移"))
        # 変わった記録.
        self.changes_table = QTableWidget(0, 6)
        self.changes_table.setHorizontalHeaderLabels([self.tr("撮像日時"), self.tr("対象物"), self.tr("部品"), self.tr("変化"),
                                                      self.tr("現在の値"), self.tr("記録者")])
        self.changes_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.changes_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.changes_table.verticalHeader().setVisible(False)
        self.changes_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.changes_table.setToolTip(self.tr("新しい順。ダブルクリックで記録を開く"))
        self.tabs.addTab(self.changes_table, self.tr("変化の記録"))
        layout.addWidget(self.tabs, 1)

        buttons = QHBoxLayout()
        self.thing_button = QPushButton(self.tr("対象物の詳細"))
        self.thing_button.setToolTip(self.tr("選択した対象物の流れ（可動部の推移）"))
        self.thing_button.setEnabled(False)
        close = QPushButton(self.tr("閉じる"))
        buttons.addWidget(self.thing_button)
        buttons.addStretch(1)
        buttons.addWidget(close)
        layout.addLayout(buttons)

        self.class_select.currentIndexChanged.connect(self._fill_parts)
        self.part_select.currentIndexChanged.connect(lambda _i: self._count_part())
        self.unit_select.currentIndexChanged.connect(lambda _i: self._count_part())
        self.period_select.currentIndexChanged.connect(lambda _i: self.reload())
        self.count_button.clicked.connect(self.reload)
        self.now_grid.cellDoubleClicked.connect(lambda r, _c: self._open(self._now_record(r)))
        self.now_grid.itemSelectionChanged.connect(self._chosen_changed)
        self.changes_table.cellDoubleClicked.connect(lambda r, _c: self._open(self._change_record(r)))
        self.changes_table.itemSelectionChanged.connect(self._chosen_changed)
        self.tabs.currentChanged.connect(lambda _i: self._chosen_changed())
        self.thing_button.clicked.connect(self._open_thing)
        close.clicked.connect(self.close)

    # ---- the choices -----------------------------------------------------------------------------------------------

    def show_again(self) -> None:
        """Shown (its classes read again), in front, and counted."""
        self.fill_classes()
        self.show()
        self.raise_()
        self.activateWindow()

    def fill_classes(self) -> None:
        """The classes with a plan of their own (分類体系 of the dock's store); the one chosen kept."""
        book = self.dock.book
        was = self.class_select.currentData()
        self.class_select.blockSignals(True)
        self.class_select.clear()
        for path in classes_with_parts(book.taxonomy()) if book is not None else []:
            self.class_select.addItem(kind_of(path), path)
        at = self.class_select.findText(kind_of(was)) if was else -1
        self.class_select.setCurrentIndex(max(0, at))
        self.class_select.blockSignals(False)
        self._fill_parts()

    def _defs(self) -> list[PartDef]:
        book, path = self.dock.book, self.class_select.currentData()
        return book.class_parts(path) if book is not None and path else []

    def _own(self, o: Observation) -> list[PartDef]:
        """The parts a record's thing has (its individual's own plan first): one it does not have is not 記録なし."""
        return self.dock.book.parts_of(o) if self.dock.book is not None else []

    def _fill_parts(self, _i: int = 0) -> None:
        was = self.part_select.currentText()
        self.part_select.blockSignals(True)
        self.part_select.clear()
        # (A moving part without states has none to count: its position in 現在の状態 and 変化の記録.)
        for d in [d for d in self._defs() if d.states or not d.moves]:
            self.part_select.addItem(d.name, d.id)
        at = self.part_select.findText(was)
        self.part_select.setCurrentIndex(max(0, at))
        self.part_select.blockSignals(False)
        self.reload()

    def _part(self) -> Optional[PartDef]:
        return next((d for d in self._defs() if d.id == self.part_select.currentData()), None)

    def _unit(self) -> str:
        chosen = self.unit_select.currentData()
        if chosen:
            return chosen
        return "day" if (self.period_select.currentData() or 30) <= 90 else "week"

    # ---- counting --------------------------------------------------------------------------------------------------

    def reload(self) -> None:
        """The records of the class in the period read (a shared store's in a task) and counted."""
        book, path, defs = self.dock.book, self.class_select.currentData(), self._defs()
        if book is None:
            self._show(None, self.tr("観測記録の保存先なし"))
            return
        if not path:
            self._show(None, self.tr("平面図のある分類なし（分類体系の編集で分類に平面図を作成）"))
            return
        if not defs:
            self._show(None, self.tr("この分類の平面図に記録する部品なし"))
            return
        days = self.period_select.currentData() or 30
        end = time.time() * 1000
        first = time_display.at(end - (days - 1) * DAY)
        start = float(time_display.ms_at(first.year, first.month, first.day))
        view = self.dock.images_part.view_box() if self.view_check.isChecked() else None
        if self.view_check.isChecked() and view is None:
            self._show(None, self.tr("地図に表示中のものなし（画像かレイヤーを開くと集計可能）"))
            return
        box = tuple(view) if view is not None else None
        query = RecordQuery(kinds=(kind_of(path),), basis="image", start=start - LOOK_BACK, end=end, box=box, living=True)
        self._asked += 1
        asked = self._asked
        self.summary.setText(self.tr("集計中…"))
        self.count_button.setEnabled(False)

        def work(_task):
            return book.fetch(query)

        def done(records) -> None:
            if asked == self._asked:
                self.count_button.setEnabled(True)
                self.records = list(records)
                self._period = (start, end)
                self._show(self.records)

        def failed(message: str) -> None:
            if asked == self._asked:
                self.count_button.setEnabled(True)
                self._show(None, self.tr("集計に失敗: {m}").format(m=message))

        if not book.scoped:
            try:
                done(work(None))
            except Exception as error:  # noqa: BLE001 (said in the window)
                failed(str(error))
            return
        run_task(self.tr("可動部の状態の集計"), work, done, failed)

    def _show(self, records: Optional[list], note: str = "") -> None:
        defs = self._defs()
        start, end = self._period
        self.rows = now_table(records, defs, start, end, own=self._own) if records is not None else []
        self.changes = part_changes(records, defs, start, own=self._own) if records is not None else []
        self._render_now(defs)
        self._render_changes()
        self._count_part()
        if records is None or not self.rows:
            self.summary.setText(note or self.tr("この期間に記録なし"))
            return
        where = self.tr("・表示範囲") if self.view_check.isChecked() else ""
        self.summary.setText(self.tr("{c}: 対象物 {t}（{a}〜{b}{w}）・変わった記録 {n} 件").format(
            c=kind_of(self.class_select.currentData()), t=len(self.rows), a=_day(start, "day"), b=_day(end, "day"), w=where,
            n=len(self.changes)))

    def _count_part(self) -> None:
        """The chosen part's 推移, counted again from the records read."""
        part = self._part()
        start, end = self._period
        self.board = part_board(self.records, part, self._unit(), start, end, own=self._own) if part is not None and self.records else None
        self.chart.set_board(self.board)

    def _render_now(self, defs: list[PartDef]) -> None:
        g = self.now_grid
        g.clear()
        g.setColumnCount(len(defs) + 2)
        g.setHorizontalHeaderLabels([self.tr("対象物"), *[d.name for d in defs], self.tr("確認日")])
        g.setRowCount(len(self.rows))
        for r, row in enumerate(self.rows):
            name = QTableWidgetItem(row.name)
            name.setData(Qt.ItemDataRole.UserRole, r)
            g.setItem(r, 0, name)
            for c, d in enumerate(defs, start=1):
                # (Said as the thing has the part: its own rail's length and 定位置.)
                v, mine = row.values.get(d.id), row.parts[d.id]
                bits = []
                if v is not None and v.state:
                    bits.append(v.state)
                if v is not None and v.pos is not None:
                    bits.append(pos_text(v.pos, mine))
                if v is not None and v.angle is not None:
                    bits.append(angle_text(v.angle))
                if v is not None and v.value is not None and mine.value_name:
                    bits.append(f"{mine.value_name} {v.value:g}{mine.value_unit}")
                change = row.changes.get(d.id, "")
                item = QTableWidgetItem("・".join(bits) + (" ●" if change else "") if bits else "—" if d.id in row.lacks else self.tr("記録なし"))
                item.setTextAlignment(int(Qt.AlignmentFlag.AlignCenter))
                if v is not None and v.state:
                    color = QColor(mine.color_of(v.state))
                    item.setBackground(QBrush(color))
                    light = (0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()) > 170
                    item.setForeground(QBrush(QColor("#24292f" if light else "#ffffff")))
                elif d.id in row.lacks:
                    item.setForeground(QBrush(QColor("#8b929a")))
                    item.setToolTip(plain_tip(self.tr("{n} の平面図に {p} なし").format(n=row.name, p=d.name)))
                elif v is None:
                    item.setBackground(QBrush(QColor("#eef0f2")))
                    item.setForeground(QBrush(QColor("#6b7280")))
                if change:
                    font = QFont(item.font())
                    font.setBold(True)
                    item.setFont(font)
                    item.setToolTip(plain_tip(self.tr("{p}: {c}（前の記録から）").format(p=d.name, c=change)))
                g.setItem(r, c, item)
            g.setItem(r, len(defs) + 1, QTableWidgetItem(time_display.text(row.record.image_time)[5:10] if row.record.image_time else ""))
        g.resizeColumnsToContents()

    def _render_changes(self) -> None:
        t = self.changes_table
        t.setRowCount(len(self.changes))
        for r, c in enumerate(self.changes):
            o = c.record
            cells = [time_display.text(o.image_time), o.object_name or o.object_id, c.part, c.what, part_text(c.after, c.defined, with_name=False),
                     o.recorded_by]
            for col, text in enumerate(cells):
                t.setItem(r, col, QTableWidgetItem(text or ""))
        t.resizeColumnsToContents()

    # ---- opening ---------------------------------------------------------------------------------------------------

    def _now_record(self, row: int) -> Optional[Observation]:
        return self.rows[row].record if 0 <= row < len(self.rows) else None

    def _change_record(self, row: int) -> Optional[Observation]:
        return self.changes[row].record if 0 <= row < len(self.changes) else None

    def _chosen(self) -> Optional[Observation]:
        if self.tabs.currentIndex() == 0:
            items = self.now_grid.selectedItems()
            return self._now_record(items[0].row()) if items else None
        if self.tabs.currentIndex() == 2:
            rows = self.changes_table.selectionModel().selectedRows() if self.changes_table.selectionModel() else []
            return self._change_record(rows[0].row()) if rows else None
        return None

    def _chosen_changed(self) -> None:
        o = self._chosen()
        self.thing_button.setEnabled(bool(o is not None and o.object_id))

    def _open(self, o: Optional[Observation]) -> None:
        if o is not None:
            self.dock.open_record(o)

    def _open_thing(self) -> None:
        o = self._chosen()
        if o is not None and o.object_id:
            self.dock.open_thing(o.object_id)
