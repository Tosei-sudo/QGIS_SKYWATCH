"""
建物の立体を数値から作る (tsudo 2026-11-30 「じゃおすすめで」: 数値で形を作る;
the design 「建物の立体を QGIS で編集する（設計案）」): a building's faces from
its outline in the ledger (TBL_BUILDING) and a few numbers — the shape of its
roof (ROOF_SHAPE), the way its ridge runs (ROOF_DIRECTION), its ridge and
eaves (HEIGHT_M, EAVE_HEIGHT_M) — with its doors and windows
(TBL_BUILDING_OPENING) as holes in its walls.

The making is tools/osm_buildings.html's (roofPlan, volumeFaces), so a
building looks the same made here or by the OSM import; the tests run both
and compare. A roof is made on the outline's smallest box (or on the box
along ROOF_DIRECTION when given), cut by the outline: an L-shaped building
takes it too, its walls rising to the roof's line. An outline with holes (a
courtyard) is given a flat roof.

Metres in a local frame: x east, y north, z up; an outline's outer ring
anticlockwise, its holes clockwise. Plain Python, no numpy.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Sequence

#: ROOF_SHAPE's values (as the ledger keeps them) and the shapes they make.
ROOF_SHAPES = {"陸屋根": "flat", "切妻": "gabled", "寄棟": "hipped", "方形": "pyramidal", "片流れ": "skillion", "かまぼこ": "round"}
ROOF_NAMES = {v: k for k, v in ROOF_SHAPES.items()}
#: Shapes whose ridge has a way to run (ROOF_DIRECTION); a skillion's is the way it slopes down.
DIRECTED = ("gabled", "hipped", "skillion", "round")
#: The arched roof's (かまぼこ) flat strips across its width.
ROUND_STRIPS = 8
#: A door or window kept this far (m) from a wall's ends, and from the wall's top.
WALL_END = 0.05
TOP_GAP = 0.1


def shape_key(value: Any) -> Optional[str]:
    """The shape made for a ROOF_SHAPE value (its Japanese name or the shape's own name); None for empty or unknown."""
    text = str(value or "").strip()
    if not text:
        return None
    if text in ROOF_SHAPES:
        return ROOF_SHAPES[text]
    low = text.lower()
    return low if low in ROOF_NAMES else None


# ---- the local frame ----------------------------------------------------------------------------

#: Metres to a degree of latitude, and of longitude at the equator (plain enough within a few hundred metres).
M_LAT = 110574.0
M_LON = 111320.0


def local_of(origin: Sequence[float]) -> Callable[[float, float], tuple[float, float]]:
    """lon, lat → x, y (m) about `origin` (lon, lat)."""
    lon0, lat0 = float(origin[0]), float(origin[1])
    kx = M_LON * math.cos(lat0 * math.pi / 180)

    def to_local(lon: float, lat: float) -> tuple[float, float]:
        return (lon - lon0) * kx, (lat - lat0) * M_LAT

    return to_local


def lon_lat_of(origin: Sequence[float], x: float, y: float) -> tuple[float, float]:
    """x, y (m) about `origin` → lon, lat."""
    lon0, lat0 = float(origin[0]), float(origin[1])
    return lon0 + x / (M_LON * math.cos(lat0 * math.pi / 180)), lat0 + y / M_LAT


# ---- plane geometry (as osm_buildings.html's) --------------------------------------------------


def area2(ring: Sequence) -> float:
    """The signed area (anticlockwise positive)."""
    a = 0.0
    n = len(ring)
    for i in range(n):
        p, q = ring[i], ring[(i + 1) % n]
        a += p[0] * q[1] - q[0] * p[1]
    return a / 2


def cross(o, a, b) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def clean(ring: Sequence) -> list:
    """Without the points repeated and those in line (a bend under 2°)."""
    pts = [p for i, p in enumerate(ring) if i == 0 or math.hypot(p[0] - ring[i - 1][0], p[1] - ring[i - 1][1]) > 0.01]
    if len(pts) > 1 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= 0.01:
        pts.pop()
    changed = True
    while changed and len(pts) > 3:
        changed = False
        for i in range(len(pts)):
            a, b, c = pts[(i - 1) % len(pts)], pts[i], pts[(i + 1) % len(pts)]
            l1, l2 = math.hypot(b[0] - a[0], b[1] - a[1]), math.hypot(c[0] - b[0], c[1] - b[1])
            if l1 < 0.01 or l2 < 0.01 or abs(cross(a, b, c)) / (l1 * l2) < math.sin(2 * math.pi / 180):
                del pts[i]
                changed = True
                break
    return pts


def convex(ring: Sequence) -> bool:
    sign = 0
    n = len(ring)
    for i in range(n):
        c = cross(ring[i], ring[(i + 1) % n], ring[(i + 2) % n])
        if abs(c) < 1e-9:
            continue
        s = 1 if c > 0 else -1
        if sign == 0:
            sign = s
        elif s != sign:
            return False
    return True


def hull(points: Sequence) -> list:
    p = sorted(points, key=lambda q: (q[0], q[1]))
    if len(p) < 3:
        return list(p)
    lower: list = []
    upper: list = []
    for q in p:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], q) <= 0:
            lower.pop()
        lower.append(q)
    for q in reversed(p):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], q) <= 0:
            upper.pop()
        upper.append(q)
    return lower[:-1] + upper[:-1]


