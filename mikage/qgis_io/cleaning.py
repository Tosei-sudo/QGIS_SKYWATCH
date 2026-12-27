"""
クリーニング（光学） in the drawing of 画像補正 (core/enhance/cleaning.py has what it does to a picture): the image's
pixels that a map shows, restored by the network and finished, for the renderer (qgis_io/enhance_renderer.py) to
colour and interpolate onto the map. Only what is drawn: the file, the values read (画素の値, 観測記録, AI の検出), the
histogram and DRA's statistics stay those of the image itself.

When: from about 1:1 on (FROM: an image pixel at least that many map pixels). Zoomed out the map mixes the pixels
anyway, and the cost grows with the pixels in view. From DETAIL on the picture is taken at twice the image's pixels.

Cost: the network takes 0.04 s a tile (232² image pixels) on 4 cores, so a screen at 1:1 takes about 2 s the first time
and ×2 0.8 s; a GPU (DirectML) is used where there is one. The tiles made are kept (KEPT bytes, the last used), so a
map moved, another DRA range or slider, and 「クリーニング前」 cost next to nothing. A drawing called off stops between two
tiles; two drawings wait for each other tile by tile, so none is made twice.

The network runs on ONNX Runtime (qgis_io/ai_runtime.py; the Windows zip carries it). Without it, or when it fails, the
image is drawn as without クリーニング, said once in the log and in the dock (`status`), and it is tried again when
クリーニング is turned on anew (`again`) or after RETRY seconds.
"""
from __future__ import annotations

import itertools
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np

from ..core.enhance.api import cleaning as math
from . import ai_runtime, lagrange

MODEL = os.path.join(ai_runtime.HERE, "resources", "models", "cleaning.onnx")
NAME = "クリーニング"
#: Used at all (the settings file's `rasterSpeed.cleaning`; False: the dock does not offer it, and nothing is drawn with it).
ON = True
#: Cleaned from this many map pixels an image pixel (a 1:10,000 map of a 2.5 m image is 0.94).
FROM = 0.9
#: …and at twice the image's pixels from this many.
DETAIL = 1.5
#: The tiles kept, in bytes (about 100: a screen at 1:1 is 48).
KEPT = 160 << 20
#: Seconds a network that failed is left alone.
RETRY = 600.0

#: The tiles made: key -> Tile, the last used at the end. Under _lock.
_tiles: OrderedDict = OrderedDict()
#: The layers gone whose tiles are still there (their serials).
_gone: list = []
_lock = threading.Lock()
#: One tile is made at a time.
_making = threading.Lock()
_serials = itertools.count(1)
#: The last failure: (when, what is said of it); None while it works.
_failed: Optional[tuple] = None
#: Where the network ran last (「CPU」「GPU（DirectML）」); "" before.
_ran = ""


@dataclass(frozen=True)
class Tile:
    """A tile made: the network's picture (C × 2·STEP × 2·STEP), what it was given with a pixel more a side, and which
    pixels count (None: all)."""
    picture: np.ndarray
    given: np.ndarray
    valid: Optional[np.ndarray]

    @property
    def size(self) -> int:
        return self.picture.nbytes + self.given.nbytes + (self.valid.nbytes if self.valid is not None else 0)


class CalledOff(Exception):
    """The drawing was called off."""


def serial() -> int:
    """A number for a layer's drawings (EnhanceState): its tiles are told by it."""
    return next(_serials)


def set_on(value: bool) -> bool:
    """Offered at all, as the settings file says; whether it changed."""
    global ON
    changed = bool(value) != ON
    ON = bool(value)
    return changed


# ---- the network --------------------------------------------------------------------------------------------

def check() -> None:
    """That the network can run (ONNX Runtime is there), before クリーニング is turned on: RuntimeMissing says how to add it."""
    ai_runtime.load_ort()


def again() -> None:
    """A network that failed is tried again at the next drawing."""
    global _failed
    _failed = None


def status() -> tuple:
    """(where the network ran last, what is said of its failure): one of them, or both "" before it ran."""
    failed = _failed
    return ("", failed[1]) if failed is not None else (_ran, "")


