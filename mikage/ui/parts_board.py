"""
「可動部の状態」 (観測記録 ▸ 可動部の状態…; tsudo 2026-12-01 「第二段階と最後まで進んで」, core/obs/part_stats.py):
one part of a class (クレーン's ブーム) over a period, in the view or anywhere: how many things were in each state per
day or week (stacked bars, 記録なし hatched), how far each state's count of the latest day is from 平常 (the 8 days
before it; 急増 in red), which way the parts pointed (a rose of 16 directions, coloured by state), and the things whose
part changed (a double click opens the record).

The records are those of the class and below in the period (and the 30 days before it, for what a part was before
the first change), asked of a shared store in a task, a local store's from those read.
"""
from __future__ import annotations

import math
import time
from datetime import datetime
from typing import Optional

from qgis.PyQt.QtCore import QPointF, QRectF, Qt
from qgis.PyQt.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from qgis.PyQt.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton, QScrollArea, QSizePolicy,
    QTableWidget, QTableWidgetItem, QToolTip, QVBoxLayout, QWidget,
)

from ..core.obs.api import Observation, PartDef, RecordQuery
from ..core.obs.api import (
    PART_SECTOR_NAMES as SECTOR_NAMES, PART_SECTORS as SECTORS, PART_UNITS as UNITS, PartBoard, classes_with_parts,
    definitions_at, kind_of, local_time, part_board, part_text,
)
from ..core.dashboard import BASELINE
from ..qgis_io.tasks import run_task
from .docks import plain_label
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
ROSE_R = 96
DAY = 86_400_000
#: The periods offered (days).
PERIODS = ((7, "7 日"), (30, "30 日"), (90, "90 日"), (365, "1 年"))
#: How far before the period the records are read (what a part was before its first change in it).
LOOK_BACK = 30 * DAY


def _day(t: float, unit: str) -> str:
    d = datetime.fromtimestamp(t / 1000)
    return f"{d.month}/{d.day}" + ("〜" if unit == "week" else "")


def _brush(color: Optional[str]) -> QBrush:
    """A state's fill: its colour; 記録なし (None) hatched grey."""
    if color is None:
        return QBrush(QColor(NO_RECORD), Qt.BrushStyle.BDiagPattern)
    return QBrush(QColor(color))