@dataclass(frozen=True)
class Frame:
    """A roof's frame: its middle, the unit vector along the ridge (a) and to its left (n), and the half lengths along them."""
    c: tuple
    a: tuple
    hu: float
    hv: float

    @property
    def n(self) -> tuple:
        return -self.a[1], self.a[0]

    @property
    def azimuth(self) -> float:
        """The way the ridge runs, degrees from north (0–180)."""
        return math.degrees(math.atan2(self.a[0], self.a[1])) % 180


def box(points: Sequence) -> Optional[Frame]:
    """The smallest box around the points: its middle, the way of its long side and its half lengths."""
    h = hull(points)
    best = None
    for i in range(len(h)):
        a, b = h[i], h[(i + 1) % len(h)]
        length = math.hypot(b[0] - a[0], b[1] - a[1])
        if length < 1e-9:
            continue
        ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        u0 = v0 = math.inf
        u1 = v1 = -math.inf
        for p in h:
            u, v = p[0] * ux + p[1] * uy, -p[0] * uy + p[1] * ux
            u0, u1, v0, v1 = min(u0, u), max(u1, u), min(v0, v), max(v1, v)
        area = (u1 - u0) * (v1 - v0)
        if best is None or area < best[0] - 1e-9:
            best = (area, ux, uy, u0, u1, v0, v1)
    if best is None:
        return None
    _area, ux, uy, u0, u1, v0, v1 = best
    if v1 - v0 > u1 - u0:
        # The long side first.
        ux, uy = -uy, ux
        u0, u1, v0, v1 = v0, v1, -u1, -u0
    cu, cv = (u0 + u1) / 2, (v0 + v1) / 2
    return Frame((cu * ux - cv * uy, cu * uy + cv * ux), (ux, uy), (u1 - u0) / 2, (v1 - v0) / 2)


def frame_of(outer: Sequence, direction: Optional[float] = None) -> Optional[Frame]:
    """The roof's frame: along `direction` (degrees from north) when given, else the outline's smallest box."""
    if direction is None:
        return box(outer)
    r = math.radians(direction)
    a = (math.sin(r), math.cos(r))
    n = (-a[1], a[0])
    us = [p[0] * a[0] + p[1] * a[1] for p in outer]
    vs = [p[0] * n[0] + p[1] * n[1] for p in outer]
    if not us:
        return None
    cu, cv = (min(us) + max(us)) / 2, (min(vs) + max(vs)) / 2
    return Frame((a[0] * cu + n[0] * cv, a[1] * cu + n[1] * cv), a, (max(us) - min(us)) / 2, (max(vs) - min(vs)) / 2)


def clip(subject: Sequence, region: Sequence) -> list:
    """A polygon cut by a convex one (anticlockwise; Sutherland–Hodgman)."""
    out = list(subject)
    for i in range(len(region)):
        if not out:
            break
        a, b = region[i], region[(i + 1) % len(region)]

        def inside(p, a=a, b=b):
            return cross(a, b, p) >= -1e-9

        def cut(p, q, a=a, b=b):
            dp, dq = cross(a, b, p), cross(a, b, q)
            t = dp / (dp - dq)
            return p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t

        given, out = out, []
        for j in range(len(given)):
            p, q = given[j], given[(j + 1) % len(given)]
            if inside(q):
                if not inside(p):
                    out.append(cut(p, q))
                out.append(q)
            elif inside(p):
                out.append(cut(p, q))
    return out


