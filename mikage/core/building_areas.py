"""
建物と地域の紐付け (TBL_BUILDING_AREA_LINK; tsudo 2026-12-03 「建物ドックに追加しよう。
ジオメトリ的に関係があるところを簡単に紐付けられるように。ただ、重なってなくても
できるようにして」): a building and an area of the named area layer (地名 or
共有の関心地域, TBL_NAMED_AREA's 管理番号), one row each, and how (所属・隣接・関連).

The 「建物」 dock reads and writes them (those who edit buildings, `building.edit`):

- the areas near a building, by how far its outline is from theirs (0 when they
  meet; up to NEAR_M by default, NEAR_MIN_M–NEAR_MAX_M), each with the 関係 it
  is offered with: 所属 when the building's centre is in the area, else 隣接;
- the buildings in and around one area (「地域にまとめて紐付け…」), the same way.

How rows are written, so that tools/arcgis/import_buildings.py (which makes
所属 for the areas holding a building's centre, SOURCE AUTO_SOURCE, and puts
back only its own rows) and the plugin agree:

- a link added or changed here is SOURCE MANUAL_SOURCE (an import keeps it);
- a link the import made, taken off here, stays as a row of LINK_KIND
  REMOVED (外した): the import makes no link where a row is, and nothing reads
  such a row as a link (core/plan/sight_data.load_area_links);
- a link added again where a row 外した is: that row, made a link again.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Optional, Sequence

from . import edit_stamp
from .esri import EsriClient, EsriError, fit_value, quote, too_long
from .plan.api import DEFAULT_AREA_LINK_FIELDS, LINK_KINDS, NEEDED_AREA_LINK, REMOVED_KIND
from .shapes import in_rings, polygons_of
from .sources import EsriSource
from .util import is_number, js_string, ms_of

__all__ = [
    "AreaLink", "AreaShape", "AUTO_SOURCE", "IN", "KINDS", "LinkEdits", "MANUAL_SOURCE", "Near", "NEAR_M", "NEAR_MAX_M", "NEAR_MIN_M",
    "NEXT", "RELATED", "REMOVED", "distance_text", "link_text", "load_area_rows", "load_links", "nearby_areas", "nearby_buildings",
    "plan_add", "plan_change", "plan_remove", "relation", "save_links",
]

#: How a building is linked to an area: in it, next to it, otherwise (sight_data.LINK_KINDS).
KINDS = tuple(LINK_KINDS)
IN, NEXT, RELATED = KINDS
#: A link the import made, taken off by hand (kept so that the import does not make it again).
REMOVED = REMOVED_KIND
#: SOURCE of a link added or changed in the plugin, and of the import's own (tools/arcgis/import_buildings.AUTO_LINK).
MANUAL_SOURCE = "手で紐付け"
AUTO_SOURCE = "建物の取り込み（自動）"
#: How far from a building its areas are offered (m): by default, and the least and most that may be asked.
NEAR_M, NEAR_MIN_M, NEAR_MAX_M = 500, 100, 10_000
#: Buildings (their ids) asked for their links at once.
BATCH = 200
#: Rows read at most for one area (「地域にまとめて紐付け…」: the buildings linked to it).
MOST_OF_AREA = 20_000
_M = 111_320.0


def _text(v: Any) -> str:
    return "" if v is None else js_string(v).strip()


@dataclass(frozen=True)
class AreaLink:
    """A row of TBL_BUILDING_AREA_LINK."""
    building: str
    area: str
    kind: str = IN
    source: str = ""
    note: str = ""
    oid: Optional[int] = None
    updated_by: str = ""
    updated_at: Optional[int] = None

    @property
    def removed(self) -> bool:
        """A link of the import's taken off by hand (not a link)."""
        return self.kind == REMOVED

    @property
    def automatic(self) -> bool:
        return self.source == AUTO_SOURCE

    def same(self, building: str, area: str) -> bool:
        return self.building.casefold() == building.casefold() and self.area.casefold() == area.casefold()


