"""
対象物の流れ (A8 of the design, tsudo 2026-12-20 「ほな全部作って」): a thing's records in time order on a
dashboard's panel, each as a small picture cut from its image around the record (the frame's colour says
在・消失・不在・不可; the page draws them and decides those, as 観測記録's 流れ does). Until now the 流れ of
the 観測記録 dock showed a thing's records as a band, a table and a track: what it looked like in each image
was seen only by opening the images one by one.

The page names a record's image by the catalog's image id (as the record writes it: IMAGE_ID) and its place;
it never sends a path. MIKAGE finds the image's files as 画像カタログ's 「開く」 does (else an image open in QGIS
of that id or name), reads the box around the record with GDAL (a file placed by a geotransform, GCPs or RPC
alike, through its overviews) and corrects it as 画像補正 would for that image (the settings file's
`imageRules` for its name; else 2 to 98 %). The stretch's statistics are the whole image's (as the image opened
in MIKAGE: a chip of empty sea stays dark, so 消失 reads as nothing there), or with `stretch=chip` the chip's own
(as DRA zoomed in on the record: faint things show, empty ground turns to grain).

* GET `chip?image&lon&lat&span&size` (+ `name` the image's name, `file` the record's file of the image and
  `px`・`py` its pixel there, IMAGE_FILE・PIXEL_X・PIXEL_Y; `stretch` image (default) or chip): a PNG of size × size px covering span × span m
  of the ground, north up, the record at its centre. With the record's own pixel of its file, the centre is
  that pixel (a record put on a moved image (位置ずらし) sits where the person saw it); else its place.
  Transparent outside the image.

Read only: nothing is written, the reads live in memory, the page keeps the pictures in memory only.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from collections import OrderedDict
from typing import Any, Optional

from .common import OVER, Ask, FoundImage, Picture, ViewError, number, text
from .raster import Facts, coarse, facts, file_label, gdal_module, gdal_path, mercator, png_bytes, read_box

LABEL = "対象物の流れ"
#: Not cut from an image over the 表示の上限 (_image).
CAPPED = True

#: The side of a chip the page may ask (px), and the ground it may cover (m).
SIZES = (32, 512)
SPANS = (10.0, 20000.0)
#: How many images (looked up by id) and files (their facts) are kept, and for how long an image found (or not) is trusted (s).
IMAGES = 128
FILES = 32
IMAGE_S = 300
#: The stretch of an image whose rule has no 画像補正 (as 画像補正's renderer: 2 to 98 %).
CHIP_STRETCH = {"op": "autoStretch", "lowPercent": 2, "highPercent": 2}
#: Whose statistics the stretch takes: the whole image's (as it opens in MIKAGE) or the chip's (DRA on the record).
STRETCHES = ("image", "chip")
#: How many whole-image stretches are kept (one per file, bands and correction).
LOOKS = 64

_lock = threading.Lock()


class _Kept:
    def __init__(self):
        #: image id (and name) → (when, FoundImage or the reason it was not found).
        self.images: OrderedDict = OrderedDict()
        #: path → Facts.
        self.files: OrderedDict = OrderedDict()
        #: (path, bands, no data, correction) → the whole image's look (black, white, ops, mode).
        self.looks: OrderedDict = OrderedDict()


def _kept(ask: Ask) -> _Kept:
    with _lock:
        k = ask.kept.get("obs_flow")
        if k is None:
            k = ask.kept["obs_flow"] = _Kept()
        return k


def _put(store: OrderedDict, key: Any, value: Any, most: int) -> None:
    with _lock:
        store[key] = value
        store.move_to_end(key)
        while len(store) > most:
            store.popitem(last=False)


def _get(store: OrderedDict, key: Any) -> Any:
    with _lock:
        value = store.get(key)
        if value is not None:
            store.move_to_end(key)
        return value


def state(ask: Ask) -> dict[str, Any]:
    """Whether chips can be cut here (GDAL): without, the page shows the flow's frames without pictures, and why."""
    try:
        version, why = gdal_module().__version__, ""
    except ViewError as error:
        version, why = "", str(error)
    return {"gdal": version, "chips": not why, "chipsWhy": why, "sizes": list(SIZES), "spans": list(SPANS)}


# ---- the image ------------------------------------------------------------------------------------------

def _stem(name: str) -> str:
    return os.path.splitext(file_label(name or ""))[0].lower()


def _from_qgis(ask: Ask, image_id: str, name: str) -> Optional[FoundImage]:
    """An image open in QGIS of this id (its layer's catalog id) or name (the layer's or its file's), None when none is (or no QGIS)."""
    try:
        layers = ask.qgis("image_layers") or []
    except ViewError:
        return None
    wanted = {s for s in (_stem(image_id), _stem(name)) if s}
    for x in layers:
        if not isinstance(x, dict) or not x.get("path"):
            continue
        if (image_id and str(x.get("image") or "") == image_id) or {_stem(str(x.get("name") or "")), _stem(str(x.get("path")))} & wanted:
            path = str(x["path"])
            return FoundImage(image_id or str(x.get("image") or ""), [(path, file_label(path))], x.get("time") if isinstance(x.get("time"), (int, float)) else None, "QGIS",
                              str(x.get("level") or ""))
    return None


