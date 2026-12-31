"""
「位置ずらし」 (the viewer's shift): the active image is moved on the map by
hand, to line up an image whose georeferencing is off by some metres. While
the tool is on, dragging the map moves the image (a copy of it follows the
mouse, the move is made on release) and the arrow keys move it by a screen
pixel (Shift: 10); Esc puts the tool away. How far it has been moved shows
in metres east and north. 「位置ずらしの解除」 puts it back where its file
says. The move itself is qgis_io.shift_io.

With a group chosen in the layer panel (no active layer then), every image
under it (nested groups and hidden ones too, not background maps) moves by
the same ground distance at once (tsudo 2026-11-18: 「グループ画像レイヤーを
選んでるときは全部同じ変化量でずらせるように」), each from its own move so
far; 「位置ずらしの解除」 puts them all back.

An image drawn by クイックパンシャープン moves with its pan (and a pan with
the image it sharpens) by the same, so the picture moves as one and its
detail stays on it (tsudo 2026-11-27).
"""
from __future__ import annotations

import math
from typing import Optional

from qgis.core import (
    QgsCoordinateTransform, QgsDistanceArea, QgsLayerTreeGroup, QgsMapRendererParallelJob, QgsMapSettings, QgsPointXY, QgsProject,
    QgsRectangle,
)
from qgis.PyQt import sip
from qgis.gui import QgsMapCanvas, QgsMapCanvasItem, QgsMapTool
from qgis.PyQt.QtCore import QObject, QPointF, QRectF, Qt
from qgis.PyQt.QtGui import QColor, QImage, QPen

from ..qgis_io import map_tools, quick_pan
from ..qgis_io.enhance_group import group_rasters
from ..qgis_io.shift_io import can_shift, get_shift, set_shift
from ..qgis_io.tasks import error_text


def format_shift(east: float, north: float) -> str:
    """`ずらし量: 東 +12.0 m、北 −3.5 m`"""
    def f(v: float) -> str:
        return f"{'+' if v >= 0 else '−'}{abs(v):.1f} m"
    return f"ずらし量: 東 {f(east)}、北 {f(north)}"


class ShiftOverlay(QgsMapCanvasItem):
    """The image as drawn when the drag began, painted where the mouse has moved it, with its outline."""

    def __init__(self, canvas: QgsMapCanvas):
        super().__init__(canvas)
        self.canvas_ = canvas
        self.image: Optional[QImage] = None
        self.offset = QPointF(0, 0)
        self.setZValue(900)

    def changed(self) -> None:
        self.setPos(0, 0)
        self.prepareGeometryChange()
        self.update()

    def updatePosition(self) -> None:  # noqa: N802 (QGIS's name)
        self.setPos(0, 0)

    def boundingRect(self) -> QRectF:  # noqa: N802
        size = self.canvas_.size()
        return QRectF(0, 0, size.width(), size.height())

    def paint(self, painter, option=None, widget=None) -> None:
        if self.image is None:
            return
        size = self.canvas_.size()
        target = QRectF(self.offset.x(), self.offset.y(), size.width(), size.height())
        painter.setOpacity(0.85)
        painter.drawImage(target, self.image, QRectF(0, 0, self.image.width(), self.image.height()))
        painter.setOpacity(1)
        painter.setPen(QPen(QColor("#2563eb"), 1.5, Qt.PenStyle.DashLine))
        painter.drawRect(target.adjusted(1, 1, -1, -1))


