"""
画像カタログドックの検索の範囲 (ui/catalog_parts, docs/architecture.md): the area searched over: the map's extent, an area drawn, a
layer's geometry, anywhere. A part of CatalogDock (ui/catalog_dock.py): its methods as they were, on the dock's
widgets and state.

The area drawn (`drawn`) is a list of rings: one drawn on the map, or several parts handed over (文で操作's 画像検索 of
an area of interest apart in several places, tsudo 2026-12-03), searched over as one Esri polygon.
"""
from __future__ import annotations

from typing import Optional

from qgis.core import QgsMapLayer

from ...core.catalog.api import CatalogConfig, areas_of
from ...core.shapes import as_rings, polygons_of
from ...qgis_io.catalog_io import layer_area
from ...qgis_io.map_view_io import visible_ring


class AreasPart:
    """画像カタログドックの検索の範囲."""

    def _area_chosen(self, index: int) -> None:
        kind = self.area_box.itemData(index)
        if kind == "drawn" and self.drawn is None:
            self.draw_button.setChecked(True)
        if kind == "layer" and self.area_layer.currentLayer() is None:
            active = self.iface.activeLayer()
            if active is not None and layer_area(active) is not None:
                self.area_layer.setLayer(active)
        self._show_layer_row()
        if kind == "saved":
            self._saved_chosen(move=True)
        if kind == "list":
            self._area_list_chosen(move=True)

    def _show_layer_row(self) -> None:
        kind = self.area_box.currentData()
        self.layer_row.setVisible(kind == "layer")
        self.saved_row.setVisible(kind == "saved")
        if getattr(self, "list_row", None) is not None:
            self.list_row.setVisible(kind == "list")
        self.save_area_button.setVisible(kind == "drawn")
        self.save_area_button.setEnabled(bool(self.drawn))
        self._show_area()

    def drawn_shape(self) -> Optional[list]:
        """
        The rings the search is over: the saved area chosen in 「保存した範囲」, the list's areas as one (「管理番号リスト」,
        once read), else the area drawn (None for none).
        """
        if self.area_box.currentData() == "saved":
            area = self.saved_area()
            return [[list(p) for p in ring] for ring in area.rings] if area is not None else None
        if self.area_box.currentData() == "list":
            rings = self.area_list_rings()
            return [[list(p) for p in ring] for ring in rings] if rings else None
        return self.drawn

    def _show_area(self) -> None:
        """The polygon of the search on the map (green, dashed): the saved area chosen, else the area drawn."""
        if getattr(self, "overlay", None) is not None:
            self.overlay.show_area(self.drawn_shape())

    def use_layer(self, layer: Optional[QgsMapLayer], selected_only: bool = False) -> None:
        """Searches over a vector layer's geometry (its chosen features only, when asked)."""
        self.area_layer.setLayer(layer)
        self.selected_only.setChecked(selected_only)
        self.area_box.setCurrentIndex(self.area_box.findData("layer"))

    def set_drawn(self, corners: Optional[list]) -> None:
        """
        The area to search (and watch) drawn on the map: its corners in WGS 84, or several rings (an area of
        several parts; holes too); None forgets it.
        """
        self.drawn = as_rings(corners) or None
        if self.drawn:
            self.area_box.setCurrentIndex(self.area_box.findData("drawn"))
        elif self.area_box.currentData() == "drawn":
            self.area_box.setCurrentIndex(0)
        self.draw_button.setChecked(False)
        self._show_layer_row()

    def search_area_period(self, start: str, end: str, corners: Optional[list] = None, anywhere: bool = False,
                           sensor: Optional[str] = None, extent: bool = False) -> None:
        """
        Searched over a period (its first and last days, "" open) and an area (its corners in WGS 84; `anywhere`:
        no area, not whatever area the dock had before; `extent`: the map's extent when there are no corners; several
        rings for an area of several parts), the
        dock in front (イベント's 「カタログで検索」, 文で操作's 画像検索).
        `sensor` (文で操作's 画像検索): the センサー box's, 詳細条件 opened to show it ("" every sensor; None: as it is).
        """
        self.acquired_from.setText(start)
        self.acquired_to.setText(end)
        if sensor is not None:
            self.sensor_box.setEditText(sensor)
            if sensor:
                self.more.set_open(True)
        if anywhere:
            self.area_box.setCurrentIndex(self.area_box.findData("none"))
        else:
            self.set_drawn(corners)
            if extent and not corners:
                self.area_box.setCurrentIndex(self.area_box.findData("extent"))
        self.show()
        self.raise_()
        self.search()

    def show_event_records(self, catalog: CatalogConfig, records, text: str) -> None:
        """The records listed with what they are in the status line, the dock in front (イベント's 「カタログに表示」)."""
        self.show_records(catalog, records)
        self.status.setText(text)
        self.show()
        self.raise_()

    def view_area(self):
        """
        The map's extent as searched (a box; a turned map: the view as it is, not the box around it); None when the map
        shows nothing yet.
        """
        if self.canvas.extent().isNull():
            return None
        if abs(self.canvas.rotation()) > 1e-9:
            ring = visible_ring(self.canvas)
            if ring is not None:
                return areas_of([], [[ring]])[0]
        return self.extent()

    def corners_area(self, corners: list):
        """An area given by its corners in WGS 84 (closed when it is not) or by several rings, as searched (an Esri polygon)."""
        return areas_of([], polygons_of(as_rings(corners)))[0]

    def area(self):
        """
        Where to search: the map's extent (a box), the area drawn (an Esri
        polygon), a layer's geometry (an Esri polygon, polyline or multipoint),
        a 管理番号リスト's areas once read (an Esri polygon) or None for anywhere.
        """
        kind = self.area_box.currentData()
        if kind == "extent":
            return self.view_area()
        if kind == "drawn" and self.drawn:
            return areas_of([], polygons_of(self.drawn))[0]
        if kind == "saved":
            area = self.saved_area()
            return areas_of([], polygons_of(area.rings))[0] if area is not None else None
        if kind == "list":
            rings = self.area_list_rings()
            return areas_of([], polygons_of(rings))[0] if rings else None
        if kind == "layer":
            return layer_area(self.area_layer.currentLayer(), self.selected_only.isChecked())
        return None