def link_of(feature: dict, fields: dict, oid_field: str = "OBJECTID") -> Optional[AreaLink]:
    """A row as a link; None without its building or area."""
    a = feature.get("attributes") or {}

    def get(role: str) -> str:
        name = fields.get(role)
        return _text(a.get(name)) if name else ""

    building, area = get("building"), get("namedArea")
    if not building or not area:
        return None
    kind = get("kind")
    if kind != REMOVED and kind not in KINDS:
        kind = RELATED
    tracked = edit_stamp.tracking().fields
    by = _text(a.get(tracked.get("updatedBy") or "")) or _text(a.get(tracked.get("createdBy") or ""))
    at = ms_of(a.get(tracked.get("updatedAt") or "")) or ms_of(a.get(tracked.get("createdAt") or ""))
    oid = a.get(oid_field)
    return AreaLink(building, area, kind, get("source"), get("note"), int(oid) if is_number(oid) else None, by,
                    int(at) if at is not None else None)


def link_feature(link: AreaLink, fields: dict, layer) -> dict:
    """A link as a row to add or update (its object id when it has one)."""
    values = {"building": link.building, "namedArea": link.area, "kind": link.kind, "source": link.source, "note": link.note}
    problem = too_long({fields.get("note", ""): ("メモ", link.note)}, layer.field_lengths)
    if problem:
        raise ValueError(problem)
    attributes: dict[str, Any] = {}
    for role, v in values.items():
        name = fields.get(role)
        if not name or name not in layer.field_types:
            continue
        length = layer.field_lengths.get(name)
        if isinstance(v, str):
            v = (v[:length] if length else v) or None
        attributes[name] = fit_value(v, layer.field_types[name])
    if link.oid is not None:
        attributes[layer.object_id_field] = link.oid
    return {"attributes": attributes}


def link_text(link: AreaLink, name_of: Callable[[str], str] = lambda a: a) -> str:
    """「横須賀本港（所属）」."""
    return f"{name_of(link.area)}（{link.kind}）"


def _sort_key(link: AreaLink) -> tuple:
    order = {k: i for i, k in enumerate(KINDS)}
    return order.get(link.kind, 9), link.area.casefold()


# ---- reading ----------------------------------------------------------------------------------------


def _source(s) -> EsriSource:
    """The settings' link table (`buildings.areaLinks`); an EsriError when there is none."""
    source = getattr(s, "area_links", None)
    if source is None:
        raise EsriError("建物と地域の紐付けは使用不可（管理者に連絡: buildings.areaLinks）", code="E703")
    return source


def _layer(client: EsriClient, source: EsriSource, token: Optional[str]):
    info = client.layer(source.url, token, refresh=True)
    missing = [source.fields.get(r, DEFAULT_AREA_LINK_FIELDS[r]) for r in NEEDED_AREA_LINK
               if source.fields.get(r, DEFAULT_AREA_LINK_FIELDS[r]) not in info.field_types]
    if missing:
        raise EsriError(f"建物と地域の紐付けのテーブルに必要な項目なし（管理者に連絡: {'・'.join(missing)}）", code="E704")
    return info


def _where(source: EsriSource, clause: str) -> str:
    return f"({source.where}) AND ({clause})" if source.where else clause


def _read(client: EsriClient, source: EsriSource, where: str, token: Optional[str], limit: int) -> list[AreaLink]:
    info = _layer(client, source, token)
    rows = client.query_all(source.url, _where(source, where), token, geometry=False, limit=limit, cut=True)
    return [x for x in (link_of(r, source.fields, info.object_id_field) for r in rows) if x is not None]


def load_links(client: EsriClient, s, building_ids: Iterable[str], token: Optional[str] = None) -> dict[str, list[AreaLink]]:
    """
    The rows of these buildings (`s`: core/buildings.BuildingSettings): id →
    its rows, 所属・隣接・関連 then 外した (those REMOVED are not links: shown
    to none, kept for adding again).
    """
    source = _source(s)
    ids = sorted({i for i in building_ids if i})
    out: dict[str, list[AreaLink]] = {}
    f = source.fields
    for k in range(0, len(ids), BATCH):
        chunk = ids[k:k + BATCH]
        for x in _read(client, source, f"{f['building']} IN ({','.join(quote(i) for i in chunk)})", token, len(chunk) * 50 + 10):
            out.setdefault(x.building, []).append(x)
    return {bid: sorted(links, key=_sort_key) for bid, links in out.items()}


def load_area_rows(client: EsriClient, s, area_id: str, token: Optional[str] = None) -> list[AreaLink]:
    """The rows of one area (its 管理番号, case aside), REMOVED too."""
    source = _source(s)
    if not area_id:
        return []
    f = source.fields
    return _read(client, source, f"UPPER({f['namedArea']}) = {quote(area_id.strip().upper())}", token, MOST_OF_AREA)


