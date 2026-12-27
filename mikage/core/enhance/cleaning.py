"""
クリーニング（光学）: a picture made easier to look at (tsudo, 2026-12-27: 「ノイズ除去やいろいろな手法で衛星画像の
見え方をよくする」「狙いは2.5m分解能を見やすくすること」「光学だけ使える感じで」). The arithmetic alone, in NumPy; the model
is run by qgis_io/cleaning.py, which reads the image and keeps what was made.

1. 復元: a small network (10 layers, resources/models/cleaning.onnx) takes the noise and the blur of the optics off
   and gives the picture at twice the image's pixels. It learned from pairs made of open 0.5 m images (docs/features/
   enhance.md「クリーニング」), by the difference from the truth alone: it is not trained to look sharp, so it does not
   draw what the image does not have.
2. 仕上げ: the middle-sized detail lifted a little (guided filters: no halo at strong edges) and the colours stronger.

The network was taught pictures between 0 and 1 as people look at them, so an image's values are first put there on
the whole image's 2–98 % (`put`: the same for all its tiles, whatever is in view), and back after (`back`): what
follows (DRA, the sliders, the colour scale) works on the image's own values as before.

An image is worked on in tiles of `STEP` pixels on its own grid, each read with `MARGIN` more a side (as far as the
network looks): they meet without seams, and one made is good for every view.
"""
from __future__ import annotations

from typing import Callable, Sequence

import numpy as np

#: The network's picture is this many times finer.
SCALE = 2
#: What the network takes at once (pixels a side), and how far it looks around a pixel.
TILE = 256
MARGIN = 12
#: The pixels of the image a tile stands for.
STEP = TILE - 2 * MARGIN
#: Where the whole image's 2 % and 98 % are put.
DARK, LIGHT = 0.08, 0.80
#: What the network is given; beyond it (clouds, a bright roof) the picture is only enlarged, as it is.
LOWEST, HIGHEST = -0.05, 1.1
#: 仕上げ: how much the middle-sized and the small detail are lifted, and the colours.
MIDDLE, SMALL, COLOUR = 0.5, 0.25, 1.18
#: 仕上げ looks this many image pixels around a pixel (`finished`).
REACH = 18


def put(bands: Sequence[np.ndarray], black: Sequence[float], white: Sequence[float]) -> np.ndarray:
    """The bands' values (C × H × W float32) where the network was taught pictures: `black` at DARK, `white` at LIGHT."""
    out = np.empty((len(bands), *bands[0].shape), dtype=np.float32)
    for c, band in enumerate(bands):
        k = (LIGHT - DARK) / _range(black[c], white[c])
        np.multiply(band, k, out=out[c], casting="unsafe")
        out[c] += DARK - k * float(black[c])
    return out


def back(picture: np.ndarray, black: Sequence[float], white: Sequence[float]) -> list:
    """`put` undone: the bands' own values (float32)."""
    out = []
    for c, band in enumerate(picture):
        k = _range(black[c], white[c]) / (LIGHT - DARK)
        values = band * np.float32(k)
        values += np.float32(float(black[c]) - DARK * k)
        out.append(values)
    return out


def _range(black: float, white: float) -> float:
    d = float(white) - float(black)
    return d if d > 0 else 1.0


def filled(picture: np.ndarray, valid: np.ndarray) -> np.ndarray:
    """
    The pixels that do not count (no data, off the image) given the mean of those near them, wider where none is near:
    the network sees no edge there. A picture without any that counts is 0.
    """
    if valid.all():
        return picture
    weight = valid.astype(np.float32)
    return _filled(np.where(valid, picture, 0).astype(np.float32), weight)


def _filled(total: np.ndarray, weight: np.ndarray) -> np.ndarray:
    """The means `total` / `weight`, those of weight 0 from the picture at half the size."""
    here = weight > 0
    out = np.divide(total, weight, out=np.zeros_like(total), where=here)
    if here.all() or not here.any() or max(weight.shape) == 1:
        return out
    h, w = weight.shape
    even = ((0, h % 2), (0, w % 2))
    t, n = np.pad(total, ((0, 0), *even)), np.pad(weight, even)
    half = _filled(t[:, ::2, ::2] + t[:, 1::2, ::2] + t[:, ::2, 1::2] + t[:, 1::2, 1::2],
                   n[::2, ::2] + n[1::2, ::2] + n[::2, 1::2] + n[1::2, 1::2])
    wide = half.repeat(2, axis=1).repeat(2, axis=2)[:, :h, :w]
    return np.where(here, out, wide)