def segment_in(p, q, region: Sequence) -> Optional[tuple]:
    """The part (t from 0 to 1) of the segment p→q inside a convex polygon; None when none is (Cyrus–Beck)."""
    t0, t1 = 0.0, 1.0
    for i in range(len(region)):
        a, b = region[i], region[(i + 1) % len(region)]
        dp, dq = cross(a, b, p), cross(a, b, q)
        if dp < -1e-9 and dq < -1e-9:
            return None
        if dp >= -1e-9 and dq >= -1e-9:
            continue
        t = dp / (dp - dq)
        if dp < 0:
            t0 = max(t0, t)
        else:
            t1 = min(t1, t)
        if t0 > t1 + 1e-12:
            return None
    return t0, t1


def _inside_tri(a, b, c, p) -> bool:
    """Inside the triangle or on its sides: a point on a side stops the ear too (else an L's roof spills into its notch)."""
    return cross(a, b, p) >= -1e-9 and cross(b, c, p) >= -1e-9 and cross(c, a, p) >= -1e-9


def segments_cross(a, b, c, d) -> bool:
    """Whether the segments a–b and c–d cross (touching is not crossing)."""
    d1, d2, d3, d4 = cross(c, d, a), cross(c, d, b), cross(a, b, c), cross(a, b, d)
    return (((d1 > 1e-12 and d2 < -1e-12) or (d1 < -1e-12 and d2 > 1e-12))
            and ((d3 > 1e-12 and d4 < -1e-12) or (d3 < -1e-12 and d4 > 1e-12)))


def triangulate(outer: Sequence, holes: Sequence[Sequence] = ()) -> list[tuple[int, int, int]]:
    """
    An anticlockwise ring and its clockwise holes as triangles (ear clipping,
    each hole joined to the ring by a cut from its rightmost point): the
    points' numbers (the ring's, then each hole's in turn) in threes.
    """
    pts = list(outer) + [p for h in holes for p in h]
    poly = list(range(len(outer)))
    hole_idx = []
    offset = len(outer)
    for h in holes:
        hole_idx.append(list(range(offset, offset + len(h))))
        offset += len(h)
    # The holes by their rightmost point, from the right.
    hole_idx.sort(key=lambda idx: -max(pts[i][0] for i in idx))

    def edges(idx):
        return [(i, idx[(k + 1) % len(idx)]) for k, i in enumerate(idx)]

    for h in hole_idx:
        mk = max(range(len(h)), key=lambda k: (pts[h[k]][0], -k))
        m = h[mk]
        others = edges(poly) + [e for x in hole_idx if x is not h for e in edges(x)] + edges(h)
        best_k, best_d = -1, math.inf
        for k, v in enumerate(poly):
            d = math.hypot(pts[v][0] - pts[m][0], pts[v][1] - pts[m][1])
            if d >= best_d:
                continue
            blocked = any(e0 != v and e1 != v and e0 != m and e1 != m and segments_cross(pts[m], pts[v], pts[e0], pts[e1])
                          for e0, e1 in others)
            if not blocked:
                best_d, best_k = d, k
        if best_k < 0:
            continue
        ring = h[mk:] + h[:mk]
        poly = poly[:best_k + 1] + ring + [m, poly[best_k]] + poly[best_k + 1:]
    tris: list[tuple[int, int, int]] = []
    guard = 0
    while len(poly) > 3 and guard < 100000:
        guard += 1
        cut = False
        for k in range(len(poly)):
            i0, i1, i2 = poly[(k - 1) % len(poly)], poly[k], poly[(k + 1) % len(poly)]
            a, b, c = pts[i0], pts[i1], pts[i2]
            if cross(a, b, c) <= 1e-12:
                continue
            ear = True
            for j in poly:
                if j in (i0, i1, i2):
                    continue
                p = pts[j]
                if tuple(p[:2]) in (tuple(a[:2]), tuple(b[:2]), tuple(c[:2])):
                    continue
                if _inside_tri(a, b, c, p):
                    ear = False
                    break
            if not ear:
                continue
            tris.append((i0, i1, i2))
            del poly[k]
            cut = True
            break
        if not cut:
            # Nothing left that is an ear (points on a line): the flattest dropped.
            k, flat = 0, math.inf
            for j in range(len(poly)):
                c = abs(cross(pts[poly[(j - 1) % len(poly)]], pts[poly[j]], pts[poly[(j + 1) % len(poly)]]))
                if c < flat:
                    flat, k = c, j
            del poly[k]
    if len(poly) == 3 and cross(pts[poly[0]], pts[poly[1]], pts[poly[2]]) > 1e-12:
        tris.append(tuple(poly))
    return tris