# ---- writing ----------------------------------------------------------------------------------------


@dataclass
class LinkEdits:
    """What to write: rows to add, rows to update (by their object id) and rows to delete."""
    adds: list[AreaLink] = field(default_factory=list)
    updates: list[AreaLink] = field(default_factory=list)
    deletes: list[AreaLink] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.adds or self.updates or self.deletes)

    def __iadd__(self, other: "LinkEdits") -> "LinkEdits":
        self.adds += other.adds
        self.updates += other.updates
        self.deletes += other.deletes
        return self


def plan_add(rows: Sequence[AreaLink], building: str, area: str, kind: str, note: Optional[str] = None) -> LinkEdits:
    """
    A link of a building to an area: a new row, or the building's row for the
    area (`rows`: its rows, REMOVED too) changed to it (nothing when it is so).
    `note` None keeps a row's note.
    """
    if kind not in KINDS:
        raise ValueError(f"関係は {'・'.join(KINDS)} のどれか")
    found = next((x for x in rows if x.same(building, area)), None)
    if found is None:
        return LinkEdits(adds=[AreaLink(building, area, kind, MANUAL_SOURCE, note or "")])
    return plan_change(found, kind, note)


def plan_change(link: AreaLink, kind: str, note: Optional[str] = None) -> LinkEdits:
    """A row's 関係 (and its note, unless None): written as the plugin's (MANUAL_SOURCE), so that an import keeps it."""
    if kind not in KINDS:
        raise ValueError(f"関係は {'・'.join(KINDS)} のどれか")
    after = replace(link, kind=kind, note=link.note if note is None else note.strip(), source=MANUAL_SOURCE)
    if after.kind == link.kind and after.note == link.note and not link.automatic and link.source:
        return LinkEdits()
    return LinkEdits(updates=[after]) if link.oid is not None else LinkEdits(adds=[after])


def plan_remove(link: AreaLink) -> LinkEdits:
    """A link taken off: the import's kept as REMOVED (so that it is not made again), any other deleted."""
    if link.removed:
        return LinkEdits()
    if link.automatic and link.oid is not None:
        return LinkEdits(updates=[replace(link, kind=REMOVED, source=MANUAL_SOURCE)])
    return LinkEdits(deletes=[link]) if link.oid is not None else LinkEdits()


@dataclass
class Saved:
    """How many rows were added, updated and deleted, and what went wrong ("" when nothing did)."""
    added: int = 0
    updated: int = 0
    deleted: int = 0
    problem: str = ""


def _same_links(client: EsriClient, s, links: Sequence[AreaLink], token: Optional[str]) -> list[list[AreaLink]]:
    """The table's rows now of the building and area of each of `links` (REMOVED too), the oldest first."""
    rows = load_links(client, s, [x.building for x in links], token) if links else {}
    return [sorted((r for r in rows.get(x.building, []) if r.same(x.building, x.area)), key=lambda r: r.oid or 0) for x in links]


def _settled(client: EsriClient, s, edits: LinkEdits, token: Optional[str]) -> LinkEdits:
    """
    The edits against the table as it is now, one row a building and area: a link to add that is there already (someone
    else's since, or the one of a save whose answer never came) changes its row, a row the same as it taken off.
    """
    out = LinkEdits(updates=list(edits.updates), deletes=list(edits.deletes))
    going = {x.oid for x in edits.deletes}
    for link, rows in zip(edits.adds, _same_links(client, s, edits.adds, token)):
        rows = [r for r in rows if r.oid not in going]
        if not rows:
            out.adds.append(link)
            continue
        first = rows[0]
        out += plan_change(first, link.kind, link.note or None)
        out.deletes += [r for r in rows[1:] if (r.kind, r.source, r.note) == (first.kind, first.source, first.note)]
    return out


def _take_off_twice(client: EsriClient, s, adds: Sequence[AreaLink], results: Sequence[dict], token: Optional[str]) -> None:
    """
    The rows just added that the server took twice (Qt sends a request again by itself when the connection ends before
    the answer, core/added_rows.py; not its `key`: a building and an area are no ID made here), left out again.
    """
    oids = {int(r["objectId"]) for r in results or [] if r.get("success") and is_number(r.get("objectId"))}
    twice = []
    for rows in _same_links(client, s, adds, token):
        if any(r.oid in oids for r in rows):
            twice += [r.oid for r in rows if r.oid not in oids]
    if twice:
        client.apply_edits(_source(s).url, deletes=twice, token=token)


