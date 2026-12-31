"""
「MIKAGE の地図で見る」 (ダッシュボード 第 3 弾, 2026-12-19): a dashboard panel's
records (their SHAPE, WKT in WGS 84) sent by the 統合データ分析 page
(core/dashboards.py POST `/show`) become temporary layers of the group
「受け取った図形」, as shapes received from outside are (qgis_io/link_shapes_io.py):
one layer per kind, named after the panel, the map there and QGIS in front.

The page's request comes in a thread of its server: the WKT are read there
(core/link_shapes.py, plain Python), the layers are made on QGIS's main thread
(ui/feed_web.MainThread). Sending the same panel again replaces its layers.
"""
from __future__ import annotations

from typing import Any

from qgis.core import QgsProject

from ..core import audit
from ..core.dashboards import DashboardError
from ..core.link_shapes import MAX_BODY_VALUE, read_link_shapes
from ..qgis_io.closing import delete_later
from ..qgis_io.link_shapes_io import SENDER_PROPERTY, add_layers, layers_of_shapes, zoom_to
from .feed_web import MainThread, bring_to_front

#: Who the layers say sent them (their custom property SENDER_PROPERTY and their 概要).
SENDER = "ダッシュボード"
#: Each layer's custom property: the panel's name it shows (sending it again replaces them).
PANEL_PROPERTY = "mikage/dashboard_panel"
#: How long the page waits for QGIS (a dialog may be open meanwhile).
WAIT_S = 20


class DashboardMap:
    """`show_on_map` of the page's dashboards (qgis_io/analysis_web.ContextDashboardEnv)."""

    def __init__(self, iface):
        self.iface = iface
        self.main = MainThread()

    def close_down(self) -> None:
        delete_later(self.main)

    def show(self, title: str, wkts: list[str]) -> dict[str, Any]:
        """(A thread of the page's server.) The shapes on the map: {message, shown}; DashboardError when none can be read."""
        params: list = [("name", title)] + [("geom", w) for w in wkts]
        shapes = read_link_shapes(params, MAX_BODY_VALUE)
        n = len(shapes.shapes)
        audit.record("receive", "shapes", SENDER, result="ok" if n else "error", count=n,
                     detail={"layer": shapes.title, **({"errors": shapes.errors[:20]} if shapes.errors else {})})
        if not n:
            raise DashboardError(f"地図に表示可能な図形なし（{' / '.join(shapes.errors[:3]) or '図形なし'}）")
        late = {"message": f"MIKAGE の地図に {n:,} 件を送信（QGIS が表示中）", "shown": n}
        return self.main.call(lambda: self._show(shapes), WAIT_S, late)

    def _show(self, shapes) -> dict[str, Any]:
        project = QgsProject.instance()
        old = [layer.id() for layer in project.mapLayers().values()
               if layer.customProperty(SENDER_PROPERTY) == SENDER and layer.customProperty(PANEL_PROPERTY) == shapes.title]
        if old:
            project.removeMapLayers(old)
        layers = layers_of_shapes(shapes, SENDER)
        for layer in layers:
            layer.setCustomProperty(PANEL_PROPERTY, shapes.title)
        add_layers(layers, project)
        zoom_to(self.iface.mapCanvas(), shapes)
        bring_to_front(self.iface.mainWindow())
        n = len(shapes.shapes)
        message = f"MIKAGE の地図に {n:,} 件を表示（レイヤー「{shapes.title}」）"
        if shapes.errors:
            message += f"。読み込みに失敗したもの: {' / '.join(shapes.errors[:3])}"
        return {"message": message, "shown": n}
