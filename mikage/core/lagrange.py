"""
拡大時の補間: Lagrange 補間 (tsudo, 2026-12-15: 「Lagrangeのリサンプリングを
追加できる？ 速度が今の最近傍と劣らないなら、そっちをデフォルトにしたい」;
the card: 4 点と 6 点を選べる). The arithmetic alone, on the drawn pixels
(premultiplied ARGB32, as QGIS's renderers give them); qgis_io/lagrange.py
decides when and where (the image's own pixels around the map's).

A map pixel's colour is the Lagrange polynomial through the `taps` image
pixels around its centre (4: cubic, 6: quintic), along x and then y. It goes
through the image pixels themselves (an image pixel's centre keeps its
value), so a map pixel never moves away from the pixel it shows; between
them the curve may overshoot a little (a sharp edge gets a faint ring),
which is cut to 0–255 (and a colour to its alpha: the pixels stay
premultiplied).

Fast in NumPy: the weights along an axis form a band matrix (each map pixel
takes `taps` image pixels next to each other); cut into strips of map pixels,
each strip is one small dense matrix product over the image pixels it
covers, which BLAS does quickly (a gather of the taps was 4–10 times
slower). A strip's rows are cut to bytes right after their product, while
they are in the cache. The map's rows can go in bands through `run`
(threads); on 4 cores that was no faster (the memory is the limit), so the
drawing does them in one go: ×4–×10 of a 1700 × 1073 map in 8–12 ms.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Callable, Iterable, Optional

import numpy as np

NEAREST = "nearest"
LAGRANGE4 = "lagrange4"
LAGRANGE6 = "lagrange6"
#: The image pixels each map pixel takes along an axis.
TAPS = {LAGRANGE4: 4, LAGRANGE6: 6}
METHODS = (NEAREST, LAGRANGE4, LAGRANGE6)
#: The map pixels of a strip (one matrix product): small, so the products skip little and BLAS keeps each on one core.
STRIP = 16
#: Where a pixel's alpha is in its 4 bytes (0xAARRGGBB in the machine's order).
ALPHA = 3 if sys.byteorder == "little" else 0


def nodes(taps: int) -> np.ndarray:
    """The image pixels taken, from the one at or before the point: -1, 0, 1, 2 (4) or -2 … 3 (6)."""
    if taps < 2 or taps % 2:
        raise ValueError(f"taps must be even and at least 2: {taps}")
    return np.arange(-(taps // 2 - 1), taps // 2 + 1, dtype=np.int64)


def weights(t: np.ndarray, taps: int) -> np.ndarray:
    """The Lagrange weights (len(t) × taps) of the nodes for points `t` (0 ≤ t < 1) after the node 0; each row sums to 1."""
    t = np.asarray(t, dtype=np.float64)
    xs = nodes(taps).astype(np.float64)
    w = np.ones((t.size, taps))
    for k, xk in enumerate(xs):
        for m, xm in enumerate(xs):
            if m != k:
                w[:, k] *= (t - xm) / (xk - xm)
    return w


@dataclass(frozen=True)
class Axis:
    """One axis of a drawing: which image pixels it reads and how its map pixels are made of them."""
    #: The image pixels read: first..last (inclusive), in the image's own numbering.
    first: int
    last: int
    #: The map pixels whose centre is on the image: begin..end (others are transparent).
    begin: int
    end: int
    #: Map pixels.
    size: int
    #: (map pixel from, to, image pixel from, to (in the part read), weights (to-from) × (to-from)).
    strips: tuple

    @property
    def count(self) -> int:
        """Image pixels read."""
        return self.last - self.first + 1


def axis(start: float, step: float, size: int, pixels: int, taps: int, strip: int = STRIP) -> Optional[Axis]:
    """
    `size` map pixels whose centres are at `start + j·step` in the image's pixel numbering (pixel k's centre at k)
    of an image of `pixels` pixels: what they read and how; None when none of them is on the image.
    """
    if size <= 0 or pixels <= 0:
        return None
    u = start + step * np.arange(size, dtype=np.float64)
    inside = np.flatnonzero((u >= -0.5) & (u < pixels - 0.5))
    if inside.size == 0:
        return None
    i0 = np.floor(u).astype(np.int64)
    w = weights(u - i0, taps)
    # Beyond the image's edge the edge pixel goes on (those map pixels are only drawn when their centre is on it).
    idx = np.clip(i0[:, None] + nodes(taps)[None, :], 0, pixels - 1)
    first, last = int(idx.min()), int(idx.max())
    idx -= first
    count = last - first + 1
    # All strips at once, each `width` image pixels wide (the widest one's; the strips are views of one array): the
    # map pixels after the last are padded with the last one's pixels and no weight.
    n = -(-size // strip)
    pad = n * strip - size
    idx = np.concatenate([idx, np.repeat(idx[-1:], pad, axis=0)]).reshape(n, strip, taps)
    w = np.concatenate([w, np.zeros((pad, taps))]).reshape(n, strip, taps)
    s0 = idx.min(axis=(1, 2))
    width = min(count, int((idx.max(axis=(1, 2)) + 1 - s0).max()))
    s0 = np.minimum(s0, count - width)
    cols = idx - s0[:, None, None]
    at = (np.arange(n)[:, None, None] * strip + np.arange(strip)[None, :, None]) * width + cols
    mats = np.bincount(at.ravel(), weights=w.ravel(), minlength=n * strip * width)
    mats = mats.astype(np.float32).reshape(n, strip, width)
    strips = tuple((k * strip, min(size, (k + 1) * strip), int(s0[k]), int(s0[k]) + width,
                    mats[k, :min(size, (k + 1) * strip) - k * strip]) for k in range(n))
    return Axis(first, last, int(inside[0]), int(inside[-1]) + 1, size, strips)


def _serial(fn: Callable, items: Iterable) -> list:
    return [fn(item) for item in items]


def resample(argb: np.ndarray, x: Axis, y: Axis, run: Callable = _serial, parts: int = 1) -> np.ndarray:
    """
    The map's pixels (y.size × x.size uint32, premultiplied ARGB32) from the image's read (y.count × x.count, the same),
    transparent where a map pixel's centre is off the image. The map's rows go in `parts` bands, each on its own (the
    image's rows it needs along x, then its rows along y), through `run(fn, bands)` (threads, or one by one).
    """
    h, w = y.count, x.count
    src = np.ascontiguousarray(argb, dtype=np.uint32).reshape(h, w).view(np.uint8).reshape(h, w, 4)
    opaque = bool((src[:, :, ALPHA] == 255).all())
    channels = [c for c in range(4) if not (opaque and c == ALPHA)]
    alpha_at = channels.index(ALPHA) if not opaque else None
    colours = [i for i, c in enumerate(channels) if c != ALPHA]
    n = len(channels)
    out = np.zeros((y.size, x.size), dtype=np.uint32)
    if opaque:  # (the alpha at once: a byte at a time is slower)
        out[y.begin:y.end, x.begin:x.end] = np.uint32(0xFF000000)
    out8 = out.view(np.uint8).reshape(y.size, x.size, 4)
    strips = [st for st in y.strips if max(st[0], y.begin) < min(st[1], y.end)]  # (rows on the image only)
    k = max(1, min(parts, len(strips)))
    bands = [strips[i * len(strips) // k:(i + 1) * len(strips) // k] for i in range(k)]

    def band(rows: list) -> None:
        if not rows:
            return
        r0, r1 = min(st[2] for st in rows), max(st[3] for st in rows)
        # The image's rows r0..r1 as planes of floats, + 0.5: the weights sum to 1, so the half goes through and the
        # cut to bytes below rounds.
        planes = np.empty((n, r1 - r0, w), dtype=np.float32)
        for i, c in enumerate(channels):
            np.add(src[r0:r1, :, c], np.float32(0.5), out=planes[i], dtype=np.float32)
        flat = planes.reshape(n * (r1 - r0), w)
        across = np.empty((n * (r1 - r0), x.size), dtype=np.float32)
        for d0, d1, s0, s1, m in x.strips:
            np.matmul(flat[:, s0:s1], m.T, out=across[:, d0:d1])
        across = across.reshape(n, r1 - r0, x.size)[:, :, x.begin:x.end]
        for d0, d1, s0, s1, m in rows:
            b0, b1 = max(d0, y.begin), min(d1, y.end)
            part = np.matmul(m[b0 - d0:b1 - d0], across[:, s0 - r0:s1 - r0])
            # Cut to 0–255 (np.clip is several times slower), colours to their alpha (premultiplied).
            np.maximum(part, 0.0, out=part)
            np.minimum(part, 255.5, out=part)
            if alpha_at is not None:
                np.maximum(part[alpha_at], 0.5, out=part[alpha_at])
                for i in colours:
                    np.minimum(part[i], part[alpha_at], out=part[i])
            for i, c in enumerate(channels):
                out8[b0:b1, x.begin:x.end, c] = part[i]

    run(band, bands)
    return out
