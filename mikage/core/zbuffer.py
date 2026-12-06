"""
Faces drawn pixel by pixel, only the nearest at each pixel (tsudo 2026-12-06
「建物の立体表示、編集はできなくていいから外部から流し込んだLOD3とかちゃんと
表示できない？」; card 「立体タブ＋3D マップ」).

The 「立体」 tab's view (ui/building_view.py) used to fill whole faces from
the farthest to the nearest by their middles (the painter's way). A LOD3
model has big faces over small ones (a roof over its pillars), and the small
ones nearer by their middles came out on top. Here every face is cut into
triangles and each pixel keeps the face nearest to the eye (a depth buffer),
all in numpy: the triangles are taken in groups of about the same size, each
group's pixels at once, so a model of thousands of triangles takes a fraction
of a second. Edges are drawn where a pixel's face differs from its
neighbour's, so a face cut into triangles shows no lines inside it.

The camera is the view's: eye, forward (f), right (r) and up (u) unit
vectors, the focal length in pixels (fpx), the size (w, h). Plain numpy, no Qt.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

import numpy as np

from . import building_shape as bs

#: Points nearer to the eye than this (m) are not drawn (as the view's project()).
NEAR = 0.5
#: About how many pixels one group of triangles takes at once (memory: a few arrays of float32 this long).
BUDGET = 1 << 20
#: How much darker a face's edge pixels are.
EDGE_DARK = 0.62


@dataclass
class Drawn:
    """What render() made: RGBA pixels (h, w, 4, uint8; alpha 0 where no face) and each pixel's face (−1 none) before scaling down."""
    rgba: np.ndarray
    faces: np.ndarray


def triangles_of(faces: Sequence[dict]) -> tuple[np.ndarray, np.ndarray]:
    """
    The faces ({"rings": [outer, holes…]}) as triangles (n, 3, 3) and the
    face each came from (n,): a ring of 3 as it is, else cut by
    building_shape.triangulate3d (holes kept out).
    """
    tris: list = []
    owner: list = []
    for k, f in enumerate(faces):
        rings = [r for r in (f.get("rings") or []) if len(r) >= 3]
        if not rings:
            continue
        if len(rings) == 1 and len(rings[0]) == 3:
            tris.append([tuple(p[:3]) for p in rings[0]])
            owner.append(k)
            continue
        pts = [tuple(p[:3]) for r in rings for p in r]
        try:
            cut = bs.triangulate3d(rings)
        except (ValueError, ZeroDivisionError, IndexError):
            cut = []
        for t in cut:
            tris.append([pts[i] for i in t])
            owner.append(k)
    if not tris:
        return np.zeros((0, 3, 3)), np.zeros(0, dtype=np.int64)
    return np.asarray(tris, dtype=float), np.asarray(owner, dtype=np.int64)