class ShiftTool(QgsMapTool):
    """Drags the image (moved on release), arrow keys move it, Esc ends."""

    def __init__(self, canvas, shift: "LayerShift"):
        super().__init__(canvas)
        self.shift = shift
        self._start = None
        self.setCursor(Qt.CursorShape.SizeAllCursor)

    def forget_start(self) -> None:
        """No drag going on any more (the shift was put back)."""
        self._start = None

    def canvasPressEvent(self, event) -> None:  # noqa: N802 (QGIS's name)
        if event.button() != Qt.MouseButton.LeftButton or not self.shift.targets():
            return
        self._start = event.pos()
        self.shift.begin_drag()

    def canvasMoveEvent(self, event) -> None:  # noqa: N802
        if self._start is not None:
            self.shift.overlay.offset = QPointF(event.pos() - self._start)
            self.shift.overlay.changed()

    def canvasReleaseEvent(self, event) -> None:  # noqa: N802
        if self._start is None:
            return
        start, self._start = self._start, None
        to_map = self.canvas().getCoordinateTransform()
        a, b = to_map.toMapCoordinates(start), to_map.toMapCoordinates(event.pos())
        self.shift.end_drag()
        if start != event.pos():
            self.shift.move_by_map(b.x() - a.x(), b.y() - a.y())

    def keyPressEvent(self, event) -> None:  # noqa: N802
        step = (10 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1) * self.canvas().mapUnitsPerPixel()
        moves = {Qt.Key.Key_Left: (-step, 0), Qt.Key.Key_Right: (step, 0), Qt.Key.Key_Up: (0, step), Qt.Key.Key_Down: (0, -step)}
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.shift.set_active(False)
        elif key in moves and self.shift.targets():
            self.shift.move_by_map(*moves[key])
        else:
            event.ignore()
            return
        event.accept()