def triangulate3d(rings: Sequence[Sequence]) -> list[tuple[int, int, int]]:
    """A flat face in 3D (its outer ring, then its holes) as triangles, in the plane without the normal's largest axis: the points' numbers as the rings run."""
    n = newell(rings[0])
    ax = [abs(n[0]), abs(n[1]), abs(n[2])]
    drop = 2 if ax[2] >= ax[0] and ax[2] >= ax[1] else 0 if ax[0] >= ax[1] else 1
    flip = n[drop] < 0

    def to2(p):
        q = (p[0], p[1]) if drop == 2 else (p[1], p[2]) if drop == 0 else (p[2], p[0])
        return (q[1], q[0]) if flip else q

    flat = [[to2(p) for p in r] for r in rings]
    outer, holes = flat[0], flat[1:]
    order = list(range(len(outer)))
    if area2(outer) < 0:
        outer, order = list(reversed(outer)), list(reversed(order))
    offset = len(outer)
    fixed = []
    for h in holes:
        idx = list(range(offset, offset + len(h)))
        if area2(h) > 0:
            h, idx = list(reversed(h)), list(reversed(idx))
        fixed.append(h)
        order += idx
        offset += len(h)
    return [tuple(order[i] for i in t) for t in triangulate(outer, fixed)]


def newell(ring: Sequence) -> tuple:
    x = y = z = 0.0
    n = len(ring)
    for i in range(n):
        p, q = ring[i], ring[(i + 1) % n]
        x += (p[1] - q[1]) * (p[2] + q[2])
        y += (p[2] - q[2]) * (p[0] + q[0])
        z += (p[0] - q[0]) * (p[1] + q[1])
    length = math.sqrt(x * x + y * y + z * z) or 1.0
    return x / length, y / length, z / length


def _js_round(x: float) -> int:
    """JavaScript's Math.round (halves up)."""
    return math.floor(x + 0.5)


def merge(pieces: Sequence[Sequence]) -> Optional[list]:
    """Convex pieces (anticlockwise) joined into rings (following the edges used once); None when they do not join."""
    def key(p):
        return f"{_js_round(p[0] * 1e4)},{_js_round(p[1] * 1e4)}"

    used: dict[str, tuple[str, str]] = {}
    point: dict[str, Any] = {}
    for piece in pieces:
        for i in range(len(piece)):
            a, b = key(piece[i]), key(piece[(i + 1) % len(piece)])
            if a == b:
                continue
            point[a] = piece[i]
            back = f"{b}>{a}"
            if back in used:
                del used[back]
            else:
                used[f"{a}>{b}"] = (a, b)
    nxt: dict[str, str] = {}
    for a, b in used.values():
        if a in nxt:
            return None
        nxt[a] = b
    rings = []
    seen: set[str] = set()
    for start in list(nxt):
        if start in seen:
            continue
        ring = []
        k: Optional[str] = start
        guard = 0
        while k not in seen and guard < 100000:
            guard += 1
            seen.add(k)
            ring.append(point[k])
            k = nxt.get(k)
            if k is None:
                return None
        if k != start:
            return None
        c = clean(ring)
        if len(c) >= 3 and area2(c) > 1e-6:
            rings.append(c)
    return rings


# ---- roofs --------------------------------------------------------------------------------------


@dataclass
class RoofPlan:
    """A roof's height at (u, v) of its frame and its flat parts (convex, anticlockwise)."""
    z: Callable[[float, float], float]
    regions: list


