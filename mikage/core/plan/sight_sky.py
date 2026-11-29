"""
見通しの窓を建物から作る (tsudo, 2026-11-29: 「すべて作業して」; the 見通し
design's steps 3 and 4): the sky seen from a point among buildings, their
footprints raised to their heights (平面形と高さ, TBL_BUILDING_FOOTPRINT) or
their own 3D faces (マルチパッチ, TBL_BUILDING_3D), as cells of AZ_STEP ×
EL_STEP degrees (天空図). A cell is seen when the line from the point in its
middle direction meets no face.

Looking through an opening (口: a line on a wall, its bottom and top), the
line must leave through it, and the faces of the opening's own building count
only beyond it (an L-shaped building's other wing). Without an opening, its
own faces count as any other's: an LOD3 building's holes (its doors and
windows) let the lines through, an LOD1 box lets none.

Metres in a local frame: x east, y north, z up from the ground at the point.
A face is a flat polygon (its outer ring and holes); the plain Python and
numpy here know no Esri (sight_data.py reads the tables into faces).

SAR's overlap (重なり, layover): what else the radar sees at the point's own
range. In the plane of the line of sight and the vertical, the points at the
same range lie on the line square to the line of sight through the point;
the faces it crosses within the mode's resolution, facing the radar, come back
in the same pixel (`overlap`).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence

import numpy as np

AZ_STEP = 1.0
EL_STEP = 0.5
#: The cells: azimuths 0, 1 … 359 and elevations 0.25, 0.75 … 89.75.
AZIMUTHS = np.arange(360) * AZ_STEP
ELEVATIONS = (np.arange(180) + 0.5) * EL_STEP
#: Metres in a degree of latitude, and of longitude at the equator.
M_LAT = 110574.0
M_LON = 111320.0
#: Closer than this (m) to the point, a face is around it: every azimuth is tried against it.
NEAR = 0.5
#: How far (m) along the line of the same range the overlap is looked for, either side of the point.
OVERLAP_LENGTH = 300.0
#: A face is a roof (屋根) when its normal is this close to the vertical, else a wall (壁).
ROOF_NZ = 0.7


@dataclass(eq=False)
class Face:
    """A flat polygon of a building (local metres): its outer ring first, then its holes."""
    rings: list
    building: str = ""
    #: The unit normal (out of the building for walls when known).
    normal: np.ndarray = field(default=None, repr=False)

    def __post_init__(self):
        self.rings = [np.asarray(r, dtype=float).reshape(-1, 3) for r in self.rings if len(r) >= 3]
        if self.normal is None:
            self.normal = newell(self.rings[0]) if self.rings else np.array([0.0, 0.0, 1.0])

    @property
    def roof(self) -> bool:
        return abs(float(self.normal[2])) >= ROOF_NZ

    @property
    def points(self) -> np.ndarray:
        return np.vstack(self.rings) if self.rings else np.zeros((0, 3))


@dataclass(eq=False)
class Building:
    """A building near the point: its faces, its outline on the ground (local x, y) and heights (local z)."""
    id: str
    faces: list
    outline: list
    base: float = 0.0
    top: float = 0.0
    name: str = ""
    #: 1 (a box), 2 (its roof), 3 (its doors and windows); 1 for a footprint raised to its height.
    lod: int = 1
    #: "3d", "numbers" (made from the ledger's roof and heights, core/building_shape.py) or "footprint".
    kind: str = "footprint"
    #: The named areas (TBL_NAMED_AREA's ids) it is linked to and how: ((area id, 所属・隣接・関連), …) (TBL_BUILDING_AREA_LINK).
    areas: tuple = ()


@dataclass(frozen=True)
class OpeningRect:
    """An opening on a wall (local metres): its line on the ground from a to b, its bottom and top (z), the way it faces."""
    a: tuple
    b: tuple
    bottom: float
    top: float
    facing: float
    #: The building it is in ("" not known: the one holding the point, if any).
    building: str = ""

    @property
    def width(self) -> float:
        return math.hypot(self.b[0] - self.a[0], self.b[1] - self.a[1])

    @property
    def middle(self) -> tuple:
        return (self.a[0] + self.b[0]) / 2, (self.a[1] + self.b[1]) / 2

    @property
    def out(self) -> np.ndarray:
        """The horizontal unit vector out of it."""
        f = self.facing * math.pi / 180
        return np.array([math.sin(f), math.cos(f), 0.0])

    def depth_of(self, x: float, y: float) -> float:
        """How far behind it (m, inside: positive) a point on the ground is."""
        m = self.middle
        return -((x - m[0]) * self.out[0] + (y - m[1]) * self.out[1])

    def offset_of(self, x: float, y: float) -> float:
        """How far right of its middle (looking out) a point is (m)."""
        m = self.middle
        f = (self.facing + 90) * math.pi / 180
        return (x - m[0]) * math.sin(f) + (y - m[1]) * math.cos(f)


# --- Geometry ---------------------------------------------------------------------------------


def newell(ring: np.ndarray) -> np.ndarray:
    """The unit normal of a flat ring (Newell's method); up for a degenerate one."""
    p = np.asarray(ring, dtype=float)
    q = np.roll(p, -1, axis=0)
    n = np.array([((p[:, 1] - q[:, 1]) * (p[:, 2] + q[:, 2])).sum(), ((p[:, 2] - q[:, 2]) * (p[:, 0] + q[:, 0])).sum(),
                  ((p[:, 0] - q[:, 0]) * (p[:, 1] + q[:, 1])).sum()])
    length = float(np.linalg.norm(n))
    return n / length if length > 1e-12 else np.array([0.0, 0.0, 1.0])


def local_of(origin: Sequence[float]):
    """lon, lat → x, y (m) about `origin` (lon, lat): plain enough within a few hundred metres."""
    lon0, lat0 = float(origin[0]), float(origin[1])
    kx = M_LON * math.cos(lat0 * math.pi / 180)

    def to_local(lon: float, lat: float) -> tuple[float, float]:
        return (lon - lon0) * kx, (lat - lat0) * M_LAT

    return to_local


def lon_lat_of(origin: Sequence[float], x: float, y: float) -> tuple[float, float]:
    """x, y (m) about `origin` → lon, lat."""
    lon0, lat0 = float(origin[0]), float(origin[1])
    return lon0 + x / (M_LON * math.cos(lat0 * math.pi / 180)), lat0 + y / M_LAT


def inside_rings(px: np.ndarray, py: np.ndarray, rings2d: Sequence[np.ndarray]) -> np.ndarray:
    """Whether each point is inside the rings (even-odd: holes are out)."""
    inside = np.zeros(px.shape, dtype=bool)
    for ring in rings2d:
        x1, y1 = ring[:, 0], ring[:, 1]
        x2, y2 = np.roll(x1, -1), np.roll(y1, -1)
        crosses = (y1[None, :] > py[:, None]) != (y2[None, :] > py[:, None])
        with np.errstate(divide="ignore", invalid="ignore"):
            x_at = x1[None, :] + (py[:, None] - y1[None, :]) * (x2 - x1)[None, :] / (y2 - y1)[None, :]
        inside ^= (np.count_nonzero(crosses & (px[:, None] < x_at), axis=1) % 2).astype(bool)
    return inside


def inside_outline(x: float, y: float, outline: Sequence) -> bool:
    if len(outline) < 3:
        return False
    ring = np.asarray(outline, dtype=float)[:, :2]
    return bool(inside_rings(np.array([x]), np.array([y]), [ring])[0])


def _segment_distance(px: float, py: float, a: np.ndarray, b: np.ndarray) -> float:
    d = b - a
    length = float(d @ d)
    t = 0.0 if length < 1e-12 else max(0.0, min(1.0, float((np.array([px, py]) - a) @ d) / length))
    return float(np.hypot(*(a + t * d - np.array([px, py]))))


def convex_hull(points: Iterable) -> list:
    """The convex hull (x, y) of points, counter-clockwise (an outline for a 3D building)."""
    pts = sorted({(round(float(p[0]), 3), round(float(p[1]), 3)) for p in points})
    if len(pts) < 3:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def box_faces(rings: Sequence[Sequence], bottom: float, top: float, building: str = "") -> list[Face]:
    """A footprint (its outer ring and holes, local x, y) raised from `bottom` to `top`: its walls and a flat roof."""
    faces = []
    clean = []
    for ring in rings:
        pts = [(float(p[0]), float(p[1])) for p in ring]
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts = pts[:-1]
        if len(pts) >= 3:
            clean.append(pts)
    if not clean or top <= bottom:
        return faces
    centre = np.mean(np.asarray(clean[0]), axis=0)
    for ring in clean:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
            if math.hypot(x2 - x1, y2 - y1) < 1e-6:
                continue
            face = Face([[(x1, y1, bottom), (x2, y2, bottom), (x2, y2, top), (x1, y1, top)]], building)
            faces.append(face)
    faces.append(Face([[(x, y, top) for x, y in ring] for ring in clean], building))
    for f in faces:
        orient(f, centre)
    return faces


def orient(face: Face, centre: Sequence[float]) -> None:
    """Turns a wall's normal out of the building (away from its middle on the ground); a roof's up."""
    n = face.normal
    if face.roof:
        if n[2] < 0:
            face.normal = -n
        return
    mid = face.points.mean(axis=0)
    if (mid[0] - centre[0]) * n[0] + (mid[1] - centre[1]) * n[1] < 0:
        face.normal = -n


# --- Casting lines ----------------------------------------------------------------------------


def directions() -> np.ndarray:
    """The unit directions (x east, y north, z up) of every cell's middle: (360, 180, 3)."""
    az = AZIMUTHS[:, None] * math.pi / 180
    el = ELEVATIONS[None, :] * math.pi / 180
    return np.stack(np.broadcast_arrays(np.sin(az) * np.cos(el), np.cos(az) * np.cos(el), np.sin(el)), axis=-1)


@dataclass(eq=False)
class _Prepared:
    face: Face
    normal: np.ndarray
    offset: float
    axes: tuple
    rings2d: list
    #: The azimuth cells to try (None: all).
    cells: Optional[np.ndarray]


def _prepare(face: Face, origin: np.ndarray) -> Optional[_Prepared]:
    if not face.rings:
        return None
    n = face.normal
    drop = int(np.argmax(np.abs(n)))
    axes = tuple(i for i in range(3) if i != drop)
    rings2d = [r[:, axes] for r in face.rings]
    pts = face.points
    rel = pts[:, :2] - origin[:2]
    outer = face.rings[0][:, :2] - origin[:2]
    around = bool(inside_rings(np.array([0.0]), np.array([0.0]), [outer])[0]) if face.roof else False
    if not around:
        ring = np.vstack([outer, outer[:1]])
        around = min(_segment_distance(0.0, 0.0, ring[i], ring[i + 1]) for i in range(len(ring) - 1)) < NEAR
    cells = None
    if not around:
        az = np.degrees(np.arctan2(rel[:, 0], rel[:, 1]))
        spread = (az - az[0] + 540) % 360 - 180
        lo, hi = az[0] + spread.min(), az[0] + spread.max()
        if hi - lo < 180:
            cells = np.arange(int(math.floor(lo)) - 1, int(math.ceil(hi)) + 2) % 360
    return _Prepared(face, n, float(n @ face.rings[0][0]), axes, rings2d, cells)


def _hits(p: _Prepared, origin: np.ndarray, dirs: np.ndarray, beyond: Optional[np.ndarray] = None,
          limit: Optional[np.ndarray] = None) -> np.ndarray:
    """Whether each line from `origin` along `dirs` (n, 3) meets the face (past `beyond`, before `limit`, metres)."""
    denom = dirs @ p.normal
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (p.offset - p.normal @ origin) / denom
    ok = (np.abs(denom) > 1e-12) & (t > 1e-6)
    if beyond is not None:
        ok &= t > beyond + 1e-6
    if limit is not None:
        ok &= t < limit
    if not ok.any():
        return ok
    idx = np.nonzero(ok)[0]
    at = origin + t[idx, None] * dirs[idx]
    inside = inside_rings(at[:, p.axes[0]], at[:, p.axes[1]], p.rings2d)
    out = np.zeros(len(dirs), dtype=bool)
    out[idx[inside]] = True
    return out


def through_opening(opening: OpeningRect, origin: np.ndarray, dirs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Whether each line leaves through the opening, and how far along it (m) it is then."""
    n = opening.out
    a = np.array([opening.a[0], opening.a[1], 0.0])
    b = np.array([opening.b[0], opening.b[1], 0.0])
    denom = dirs @ n
    with np.errstate(divide="ignore", invalid="ignore"):
        t = ((a - origin) @ n) / denom
    ok = (denom > 1e-12) & (t >= -1e-9)
    at = origin + np.where(ok, t, 0.0)[:, None] * dirs
    along = b - a
    length = float(along @ along)
    s = ((at - a) @ along) / length if length > 1e-12 else np.zeros(len(dirs))
    ok &= (s >= -1e-9) & (s <= 1 + 1e-9) & (at[:, 2] >= opening.bottom - 1e-9) & (at[:, 2] <= opening.top + 1e-9)
    return ok, np.where(ok, t, np.inf)


def sky_grid(faces: Sequence[Face], height: float, opening: Optional[OpeningRect] = None, own: str = "") -> np.ndarray:
    """
    The cells seen (360 × 180, True: seen) from the point `height` m above
    the ground at the local origin: through `opening` when given, the faces
    of building `own` then counting only beyond it.
    """
    origin = np.array([0.0, 0.0, float(height)])
    dirs = directions()
    flat = dirs.reshape(-1, 3)
    blocked = np.zeros(len(flat), dtype=bool)
    t_open = None
    if opening is not None:
        ok, t_open = through_opening(opening, origin, flat)
        blocked |= ~ok
    index = np.arange(len(flat)).reshape(360, 180)
    for face in faces:
        p = _prepare(face, origin)
        if p is None:
            continue
        rows = index if p.cells is None else index[p.cells]
        idx = rows.reshape(-1)
        idx = idx[~blocked[idx]]
        if not len(idx):
            continue
        beyond = t_open[idx] if t_open is not None and own and face.building == own else None
        hit = _hits(p, origin, flat[idx], beyond)
        blocked[idx[hit]] = True
    return ~blocked.reshape(360, 180)


def blocked_along(faces: Sequence[Face], start: Sequence[float], azimuth: float, elevation: float, skip: str = "") -> bool:
    """Whether a line from `start` (local metres) toward (azimuth, elevation) meets a face (not of building `skip`)."""
    az, el = azimuth * math.pi / 180, elevation * math.pi / 180
    d = np.array([[math.sin(az) * math.cos(el), math.cos(az) * math.cos(el), math.sin(el)]])
    origin = np.asarray(start, dtype=float)
    for face in faces:
        if skip and face.building == skip:
            continue
        p = _prepare(face, origin)
        if p is not None and _hits(p, origin, d)[0]:
            return True
    return False


def overlap(faces: Sequence[Face], height: float, azimuth: float, elevation: float, resolution: Optional[float] = None,
            length: float = OVERLAP_LENGTH) -> list[str]:
    """
    重なり (SAR's layover): the kinds (「屋根」「壁」) of the faces facing the
    radar that cross the line of the point's own range (square to the line of
    sight, in its vertical plane) within half the resolution either way.
    """
    if elevation <= 0:
        return []
    az, el = azimuth * math.pi / 180, elevation * math.pi / 180
    look = np.array([math.sin(az) * math.cos(el), math.cos(az) * math.cos(el), math.sin(el)])
    square = np.array([-math.sin(az) * math.sin(el), -math.cos(az) * math.sin(el), math.cos(el)])
    half = max(0.5, (resolution or 1.0) / 2)
    point = np.array([0.0, 0.0, float(height)])
    kinds = set()
    for shift in (-half, 0.0, half):
        start = point + shift * look - length * square
        for face in faces:
            if float(face.normal @ look) <= 1e-9 and not face.roof:
                continue
            p = _prepare(face, start)
            if p is None:
                continue
            hit_up = _hits(p, start, square[None, :], limit=np.array([2 * length]))[0]
            if not hit_up:
                continue
            # Not the point itself (a face it lies on).
            t = (p.offset - p.normal @ start) / float(square @ p.normal) if abs(float(square @ p.normal)) > 1e-12 else 0.0
            if abs(t - length) < 0.3 and abs(shift) < 1e-9:
                continue
            kinds.add("屋根" if face.roof else "壁")
    return [k for k in ("屋根", "壁") if k in kinds]


# --- The window -----------------------------------------------------------------------------


def cell_of(azimuth: float, elevation: float) -> tuple[int, int]:
    i = int(math.floor(azimuth / AZ_STEP + 0.5)) % 360
    j = min(179, max(0, int(math.floor(elevation / EL_STEP))))
    return i, j


def grid_rows(grid: np.ndarray) -> list[tuple[float, float, float]]:
    """The seen runs of each azimuth: (azimuth, lowest, highest elevation), several for an azimuth with gaps."""
    rows = []
    for i in range(grid.shape[0]):
        col = grid[i]
        if not col.any():
            continue
        j = 0
        while j < len(col):
            if not col[j]:
                j += 1
                continue
            k = j
            while k + 1 < len(col) and col[k + 1]:
                k += 1
            rows.append((float(AZIMUTHS[i]), j * EL_STEP, 90.0 if k == len(col) - 1 else (k + 1) * EL_STEP))
            j = k + 1
    return rows


@dataclass(eq=False)
class SkyWindow:
    """
    A window made from the buildings around the point: the cells seen
    (sky_grid), the faces (for the sunlight on the opening and SAR's
    overlap) and the opening it is looked at through (None: from the open).
    It answers what core/plan/sight.py asks of a window (sees, range_at …).
    """
    grid: np.ndarray
    faces: list
    height: float
    opening: Optional[OpeningRect] = None
    #: The opening as the box typed in would be (届く奥行き), without what stands in front; None without an opening.
    box: object = None
    #: What it was made from (「3D で 12 棟・平面形と高さで 3 棟」).
    made_from: str = ""
    #: The building the opening is in (or the point: its faces counted only beyond the opening).
    own: str = ""

    def sees(self, azimuth: float, elevation: float) -> bool:
        if elevation <= 0 or elevation > 90:
            return False
        i, j = cell_of(azimuth, elevation)
        return bool(self.grid[i, j])

    def range_at(self, azimuth: float) -> Optional[tuple[float, float]]:
        """The lowest and highest elevation seen along an azimuth (all its runs together); None when none is."""
        i, _ = cell_of(azimuth, 0.0)
        col = np.nonzero(self.grid[i])[0]
        if not len(col):
            return None
        return float(col[0] * EL_STEP), 90.0 if col[-1] == len(self.grid[i]) - 1 else float((col[-1] + 1) * EL_STEP)

    def near_edge(self, azimuth: float, elevation: float, margin: float = 1.0) -> bool:
        if not self.sees(azimuth, elevation):
            return True
        for da in (-margin, 0.0, margin):
            for de in (-margin, 0.0, margin):
                if (da or de) and not self.sees(azimuth + da, min(89.9, elevation + de)):
                    return True
        return False

    def rows(self) -> list[tuple[float, float, float]]:
        return grid_rows(self.grid)

    def reach(self, azimuth: float, elevation: float):
        if self.box is None:
            return None
        from .sight import reach

        return reach(self.box, azimuth, elevation)

    def text(self) -> str:
        from .sight import box_text

        where = f"建物（{self.made_from}）から作った窓" if self.made_from else "建物から作った窓"
        if self.box is not None:
            return f"{box_text(self.box)}、{where}"
        return f"屋外の高さ {self.height:g} m の点、{where}"

    def sunlight(self, lon_lat: Sequence[float], ms: float) -> str:
        """中まで (the sun in the window), 口だけ (on the opening, not hidden by the buildings in front), else 日陰."""
        from .orbit import sun_angles
        from .sight import SUN_IN, SUN_NONE, SUN_OPENING

        elevation, azimuth = sun_angles(lon_lat, ms)
        if self.sees(azimuth, elevation):
            return SUN_IN
        if elevation <= 0 or self.opening is None:
            return SUN_NONE
        o = self.opening
        if math.cos((azimuth - o.facing) * math.pi / 180) <= 1e-9:
            return SUN_NONE
        m = o.middle
        start = (m[0] + 0.05 * o.out[0], m[1] + 0.05 * o.out[1], (o.bottom + o.top) / 2)
        return SUN_NONE if blocked_along(self.faces, start, azimuth, elevation, skip=self.own) else SUN_OPENING

    def overlap(self, azimuth: float, elevation: float, resolution: Optional[float] = None) -> list[str]:
        return overlap(self.faces, self.height, azimuth, elevation, resolution)


def window_of(buildings: Sequence[Building], height: float, opening: Optional[OpeningRect] = None,
              made_from: str = "") -> SkyWindow:
    """
    The window from the point (`height` m above the ground at the local
    origin) among the buildings, through the opening when given (its own
    building: the one named, else the one holding its middle or the point).
    """
    from .sight import SightBox

    faces = [f for b in buildings for f in b.faces]
    own = ""
    box = None
    if opening is not None:
        own = opening.building or next((b.id for b in buildings if inside_outline(*opening.middle, b.outline)), "")
        if not own:
            # The opening on a wall: the building whose outline comes nearest its middle (within a metre).
            best = None
            for b in buildings:
                ring = np.asarray(b.outline, dtype=float)[:, :2] if len(b.outline) >= 2 else None
                if ring is None:
                    continue
                ring = np.vstack([ring, ring[:1]])
                d = min(_segment_distance(*opening.middle, ring[i], ring[i + 1]) for i in range(len(ring) - 1))
                if d <= 1.0 and (best is None or d < best[0]):
                    best = (d, b.id)
            own = best[1] if best else ""
        box = SightBox(opening.facing, opening.width, opening.bottom, opening.top, max(0.0, opening.depth_of(0.0, 0.0)), height,
                       offset=opening.offset_of(0.0, 0.0))
    else:
        own = next((b.id for b in buildings if inside_outline(0.0, 0.0, b.outline)), "")
    grid = sky_grid(faces, height, opening, own)
    return SkyWindow(grid, faces, height, opening, box, made_from, own)


# --- Openings in LOD3 faces -------------------------------------------------------------------


@dataclass(frozen=True)
class Hole:
    """A hole in a wall of a 3D building (LOD3: a door or a window) as an opening."""
    building: str
    rect: OpeningRect
    #: Where it is: 「東の壁」.
    label: str = ""


def holes_of(buildings: Sequence[Building]) -> list[Hole]:
    """
    The holes in the walls of the 3D buildings (their inner rings), each as
    an opening facing out of its wall; not those made from numbers, whose
    holes are the openings' own rows.
    """
    from .sight import compass

    out = []
    for b in buildings:
        if b.kind != "3d":
            continue
        for f in b.faces:
            if f.roof or len(f.rings) < 2:
                continue
            n = f.normal
            facing = math.degrees(math.atan2(n[0], n[1])) % 360
            along = np.array([math.cos(facing * math.pi / 180), -math.sin(facing * math.pi / 180)])
            for ring in f.rings[1:]:
                xy = ring[:, :2]
                s = xy @ along
                lo, hi = xy[int(np.argmin(s))], xy[int(np.argmax(s))]
                if float(hi @ along - lo @ along) < 0.2:
                    continue
                rect = OpeningRect((float(lo[0]), float(lo[1])), (float(hi[0]), float(hi[1])), float(ring[:, 2].min()),
                                   float(ring[:, 2].max()), facing, b.id)
                out.append(Hole(b.id, rect, f"{compass(facing)}の壁"))
    return out