class LayerShift(QObject):
    """The shift: its toggle `action`, the active image it moves, the tool and the overlay."""

    def __init__(self, iface, action, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.iface = iface
        self.canvas: QgsMapCanvas = iface.mapCanvas()
        self.action = action
        action.setCheckable(True)
        action.toggled.connect(self.set_active)
        self.active = False
        self.overlay = ShiftOverlay(self.canvas)
        self.overlay.hide()
        self.tool = ShiftTool(self.canvas, self)
        self.canvas.mapToolSet.connect(self._tool_set)
        self.iface.currentLayerChanged.connect(self._current_changed)
        #: The layer panel, for a group chosen there (QGIS's; tests may have none).
        self.view = iface.layerTreeView() if hasattr(iface, "layerTreeView") else None
        selection = self.view.selectionModel() if self.view is not None else None
        self._selection = selection
        if selection is not None:
            selection.currentChanged.connect(self._current_changed)

    def layer(self):
        """The image moved: the active layer when it is a file image (None while a group is chosen)."""
        if self.group() is not None:
            return None
        layer = self.iface.activeLayer()
        return layer if can_shift(layer) else None

    def group(self) -> Optional[QgsLayerTreeGroup]:
        """The group chosen in the layer panel (not the root), or None."""
        view = self.view
        if view is None or sip.isdeleted(view):
            return None
        node = view.currentNode()
        return node if isinstance(node, QgsLayerTreeGroup) and node.parent() is not None else None

    def targets(self) -> list:
        """What a move moves: the chosen group's file images (top first), else the active image; [] for none."""
        group = self.group()
        if group is not None:
            return [layer for layer in group_rasters(group) if can_shift(layer)]
        layer = self.layer()
        return [layer] if layer is not None else []

    @staticmethod
    def moved_together(targets: list) -> list:
        """
        `targets` and the images that move with them: the other image of a
        クイックパンシャープン (the pan of a sharpened image, the image a pan
        sharpens), so the pan's detail stays on the picture as it moves.
        """
        out = list(targets)
        ids = {layer.id() for layer in out}
        for layer in targets:
            other = quick_pan.partner(layer)
            if other is not None and other.id() not in ids and can_shift(other):
                out.append(other)
                ids.add(other.id())
        return out

    # On and off.

    def set_active(self, active: bool) -> None:
        if active == self.active:
            return
        self.active = active
        if self.action.isChecked() != active:
            self.action.blockSignals(True)
            self.action.setChecked(active)
            self.action.blockSignals(False)
        if active:
            map_tools.take(self.canvas, self.tool)
            targets = self.targets()
            if not targets:
                self.say(self.tr("ファイルの画像（またはそれを含むグループ）を選択すると、ドラッグで位置ずらしが可能"))
            else:
                self.say(self.tr("{name} を地図のドラッグか矢印キー（Shift で 10 倍）で移動。Esc で終了。{shift}").format(
                    name=self.target_name(targets), shift=self.readout_of(targets)))
        else:
            self._start_reset()
            self.end_drag()
            map_tools.give_back(self.canvas, self.tool)

    def _tool_set(self, new, old=None) -> None:
        if self.active and new is not self.tool:
            self.set_active(False)

    def _current_changed(self, *_) -> None:
        if self.active and self.targets():
            self.show_shift()

    def _start_reset(self) -> None:
        self.tool.forget_start()

    # The drag's copy of the image.

    def begin_drag(self) -> None:
        targets = self.targets()
        if not targets:
            return
        # The images as the map shows them (hidden ones move too, unseen: a group's, a クイックパンシャープン's pan).
        moved = {layer.id() for layer in self.moved_together(targets)}
        drawn = [layer for layer in self.canvas.layers() if layer.id() in moved]
        if not drawn and self.group() is None:
            # One hidden image chosen: its copy all the same.
            drawn = targets
        settings = QgsMapSettings(self.canvas.mapSettings())
        settings.setLayers(drawn)
        settings.setBackgroundColor(QColor(0, 0, 0, 0))
        job = QgsMapRendererParallelJob(settings)
        job.start()
        job.waitForFinished()
        self.overlay.image = job.renderedImage()
        self.overlay.offset = QPointF(0, 0)
        self.overlay.show()
        self.overlay.changed()

    def end_drag(self) -> None:
        self.overlay.hide()
        self.overlay.image = None

    # The move.

    def move_by_map(self, dx: float, dy: float) -> None:
        """
        Moves the image (a chosen group's images, each by the same) by dx, dy
        in the map's CRS, turned into each image's own CRS where it lies.
        """
        targets = self.moved_together(self.targets())
        if not targets:
            return
        map_crs = self.canvas.mapSettings().destinationCrs()
        project = QgsProject.instance()
        # The move is measured in the middle of the images, once per CRS, so images in one CRS move by exactly the same.
        area = QgsRectangle()
        area.setNull()
        for layer in targets:
            try:
                area.combineExtentWith(QgsCoordinateTransform(layer.crs(), map_crs, project).transformBoundingBox(layer.extent()))
            except Exception:  # noqa: BLE001 (QgsCsException)
                pass
        centre = area.center() if not area.isNull() else self.canvas.extent().center()
        deltas: dict = {}
        moves = []
        for layer in targets:
            crs = layer.crs().toWkt()
            if crs not in deltas:
                deltas[crs] = self._delta(map_crs, layer.crs(), centre, dx, dy)
            if deltas[crs] is None:
                self.iface.messageBar().pushWarning(self.tr("位置ずらし"), self.tr("{name} は地図の座標系に変換不可のため、移動しない").format(
                    name=layer.name()))
                continue
            x, y = get_shift(layer)
            moves.append((layer, x + deltas[crs][0], y + deltas[crs][1]))
        for layer, x, y in moves:
            self._move(layer, x, y)
        self.show_shift()

    @staticmethod
    def _delta(map_crs, layer_crs, centre: QgsPointXY, dx: float, dy: float) -> Optional[tuple]:
        """dx, dy of the map (or any CRS) at `centre` in the layer's CRS, or None (no transform there)."""
        try:
            to = QgsCoordinateTransform(map_crs, layer_crs, QgsProject.instance())
            a = to.transform(centre)
            b = to.transform(QgsPointXY(centre.x() + dx, centre.y() + dy))
        except Exception:  # noqa: BLE001 (QgsCsException: no transform where the image lies)
            return None
        mx, my = b.x() - a.x(), b.y() - a.y()
        return (mx, my) if math.isfinite(mx) and math.isfinite(my) else None

    def _move(self, layer, dx: float, dy: float) -> bool:
        try:
            set_shift(layer, dx, dy)
        except OSError as e:
            self.iface.messageBar().pushWarning(self.tr("位置ずらし"), self.tr("位置ずらしに失敗: {e}").format(e=error_text(e)))
            return False
        return True

    def set_shift(self, layer, dx: float, dy: float) -> None:
        """
        Moves the image to dx, dy (its CRS's units) from where its file puts
        it; an image that moves with it (`moved_together`) by as much.
        """
        x0, y0 = get_shift(layer)
        moves = [(layer, dx, dy)]
        centre = layer.extent().center()
        for other in self.moved_together([layer])[1:]:
            delta = self._delta(layer.crs(), other.crs(), centre, dx - x0, dy - y0)
            if delta is None:
                self.iface.messageBar().pushWarning(self.tr("位置ずらし"), self.tr("{name} は地図の座標系に変換不可のため、移動しない").format(
                    name=other.name()))
                continue
            x, y = get_shift(other)
            moves.append((other, x + delta[0], y + delta[1]))
        moved = [self._move(target, x, y) for target, x, y in moves]
        if moved[0]:
            self.show_shift()

    def set_shift_metres(self, layer, east: float, north: float) -> None:
        """Moves the image to `east`, `north` metres from where its file puts it."""
        mx, my = self.metres_per_unit(layer)
        self.set_shift(layer, east / mx, north / my)

    def reset(self) -> None:
        """Puts the active image (a chosen group's images) back where its file says."""
        targets = self.targets()
        if not targets:
            return
        moved = [layer for layer in self.moved_together(targets) if get_shift(layer) != (0.0, 0.0)]
        if not moved:
            self.say(self.tr("{name} はずらしなし").format(name=self.target_name(targets)))
            return
        for layer in moved:
            self._move(layer, 0, 0)
        self.show_shift()

    def metres_per_unit(self, layer) -> tuple[float, float]:
        """Ground metres per unit of the image's CRS east and north, at its middle."""
        measure = QgsDistanceArea()
        measure.setSourceCrs(layer.crs(), QgsProject.instance().transformContext())
        measure.setEllipsoid("EPSG:7030")
        extent: QgsRectangle = layer.extent()
        c = extent.center()
        d = max(extent.width(), extent.height()) / 100 or 1
        try:
            east = measure.measureLine(c, QgsPointXY(c.x() + d, c.y())) / d
            north = measure.measureLine(c, QgsPointXY(c.x(), c.y() + d)) / d
        except Exception:  # noqa: BLE001 (outside the CRS's area)
            return 1.0, 1.0
        return (east if math.isfinite(east) and east > 0 else 1.0), (north if math.isfinite(north) and north > 0 else 1.0)

    def shift_metres(self, layer) -> tuple[float, float]:
        """How far the image has been moved, metres east and north."""
        dx, dy = get_shift(layer)
        mx, my = self.metres_per_unit(layer)
        return dx * mx, dy * my

    def readout(self, layer) -> str:
        return format_shift(*self.shift_metres(layer))

    def readout_of(self, targets: list) -> str:
        """The images' move: one readout when they have all moved alike (to 0.1 m), else a note."""
        readouts = {self.readout(layer) for layer in targets}
        if len(readouts) == 1:
            return readouts.pop()
        return self.tr("ずらし量は画像ごとに異なる（すべて同じ量だけ移動）")

    def target_name(self, targets: list) -> str:
        group = self.group()
        if group is not None:
            return self.tr("グループ「{name}」の画像 {n} 枚").format(name=group.name(), n=len(targets))
        return targets[0].name()

    def show_shift(self) -> None:
        targets = self.targets()
        if not targets:
            return
        text = f"{self.target_name(targets)}: {self.readout_of(targets)}"
        bar = self.iface.statusBarIface() if hasattr(self.iface, "statusBarIface") else None
        if bar is not None:
            bar.showMessage(text, 10000)

    def say(self, text: str) -> None:
        self.iface.messageBar().pushInfo(self.tr("位置ずらし"), text)

    def close(self) -> None:
        self.set_active(False)
        selection = self._selection if self._selection is not None and not sip.isdeleted(self._selection) else None
        for signal, slot in ((self.canvas.mapToolSet, self._tool_set), (self.iface.currentLayerChanged, self._current_changed),
                             *([(selection.currentChanged, self._current_changed)] if selection is not None else [])):
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        self.canvas.scene().removeItem(self.overlay)