def _image(ask: Ask, image_id: str, name: str) -> FoundImage:
    """The record's image: the catalogs' (as 「開く」 finds its files), else one open in QGIS; kept a while (found or not)."""
    store = _kept(ask).images
    key = (image_id, name)
    had = _get(store, key)
    if had is not None and time.monotonic() - had[0] < IMAGE_S:
        return _within(ask, had[1])
    try:
        if not image_id:
            raise ViewError("画像 ID なし")
        # (Kept for every dashboard: the 表示の上限 is looked at below.)
        found: Any = ask.env.image(image_id)
    except ViewError as error:
        found = _from_qgis(ask, image_id, name) or str(error)
    _put(store, key, (time.monotonic(), found), IMAGES)
    return _within(ask, found)


def _within(ask: Ask, found: Any) -> FoundImage:
    if isinstance(found, str):
        raise ViewError(found)
    if not ask.shows_image(found.level):
        raise ViewError(OVER)
    return found


def _facts(ask: Ask, path: str, mode: Optional[str]) -> Facts:
    store = _kept(ask).files
    key = (path, mode)
    f = _get(store, key)
    if f is None:
        f = facts(path, mode)
        _put(store, key, f, FILES)
    return f


def _same_file(label: str, wanted: str) -> bool:
    """A file of the image is the record's (IMAGE_FILE: a catalog folder's file below it, else the file's name)."""
    a, b = label.replace("\\", "/").strip("/").lower(), wanted.replace("\\", "/").strip("/").lower()
    return bool(b) and (a == b or a.endswith("/" + b) or b.endswith("/" + a) or os.path.basename(a) == os.path.basename(b))


def _inside(f: Facts, lon: float, lat: float) -> bool:
    return f.box is not None and f.box[0] <= lon <= f.box[2] and f.box[1] <= lat <= f.box[3]


def _rule_for(config: Any, name: str):
    from ..enhance.api import image_rule_for

    try:
        return image_rule_for(config.image_rules, name)
    except Exception:  # noqa: BLE001 (no rule then)
        return None


def _complex_mode(config: Any, rule) -> Optional[str]:
    mode = config.complex_images
    if rule is not None and rule.complex_images is not None:
        mode = rule.complex_images or None
    return mode


def _pick_file(ask: Ask, found: FoundImage, wanted: str, lon: float, lat: float) -> tuple[Facts, str, Any, bool]:
    """
    The file of the image the chip is cut from: the record's (`wanted`), else the one its place falls in, else the
    first. Its facts, its name, its image rule and whether it is the record's own file (its pixel then counts).
    """
    config = ask.config()
    files = found.files
    if not files:
        raise ViewError(f"{found.id} のファイルが見つからない")
    order = list(files)
    own = next((x for x in files if wanted and _same_file(x[1] or file_label(x[0]), wanted)), None)
    if own is not None:
        order = [own] + [x for x in files if x is not own]
    elif len(files) == 1 and not wanted:
        own = files[0]
    first: Optional[tuple] = None
    for i, (path, label) in enumerate(order):
        name = label or file_label(path)
        rule = _rule_for(config, name)
        try:
            f = _facts(ask, gdal_path(path), _complex_mode(config, rule))
        except ViewError:
            if i == 0 and len(order) == 1:
                raise
            continue
        if f.box is None:
            continue
        here = (f, name, rule, (path, label) == own)
        if first is None:
            first = here
        if (path, label) == own or _inside(f, lon, lat) or len(order) == 1:
            return here
    if first is None:
        raise ViewError(f"{found.id} は地図上の位置が不明（座標・GCP・RPC なし）")
    return first


def _place_of_pixel(f: Facts, x: float, y: float) -> Optional[tuple[float, float]]:
    """Where a pixel of the file is (WGS 84), by its own placing (geotransform, GCPs or RPC); None when it cannot say."""
    gdal = gdal_module()
    try:
        ds = gdal.Open(f.path, gdal.GA_ReadOnly)
        t = gdal.Transformer(ds, None, ["DST_SRS=EPSG:4326"]) if ds is not None else None
    except RuntimeError:
        return None
    if t is None:
        return None
    ok, p = t.TransformPoint(0, x, y)
    return (p[0], p[1]) if ok and math.isfinite(p[0]) and math.isfinite(p[1]) and abs(p[1]) <= 90 else None


# ---- the chip -----------------------------------------------------------------------------------------------

def _bands(f: Facts, rule) -> list[int]:
    """The bands shown (0-based): the image rule's, else the first three (one for a single band)."""
    from ..enhance.api import resolve_bands

    count = len(f.bands)
    default = [0, 1, 2] if count >= 3 else [0]
    if rule is not None and rule.bands:
        try:
            return [b - 1 for b in resolve_bands(rule.bands, count, [b.label.split(" ", 1)[1] if " " in b.label else "" for b in f.bands])]
        except ValueError:
            return default
    return default