def save_links(client: EsriClient, s, edits: LinkEdits, token: Optional[str] = None) -> Saved:
    """Writes the edits (each row on its own: one refused does not stop the others); one row a building and area (_settled)."""
    out = Saved()
    if not edits:
        return out
    source = _source(s)
    layer = _layer(client, source, token)
    edits = _settled(client, s, edits, token)
    if not edits:
        return out
    result = client.apply_edits(source.url, adds=[link_feature(replace(x, oid=None), source.fields, layer) for x in edits.adds],
                                updates=[link_feature(x, source.fields, layer) for x in edits.updates],
                                deletes=[x.oid for x in edits.deletes if x.oid is not None], token=token)
    bad = []
    for what, results in (("追加", result.add_results), ("更新", result.update_results), ("削除", result.delete_results)):
        ok = [r for r in results or [] if r.get("success")]
        if what == "追加":
            out.added = len(ok)
        elif what == "更新":
            out.updated = len(ok)
        else:
            out.deleted = len(ok)
        failed = [r for r in results or [] if not r.get("success")]
        if failed:
            why = (failed[0].get("error") or {}).get("description") or ""
            bad.append(f"{what} {len(failed)} 件" + (f"（{why}）" if why else ""))
    if bad:
        out.problem = "書き込みに失敗: " + "・".join(bad)
    if out.added:
        _take_off_twice(client, s, edits.adds, result.add_results, token)
    return out


# ---- near: how far an outline is from an area -------------------------------------------------------


@dataclass(frozen=True)
class Relation:
    """How a building's outline stands to an area: how far apart (m, 0 when they meet) and whether its centre is in the area."""
    distance: float
    inside: bool

    @property
    def kind(self) -> str:
        """The 関係 offered: 所属 with the centre in the area, else 隣接."""
        return IN if self.inside else NEXT


def _to_local(lon0: float, lat0: float) -> Callable[[float, float], tuple[float, float]]:
    k = _M * max(0.01, math.cos(math.radians(lat0)))

    def to(lon: float, lat: float) -> tuple[float, float]:
        return (lon - lon0) * k, (lat - lat0) * _M

    return to


def _clean(rings: Any) -> list[list[tuple[float, float]]]:
    out = []
    for ring in rings or []:
        pts = [(float(p[0]), float(p[1])) for p in ring or [] if isinstance(p, (list, tuple)) and len(p) >= 2
               and is_number(p[0]) and is_number(p[1])]
        if len(pts) > 1 and pts[0] == pts[-1]:
            pts = pts[:-1]
        if len(pts) >= 3:
            out.append(pts)
    return out


def _centre(rings: Sequence) -> Optional[tuple[float, float]]:
    """The mean of the outer rings' points (as core/buildings.outline_centre)."""
    if not rings:
        return None
    pts = [p for polygon in polygons_of(rings) for p in polygon[0]]
    return (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)) if pts else None


def _box(points: Iterable[tuple[float, float]]) -> tuple[float, float, float, float]:
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def _box_gap(a: Sequence[float], b: Sequence[float]) -> float:
    dx = max(0.0, a[0] - b[2], b[0] - a[2])
    dy = max(0.0, a[1] - b[3], b[1] - a[3])
    return math.hypot(dx, dy)


def _segment_gap(ax, ay, bx, by, cx, cy, dx, dy) -> float:
    """How far apart two segments are (0 when they cross or touch)."""
    def orient(px, py, qx, qy, rx, ry):
        return (qx - px) * (ry - py) - (qy - py) * (rx - px)

    d1, d2 = orient(ax, ay, bx, by, cx, cy), orient(ax, ay, bx, by, dx, dy)
    d3, d4 = orient(cx, cy, dx, dy, ax, ay), orient(cx, cy, dx, dy, bx, by)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)) and d1 and d2 and d3 and d4:
        return 0.0

    def to_segment(px, py, sx, sy, ex, ey):
        vx, vy = ex - sx, ey - sy
        n = vx * vx + vy * vy
        t = 0.0 if n == 0 else max(0.0, min(1.0, ((px - sx) * vx + (py - sy) * vy) / n))
        return math.hypot(sx + t * vx - px, sy + t * vy - py)

    return min(to_segment(ax, ay, cx, cy, dx, dy), to_segment(bx, by, cx, cy, dx, dy),
               to_segment(cx, cy, ax, ay, bx, by), to_segment(dx, dy, ax, ay, bx, by))


