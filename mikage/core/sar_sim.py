"""
SAR シミュレーション (tsudo 2026-12-07 「建物情報と、幾何補正の地形情報使って、SARの
画像シミュレーター機能付与できないかな…マルチパスとか、鏡面反射とか色々考慮しつつ、
まず画像化したらどうなるかと、それぞれの反射の要素をレイヤーとして色分け」; cards
「この設計で作る」, 範囲の上限 「上限なし（注意だけ出す）」; then 「ミカゲの高負荷処理を
プロセッシングツールで公開して呼び出す」 → the tiles can be computed by the server):
the image a SAR satellite would take of the buildings and the ground, and each
kind of return on its own.

A plain ray tracer, in local metres (x east, y north, z up):

1. Rays parallel to the look (a plane wave) hit the faces; the face nearest to
   the satellite along each is the first hit (a depth buffer on the plane
   square to the look, rays `resolution / rays` apart).
2. From a first hit a mirror ray is followed for up to `bounces` hits (the
   triangles sorted on an xy grid); a hit the satellite sees (the depth
   buffer, or a ray back towards it) sends its share back.
3. A return's range is half its path, its azimuth the middle of its first
   and last hits: summed on a slant grid (range × azimuth), then placed on
   the map through the ground heights as a terrain-corrected image is (so a
   building leans towards the satellite).

The area is cut into tiles (TILE m, with a margin for what hides or mirrors
across their edges) so memory stays bounded whatever the area's size. A tile
is a job of its own, run on this PC or by the server's web tool
(tools/arcgis/sar_sim/), which runs a copy of this file: numpy and the
standard library only, no import from the plugin.
"""
from __future__ import annotations

import io
import json
import math
import time
import zipfile
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Sequence

import numpy as np

#: The version of the job and result files: a server running another one says so.
VERSION = 1
#: A tile's side (m).
TILE = 250.0
#: How far a mirror ray is followed at least (m); a tile's margin at most.
BOUNCE_REACH = 100.0
MAX_MARGIN = 400.0
#: The depth buffer's reach past a tile's edge (m): a later hit within it is checked there, a farther one by a ray back.
VIEW_PAD = 20.0
#: Past this many pixels on the map the time is estimated and asked first (card 「上限なし（注意だけ出す）」).
WARN_PIXELS = 1_000_000

#: The faces' kinds: the ground, a wall, a roof, a floor (terraces: as the ground), an opening's board (as a wall), water.
GROUND, WALL, ROOF, FLOOR, BOARD, WATER = 0, 1, 2, 3, 4, 5
KINDS = (GROUND, WALL, ROOF, FLOOR, BOARD, WATER)

#: 細かさ: first rays per pixel side (4, 9, 16 a pixel); a later bounce follows one first hit in SUB × SUB.
QUALITIES = ("粗い", "標準", "細かい")
_RAYS = {"粗い": 2, "標準": 3, "細かい": 4}
SUB = 2
#: A mirror facing the radar against a diffuse return.
MIRROR_GAIN = 30.0
#: The diffuse share a later hit sends back, against a first one.
LATER_DIFFUSE = 0.3
#: 重なり（レイオーバー）: returns in one pixel from heights this far apart (m).
LAYOVER_SPREAD = 3.0
#: A ray's weight below which it is no longer followed (against a first hit's).
LEAST_WEIGHT = 0.02

#: The layers on the map (Picture.layers), in the order they are listed.
COMPOSITE, DIFFUSE, SPECULAR, DOUBLE, MULTI, LAYOVER, SHADOW = "合成画像", "散乱", "鏡面反射", "二回反射", "多重反射", "重なり", "影"
LAYERS = (COMPOSITE, DIFFUSE, SPECULAR, DOUBLE, MULTI, LAYOVER, SHADOW)
#: The sums kept per slant pixel.
_SUMS = ("diffuse", "specular", "double", "multi", "rays")
_PART_ARRAYS = _SUMS + ("hmax", "hmin")


class Cancelled(Exception):
    """The run was stopped (中止)."""


class SarSimError(Exception):
    """A job or result file that cannot be used, said in Japanese."""


# ---- settings -----------------------------------------------------------------------------------

@dataclass
class Material:
    """拡散の強さ (diffuse), 鏡面の強さ (mirror: the share going on as a mirror ray) and 鏡面の広がり (spread, degrees)."""
    diffuse: float
    mirror: float
    spread: float


MATERIAL_NAMES = ("地面", "壁", "屋根", "水面")
_KIND_MATERIAL = {GROUND: "地面", FLOOR: "地面", WALL: "壁", BOARD: "壁", ROOF: "屋根", WATER: "水面"}
#: The values a material may take (詳細条件).
MATERIAL_LIMITS = {"diffuse": (0.0, 1.0), "mirror": (0.0, 0.95), "spread": (1.0, 45.0)}


def default_materials() -> dict:
    # (水面: calm water sends almost nothing back but mirrors on: dark, with bright quays and hulls.)
    return {"地面": Material(0.10, 0.45, 8.0), "壁": Material(0.35, 0.55, 12.0), "屋根": Material(0.25, 0.45, 10.0),
            "水面": Material(0.005, 0.9, 3.0)}


@dataclass
class Options:
    """分解能 (m), 反射の回数 (1–5), 細かさ, スペックル and the materials."""
    resolution: float = 1.0
    bounces: int = 3
    quality: str = "標準"
    speckle: bool = False
    materials: dict = field(default_factory=default_materials)

    def rays(self) -> int:
        return _RAYS.get(self.quality, 3)

    def to_json(self) -> dict:
        return {"resolution": self.resolution, "bounces": self.bounces, "quality": self.quality, "speckle": self.speckle,
                "materials": {k: [m.diffuse, m.mirror, m.spread] for k, m in self.materials.items()}}

    @staticmethod
    def from_json(value: Any) -> "Options":
        """Options from `to_json`'s form; SarSimError when a value is out of its range."""
        if not isinstance(value, dict):
            raise SarSimError("条件が読み込み不可")
        res = _number(value.get("resolution"), 0.1, 100.0, "分解能")
        bounces = int(_number(value.get("bounces"), 1, 5, "反射の回数"))
        quality = value.get("quality")
        if quality not in QUALITIES:
            raise SarSimError("細かさが読み込み不可")
        materials = default_materials()
        given = value.get("materials") or {}
        if not isinstance(given, dict):
            raise SarSimError("材質が読み込み不可")
        for name, triple in given.items():
            if name not in materials or not isinstance(triple, (list, tuple)) or len(triple) != 3:
                raise SarSimError(f"材質「{name}」が読み込み不可")
            d, m, s = (_number(v, *MATERIAL_LIMITS[k], f"{name}の値") for v, k in zip(triple, ("diffuse", "mirror", "spread")))
            materials[name] = Material(d, m, s)
        return Options(res, bounces, quality, bool(value.get("speckle")), materials)


