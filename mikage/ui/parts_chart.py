"""
「可動部の推移」 (この対象物の流れ, 2026-12-01, 作り直し; core/obs/parts.py): a thing's movable parts along its images.
One row of bands a part with states (its state's colour; hatched grey where the image's record says nothing of it:
記録なし), a moving part's position on its rail as dots from 0% down to 100% (the names of its ends and its places
beside them), a turning part's angle as dots from 前 0° (右 90°, 後ろ 180°, 左 270°) down to 前 360°, its number as dots
with their values. The images are placed by their time, as the flow's strip above; the thing's plan as its latest
record says it is above them (ui/obs_dock/view.py).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

from qgis.PyQt.QtCore import QPointF, QRectF, Qt
from qgis.PyQt.QtGui import QBrush, QColor, QFont, QPainter, QPen
from qgis.PyQt.QtWidgets import QSizePolicy, QToolTip, QWidget

from ..core import time_display
from ..core.obs.api import Observation, PartDef, end_names, front_of, match_parts, part_text, path_of, time_key

NO_RECORD = "#9ca3af"
GRID = "#d0d7de"
TEXT = "#24292f"
MUTED = "#57606a"
DOT = "#1f2937"

LEFT = 92
RIGHT = 14
ANGLE_H = 120
POS_H = 96
VALUE_H = 70
AXIS_H = 18


@dataclass
class _Column:
    time: float
    record: Observation
    #: The part's values by part id (only those said).
    values: dict


def parts_summary(records: Sequence[Observation], defs: Sequence[PartDef]) -> str:
    """「ハッチ 1 開 4 回／閉 3 回／記録なし 1 回・最新: 開」 for the first part with states (else its latest)."""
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
        h += (POS_H + 8 + self._title_h()) * sum(1 for d in self.defs if d.moves)
        h += (ANGLE_H + 8 + self._title_h()) * sum(1 for d in self.defs if d.turns)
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
        for d in [d for d in self.defs if d.moves]:
            p.setFont(font)
            p.setPen(QColor(TEXT))
            first, last = end_names(d, front_of(path_of(self.columns[-1].record.kind)))
            p.drawText(QRectF(8, y, width - 16, title_h), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                       f"{d.name}の位置（0% {first}〜100% {last}" + (f"、全長 {d.length_m:g} m）" if d.length_m > 0 else "）"))
            y += title_h
            top, bottom = y + 6, y + POS_H - 4

            def yp(pos: float) -> float:
                return top + min(100.0, max(0.0, pos)) / 100 * (bottom - top)

            p.setFont(small)
            fm = p.fontMetrics()
            lines = [(pos, name) for name, pos in d.places()]
            lines += [(pos, f"{pos}%") for pos in (0, 50, 100) if not any(abs(pos - q) <= 0.5 for q, _ in lines)]
            taken: list[float] = []
            for pos, name in lines:
                yy = yp(pos)
                p.setPen(QPen(QColor(GRID), 1))
                p.drawLine(QPointF(LEFT, yy), QPointF(width - RIGHT, yy))
                if any(abs(yy - t) < fm.height() - 3 for t in taken):
                    continue  # (its name would run into the one beside it)
                taken.append(yy)
                p.setPen(QColor(MUTED))
                p.drawText(QRectF(0, yy - 8, LEFT - 8, 16), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                           fm.elidedText(name, Qt.TextElideMode.ElideRight, LEFT - 10))
            points = [(x, c.values[d.id]) for x, c in zip(xs, self.columns) if d.id in c.values and c.values[d.id].pos is not None]
            p.setPen(QPen(QColor("#8c959f"), 1.5))
            for (x0, v0), (x1, v1) in zip(points, points[1:]):
                p.drawLine(QPointF(x0, yp(v0.pos)), QPointF(x1, yp(v1.pos)))
            for x, v in points:
                p.setPen(QPen(QColor("white"), 1.5))
                p.setBrush(QBrush(QColor(d.color_of(v.state) if v.state else DOT)))
                p.drawEllipse(QPointF(x, yp(v.pos)), 4.5, 4.5)
            y += POS_H + 8
        for d in [d for d in self.defs if d.turns]:
            p.setFont(font)
            p.setPen(QColor(TEXT))
            p.drawText(QRectF(8, y, width - 16, title_h), int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                       f"{d.name}の角度（前から時計回り）")
            y += title_h
            top, bottom = y + 6, y + ANGLE_H - 4

            def ya(deg: float) -> float:
                return top + (deg % 360) / 360 * (bottom - top)

            p.setFont(small)
            for deg, name in ((0, "前 0°"), (90, "右 90°"), (180, "後ろ 180°"), (270, "左 270°"), (360, "前 360°")):
                yy = top + deg / 360 * (bottom - top)
                p.setPen(QPen(QColor(GRID), 1))
                p.drawLine(QPointF(LEFT, yy), QPointF(width - RIGHT, yy))
                p.setPen(QColor(MUTED))
                p.drawText(QRectF(0, yy - 8, LEFT - 8, 16), int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), name)
            points = [(x, c.values[d.id]) for x, c in zip(xs, self.columns) if d.id in c.values and c.values[d.id].angle is not None]
            p.setPen(QPen(QColor("#8c959f"), 1.5))
            for (x0, v0), (x1, v1) in zip(points, points[1:]):
                p.drawLine(QPointF(x0, ya(v0.angle)), QPointF(x1, ya(v1.angle)))
            for x, v in points:
                p.setPen(QPen(QColor("white"), 1.5))
                p.setBrush(QBrush(QColor(d.color_of(v.state) if v.state else DOT)))
                p.drawEllipse(QPointF(x, ya(v.angle)), 4.5, 4.5)
            y += ANGLE_H + 8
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
                p.drawText(QRectF(x - 24, y + 3, 48, 14), int(Qt.AlignmentFlag.AlignCenter), time_display.text(c.time)[5:10])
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
        text = time_display.text(c.time) + "\n" + ("\n".join(said) if said else ("記録なし" if c.record.present else "消失・不可"))
        pos = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else event.globalPos()
        QToolTip.showText(pos, text, self)
