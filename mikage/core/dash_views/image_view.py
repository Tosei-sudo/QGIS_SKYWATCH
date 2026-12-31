"""
画像を見る (A13 of the design, tsudo 2026-12-20 「ほな全部作って」): an image itself on a dashboard's
panel, as MIKAGE shows it: its tiles of Web Mercator drawn from the file by GDAL with 画像補正's own
computation (core/enhance: the same picture as the 画像補正 dock gives for the same correction), two
images swiped on the page, the values of every band at a place (スペクトル), and the Sun's angles for
影から高さ.

The page names an image by the catalog's image id (a row chosen in another panel: MIKAGE finds its
files as 画像カタログ's 「開く」 does) or by a layer open in QGIS (`layers`); it never sends a path.

* POST `open` {image | layer, file?}: the image opened (a handle kept a while), what it is (bands, its
  footprint, when it was taken, the Sun its metadata says) and the correction to start with (the layer's
  画像補正, else the settings file's `imageRules` for its name).
* POST `look` {handle, bands, ops, noData?, view?}: a correction made ready (DRA's statistics of `view`
  (WGS 84) or of the whole image, the stretch of 16-bit and float images as the dock takes it): its key.
* GET `tile?look&z&x&y`: a PNG tile of 256 px (XYZ, Web Mercator); transparent outside the image.
* GET `value?handle&lon&lat` (or `box=w,s,e,n`): the file's values (not the corrected picture).
* GET `pixel?handle&lon&lat`: the file's own pixel there, for a record made on the page (dash_inputs/obs_new.py).
* GET `sun?handle&lon&lat`: the Sun when the image was taken (its metadata, else its time and the place).
* GET `layers`: the images open in QGIS.

Read only: nothing is written, the warps live in memory, the page keeps the tiles in memory only.
"""
from __future__ import annotations

import hashlib
import json
import math
import secrets
import threading
from collections import OrderedDict
from typing import Any, Optional

from .common import Ask, Picture, ViewError, number, text, whole
from .images import layer_placed, placed_file
from .raster import (
    EMPTY_TILE, TILE, box_of, coarse, file_label, gdal_module, overlaps, pixel_of, pixel_size, placed_facts, png_bytes, read_box, stats_in,
    tile_box, values_at,
)

LABEL = "画像を見る"
#: Not the images over the 表示の上限 (_open_layers, Ask.image).
CAPPED = True

#: How many images and corrections are kept (the oldest goes).
HANDLES = 24
LOOKS = 64
#: The whole image's stretch when DRA is off (as 画像補正's renderer: 2 to 98 %).
WHOLE_STRETCH = {"lowPercent": 2, "highPercent": 2}
#: The deepest tile asked.
MAX_ZOOM = 24

_lock = threading.Lock()


class _Kept:
    def __init__(self):
        self.handles: OrderedDict = OrderedDict()
        self.looks: OrderedDict = OrderedDict()


def _kept(ask: Ask) -> _Kept:
    with _lock:
        k = ask.kept.get("image_view")
        if k is None:
            k = ask.kept["image_view"] = _Kept()
        return k


def _put(store: OrderedDict, key: str, value: Any, most: int) -> None:
    with _lock:
        store[key] = value
        store.move_to_end(key)
        while len(store) > most:
            store.popitem(last=False)


def _get(store: OrderedDict, key: str) -> Any:
    with _lock:
        value = store.get(key)
        if value is not None:
            store.move_to_end(key)
        return value


def state(ask: Ask) -> dict[str, Any]:
    """The presets of 画像補正 (their steps: the page builds a correction from them), how complex images are shown."""
    from ..enhance.api import PRESET_NAMES, PRESETS

    gdal = gdal_module()
    config = ask.config()
    return {"presets": [{"id": k, "label": v, "ops": list(PRESETS[k].ops)} for k, v in PRESET_NAMES.items()],
            "complex": config.complex_images or "", "gdal": gdal.__version__}


# ---- the images ---------------------------------------------------------------------------------

def _open_layers(ask: Ask) -> list[dict]:
    """The images open in QGIS (its LOOK `image_layers`) within the 表示の上限."""
    return [x for x in ask.qgis("image_layers") or [] if isinstance(x, dict) and ask.shows_image(x.get("level"))]