def roof_plan(shape: str, hu: float, hv: float, e: float, rh: float) -> Optional[RoofPlan]:
    """The roof of a frame of half lengths hu (along the ridge) and hv, from the eaves e up by rh; None for flat or a skillion."""
    if shape == "gabled":
        return RoofPlan(lambda u, v: e + rh * max(0.0, 1 - abs(v) / hv),
                        [[(-hu, 0), (hu, 0), (hu, hv), (-hu, hv)], [(-hu, -hv), (hu, -hv), (hu, 0), (-hu, 0)]])
    if shape == "hipped":
        h = min(hu, hv)
        ru, rv = hu - h, hv - h

        def dedupe(r):
            return [p for i, p in enumerate(r) if math.hypot(p[0] - r[(i + 1) % len(r)][0], p[1] - r[(i + 1) % len(r)][1]) > 1e-9]

        regions = [dedupe([(-ru, rv), (ru, rv), (hu, hv), (-hu, hv)]), dedupe([(-hu, -hv), (hu, -hv), (ru, -rv), (-ru, -rv)]),
                   dedupe([(ru, -rv), (hu, -hv), (hu, hv), (ru, rv)]), dedupe([(-hu, -hv), (-ru, -rv), (-ru, rv), (-hu, hv)])]
        regions = [r if area2(r) >= 0 else list(reversed(r)) for r in regions if len(r) >= 3 and abs(area2(r)) > 1e-9]
        return RoofPlan(lambda u, v: e + rh * max(0.0, min(hu - abs(u), hv - abs(v)) / h), regions)
    if shape == "pyramidal":
        return RoofPlan(lambda u, v: e + rh * max(0.0, min((hu - abs(u)) / hu, (hv - abs(v)) / hv)),
                        [[(0, 0), (hu, -hv), (hu, hv)], [(0, 0), (hu, hv), (-hu, hv)], [(0, 0), (-hu, hv), (-hu, -hv)],
                         [(0, 0), (-hu, -hv), (hu, -hv)]])
    if shape == "round":
        # かまぼこ: half an ellipse across the ridge, as flat strips.
        n = ROUND_STRIPS
        vs = [-hv + 2 * hv * k / n for k in range(n + 1)]
        zs = [e + rh * math.sqrt(max(0.0, 1 - (v / hv) ** 2)) for v in vs]

        def z(u, v):
            k = min(n - 1, max(0, math.floor((v + hv) / (2 * hv) * n)))
            t = (v - vs[k]) / (vs[k + 1] - vs[k])
            return zs[k] + (zs[k + 1] - zs[k]) * t

        return RoofPlan(z, [[(-hu, vs[k]), (hu, vs[k]), (hu, vs[k + 1]), (-hu, vs[k + 1])] for k in range(n)])
    return None


# ---- the building -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Door:
    """A door or window on the outline's outer ring: its wall (edge i, from point i to i + 1), its middle along it (0–1), width, bottom and top (m from the foot)."""
    id: str
    edge: int
    t: float
    width: float
    top: float
    bottom: float = 0.0
    label: str = ""


@dataclass(frozen=True)
class Placed:
    """A door made a hole: its wall, its ends along it (t0, t1) and on the ground (a, b), its bottom and top (z) and the way out of its wall."""
    id: str
    edge: int
    t0: float
    t1: float
    a: tuple
    b: tuple
    bottom_z: float
    top_z: float
    normal: tuple

    @property
    def facing(self) -> float:
        return math.degrees(math.atan2(self.normal[0], self.normal[1])) % 360


@dataclass
class Made:
    """A building's faces (kind roof, wall or floor; rings of (x, y, z), a wall's holes after its outer ring), the roof made and what came of it."""
    faces: list = field(default_factory=list)
    shape: str = "flat"
    notes: list = field(default_factory=list)
    placed: list = field(default_factory=list)
    frame: Optional[Frame] = None
    #: A skillion's slope: the way up (a unit vector) and its low and high ends along it; None for other roofs.
    slope: Optional[tuple] = None

    @property
    def lod(self) -> int:
        """3 with doors or windows, 2 with a roof's shape, else 1."""
        return 3 if self.placed else 2 if self.shape != "flat" else 1


