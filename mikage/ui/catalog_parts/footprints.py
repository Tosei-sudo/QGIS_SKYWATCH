"""
画像カタログドックの選択と地図の表示 (ui/catalog_parts, docs/architecture.md): the images chosen, their footprints on the map, the map
tools and zooming. A part of CatalogDock (ui/catalog_dock.py): its methods as they were, on the dock's widgets and
state.
"""
from __future__ import annotations

import time
from typing import Any, Sequence

from qgis.core import QgsProject
from qgis.PyQt.QtCore import QItemSelection

from ...core.catalog.api import CatalogRecord, sensor_kind, sign_of
from ...core.obs.api import alert_load_satellite_rows
from ...core.plan.api import NO_NAMES
from ...qgis_io import map_tools
from ...qgis_io.prefs import images as image_prefs
from ...qgis_io.catalog_io import footprint, layers_extent
from ...qgis_io.geometry import WGS84, map_box
from ...qgis_io.listed_layers import listed_image_of
from ...qgis_io.map_view_io import fitted_boxes, fitted_extent
from ...qgis_io.obs_images import IMAGE_ID, scene_id
from ..catalog_overlay import FootprintOverlay


#: The satellite catalogs that could not be read are asked again after this (seconds), with the next list.
ASK_AGAIN = 60