def layers(ask: Ask, _body: Any) -> dict[str, Any]:
    """The images open in QGIS (none, with why, without QGIS)."""
    try:
        found = _open_layers(ask)
    except ViewError as error:
        return {"layers": [], "why": str(error)}
    return {"layers": [{"layer": x.get("layer"), "name": x.get("name"), "image": x.get("image") or "", "time": x.get("time")}
                       for x in found], "why": ""}


def _rule_for(config: Any, name: str):
    from ..enhance.api import image_rule_for

    try:
        return image_rule_for(config.image_rules, name)
    except Exception:  # noqa: BLE001 (no rule then)
        return None


def _first_look(f, enhance: str, rule) -> dict[str, Any]:
    """The correction to start with: the layer's 画像補正 (its settings JSON), else the image rule's, else none (the page's preset)."""
    from ..enhance.api import resolve_bands

    count = len(f.bands)
    default = [0, 1, 2] if count >= 3 else [0]
    if enhance:
        try:
            saved = json.loads(enhance)
            bands = [int(b) - 1 for b in saved.get("bands") or []]
            ops = (saved.get("pipeline") or {}).get("ops")
            if len(bands) in (1, 3) and all(0 <= b < count for b in bands) and isinstance(ops, list):
                return {"bands": bands, "ops": ops, "noData": [float(v) for v in saved.get("no_data") or []], "from": "layer"}
        except (ValueError, TypeError, AttributeError):
            pass
    if rule is not None:
        bands = default
        note = ""
        if rule.bands:
            try:
                bands = [b - 1 for b in resolve_bands(rule.bands, count, [b.label.split(" ", 1)[1] if " " in b.label else "" for b in f.bands])]
            except ValueError as error:
                note = f"画像ルール「{rule.label}」のバンドは使用不可（{error}）"
        values = (rule.no_data or {}).get("values") if isinstance(rule.no_data, dict) else None
        return {"bands": bands, "ops": list(rule.pipeline.ops) if rule.pipeline is not None else None,
                "noData": [float(v) for v in values or [] if isinstance(v, (int, float))], "from": "rule", "rule": rule.label, "note": note}
    return {"bands": default, "ops": None, "noData": [], "from": ""}


def _sun_of(f) -> Optional[dict[str, Any]]:
    from ..shadow import sun_from_metadata

    sun = sun_from_metadata(f.metadata)
    return {"elevation": sun.elevation, "azimuth": sun.azimuth, "origin": "metadata", "item": sun.item} if sun else None


def open_image(ask: Ask, body: Any) -> dict[str, Any]:
    """An image opened by its catalog id or its QGIS layer: what it is and the correction to start with."""
    body = body if isinstance(body, dict) else {}
    config = ask.config()
    image_id, layer_id = text(body.get("image"), 500), text(body.get("layer"), 200)
    index = whole(body.get("file")) or 0
    enhance = ""
    if layer_id:
        found = next((x for x in _open_layers(ask) if x.get("layer") == layer_id), None)
        if found is None:
            raise ViewError("そのレイヤーは QGIS で閉じられたため表示不可（再選択）")
        files, index = [(str(found.get("path") or ""), str(found.get("name") or ""))], 0
        image_id, time, catalog, enhance = str(found.get("image") or ""), found.get("time"), "", str(found.get("enhance") or "")
        placed = layer_placed(found)
        record, record_file = str(found.get("record") or "") or image_id, str(found.get("file") or "")
    elif image_id:
        found = ask.image(image_id)
        files = found.files
        index = max(0, min(len(files) - 1, index))
        image_id, time, catalog = found.id, found.acquired, found.catalog
        placed = placed_file(ask, found, index)
        record, record_file = image_id, files[index][1] or file_label(files[index][0])
    else:
        raise ViewError("画像なし（他のパネルで画像を選択するか、QGIS で開いている画像を選択）")
    name = files[index][1] or file_label(files[index][0])
    rule = _rule_for(config, name)
    mode = config.complex_images
    if rule is not None and rule.complex_images is not None:
        mode = rule.complex_images or None
    f = placed_facts(placed, mode)
    if f.box is None:
        raise ViewError(f"{name} は地図上の位置が不明（座標・GCP・RPC なし）")
    handle = secrets.token_urlsafe(12)
    _put(_kept(ask).handles, handle, {"facts": f, "name": name, "time": time, "file": record_file}, HANDLES)
    return {
        "handle": handle, "name": name, "image": image_id, "catalog": catalog, "files": [n for _p, n in files], "file": index,
        "bands": f.labels, "types": f.types, "eight": f.eight_bit, "complex": f.complex, "placed": f.placed, "size": [f.width, f.height],
        "footprint": f.footprint, "box": list(f.box), "resolution": f.resolution, "time": time if isinstance(time, (int, float)) else None,
        "sun": _sun_of(f), "look": _first_look(f, enhance, rule), "note": placed.note, "record": record,
    }


