"""
AI results follow the image's 「位置ずらし」 (tsudo 2026-12-02: 「AI結果、
外部AI結果を、画像の位置ずらしに追随させるべきではないかな」).

An AI result is where the image's own file shows the thing: another
system's (aiResultSources, the detectionOutputs tables read back) as it came,
placed by the file's own georeferencing; the plugin's own (物体検出（AI）,
似たものを探す, クリック抽出) where the image lay when it was made. On the map
they are drawn moved as far as their image is moved (shift_io), so they stay
on the thing:

- the dock 「AI 結果」 draws another system's results moved by the image's
  shift (`shown`), and records them where they are shown (their pixel is the
  file's, as before);
- a layer the plugin's AI made (fields `image_id` and `class`) is moved with
  its image (`AiShiftKeeper`, `follow`): how far it is drawn moved, per image
  file, is kept on the layer (`PROPERTY`, saved with the project). A layer in
  editing is moved in its edit buffer, and put back where its saved features
  lie when the edits are rolled back. A layer that does not say yet (made
  before, opened from a file, just made) is taken to lie where its image lies
  when first seen; moving its features keeps those the model made as the
  model's (「AI のまま」, ai_transfer_io's ORIGIN);
- 「検出結果を DB へ転記」 sends a layer's features where the file shows them
  (`filed`): the tables hold what other systems' results hold, so whoever
  opens the image, moved or not, sees them on the thing.

Not moved: observation records and checked areas (where the thing is on the
ground, saved), the layers of 分類・変化抽出, and the warp of クイック幾何補正
(only the shift added to it).

The shift of an image file is in its layer's CRS (shift_io); a result is
moved by it there, vertex by vertex, whatever the result layer's CRS.
"""
from __future__ import annotations

import json
import math
from typing import Iterable, Optional

from qgis.core import (
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature, QgsFeatureRequest, QgsGeometry, QgsProject, QgsRasterLayer,
    QgsRectangle, QgsVectorDataProvider, QgsVectorLayer,
)
from qgis.PyQt import sip
from qgis.PyQt.QtCore import QCoreApplication, QObject, QTimer

from . import shift_io
from .ai_results_io import RESULTS_OF
from .ai_transfer_io import ORIGIN, geometry_text
from .obs_images import IMAGE_ID, file_name

#: On a layer of the plugin's AI: how far its features are drawn moved, per image file
#: `{file: {"dx", "dy", "crs", "image", "box": [west, south, east, north]}}` (the shift in `crs`, the file's place WGS 84).
PROPERTY = "mikage/ai_shift"

WGS84 = QgsCoordinateReferenceSystem("EPSG:4326")

_signals = None


def _tr(text: str) -> str:
    return QCoreApplication.translate("AiShift", text)


def signals():
    """`followed(layer_id)`: a layer of the plugin's AI was moved with its image (its features changed)."""
    global _signals
    if _signals is None:
        from qgis.PyQt.QtCore import pyqtSignal

        class Signals(QObject):
            followed = pyqtSignal(str)

        _signals = Signals()
    return _signals


# ---- images ---------------------------------------------------------------------------------------------------------


def image_id_of(raster) -> str:
    """The id the observation book and the plugin's AI give an image layer: the catalog's, else the file name."""
    try:
        return str(raster.customProperty(IMAGE_ID) or "") or file_name(raster)
    except RuntimeError:  # deleted
        return ""


def rasters_of(image_id: str, project: Optional[QgsProject] = None) -> list:
    """The file image layers (that 位置ずらし moves) of an image."""
    if not image_id:
        return []
    project = project or QgsProject.instance()
    return [layer for layer in project.mapLayers().values()
            if isinstance(layer, QgsRasterLayer) and shift_io.can_shift(layer) and image_id_of(layer) == image_id]


def _crs_text(crs: QgsCoordinateReferenceSystem) -> str:
    return crs.authid() or crs.toWkt()