def look_of(f: Facts, shown: list[int], read: Optional[tuple], rule) -> tuple:
    """
    How the shown bands are drawn, from `read` (bands and valid pixels: the chip, or the whole image read
    coarse): (black, white, ops, mode), as 画像補正's renderer: 8-bit bands as they are and its DRA from their
    histogram; others stretched (the rule's DRA, else 2 to 98 %). The rule's correction, else that stretch.
    """
    from ..enhance.api import (
        Pipeline, compute_raster_stretch, count_pixels, resolve_ops, sample_raster_histogram, stretch_to_rgba, without_border,
    )

    n = len(shown)
    seen = without_border(*read) if read else None
    mode = "gray" if n == 1 else "rgb"
    ops = list(rule.pipeline.ops) if rule is not None and rule.pipeline is not None else [dict(CHIP_STRETCH)]
    dra = Pipeline(ops).get("autoStretch")
    if all(f.types[b] == "Byte" for b in shown):
        black, white = [0.0] * n, [255.0] * n
        if dra:
            ops = resolve_ops(ops, count_pixels(stretch_to_rgba(read[0], seen, black, white), mode) if read else None)
    else:
        stats = sample_raster_histogram(read[0], seen) if read else None
        stretch = compute_raster_stretch(stats, dra or CHIP_STRETCH) if stats else None
        black, white = (stretch["black"], stretch["white"]) if stretch else ([0.0] * n, [1.0] * n)
        ops = [op for op in ops if op["op"] != "autoStretch"]
    return [float(v) for v in black], [float(v) for v in white], ops, mode


def drawn(arrays: list, valid: Any, look: tuple) -> Any:
    """The chip's RGBA drawn with a look (look_of)."""
    from ..enhance.api import process, stretch_to_rgba

    black, white, ops, mode = look
    rgba = stretch_to_rgba(arrays, valid, black, white)
    return process(rgba, ops, mode=mode) if ops else rgba


def corrected(f: Facts, shown: list[int], arrays: list, valid: Any, rule) -> Any:
    """The chip's pixels corrected with the chip's own statistics (stretch=chip). RGBA."""
    return drawn(arrays, valid, look_of(f, shown, (arrays, valid), rule))


def _whole_look(ask: Ask, f: Facts, shown: list[int], no_data: list[float], rule) -> Optional[tuple]:
    """The look from the whole image's statistics (read coarse once per file, bands and correction); None if unread."""
    ops = list(rule.pipeline.ops) if rule is not None and rule.pipeline is not None else None
    key = json.dumps([f.path, shown, no_data, ops], sort_keys=True, default=str)
    store = _kept(ask).looks
    look = _get(store, key)
    if look is None:
        read = coarse(f, shown, None, no_data)
        if read is None:
            return None
        look = look_of(f, shown, read, rule)
        _put(store, key, look, LOOKS)
    return look


def _clamped(value: Any, lo: float, hi: float, name: str) -> float:
    v = number(value)
    if v is None or not math.isfinite(v):
        raise ViewError(f"{name}が不正")
    return min(hi, max(lo, v))


def chip(ask: Ask, _body: Any) -> Picture:
    """A record's chip: the box of `span` m around it in its image, north up, `size` px a side, corrected as 画像補正."""
    lon, lat = number(ask.arg("lon", 40)), number(ask.arg("lat", 40))
    if lon is None or lat is None or not (math.isfinite(lon) and math.isfinite(lat)) or abs(lat) > 85:
        raise ViewError("記録の場所（経度・緯度）なし")
    size = int(_clamped(ask.arg("size", 10) or 128, *SIZES, "大きさ"))
    span = _clamped(ask.arg("span", 20) or 200, *SPANS, "広さ")
    stretch = text(ask.arg("stretch", 10)) or STRETCHES[0]
    if stretch not in STRETCHES:
        raise ViewError("明るさの合わせ方が不正（image か chip）")
    found = _image(ask, text(ask.arg("image", 500)), text(ask.arg("name", 500)))
    f, _name, rule, own = _pick_file(ask, found, text(ask.arg("file", 1000)), lon, lat)
    px, py = number(ask.arg("px", 40)), number(ask.arg("py", 40))
    if own and px is not None and py is not None and math.isfinite(px) and math.isfinite(py):
        lon, lat = _place_of_pixel(f, px, py) or (lon, lat)
    half = span / 2 / max(0.01, math.cos(math.radians(lat)))
    x, y = mercator(lon, lat)
    values = rule.no_data.get("values") if rule is not None and isinstance(rule.no_data, dict) else None
    no_data = [float(v) for v in values or [] if isinstance(v, (int, float)) and not isinstance(v, bool)]
    shown = _bands(f, rule)
    arrays, valid = read_box(f, shown, (x - half, y - half, x + half, y + half), size, size, no_data)
    if not valid.any():
        raise ViewError("記録の場所が画像の外")
    look = _whole_look(ask, f, shown, no_data, rule) if stretch == "image" else None
    return Picture(png_bytes(drawn(arrays, valid, look) if look is not None else corrected(f, shown, arrays, valid, rule)))


ROUTES = {
    ("GET", "/chip"): chip,
}

__all__ = ["LABEL", "ROUTES", "chip", "corrected", "drawn", "look_of", "state"]