def _handle(ask: Ask, key: Any) -> dict[str, Any]:
    found = _get(_kept(ask).handles, text(key, 100))
    if found is None:
        raise ViewError("画像の再表示が必要（MIKAGE の保持時間を超過）")
    return found


# ---- the corrections and the tiles ----------------------------------------------------------------

def _numbers(value: Any, most: int = 16) -> list[float]:
    out = [number(v) for v in value[:most]] if isinstance(value, list) else []
    return [v for v in out if v is not None and math.isfinite(v)]


def _box_arg(value: Any) -> Optional[list[float]]:
    """A box of WGS 84 [west, south, east, north] (a list, or "w,s,e,n"), None when it is not one."""
    parts = value.split(",") if isinstance(value, str) else value if isinstance(value, list) else None
    if not parts or len(parts) != 4:
        return None
    try:
        w, s, e, n = (float(p) for p in parts)
    except (TypeError, ValueError):
        return None
    if not all(math.isfinite(v) for v in (w, s, e, n)) or not (w < e and s < n) or abs(s) > 90 or abs(n) > 90:
        return None
    return [w, s, e, n]


def make_look(ask: Ask, body: Any) -> dict[str, Any]:
    """A correction made ready for the tiles: DRA's statistics taken (of `view`, else the whole image) and resolved."""
    from ..enhance.api import (
        Pipeline, compute_raster_stretch, count_pixels, resolve_ops, sample_raster_histogram, stretch_to_rgba, without_border,
    )

    body = body if isinstance(body, dict) else {}
    h = _handle(ask, body.get("handle"))
    f = h["facts"]
    bands = [whole(b) for b in body.get("bands") or []] if isinstance(body.get("bands"), list) else []
    if len(bands) not in (1, 3) or any(b is None or not 0 <= b < len(f.bands) for b in bands):
        raise ViewError("バンドは 1 つ（白黒）か 3 つ（赤・緑・青）で、画像にあるもの")
    try:
        pipeline = Pipeline(body.get("ops") or [])
    except (ValueError, TypeError, KeyError) as error:
        raise ViewError(f"補正が読み込み不可（{error}）") from None
    no_data = _numbers(body.get("noData"))
    view = _box_arg(body.get("view"))
    n = len(bands)
    mode = "gray" if n == 1 else "rgb"
    dra = pipeline.get("autoStretch")
    ops = list(pipeline.ops)
    eight = all(f.types[b] == "Byte" for b in bands)
    if eight:
        black, white = [0.0] * n, [255.0] * n
        if dra:
            read = coarse(f, bands, view, no_data)
            hist = None
            if read is not None:
                rgba = stretch_to_rgba(read[0], without_border(*read), black, white)
                hist = count_pixels(rgba, mode)
            ops = resolve_ops(ops, hist)
    else:
        read = coarse(f, bands, view if dra else None, no_data)
        stats = sample_raster_histogram(read[0], without_border(*read)) if read is not None else None
        stretch = compute_raster_stretch(stats, dra or WHOLE_STRETCH) if stats else None
        ops = [op for op in ops if op["op"] != "autoStretch"]
        black, white = (stretch["black"], stretch["white"]) if stretch else ([0.0] * n, [1.0] * n)
    resolved = Pipeline(ops)
    black, white = [float(v) for v in black], [float(v) for v in white]
    what = json.dumps([id(f), bands, list(resolved.ops), black, white, no_data], sort_keys=True, default=str)
    key = hashlib.sha1(what.encode("utf-8")).hexdigest()[:20]
    _put(_kept(ask).looks, key, {"facts": f, "bands": bands, "black": black, "white": white, "ops": list(resolved.ops), "mode": mode,
                                 "margin": resolved.margin, "noData": no_data}, LOOKS)
    return {"look": key, "black": black, "white": white, "dra": bool(dra), "eight": eight}