def _network() -> Optional[Callable]:
    """The network, 1 × 3 × TILE × TILE to 1 × 3 × 2·TILE × 2·TILE; None when it cannot run, and RETRY after."""
    failed = _failed
    if failed is not None and time.monotonic() - failed[0] < RETRY:
        return None
    try:
        model = ai_runtime.model_from(MODEL, NAME)
    except Exception as error:  # noqa: BLE001 (no ONNX Runtime, a model it cannot read: drawn without)
        _fail(error)
        return None
    given, made = model.input_names[0], model.output_names[0]

    def run(x: np.ndarray) -> np.ndarray:
        global _ran, _failed
        out = model.run({given: x})[made]
        _ran, _failed = model.backend, None
        return out
    return run


def _fail(error: Exception) -> None:
    global _failed
    text = ai_runtime.first_line(error)
    if _failed is None or _failed[1] != text:
        ai_runtime._say(f"クリーニングなしで描画（{text}）")
    _failed = (time.monotonic(), text)


# ---- what to draw -------------------------------------------------------------------------------------------

def plan(provider, extent, width: int, height: int) -> Optional[tuple]:
    """
    How `extent` (width × height map pixels) is drawn cleaned: (how the map's pixels are made of the picture's, how many
    times finer the picture is than the image); None where the image is drawn as it is: zoomed out, no pixel grid, off it.
    """
    larger = lagrange.enlargement(provider, extent, width, height)
    if larger is None or min(larger) < FROM:
        return None
    finer = math.SCALE if min(larger) >= DETAIL else 1
    # (Nearest chosen for 拡大時の補間: the picture is made of the image's pixels anyway.)
    zoom = lagrange.on_pixels(provider, extent, width, height, lagrange.taps() or lagrange.TAPS[lagrange.LAGRANGE4], finer)
    return None if zoom is None else (zoom, finer)