def _screen(tris: np.ndarray, cam: dict, scale: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    eye = np.asarray(cam["eye"], dtype=float)
    f, r, u = (np.asarray(cam[k], dtype=float) for k in ("f", "r", "u"))
    d = tris - eye
    z = d @ f
    safe = np.where(z > 1e-9, z, 1e-9)
    fpx = cam["fpx"] * scale
    x = cam["w"] * scale / 2 + (d @ r) * fpx / safe
    y = cam["h"] * scale / 2 - (d @ u) * fpx / safe
    return x, y, z


def nearest_faces(tris: np.ndarray, owner: np.ndarray, cam: dict, width: int, height: int, scale: float = 1.0,
                  bias: Optional[np.ndarray] = None, budget: int = BUDGET) -> np.ndarray:
    """
    Each pixel's nearest face (height, width; −1 where none) for the
    triangles seen by `cam` (its size × `scale`). `bias` (per face, m)
    brings a face that much nearer (a door's board in its hole).
    """
    out = np.full(width * height, -1, dtype=np.int64)
    if len(tris) == 0:
        return out.reshape(height, width)
    x, y, z = _screen(tris, cam, scale)
    if bias is not None and len(bias):
        z = z - np.asarray(bias, dtype=float)[owner][:, None]
    xmin, xmax, ymin, ymax = x.min(1), x.max(1), y.min(1), y.max(1)
    den = (y[:, 1] - y[:, 2]) * (x[:, 0] - x[:, 2]) + (x[:, 2] - x[:, 1]) * (y[:, 0] - y[:, 2])
    ok = (z.min(1) > NEAR) & (xmax >= 0) & (xmin < width) & (ymax >= 0) & (ymin < height) & (np.abs(den) > 1e-12)
    # The pixels whose middles (i + 0.5) are inside the box.
    x0 = np.clip(np.ceil(xmin - 0.5), 0, width - 1).astype(np.int64)
    x1 = np.clip(np.floor(xmax - 0.5), 0, width - 1).astype(np.int64)
    y0 = np.clip(np.ceil(ymin - 0.5), 0, height - 1).astype(np.int64)
    y1 = np.clip(np.floor(ymax - 0.5), 0, height - 1).astype(np.int64)
    ok &= (x1 >= x0) & (y1 >= y0)
    idx = np.nonzero(ok)[0]
    if not len(idx):
        return out.reshape(height, width)
    side = np.maximum(x1 - x0, y1 - y0)[idx] + 1
    order = np.argsort(side, kind="stable")
    idx, side = idx[order], side[order]
    pix_parts, near_parts, tri_parts = [], [], []
    start = 0
    while start < len(idx):
        end = min(len(idx), start + max(1, budget // int(side[start]) ** 2))
        while end - start > 1 and (end - start) * int(side[end - 1]) ** 2 > budget:
            end = start + max(1, budget // int(side[end - 1]) ** 2)
        g = idx[start:end]
        s = int(side[end - 1])
        start = end
        ox = x0[g][:, None, None] + np.arange(s)[None, None, :]
        oy = y0[g][:, None, None] + np.arange(s)[None, :, None]
        px, py = (ox + 0.5).astype(np.float32), (oy + 0.5).astype(np.float32)
        X, Y = x[g].astype(np.float32), y[g].astype(np.float32)
        d = den[g].astype(np.float32)[:, None, None]
        dx2, dy2 = px - X[:, 2, None, None], py - Y[:, 2, None, None]
        l0 = ((Y[:, 1] - Y[:, 2])[:, None, None] * dx2 + (X[:, 2] - X[:, 1])[:, None, None] * dy2) / d
        l1 = ((Y[:, 2] - Y[:, 0])[:, None, None] * dx2 + (X[:, 0] - X[:, 2])[:, None, None] * dy2) / d
        l2 = 1 - l0 - l1
        eps = np.float32(-1e-4)
        m = (l0 >= eps) & (l1 >= eps) & (l2 >= eps) & (ox <= x1[g][:, None, None]) & (oy <= y1[g][:, None, None])
        if not m.any():
            continue
        # 1 / depth runs straight across the screen (perspective): the larger, the nearer.
        iz = (1.0 / z[g]).astype(np.float32)
        near = l0 * iz[:, 0, None, None] + l1 * iz[:, 1, None, None] + l2 * iz[:, 2, None, None]
        pix_parts.append((oy * width + ox)[m])
        near_parts.append(near[m])
        tri_parts.append(np.broadcast_to(g[:, None, None], m.shape)[m])
    if not pix_parts:
        return out.reshape(height, width)
    pix = np.concatenate(pix_parts)
    near = np.concatenate(near_parts).astype(np.float64)
    tri = np.concatenate(tri_parts)
    # Sorted by pixel, the nearest first in each: the pixel's integer part, then the farness in [0, 1).
    top = float(near.max()) or 1.0
    key = pix.astype(np.float64) + np.clip(1.0 - near / (top * 1.000001), 0.0, 0.999999)
    order = np.argsort(key, kind="stable")
    ps = pix[order]
    first = np.ones(len(ps), dtype=bool)
    first[1:] = ps[1:] != ps[:-1]
    win = order[first]
    out[pix[win]] = owner[tri[win]]
    return out.reshape(height, width)


def edges(faces: np.ndarray) -> np.ndarray:
    """The pixels of a face next to (4 ways) a pixel of another face or of none."""
    on = faces >= 0
    e = np.zeros(faces.shape, dtype=bool)
    e[:, 1:] |= faces[:, 1:] != faces[:, :-1]
    e[:, :-1] |= faces[:, :-1] != faces[:, 1:]
    e[1:, :] |= faces[1:, :] != faces[:-1, :]
    e[:-1, :] |= faces[:-1, :] != faces[1:, :]
    return e & on


def render(faces: Sequence[dict], colors: Sequence, cam: dict, scale: int = 1, bias: Optional[Sequence[float]] = None,
           outline: bool = True, triangles: Optional[tuple] = None) -> Drawn:
    """
    The faces filled with their colours ((r, g, b) 0–255 each, in the
    faces' order), the nearest at each pixel, their edges darker; drawn
    `scale` times as large and made small again (smooth edges). Pass
    `triangles` (triangles_of(faces)) to cut the faces only once.
    """
    w, h = max(1, int(cam["w"])), max(1, int(cam["h"]))
    k = max(1, int(scale))
    tris, owner = triangles if triangles is not None else triangles_of(faces)
    ids = nearest_faces(tris, owner, cam, w * k, h * k, k, None if bias is None else np.asarray(bias, dtype=float))
    table = np.asarray(colors, dtype=np.float32).reshape(-1, 3) if len(colors) else np.zeros((1, 3), np.float32)
    on = ids >= 0
    rgb = np.zeros(ids.shape + (3,), dtype=np.float32)
    rgb[on] = table[ids[on]]
    if outline:
        rgb[edges(ids)] *= EDGE_DARK
    alpha = on.astype(np.float32) * 255
    if k > 1:
        rgb = (rgb * on[..., None]).reshape(h, k, w, k, 3).sum((1, 3))
        cover = on.reshape(h, k, w, k).sum((1, 3)).astype(np.float32)
        rgb = np.where(cover[..., None] > 0, rgb / np.maximum(cover, 1)[..., None], 0)
        alpha = alpha.reshape(h, k, w, k).mean((1, 3))
    rgba = np.empty((h, w, 4), dtype=np.uint8)
    rgba[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
    rgba[..., 3] = np.clip(alpha, 0, 255).astype(np.uint8)
    return Drawn(rgba=rgba, faces=ids)