def _number(value: Any, low: float, high: float, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise SarSimError(f"{what}は {low:g}〜{high:g}")
    return float(value)


@dataclass(frozen=True)
class Look:
    """The satellite's direction: incidence (degrees from the vertical) and toward (degrees clockwise from north, from the ground to the satellite)."""
    incidence: float
    toward: float

    def vectors(self) -> tuple:
        """l (from the ground to the satellite), az (along the track) and ev (square to both), unit vectors."""
        th, ph = math.radians(self.incidence), math.radians(self.toward)
        l = np.array([math.sin(th) * math.sin(ph), math.sin(th) * math.cos(ph), math.cos(th)])
        az = np.array([math.cos(ph), -math.sin(ph), 0.0])
        ev = np.cross(l, az)
        return l, az, ev / np.linalg.norm(ev)


def check_look(look: Look) -> None:
    if not (isinstance(look.incidence, (int, float)) and 5.0 <= look.incidence <= 80.0):
        raise SarSimError("入射角は 5〜80°")
    if not (isinstance(look.toward, (int, float)) and math.isfinite(look.toward)):
        raise SarSimError("衛星の方位が読み込み不可")


# ---- the scene ------------------------------------------------------------------------------------

@dataclass
class Terrain:
    """Ground heights on a grid: z[j, i] at (x0 + i·step, y0 + j·step), rows going north; `water` the points on water (水面)."""
    x0: float
    y0: float
    step: float
    z: np.ndarray
    water: Optional[np.ndarray] = None

    def at(self, x, y):
        """Heights at x, y (bilinear; the edge's beyond the grid)."""
        z = self.z
        fx = np.clip((np.asarray(x, dtype=np.float64) - self.x0) / self.step, 0, z.shape[1] - 1)
        fy = np.clip((np.asarray(y, dtype=np.float64) - self.y0) / self.step, 0, z.shape[0] - 1)
        i = np.minimum(fx.astype(np.int64), max(0, z.shape[1] - 2))
        j = np.minimum(fy.astype(np.int64), max(0, z.shape[0] - 2))
        i1, j1 = np.minimum(i + 1, z.shape[1] - 1), np.minimum(j + 1, z.shape[0] - 1)
        tx, ty = fx - i, fy - j
        return ((z[j, i] * (1 - tx) + z[j, i1] * tx) * (1 - ty) + (z[j1, i] * (1 - tx) + z[j1, i1] * tx) * ty)

    def patch(self, box: Sequence[float]) -> "Terrain":
        """The part of the grid covering box (x0, y0, x1, y1), a cell more on each side."""
        i0, j0, i1, j1 = self._cells(box)
        cut = (slice(j0, j1 + 1), slice(i0, i1 + 1))
        return Terrain(self.x0 + i0 * self.step, self.y0 + j0 * self.step, self.step, self.z[cut].copy(),
                       None if self.water is None else self.water[cut].copy())

    def triangles(self, box: Sequence[float]) -> tuple:
        """The cells meeting box as triangles (M, 3, 3), two a cell, and their kinds (water when two of its corners are)."""
        i0, j0, i1, j1 = self._cells(box)
        if i1 <= i0 or j1 <= j0:
            return np.zeros((0, 3, 3)), np.zeros(0, dtype=np.uint8)
        xs = self.x0 + np.arange(i0, i1 + 1) * self.step
        ys = self.y0 + np.arange(j0, j1 + 1) * self.step
        z = self.z[j0:j1 + 1, i0:i1 + 1].astype(np.float64)
        X, Y = np.meshgrid(xs, ys)
        P = np.stack([X, Y, z], -1)
        a, b, c, d = P[:-1, :-1], P[:-1, 1:], P[1:, 1:], P[1:, :-1]
        tris = np.concatenate([np.stack([a, b, c], -2).reshape(-1, 3, 3), np.stack([a, c, d], -2).reshape(-1, 3, 3)])
        kinds = np.full(len(tris), GROUND, dtype=np.uint8)
        if self.water is not None:
            w = self.water[j0:j1 + 1, i0:i1 + 1].astype(np.int8)
            wa, wb, wc, wd = w[:-1, :-1], w[:-1, 1:], w[1:, 1:], w[1:, :-1]
            wet = np.concatenate([(wa + wb + wc).ravel(), (wa + wc + wd).ravel()]) >= 2
            kinds[wet] = WATER
        return tris, kinds

    def _cells(self, box: Sequence[float]) -> tuple:
        x0, y0, x1, y1 = box
        ny, nx = self.z.shape
        i0 = int(np.clip(math.floor((x0 - self.x0) / self.step) - 1, 0, nx - 1))
        i1 = int(np.clip(math.ceil((x1 - self.x0) / self.step) + 1, 0, nx - 1))
        j0 = int(np.clip(math.floor((y0 - self.y0) / self.step) - 1, 0, ny - 1))
        j1 = int(np.clip(math.ceil((y1 - self.y0) / self.step) + 1, 0, ny - 1))
        return i0, j0, i1, j1


def flat_terrain(box: Sequence[float], height: float = 0.0, step: float = 5.0) -> Terrain:
    """Flat ground over box and the largest margin (no DEM: 「平らな地面で計算」)."""
    x0, y0, x1, y1 = box
    pad = MAX_MARGIN + 2 * step
    nx = int(math.ceil((x1 - x0 + 2 * pad) / step)) + 1
    ny = int(math.ceil((y1 - y0 + 2 * pad) / step)) + 1
    return Terrain(x0 - pad, y0 - pad, step, np.full((ny, nx), float(height), dtype=np.float32))


@dataclass
class Scene:
    """What is imaged: the area (x0, y0, x1, y1 m), the ground, and the buildings' faces as triangles (N, 3, 3) with their kinds."""
    box: tuple
    terrain: Terrain
    tris: np.ndarray = field(default_factory=lambda: np.zeros((0, 3, 3)))
    kinds: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.uint8))
    #: No DEM: the ground was taken flat.
    flat: bool = False


# ---- the plan: the slant grid and the tiles ---------------------------------------------------------

@dataclass
class Slant:
    """The slant grid: range r (m, from the plane square to the look through the origin) and azimuth a, r0 + i·dr, a0 + j·da."""
    r0: float
    dr: float
    a0: float
    da: float
    nr: int
    na: int

    def to_json(self) -> dict:
        return {"r0": self.r0, "dr": self.dr, "a0": self.a0, "da": self.da, "nr": self.nr, "na": self.na}

    @staticmethod
    def from_json(value: Any) -> "Slant":
        try:
            s = Slant(float(value["r0"]), float(value["dr"]), float(value["a0"]), float(value["da"]), int(value["nr"]), int(value["na"]))
        except (KeyError, TypeError, ValueError):
            raise SarSimError("スラントの格子が読み込み不可") from None
        if not (s.dr > 0 and s.da > 0 and 0 < s.nr <= 200_000 and 0 < s.na <= 200_000 and math.isfinite(s.r0) and math.isfinite(s.a0)):
            raise SarSimError("スラントの格子が読み込み不可")
        return s


@dataclass
class Plan:
    """How a scene is computed: the look, the options, the slant grid, the tiles (x0, y0, x1, y1) and their margin (m)."""
    look: Look
    options: Options
    slant: Slant
    tiles: list
    margin: float
    #: Pixels on the map, and the triangles of the buildings and the ground.
    pixels: int
    triangles: int

    def seconds(self) -> float:
        """The time the tiles take on one PC (s), as measured on the Shinjuku prototype (`estimate`)."""
        return estimate_seconds(self.pixels, self.options, self.look, len(self.tiles), self.margin)

    def memory_mb(self) -> float:
        """The memory the run holds about (MB): a tile's work, the slant sums and the map's layers."""
        slant = self.slant.nr * self.slant.na * 4 * len(_PART_ARRAYS)
        picture = self.pixels * 4 * (len(LAYERS) + 3)
        return (slant + picture) / 1e6 + 600 * (self.options.rays() / 3) ** 2