class AreaShape:
    """
    An area's outline in metres about `origin` (lon, lat; equirectangular:
    near enough over tens of km), its edges kept by cells of `cell` m, so that
    a building is measured against the edges near it only (a city's border
    has 10,000s of points; 「地域にまとめて紐付け…」 measures 1,000s of buildings).
    """

    def __init__(self, rings: Any, origin: Optional[tuple[float, float]] = None, cell: float = NEAR_M):
        self.rings = _clean(rings)
        if origin is None:
            origin = _centre(self.rings) or (0.0, 0.0)
        self.to = _to_local(*origin)
        self.cell = max(50.0, float(cell))
        self.local = [[self.to(x, y) for x, y in ring] for ring in self.rings]
        self.box = _box(p for ring in self.local for p in ring) if self.local else None
        self._cells: Optional[dict[tuple[int, int], list[int]]] = None
        self._rows: Optional[dict[int, list[int]]] = None
        self._edges: list[tuple[float, float, float, float]] = []

    @property
    def empty(self) -> bool:
        return self.box is None

    def _index(self) -> None:
        if self._cells is not None:
            return
        c = self.cell
        cells: dict[tuple[int, int], list[int]] = {}
        rows: dict[int, list[int]] = {}
        edges = self._edges
        for ring in self.local:
            for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1]):
                k = len(edges)
                edges.append((ax, ay, bx, by))
                i0, i1 = math.floor(min(ax, bx) / c), math.floor(max(ax, bx) / c)
                j0, j1 = math.floor(min(ay, by) / c), math.floor(max(ay, by) / c)
                for j in range(j0, j1 + 1):
                    rows.setdefault(j, []).append(k)
                if (i1 - i0 + 1) * (j1 - j0 + 1) <= 400:
                    for i in range(i0, i1 + 1):
                        for j in range(j0, j1 + 1):
                            cells.setdefault((i, j), []).append(k)
                else:  # a long edge (a country's straight border): in the cells along it
                    steps = int(math.hypot(bx - ax, by - ay) / c) + 2
                    for n in range(steps + 1):
                        t = n / steps
                        key = (math.floor((ax + t * (bx - ax)) / c), math.floor((ay + t * (by - ay)) / c))
                        for di in (-1, 0, 1):
                            for dj in (-1, 0, 1):
                                got = cells.setdefault((key[0] + di, key[1] + dj), [])
                                if not got or got[-1] != k:
                                    got.append(k)
        self._cells, self._rows = cells, rows

    def holds(self, x: float, y: float) -> bool:
        """Whether a point (local m) is inside the area (even-odd, its holes out)."""
        if self.box is None or not (self.box[0] <= x <= self.box[2] and self.box[1] <= y <= self.box[3]):
            return False
        self._index()
        inside = False
        for k in self._rows.get(math.floor(y / self.cell), ()):
            ax, ay, bx, by = self._edges[k]
            if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                inside = not inside
        return inside

    def _near_edges(self, box: Sequence[float], reach: float) -> set[int]:
        self._index()
        c = self.cell
        i0, i1 = math.floor((box[0] - reach) / c), math.floor((box[2] + reach) / c)
        j0, j1 = math.floor((box[1] - reach) / c), math.floor((box[3] + reach) / c)
        out: set[int] = set()
        if (i1 - i0 + 1) * (j1 - j0 + 1) > len(self._cells):
            for edges in self._cells.values():
                out.update(edges)
            return out
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                out.update(self._cells.get((i, j), ()))
        return out

    def relation(self, rings: Any, limit: float = NEAR_M) -> Optional[Relation]:
        """How a building's outline (lon, lat rings) stands to the area; None when it is farther than `limit` m (or has no outline)."""
        outline = _clean(rings)
        if self.box is None or not outline:
            return None
        local = [[self.to(x, y) for x, y in ring] for ring in outline]
        box = _box(p for ring in local for p in ring)
        if _box_gap(box, self.box) > limit:
            return None
        centre = _centre(local)
        if centre is not None and self.holds(*centre):
            return Relation(0.0, True)
        if any(self.holds(x, y) for ring in local for x, y in ring):
            return Relation(0.0, False)
        # The area inside the building (a small area in a large hall).
        if any(box[0] <= ring[0][0] <= box[2] and box[1] <= ring[0][1] <= box[3] and in_rings(local, *ring[0]) for ring in self.local):
            return Relation(0.0, False)
        best = math.inf
        near = self._near_edges(box, limit)
        building_edges = [(ax, ay, bx, by) for ring in local for (ax, ay), (bx, by) in zip(ring, ring[1:] + ring[:1])]
        for k in near:
            cx, cy, dx, dy = self._edges[k]
            if _box_gap(box, (min(cx, dx), min(cy, dy), max(cx, dx), max(cy, dy))) >= best:
                continue
            for ax, ay, bx, by in building_edges:
                d = _segment_gap(ax, ay, bx, by, cx, cy, dx, dy)
                if d < best:
                    best = d
                    if best == 0:
                        return Relation(0.0, False)
        return Relation(best, False) if best <= limit else None


