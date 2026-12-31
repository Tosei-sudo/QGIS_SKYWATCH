"""
画像の欠け (core/obs/gaps.py): whether places lie wholly where an image is
drawn transparent: the file's no-data value, its alpha band or mask (QGIS
shows a file's mask as an alpha band of its own), a no-data value added in
the layer's properties. Black edges of a file with no no-data value are not
(tsudo 2026-12-05 「しない」).

Each layer is read by a provider of its own (raster_reader.reader: a clone
kept the file open after the image was closed), as the layer is on the main
thread (ImageGaps.prepare), opened when first read, in any thread: the image as it lies on
the map now (a SAR or GCP/RPC image as QGIS places it, one moved by 位置ずらし
or クイック幾何補正). Around each place SAMPLES × SAMPLES pixels are read,
from the place out to its reach (the thing's size) each way (QGIS reads
them from the pyramid when the file has one); the place is in the gap when
all of them are, in every file of the image.

QGIS gives a read that failed as a block of no data: taken for one, a share
that did not answer for a moment, or a file deleted under a VRT, put every
record in the gap (2026-12-24, seen while the image's COG was made: until it
was read from another file). Such a read is tried once more with the file
opened anew, then said (GapsUnread): every thing is shown.
"""
from __future__ import annotations

import math
import threading
from typing import Any, Optional, Sequence

from osgeo import gdal
from qgis.core import (
    Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsCoordinateTransformContext, QgsPointXY, QgsProject,
    QgsRasterLayer, QgsRectangle, QgsUnitTypes,
)

from ..core.obs.api import GapsUnread
from . import reconnect
from .obs_images import image_layers
from .raster_reader import reader_later

WGS84 = QgsCoordinateReferenceSystem("EPSG:4326")
#: Pixels read across a place's surroundings, each way (the outer ones at its reach).
SAMPLES = 5
#: Metres in a degree of latitude (and of longitude at the equator), near enough for a thing's surroundings.
METRES_PER_DEGREE = 111_320.0


def _number(v: Any) -> str:
    return repr(float(v)) if v is not None else ""


def layer_look(layer: QgsRasterLayer) -> tuple:
    """What the gaps read on a layer depend on: its file, place and no-data values (a change reads them again)."""
    p = layer.dataProvider()
    bands = []
    for b in range(1, p.bandCount() + 1):
        source = _number(p.sourceNoDataValue(b)) if p.sourceHasNoDataValue(b) else ""
        user = tuple((_number(r.min()), _number(r.max())) for r in p.userNoDataValues(b))
        bands.append((p.useSourceNoDataValue(b), source, user))
    renderer = layer.renderer()
    used = tuple(renderer.usesBands()) if renderer is not None else ()
    return (layer.id(), layer.source(), layer.crs().authid() or layer.crs().toWkt(), layer.extent().toString(9), used, tuple(bands))


def _block(provider, band: int, rect: QgsRectangle):
    """SAMPLES × SAMPLES pixels of a band; GapsUnread when the read failed (QGIS gives those as no data)."""
    gdal.ErrorReset()
    block = reconnect.told(provider, provider.block(band, rect, SAMPLES, SAMPLES))
    if block is None or not block.isValid():
        why = block.error().summary() if block is not None else ""
        raise GapsUnread(gdal.GetLastErrorMsg() or why or "画素の読み込みに失敗")
    return block


