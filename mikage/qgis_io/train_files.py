"""
Training data as files, for a trainer outside MIKAGE (outside_trainers.py): the images as shown in
tiles of the model's input (PNG) and each tile's objects as turned rectangles (YOLO's OBB rows, the
classes by number), in `images/train`, `images/val`, `labels/train` and `labels/val` of a folder.

The labels, the background and what is left blank are those of the tool's own training
(train_io.py); what differs is that the rectangles keep their direction, and that the tiles to check
on are chosen by place (core/ai/train/tiles.py).
"""
from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence

import numpy as np
from qgis.core import QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry, QgsPointXY, QgsRectangle
from qgis.PyQt.QtGui import QImage

from ..core.ai.api import PAD, held_back, in_tile, label_line, place_share, rectangle, text_share, tile_starts
from ..core.errors import Failed
from .ai_io import Grid
from .train_io import NEGATIVE_SHARE, WGS84, Label, in_pixels, leave_blank

#: An object whose long side is more than this share of the tile is left out, as in the tool's own training.
TOO_BIG = 0.9
#: The smallest side (pixels) an object is given: a thinner one is widened to it.
THINNEST = 2.0


@dataclass
class Turned:
    """An object in an image's pixels: its class' number and the corners (4 × 2) of its rectangle."""
    cls: int
    ring: np.ndarray


def _widened(ring: np.ndarray) -> np.ndarray:
    """The rectangle with sides of THINNEST at least (a point-like or line-like object)."""
    centre = ring.mean(axis=0)
    along, across = (ring[1] - ring[0]) / 2, (ring[2] - ring[1]) / 2
    a, b = float(np.hypot(*along)), float(np.hypot(*across))
    if a >= THINNEST / 2 and b >= THINNEST / 2:
        return ring
    if a <= 0 and b <= 0:
        u = np.array([1.0, 0.0])
    else:
        u = along / a if a >= b else np.array([across[1], -across[0]]) / b
    v = np.array([-u[1], u[0]])
    u, v = u * max(a, THINNEST / 2), v * max(b, THINNEST / 2)
    return np.array([centre - u - v, centre + u - v, centre + u + v, centre - u + v])


def turned_labels(labels: Sequence[Label], grid: Grid, crs: QgsCoordinateReferenceSystem, transform_context, classes: Sequence[str],
                  image_id: Optional[str]) -> list[Turned]:
    """The labels of an image as turned rectangles in its pixels (train_io.pixel_boxes gives the upright ones)."""
    index = {c: i for i, c in enumerate(classes)}
    out = []
    for label in labels:
        if (label.image_id is not None and image_id is not None and label.image_id != image_id) or label.cls not in index:
            continue
        points = [(p.x(), p.y()) for shape in in_pixels(label.geometry, label.crs, grid, crs, transform_context) for p in shape.vertices()]
        ring = rectangle(np.array(points, float)) if len(points) >= 3 else None
        if ring is None:
            continue
        low, high = ring.min(axis=0), ring.max(axis=0)
        if high[0] > 0 and high[1] > 0 and low[0] < grid.width and low[1] < grid.height:
            out.append(Turned(index[label.cls], _widened(ring)))
    return out


def turned_rows(boxes: Sequence[tuple], native: Grid, grid: Grid, classes: Sequence[str]) -> list[Turned]:
    """A dataset's annotations (class, PixelBox) as rectangles in the pixels of `grid`, turned where they were annotated so."""
    index = {c: i for i, c in enumerate(classes)}
    out = []
    for cls, box in boxes:
        if cls not in index:
            continue
        flat = box.in_pixels(native.width, native.height).ring()
        ring = np.array([grid.to_pixel(*native.to_map(flat[i], flat[i + 1])) for i in range(0, 8, 2)], float)
        ring = rectangle(ring) if box.corners else ring
        if ring is not None:
            out.append(Turned(index[cls], _widened(ring)))
    return out


@dataclass
class Written:
    """What one image gave."""
    objects: list[Turned] = field(default_factory=list)
    tiles: int = 0
    negatives: int = 0
    hard: int = 0
    too_big: int = 0


