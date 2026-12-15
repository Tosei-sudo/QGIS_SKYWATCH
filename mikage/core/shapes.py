"""
Shapes in WGS 84 degrees as the features hold them: a feature's geometry (Shape), its rings
grouped into polygons with their holes, a ring's area and whether a point is inside rings.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Sequence


@dataclass
class Shape:
    """A feature's geometry in WGS84 degrees."""
    #: Every vertex, in order (as the viewer's flat coordinates).
    vertices: list
    #: Its polygons, each a list of rings (outer first, then holes); empty for points and lines.
    polygons: list = field(default_factory=list)
    #: A point inside a single polygon (where it is aimed); None otherwise.
    interior: Optional[tuple] = None


def ring_area(ring: Sequence) -> float:
    """A ring's signed area (degrees², anticlockwise positive)."""
    return sum(ring[i - 1][0] * ring[i][1] - ring[i][0] * ring[i - 1][1] for i in range(len(ring))) / 2


def in_rings(rings: Sequence, x: float, y: float) -> bool:
    """Whether a point is inside rings (even-odd)."""
    inside = False
    for ring in rings:
        j = len(ring) - 1
        for i in range(len(ring)):
            xi, yi = ring[i][0], ring[i][1]
            xj, yj = ring[j][0], ring[j][1]
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-300) + xi:
                inside = not inside
            j = i
    return inside


def polygons_of(rings: Sequence) -> list[list]:
    """
    Rings grouped into polygons, each its outer ring first and then its
    holes, by how they lie in one another (whichever way they turn): a ring
    inside an even number of others is an outer ring, one inside an odd
    number a hole of the smallest outer ring holding it. Rings of fewer than
    three points are left out; the order of the rings is kept otherwise.
    """
    rs = [r for r in rings if len(r) >= 3]
    areas = [abs(ring_area(r)) for r in rs]
    # Each ring's box first (an island's many rings: only the rings whose box holds the point are walked).
    boxes = [_box([r]) for r in rs]
    holders = []
    for i, r in enumerate(rs):
        # A point of the ring not on another ring's edge (the first vertex mostly is not).
        x, y = r[0][0], r[0][1]
        holders.append([j for j, other in enumerate(rs) if j != i and boxes[j][0] <= x <= boxes[j][2]
                        and boxes[j][1] <= y <= boxes[j][3] and in_rings([other], x, y)])
    depth = [len(h) for h in holders]
    out: dict = {}
    order = []
    for i, r in enumerate(rs):
        if depth[i] % 2 == 0:
            out[i] = [r]
            order.append(i)
    for i, r in enumerate(rs):
        if depth[i] % 2 == 1:
            outer = [j for j in holders[i] if depth[j] == depth[i] - 1]
            if outer:
                out[min(outer, key=lambda j: areas[j])].append(r)
            else:
                out[i] = [r]
                order.append(i)
    return [out[i] for i in sorted(order)]


def _signed_area(ring: Sequence[Sequence[float]]) -> float:
    a = 0.0
    j = len(ring) - 1
    for i in range(len(ring)):
        a += (ring[j][0] - ring[i][0]) * (ring[j][1] + ring[i][1])
        j = i
    return a


def esri_rings(rings: Sequence) -> list:
    """Rings as Esri wants them: outer rings clockwise, holes anticlockwise (polygons_of tells which is which)."""
    out = []
    for polygon in polygons_of(rings):
        for i, r in enumerate(polygon):
            clockwise = _signed_area(r) < 0
            out.append([list(p) for p in r] if clockwise == (i == 0) else list(reversed(r)))
    return out


def _box(rings: Sequence) -> tuple[float, float, float, float]:
    xs = [p[0] for r in rings for p in r]
    ys = [p[1] for r in rings for p in r]
    return (min(xs), min(ys), max(xs), max(ys)) if xs else (0.0, 0.0, -1.0, -1.0)