def restored(tile: np.ndarray, run: Callable[[np.ndarray], np.ndarray]) -> np.ndarray:
    """
    The picture of a tile (C × TILE × TILE as `put` and `filled` give it) at twice its pixels, without the margin
    (C × 2·STEP × 2·STEP). `run`: the network, 1 × 3 × TILE × TILE to 1 × 3 × 2·TILE × 2·TILE. One band goes in as gray.
    """
    given = np.clip(tile, LOWEST, HIGHEST)
    one = len(tile) == 1
    made = run((np.repeat(given, 3, axis=0) if one else given)[None])[0]
    a, b = SCALE * MARGIN, SCALE * (TILE - MARGIN)
    made = made[:, a:b, a:b]
    if one:
        made = made.mean(axis=0, keepdims=True)
    beyond = tile - given
    if beyond.any():
        made = made + enlarged(beyond[:, MARGIN - 1:TILE - MARGIN + 1, MARGIN - 1:TILE - MARGIN + 1])
    return made


def enlarged(picture: np.ndarray) -> np.ndarray:
    """A picture (C × H × W, one pixel more a side than what is given back) at twice its pixels, bilinear."""
    a = _stretched(picture, 2, axis=1)[:, 2:-2]
    return _stretched(a, 2, axis=2)[:, :, 2:-2]


def _stretched(a: np.ndarray, f: int, axis: int) -> np.ndarray:
    """`a` with `f` pixels for each along `axis`, linear between the pixels' middles (the edge pixels go on)."""
    a = np.moveaxis(a, axis, 0)
    n = len(a)
    before, after = a[np.maximum(np.arange(n) - 1, 0)], a[np.minimum(np.arange(n) + 1, n - 1)]
    out = np.empty((n * f, *a.shape[1:]), dtype=np.float32)
    for k in range(f):
        t = (k + 0.5) / f - 0.5
        other = before if t < 0 else after
        np.multiply(a, np.float32(1 - abs(t)), out=out[k::f])
        out[k::f] += other * np.float32(abs(t))
    return np.moveaxis(out, 0, axis)


def halved(picture: np.ndarray, f: int = 2) -> np.ndarray:
    """The means of `f` × `f` pixels (the last two axes, whole multiples of `f`)."""
    rows = picture[..., ::f, :].astype(np.float32)
    for k in range(1, f):
        rows += picture[..., k::f, :]
    out = rows[..., ::f].copy()
    for k in range(1, f):
        out += rows[..., k::f]
    out *= np.float32(1 / (f * f))
    return out


def _box(a: np.ndarray, r: int) -> np.ndarray:
    """The means of (2r + 1)² pixels (the edge pixels go on)."""
    for axis in (0, 1):
        padded = np.pad(a, [(r, r) if i == axis else (0, 0) for i in (0, 1)], mode="edge")
        n = a.shape[axis]
        total = None
        for k in range(2 * r + 1):
            part = padded[k:k + n] if axis == 0 else padded[:, k:k + n]
            if total is None:
                total = part.copy()
            else:
                total += part
        a = total
        a *= np.float32(1 / (2 * r + 1))
    return a


def _guided(light: np.ndarray, r: int, eps: float) -> np.ndarray:
    """What a guided filter of `light` by itself makes of it: its smooth part is out[0]·light + out[1]."""
    mean = _box(light, r)
    var = _box(light * light, r) - mean * mean
    np.maximum(var, 0, out=var)
    a = var / (var + np.float32(eps))
    return np.stack([_box(a, r), _box(mean * (1 - a), r)])


def finished(picture: np.ndarray, finer: int) -> np.ndarray:
    """
    仕上げ of a picture `finer` times the image's pixels (1 or 2; its first row and column on an even image pixel, so
    that every part of a drawing takes the same means): REACH image pixels at its edges are to be cut off.
    """
    c, h, w = picture.shape
    f = 2 * finer
    a = np.maximum(picture, 0)
    if h % f or w % f:
        a = np.pad(a, ((0, 0), (0, -h % f), (0, -w % f)), mode="edge")
    light = a.mean(axis=0) if c > 1 else a[0]
    # What is wide (16 half pixels) is measured on a smaller picture; it looks the same.
    wide = _stretched(_stretched(_guided(halved(light, f), 4, 0.004), f, axis=1), f, axis=2)
    base = wide[0] * light + wide[1]
    near = _guided(light, 2 * finer, 0.0008)
    middle = near[0] * light + near[1]
    lifted = light + np.float32(MIDDLE) * (middle - base) + np.float32(SMALL) * (light - middle)
    gain = np.maximum(lifted + np.float32(0.02), 0) / (light + np.float32(0.02))
    out = a * gain
    if c > 1:
        grey = out.mean(axis=0)
        out = grey + (out - grey) * np.float32(COLOUR)
    return out[:, :h, :w]


def tiles(first: int, last: int) -> range:
    """The numbers of the tiles that hold the image pixels `first` … `last` (one axis)."""
    return range(first // STEP, last // STEP + 1)