def _add_roof(outer: Sequence, inners: Sequence[Sequence], top: float, made: Made, plan: Optional[RoofPlan],
              world: Optional[Callable[[float, float], float]], to_uv, from_uv, z_at) -> None:
    """The roof: flat, sloping one way, or its parts."""
    # The roof.
    if plan is None and world is None:
        made.faces.append({"kind": "roof", "rings": [[(p[0], p[1], top) for p in outer]] + [[(p[0], p[1], top) for p in r] for r in inners]})
    elif world is not None:
        made.faces.append({"kind": "roof", "rings": [[(p[0], p[1], z_at(p)) for p in outer]]})
    else:
        uv = [to_uv(p) for p in outer]
        tris = None if convex(uv) else [[uv[i] for i in t] for t in triangulate(uv)]
        for region in plan.regions:
            if tris is None:
                r = clean(clip(uv, region))
                rings = [r] if len(r) >= 3 and area2(r) > 1e-4 else []
            else:
                pieces = [r for r in (clean(clip(t, region)) for t in tris) if len(r) >= 3 and area2(r) > 1e-4]
                rings = merge(pieces) or pieces
            for r in rings:
                made.faces.append({"kind": "roof", "rings": [[(*from_uv(q), plan.z(q[0], q[1])) for q in r]]})


def volume_faces(outer: Sequence, inners: Sequence[Sequence] = (), base: float = 0.0, eave: float = 0.0, top: float = 0.0,
                 shape: str = "flat", direction: Optional[float] = None, doors: Sequence[Door] = ()) -> Made:
    """
    A building's faces from its outline (outer ring anticlockwise, holes
    clockwise; local metres), its foot, eaves and top (z) and its roof's
    shape (ROOF_SHAPES' values): the roof, the walls up to it (broken where
    the roof is) with the doors and windows as holes, and the floor. Its
    ridge runs along `direction` (degrees from north; a skillion slopes down
    that way) when given, else along the outline's long side.
    """
    made = Made()
    outer = [tuple(p[:2]) for p in outer]
    inners = [[tuple(p[:2]) for p in r] for r in inners]
    plan: Optional[RoofPlan] = None
    world: Optional[Callable[[float, float], float]] = None
    frame: Optional[Frame] = None
    shape = shape or "flat"
    if shape != "flat" and top - eave > 0.05:
        if inners:
            made.notes.append("中庭のある屋根は平らにした")
            shape = "flat"
        else:
            frame = frame_of(outer, None if shape == "skillion" else direction)
            if frame is None or frame.hv < 0.5:
                shape, frame = "flat", None
            elif shape == "skillion":
                up = frame.n
                if direction is not None:
                    r = math.radians(direction)
                    up = (-math.sin(r), -math.cos(r))
                s = [p[0] * up[0] + p[1] * up[1] for p in outer]
                s0, s1 = min(s), max(s)
                made.slope = (up, s0, s1)

                def world(x, y, up=up, s0=s0, s1=s1):
                    return eave + (top - eave) * ((x * up[0] + y * up[1]) - s0) / max(s1 - s0, 1e-9)
            else:
                plan = roof_plan(shape, frame.hu, frame.hv, eave, top - eave)
                if plan is None:
                    shape, frame = "flat", None
    else:
        shape = "flat"
    made.shape, made.frame = shape, frame

    def to_uv(p):
        dx, dy = p[0] - frame.c[0], p[1] - frame.c[1]
        n = frame.n
        return dx * frame.a[0] + dy * frame.a[1], dx * n[0] + dy * n[1]

    def from_uv(q):
        n = frame.n
        return frame.c[0] + q[0] * frame.a[0] + q[1] * n[0], frame.c[1] + q[0] * frame.a[1] + q[1] * n[1]

    def z_at(p) -> float:
        if world is not None:
            return world(p[0], p[1])
        if plan is None:
            return top
        u, v = to_uv(p)
        return plan.z(u, v)

    _add_roof(outer, inners, top, made, plan, world, to_uv, from_uv, z_at)
    # The walls: their tops follow the roof (broken where an edge crosses from one part of the roof to the next).
    for ri, ring in enumerate([outer] + inners):
        for i in range(len(ring)):
            p, q = ring[i], ring[(i + 1) % len(ring)]
            length = math.hypot(q[0] - p[0], q[1] - p[1])
            if length < 0.01:
                continue
            ts = [0.0, 1.0]
            if plan is not None:
                pu, qu = to_uv(p), to_uv(q)
                for region in plan.regions:
                    s = segment_in(pu, qu, region)
                    if s:
                        ts += [s[0], s[1]]
            ts.sort()
            ts = [t for k, t in enumerate(ts) if k == 0 or t - ts[k - 1] > 1e-7]

            def at(t, p=p, q=q):
                return p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t

            tops = [(*at(t), z_at(at(t))) for t in ts]
            wall = [(p[0], p[1], base), (q[0], q[1], base)] + list(reversed(tops))
            holes = []
            ids = []
            if ri == 0:
                for d in doors:
                    if d.edge != i:
                        continue
                    name = d.label or d.id
                    half = d.width / 2 / length
                    t0, t1 = max(d.t - half, WALL_END / length), min(d.t + half, 1 - WALL_END / length)
                    if (t1 - t0) * length < 0.3:
                        made.notes.append(f"開口部 {name} は壁に入らない（幅）")
                        continue
                    if any(o.edge == i and o.t0 < t1 and t0 < o.t1 for o in made.placed):
                        made.notes.append(f"開口部 {name} は他の開口部と重なる")
                        continue
                    low_top = min(z_at(at(t0)), z_at(at(t1)))
                    for k in range(len(tops)):
                        if t0 < ts[k] < t1:
                            low_top = min(low_top, tops[k][2])
                    bottom = base + max(d.bottom, 0.1)
                    top_z = min(base + d.top, low_top - TOP_GAP)
                    if top_z - bottom < 0.3:
                        made.notes.append(f"開口部 {name} は壁に入らない（高さ）")
                        continue
                    a, b = at(t0), at(t1)
                    holes.append([(a[0], a[1], bottom), (a[0], a[1], top_z), (b[0], b[1], top_z), (b[0], b[1], bottom)])
                    ids.append(d.id)
                    made.placed.append(Placed(d.id, i, t0, t1, a, b, bottom, top_z, ((q[1] - p[1]) / length, -(q[0] - p[0]) / length)))
            made.faces.append({"kind": "wall", "rings": [wall] + holes, "edge": i, "ring": ri, "holes": ids})
    # The floor.
    made.faces.append({"kind": "floor", "rings": [[(p[0], p[1], base) for p in reversed(outer)]] +
                       [[(p[0], p[1], base) for p in reversed(r)] for r in inners]})
    return made