def estimate_seconds(pixels: int, options: Options, look: Look, tiles: int, margin: float) -> float:
    """
    Seconds on one core: first hits about ∝ first rays, later bounces ∝ the
    bounce rays and the number of bounces (each about half the one before),
    the tiles' margins a little more (measured: Shinjuku 900 m, 1 m, 標準, 3
    bounces ≈ 80 s on the prototype).
    """
    k = options.rays()
    first = 1.1e-6 * k * k
    later = 2.2e-5 * (k / SUB) ** 2 * sum(0.5 ** b for b in range(max(0, options.bounces - 1)))
    edge = (1 + VIEW_PAD / TILE) ** 2
    return pixels * (first * edge + later) / max(math.cos(math.radians(look.incidence)), 0.3) * 0.82 + tiles * 0.5


def plan(scene: Scene, look: Look, options: Options) -> Plan:
    """The slant grid over the scene's area and its tiles."""
    check_look(look)
    x0, y0, x1, y1 = (float(v) for v in scene.box)
    if not (x1 > x0 and y1 > y0):
        raise SarSimError("範囲が空")
    res = options.resolution
    l, az, _ = look.vectors()
    low, high = _heights(scene)
    th = math.radians(look.incidence)
    # What can hide a point is up to (high − low)·tanθ towards the satellite; a mirror ray is followed BOUNCE_REACH at least.
    margin = float(min(MAX_MARGIN, max(BOUNCE_REACH, (high - low) * math.tan(th) + 2 * res + 10)))
    corners = np.array([[x, y, z] for x in (x0, x1) for y in (y0, y1) for z in (low, high)])
    r = -(corners @ l)
    a = corners @ az
    dr, da = res * math.sin(th), res
    # A later bounce comes back from farther (its path is longer): room for it beyond the far edge.
    r0 = math.floor((r.min() - 2 * res) / dr) * dr
    r1 = r.max() + margin + 2 * res
    a0 = math.floor((a.min() - margin / 2) / da) * da
    a1 = a.max() + margin / 2
    slant = Slant(r0, dr, a0, da, int(math.ceil((r1 - r0) / dr)) + 1, int(math.ceil((a1 - a0) / da)) + 1)
    nx, ny = max(1, int(math.ceil((x1 - x0) / TILE))), max(1, int(math.ceil((y1 - y0) / TILE)))
    tiles = [(x0 + (x1 - x0) * i / nx, y0 + (y1 - y0) * j / ny, x0 + (x1 - x0) * (i + 1) / nx, y0 + (y1 - y0) * (j + 1) / ny)
             for j in range(ny) for i in range(nx)]
    pixels = int(math.ceil((x1 - x0) / res)) * int(math.ceil((y1 - y0) / res))
    t = scene.terrain
    ground = int(((x1 - x0 + 2 * margin) / t.step) * ((y1 - y0 + 2 * margin) / t.step) * 2)
    return Plan(look, options, slant, tiles, margin, pixels, int(len(scene.tris)) + ground)


def _heights(scene: Scene) -> tuple:
    x0, y0, x1, y1 = scene.box
    pad = MAX_MARGIN
    g = scene.terrain.patch((x0 - pad, y0 - pad, x1 + pad, y1 + pad)).z
    low, high = float(np.nanmin(g)), float(np.nanmax(g))
    if len(scene.tris):
        high = max(high, float(scene.tris[:, :, 2].max()))
    return low, high


# ---- a tile's job ---------------------------------------------------------------------------------

@dataclass
class TileJob:
    """One tile to compute: its core (whose first hits it counts), the faces of the core and its margin, the ground there."""
    look: Look
    options: Options
    slant: Slant
    core: tuple
    margin: float
    tris: np.ndarray
    kinds: np.ndarray
    ground: Terrain
    #: The tile's number (1 …) and how many there are, for messages.
    number: int = 1
    count: int = 1


def tile_job(scene: Scene, plan_: Plan, k: int) -> TileJob:
    """The k-th tile of the plan with its faces (as float32: the same on this PC and on the server)."""
    core = tuple(float(v) for v in plan_.tiles[k])
    m = plan_.margin
    reach = (core[0] - m, core[1] - m, core[2] + m, core[3] + m)
    tris = scene.tris
    if len(tris):
        lo, hi = tris.min(1), tris.max(1)
        near = (hi[:, 0] >= reach[0]) & (lo[:, 0] <= reach[2]) & (hi[:, 1] >= reach[1]) & (lo[:, 1] <= reach[3])
        tris, kinds = tris[near], scene.kinds[near]
    else:
        kinds = scene.kinds[:0]
    ground, ground_kinds = scene.terrain.triangles(reach)
    all_tris = np.concatenate([np.asarray(tris, dtype=np.float64).reshape(-1, 3, 3), ground]).astype(np.float32)
    all_kinds = np.concatenate([np.asarray(kinds, dtype=np.uint8), ground_kinds])
    patch = scene.terrain.patch(reach)
    patch = Terrain(patch.x0, patch.y0, patch.step, patch.z.astype(np.float32))
    return TileJob(plan_.look, plan_.options, plan_.slant, core, m, all_tris, all_kinds, patch, k + 1, len(plan_.tiles))


@dataclass
class Part:
    """A tile's sums on a window of the slant grid starting at (i0, j0): arrays named as _PART_ARRAYS, float32."""
    i0: int
    j0: int
    arrays: dict
    #: Rays traced and seconds taken (said in the log).
    rays: int = 0
    seconds: float = 0.0


def _normals(tris: np.ndarray) -> np.ndarray:
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    return n / np.maximum(np.linalg.norm(n, axis=1), 1e-12)[:, None]


def _materials(kinds: np.ndarray, options: Options) -> tuple:
    names = [_KIND_MATERIAL[k] for k in KINDS]
    kd = np.array([options.materials[n].diffuse for n in names])[kinds]
    ks = np.array([options.materials[n].mirror for n in names])[kinds]
    beta = np.radians(np.array([options.materials[n].spread for n in names]))[kinds]
    return kd, ks, beta


