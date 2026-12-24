"""
自動位置補正 in QGIS (core/obs/lineup.py): the AI results of an image where
they are drawn, the image drawn on a grid about the things beside the image
before or the basemap, and the image moved (位置ずらし, with its クイック
パンシャープン partner) by the offset found, to be taken back.

The pictures are drawn as the map shows the layers (moved, corrected), on a
plane in metres about the things (north up), each alone.
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

import numpy as np
from qgis.core import (
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeatureRequest, QgsGeometry, QgsMapRendererCustomPainterJob, QgsMapSettings,
    QgsPointXY, QgsProject, QgsRasterLayer, QgsRectangle, QgsVectorLayer,
)
from qgis.PyQt.QtCore import QSize, Qt
from qgis.PyQt.QtGui import QColor, QImage, QPainter

from ..core.ai_results import detected_kind
from ..core.obs.api import lineup
from ..core.util import text_of
from . import quick_pan, shift_io
from .ai_io import image_rgba
from .ai_results_io import RESULTS_OF, measured
from .ai_shift_io import is_following_layer, rasters_of
from .basemap_layer import base_map_layers

WGS84 = QgsCoordinateReferenceSystem("EPSG:4326")
#: Pixels across the pictures at most and at least; the finest pixel (m) a basemap is drawn at.
MOST = 1024
LEAST = 256
FINEST_MAP = 0.5


def _plain(value):
    return None if value is None or (hasattr(value, "isNull") and value.isNull()) else value


# ---- the AI results -------------------------------------------------------------------------------------------------


def _spot(g: QgsGeometry, crs, kind: str, length=None) -> Optional[lineup.Spot]:
    if g is None or g.isEmpty():
        return None
    g = QgsGeometry(g)
    if crs != WGS84:
        try:
            g.transform(QgsCoordinateTransform(crs, WGS84, QgsProject.instance()))
        except Exception:  # noqa: BLE001 (outside the CRS's area)
            return None
    place = measured(g)
    if place is None:
        return None
    lon, lat, measured_length, _width = place
    return lineup.Spot(lon, lat, kind, length if length else measured_length)


def ai_spots(image_id: str, taxonomy: Sequence = (), project: Optional[QgsProject] = None) -> list[lineup.Spot]:
    """
    The AI results of an image where they are drawn (moved with it): the
    layers of its external results (観測記録 draws them: those above its lowest
    score) and the layers of the plugin's own AI (物体検出, 似たもの, AI 抽出);
    the 種別 the classification gives a class, the long side as the length.
    """
    project = project or QgsProject.instance()
    out: list[lineup.Spot] = []
    for layer in project.mapLayers().values():
        if not isinstance(layer, QgsVectorLayer) or not layer.isValid():
            continue
        names = layer.fields().names()
        if str(layer.customProperty(RESULTS_OF) or "") == image_id:
            ours = None
        elif is_following_layer(layer):
            ours = layer.fields().indexOf("image_id")
        else:
            continue
        length_at = layer.fields().indexOf("length_m")
        for f in layer.getFeatures(QgsFeatureRequest()):
            if ours is not None and text_of(_plain(f[ours])) != image_id:
                continue
            kind = text_of(_plain(f["kind"])) if "kind" in names else ""
            if not kind:
                kind = detected_kind(text_of(_plain(f["class"])), {}, taxonomy) if "class" in names else ""
            length = _plain(f[length_at]) if length_at >= 0 else None
            spot = _spot(f.geometry() if f.hasGeometry() else None, layer.crs(), kind,
                         float(length) if isinstance(length, (int, float)) and length > 0 else None)
            if spot is not None:
                out.append(spot)
    return out


# ---- the pictures ---------------------------------------------------------------------------------------------------


@dataclass
class Grid:
    """Where the pictures are drawn: a square on the plane (m) about `origin` (lon, lat), n × n pixels of `pixel` m."""
    origin: tuple
    x: float
    y: float
    n: int
    pixel: float

    @property
    def crs(self) -> QgsCoordinateReferenceSystem:
        return QgsCoordinateReferenceSystem.fromProj(
            f"+proj=aeqd +lat_0={self.origin[1]} +lon_0={self.origin[0]} +datum=WGS84 +units=m +no_defs")

    @property
    def extent(self) -> QgsRectangle:
        half = self.n * self.pixel / 2
        return QgsRectangle(self.x - half, self.y - half, self.x + half, self.y + half)

    def coarser(self, pixel: float) -> "Grid":
        """The same square at pixels at least `pixel` m (fewer of them; LEAST at the fewest)."""
        if pixel <= self.pixel:
            return self
        side = self.n * self.pixel
        n = MOST
        while n > LEAST and side / n < pixel:
            n //= 2
        return Grid(self.origin, self.x, self.y, n, side / n)


def _extent_in(layer, crs) -> Optional[QgsRectangle]:
    try:
        return QgsCoordinateTransform(layer.crs(), crs, QgsProject.instance()).transformBoundingBox(layer.extent())
    except Exception:  # noqa: BLE001 (QgsCsException)
        return None


def grid_for(things: Sequence[lineup.Spot], rasters: Sequence) -> Optional[Grid]:
    """
    The square the pictures are drawn on: about the things (and as far
    around as an offset is looked for), within the image, at the image's
    own pixel or coarser (MOST across at most); None without things or an
    image there.
    """
    if not things or not rasters:
        return None
    origin = (float(np.mean([t.lon for t in things])), float(np.mean([t.lat for t in things])))
    probe = Grid(origin, 0.0, 0.0, 1, 1.0)
    crs = probe.crs
    k = lineup.METRES_PER_DEGREE * math.cos(math.radians(origin[1]))
    xs = [(t.lon - origin[0]) * k for t in things]
    ys = [(t.lat - origin[1]) * lineup.METRES_PER_DEGREE for t in things]
    area = QgsRectangle(min(xs) - lineup.MAX_OFFSET, min(ys) - lineup.MAX_OFFSET, max(xs) + lineup.MAX_OFFSET, max(ys) + lineup.MAX_OFFSET)
    image = QgsRectangle()
    image.setNull()
    native = math.inf
    for layer in rasters:
        e = _extent_in(layer, crs)
        if e is None or e.isEmpty():
            continue
        image.combineExtentWith(e)
        if layer.width() > 0:
            native = min(native, e.width() / layer.width())
    if image.isNull():
        return None
    area = area.intersect(image)
    if area.isEmpty():
        return None
    native = native if math.isfinite(native) and native > 0 else 1.0
    centre = area.center()
    # The whole of the things' area when the square stays mostly on the image, else its middle.
    side = max(area.width(), area.height())
    square = QgsRectangle(centre.x() - side / 2, centre.y() - side / 2, centre.x() + side / 2, centre.y() + side / 2)
    on = square.intersect(image)
    if on.isEmpty() or on.area() < 0.6 * square.area():
        side = min(area.width(), area.height())
    side = max(side, LEAST * native)
    pixel = max(native, side / MOST)
    n = MOST
    while n > LEAST and side / pixel <= n / 2:
        n //= 2
    return Grid(origin, centre.x(), centre.y(), n, pixel)


def render(layers: Sequence, grid: Grid) -> np.ndarray:
    """The layers drawn alone on the grid (as the map shows them), RGBA, nothing drawn transparent."""
    settings = QgsMapSettings()
    settings.setLayers(list(layers))
    settings.setDestinationCrs(grid.crs)
    settings.setExtent(grid.extent)
    settings.setOutputSize(QSize(grid.n, grid.n))
    settings.setOutputDpi(96)
    settings.setBackgroundColor(QColor(0, 0, 0, 0))
    settings.setFlag(QgsMapSettings.Flag.Antialiasing, False)
    settings.setTransformContext(QgsProject.instance().transformContext())
    image = QImage(grid.n, grid.n, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    job = QgsMapRendererCustomPainterJob(settings, painter)
    job.renderSynchronously()
    painter.end()
    return image_rgba(image)


def previous_image(things: Sequence[tuple], image_id: str) -> str:
    """The image most of the things were carried from (the image before), '' for none other."""
    counts = Counter(source for _o, source in things if source and source != image_id)
    return counts.most_common(1)[0][0] if counts else ""


def texture_clue(rasters: Sequence, before: Sequence, grid: Grid) -> Callable[[], Optional[tuple]]:
    """The image against the image before (its texture): (east, north, strength) or None."""
    def clue():
        a, b = render(before, grid), render(rasters, grid)
        return lineup.picture_offset(lineup.brightness_of(a), lineup.brightness_of(b), grid.pixel)
    return clue


def basemap_clue(rasters: Sequence, basemap, grid: Grid) -> Callable[[], Optional[tuple]]:
    """
    The image against the basemap: a photo's texture as the image before's,
    a map's outlines (the shore, buildings, roads, runways) against the
    image's edges. (east, north, strength) or None.
    """
    def clue():
        g = grid.coarser(FINEST_MAP)
        base, image = render([basemap], g), render(rasters, g)
        if lineup.is_map(base):
            return lineup.picture_offset(lineup.edges_of(base), lineup.edges_of(image), g.pixel)
        return lineup.picture_offset(lineup.brightness_of(base), lineup.brightness_of(image), g.pixel)
    return clue


def basemap(project: Optional[QgsProject] = None):
    """The basemap (背景地図) in the project, None without one."""
    layers = base_map_layers(project)
    return layers[0] if layers else None


# ---- moving the image -----------------------------------------------------------------------------------------------


def moved_together(layers: Sequence) -> list:
    """The image's layers and their クイックパンシャープン partners (moved as one, as 位置ずらし does)."""
    out = list(layers)
    ids = {layer.id() for layer in out}
    for layer in layers:
        other = quick_pan.partner(layer)
        if other is not None and other.id() not in ids and shift_io.can_shift(other):
            out.append(other)
            ids.add(other.id())
    return out