# ---- outlines and doors from the tables ---------------------------------------------------------


def outline_rings(rings: Sequence[Sequence]) -> tuple[list, list]:
    """An outline's rings (local x, y; the first the outer one) cleaned and turned: the outer ring anticlockwise, the holes clockwise."""
    cleaned = [clean([tuple(p[:2]) for p in r]) for r in rings]
    cleaned = [r for r in cleaned if len(r) >= 3]
    if not cleaned:
        return [], []
    outer = cleaned[0] if area2(cleaned[0]) > 0 else list(reversed(cleaned[0]))
    inners = [r if area2(r) < 0 else list(reversed(r)) for r in cleaned[1:]]
    return outer, inners


def on_wall(outer: Sequence, a: Sequence, b: Sequence, tolerance: float = 1.0) -> Optional[tuple[int, float, float]]:
    """
    The wall of the outer ring a line (a door's, local x, y) lies on: its
    edge, the middle along it (0–1) and the width along it; None when no wall
    has both ends within `tolerance` (m), the nearest first.
    """
    best = None
    for i in range(len(outer)):
        p, q = outer[i], outer[(i + 1) % len(outer)]
        length = math.hypot(q[0] - p[0], q[1] - p[1])
        if length < 0.01:
            continue
        ex, ey = (q[0] - p[0]) / length, (q[1] - p[1]) / length
        sa = (a[0] - p[0]) * ex + (a[1] - p[1]) * ey
        sb = (b[0] - p[0]) * ex + (b[1] - p[1]) * ey
        da = abs((a[0] - p[0]) * ey - (a[1] - p[1]) * ex)
        db = abs((b[0] - p[0]) * ey - (b[1] - p[1]) * ex)
        lo, hi = min(sa, sb), max(sa, sb)
        if max(da, db) > tolerance or hi < -tolerance or lo > length + tolerance or hi - lo < 0.05:
            continue
        lo, hi = max(lo, 0.0), min(hi, length)
        if hi - lo < 0.05:
            continue
        score = max(da, db)
        if best is None or score < best[0]:
            best = (score, i, (lo + hi) / 2 / length, hi - lo)
    return None if best is None else best[1:]
