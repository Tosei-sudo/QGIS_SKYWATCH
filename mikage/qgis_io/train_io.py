"""
Training data from QGIS: the labelled objects (observation records of an
image, or the features of a vector layer) as boxes in an image's pixels,
and the windows of the image read around them (as shown, RGBA, or the
values of chosen bands) for core.ai.train.

Labels are gathered on the main thread (`Label` holds plain values and a
geometry copy); the windows are read in the algorithm's thread from a copy
of the image layer.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Callable, Optional, Sequence

import numpy as np
from qgis.core import (
    QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsGeometry, QgsPointXY, QgsRectangle, QgsWkbTypes,
)

from ..core.ai.api import is_rejection
from ..core.ai.api import class_of, footprint, kind_path, object_size
from ..core.ai.api import Window
from ..core.obs.api import CONTINUED_AT_CHECK, Taxon, carried_places, path_of, quantity_of, reviews, unlooked
from .ai_io import Grid

WGS84 = QgsCoordinateReferenceSystem("EPSG:4326")
#: Bytes of windows held at once at most (they are read before training): more are thinned out.
MAX_BYTES = 1_500_000_000
#: Negative windows (from the background: images looked over, datasets) per positive one, at most.
NEGATIVE_SHARE = 0.3


@dataclass
class Label:
    """One labelled object: its class and outline (in `crs`), and the image it belongs to (None: any it lies on)."""
    cls: str
    geometry: QgsGeometry
    crs: QgsCoordinateReferenceSystem
    image_id: Optional[str] = None
    #: Where the size came from (記録・諸元・既定・形状).
    size_from: str = "形状"
    #: A record's place in its image's file (file, pixel x, pixel y) and the place (WGS 84) its outline is around:
    #: the outline is moved to that pixel of the image as it lies when trained (placed_by_pixels).
    pixel: Optional[tuple] = None
    centre: Optional[tuple] = None
    #: A record whose place was carried from another image (継続, core/obs/flows.carried_places): on an image lined
    #: up when trained (moved or corrected), its place there, not its pixel (placed_by_pixels).
    carried: bool = False


@dataclass
class Area:
    """
    Background: a place where every object of the classes trained is
    labelled (an image looked over as a whole, less its 不可範囲), or a wrong
    AI result recorded in the review (`hard`, 誤検出, core/ai/review), always
    read as a window of background.
    """
    #: Its outline; None for the whole image (`image_id`) less `hidden`.
    geometry: Optional[QgsGeometry]
    crs: QgsCoordinateReferenceSystem
    image_id: Optional[str] = None
    hard: bool = False
    #: The image's 不可範囲 (in `crs`), left out of the whole image: what is under a cloud is no background.
    hidden: list[QgsGeometry] = field(default_factory=list)


@dataclass
class Gathered:
    labels: list[Label] = field(default_factory=list)
    areas: list[Area] = field(default_factory=list)
    #: Things that are neither labels nor background: the AI's word alone (records continued in 「点検して完了」, not
    #: looked at by a person since). Blank (no data) in the windows read.
    unsure: list[Label] = field(default_factory=list)
    #: Objects left out, by reason.
    skipped: dict[str, int] = field(default_factory=dict)

    def skip(self, why: str) -> None:
        self.skipped[why] = self.skipped.get(why, 0) + 1


def labels_from_book(records, areas, taxonomy: Sequence[Taxon], depth: int = 0, within_kinds: Sequence[str] = (),
                     default_size: float = 20.0, known: Sequence = ()) -> Gathered:
    """
    The observation records (not 消失 or 不可, not deleted) as labels: each
    box from the record's length and heading, else the class' 全長・全幅, else
    `default_size` metres; and the background: each image looked over as a
    whole for the classes trained (its 大分類 recorded there, none of those
    records 作業中 or 差し戻し: reviews.looked_over), less its 不可範囲 (what is
    under a cloud is neither a label nor background), and the wrong AI
    results (誤検出) of `areas`. A record of several things (数量 2 or more:
    車両 ×30, 2026-11-24) is no label (one box cannot be 30 cars), and its
    image is no background (the 29 others are there unrecorded). One the AI
    alone says (点検で自動継続, core/obs/ai_origin.unlooked; tsudo 2026-12-24)
    is not learned from, lest a model learn its own mistakes: neither a label
    nor background (`unsure`). `known`:
    other records read (those of other images), to tell the records whose
    place was carried from another image (Label.carried).
    """
    out = Gathered()
    records = list(records)
    carried = carried_places(list({o.id: o for o in [*known, *records]}.values()))
    #: Where the records of several things of a class trained are, by image.
    groups: dict[str, list[QgsPointXY]] = {}
    for o in records:
        if o.deleted_at is not None:
            continue
        if getattr(o, "unseen", ""):
            out.skip("不可の記録")
            continue
        if not o.present:
            out.skip("消失の記録")
            continue
        # As read in the image (判読の種別, 2026-12-05): what its sensor showed, not what was known of it later (同定).
        read = o.read_kind or o.kind
        cls = class_of(read, taxonomy, depth, within_kinds)
        if not cls:
            out.skip("種別なし" if not read else "対象外の種別")
            continue
        if quantity_of(o) >= 2:
            out.skip("数量 2 以上の記録（まとめて記録）")
            groups.setdefault(o.image_id, []).append(QgsPointXY(o.lon, o.lat))
            continue
        size = object_size(kind_path(read, taxonomy), taxonomy, o.length, o.heading, default_size, o.width)
        ring = [QgsPointXY(x, y) for x, y in footprint(o.lon, o.lat, size)]
        pixel = (o.image_file or "", o.pixel_x, o.pixel_y) if o.pixel_x is not None and o.pixel_y is not None else None
        label = Label(cls, QgsGeometry.fromPolygonXY([ring + ring[:1]]), WGS84, o.image_id or None, size.source,
                      pixel, (o.lon, o.lat), o.id in carried)
        if unlooked(o.ai):
            out.skip(UNLOOKED)
            out.unsure.append(label)
            continue
        out.labels.append(label)
    roots = {(path_of(c) or [""])[0] for c in {l.cls for l in out.labels}}
    hidden: dict[str, list] = {}
    for a in areas:
        if a.deleted_at is None and len(a.ring) >= 3 and getattr(a, "unseen", ""):
            hidden.setdefault(a.image_id, []).append(QgsGeometry.fromPolygonXY([[QgsPointXY(x, y) for x, y in a.ring]]))
    for image_id, done in reviews.looked_over(records).items():
        if not roots <= done:
            out.skip("背景にしない画像（学習する大分類が作業中・差し戻し、または記録なし）")
        elif groups.get(image_id):
            out.skip("背景にしない画像（数量 2 以上の記録がある）")
        else:
            out.areas.append(Area(None, WGS84, image_id, hidden=hidden.get(image_id, [])))
    for a in areas:
        if a.deleted_at is not None or len(a.ring) < 3 or not is_rejection(a):
            continue
        shape = QgsGeometry.fromPolygonXY([[QgsPointXY(x, y) for x, y in a.ring]])
        for cloud in hidden.get(a.image_id, []):
            shape = shape.difference(cloud)
        if shape.isEmpty():
            out.skip("不可範囲の中の誤検出")
            continue
        out.areas.append(Area(shape, WGS84, a.image_id or None, hard=True))
    return out


#: Fields that may say how many things a feature stands for (観測記録's 数量, as its layer and the Esri table write it).
QUANTITY_FIELDS = ("quantity", "QUANTITY", "数量")
#: Fields that may say how the AI's record was made (観測記録's 継続の判定, as its layer and the Esri table write it).
CONTINUATION_FIELDS = ("ai_continuation", "AI_CONTINUATION", "継続の判定")
#: Why a record is neither learned from nor taken for background.
UNLOOKED = "点検で自動継続の記録（人による個別の確認なし）"
#: Fields that may say which image a feature belongs to (as AI layers and observation layers write it).
IMAGE_FIELDS = ("image_id", "IMAGE_ID")


def labels_from_features(features, fields, crs: QgsCoordinateReferenceSystem, transform_context, class_field: str,
                         taxonomy: Sequence[Taxon], depth: int = 0, within_kinds: Sequence[str] = (), default_size: float = 20.0,
                         class_map: Optional[dict] = None) -> Gathered:
    """
    Features (of a vector layer, in `crs`) as labels: polygons by their
    outline, points by a box of the class' 全長・全幅 (else `default_size`
    metres); the class from `class_field` (a kind, or a class' name; through
    `class_map` when given, as a dataset's). A feature with an image id
    (image_id field) labels that image only.
    """
    out = Gathered()
    index = fields.indexFromName(class_field) if class_field else -1
    if index < 0:
        raise ValueError(f"クラスのフィールド「{class_field}」なし")
    image_index = next((fields.indexFromName(n) for n in IMAGE_FIELDS if fields.indexFromName(n) >= 0), -1)
    many_index = next((fields.indexFromName(n) for n in QUANTITY_FIELDS if fields.indexFromName(n) >= 0), -1)
    how_index = next((fields.indexFromName(n) for n in CONTINUATION_FIELDS if fields.indexFromName(n) >= 0), -1)
    to_wgs = QgsCoordinateTransform(crs, WGS84, transform_context)
    for f in features:
        g = f.geometry()
        if g is None or g.isEmpty():
            out.skip("形状なし")
            continue
        value = f.attribute(index)
        if value is not None and class_map:
            value = class_map.get(str(value), value)
        cls = class_of(str(value) if value is not None else "", taxonomy, depth, within_kinds)
        if not cls:
            out.skip("クラスなし" if value in (None, "") else "対象外のクラス")
            continue
        many = f.attribute(many_index) if many_index >= 0 else None
        if isinstance(many, (int, float)) and not isinstance(many, bool) and many >= 2:
            # 観測記録 as a layer: a record of several things is no label (labels_from_book).
            out.skip("数量 2 以上の記録（まとめて記録）")
            continue
        image = f.attribute(image_index) if image_index >= 0 else None
        image = str(image) if image not in (None, "") and not (hasattr(image, "isNull") and image.isNull()) else None
        if g.type() == QgsWkbTypes.GeometryType.PointGeometry:
            p = to_wgs.transform(g.centroid().asPoint())
            size = object_size(kind_path(str(value), taxonomy), taxonomy, None, None, default_size)
            ring = [QgsPointXY(x, y) for x, y in footprint(p.x(), p.y(), size)]
            label = Label(cls, QgsGeometry.fromPolygonXY([ring + ring[:1]]), WGS84, image, size.source)
        else:
            label = Label(cls, QgsGeometry(g), crs, image)
        if how_index >= 0 and f.attribute(how_index) == CONTINUED_AT_CHECK:
            out.skip(UNLOOKED)
            out.unsure.append(label)
        else:
            out.labels.append(label)
    return out


def placed_by_pixels(labels: Sequence[Label], image_id: Optional[str], placement, lined_up: bool = False) -> tuple[list[Label], int]:
    """
    The labels of an image with those of records that know their pixel in
    its file (PIXEL_X・PIXEL_Y・IMAGE_FILE) moved there, as the image lies now
    (pixel_place.Placement): a record made on the image moved by 位置ずらし is
    where the thing is in the file, whatever the image's move when trained
    (tsudo 2026-11-19). `lined_up`: the image is moved or corrected now; a
    record whose place was carried from another image (継続) is where that
    place lies on it then, as the image is lined up (tsudo 2026-12-04). The
    others as they are; how many were moved.
    """
    if placement is None or image_id is None:
        return list(labels), 0
    out, moved = [], 0
    for label in labels:
        if (label.pixel is None or label.centre is None or label.image_id != image_id
                or (label.pixel[0] and label.pixel[0] != placement.file) or (label.carried and lined_up)):
            out.append(label)
            continue
        there = placement.place(label.pixel[1], label.pixel[2])
        if there is None:
            out.append(label)
            continue
        g = QgsGeometry(label.geometry)
        g.translate(there[0] - label.centre[0], there[1] - label.centre[1])
        out.append(replace(label, geometry=g, centre=there))
        moved += 1
    return out, moved


def pixel_boxes(labels: Sequence[Label], grid: Grid, crs: QgsCoordinateReferenceSystem, transform_context, classes: Sequence[str],
                image_id: Optional[str]) -> np.ndarray:
    """The labels of an image as rows of centre x, centre y, width, height (the grid's pixels), class index."""
    rows = []
    index = {c: i for i, c in enumerate(classes)}
    extent = QgsRectangle(grid.x0, grid.y0 - grid.height * grid.size_y, grid.x0 + grid.width * grid.size_x, grid.y0)
    for label in labels:
        if label.image_id is not None and image_id is not None and label.image_id != image_id:
            continue
        if label.cls not in index:
            continue
        g = QgsGeometry(label.geometry)
        if label.crs != crs:
            try:
                g.transform(QgsCoordinateTransform(label.crs, crs, transform_context))
            except Exception:  # noqa: BLE001 (outside the image CRS's area)
                continue
        box = g.boundingBox()
        if not box.intersects(extent):
            continue
        x1, y1 = grid.to_pixel(box.xMinimum(), box.yMaximum())
        x2, y2 = grid.to_pixel(box.xMaximum(), box.yMinimum())
        w, h = max(x2 - x1, 1.0), max(y2 - y1, 1.0)
        rows.append(((x1 + x2) / 2, (y1 + y2) / 2, w, h, index[label.cls]))
    return np.array(rows, np.float32).reshape(-1, 5)


def area_geometries(areas: Sequence[Area], grid: Grid, crs: QgsCoordinateReferenceSystem, transform_context,
                    image_id: Optional[str], hard: Optional[bool] = None) -> list[QgsGeometry]:
    """The background of an image in its pixels (x right, y down); only the wrong AI results' (or only the others') when `hard` is given."""
    out = []
    for a in areas:
        if a.image_id is not None and image_id is not None and a.image_id != image_id:
            continue
        if hard is not None and a.hard != hard:
            continue
        if a.geometry is None:
            # The whole image less its 不可範囲.
            if a.image_id is None or a.image_id != image_id:
                continue
            shape = QgsGeometry.fromRect(QgsRectangle(0, 0, grid.width, grid.height))
            for cloud in a.hidden:
                for part in _in_pixels(cloud, a.crs, grid, crs, transform_context):
                    shape = shape.difference(part)
            out += _in_pixels(shape, None, grid, None, transform_context) if not shape.isEmpty() else []
            continue
        out += _in_pixels(a.geometry, a.crs, grid, crs, transform_context)
    return out


def _in_pixels(geometry: QgsGeometry, source: Optional[QgsCoordinateReferenceSystem], grid: Grid,
               crs: Optional[QgsCoordinateReferenceSystem], transform_context) -> list[QgsGeometry]:
    """
    A shape's polygons in an image's pixels, each with its holes (`source`
    None: in its pixels already); none when it cannot be moved to the image.
    """
    g = QgsGeometry(geometry)
    if source is not None:
        try:
            if source != crs:
                g.transform(QgsCoordinateTransform(source, crs, transform_context))
        except Exception:  # noqa: BLE001
            return []
    out = []
    for polygon in (g.asMultiPolygon() if g.isMultipart() else [g.asPolygon()]):
        if not polygon:
            continue
        rings = [[p if source is None else QgsPointXY(*grid.to_pixel(p.x(), p.y())) for p in ring] for ring in polygon]
        out.append(QgsGeometry.fromPolygonXY([[QgsPointXY(p) for p in ring] for ring in rings]))
    return out


@dataclass
class ImageWindows:
    windows: list[Window] = field(default_factory=list)
    #: Objects too big for the model's input (the pixels should be larger).
    too_big: int = 0
    negatives: int = 0
    #: Windows around wrong AI results (誤検出 of the review).
    hard: int = 0


def window_starts(boxes: np.ndarray, tile: int, width: int, height: int) -> list[tuple[int, int]]:
    """
    The windows to read (top left corners, 1.5 tiles a side): one per tile
    of the image holding objects' centres, reaching a quarter tile around it.
    """
    cells = sorted({(int(cx // tile), int(cy // tile)) for cx, cy, *_ in boxes if 0 <= cx < width and 0 <= cy < height})
    return [(gx * tile - tile // 4, gy * tile - tile // 4) for gx, gy in cells]


#: How much larger than a thing (`Gathered.unsure`) the pixels left blank around it are (its shadow and wake, a place a little off).
BLANK_SCALE = 1.3


def unsure_shapes(labels: Sequence[Label], grid: Grid, crs: QgsCoordinateReferenceSystem, transform_context,
                  image_id: Optional[str]) -> list[np.ndarray]:
    """The outlines (convex) of things to leave blank in an image, in its pixels (n × 2), BLANK_SCALE as large as they are."""
    out = []
    for label in labels:
        if label.image_id is not None and image_id is not None and label.image_id != image_id:
            continue
        for shape in _in_pixels(label.geometry, label.crs, grid, crs, transform_context):
            ring = np.array([(p.x(), p.y()) for p in shape.convexHull().asPolygon()[0][:-1]], float)
            centre = ring.mean(axis=0)
            out.append(centre + (ring - centre) * BLANK_SCALE)
    return out


def leave_blank(pixels: np.ndarray, shapes: Sequence[np.ndarray], x0: int, y0: int) -> np.ndarray:
    """The pixels of a window (its top left corner `x0`, `y0`) without what is inside the convex `shapes`: no data there."""
    rows, columns = pixels.shape[:2]
    copied = False
    for ring in shapes:
        ring = ring - (x0, y0)
        (x1, y1), (x2, y2) = np.floor(ring.min(axis=0)).astype(int), np.ceil(ring.max(axis=0)).astype(int)
        x1, y1, x2, y2 = max(x1, 0), max(y1, 0), min(x2, columns), min(y2, rows)
        if x1 >= x2 or y1 >= y2:
            continue
        x, y = np.meshgrid(np.arange(x1, x2) + 0.5, np.arange(y1, y2) + 0.5)
        ends = np.roll(ring, -1, axis=0)
        sides = np.stack([(bx - ax) * (y - ay) - (by - ay) * (x - ax) for (ax, ay), (bx, by) in zip(ring, ends)])
        inside = (sides >= 0).all(axis=0) | (sides <= 0).all(axis=0)
        if not copied:
            pixels, copied = pixels.copy(), True
        pixels[y1:y2, x1:x2][inside] = 0
    return pixels


def windows_of(read: Callable[[QgsRectangle, int, int], np.ndarray], grid: Grid, boxes: np.ndarray, areas: Sequence[QgsGeometry], tile: int,
               rng: np.random.Generator, image: str = "", cancelled: Callable[[], bool] = lambda: False,
               hard: Sequence[QgsGeometry] = (), blank: Sequence[np.ndarray] = ()) -> ImageWindows:
    """
    The windows of one image: around its objects (each window with every
    object in it), and from its background (`areas`: the image looked over,
    less its 不可範囲), some windows anywhere inside (where whatever is not
    labelled is background); and one around each wrong AI result (`hard`,
    誤検出), what the model mistook. `blank` (unsure_shapes): what is left
    without data in all of them, neither an object nor background.
    """
    out = ImageWindows()
    big = (boxes[:, 2] > tile * 0.9) | (boxes[:, 3] > tile * 0.9)
    out.too_big = int(big.sum())
    boxes = boxes[~big]
    side = tile + tile // 2

    def window_at(x0: int, y0: int) -> Window:
        pixels = leave_blank(read(grid.extent_of(x0, y0, side, side), side, side), blank, x0, y0)
        inside = boxes[(boxes[:, 0] + boxes[:, 2] / 2 > x0) & (boxes[:, 0] - boxes[:, 2] / 2 < x0 + side)
                       & (boxes[:, 1] + boxes[:, 3] / 2 > y0) & (boxes[:, 1] - boxes[:, 3] / 2 < y0 + side)].copy()
        inside[:, 0] -= x0
        inside[:, 1] -= y0
        return Window(pixels, inside, image)

    for x0, y0 in window_starts(boxes, tile, grid.width, grid.height):
        if cancelled():
            return out
        w = window_at(x0, y0)
        if (w.pixels[..., -1] > 0).any():
            out.windows.append(w)
    wanted = max(2, math.ceil(len(out.windows) * NEGATIVE_SHARE)) if areas else 0
    tries = 0
    while out.negatives < wanted and tries < wanted * 20 and areas:
        tries += 1
        area = areas[int(rng.integers(len(areas)))]
        box = area.boundingBox()
        x, y = rng.uniform(box.xMinimum(), box.xMaximum()), rng.uniform(box.yMinimum(), box.yMaximum())
        if not area.contains(QgsPointXY(x, y)) or cancelled():
            continue
        w = window_at(int(x) - side // 2, int(y) - side // 2)
        if (w.pixels[..., -1] > 0).mean() > 0.5:
            out.windows.append(w)
            out.negatives += 1
    for area in hard:
        if cancelled():
            return out
        c = area.boundingBox().center()
        w = window_at(int(c.x()) - side // 2, int(c.y()) - side // 2)
        if (w.pixels[..., -1] > 0).any():
            out.windows.append(w)
            out.hard += 1
    return out


def thin(windows: list[Window], rng: np.random.Generator, limit: int = MAX_BYTES) -> tuple[list[Window], int]:
    """At most `limit` bytes of windows (a random part kept); gives how many were left out."""
    total = sum(w.pixels.nbytes for w in windows)
    if total <= limit or not windows:
        return windows, 0
    keep = max(1, int(len(windows) * limit / total))
    order = rng.permutation(len(windows))[:keep]
    return [windows[i] for i in sorted(order)], len(windows) - keep