def _crs_of(text: str) -> QgsCoordinateReferenceSystem:
    crs = QgsCoordinateReferenceSystem(text) if text else QgsCoordinateReferenceSystem()
    return crs if crs.isValid() else QgsCoordinateReferenceSystem.fromWkt(text or "")


def file_box(raster) -> Optional[list]:
    """Where the image's file puts it (its extent before the shift), WGS 84 [west, south, east, north]; None when not known."""
    try:
        extent = QgsRectangle(raster.extent())
        dx, dy = shift_io.get_shift(raster)
        extent = QgsRectangle(extent.xMinimum() - dx, extent.yMinimum() - dy, extent.xMaximum() - dx, extent.yMaximum() - dy)
        if raster.crs() != WGS84:
            extent = QgsCoordinateTransform(raster.crs(), WGS84, QgsProject.instance()).transformBoundingBox(extent)
    except Exception:  # noqa: BLE001 (QgsCsException: an extent the CRS cannot carry)
        return None
    box = [extent.xMinimum(), extent.yMinimum(), extent.xMaximum(), extent.yMaximum()]
    return box if all(math.isfinite(v) for v in box) else None


def _inside(box, x: float, y: float, grow: float = 0.02) -> bool:
    if not box:
        return False
    w, s, e, n = box
    mx, my = (e - w) * grow, (n - s) * grow
    return w - mx <= x <= e + mx and s - my <= y <= n + my


def _centre_wgs84(geometry: QgsGeometry, crs: QgsCoordinateReferenceSystem) -> Optional[tuple]:
    if geometry is None or geometry.isEmpty():
        return None
    try:
        c = geometry.boundingBox().center()
        if crs.isValid() and crs != WGS84:
            c = QgsCoordinateTransform(crs, WGS84, QgsProject.instance()).transform(c)
    except Exception:  # noqa: BLE001
        return None
    return c.x(), c.y()


# ---- moving a geometry ----------------------------------------------------------------------------------------------


def moved(geometry: QgsGeometry, crs: QgsCoordinateReferenceSystem, start: tuple, end: tuple) -> Optional[QgsGeometry]:
    """
    A geometry (in `crs`) drawn moved by `start` (dx, dy, its CRS) from where
    its file puts it, drawn moved by `end` instead; None when it cannot be (a
    place outside a CRS).
    """
    g = QgsGeometry(geometry)
    (sx, sy, scrs), (ex, ey, ecrs) = start, end
    project = QgsProject.instance()
    try:
        if crs == scrs == ecrs:
            g.translate(ex - sx, ey - sy)
            return g
        if crs != scrs:
            g.transform(QgsCoordinateTransform(crs, scrs, project))
        g.translate(-sx, -sy)
        if scrs != ecrs:
            g.transform(QgsCoordinateTransform(scrs, ecrs, project))
        g.translate(ex, ey)
        if ecrs != crs:
            g.transform(QgsCoordinateTransform(ecrs, crs, project))
    except Exception:  # noqa: BLE001 (QgsCsException)
        return None
    if g.isEmpty() or not all(math.isfinite(v.x()) and math.isfinite(v.y()) for v in g.vertices()):
        return None
    return g


def shift_of(raster) -> tuple:
    """The image's shift as (dx, dy, its CRS)."""
    dx, dy = shift_io.get_shift(raster)
    return dx, dy, raster.crs()


def shown(geometry: QgsGeometry, rasters: Iterable, crs: QgsCoordinateReferenceSystem = WGS84) -> QgsGeometry:
    """
    A result placed by its image's own file (another system's), where it is
    drawn: moved as far as the image file it lies on (one of `rasters`, the
    image's layers) is moved. As it is when none is moved.
    """
    rasters = list(rasters)
    if geometry is None or geometry.isEmpty() or not rasters:
        return geometry
    raster = rasters[0]
    if len(rasters) > 1:
        centre = _centre_wgs84(geometry, crs)
        if centre is not None:
            raster = next((r for r in rasters if _inside(file_box(r), *centre, grow=0)), raster)
    dx, dy, rcrs = shift_of(raster)
    if not dx and not dy:
        return geometry
    out = moved(geometry, crs, (0.0, 0.0, rcrs), (dx, dy, rcrs))
    return out if out is not None else geometry