def relation(building_rings: Any, area_rings: Any, limit: float = NEAR_M) -> Optional[Relation]:
    """How a building's outline stands to one area (both lon, lat rings); None when farther than `limit` m."""
    rings = _clean(building_rings)
    centre = _centre(rings)
    if centre is None:
        return None
    return AreaShape(area_rings, centre, cell=max(limit, 50.0)).relation(rings, limit)


@dataclass(frozen=True)
class Near:
    """Something near a building or an area (an area, a building) and how it stands to it."""
    item: Any
    relation: Relation

    @property
    def distance(self) -> float:
        return self.relation.distance

    @property
    def kind(self) -> str:
        return self.relation.kind


def nearby_areas(building_rings: Any, areas: Iterable[Any], limit: float = NEAR_M,
                 cancelled: Optional[Callable[[], bool]] = None) -> list[Near]:
    """
    The areas (core/named_areas.OrgArea, with their shapes) within `limit` m
    of a building's outline, nearest first (those meeting it: the smallest
    first, so a quay before its port before its city).
    """
    from .named_areas import size_of

    rings = _clean(building_rings)
    centre = _centre(rings)
    if centre is None:
        return []
    out = []
    for a in areas:
        if cancelled and cancelled():
            break
        if not getattr(a, "rings", None):
            continue
        r = AreaShape(a.rings, centre, cell=max(limit, 50.0)).relation(rings, limit)
        if r is not None:
            out.append((Near(a, r), size_of(a.rings)))
    out.sort(key=lambda x: (round(x[0].distance, 1), x[1], getattr(x[0].item, "name", "")))
    return [n for n, _size in out]


def nearby_buildings(area_rings: Any, buildings: Iterable[Any], limit: float = NEAR_M,
                     cancelled: Optional[Callable[[], bool]] = None) -> list[Near]:
    """
    The buildings (core/buildings.LedgerBuilding) in an area and within
    `limit` m around it: those whose centre is in it first, then by distance.
    """
    shape = AreaShape(area_rings, cell=max(limit, 50.0))
    if shape.empty:
        return []
    out = []
    for b in buildings:
        if cancelled and cancelled():
            break
        r = shape.relation(getattr(b, "rings", None), limit)
        if r is not None:
            out.append(Near(b, r))
    out.sort(key=lambda n: (not n.relation.inside, round(n.distance, 1), getattr(n.item, "name", "") or "", getattr(n.item, "id", "")))
    return out


def around_box(rings: Any, metres: float) -> Optional[tuple[float, float, float, float]]:
    """The box (west, south, east, north) of rings, `metres` wider on each side; None without rings."""
    rs = _clean(rings)
    if not rs:
        return None
    w, s, e, n = _box(p for ring in rs for p in ring)
    dy = metres / _M
    dx = metres / (_M * max(0.01, math.cos(math.radians((s + n) / 2))))
    return w - dx, s - dy, e + dx, n + dy


def distance_text(metres: float) -> str:
    """「重なる」・「350 m」・「1.2 km」."""
    if metres <= 0:
        return "重なる"
    if metres < 1000:
        return f"{max(1, round(metres)):,} m"
    return f"{metres / 1000:.1f} km"