def run_tile(job: TileJob, progress: Optional[Callable[[float, str], None]] = None,
             cancelled: Optional[Callable[[], bool]] = None) -> Part:
    """A tile's returns on the slant grid (`progress(fraction, text)`; Cancelled when `cancelled()` says so)."""
    say = progress or (lambda _f, _t: None)
    stop = cancelled or (lambda: False)
    started = time.perf_counter()
    look, opt = job.look, job.options
    l, az, ev = look.vectors()
    res, k = opt.resolution, opt.rays()
    delta = res / k
    # About the tile's middle, so float32 keeps millimetres.
    org = np.array([(job.core[0] + job.core[2]) / 2, (job.core[1] + job.core[3]) / 2, 0.0])
    tris = job.tris.astype(np.float64) - org
    kinds = job.kinds.astype(np.int64)
    ground = Terrain(job.ground.x0 - org[0], job.ground.y0 - org[1], job.ground.step, job.ground.z)
    cx0, cy0, cx1, cy1 = job.core[0] - org[0], job.core[1] - org[1], job.core[2] - org[0], job.core[3] - org[1]
    sums = _Sums(job.slant, float(org @ l), float(org @ az))
    if not len(tris):
        return sums.part(0, time.perf_counter() - started)
    kd, ks, beta = _materials(kinds, opt)
    normals = _normals(tris)
    zlo, zhi = float(tris[:, :, 2].min()), float(tris[:, :, 2].max())

    # 1. First hits: the depth buffer over the core and a little more (VIEW_PAD), on a grid aligned for every tile.
    pad = VIEW_PAD
    corners = np.array([[x, y, z] for x in (cx0 - pad, cx1 + pad) for y in (cy0 - pad, cy1 + pad) for z in (zlo, zhi)])
    U, V = corners @ az, corners @ ev
    ou, ov = float(org @ az), float(org @ ev)
    u0 = math.floor((U.min() + ou) / delta) * delta - ou
    v0 = math.floor((V.min() + ov) / delta) * delta - ov
    nu, nv = int(math.ceil((U.max() - u0) / delta)) + 1, int(math.ceil((V.max() - v0) / delta)) + 1
    say(0.02, f"区画 {job.number}/{job.count}: 1 回目の当たり")
    first, wbuf = _first_hits(tris, l, az, ev, u0, v0, nu, nv, delta, stop)
    iv, iu = np.nonzero(first >= 0)
    t1 = first[iv, iu]
    P = (u0 + (iu + 0.5) * delta)[:, None] * az + (v0 + (iv + 0.5) * delta)[:, None] * ev + wbuf[iv, iu][:, None] * l
    inside = (P[:, 0] >= cx0) & (P[:, 0] < cx1) & (P[:, 1] >= cy0) & (P[:, 1] < cy1)
    P, t1, iu, iv = P[inside], t1[inside], iu[inside], iv[inside]
    rays = int(len(P))
    w1 = 1.0 / (k * k)
    n1 = normals[t1].copy()
    n1[(n1 @ l) < 0] *= -1
    cos_loc = np.clip(n1 @ l, 0, 1)
    m1 = -l - 2 * (n1 @ -l)[:, None] * n1
    gam = np.arccos(np.clip(m1 @ l, -1, 1))
    r1, u1 = -(P @ l), P @ az
    sums.put("diffuse", r1, u1, w1 * kd[t1] * cos_loc)
    sums.put("specular", r1, u1, w1 * ks[t1] * np.exp(-(gam / beta[t1]) ** 2) * MIRROR_GAIN)
    sums.put("rays", r1, u1, np.ones(len(P)))
    sums.height(r1, u1, P[:, 2] - ground.at(P[:, 0], P[:, 1]))
    say(0.15, f"区画 {job.number}/{job.count}: 2 回目以降の反射")

    # 2. Later bounces: from one first hit in SUB × SUB (on the aligned grid: the same ones whichever tile), weighted SUB².
    if opt.bounces >= 2 and len(P):
        grid = _Grid(tris)
        pick = ((iu + int(round(ou / delta))) % SUB == 0) & ((iv + int(round(ov / delta))) % SUB == 0)
        O, D = P[pick], m1[pick]
        weight = w1 * SUB * SUB * ks[t1[pick]]
        path, ufirst = r1[pick], u1[pick]
        least = LEAST_WEIGHT * w1 * SUB * SUB
        reach = max(job.margin, 1.0)
        for b in range(2, opt.bounces + 1):
            keep = weight > least
            O, D, weight, path, ufirst = O[keep], D[keep], weight[keep], path[keep], ufirst[keep]
            if not len(O):
                break
            rays += len(O)
            T, TRI = grid.trace(O, D, reach, stop)
            hit = TRI >= 0
            O, D, weight, path, ufirst, T, TRI = O[hit], D[hit], weight[hit], path[hit], ufirst[hit], T[hit], TRI[hit]
            Pk = O + D * T[:, None]
            path = path + T
            nk = normals[TRI].copy()
            nk[np.einsum("ij,ij->i", nk, D) > 0] *= -1
            mk = D - 2 * np.einsum("ij,ij->i", nk, D)[:, None] * nk
            seen = _seen(Pk, l, az, ev, u0, v0, nu, nv, delta, wbuf, (cx0 - pad, cy0 - pad, cx1 + pad, cy1 + pad), grid, zhi, stop)
            gk = np.arccos(np.clip(mk @ l, -1, 1))
            back = weight * (ks[TRI] * np.exp(-(gk / beta[TRI]) ** 2) * MIRROR_GAIN + kd[TRI] * np.clip(nk @ l, 0, 1) * LATER_DIFFUSE)
            rk = (path - (Pk @ l)) / 2
            uk = (ufirst + Pk @ az) / 2
            sums.put("double" if b == 2 else "multi", rk, uk, back * seen)
            O, D, weight = Pk, mk, weight * ks[TRI]
            say(0.15 + 0.85 * (b - 1) / max(1, opt.bounces - 1), f"区画 {job.number}/{job.count}: {b} 回目の反射")
    say(1.0, f"区画 {job.number}/{job.count}: 終わり")
    return sums.part(rays, time.perf_counter() - started)


def _seen(Pk, l, az, ev, u0, v0, nu, nv, delta, wbuf, view, grid: "_Grid", top: float, stop) -> np.ndarray:
    """Whether the satellite sees each point: the depth buffer within view, else a ray back towards it."""
    pu = np.floor((Pk @ az - u0) / delta).astype(np.int64)
    pv = np.floor((Pk @ ev - v0) / delta).astype(np.int64)
    within = ((Pk[:, 0] >= view[0]) & (Pk[:, 0] < view[2]) & (Pk[:, 1] >= view[1]) & (Pk[:, 1] < view[3])
              & (pu >= 0) & (pu < nu) & (pv >= 0) & (pv < nv))
    seen = np.zeros(len(Pk), dtype=bool)
    if within.any():
        w = wbuf[pv[within], pu[within]]
        seen[within] = w <= (Pk[within] @ l) + 0.3
    out = np.nonzero(~within)[0]
    if len(out):
        up = max(1.0, (top - float(Pk[out, 2].min())) / max(l[2], 0.05) + 1.0)
        _, tri = grid.trace(Pk[out] + l * 0.05, np.broadcast_to(l, (len(out), 3)).copy(), up, stop)
        seen[out] = tri < 0
    return seen