def _cross(a, b, c, d) -> bool:
    """Whether segments ab and cd cross (touching counts)."""
    def side(p, q, r) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    d1, d2, d3, d4 = side(c, d, a), side(c, d, b), side(a, b, c), side(a, b, d)
    if ((d1 > 0) != (d2 > 0) or d1 == 0 or d2 == 0) and ((d3 > 0) != (d4 > 0) or d3 == 0 or d4 == 0):
        return (min(a[0], b[0]) <= max(c[0], d[0]) and min(c[0], d[0]) <= max(a[0], b[0])
                and min(a[1], b[1]) <= max(c[1], d[1]) and min(c[1], d[1]) <= max(a[1], b[1]))
    return False


def rings_overlap(a: Sequence, b: Sequence) -> bool:
    """
    Whether two shapes (rings, even-odd) share some area or an edge: their
    edges cross, or a vertex of one is inside the other.
    """
    a = [r for r in a if len(r) >= 3]
    b = [r for r in b if len(r) >= 3]
    if not a or not b:
        return False
    ba, bb = _box(a), _box(b)
    if ba[0] > bb[2] or bb[0] > ba[2] or ba[1] > bb[3] or bb[1] > ba[3]:
        return False
    if any(in_rings(b, p[0], p[1]) for r in a for p in r) or any(in_rings(a, p[0], p[1]) for r in b for p in r):
        return True
    return any(_cross(r[i - 1], r[i], s[j - 1], s[j]) for r in a for i in range(len(r)) for s in b for j in range(len(s)))


def point_inside(rings: Sequence) -> Optional[tuple[float, float]]:
    """
    A point inside the shape (rings, even-odd; None without one), as QGIS's
    point on surface finds it: in its largest polygon, the middle of the
    widest piece of a level line through the polygon's middle (a line a
    little off the middle when that one only touches it).
    """
    polygons = polygons_of(rings)
    if not polygons:
        return None
    polygon = max(polygons, key=lambda p: abs(ring_area(p[0])) - sum(abs(ring_area(h)) for h in p[1:]))
    w, s, e, n = _box(polygon)
    for share in (0.5, 0.45, 0.55, 0.35, 0.65, 0.25, 0.75):
        y = s + (n - s) * share
        xs = []
        for ring in polygon:
            for i in range(len(ring)):
                (x1, y1), (x2, y2) = ring[i - 1][:2], ring[i][:2]
                if (y1 > y) != (y2 > y):
                    xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
        xs.sort()
        pieces = [(xs[i + 1] - xs[i], (xs[i] + xs[i + 1]) / 2) for i in range(0, len(xs) - 1, 2)]
        if pieces:
            width, x = max(pieces)
            if width > 0:
                return x, y
    ring = polygon[0]
    return (ring[0][0], ring[0][1]) if ring else None


#: Metres in a degree of latitude, and of longitude at the equator (WGS 84, near enough for a shape drawn by hand).
_M_PER_DEG_LAT = 110_574.0
_M_PER_DEG_LON = 111_320.0


def circle_around(points: Sequence[Sequence[float]], margin_m: float, sides: int = 48) -> Optional[list]:
    """
    A circle (one ring of `sides` corners, closed) holding every point
    (lon, lat) with `margin_m` metres to spare: its centre the points'
    middle, its radius the farthest point's distance plus the margin (in
    metres on the ground, by a flat approximation around the middle). None
    without points or a margin.
    """
    import math

    pts = [(float(p[0]), float(p[1])) for p in points]
    if not pts or margin_m <= 0:
        return None
    lon0 = sum(p[0] for p in pts) / len(pts)
    lat0 = sum(p[1] for p in pts) / len(pts)
    across = _M_PER_DEG_LON * max(math.cos(math.radians(lat0)), 1e-6)
    far = max(math.hypot((x - lon0) * across, (y - lat0) * _M_PER_DEG_LAT) for x, y in pts)
    r = far + margin_m
    ring = [[lon0 + r * math.cos(2 * math.pi * k / sides) / across, lat0 + r * math.sin(2 * math.pi * k / sides) / _M_PER_DEG_LAT]
            for k in range(sides)]
    return [ring + [list(ring[0])]]


# ---- an area of several parts (関心地域, tsudo 2026-12-03 「関心地域、マルチポリゴン対応できないかな」) ----------------
# An area of interest (共有 and 自分) is one polygon or several apart (a base and its piers), its rings in one list
# as Esri keeps them; polygons_of tells the parts and their holes apart by how they lie in one another.