def picture(read: Callable, size: tuple, key: tuple, window: tuple, finer: int, stretch: dict, options: dict,
            called_off: Callable[[], bool]) -> Optional[tuple]:
    """
    The cleaned pixels of `window` ((left, top, right, bottom), right and bottom not in it, in pixels `finer` times finer
    than the image's; it may lie over the image's edges): the bands in the image's own values (float32) and the mask of
    those that count. None when the network cannot run now; CalledOff once `called_off()`.

    `read(x, y, width, height)`: the image's own pixels of a part of it (bands, mask). `size`: the image's. `key`: what the
    tiles are told by (the layer, its bands). `stretch`: the whole image's black and white. `options`: {"strength", "finish"}.
    """
    x0, y0, x1, y1 = window
    reach = math.REACH if options.get("finish", True) else 0
    # The image's pixels taken: 仕上げ looks around, from an even one on (math.finished).
    ix0, iy0 = (max(0, a // finer - reach) // 2 * 2 for a in (x0, y0))
    ix1, iy1 = (min(n, -(-a // finer) + reach) for a, n in zip((x1, y1), size))
    if ix0 >= ix1 or iy0 >= iy1:
        return None
    black, white = stretch["black"], stretch["white"]
    key = (*key, size, tuple(black), tuple(white))
    rows, columns = math.tiles(iy0, iy1 - 1), math.tiles(ix0, ix1 - 1)
    made = _made(read, size, key, rows, columns, black, white, called_off)
    if made is None:
        return None
    bands = len(black)
    whole = np.empty((bands, (iy1 - iy0) * finer, (ix1 - ix0) * finer), dtype=np.float32)
    counts = np.ones(whole.shape[1:], dtype=bool)
    strength = float(options.get("strength", 1.0))
    for (ty, tx), tile in made.items():
        # The part of the tile in the window: the tile's own pixels, and where they go.
        a0, a1 = max(iy0, ty * math.STEP), min(iy1, (ty + 1) * math.STEP)
        b0, b1 = max(ix0, tx * math.STEP), min(ix1, (tx + 1) * math.STEP)
        r0, r1, c0, c1 = a0 - ty * math.STEP, a1 - ty * math.STEP, b0 - tx * math.STEP, b1 - tx * math.STEP
        to = np.s_[(a0 - iy0) * finer:(a1 - iy0) * finer, (b0 - ix0) * finer:(b1 - ix0) * finer]
        fine = tile.picture[:, 2 * r0:2 * r1, 2 * c0:2 * c1]
        part = fine.astype(np.float32) if finer == 2 else math.halved(fine)
        if strength < 1:
            plain = tile.given[:, r0:r1 + 2, c0:c1 + 2].astype(np.float32)
            plain = math.enlarged(plain) if finer == 2 else plain[:, 1:-1, 1:-1]
            part = plain + (part - plain) * np.float32(strength)
        whole[:, to[0], to[1]] = part
        if tile.valid is not None:
            mask = tile.valid[r0:r1, c0:c1]
            counts[to] = mask if finer == 1 else mask.repeat(2, axis=0).repeat(2, axis=1)
    if called_off():
        raise CalledOff()
    if reach:
        whole = math.finished(whole, finer)
    # The window itself, what lies off the image transparent.
    left, top = x0 - ix0 * finer, y0 - iy0 * finer
    h, w = whole.shape[1:]
    inside = np.s_[max(0, top):min(h, top + y1 - y0), max(0, left):min(w, left + x1 - x0)]
    around = ((max(0, -top), max(0, top + y1 - y0 - h)), (max(0, -left), max(0, left + x1 - x0 - w)))
    whole, counts = whole[:, inside[0], inside[1]], counts[inside]
    if any(n for pair in around for n in pair):
        whole, counts = np.pad(whole, ((0, 0), *around)), np.pad(counts, around)
    return math.back(whole, black, white), counts


# ---- the tiles ----------------------------------------------------------------------------------------------

def _made(read, size, key, rows: range, columns: range, black, white, called_off) -> Optional[dict]:
    """The tiles of `rows` × `columns`, those not kept made now; None when the network cannot run."""
    out: dict = {}
    network = None
    for ty in rows:
        for tx in columns:
            tile = _kept(key + (ty, tx))
            while tile is None:
                if called_off():
                    raise CalledOff()
                if not _making.acquire(timeout=0.05):
                    continue
                try:
                    tile = _kept(key + (ty, tx))  # (made by another drawing meanwhile)
                    if tile is None:
                        network = network or _network()
                        tile = _make(read, size, tx, ty, black, white, network) if network is not None else None
                        if tile is None:
                            return None
                        _keep(key + (ty, tx), tile)
                finally:
                    _making.release()
            out[(ty, tx)] = tile
    return out


def _make(read, size, tx: int, ty: int, black, white, network) -> Optional[Tile]:
    """A tile made; None when the network failed. (An image that cannot be read is the caller's: `read` raises.)"""
    n, m = math.TILE, math.MARGIN
    x, y = tx * math.STEP - m, ty * math.STEP - m
    a0, a1, b0, b1 = max(0, x), min(size[0], x + n), max(0, y), min(size[1], y + n)
    bands, valid = read(a0, b0, a1 - a0, b1 - b0)
    given = np.zeros((len(bands), n, n), dtype=np.float32)
    counts = np.zeros((n, n), dtype=bool)
    here = np.s_[b0 - y:b1 - y, a0 - x:a1 - x]
    given[:, here[0], here[1]] = math.put(bands, black, white)
    counts[here] = valid
    inner = np.s_[m:n - m, m:n - m]
    mask = None if counts[inner].all() else counts[inner]
    if counts.any():
        given = math.filled(given, counts)
        try:
            made = math.restored(given, network)
        except Exception as error:  # noqa: BLE001 (a run that failed on the CPU too: drawn without)
            _fail(error)
            return None
    else:
        made = np.zeros((len(bands), 2 * math.STEP, 2 * math.STEP), dtype=np.float16)
    given = given[:, m - 1:n - m + 1, m - 1:n - m + 1]
    return Tile(made.astype(np.float16), given.astype(np.float16), mask)


def _kept(key: tuple) -> Optional[Tile]:
    with _lock:
        tile = _tiles.get(key)
        if tile is not None:
            _tiles.move_to_end(key)
        return tile


def _keep(key: tuple, tile: Tile) -> None:
    with _lock:
        _let_go()
        _tiles[key] = tile
        size = sum(t.size for t in _tiles.values())
        while size > KEPT and len(_tiles) > 1:
            size -= _tiles.popitem(last=False)[1].size


def gone(whose: int) -> None:
    """
    The tiles of a layer that is gone (its `serial`) let go of. Called as Python collects the layer's state, on any
    thread and perhaps while this one holds `_lock`: who holds it does it then.
    """
    _gone.append(whose)
    if _lock.acquire(blocking=False):
        try:
            _let_go()
        finally:
            _lock.release()


def _let_go() -> None:
    """The tiles of the layers `gone` (under `_lock`)."""
    while _gone:
        whose = _gone.pop()
        for key in [k for k in _tiles if k[0] == whose]:
            del _tiles[key]


def forget() -> None:
    """Every tile let go of."""
    with _lock:
        _tiles.clear()