class _Sums:
    """A tile's returns gathered by slant pixel (the tile's ranges and azimuths are about its middle: add org·l, org·az)."""

    def __init__(self, slant: Slant, ol: float, oa: float):
        self.slant = slant
        self.ol, self.oa = ol, oa
        self.items: dict = {name: [] for name in _SUMS}
        self.heights: list = []

    def _index(self, r, u):
        s = self.slant
        i = np.floor((r - self.ol - s.r0) / s.dr).astype(np.int64)
        j = np.floor((u + self.oa - s.a0) / s.da).astype(np.int64)
        ok = (i >= 0) & (i < s.nr) & (j >= 0) & (j < s.na)
        return i[ok], j[ok], ok

    def put(self, name: str, r, u, value) -> None:
        i, j, ok = self._index(r, u)
        self.items[name].append((i, j, np.asarray(value, dtype=np.float64)[ok]))

    def height(self, r, u, h) -> None:
        i, j, ok = self._index(r, u)
        self.heights.append((i, j, h[ok]))

    def part(self, rays: int, seconds: float) -> Part:
        every = [x for name in _SUMS for x in self.items[name]] + self.heights
        every = [x for x in every if len(x[0])]
        if not every:
            return Part(0, 0, {name: np.zeros((0, 0), dtype=np.float32) for name in _PART_ARRAYS}, rays, seconds)
        i0 = min(int(x[0].min()) for x in every)
        i1 = max(int(x[0].max()) for x in every) + 1
        j0 = min(int(x[1].min()) for x in every)
        j1 = max(int(x[1].max()) for x in every) + 1
        h, w = i1 - i0, j1 - j0
        arrays = {}
        for name in _SUMS:
            total = np.zeros(h * w)
            for i, j, v in self.items[name]:
                total += np.bincount((i - i0) * w + (j - j0), weights=v, minlength=h * w)
            arrays[name] = total.reshape(h, w).astype(np.float32)
        hmax = np.full(h * w, -np.inf)
        hmin = np.full(h * w, np.inf)
        for i, j, v in self.heights:
            flat = (i - i0) * w + (j - j0)
            np.maximum.at(hmax, flat, v)
            np.minimum.at(hmin, flat, v)
        arrays["hmax"] = hmax.reshape(h, w).astype(np.float32)
        arrays["hmin"] = hmin.reshape(h, w).astype(np.float32)
        return Part(i0, j0, arrays, rays, seconds)


# ---- the depth buffer -----------------------------------------------------------------------------