class _LayerGaps:
    """One layer's gap, read in any thread (one read at a time)."""

    def __init__(self, layer: QgsRasterLayer, context: QgsCoordinateTransformContext):
        self._open = reader_later(layer)
        #: Its file, opened when first read (`_reader`), and anew after a read that failed.
        self.provider = None
        self.crs = QgsCoordinateReferenceSystem(layer.crs())
        self.extent = QgsRectangle(layer.extent())
        self.to_layer = QgsCoordinateTransform(WGS84, self.crs, context)
        p = layer.dataProvider()
        count = p.bandCount()
        alphas = [b for b in range(1, count + 1) if p.colorInterpretation(b) == Qgis.RasterColorInterpretation.AlphaBand]
        self.alpha = alphas[0] if alphas else 0
        renderer = layer.renderer()
        used = [b for b in (renderer.usesBands() if renderer is not None else []) if 0 < b <= count and b != self.alpha]
        #: The bands drawn (any of them no-data: the pixel is not drawn), all but the alpha band when the renderer does not say.
        self.bands = used or [b for b in range(1, count + 1) if b != self.alpha]
        self.geographic = self.crs.isGeographic()
        try:
            self.per_metre = 1.0 if self.geographic else QgsUnitTypes.fromUnitToUnitFactor(Qgis.DistanceUnit.Meters, self.crs.mapUnits())
        except Exception:  # noqa: BLE001 (units unknown: taken as metres)
            self.per_metre = 1.0
        if not self.per_metre or not math.isfinite(self.per_metre):
            self.per_metre = 1.0
        self.lock = threading.Lock()

    def _reader(self):
        """The layer's own reader (under `lock`); GapsUnread when its file cannot be opened (tried again the next time)."""
        if self.provider is None:
            self.provider = self._open()
        if self.provider is None:
            raise GapsUnread(gdal.GetLastErrorMsg() or "ファイルの読み込みに失敗")
        return self.provider

    def _around(self, lon: float, lat: float, reach_m: float) -> QgsRectangle:
        """The place's surroundings, to its reach, in the layer's coordinates; GapsUnread when they cannot be found."""
        if not self.crs.isValid():
            raise GapsUnread("座標系が不明")
        try:
            at = self.to_layer.transform(QgsPointXY(lon, lat))
        except Exception as error:  # noqa: BLE001 (a place the layer's CRS cannot hold)
            raise GapsUnread(f"座標を変換できない（{error}）") from None
        if not self.to_layer.isValid() or not self.geographic and at.x() == lon and at.y() == lat:
            # (QGIS gives the place back as it was, and says nothing, once the thread that first made the CRS has ended:
            # taken for a place off the image, every thing was in its gap, 2026-12-28.)
            raise GapsUnread("座標を変換できない")
        if self.geographic:
            dy = reach_m / METRES_PER_DEGREE
            dx = reach_m / (METRES_PER_DEGREE * max(0.01, math.cos(math.radians(lat))))
        else:
            dx = dy = reach_m * self.per_metre
        return QgsRectangle(at.x() - dx, at.y() - dy, at.x() + dx, at.y() + dy)

    def in_gap(self, lon: float, lat: float, reach_m: float) -> bool:
        """Whether every pixel read around a place is not drawn (outside the layer too); GapsUnread when they cannot be read."""
        rect = self._around(lon, lat, reach_m)
        if not rect.intersects(self.extent):
            # (No middle of a pixel read lies on the image: QGIS says so of such a block as of one it failed to read.)
            return True
        # Wide enough that the middles of the outer pixels read are at the reach.
        rect.scale(SAMPLES / (SAMPLES - 1))
        with self.lock:
            try:
                return self._all_gap(rect)
            except GapsUnread:
                # The file opened anew: a share back after a break does not read through what was open before it.
                self.provider = None
            try:
                return self._all_gap(rect)
            except GapsUnread:
                self.provider = None
                raise

    def _all_gap(self, rect: QgsRectangle) -> bool:
        """Whether no pixel read in `rect` is drawn (under `lock`)."""
        n = SAMPLES
        provider = self._reader()
        open_ = [[True] * n for _ in range(n)]
        if self.alpha:
            block = _block(provider, self.alpha, rect)
            for r in range(n):
                for c in range(n):
                    if block.isNoData(r, c) or block.value(r, c) == 0:
                        open_[r][c] = False
        for band in self.bands:
            if not any(any(row) for row in open_):
                break
            block = _block(provider, band, rect)
            for r in range(n):
                for c in range(n):
                    if open_[r][c] and block.isNoData(r, c):
                        open_[r][c] = False
        return not any(any(row) for row in open_)


class ImageGaps:
    """
    The open images' gaps (book.read_gaps): `prepare` on the main thread (the
    layers as they are now), then called in any thread with (image id,
    places (lon, lat, reach m)) → whether each lies wholly in the image's gap;
    None for an image not prepared (not open as a file); GapsUnread when one
    of its files cannot be read.
    """

    def __init__(self) -> None:
        self._images: dict[str, tuple[Any, list[_LayerGaps]]] = {}

    def prepare(self, images: Sequence[Any], project: Optional[QgsProject] = None) -> dict[str, Any]:
        """The images' layers read as they lie now (main thread); their looks by image id (book.gaps.look)."""
        project = project or QgsProject.instance()
        context = project.transformContext()
        kept: dict[str, tuple[Any, list[_LayerGaps]]] = {}
        for image in images:
            layers = [layer for layer in image_layers(image, project) if layer.isValid()]
            if not layers:
                continue
            look = tuple(layer_look(layer) for layer in layers)
            old = self._images.get(image.id)
            if old is not None and old[0] == look:
                kept[image.id] = old
                continue
            try:
                kept[image.id] = (look, [_LayerGaps(layer, context) for layer in layers])
            except Exception:  # noqa: BLE001 (a layer that cannot be read: its image's things are shown)
                continue
        self._images = kept
        return {image_id: entry[0] for image_id, entry in kept.items()}

    def let_go(self, layer_ids: Sequence[str]) -> None:
        """The images with any of these layers forgotten (their clones and files let go of): layers about to be removed."""
        going = set(layer_ids)
        self._images = {image_id: entry for image_id, entry in self._images.items()
                        if not going & {look[0] for look in entry[0]}}

    def forget(self) -> None:
        """Every image forgotten (the plugin unloads: the readers and their files let go of)."""
        self._images = {}

    def __call__(self, image_id: str, places: Sequence[tuple]) -> Optional[list[bool]]:
        entry = self._images.get(image_id)
        if entry is None or not entry[1]:
            return None
        layers = entry[1]
        return [all(layer.in_gap(lon, lat, reach) for layer in layers) for lon, lat, reach in places]