def tile(ask: Ask, _body: Any) -> Picture:
    """A tile of a correction (XYZ, 256 px): the file warped by GDAL, stretched and corrected as 画像補正 draws it."""
    from ..enhance.api import process, stretch_to_rgba

    look = _get(_kept(ask).looks, ask.arg("look", 100))
    if look is None:
        raise ViewError("表示の設定が古い（再読み込み）")
    z, x, y = (whole(ask.arg(k, 20)) for k in ("z", "x", "y"))
    if z is None or x is None or y is None or not 0 <= z <= MAX_ZOOM or not (0 <= x < 1 << z and 0 <= y < 1 << z):
        raise ViewError("タイルの番号が不正")
    f = look["facts"]
    box = tile_box(z, x, y)
    if f.box is None or not overlaps(box, box_of(f.box)):
        return Picture(EMPTY_TILE)
    m = look["margin"]
    px = (box[2] - box[0]) / TILE
    read = (box[0] - m * px, box[1] - m * px, box[2] + m * px, box[3] + m * px)
    bands, valid = read_box(f, look["bands"], read, TILE + 2 * m, TILE + 2 * m, look["noData"])
    if not valid.any():
        return Picture(EMPTY_TILE)
    rgba = stretch_to_rgba(bands, valid, look["black"], look["white"])
    out = process(rgba, look["ops"], mode=look["mode"]) if look["ops"] else rgba
    return Picture(png_bytes(out[m:m + TILE, m:m + TILE]))


# ---- values and the Sun -------------------------------------------------------------------------------

def _place(ask: Ask) -> tuple[float, float]:
    lon, lat = number(ask.arg("lon", 40)), number(ask.arg("lat", 40))
    if lon is None or lat is None or not (math.isfinite(lon) and math.isfinite(lat)) or abs(lat) > 90:
        raise ViewError("場所（経度・緯度）が不正")
    return lon, lat


def value(ask: Ask, _body: Any) -> dict[str, Any]:
    """スペクトル: the file's values of every band at a place, or their statistics over a box."""
    h = _handle(ask, ask.arg("handle", 100))
    f = h["facts"]
    no_data = _numbers(ask.arg("noData", 400).split(",") if ask.arg("noData", 400) else [])
    if ask.arg("box", 200):
        box = _box_arg(ask.arg("box", 200))
        if box is None:
            raise ViewError("範囲が不正")
        found = stats_in(f, box, no_data)
        if found is None:
            raise ViewError("範囲が画像の外")
        return {"labels": f.labels, **found}
    lon, lat = _place(ask)
    found = values_at(f, lon, lat, no_data)
    if found is None:
        raise ViewError("画像の外")
    return {"labels": f.labels, **found}


def pixel(ask: Ask, _body: Any) -> dict[str, Any]:
    """Where a place is in the image's file (観測記録の PIXEL_X・PIXEL_Y・IMAGE_FILE), as the page showed it; x and y null when unknown."""
    h = _handle(ask, ask.arg("handle", 100))
    f = h["facts"]
    lon, lat = _place(ask)
    found = pixel_of(f, lon, lat)
    if found is None:
        return {"file": h["file"], "x": None, "y": None, "inside": False}
    (x, y), (width, height) = found, pixel_size(f)
    return {"file": h["file"], "x": round(x, 2), "y": round(y, 2), "inside": 0 <= x <= width and 0 <= y <= height}


def sun(ask: Ask, _body: Any) -> dict[str, Any]:
    """影から高さ: the Sun when the image was taken, from its metadata, else from its time at the place; null when neither says."""
    from ..plan.api import sun_angles

    h = _handle(ask, ask.arg("handle", 100))
    found = _sun_of(h["facts"])
    time = h.get("time")
    if found is None and isinstance(time, (int, float)):
        lon, lat = _place(ask)
        elevation, azimuth = sun_angles((lon, lat), float(time))
        if elevation > 0:
            found = {"elevation": elevation, "azimuth": azimuth % 360, "origin": "time", "item": ""}
        else:
            return {"sun": None, "time": time, "why": "撮像日時には太陽が地平線の下"}
    return {"sun": found, "time": time if isinstance(time, (int, float)) else None, "why": "" if found else "太陽高度が不明（メタデータ・撮像日時なし）"}


ROUTES = {
    ("GET", "/layers"): layers,
    ("POST", "/open"): open_image,
    ("POST", "/look"): make_look,
    ("GET", "/tile"): tile,
    ("GET", "/value"): value,
    ("GET", "/pixel"): pixel,
    ("GET", "/sun"): sun,
}

__all__ = ["LABEL", "ROUTES", "state"]
