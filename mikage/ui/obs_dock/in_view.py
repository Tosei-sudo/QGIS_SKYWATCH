"""
観測記録ドックの「一覧は地図の表示範囲の記録だけ」 (tsudo 2026-12-15: 「表示範囲の観測記録だけを出す方法があっても
いいかも」「動作設定は、設定の中にオプトアウトで入れるのがいいかな？」): the list of the 「記録」 tab shows the
records, the things of the images before and after and the 不可範囲・誤検出 the map shows (turned too), and follows
the map once it has stopped moving (shown anew only when what it shows changes). The record open in the form and
the rows chosen stay, out of view too. 「すべて継続」「すべて消失」「不可範囲内 n 件を不可に」 record only what the
list shows, as with 大分類 and 「自分の記録のみ」 (the card's answer 「範囲内だけ」: the buttons read 「範囲内を継続」
「範囲内を消失」 while things are left out). The map's marks are not filtered. On unless turned off (管理 ▸ 設定,
per PC). A part of the dock (part.py).
"""
from __future__ import annotations

from typing import Iterable, Optional

from qgis.core import QgsGeometry, QgsPointXY, QgsRectangle
from qgis.PyQt.QtCore import QPointF, Qt, QTimer
from qgis.PyQt.QtGui import QPolygonF

from ...core.obs.api import CarryOver, ObsArea, Observation
from ...qgis_io.geometry import from_wgs84
from ...qgis_io.prefs import observations as obs_prefs
from .part import Part

#: How long the map stays still before the list follows it (ms): a pan, a wheel's steps, a zoom box are one move.
SETTLE_MS = 300


class ViewTest:
    """
    Whether a record, a thing carried over or an area lies in the map's view
    (as it is turned), or stays in the list anyway (`keep`: row keys).
    """

    def __init__(self, polygon: QPolygonF, transform, keep: Iterable[str] = ()) -> None:
        self.polygon = polygon
        self.box = QgsRectangle(polygon.boundingRect())
        self.transform = transform
        self.keep = set(keep)
        self._area: Optional[QgsGeometry] = None

    def point(self, lon: float, lat: float) -> bool:
        """A place (longitude, latitude) in the view."""
        try:
            p = self.transform.transform(QgsPointXY(lon, lat))
        except Exception:  # noqa: BLE001 (QgsCsException: a place the map's projection does not reach is not on the map)
            return False
        return self.box.contains(p) and self.polygon.containsPoint(QPointF(p.x(), p.y()), Qt.FillRule.OddEvenFill)

    def ring(self, ring: list) -> bool:
        """An outline (longitude / latitude) that overlaps the view."""
        try:
            pts = [self.transform.transform(QgsPointXY(x, y)) for x, y in ((p[0], p[1]) for p in ring)]
        except Exception:  # noqa: BLE001
            return False
        if len(pts) < 3:
            return False
        if self._area is None:
            self._area = QgsGeometry.fromQPolygonF(self.polygon)
        return QgsGeometry.fromPolygonXY([pts]).intersects(self._area)

    def record(self, o: Observation) -> bool:
        return f"o:{o.id}" in self.keep or self.point(o.lon, o.lat)

    def carried(self, c: CarryOver) -> bool:
        return f"c:{c.source.object_id}" in self.keep or self.point(c.source.lon, c.source.lat)

    def found(self, key: str, e) -> bool:
        """An AI result that is none of the things known (its row key, and its place: ui/obs_dock/ai.py)."""
        return key in self.keep or self.point(e.lon, e.lat)

    def area(self, a: ObsArea) -> bool:
        return f"a:{a.id}" in self.keep or self.ring(a.ring)