class BoardChart(QWidget):
    """The board's pictures (see the module): bars, 平常との差, the rose."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.board: Optional[PartBoard] = None
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(420)
        self._bars: list[tuple[QRectF, int]] = []
        self._wedges: list[tuple[QPainterPath, int]] = []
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

    def _trends_w(self) -> float:
        """How wide 平常との差 is drawn (its names, the counts, the text and 急増)."""
        fm = self.fontMetrics()
        b = self.board
        unit = UNITS[b.unit]
        name_w = max((fm.horizontalAdvance(t.key) for t in b.trends), default=40) + 24
        text_w = max((fm.horizontalAdvance(self._trend_text(t)) for t in b.trends), default=0) + fm.horizontalAdvance("急増") + 24
        title_w = fm.horizontalAdvance(f"平常との差（直近の 1 {unit}と、その前の {BASELINE} {unit}の平均）") + 24
        return max(8 + name_w + SPARK_W + 12 + text_w, title_w)

    def _rose_h(self) -> int:
        line = self._line()
        return line + (2 * ROSE_R + 3 * line + 14 if self.board.directions() else line) + 8

    def _beside(self) -> bool:
        """Whether 平常との差 and the rose stand side by side (wide enough for both)."""
        return bool(self.board.trends) and self.width() >= self._trends_w() + 2 * ROSE_R + 140

    def _height(self) -> int:
        if self._beside():
            return self._bars_h() + max(self._trends_h(), self._rose_h())
        return self._bars_h() + self._trends_h() + self._rose_h()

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
        if self._beside():
            split = self._trends_w()
            self._draw_trends(p, y)
            self._draw_rose(p, y, split, self.width() - split)
        else:
            if self.board.trends:
                y = self._draw_trends(p, y)
            self._draw_rose(p, y, 0, self.width())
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
        y = self._title(p, y, f"状態ごとのモノの数（{unit}ごと。1 モノ 1 {unit} 1 件）")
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

    def _draw_rose(self, p: QPainter, y: float, x0: float, width: float) -> None:
        b = self.board
        y = self._title(p, y, "向き（16 方位。状態で色分け）", x0)
        line = self._line()
        self._wedges = []
        if not b.directions():
            p.setPen(QColor(MUTED))
            p.drawText(QRectF(x0 + 8, y, width - 16, line), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       "この期間に向きの記録なし")
            return
        cx, cy = x0 + 8 + line + ROSE_R + 12, y + line + ROSE_R
        totals = [sum(b.rose[s][k] for s in b.states) for k in range(SECTORS)]
        most = max(totals) or 1
        p.setPen(QPen(QColor(GRID), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        for k in (0.5, 1.0):
            r = ROSE_R * math.sqrt(k)
            p.drawEllipse(QPointF(cx, cy), r, r)
        p.drawLine(QPointF(cx - ROSE_R, cy), QPointF(cx + ROSE_R, cy))
        p.drawLine(QPointF(cx, cy - ROSE_R), QPointF(cx, cy + ROSE_R))
        width = 360 / SECTORS
        for k in range(SECTORS):
            inner = 0.0
            for s in b.states:
                c = b.rose[s][k]
                if not c:
                    continue
                outer = inner + c
                path = self._wedge(cx, cy, ROSE_R * math.sqrt(inner / most), ROSE_R * math.sqrt(outer / most), k * width - width / 2 + 1,
                                   k * width + width / 2 - 1)
                p.setPen(QPen(QColor("#ffffff"), 0.8))
                p.setBrush(_brush(b.color_of(s)))
                p.drawPath(path)
                inner = outer
            if totals[k]:
                self._wedges.append((self._wedge(cx, cy, 0, ROSE_R, k * width - width / 2, k * width + width / 2), k))
        p.setPen(QColor(MUTED))
        for text, dx, dy in (("北", 0, -1), ("東", 1, 0), ("南", 0, 1), ("西", -1, 0)):
            x, yy = cx + dx * (ROSE_R + 12), cy + dy * (ROSE_R + line / 2 + 2)
            p.drawText(QRectF(x - 20, yy - line / 2, 40, line), Qt.AlignmentFlag.AlignCenter, text)
        note = QRectF(cx - ROSE_R, cy + ROSE_R + line + 6, 2 * ROSE_R + 80, line)
        p.drawText(note, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"外の円 {most} 件（面積が件数）")

    @staticmethod
    def _wedge(cx: float, cy: float, r0: float, r1: float, a0: float, a1: float) -> QPainterPath:
        """A ring's piece between two directions (degrees from north, clockwise)."""
        def at(r: float, a: float) -> QPointF:
            t = math.radians(a)
            return QPointF(cx + r * math.sin(t), cy - r * math.cos(t))

        path = QPainterPath(at(r0, a0))
        path.lineTo(at(r1, a0))
        # Qt's arcs: degrees counter-clockwise from 3 o'clock.
        path.arcTo(QRectF(cx - r1, cy - r1, 2 * r1, 2 * r1), 90 - a0, -(a1 - a0))
        path.lineTo(at(r0, a1))
        if r0 > 0:
            path.arcTo(QRectF(cx - r0, cy - r0, 2 * r0, 2 * r0), 90 - a1, a1 - a0)
        path.closeSubpath()
        return path

    def tip_at(self, pos: QPointF) -> str:
        """What a bar or a direction holds (its counts by state)."""
        b = self.board
        if b is None:
            return ""
        for rect, i in self._bars:
            if rect.contains(pos):
                said = "\n".join(f"{s} {b.counts[s][i]}" for s in b.states if b.counts[s][i])
                return f"{_day(b.starts[i], b.unit).rstrip('〜')}{'の週' if b.unit == 'week' else ''}: {b.total(i)} 件\n{said}".strip()
        for path, k in self._wedges:
            if path.contains(pos):
                said = "\n".join(f"{s} {b.rose[s][k]}" for s in b.states if b.rose[s][k])
                return f"{SECTOR_NAMES[k]}（{k * 360 / SECTORS:g}°）\n{said}"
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
        self.resize(800, 880)
        self.board: Optional[PartBoard] = None
        self._asked = 0
        layout = QVBoxLayout(self)

        filters = QHBoxLayout()
        self.class_select = QComboBox()
        self.class_select.setToolTip(self.tr("可動部のある分類（その分類以下の記録を数える）"))
        self.class_select.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.part_select = QComboBox()
        self.period_select = QComboBox()
        for days, text in PERIODS:
            self.period_select.addItem(self.tr("直近 {t}").format(t=text), days)
        self.period_select.setCurrentIndex(1)
        self.unit_select = QComboBox()
        self.unit_select.addItem(self.tr("自動"), "")
        for key, text in UNITS.items():
            self.unit_select.addItem(self.tr("{u}ごと").format(u=text), key)
        self.view_check = QCheckBox(self.tr("表示範囲だけ"))
        self.view_check.setToolTip(self.tr("地図に表示している範囲の記録だけを数える（変えたら「集計」）"))
        self.count_button = QPushButton(self.tr("集計"))
        self.count_button.setToolTip(self.tr("記録を読み直して数える"))
        for label, widget in ((self.tr("分類"), self.class_select), (self.tr("可動部"), self.part_select)):
            filters.addWidget(QLabel(label))
            filters.addWidget(widget)
        filters.addWidget(self.period_select)
        filters.addWidget(self.unit_select)
        filters.addWidget(self.view_check)
        filters.addStretch(1)
        filters.addWidget(self.count_button)
        layout.addLayout(filters)

        self.summary = plain_label(QLabel())
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        self.chart = BoardChart()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.chart)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        layout.addWidget(scroll, 5)

        layout.addWidget(QLabel(self.tr("変わったモノ（新しい順。ダブルクリックで記録を開く）")))
        self.changes = QTableWidget(0, 5)
        self.changes.setHorizontalHeaderLabels([self.tr("撮像日時"), self.tr("モノ"), self.tr("変化"), self.tr("今の値"), self.tr("記録者")])
        self.changes.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.changes.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.changes.verticalHeader().setVisible(False)
        self.changes.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.changes, 2)

        buttons = QHBoxLayout()
        self.thing_button = QPushButton(self.tr("モノの詳細"))
        self.thing_button.setToolTip(self.tr("選んだモノの流れ（可動部の推移）"))
        self.thing_button.setEnabled(False)
        close = QPushButton(self.tr("閉じる"))
        buttons.addWidget(self.thing_button)
        buttons.addStretch(1)
        buttons.addWidget(close)
        layout.addLayout(buttons)

        self.class_select.currentIndexChanged.connect(self._fill_parts)
        self.part_select.currentIndexChanged.connect(lambda _i: self.reload())
        self.period_select.currentIndexChanged.connect(lambda _i: self.reload())
        self.unit_select.currentIndexChanged.connect(lambda _i: self.reload())
        self.count_button.clicked.connect(self.reload)
        self.changes.cellDoubleClicked.connect(lambda r, _c: self._open(r))
        self.changes.itemSelectionChanged.connect(lambda: self.thing_button.setEnabled(bool(self._chosen())))
        self.thing_button.clicked.connect(self._open_thing)
        close.clicked.connect(self.close)

    # ---- the choices -----------------------------------------------------------------------------

    def show_again(self) -> None:
        """Shown (its classes read again), in front, and counted."""
        self.fill_classes()
        self.show()
        self.raise_()
        self.activateWindow()

    def fill_classes(self) -> None:
        """The classes with movable parts (分類体系 of the dock's store); the one chosen kept."""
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
        return definitions_at(book.taxonomy(), path) if book is not None and path else []

    def _fill_parts(self, _i: int = 0) -> None:
        was = self.part_select.currentText()
        self.part_select.blockSignals(True)
        self.part_select.clear()
        for d in self._defs():
            if d.records():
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

    # ---- counting --------------------------------------------------------------------------------

    def reload(self) -> None:
        """The records of the class in the period read (a shared store's in a task) and counted."""
        book, part, path = self.dock.book, self._part(), self.class_select.currentData()
        if book is None:
            self._show(None, self.tr("観測記録の保存先なし"))
            return
        if not path:
            self._show(None, self.tr("可動部のある分類なし（分類体系の編集で分類に可動部を追加）"))
            return
        if part is None:
            self._show(None, self.tr("この分類の可動部なし"))
            return
        days = self.period_select.currentData() or 30
        end = time.time() * 1000
        start = float(datetime.fromtimestamp((end - (days - 1) * DAY) / 1000).replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)
        box = tuple(self.dock.view_box()) if self.view_check.isChecked() else None
        query = RecordQuery(kinds=(kind_of(path),), basis="image", start=start - LOOK_BACK, end=end, box=box, living=True)
        unit = self._unit()
        self._asked += 1
        asked = self._asked
        self.summary.setText(self.tr("集計中…"))
        self.count_button.setEnabled(False)

        def work(_task):
            return part_board(book.fetch(query), part, unit, start, end)

        def done(board: PartBoard) -> None:
            if asked == self._asked:
                self.count_button.setEnabled(True)
                self._show(board)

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

    def _show(self, board: Optional[PartBoard], note: str = "") -> None:
        self.board = board
        self.chart.set_board(board)
        self.changes.setRowCount(0)
        if board is None or not board.starts:
            self.summary.setText(note or self.tr("この期間に記録なし"))
            return
        unit = UNITS[board.unit]
        first, last = _day(board.starts[0], "day"), _day(board.starts[-1], board.unit)
        where = self.tr("・表示範囲") if self.view_check.isChecked() else ""
        self.summary.setText(self.tr("{p}: モノ {t}・記録 {r} 件（{a}〜{b}、{u}ごと{w}）・変化 {c} 件").format(
            p=board.part.name, t=board.things, r=board.records, a=first, b=last.rstrip("〜"), u=unit, w=where, c=len(board.changes)))
        self.changes.setRowCount(len(board.changes))
        for r, c in enumerate(board.changes):
            o = c.record
            cells = [local_time(o.image_time), o.object_name or o.object_id, c.what, self._now_text(c), o.recorded_by]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text or "")
                if col == 0:
                    item.setData(Qt.ItemDataRole.UserRole, r)
                self.changes.setItem(r, col, item)
        self.changes.resizeColumnsToContents()

    @staticmethod
    def _now_text(c) -> str:
        return part_text(c.after, with_name=False)

    def _chosen(self) -> Optional[Observation]:
        rows = self.changes.selectionModel().selectedRows() if self.changes.selectionModel() else []
        if not rows or self.board is None:
            return None
        r = rows[0].row()
        return self.board.changes[r].record if r < len(self.board.changes) else None

    def _open(self, row: int) -> None:
        if self.board is not None and 0 <= row < len(self.board.changes):
            self.dock.open_record(self.board.changes[row].record)

    def _open_thing(self) -> None:
        o = self._chosen()
        if o is not None and o.object_id:
            self.dock.open_thing(o.object_id)
