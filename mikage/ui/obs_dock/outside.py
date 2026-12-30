"""
観測記録ドックの外からの入口 (tsudo 2026-12-06, ペンタブの拡張 mikage-pen): another plugin that measures a thing
its own way (a loop drawn round it with a pen) opens the record form with the length, width and heading, as
「地図で測る」 and the 2–4 点 clicks do. The checks are the clicks' own (one's 担当, something typed in the form).
A part of ObservationDock (ui/observation_dock.py), on the dock's widgets and state.

The dashboards' 入力 (統合データ分析, core/dash_inputs) write through MIKAGE too: `written_outside` reads again
what the dock shows of what they wrote (分担, 画像の評価, the review window).
"""
from __future__ import annotations

import math
from dataclasses import replace
from typing import Optional, Sequence

from qgis.PyQt.QtCore import QPointF, Qt
from qgis.PyQt.QtGui import QPolygonF

from ...core.obs.api import Measure
from .common import NO_IMAGE


def toward(heading: float, known: Optional[float]) -> float:
    """`heading`, or the other way round (+180°) when that is nearer `known` (a thing's heading before)."""
    if known is None:
        return heading % 360
    gap = abs((heading - known + 180) % 360 - 180)
    return heading % 360 if gap <= 90 else (heading + 180) % 360