class InViewPart(Part):
    """観測記録ドックの「一覧は地図の表示範囲の記録だけ」."""

    #: The view the list was shown for (None: the whole image), which 「すべて継続」「すべて消失」 then go by.
    in_view_now: Optional[ViewTest] = None
    #: What the list could show (row key, what it stands for) before the view, and the keys it showed.
    view_items: list = []
    view_shown: frozenset = frozenset()
    #: The things of the images before and after the view left out (「範囲外 n 件」, 「範囲内を継続」).
    out_of_view_carried: int = 0

    def __init__(self, dock):
        super().__init__(dock)
        # 「一覧は地図の表示範囲の記録だけ」 (obs_dock/in_view.py): the list follows the map once it is still.
        self.view_timer = QTimer(self.dock)
        self.view_timer.setSingleShot(True)
        self.view_timer.timeout.connect(self._view_settled)

    def view_test(self) -> Optional[ViewTest]:
        """The map's view the list keeps to now; None for the whole image (turned off, or the map has no view yet)."""
        if not obs_prefs.list_in_view():
            return None
        try:
            settings = self.dock.canvas.mapSettings()
            polygon = settings.visiblePolygon()
            box = settings.visibleExtent()
            if polygon.isEmpty() or box.isEmpty() or not settings.hasValidSettings():
                return None
            transform = from_wgs84(settings.destinationCrs())
        except Exception:  # noqa: BLE001 (only narrows the list)
            return None
        return ViewTest(polygon, transform, self._view_keeps())

    def _view_keeps(self) -> set[str]:
        """The rows that stay out of view too: the record (or the thing carried over) open in the form, and the rows chosen."""
        dock = self.dock
        keep: set[str] = set()
        pending = getattr(dock.form_part, "pending", None)
        if pending is not None:
            _lon, _lat, editing, source = pending
            if editing is not None:
                keep.add(f"o:{editing.id}")
            if source is not None:
                keep.add(f"c:{source.object_id}")
            elif editing is None and dock.ai_part.form_found is not None:
                keep.add(f"r:{dock.ai_part.form_found.tag}")
        image = dock.book.current if dock.book is not None else None
        # The rows chosen in the list of this image (those of the image before are let go, as the list's own are).
        if image is not None and getattr(dock.view_part, "shown_as", None) == ("image", image.id):
            keep |= dock.table_part.chosen_rows()[0]
        return keep

    def view_note(self, items: list, test: Optional[ViewTest]) -> frozenset:
        """The keys of `items` ((key, what) pairs) the view `test` shows (all with none); kept to tell a change."""
        self.view_items = items
        self.view_shown = self._shown_keys(items, test)
        return self.view_shown

    @staticmethod
    def _shown_keys(items: list, test: Optional[ViewTest]) -> frozenset:
        if test is None:
            return frozenset(k for k, _ in items)
        out = []
        for key, what in items:
            ok = test.record(what) if key.startswith("o:") else test.carried(what) if key.startswith("c:") else \
                test.found(key, what) if key.startswith("r:") else test.area(what)
            if ok:
                out.append(key)
        return frozenset(out)

    def view_moved(self) -> None:
        """The map moved (canvas.extentsChanged): the list follows once it is still, while it keeps to the view."""
        dock = self.dock
        if getattr(dock.view_part, "idle", None) is False and obs_prefs.list_in_view() and dock.book is not None and dock.book.current is not None:
            self.view_timer.start(SETTLE_MS)

    def _view_settled(self) -> None:
        """The map still again: the list shown anew when the view shows other records than it does."""
        dock = self.dock
        self.view_timer.stop()
        if getattr(dock.view_part, "idle", None) is not False or dock.book is None or dock.book.current is None:
            return
        if self._shown_keys(self.view_items, self.view_test()) != self.view_shown:
            dock.view_part.render()

    def view_flush(self) -> None:
        """What the map shows now listed at once (a mark clicked before the list followed the map)."""
        if self.view_timer.isActive():
            self._view_settled()

    def set_list_in_view(self, on: bool) -> None:
        """「一覧は地図の表示範囲の記録だけ」 turned on or off (kept for next time, per PC)."""
        dock = self.dock
        obs_prefs.set_list_in_view(on)
        if dock.manage_part.in_view_check.isChecked() != on:
            dock.manage_part.in_view_check.setChecked(on)
        dock.view_part.render()