def any_moved(rasters: Iterable) -> bool:
    return any(shift_io.get_shift(r) != (0.0, 0.0) for r in rasters)


# ---- the layers of the plugin's AI ----------------------------------------------------------------------------------


def is_following_layer(layer) -> bool:
    """A layer the plugin's AI made of an image (物体検出, 似たもの, クリック抽出: `image_id` and `class`), not the dock's own."""
    try:
        if not isinstance(layer, QgsVectorLayer) or not layer.isValid() or layer.customProperty(RESULTS_OF) is not None:
            return False
        names = layer.fields().names()
    except RuntimeError:
        return False
    return "image_id" in names and "class" in names


def entries(layer) -> dict:
    """How far the layer's features are drawn moved, per image file (PROPERTY)."""
    try:
        value = json.loads(str(layer.customProperty(PROPERTY) or "") or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _save(layer, found: dict) -> None:
    layer.setCustomProperty(PROPERTY, json.dumps(found, ensure_ascii=False))


def _entry_shift(entry: dict) -> Optional[tuple]:
    try:
        return float(entry["dx"]), float(entry["dy"]), _crs_of(str(entry.get("crs") or ""))
    except (KeyError, TypeError, ValueError):
        return None


def _entry(raster, dx: float, dy: float) -> dict:
    return {"dx": dx, "dy": dy, "crs": _crs_text(raster.crs()), "image": image_id_of(raster), "box": file_box(raster)}


def _text(value) -> str:
    if value is None or (hasattr(value, "isNull") and value.isNull()):
        return ""
    return str(value)


def _layer_images(layer) -> set:
    index = layer.fields().indexOf("image_id")
    request = QgsFeatureRequest().setFlags(QgsFeatureRequest.Flag.NoGeometry).setSubsetOfAttributes([index])
    return {t for t in (_text(f[index]) for f in layer.getFeatures(request)) if t}


def _features_on(layer, raster, image: str) -> list:
    """The layer's features on the image file of `raster` (those of its image; with no image, when the layer is of it alone)."""
    alone = _layer_images(layer) <= {image}
    others = len(rasters_of(image)) > 1
    box = file_box(raster) if others else None
    out = []
    for f in layer.getFeatures():
        own = _text(f["image_id"])
        if own != image and (own or not alone):
            continue
        if not f.hasGeometry():
            continue
        if others:
            centre = _centre_wgs84(f.geometry(), layer.crs())
            if centre is None or not _inside(box, *centre):
                continue
        out.append(f)
    return out


def _can_change(layer) -> bool:
    if layer.isEditable():
        return True
    provider = layer.dataProvider()
    return provider is not None and bool(provider.capabilities() & QgsVectorDataProvider.Capability.ChangeGeometries)


def _put(layer, changes: dict) -> bool:
    """The features moved: in the edit buffer while the layer is being edited, else in its data."""
    if layer.isEditable():
        layer.beginEditCommand(_tr("位置ずらしに追随"))
        for fid, g in changes.items():
            layer.changeGeometry(fid, g)
        layer.endEditCommand()
        return True
    ok = layer.dataProvider().changeGeometryValues(changes)
    layer.updateExtents()
    layer.triggerRepaint()
    return bool(ok)


def _keep_origin(layer, before: dict, after: dict) -> None:
    """The features the model made, moved: still the model's (ORIGIN moved with them, the class kept)."""
    try:
        origin = json.loads(layer.customProperty(ORIGIN) or "{}")
    except (TypeError, ValueError):
        return
    if not isinstance(origin, dict) or not origin:
        return
    crs = layer.crs()
    changed = False
    for fid, g in after.items():
        made = origin.get(str(fid))
        if isinstance(made, dict) and made.get("geometry") == geometry_text(before[fid], crs):
            made["geometry"] = geometry_text(g, crs)
            changed = True
    if changed:
        layer.setCustomProperty(ORIGIN, json.dumps(origin, ensure_ascii=False))


def follow(layer, raster, before: Optional[tuple] = None) -> int:
    """
    Moves the layer's features on the image file of `raster` as far as it is
    moved now; `before` (dx, dy) how far it was moved, for a layer that does
    not say yet (else where it lies now). The number of features moved.
    """
    image = image_id_of(raster)
    file = shift_io.original_source(raster)
    found = entries(layer)
    kept = found.get(file)
    now = shift_of(raster)
    start = _entry_shift(kept) if isinstance(kept, dict) else None
    if start is None:
        bx, by = before if before is not None else now[:2]
        start = (bx, by, now[2])
    if start[2] == now[2] and abs(start[0] - now[0]) < 1e-12 and abs(start[1] - now[1]) < 1e-12:
        if kept is None:
            found[file] = _entry(raster, now[0], now[1])
            _save(layer, found)
        return 0
    if not _can_change(layer):
        return 0
    crs = layer.crs()
    old, new = {}, {}
    for f in _features_on(layer, raster, image):
        g = moved(f.geometry(), crs, start, now)
        if g is not None:
            old[f.id()], new[f.id()] = QgsGeometry(f.geometry()), g
    if new and not _put(layer, new):
        return 0
    _keep_origin(layer, old, new)
    found[file] = _entry(raster, now[0], now[1])
    _save(layer, found)
    if new:
        signals().followed.emit(layer.id())
    return len(new)


def sync(layer, project: Optional[QgsProject] = None) -> int:
    """The layer's features moved as far as their images are moved now (those open); those not known yet taken as there."""
    count = 0
    for image in sorted(_layer_images(layer)):
        for raster in rasters_of(image, project):
            count += follow(layer, raster)
    return count


def filed(layer, feature: QgsFeature) -> QgsGeometry:
    """A feature of a layer of the plugin's AI where its image's file shows it (the shift it is drawn moved by taken off)."""
    g = feature.geometry()
    found = entries(layer)
    if g is None or g.isEmpty() or not found:
        return g
    image = _text(feature["image_id"]) if feature.fields().indexOf("image_id") >= 0 else ""
    candidates = [e for e in found.values() if isinstance(e, dict) and (not image or e.get("image") in ("", None, image))]
    if not candidates:
        return g
    entry = candidates[0]
    if len(candidates) > 1:
        centre = _centre_wgs84(g, layer.crs())
        if centre is not None:
            entry = next((e for e in candidates if _inside(e.get("box"), *centre)), entry)
    start = _entry_shift(entry)
    if start is None or (not start[0] and not start[1]):
        return g
    out = moved(g, layer.crs(), start, (0.0, 0.0, start[2]))
    return out if out is not None else g


class AiShiftKeeper(QObject):
    """
    Moves the layers of the plugin's AI with their images: when an image is
    moved or put back (shift_io), opened (its layers' features to where it
    lies), and when a layer comes (made, or opened with a project); keeps a
    layer in editing right when its edits are rolled back.
    """

    def __init__(self, project: Optional[QgsProject] = None, parent: Optional[QObject] = None):
        super().__init__(parent)
        self.project = project or QgsProject.instance()
        #: The layers watched for their editing: {layer id: (layer, [(signal, slot)])}.
        self.watched: dict = {}
        #: What a layer in editing said when its features were last saved (PROPERTY, ORIGIN).
        self.saved: dict = {}
        self._added: list = []
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.setInterval(0)
        self._later.timeout.connect(self._settle)
        shift_io.signals().moved_from.connect(self._moved)
        self.project.layersAdded.connect(self._layers_added)
        self.project.layersWillBeRemoved.connect(self._layers_removed)
        for layer in self.project.mapLayers().values():
            if is_following_layer(layer):
                self._watch(layer)

    # The images.

    def _moved(self, layer_id: str, dx: float, dy: float) -> None:
        raster = self.project.mapLayer(layer_id)
        if not isinstance(raster, QgsRasterLayer):
            return
        image = image_id_of(raster)
        for layer in self._layers_of(image):
            follow(layer, raster, before=(dx, dy))

    def _layers_of(self, image: str) -> list:
        out = []
        for layer in self.project.mapLayers().values():
            if is_following_layer(layer):
                try:
                    if image in _layer_images(layer):
                        out.append(layer)
                except RuntimeError:
                    pass
        return out

    # Layers coming and going.

    def _layers_added(self, layers) -> None:
        # A moment later: the layers of a project (or an image and its results) all there, a layer just made named.
        self._added += [layer.id() for layer in layers]
        self._later.start()

    def _settle(self) -> None:
        ids, self._added = self._added, []
        for layer_id in dict.fromkeys(ids):
            layer = self.project.mapLayer(layer_id)
            if layer is None or sip.isdeleted(layer):
                continue
            if is_following_layer(layer):
                self._watch(layer)
                sync(layer, self.project)
            elif isinstance(layer, QgsRasterLayer) and shift_io.can_shift(layer):
                for ai in self._layers_of(image_id_of(layer)):
                    follow(ai, layer)

    def _layers_removed(self, ids) -> None:
        for layer_id in ids:
            self._unwatch(layer_id)

    # Editing.

    def _watch(self, layer) -> None:
        if layer.id() in self.watched:
            return
        layer_id = layer.id()
        slots = [(layer.editingStarted, lambda: self._remember(layer_id)),
                 (layer.afterCommitChanges, lambda: self._remember(layer_id)),
                 (layer.afterRollBack, lambda: self._rolled_back(layer_id))]
        for signal, slot in slots:
            signal.connect(slot)
        self.watched[layer_id] = (layer, slots)
        if layer.isEditable():
            self._remember(layer_id)

    def _unwatch(self, layer_id: str) -> None:
        layer, slots = self.watched.pop(layer_id, (None, []))
        self.saved.pop(layer_id, None)
        if layer is None or sip.isdeleted(layer):
            return
        for signal, slot in slots:
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass

    def _remember(self, layer_id: str) -> None:
        layer = self.project.mapLayer(layer_id)
        if layer is not None:
            self.saved[layer_id] = (layer.customProperty(PROPERTY), layer.customProperty(ORIGIN))

    def _rolled_back(self, layer_id: str) -> None:
        """The edits thrown away: the features where they were saved, then moved to where their images lie now."""
        layer = self.project.mapLayer(layer_id)
        kept = self.saved.pop(layer_id, None)
        if layer is None or kept is None:
            return
        for key, value in zip((PROPERTY, ORIGIN), kept):
            if value is None:
                layer.removeCustomProperty(key)
            else:
                layer.setCustomProperty(key, value)
        # Once the roll back is done (QGIS tells it with the edit buffer still there).
        QTimer.singleShot(0, lambda: self._after_roll_back(layer_id))

    def _after_roll_back(self, layer_id: str) -> None:
        layer = self.project.mapLayer(layer_id)
        if layer is None or sip.isdeleted(layer):
            return
        if layer.isEditable():
            # Rolled back to go on editing: what a later roll back gives back.
            self._remember(layer_id)
        if sync(layer, self.project) == 0:
            signals().followed.emit(layer_id)

    def unload(self) -> None:
        self._later.stop()
        for signal, slot in ((shift_io.signals().moved_from, self._moved), (self.project.layersAdded, self._layers_added),
                             (self.project.layersWillBeRemoved, self._layers_removed)):
            try:
                signal.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        for layer_id in list(self.watched):
            self._unwatch(layer_id)