class TileFolder:
    """The folder being filled, image by image; `divide` then parts the tiles into those to train on and to check on."""

    def __init__(self, folder: str, tile: int, transform_context, rng: np.random.Generator):
        self.folder, self.tile, self._context, self._rng = folder, tile, transform_context, rng
        #: (image, x0, y0, its place in 0…1) of each tile, in the order of the files' numbers.
        self.tiles: list[tuple[str, int, int, float]] = []
        for kind in ("images", "labels"):
            for part in ("train", "val"):
                os.makedirs(os.path.join(folder, kind, part), exist_ok=True)

    def _share_of(self, image: str, grid: Grid, crs: QgsCoordinateReferenceSystem) -> Callable[[int, int], float]:
        to = QgsCoordinateTransform(crs, WGS84, self._context) if crs.isValid() else None

        def share(x0: int, y0: int) -> float:
            if to is not None:
                try:
                    p = to.transform(QgsPointXY(*grid.to_map(x0 + self.tile / 2, y0 + self.tile / 2)))
                    return place_share(p.x(), p.y())
                except Exception:  # noqa: BLE001 (outside the CRS's area)
                    pass
            return text_share(f"{image}:{x0 // (2 * self.tile)}:{y0 // (2 * self.tile)}")
        return share

    def add(self, read: Callable[[QgsRectangle, int, int], np.ndarray], grid: Grid, crs: QgsCoordinateReferenceSystem, name: str,
            objects: Sequence[Turned], areas: Sequence[QgsGeometry], hard: Sequence[QgsGeometry] = (), blank: Sequence[np.ndarray] = (),
            cancelled: Callable[[], bool] = lambda: False) -> Written:
        """The tiles of one image: around its objects, some of its background (`areas`), and one around each wrong AI result (`hard`)."""
        out = Written()
        share = self._share_of(name, grid, crs)
        big = [max(np.hypot(*(o.ring[1] - o.ring[0])), np.hypot(*(o.ring[2] - o.ring[1]))) > self.tile * TOO_BIG for o in objects]
        out.too_big = sum(big)
        out.objects = [o for o, b in zip(objects, big) if not b]
        # (an object too big to learn is no background either)
        blank = [*blank, *(o.ring for o, b in zip(objects, big) if b)]

        def write(x0: int, y0: int, least: float = 0.0) -> bool:
            pixels = read(grid.extent_of(x0, y0, self.tile, self.tile), self.tile, self.tile)
            valid = (pixels[..., -1] > 0).mean()
            if valid <= least:
                return False
            rows, slivers = [], []
            for o in out.objects:
                here, sliver = in_tile(o.ring, x0, y0, self.tile)
                if here is not None:
                    rows.append(label_line(o.cls, here, self.tile))
                elif sliver:
                    slivers.append(o.ring)
            self._save(leave_blank(pixels, [*blank, *slivers], x0, y0), rows)
            self.tiles.append((name, x0, y0, share(x0, y0)))
            out.tiles += 1
            return True

        for x0, y0 in tile_starts([o.ring for o in out.objects], self.tile, grid.width, grid.height):
            if cancelled():
                return out
            write(x0, y0)
        wanted = max(2, math.ceil(out.tiles * NEGATIVE_SHARE)) if areas else 0
        tries = 0
        while out.negatives < wanted and tries < wanted * 20 and not cancelled():
            tries += 1
            area = areas[int(self._rng.integers(len(areas)))]
            box = area.boundingBox()
            x, y = self._rng.uniform(box.xMinimum(), box.xMaximum()), self._rng.uniform(box.yMinimum(), box.yMaximum())
            if area.contains(QgsPointXY(x, y)) and write(*self._around(x, y, grid), 0.5):
                out.negatives += 1
        for area in hard:
            if cancelled():
                return out
            c = area.boundingBox().center()
            out.hard += write(*self._around(c.x(), c.y(), grid))
        return out

    def _around(self, x: float, y: float, grid: Grid) -> tuple[int, int]:
        return (int(min(max(x - self.tile / 2, 0), max(grid.width - self.tile, 0))),
                int(min(max(y - self.tile / 2, 0), max(grid.height - self.tile, 0))))

    def _path(self, kind: str, part: str, number: int, extension: str) -> str:
        return os.path.join(self.folder, kind, part, f"{number:06d}{extension}")

    def _save(self, pixels: np.ndarray, rows: list[str]) -> None:
        # Where there is no data: the grey 「物体検出（AI）」 fills it with.
        rgb = np.where(pixels[..., 3:] > 0, pixels[..., :3], PAD).astype(np.uint8)
        image = QImage(np.ascontiguousarray(rgb).tobytes(), self.tile, self.tile, self.tile * 3, QImage.Format.Format_RGB888)
        number = len(self.tiles)
        # (quality 80: PNG keeps every pixel whatever it is, and packs them faster)
        if not image.save(self._path("images", "train", number, ".png"), "PNG", 80):
            raise Failed("学習用の画像の書き込みに失敗（作業フォルダの空き容量を確認）", code="E606", detail=self.folder)
        with open(self._path("labels", "train", number, ".txt"), "w", encoding="ascii") as f:
            f.write("\n".join(rows))

    def divide(self, share: float) -> tuple[int, int]:
        """Moves the tiles to check on to `val`, and takes away those in neither; how many there are of each."""
        train, check = held_back(self.tiles, self.tile, share)
        kept = set(train)
        moved = set(check)
        for i in range(len(self.tiles)):
            for kind, extension in (("images", ".png"), ("labels", ".txt")):
                path = self._path(kind, "train", i, extension)
                if i in moved:
                    os.replace(path, self._path(kind, "val", i, extension))
                elif i not in kept:
                    os.remove(path)
        return len(train), len(check)