def _first_hits(tris, l, az, ev, u0, v0, nu, nv, delta, stop, budget: int = 1 << 21) -> tuple:
    """For each sample (u, v) of the plane square to the look: the triangle nearest to the satellite (−1: none) and its w."""
    X = (tris @ az - u0) / delta
    Y = (tris @ ev - v0) / delta
    W = tris @ l
    best_w = np.full(nu * nv, -np.inf)
    best_t = np.full(nu * nv, -1, dtype=np.int64)
    xmin, xmax, ymin, ymax = X.min(1), X.max(1), Y.min(1), Y.max(1)
    den = (Y[:, 1] - Y[:, 2]) * (X[:, 0] - X[:, 2]) + (X[:, 2] - X[:, 1]) * (Y[:, 0] - Y[:, 2])
    x0 = np.clip(np.ceil(xmin - 0.5), 0, nu - 1).astype(np.int64)
    x1 = np.clip(np.floor(xmax - 0.5), 0, nu - 1).astype(np.int64)
    y0 = np.clip(np.ceil(ymin - 0.5), 0, nv - 1).astype(np.int64)
    y1 = np.clip(np.floor(ymax - 0.5), 0, nv - 1).astype(np.int64)
    ok = (np.abs(den) > 1e-12) & (x1 >= x0) & (y1 >= y0) & (xmax >= 0) & (ymax >= 0) & (xmin < nu) & (ymin < nv)
    idx = np.nonzero(ok)[0]
    side = np.maximum(x1 - x0 + 1, y1 - y0 + 1)[idx]
    order = np.argsort(side, kind="stable")
    idx, side = idx[order], side[order]
    start = 0
    while start < len(idx):
        if stop():
            raise Cancelled()
        end = min(len(idx), start + max(1, budget // int(side[start]) ** 2))
        while end - start > 1 and (end - start) * int(side[end - 1]) ** 2 > budget:
            end = start + max(1, (end - start) // 2)
        g = idx[start:end]
        s = int(side[end - 1])
        start = end
        ox = x0[g][:, None, None] + np.arange(s)[None, None, :]
        oy = y0[g][:, None, None] + np.arange(s)[None, :, None]
        px, py = ox + 0.5, oy + 0.5
        Xg, Yg = X[g], Y[g]
        d = den[g][:, None, None]
        dx2, dy2 = px - Xg[:, 2, None, None], py - Yg[:, 2, None, None]
        b0 = ((Yg[:, 1] - Yg[:, 2])[:, None, None] * dx2 + (Xg[:, 2] - Xg[:, 1])[:, None, None] * dy2) / d
        b1 = ((Yg[:, 2] - Yg[:, 0])[:, None, None] * dx2 + (Xg[:, 0] - Xg[:, 2])[:, None, None] * dy2) / d
        b2 = 1 - b0 - b1
        m = (b0 >= -1e-6) & (b1 >= -1e-6) & (b2 >= -1e-6) & (ox <= x1[g][:, None, None]) & (oy <= y1[g][:, None, None])
        if not m.any():
            continue
        Wg = W[g]
        w = (b0 * Wg[:, 0, None, None] + b1 * Wg[:, 1, None, None] + b2 * Wg[:, 2, None, None])[m]
        pix = (oy * nu + ox)[m]
        t = np.broadcast_to(g[:, None, None], m.shape)[m]
        # The nearest of this group at each sample, then against what is there.
        o = np.lexsort((-w, pix))
        pix, w, t = pix[o], w[o], t[o]
        f = np.ones(len(pix), dtype=bool)
        f[1:] = pix[1:] != pix[:-1]
        pix, w, t = pix[f], w[f], t[f]
        better = w > best_w[pix]
        best_w[pix[better]] = w[better]
        best_t[pix[better]] = t[better]
    return best_t.reshape(nv, nu), best_w.reshape(nv, nu)


# ---- rays against the triangles ---------------------------------------------------------------------

class _Grid:
    """The triangles by xy cell (CELL m) with each cell's height range, and the highest point by block (for skipping the open air)."""
    CELL = 4.0
    BLOCK = 4

    def __init__(self, tris: np.ndarray):
        c = self.CELL
        lo, hi = tris.min((0, 1)), tris.max((0, 1))
        self.x0, self.y0 = float(lo[0]) - c, float(lo[1]) - c
        self.nx = int((hi[0] - self.x0) / c) + 2
        self.ny = int((hi[1] - self.y0) / c) + 2
        i0 = ((tris[:, :, 0].min(1) - self.x0) / c).astype(np.int64)
        i1 = ((tris[:, :, 0].max(1) - self.x0) / c).astype(np.int64)
        j0 = ((tris[:, :, 1].min(1) - self.y0) / c).astype(np.int64)
        j1 = ((tris[:, :, 1].max(1) - self.y0) / c).astype(np.int64)
        ni, nj = i1 - i0 + 1, j1 - j0 + 1
        cnt = ni * nj
        rep = np.repeat(np.arange(len(tris)), cnt)
        kk = np.arange(int(cnt.sum())) - np.repeat(np.cumsum(cnt) - cnt, cnt)
        ii = np.repeat(i0, cnt) + kk % np.repeat(ni, cnt)
        jj = np.repeat(j0, cnt) + kk // np.repeat(ni, cnt)
        cell = jj * self.nx + ii
        order = np.argsort(cell, kind="stable")
        self.cell_tris = rep[order]
        self.start = np.concatenate([[0], np.cumsum(np.bincount(cell, minlength=self.nx * self.ny))])
        self.zmax = np.full(self.nx * self.ny, -np.inf)
        self.zmin = np.full(self.nx * self.ny, np.inf)
        np.maximum.at(self.zmax, cell, np.repeat(tris[:, :, 2].max(1), cnt))
        np.minimum.at(self.zmin, cell, np.repeat(tris[:, :, 2].min(1), cnt))
        # float32, component by component (the cross products of numpy were most of the time).
        self.v0x, self.v0y, self.v0z = (tris[:, 0, q].astype(np.float32) for q in range(3))
        e1, e2 = tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
        self.e1x, self.e1y, self.e1z = (e1[:, q].astype(np.float32) for q in range(3))
        self.e2x, self.e2y, self.e2z = (e2[:, q].astype(np.float32) for q in range(3))
        # Blocks of BLOCK × BLOCK cells: the highest point over a block and its neighbours.
        b = self.BLOCK
        bx, by = (self.nx + b - 1) // b, (self.ny + b - 1) // b
        z = np.full((by * b, bx * b), -np.inf)
        z[:self.ny, :self.nx] = self.zmax.reshape(self.ny, self.nx)
        blocks = z.reshape(by, b, bx, b).max((1, 3))
        p = np.pad(blocks, 1, constant_values=-np.inf)
        self.block_top = np.max([p[1 + dy:1 + dy + by, 1 + dx:1 + dx + bx] for dy in (-1, 0, 1) for dx in (-1, 0, 1)], axis=0)
        self.bx, self.by = bx, by

    def trace(self, O: np.ndarray, D: np.ndarray, L: float, stop=lambda: False, chunk: int = 100_000, eps: float = 0.05) -> tuple:
        """The first hit (t, triangle) of each ray O + t·D, eps < t ≤ L (inf, −1: none)."""
        n = len(O)
        T = np.full(n, np.inf)
        TRI = np.full(n, -1, dtype=np.int64)
        for a in range(0, n, chunk):
            if stop():
                raise Cancelled()
            self._chunk(O[a:a + chunk], D[a:a + chunk], L, eps, T, TRI, a)
        return T, TRI

    def _chunk(self, o, d, L, eps, T, TRI, a) -> None:
        c = self.CELL
        cs = c * self.BLOCK
        xmax, ymax = self.x0 + self.nx * c, self.y0 + self.ny * c
        with np.errstate(divide="ignore", invalid="ignore"):
            tx = np.where(d[:, 0] > 0, (xmax - o[:, 0]) / d[:, 0], np.where(d[:, 0] < 0, (self.x0 - o[:, 0]) / d[:, 0], L))
            ty = np.where(d[:, 1] > 0, (ymax - o[:, 1]) / d[:, 1], np.where(d[:, 1] < 0, (self.y0 - o[:, 1]) / d[:, 1], L))
        tend = np.clip(np.minimum(L, np.minimum(tx, ty)), 0, L)
        # Coarse steps: the ray's last step not above every block near it.
        dxy = np.hypot(d[:, 0], d[:, 1])
        cdt = np.minimum(np.where(dxy > 1e-3, cs * 0.5 / np.maximum(dxy, 1e-3), L), cs * 0.5 / np.maximum(np.abs(d[:, 2]), 1e-3))
        steps = int(np.ceil((tend / cdt).max())) + 1 if len(o) else 0
        if steps <= 0:
            return
        tc = np.arange(steps)[None, :] * cdt[:, None]
        x = o[:, 0, None] + d[:, 0, None] * tc
        y = o[:, 1, None] + d[:, 1, None] * tc
        i = np.clip(((x - self.x0) / cs).astype(np.int64), 0, self.bx - 1)
        j = np.clip(((y - self.y0) / cs).astype(np.int64), 0, self.by - 1)
        zr = np.minimum(o[:, 2, None] + d[:, 2, None] * np.maximum(tc - cdt[:, None], 0), o[:, 2, None] + d[:, 2, None] * (tc + cdt[:, None]))
        under = (tc <= tend[:, None]) & (zr <= self.block_top[j, i] + 0.5)
        last = np.where(under.any(1), steps - 1 - np.argmax(under[:, ::-1], axis=1), -1)
        tend = np.where(last >= 0, np.minimum(tend, (last + 1) * cdt), 0.0)
        live = np.nonzero(tend > 0)[0]
        if not len(live):
            return
        o, d, tend, dxy = o[live], d[live], tend[live], dxy[live]
        o32 = [o[:, q].astype(np.float32) for q in range(3)]
        d32 = [d[:, q].astype(np.float32) for q in range(3)]
        dt = np.minimum(c * 0.5 / np.maximum(dxy, 1e-3), c * 0.5 / np.maximum(np.abs(d[:, 2]), 1e-3))
        # Fine steps by cell, rays of about the same length together.
        nst = np.ceil(tend / dt).astype(np.int64) + 1
        order = np.argsort(nst)
        rows, cells = [], []
        budget = 6_000_000
        s0 = 0
        while s0 < len(order):
            s1 = min(len(order), s0 + max(1, budget // max(1, int(nst[order[s0]]))))
            S = int(nst[order[s1 - 1]])
            s1 = min(s1, s0 + max(1, budget // max(1, S)))
            S = int(nst[order[s1 - 1]])
            sel = order[s0:s1]
            s0 = s1
            t0 = np.arange(S)[None, :] * dt[sel, None]
            valid = t0 <= tend[sel, None]
            oo, dd = o[sel], d[sel]
            za = oo[:, 2, None] + dd[:, 2, None] * t0
            zb = za + dd[:, 2, None] * dt[sel, None]
            zlo, zhi = np.minimum(za, zb), np.maximum(za, zb)
            for frac in (0.0, 0.5):
                tt = t0 + frac * dt[sel, None]
                xi = ((oo[:, 0, None] + dd[:, 0, None] * tt - self.x0) / c).astype(np.int64)
                yj = ((oo[:, 1, None] + dd[:, 1, None] * tt - self.y0) / c).astype(np.int64)
                inside = valid & (xi >= 0) & (xi < self.nx) & (yj >= 0) & (yj < self.ny)
                cid = np.where(inside, yj * self.nx + xi, 0)
                keep = inside & (zlo <= self.zmax[cid] + 0.01) & (zhi >= self.zmin[cid] - 0.01)
                r, s = np.nonzero(keep)
                rows.append(sel[r])
                cells.append(cid[r, s])
        r = np.concatenate(rows)
        cc = np.concatenate(cells)
        if not len(r):
            return
        ncell = self.nx * self.ny
        key = np.unique(r.astype(np.int64) * ncell + cc)
        r, cc = key // ncell, key % ncell
        cnt = self.start[cc + 1] - self.start[cc]
        cum = np.cumsum(cnt)
        piece = 4_000_000
        lo = 0
        while lo < len(r):
            hi = max(int(np.searchsorted(cum, cum[lo] - cnt[lo] + piece, side="right")), lo + 1)
            rr, ccc, cn = r[lo:hi], cc[lo:hi], cnt[lo:hi]
            lo = hi
            total = int(cn.sum())
            if total == 0:
                continue
            ray = np.repeat(rr, cn)
            off = np.arange(total) - np.repeat(np.cumsum(cn) - cn, cn)
            tri = self.cell_tris[np.repeat(self.start[ccc], cn) + off]
            # Möller–Trumbore.
            dx, dy, dz = d32[0][ray], d32[1][ray], d32[2][ray]
            ax, ay, az_ = self.e1x[tri], self.e1y[tri], self.e1z[tri]
            bx, by, bz = self.e2x[tri], self.e2y[tri], self.e2z[tri]
            px, py, pz = dy * bz - dz * by, dz * bx - dx * bz, dx * by - dy * bx
            det = ax * px + ay * py + az_ * pz
            ok = np.abs(det) > 1e-9
            inv = 1.0 / np.where(ok, det, 1.0)
            sx, sy, sz = o32[0][ray] - self.v0x[tri], o32[1][ray] - self.v0y[tri], o32[2][ray] - self.v0z[tri]
            uu = (sx * px + sy * py + sz * pz) * inv
            qx, qy, qz = sy * az_ - sz * ay, sz * ax - sx * az_, sx * ay - sy * ax
            vv = (dx * qx + dy * qy + dz * qz) * inv
            t = (bx * qx + by * qy + bz * qz) * inv
            hit = ok & (uu >= 0) & (vv >= 0) & (uu + vv <= 1) & (t > eps) & (t <= L)
            if not hit.any():
                continue
            ray, tri, t = ray[hit], tri[hit], t[hit].astype(np.float64)
            o2 = np.lexsort((t, ray))
            ray, tri, t = ray[o2], tri[o2], t[o2]
            f = np.ones(len(ray), dtype=bool)
            f[1:] = ray[1:] != ray[:-1]
            g = a + live[ray[f]]
            tri, t = tri[f], t[f]
            better = t < T[g]
            T[g[better]] = t[better]
            TRI[g[better]] = tri[better]


# ---- the whole: the tiles summed, then on the map ---------------------------------------------------

class Total:
    """The tiles' parts summed on the whole slant grid."""

    def __init__(self, slant: Slant):
        self.slant = slant
        shape = (slant.nr, slant.na)
        self.arrays = {name: np.zeros(shape, dtype=np.float32) for name in _SUMS}
        self.arrays["hmax"] = np.full(shape, -np.inf, dtype=np.float32)
        self.arrays["hmin"] = np.full(shape, np.inf, dtype=np.float32)
        self.rays = 0
        self.seconds = 0.0

    def add(self, part: Part) -> None:
        h, w = part.arrays["rays"].shape
        if h == 0 or w == 0:
            self.rays += part.rays
            self.seconds += part.seconds
            return
        if part.i0 < 0 or part.j0 < 0 or part.i0 + h > self.slant.nr or part.j0 + w > self.slant.na:
            raise SarSimError("区画の結果がスラントの格子の外")
        window = (slice(part.i0, part.i0 + h), slice(part.j0, part.j0 + w))
        for name in _SUMS:
            self.arrays[name][window] += part.arrays[name]
        np.maximum(self.arrays["hmax"][window], part.arrays["hmax"], out=self.arrays["hmax"][window])
        np.minimum(self.arrays["hmin"][window], part.arrays["hmin"], out=self.arrays["hmin"][window])
        self.rays += part.rays
        self.seconds += part.seconds


def run(scene: Scene, plan_: Plan, progress: Optional[Callable[[float, str], None]] = None,
        cancelled: Optional[Callable[[], bool]] = None) -> Total:
    """Every tile on this PC, one after another."""
    total = Total(plan_.slant)
    n = len(plan_.tiles)
    for k in range(n):
        if cancelled is not None and cancelled():
            raise Cancelled()
        job = tile_job(scene, plan_, k)
        part = run_tile(job, (lambda f, text, k=k: progress((k + f) / n, text)) if progress else None, cancelled)
        total.add(part)
    return total


@dataclass
class Picture:
    """The layers on the map: north-up rows, columns from x0, rows from y1 down, `resolution` m a pixel. Returns as linear power, masks 0/1."""
    x0: float
    y1: float
    resolution: float
    layers: dict


def picture(scene: Scene, plan_: Plan, total: Total, seed: int = 0) -> Picture:
    """The slant sums placed on the map through the ground's heights (as a terrain-corrected image)."""
    x0, y0, x1, y1 = scene.box
    res = plan_.options.resolution
    nx, ny = int(math.ceil((x1 - x0) / res)), int(math.ceil((y1 - y0) / res))
    l, az, _ = plan_.look.vectors()
    s = plan_.slant
    a = total.arrays
    # 影: no first hit; a slant pixel between two lit ones in range is not (rays may fall two pixels apart at steep looks).
    lit = a["rays"] > 0
    lit[1:-1] |= lit[:-2] & lit[2:]
    layover = (a["hmax"] - a["hmin"]) > LAYOVER_SPREAD
    layers = {name: np.zeros((ny, nx), dtype=np.float32) for name in LAYERS}
    rng = np.random.default_rng(seed)
    rows = max(1, 2_000_000 // max(nx, 1))
    xs = x0 + (np.arange(nx) + 0.5) * res
    for r0 in range(0, ny, rows):
        r1 = min(ny, r0 + rows)
        ys = y1 - (np.arange(r0, r1) + 0.5) * res
        X, Y = np.meshgrid(xs, ys)
        Z = scene.terrain.at(X, Y)
        r = -(X * l[0] + Y * l[1] + Z * l[2])
        u = X * az[0] + Y * az[1]
        i = np.floor((r - s.r0) / s.dr).astype(np.int64)
        j = np.floor((u - s.a0) / s.da).astype(np.int64)
        ok = (i >= 0) & (i < s.nr) & (j >= 0) & (j < s.na)
        i, j = np.where(ok, i, 0), np.where(ok, j, 0)
        d, sp = a["diffuse"][i, j] * ok, a["specular"][i, j] * ok
        db, mu = a["double"][i, j] * ok, a["multi"][i, j] * ok
        composite = d + sp + db + mu
        if plan_.options.speckle:
            composite = composite * rng.gamma(2.0, 0.5, composite.shape)
        part = slice(r0, r1)
        layers[COMPOSITE][part] = composite
        layers[DIFFUSE][part] = d
        layers[SPECULAR][part] = sp
        layers[DOUBLE][part] = db
        layers[MULTI][part] = mu
        layers[LAYOVER][part] = layover[i, j] & ok
        layers[SHADOW][part] = ~lit[i, j] & ok
    return Picture(x0, y1, res, layers)


def simulate(scene: Scene, look: Look, options: Options, progress=None, cancelled=None) -> Picture:
    """The whole on this PC: plan, tiles, map (tests and a quick look)."""
    p = plan(scene, look, options)
    return picture(scene, p, run(scene, p, progress, cancelled))


# ---- files: a tile's job to the server, its part back -----------------------------------------------

#: The most a job or result file may hold once unpacked (bytes).
MAX_UNPACKED = 1_500_000_000
_JOB_ARRAYS = {"tris": (np.float32, 3), "kinds": (np.uint8, 1), "ground": (np.float32, 2)}


def _npy(array: np.ndarray) -> bytes:
    out = io.BytesIO()
    np.save(out, np.ascontiguousarray(array), allow_pickle=False)
    return out.getvalue()


def _read_zip(data: bytes, what: str) -> dict:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        infos = z.infolist()
    except (zipfile.BadZipFile, OSError, ValueError):
        raise SarSimError(f"{what}が zip 以外") from None
    if len(infos) > 32 or sum(i.file_size for i in infos) > MAX_UNPACKED:
        raise SarSimError(f"{what}が過大")
    out = {}
    for info in infos:
        name = info.filename
        try:
            raw = z.read(info)
        except (zipfile.BadZipFile, OSError, ValueError, RuntimeError):
            raise SarSimError(f"{what}の「{name}」が読み込み不可") from None
        if name.endswith(".json"):
            try:
                out[name] = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                raise SarSimError(f"{what}の「{name}」が読み込み不可") from None
        elif name.endswith(".npy"):
            try:
                out[name] = np.load(io.BytesIO(raw), allow_pickle=False)
            except (ValueError, OSError):
                raise SarSimError(f"{what}の「{name}」が読み込み不可") from None
    return out


def _zip(entries: dict) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for name, value in entries.items():
            z.writestr(name, json.dumps(value, ensure_ascii=False) if name.endswith(".json") else _npy(value))
    return out.getvalue()


def pack_job(job: TileJob) -> bytes:
    """A tile's job as a .zip (job.json and .npy arrays, no pickles) for the server's web tool."""
    head = {"version": VERSION, "look": [job.look.incidence, job.look.toward], "options": job.options.to_json(),
            "slant": job.slant.to_json(), "core": list(job.core), "margin": job.margin, "number": job.number, "count": job.count,
            "ground": [job.ground.x0, job.ground.y0, job.ground.step]}
    return _zip({"job.json": head, "tris.npy": job.tris.astype(np.float32), "kinds.npy": job.kinds.astype(np.uint8),
                 "ground.npy": job.ground.z.astype(np.float32)})


def unpack_job(data: bytes) -> TileJob:
    """A job from pack_job's file; SarSimError when it is not one this version reads."""
    files = _read_zip(data, "ジョブのファイル")
    head = files.get("job.json")
    if not isinstance(head, dict):
        raise SarSimError("ジョブのファイルに job.json なし")
    if head.get("version") != VERSION:
        raise SarSimError(f"ジョブの版 {head.get('version')} はこの計算（版 {VERSION}）では読み込み不可。サーバーの Web ツールと MIKAGE の版を合わせる")
    arrays = {}
    for name, (dtype, ndim) in _JOB_ARRAYS.items():
        a = files.get(f"{name}.npy")
        if not isinstance(a, np.ndarray) or a.dtype != dtype or a.ndim != ndim:
            raise SarSimError(f"ジョブのファイルの {name} が読み込み不可")
        arrays[name] = a
    tris, kinds, ground = arrays["tris"], arrays["kinds"], arrays["ground"]
    if tris.shape[1:] != (3, 3) or len(kinds) != len(tris) or (len(kinds) and int(kinds.max()) > max(KINDS)):
        raise SarSimError("ジョブのファイルの面が読み込み不可")
    if not np.isfinite(tris).all() or ground.size == 0 or not np.isfinite(ground).all():
        raise SarSimError("ジョブのファイルに数でない値がある")
    try:
        look = Look(float(head["look"][0]), float(head["look"][1]))
        core = tuple(float(v) for v in head["core"])
        margin = float(head["margin"])
        gx, gy, gstep = (float(v) for v in head["ground"])
        number, count = int(head.get("number", 1)), int(head.get("count", 1))
    except (KeyError, TypeError, ValueError, IndexError):
        raise SarSimError("ジョブのファイルの条件が読み込み不可") from None
    check_look(look)
    if len(core) != 4 or not (core[2] > core[0] and core[3] > core[1]) or not 0 <= margin <= MAX_MARGIN or not gstep > 0:
        raise SarSimError("ジョブのファイルの区画が読み込み不可")
    return TileJob(look, Options.from_json(head.get("options")), Slant.from_json(head.get("slant")), core, margin,
                   tris, kinds, Terrain(gx, gy, gstep, ground), number, count)


def pack_part(part: Part) -> bytes:
    head = {"version": VERSION, "i0": part.i0, "j0": part.j0, "rays": part.rays, "seconds": round(part.seconds, 3)}
    return _zip({"part.json": head, **{f"{name}.npy": part.arrays[name].astype(np.float32) for name in _PART_ARRAYS}})


def unpack_part(data: bytes, slant: Slant) -> Part:
    """A tile's result from the server; SarSimError when it is not one that fits `slant`."""
    files = _read_zip(data, "結果のファイル")
    head = files.get("part.json")
    if not isinstance(head, dict):
        raise SarSimError("結果のファイルに part.json なし")
    if head.get("version") != VERSION:
        raise SarSimError(f"サーバーの計算の版（{head.get('version')}）が MIKAGE（{VERSION}）と違う。Web ツールを公開し直す")
    try:
        i0, j0, rays, seconds = int(head["i0"]), int(head["j0"]), int(head.get("rays", 0)), float(head.get("seconds", 0))
    except (KeyError, TypeError, ValueError):
        raise SarSimError("結果のファイルが読み込み不可") from None
    arrays = {}
    shape = None
    for name in _PART_ARRAYS:
        a = files.get(f"{name}.npy")
        if not isinstance(a, np.ndarray) or a.dtype != np.float32 or a.ndim != 2 or (shape is not None and a.shape != shape):
            raise SarSimError("結果のファイルの配列が読み込み不可")
        shape = a.shape
        arrays[name] = a
    h, w = shape
    if h and w and (i0 < 0 or j0 < 0 or i0 + h > slant.nr or j0 + w > slant.na):
        raise SarSimError("結果がスラントの格子の外")
    if any(not np.isfinite(arrays[n]).all() for n in _SUMS):
        raise SarSimError("結果に数でない値がある")
    return Part(i0, j0, arrays, rays, seconds)


def serve(job_path: str, out_path: str, progress: Optional[Callable[[float, str], None]] = None,
          cancelled: Optional[Callable[[], bool]] = None) -> Part:
    """The server's work (tools/arcgis/sar_sim/): a job file in, its result file out."""
    with open(job_path, "rb") as f:
        job = unpack_job(f.read())
    part = run_tile(job, progress, cancelled)
    with open(out_path, "wb") as f:
        f.write(pack_part(part))
    return part


def sample_job() -> bytes:
    """A small job (a 30 m box on flat ground) to run the web tool once in ArcGIS Pro before sharing it."""
    box = (-60.0, -60.0, 60.0, 60.0)
    scene = Scene(box, flat_terrain(box), *box_building(-10, -10, 10, 10, 0, 30))
    p = plan(scene, Look(35.0, 90.0), Options(resolution=2.0))
    return pack_job(tile_job(scene, p, 0))


def box_building(x0: float, y0: float, x1: float, y1: float, z0: float, z1: float) -> tuple:
    """A box's faces (walls and a roof) as triangles and kinds: for tests and the sample job."""
    a, b, c, d = (x0, y0), (x1, y0), (x1, y1), (x0, y1)
    tris, kinds = [], []
    for p, q in ((a, b), (b, c), (c, d), (d, a)):
        tris += [[(*p, z0), (*q, z0), (*q, z1)], [(*p, z0), (*q, z1), (*p, z1)]]
        kinds += [WALL, WALL]
    tris += [[(*a, z1), (*b, z1), (*c, z1)], [(*a, z1), (*c, z1), (*d, z1)]]
    kinds += [ROOF, ROOF]
    return np.array(tris, dtype=np.float64), np.array(kinds, dtype=np.uint8)


if __name__ == "__main__":  # pragma: no cover (python sar_sim.py sample.zip: the sample job for ArcGIS Pro)
    import sys

    with open(sys.argv[1] if len(sys.argv) > 1 else "sar_sim_sample.zip", "wb") as f:
        f.write(sample_job())