class OutsidePart:
    """観測記録ドックの外からの入口（拡張のプラグイン向け）."""

    def form_open(self) -> bool:
        """Whether the record form is open (a new record, one changed, a thing carried over)."""
        return self.form_part.pending is not None

    def measured_on_map(self, lon: float, lat: float, length: float, heading: float, width: Optional[float] = None,
                        ring: Optional[Sequence[Sequence[float]]] = None, either_way: bool = False) -> str:
        """
        外で測った長さ（m）・向き（後端→前端、北から時計回りの度）・幅（m）で記録フォームを開く。`lon`・`lat` はその中心（WGS84）。
        `ring`: 測った範囲（WGS84 の経度・緯度の並び。ペンで囲んだ線など）。中に前の画像の対象物（白抜きの印）が 1 つだけなら
        その継続、この画像の記録が 1 つだけならその更新として開く。開いているフォームの位置が中にあれば、そのフォームを測り直す。
        `either_way`: 向きの前後が分からない（矩形の長辺の向きだけ）。継続・更新・測り直しでは前の向きに近い方にそろえる。
        クリック記録が止まっていれば始める。戻り値: "new"・"carried"・"changed"・"remeasured"、開かなかったときは ""。
        """
        if self.book is None or self.book.current is None:
            self.say(NO_IMAGE)
            return ""
        if self.map_input_part.area_mode:
            self.say(self.tr("不可範囲の入力中（Esc で取消してから）"))
            return ""
        if self.many.mode:
            self.modes_part.set_many_mode("")
        if not self.active:
            self.modes_part.set_active(True, quiet=True)
            if not self.active:
                return ""
        if not self.ownership_part.owns(self.book.current, lambda: None):
            return ""
        measure = Measure(lon, lat, length, heading % 360, width if width and width > 0 else None)
        polygon = self._ring_pixels(ring) if ring else None
        if self.form_part.pending is not None and polygon is not None and self._form_inside(polygon):
            return self._measure_again(measure, either_way)
        if self.map_input_part.measuring or self.map_input_part.rear is not None:
            self.modes_part.clear_points()
        inside = self._marks_inside(polygon) if polygon is not None else []
        ghosts = [m for m in inside if m.role == "ghost"]
        records = [m for m in inside if m.role == "obs"]
        images = self.images_part
        if len(ghosts) == 1 and not records:
            c = next((x for x in self.book.carried() if x.source.id == ghosts[0].key), None)
            if c is not None:
                if not (images.form_holds(source=c.source) or images.let_form_go(self.tr("「{n}」を開く").format(n=images.named(c.source)))):
                    return ""
                if either_way:
                    measure = replace(measure, heading=toward(measure.heading, c.source.heading))
                self.form_part.open_form(c.source.lon, c.source.lat, source=c.source)
                self.map_input_part.measured(measure)
                self.table_part.show_row(f"c:{c.source.object_id}")
                return "carried"
        if len(records) == 1 and not ghosts:
            record = self.book.record(records[0].key)
            if record is not None:
                if not (images.form_holds(editing=record) or images.let_form_go(self.tr("「{n}」を開く").format(n=images.named(record)))):
                    return ""
                if either_way:
                    measure = replace(measure, heading=toward(measure.heading, record.heading))
                self.form_part.open_form(record.lon, record.lat, editing=record)
                self.map_input_part.measured(measure)
                self.table_part.show_row(f"o:{record.id}")
                return "changed"
        if not self.images_part.let_form_go(self.tr("別の場所に記録する")):
            return ""
        self.form_part.open_form(lon, lat)
        self.map_input_part.measured(measure)
        return "new"

    def click_on_map(self, lon: float, lat: float) -> None:
        """地図の 1 点（WGS84）をマウスのクリックと同じに扱う（記録・白抜きの印を開く、新しい記録など）。クリック記録が止まっていれば始める。"""
        if self.book is None:
            return
        if not self.active and not self.map_input_part.area_mode:
            self.modes_part.set_active(True, quiet=True)
            if not self.active:
                return
        at = self.overlay.to_pixel(lon, lat)
        mark = (self.overlay.hit(at.x(), at.y()) or self.overlay.hit(at.x(), at.y(), ("ai",)) or
                self.overlay.hit(at.x(), at.y(), ("slot",), keyed=True) or self._mark_near(at))
        self.map_input_part.map_clicked(lon, lat, mark)

    def _mark_near(self, at: QPointF, tolerance: float = 8):
        """The record or thing carried over drawn nearest a pixel (the map not painted yet: as ObservationTool's hit)."""
        best, best_d = None, tolerance
        for mark in self.overlay_part.scene().marks:
            if mark.role in ("obs", "ghost", "ai") and mark.key:
                p = self.overlay.to_pixel(mark.lon, mark.lat)
                d = math.hypot(p.x() - at.x(), p.y() - at.y())
                if d <= best_d:
                    best, best_d = mark, d
        return best

    def flip_heading(self) -> bool:
        """開いているフォームの向きを 180° 回す（地図の測った形の前端もいっしょに）。向きがなければ False。"""
        if self.form_part.pending is None:
            return False
        try:
            heading = float(self.form_part.heading_input.text().replace(",", "."))
        except ValueError:
            return False
        heading = (heading + 180) % 360
        self.form_part.heading_input.setText(f"{heading:.1f}")
        if self.form_part.form_measure is not None:
            self.form_part.form_measure = replace(self.form_part.form_measure, heading=heading)
        self.form_part.render_candidates()
        self.say(self.tr("向きを反転（{h}°）").format(h=f"{heading:.0f}"))
        self.overlay_part.draw()
        return True

    def written_outside(self, part: str, image_ids: Sequence[str]) -> None:
        """
        ダッシュボードの入力（統合データ分析）が書いた（part: review 画像の評価・work 判読済みと分担・check 記録の確認…）:
        その画像の分担・評価、開いている「記録の確認」を読み直す。alert 通報（ids は記録）: 通報済みの印。
        data_manage 「データ管理」（分類の統合）: 分類体系と記録。
        """
        ids = [i for i in image_ids if i]
        if part == "review":
            for image_id in ids:
                self.review_bar.read_at.pop(image_id, None)
            self.review_bar.show_image(self.review_bar.image)
        elif part == "work":
            for image_id in ids:
                self.assignment_bar.reload_image(image_id)
        elif part == "check":
            dialog = getattr(self.records_part, "reviews_dialog", None)
            if dialog is not None and dialog.isVisible():
                dialog.reload()
            self.view_part.render()
        elif part == "alert":
            # 通報 (ids: the records reported): shown 通報済み, as after 「通報文の作成…」.
            self.mark_reported(set(ids))
        elif part == "data_manage" and self.book is not None:
            self.reload()

    def _ring_pixels(self, ring: Sequence[Sequence[float]]) -> QPolygonF:
        return QPolygonF([self.overlay.to_pixel(p[0], p[1]) for p in ring])

    def _marks_inside(self, polygon: QPolygonF) -> list:
        """The records and things carried over drawn inside a ring on the screen (each once)."""
        seen, out = set(), []
        for mark in self.overlay_part.scene().marks:
            if mark.role not in ("obs", "ghost") or not mark.key or (mark.role, mark.key) in seen:
                continue
            if polygon.containsPoint(self.overlay.to_pixel(mark.lon, mark.lat), Qt.FillRule.OddEvenFill):
                seen.add((mark.role, mark.key))
                out.append(mark)
        return out

    def _form_inside(self, polygon: QPolygonF) -> bool:
        """Whether the open form's place (or its mark) lies inside a ring on the screen."""
        lon, lat, editing, source = self.form_part.pending
        at = self.overlay.to_pixel(lon, lat)
        if polygon.containsPoint(QPointF(at.x(), at.y()), Qt.FillRule.OddEvenFill):
            return True
        own = editing or source
        return own is not None and any(m.key == own.id for m in self._marks_inside(polygon))

    def _measure_again(self, measure: Measure, either_way: bool) -> str:
        """The open form measured again: its heading kept the way it was (`either_way`), the values put in the form."""
        if either_way:
            _lon, _lat, editing, source = self.form_part.pending
            known = editing or source
            before = self.form_part.form_measure.heading if self.form_part.form_measure is not None else known.heading if known is not None else None
            measure = replace(measure, heading=toward(measure.heading, before))
        if self.map_input_part.measuring or self.map_input_part.rear is not None:
            self.modes_part.clear_points()
        self.map_input_part.measured(measure)
        return "remeasured"