def delta_in(layer, lon: float, lat: float, east: float, north: float) -> Optional[tuple]:
    """`east`, `north` metres at (lon, lat) in the layer's CRS units, None where it cannot say."""
    k = lineup.METRES_PER_DEGREE * math.cos(math.radians(lat))
    try:
        to = QgsCoordinateTransform(WGS84, layer.crs(), QgsProject.instance())
        a = to.transform(QgsPointXY(lon, lat))
        b = to.transform(QgsPointXY(lon + east / k, lat + north / lineup.METRES_PER_DEGREE))
    except Exception:  # noqa: BLE001 (QgsCsException)
        return None
    dx, dy = b.x() - a.x(), b.y() - a.y()
    return (dx, dy) if math.isfinite(dx) and math.isfinite(dy) else None


def move_image(image_id: str, east: float, north: float, at: tuple) -> tuple[dict, list]:
    """
    Moves the image's layers (and their partners) `east`, `north` metres
    (measured at `at`, lon lat) further: ({layer id: its shift before}, the
    names of those that could not be moved).
    """
    before: dict = {}
    failed: list = []
    for layer in moved_together(rasters_of(image_id)):
        d = delta_in(layer, at[0], at[1], east, north)
        x, y = shift_io.get_shift(layer)
        if d is None:
            failed.append(layer.name())
            continue
        try:
            shift_io.set_shift(layer, x + d[0], y + d[1])
        except OSError:
            failed.append(layer.name())
            continue
        before[layer.id()] = (x, y)
    return before, failed


def put_back(before: dict, project: Optional[QgsProject] = None) -> int:
    """The layers moved back to their shifts before (自動位置補正 taken back): how many."""
    project = project or QgsProject.instance()
    done = 0
    for layer_id, (x, y) in before.items():
        layer = project.mapLayer(layer_id)
        if isinstance(layer, QgsRasterLayer) and shift_io.can_shift(layer):
            try:
                shift_io.set_shift(layer, x, y)
                done += 1
            except OSError:
                continue
    return done
