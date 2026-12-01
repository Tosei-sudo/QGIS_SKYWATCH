"""
「可動部の推移」 (このモノの流れ, 2026-12-01; core/obs/parts.py): a thing's movable parts along its images. One row of
bands a part with states (its state's colour; hatched grey where the image's record says nothing of it: 記録なし),
its direction as dots from 北 0° down to 北 360° (the thing's own 向き dashed), its number as dots with their values.
The images are placed by their time, as the flow's strip above.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

from qgis.PyQt.QtCore import QPointF, QRectF, Qt
from qgis.PyQt.QtGui import QBrush, QColor, QFont, QPainter, QPen
from qgis.PyQt.QtWidgets import QSizePolicy, QToolTip, QWidget

from ..core.obs.api import Observation, PartDef, local_time, match_parts, part_text, time_key

NO_RECORD = "#9ca3af"
GRID = "#d0d7de"
TEXT = "#24292f"
MUTED = "#57606a"
DOT = "#1f2937"

LEFT = 92
RIGHT = 14
DIRECTION_H = 120
VALUE_H = 70
AXIS_H = 18


@dataclass
class _Column:
    time: float
    record: Observation
    #: The part's values by part id (only those said).
    values: dict


def parts_summary(records: Sequence[Observation], defs: Sequence[PartDef]) -> str:
    """「ブーム 起立 4 回／伏せ 3 回／記録なし 1 回・最新: 起立 45°」 for the first part with states (else its latest)."""
    seen = [o for o in records if o.present]
    if not seen or not defs:
        return ""
    d = next((d for d in defs if d.states), defs[0])
    counts: dict[str, int] = {}
    none = 0
    latest = None
    for o in sorted(seen, key=time_key):
        v = match_parts(o.parts, [d]).get(d.id)
        if v is None:
            none += 1
            continue
        latest = v
        if v.state:
            counts[v.state] = counts.get(v.state, 0) + 1
    order = [*[x for x in d.states if x in counts], *[x for x in counts if x not in d.states]]
    bits = [f"{s} {counts[s]} 回" for s in order] + ([f"記録なし {none} 回"] if none else [])
    text = f"{d.name} " + "／".join(bits) if bits else ""
    if latest is not None:
        text += f"・最新: {part_text(latest, d, with_name=False)}"
    return text


class PartsChart(QWidget):
    """A thing's parts along its images (see the module)."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.defs: list[PartDef] = []
        self.columns: list[_Column] = []
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._xs: list[float] = []

    def set_records(self, records: Sequence[Observation], defs: Sequence[PartDef]) -> bool:
        """The thing's records (any order) and its class's parts; whether there is anything to show."""
        self.defs = [d for d in defs if d.records()]
        rows = sorted((o for o in records if o.deleted_at is None), key=time_key)
        self.columns = [_Column(time_key(o), o, match_parts(o.parts, self.defs)) for o in rows]
        shown = bool(self.defs) and any(c.values for c in self.columns)
        self.setFixedHeight(self._height() if shown else 0)
        self.update()
        return shown

    def _band(self) -> int:
        """A state band's height (a line of the text beside it)."""
        return max(16, self.fontMetrics().height() + 3)

    def _title_h(self) -> int:
        return self.fontMetrics().height() + 2

    def _legend_rows(self, width: float) -> list[list[tuple[str, Optional[str], float]]]:
        """
        The legend in lines as wide as the chart: (text, colour, x); colour '' a part's name, None 記録なし. A part's
        name and states stay on one line when they fit on one.
        """
        fm = self.fontMetrics()
        groups: list[list[tuple[str, Optional[str], float]]] = []
        for d in [d for d in self.defs if d.states]:
            groups.append([(d.name, "", fm.horizontalAdvance(d.name) + 6.0)]
                          + [(st, d.color_of(st), 14.0 + fm.horizontalAdvance(st) + 10) for st in d.states])
        groups.append([("記録なし", None, 14.0 + fm.horizontalAdvance("記録なし") + 10)])
        right = width - RIGHT
        rows: list[list] = [[]]
        x = 8.0
        for group in groups:
            whole = sum(w for _t, _c, w in group)
            if rows[-1] and x + 8 + whole > right:
                rows.append([])
                x = 8.0
            elif rows[-1]:
                x += 8
            for text, color, w in group:
                if rows[-1] and x + w > right:
                    rows.append([])
                    x = 8.0
                rows[-1].append((text, color, x))
                x += w
        return rows

    def _height(self) -> int:
        h = 6
        h += self._band() * sum(1 for d in self.defs if d.states) + (6 if any(d.states for d in self.defs) else 0)
        h += (DIRECTION_H + 8 + self._title_h()) * sum(1 for d in self.defs if d.direction)
        h += (VALUE_H + 8 + self._title_h()) * sum(1 for d in self.defs if d.value_name)
        return h + AXIS_H + 18 * len(self._legend_rows(max(self.width(), 200))) + 4

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.height() and self.columns and self.defs:
            h = self._height()
            if h != self.height():
                self.setFixedHeight(h)

    def _x(self, t: float, width: float) -> float:
        cols = self.columns
        first, last = cols[0].time, cols[-1].time
        if first == last:
            return LEFT + (width - LEFT - RIGHT) / 2
        return LEFT + 8 + (t - first) / (last - first) * (width - LEFT - RIGHT - 16)

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt's name)
        if not self.columns or not self.defs:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        font = QFont(self.font())
        small = QFont(self.font())
        small.setPointSizeF(max(7.0, font.pointSizeF() * 0.85))
        width = float(self.width())
        xs = [self._x(c.time, width) for c in self.columns]
        self._xs = xs
        # Each image's band: halfway to the next one either side.
        edges = [LEFT] + [(a + b) / 2 for a, b in zip(xs, xs[1:])] + [width - RIGHT]
        band = self._band()
        title_h = self._title_h()
        y = 6.0
        p.setFont(font)
        for d in [d for d in self.defs if d.states]:
            p.setPen(QColor(TEXT))
            p.drawText(QRectF(0, y, LEFT - 8, band), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), d.name)
            for i, c in enumerate(self.columns):
                box = QRectF(edges[i] + 1, y + 2, max(2.0, edges[i + 1] - edges[i] - 2), band - 4)
                v = c.values.get(d.id)
                if not c.record.present:
                    continue
                if v is None or not v.state:
                    p.setPen(QPen(QColor(NO_RECORD), 1))
                    p.setBrush(QBrush(QColor("#f3f4f6")))
                    p.drawRoundedRect(box, 2, 2)
                    p.setBrush(QBrush(QColor(NO_RECORD), Qt.BrushStyle.BDiagPattern))
                    p.drawRoundedRect(box, 2, 2)
                    continue
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor(d.color_of(v.state))))
                p.drawRoundedRect(box, 2, 2)
            y += band
        if any(d.states for d in self.defs):
            y += 6
        for d in [d for d in self.defs if d.direction]:
            p.setFont(font)
            p.setPen(QColor(TEXT))
            p.drawText(QRectF(8, y, width - 16, title_h), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                       f"{d.name}の向き（北から時計回り。破線はモノの向き）")
            y += title_h
            top, bottom = y + 6, y + DIRECTION_H - 4

            def yd(deg: float) -> float:
                return top + (deg % 360) / 360 * (bottom - top)

            p.setFont(small)
            for deg, name in ((0, "北 0°"), (90, "東 90°"), (180, "南 180°"), (270, "西 270°"), (360, "北 360°")):
                yy = top + deg / 360 * (bottom - top)
                p.setPen(QPen(QColor(GRID), 1))
                p.drawLine(QPointF(LEFT, yy), QPointF(width - RIGHT, yy))
                p.setPen(QColor(MUTED))
                p.drawText(QRectF(0, yy - 8, LEFT - 8, 16), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), name)
            # The thing's own 向き (船首), dashed, where recorded.
            heads = [(x, c.record.heading) for x, c in zip(xs, self.columns) if c.record.present and c.record.heading is not None]
            pen = QPen(QColor(MUTED), 1)
            pen.setDashPattern([4, 3])
            p.setPen(pen)
            for (x0, h0), (x1, h1) in zip(heads, heads[1:]):
                p.drawLine(QPointF(x0, yd(h0)), QPointF(x1, yd(h1)))
            if len(heads) == 1:
                p.drawLine(QPointF(heads[0][0] - 10, yd(heads[0][1])), QPointF(heads[0][0] + 10, yd(heads[0][1])))
            points = [(x, c.values[d.id]) for x, c in zip(xs, self.columns) if d.id in c.values and c.values[d.id].direction is not None]
            p.setPen(QPen(QColor("#8c959f"), 1.5))
            for (x0, v0), (x1, v1) in zip(points, points[1:]):
                p.drawLine(QPointF(x0, yd(v0.direction)), QPointF(x1, yd(v1.direction)))
            for x, v in points:
                p.setPen(QPen(QColor("white"), 1.5))
                p.setBrush(QBrush(QColor(d.color_of(v.state) if v.state else DOT)))
                p.drawEllipse(QPointF(x, yd(v.direction)), 4.5, 4.5)
            y += DIRECTION_H + 8
        for d in [d for d in self.defs if d.value_name]:
            p.setFont(font)
            p.setPen(QColor(TEXT))
            p.drawText(QRectF(8, y, width - 16, title_h), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                       f"{d.name}の{d.value_name}" + (f"（{d.value_unit}）" if d.value_unit else ""))
            y += title_h
            points = [(x, c.values[d.id].value) for x, c in zip(xs, self.columns) if d.id in c.values and c.values[d.id].value is not None]
            top, bottom = y + 14, y + VALUE_H - 4
            low = min([0.0, *(v for _, v in points)])
            high = max([1.0, *(v for _, v in points)])
            p.setFont(small)
            for frac in (0.0, 0.5, 1.0):
                yy = bottom - frac * (bottom - top)
                p.setPen(QPen(QColor(GRID), 1))
                p.drawLine(QPointF(LEFT, yy), QPointF(width - RIGHT, yy))
                p.setPen(QColor(MUTED))
                value = low + frac * (high - low)
                p.drawText(QRectF(0, yy - 8, LEFT - 8, 16), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                           f"{value:.0f}{d.value_unit}")
            p.setFont(small)
            for x, v in points:
                yy = bottom - (v - low) / (high - low) * (bottom - top)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor(DOT)))
                p.drawEllipse(QPointF(x, yy), 3.5, 3.5)
                p.setPen(QColor(TEXT))
                p.drawText(QRectF(x - 30, yy - 18, 60, 14), int(Qt.AlignmentFlag.AlignCenter), f"{v:.0f}{d.value_unit}")
            y += VALUE_H + 8
        # The images: a tick and the day under each (those too near the last written left out).
        p.setFont(small)
        p.setPen(QPen(QColor(MUTED), 1))
        p.drawLine(QPointF(LEFT, y), QPointF(width - RIGHT, y))
        last_x = -1e9
        for x, c in zip(xs, self.columns):
            p.drawLine(QPointF(x, y), QPointF(x, y + 4))
            if x - last_x >= 40:
                p.drawText(QRectF(x - 24, y + 3, 48, 14), int(Qt.AlignmentFlag.AlignCenter), local_time(c.time)[5:10])
                last_x = x
        y += AXIS_H
        # The states' colours by part, and 記録なし (lines as wide as the chart).
        p.setFont(font)
        for row in self._legend_rows(width):
            for text, color, x in row:
                w = p.fontMetrics().horizontalAdvance(text)
                if color == "":
                    p.setPen(QColor(MUTED))
                    p.drawText(QRectF(x, y, w + 4, 18), int(Qt.AlignmentFlag.AlignVCenter), text)
                    continue
                if color:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QBrush(QColor(color)))
                else:
                    p.setPen(QPen(QColor(NO_RECORD), 1))
                    p.setBrush(QBrush(QColor(NO_RECORD), Qt.BrushStyle.BDiagPattern))
                p.drawRect(QRectF(x, y + 4, 10, 10))
                p.setPen(QColor(TEXT))
                p.drawText(QRectF(x + 14, y, w + 4, 18), int(Qt.AlignmentFlag.AlignVCenter), text)
            y += 18
        p.end()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if not self._xs:
            return
        x = event.position().x() if hasattr(event, "position") else event.pos().x()
        i = min(range(len(self._xs)), key=lambda k: abs(self._xs[k] - x))
        c = self.columns[i]
        said = [part_text(v, d) for d in self.defs for v in [c.values.get(d.id)] if v is not None]
        text = local_time(c.time) + "\n" + ("\n".join(said) if said else ("記録なし" if c.record.present else "消失・不可"))
        pos = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
        QToolTip.showText(pos, text, self)