def is_ring(value: Any) -> bool:
    """Whether `value` is one ring (corners: [[lon, lat], …]) rather than a list of rings."""
    return bool(value) and isinstance(value[0], (list, tuple)) and bool(value[0]) and not isinstance(value[0][0], (list, tuple))


def as_rings(value: Any) -> list:
    """
    A ring (corners) or several rings as a list of closed rings of [lon, lat]
    (a ring of fewer than three corners left out); [] for none.
    """
    if not value:
        return []
    out = []
    for ring in ([value] if is_ring(value) else value):
        r = [[float(p[0]), float(p[1])] for p in ring]
        if r and r[0] != r[-1]:
            r.append(list(r[0]))
        if len(r) >= 4:
            out.append(r)
    return out


def corner_count(ring: Sequence) -> int:
    """A ring's corners (the closing point not counted)."""
    return max(0, len(ring) - (1 if len(ring) > 1 and list(ring[0]) == list(ring[-1]) else 0))


def parts_text(rings: Sequence) -> str:
    """An area's shape in words: 「頂点 12」, 「3 か所・頂点 24」, 「頂点 12・穴 1」."""
    polygons = polygons_of(rings)
    corners = sum(corner_count(r) for polygon in polygons for r in polygon)
    holes = sum(len(polygon) - 1 for polygon in polygons)
    text = f"頂点 {corners}"
    if len(polygons) > 1:
        text = f"{len(polygons)} か所・{text}"
    return text + (f"・穴 {holes}" if holes else "")


def _gap_to_ring(x: float, y: float, ring: Sequence) -> float:
    """The distance (degrees, flat) from a point to a ring's edges."""
    best = float("inf")
    for i in range(len(ring)):
        (x1, y1), (x2, y2) = ring[i - 1][:2], ring[i][:2]
        dx, dy = x2 - x1, y2 - y1
        t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
        best = min(best, ((x - x1 - t * dx) ** 2 + (y - y1 - t * dy) ** 2) ** 0.5)
    return best


def crosses_itself(ring: Sequence) -> bool:
    """
    Whether a ring's outline (open or closed) crosses or touches itself
    anywhere but where its neighbouring edges meet (a figure of eight, an
    edge going back over another).
    """
    corners = [tuple(p[:2]) for p in ring]
    if len(corners) > 1 and corners[0] == corners[-1]:
        corners.pop()
    n = len(corners)
    if n < 4:
        return False
    edges = [(corners[i], corners[(i + 1) % n]) for i in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            if j == i + 1 or (i == 0 and j == n - 1):
                # Neighbours: they share a corner; they only cross when one goes back over the other.
                a, b = edges[i] if j == i + 1 else edges[j]
                c = edges[j][1] if j == i + 1 else edges[i][1]
                if _back_over(a, b, c):
                    return True
                continue
            if _cross(*edges[i], *edges[j]):
                return True
    return False


def _back_over(a, b, c) -> bool:
    """Whether the path a → b → c turns right back over itself (c on the line ab, on a's side of b)."""
    side = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    if side != 0:
        return False
    return (a[0] - b[0]) * (c[0] - b[0]) + (a[1] - b[1]) * (c[1] - b[1]) > 0


def part_at(rings: Sequence, x: float, y: float, reach: float = 0.0) -> Optional[int]:
    """
    Which part (its index in polygons_of(rings)) is at a point: the smallest
    holding it (not in one of its holes), else the one whose edge is nearest
    within `reach` (degrees); None when none is.
    """
    polygons = polygons_of(rings)
    inside = [i for i, p in enumerate(polygons) if in_rings(p, x, y)]
    if inside:
        return min(inside, key=lambda i: abs(ring_area(polygons[i][0])))
    gaps = [(min(_gap_to_ring(x, y, r) for r in p), i) for i, p in enumerate(polygons)]
    gap, i = min(gaps, default=(float("inf"), None))
    return i if gap <= reach else None


def without_part(rings: Sequence, index: int) -> list:
    """The rings with one part (polygons_of's `index`, its holes too) left out."""
    return [[list(p) for p in r] for i, polygon in enumerate(polygons_of(rings)) if i != index for r in polygon]