class FootprintsPart:
    """画像カタログドックの選択と地図の表示."""

    #: What tells the kinds of the images' sensors, for the icons (光学・SAR・IR): the satellite catalogs' rows and the
    #: satellites' other names, read in the background once per settings file (`_kinds_of`); whether every catalog was
    #: read, and when they were asked.
    _kind_rows: Sequence[Any] = ()
    _kind_names: Any = NO_NAMES
    _kinds_of: Any = None
    _kinds_whole = False
    _kinds_asked: tuple = (None, 0.0)

    def chosen(self) -> list[CatalogRecord]:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [self.model.records[r] for r in rows]

    def choose(self, records) -> None:
        """Chooses records of the list (as the map's selection follows)."""
        wanted = {id(r) for r in records}
        selection = self.table.selectionModel()
        selection.clearSelection()
        flags = selection.SelectionFlag.Select | selection.SelectionFlag.Rows
        for row, r in enumerate(self.model.records):
            if id(r) in wanted:
                selection.select(self.model.index(row, 0), flags)

    def set_footprint_style(self, style: str) -> None:
        """「フットプリント」: 'fill', 'outline' or 'hidden', kept for next time (per user)."""
        image_prefs.set_footprint_style(style)
        if self.footprint_box.currentData() != style:
            self.footprint_box.setCurrentIndex(max(0, self.footprint_box.findData(style)))
        self.group_icons.setEnabled(style != "hidden")
        if self.overlay is not None:
            self.overlay.set_style(style)

    def set_group_icons(self, on: bool) -> None:
        """「重なったアイコンをまとめる」, kept for next time (per user)."""
        image_prefs.set_group_icons(on)
        if self.overlay is not None:
            self.overlay.set_grouped(on)

    def _icon_signs(self) -> list[str]:
        """The signs of the listed images' icons: by the kind of their sensor's satellite, as far as it is known now."""
        read = self._kinds_of is self.context.config
        rows, names = (self._kind_rows, self._kind_names) if read else ((), NO_NAMES)
        signs: dict[str, str] = {}
        for r in self.model.records:
            if r.sensor not in signs:
                signs[r.sensor] = sign_of(sensor_kind(r.sensor, rows, names) if r.sensor else None)
        return [signs[r.sensor] for r in self.model.records]

    def _read_kinds(self) -> None:
        """The satellite catalogs read in the background, for the icons of the images listed (they are drawn meanwhile)."""
        c = self.context.config
        if (self._kinds_of is c and self._kinds_whole) or not c.satellite_catalogs or not any(r.sensor for r in self.model.records):
            return
        if self._kinds_asked[0] is c and time.monotonic() - self._kinds_asked[1] < ASK_AGAIN:
            return
        self._kinds_asked = (c, time.monotonic())
        catalogs = list(c.satellite_catalogs)

        def work(task):
            client = self.context.esri()
            rows, problems = alert_load_satellite_rows(client, catalogs, task.isCanceled)
            return rows, self.context.satellite_names(client, task.isCanceled), not problems

        def done(found) -> None:
            if self.context.config is not c:
                return
            self._kind_rows, self._kind_names, self._kinds_whole = found
            self._kinds_of = c
            if self.overlay is not None:
                self.overlay.set_signs(self._icon_signs())

        self._start(self.tr("衛星の種別の取得"), work, done, lambda _message: None)

    def _opened_rows(self) -> list[int]:
        """The listed images open in the project (a joined image's scenes each), or recorded without their files."""
        opened = set()
        for layer in QgsProject.instance().mapLayers().values():
            opened |= {scene_id(layer), str(layer.customProperty(IMAGE_ID) or ""), listed_image_of(layer) or ""}
        opened.discard("")
        return [row for row, r in enumerate(self.model.records) if r.id in opened] if opened else []

    def _layers_changed(self, *_args) -> None:
        """Layers came or went: the icons follow once, when all have."""
        if self.overlay is not None:
            self._opened_timer.start()

    def _mark_opened(self) -> None:
        if self.overlay is not None:
            self.overlay.set_opened(self._opened_rows())

    def _redraw(self) -> None:
        if self.overlay is None:
            return
        reference = footprint(self.reference[0].geometry) if self.reference else None
        self.overlay.show([footprint(r.geometry) for r in self.model.records], reference, self._icon_signs())
        self.overlay.set_opened(self._opened_rows())
        self._read_kinds()
        self._selection_changed()

    def _selection_changed(self, *args) -> None:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        if self.overlay is not None:
            self.overlay.choose(rows, [self.model.records[r].id for r in rows])
        has = bool(rows)
        for key in ("open", "record", "zoom", "copy", "folder", "external", "externals", "similar"):
            self.image_actions[key].setEnabled(has)
        if len(rows) == 1:
            self.table.scrollTo(self.model.index(rows[0], 0))

    def _picked(self, lon: float, lat: float, tolerance: float, add: bool) -> None:
        if self.overlay is None:
            return
        rows = self.overlay.rows_at(lon, lat, tolerance)
        selection = self.table.selectionModel()
        if not rows:
            if not add:
                selection.clearSelection()
            return
        picked = QItemSelection()
        for row in rows:
            index = self.model.index(row, 0)
            picked.select(index, index)
        flags = selection.SelectionFlag
        if not add:
            action = flags.ClearAndSelect
        else:
            # An icon's images go together: taken off once all of them are chosen.
            chosen = {i.row() for i in selection.selectedRows()}
            action = flags.Deselect if chosen.issuperset(rows) else flags.Select
        selection.select(picked, flags.Rows | action)
        if len(rows) > 1:
            self.table.scrollTo(self.model.index(min(rows), 0))

    def _pick_toggled(self, on: bool) -> None:
        self._use_tool(self.tool, on)

    def _draw_toggled(self, on: bool) -> None:
        self._use_tool(self.draw_tool, on)

    def _use_tool(self, tool, on: bool) -> None:
        if on:
            map_tools.take(self.canvas, tool)
        else:
            map_tools.give_back(self.canvas, tool)

    def zoom_to_chosen(self) -> None:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        box = self.overlay.extent(rows) if self.overlay else None
        if box is None:
            return
        crs = self.canvas.mapSettings().destinationCrs()
        if abs(self.canvas.rotation()) > 1e-9:
            # A turned map (「向き」): QGIS's extent is before the rotation, so the box is fitted to the turned view.
            extent = fitted_boxes([(box, WGS84)], crs, self.canvas.rotation(), 1.2)
        else:
            extent = map_box(crs, box)
            if extent is not None:
                extent.scale(1.2)
        if extent is None:
            return
        self.canvas.setExtent(extent)
        self.canvas.refresh()

    def zoom_to_layers(self, layers) -> None:
        """The map moved to the extent of the layers (their image files'; the box around all of them), with a small margin."""
        crs = self.canvas.mapSettings().destinationCrs()
        extent = layers_extent(layers, crs)
        if extent is None:
            return
        if extent.isEmpty():
            extent = extent.buffered(max(self.canvas.mapUnitsPerPixel() * 200, 1e-6))
            extent.scale(1.05)
        elif abs(self.canvas.rotation()) > 1e-9:
            # A turned map (「向き」): the images' outlines fitted to the turned view (QGIS's extent is before the rotation).
            extent = fitted_extent(layers, crs, self.canvas.rotation()) or extent
        else:
            extent.scale(1.05)
        self.canvas.setExtent(extent)
        self.canvas.refresh()

    def _visibility(self, visible: bool) -> None:
        if not visible:
            self._work_timer.stop()
        elif self.model.work is not None and self.model.records:
            self.load_work()
        if visible and self.model.reviews is not None and self.model.records:
            self.load_ratings()
        if visible and self.overlay is None:
            self.overlay = FootprintOverlay(self.canvas, self.footprint_box.currentData(), self.group_icons.isChecked())
            self.overlay.show_area(self.drawn_shape())
            self._redraw()
        elif not visible and self.overlay is not None:
            self.buttons["pick"].setChecked(False)
            self.draw_button.setChecked(False)
            self.overlay.remove()
            self.overlay = None
