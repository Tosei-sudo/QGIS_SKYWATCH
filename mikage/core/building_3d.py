"""
立体の編集 (tsudo 2026-11-30 「じゃおすすめで」: 数値で形を作る＋つまんで直す;
the cards 「別ウィンドウ＋読むタブ」「プラグインからも書く」「かまぼこ屋根を足す」;
the design 「建物の立体を QGIS で編集する（設計案）」): a building's 3D made
from the ledger's numbers (core/building_shape.py) and its openings, edited
in the window 「立体の編集」 (ui/building_3d_window.py), and saved.

What is kept are the numbers and the openings: the ledger's roof
(ROOF_SHAPE, ROOF_DIRECTION), ridge and eaves (HEIGHT_M, EAVE_HEIGHT_M) and
levels, each change a row of TBL_BUILDING_CHANGE (core/buildings.py, marked
as edited by hand), and the openings' rows (TBL_BUILDING_OPENING, as 見通し
saves them). The 3D made from them is written to TBL_BUILDING_3D too (SOURCE
「MIKAGE（数値から）」) where the server takes multipatch edits: a server
that does not (its layer not editable, or the edit refused) keeps the
numbers alone and says why; ArcGIS Pro then makes the 3D from the ledger
(tools/arcgis/import_buildings.py --from-ledger). Nothing is written to try
the server first: the first save's answer tells.

A building with a 3D row made elsewhere (ArcGIS Pro, the OSM import) is
asked about before saving: its row replaced by the shape from the numbers,
or the ledger's heights alone saved (見通し then moves that 3D's eaves and
roof to them, as before).

Metres in a local frame about the outline's centre (building_shape.local_of),
z up from the building's foot.
"""
from __future__ import annotations

import copy
import math
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Optional, Sequence

from . import building_shape as bs
from . import buildings as bl
from .esri import EsriClient, EsriError, fit_value, quote
from .plan import api as sd

#: SOURCE of the 3D rows made here (the OSM import's is 「OSM…」, ArcGIS Pro's what its maker wrote).
MIKAGE_SOURCE = "MIKAGE（数値から）"
#: HEIGHT_SOURCE when the ridge was taken from 「影から高さ」.
SHADOW_SOURCE = "判読（影の長さ）"
#: A storey's height (m) when only the levels are known (the roof on top), as the OSM import's.
LEVEL_M = 3.0
#: An unknown roof's rise: half the short side × tan 30°, up to 6 m (the OSM import's).
ROOF_SLOPE = math.tan(math.radians(30))
ROOF_RISE = 6.0
#: The height (m) of a building with none known.
HEIGHT = 10.0
#: The ridge's range (m), as the ledger's check (core/buildings.check_building).
LOWEST, HIGHEST = 1.0, 1000.0
#: A door added: its width and top (m), at most this share of its wall.
DOOR_WIDTH, DOOR_TOP, DOOR_SHARE = 3.0, 2.5, 0.3
#: The kinds of openings and their states (見通し's).
KINDS = sd.OPENING_KINDS
STATES = sd.OPEN_STATES
#: The 3D rows read for a building at most.
MOST_ROWS = 50
#: Buildings asked for at once, and 3D rows a page (a LOD3 row can be hundreds of kB).
BATCH_3D = 50
PAGE_3D = 100


def round1(x: float) -> float:
    return round(x * 10) / 10


# ---- the 3D rows --------------------------------------------------------------------------------


@dataclass
class ThreeDRow:
    """A row of TBL_BUILDING_3D: its object id, LOD, base, where it came from, and its faces (local metres, z as kept)."""
    oid: Optional[int]
    building: str
    lod: int = 1
    base: Optional[float] = None
    source: str = ""
    source_date: Optional[int] = None
    polygons: list = field(default_factory=list)

    @property
    def ours(self) -> bool:
        """Made from the numbers (here or by ArcGIS Pro from the ledger)."""
        return self.source.startswith("MIKAGE")


def load_3d(client: EsriClient, s: bl.BuildingSettings, building_id: str, origin: Optional[Sequence[float]] = None,
            token: Optional[str] = None, geometry: bool = True) -> list[ThreeDRow]:
    """A building's rows in TBL_BUILDING_3D (none without the table), their faces about `origin` (lon, lat) when given."""
    t = s.three_d
    if t is None or not building_id:
        return []
    found = _read_3d(client, s, f"{t.fields['id']} = {quote(building_id)}", token, geometry)
    to_local = bs.local_of(origin) if origin is not None else None
    return [row_of(r, g, to_local) for r, g in found.get(building_id, [])]


def load_3d_of(client: EsriClient, s: bl.BuildingSettings, building_ids: Sequence[str], token: Optional[str] = None,
               cancelled: Optional[Callable[[], bool]] = None) -> dict[str, list[tuple[ThreeDRow, Any]]]:
    """
    The 3D rows of many buildings (BATCH_3D ids a query): building id →
    [(the row without its faces, its geometry as read)]; row_of() makes the
    faces about a building's centre.
    """
    t = s.three_d
    wanted = sorted({i for i in building_ids if i})
    out: dict[str, list] = {}
    if t is None:
        return out
    for k in range(0, len(wanted), BATCH_3D):
        if cancelled is not None and cancelled():
            break
        chunk = wanted[k:k + BATCH_3D]
        for bid, rows in _read_3d(client, s, f"{t.fields['id']} IN ({','.join(quote(i) for i in chunk)})", token, True,
                                  cancelled, limit=len(chunk) * 4 + 10).items():
            out.setdefault(bid, []).extend(rows)
    return out


def _read_3d(client: EsriClient, s: bl.BuildingSettings, where: str, token: Optional[str], geometry: bool,
             cancelled: Optional[Callable[[], bool]] = None, limit: int = MOST_ROWS) -> dict[str, list[tuple[ThreeDRow, Any]]]:
    t = s.three_d
    info = client.layer(t.url, token, refresh=True)
    if t.fields.get("id") not in info.field_types:
        raise EsriError(f"建物の 3D に必要な項目なし（管理者に連絡: {t.fields.get('id')}）", code="E704")
    where = bl._where(t, where)
    if geometry:
        try:
            rows = client.query_all(t.url, where, token, geometry=True, extra={"returnZ": "true", "multipatchOption": "stripMaterials"},
                                    limit=limit, cut=True, cancelled=cancelled, page=PAGE_3D)
        except EsriError as error:
            if "取消" in str(error):
                raise
            # A server that does not know the option: asked without it.
            rows = client.query_all(t.url, where, token, geometry=True, extra={"returnZ": "true"}, limit=limit, cut=True,
                                    cancelled=cancelled, page=PAGE_3D)
    else:
        rows = client.query_all(t.url, where, token, geometry=False, limit=limit, cut=True, cancelled=cancelled)
    out: dict[str, list] = {}
    for r in rows:
        a = r.get("attributes") or {}

        def get(role: str) -> Any:
            name = t.fields.get(role)
            return a.get(name) if name else None

        bid = bl._text(get("id"))
        if not bid:
            continue
        lod = bl._number(get("lod"))
        date = get("sourceDate")
        row = ThreeDRow(oid=_oid(a, info.object_id_field), building=bid, lod=int(lod) if lod else 1, base=bl._number(get("base")),
                        source=bl._text(get("source")), source_date=int(date) if isinstance(date, (int, float)) else None)
        out.setdefault(bid, []).append((row, r.get("geometry") if geometry else None))
    return out


def row_of(row: ThreeDRow, geometry: Any, to_local: Optional[Callable] = None) -> ThreeDRow:
    """A 3D row with its faces (local metres through `to_local`; none without it or a geometry)."""
    polygons = sd.multipatch_polygons(geometry, to_local) if geometry is not None and to_local is not None else []
    return replace(row, polygons=polygons)


def _oid(a: dict, oid_field: str) -> Optional[int]:
    v = a.get(oid_field)
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return int(v)
    return next((int(x) for k, x in a.items() if k.upper() in ("OBJECTID", "FID", "OID") and isinstance(x, (int, float))), None)


def write_problem(client: EsriClient, s: bl.BuildingSettings, token: Optional[str] = None) -> Optional[str]:
    """
    Why the 3D cannot be written ("" when it may be tried; None without the
    table): the layer not a multipatch, or not editable as the service says.
    """
    t = s.three_d
    if t is None:
        return None
    try:
        info = client.layer(t.url, token, refresh=True)
    except EsriError as error:
        return f"3D の表は読み込み不可: {error}"
    if info.geometry_type and info.geometry_type != "esriGeometryMultiPatch":
        return f"3D の表がマルチパッチ以外（{info.geometry_type}）"
    caps = info.raw.get("capabilities")
    if isinstance(caps, str) and caps.strip():
        words = {w.strip().lower() for w in caps.split(",")}
        if not words & {"create", "update", "editing"}:
            return f"3D の表は編集不可の設定（サービスの機能: {caps}）"
    if info.raw.get("allowGeometryUpdates") is False:
        return "3D の表は形の変更不可の設定（allowGeometryUpdates）"
    if t.fields.get("id") not in info.field_types:
        return f"3D の表に {t.fields.get('id')} なし"
    return ""


def multipatch(made: bs.Made, origin: Sequence[float], base: float = 0.0) -> dict:
    """The faces as a multipatch's Esri JSON (rings: an outer ring, then its holes, each closed; lon, lat and z = base + height)."""
    rings = []
    for f in made.faces:
        for r in f["rings"]:
            pts = []
            for x, y, z in r:
                lon, lat = bs.lon_lat_of(origin, x, y)
                pts.append([round(lon, 9), round(lat, 9), round(base + z, 3)])
            if len(pts) >= 3:
                rings.append(pts + [list(pts[0])])
    return {"hasZ": True, "hasM": False, "rings": rings, "spatialReference": {"wkid": 4326}}


# ---- the shape being edited ---------------------------------------------------------------------


@dataclass
class Opened:
    """A door or window in the window: its wall (edge of the outer ring), middle along it (0–1), width, bottom and top (m)."""
    id: str
    edge: int
    t: float
    width: float
    bottom: float
    top: float
    kind: str = "扉"
    state: str = sd.UNKNOWN
    name: str = ""
    #: The row as read (None: added in the window).
    row: Optional[sd.Opening] = None

    def values(self) -> tuple:
        return (self.edge, round(self.t, 5), round(self.width, 3), round(self.bottom, 3), round(self.top, 3), self.kind, self.state,
                self.name)


@dataclass
class Model:
    """A building's shape as the window edits it."""
    building: bl.LedgerBuilding
    origin: tuple
    outer: list
    inners: list
    roof: str = "flat"
    direction: Optional[float] = None
    height: float = HEIGHT
    eave: float = HEIGHT
    levels: Optional[int] = None
    openings: list = field(default_factory=list)
    #: The building's openings not on its outline's walls (left as they are).
    off_wall: list = field(default_factory=list)
    #: Rows taken off in the window (deleted when saved).
    removed: list = field(default_factory=list)
    #: HEIGHT_SOURCE to write with the ridge ("" leaves it).
    height_source: str = ""

    def copy(self) -> "Model":
        return copy.deepcopy(self)

    @property
    def eave_used(self) -> float:
        """The eaves the shape is made with: the ridge for a flat roof."""
        return self.height if self.roof == "flat" else min(self.eave, self.height)

    @property
    def directed(self) -> bool:
        return self.roof in bs.DIRECTED

    def made(self) -> bs.Made:
        doors = [bs.Door(o.id, o.edge, o.t, o.width, o.top, o.bottom, self.label(o)) for o in self.openings]
        return bs.volume_faces(self.outer, self.inners, 0.0, self.eave_used, self.height, self.roof,
                               self.direction if self.directed else None, doors)

    def label(self, o: Opened) -> str:
        """「扉 2」: its name, else its kind and its number among that kind."""
        if o.name:
            return o.name
        same = [x for x in self.openings if x.kind == o.kind]
        return f"{o.kind} {same.index(o) + 1}" if o in same else o.kind

    def find(self, opening_id: str) -> Optional[Opened]:
        return next((o for o in self.openings if o.id == opening_id), None)

    def wall(self, edge: int) -> tuple:
        """A wall's ends, length, unit vector along it and the way out of it."""
        p, q = self.outer[edge], self.outer[(edge + 1) % len(self.outer)]
        length = math.hypot(q[0] - p[0], q[1] - p[1]) or 1e-9
        e = ((q[0] - p[0]) / length, (q[1] - p[1]) / length)
        return p, q, length, e, (e[1], -e[0])

    def edge_azimuth(self, edge: int) -> float:
        _p, _q, _length, e, _n = self.wall(edge)
        return math.degrees(math.atan2(e[0], e[1])) % 360

    def auto_direction(self, made: Optional[bs.Made] = None) -> Optional[float]:
        """The way the ridge runs (a skillion: slopes down) when ROOF_DIRECTION is empty, as the shape takes it."""
        if not self.directed:
            return None
        made = made or self.made()
        if made.slope is not None:
            up = made.slope[0]
            return math.degrees(math.atan2(-up[0], -up[1])) % 360
        frame = made.frame or bs.frame_of(self.outer)
        if frame is None:
            return None
        return math.degrees(math.atan2(frame.a[0], frame.a[1])) % 180

    def add_opening(self, edge: int, t: float, opening_id: Optional[str] = None) -> Opened:
        """A door added on a wall (DOOR_WIDTH × DOOR_TOP, smaller on a short wall or under low eaves)."""
        _p, _q, length, _e, _n = self.wall(edge)
        width = round1(min(DOOR_WIDTH, max(0.8, length * DOOR_SHARE)))
        half = width / 2 / length
        o = Opened(opening_id or sd.new_sight_id(), edge, min(max(t, half + 0.01), 1 - half - 0.01), width, 0.0,
                   round1(max(0.6, min(DOOR_TOP, self.eave_used - 0.3))))
        self.openings.append(o)
        return o

    def remove_opening(self, opening_id: str) -> None:
        o = self.find(opening_id)
        if o is None:
            return
        self.openings.remove(o)
        if o.row is not None and o.row.oid is not None:
            self.removed.append(o.row)

    def set_roof(self, roof: str) -> None:
        """A roof's shape chosen: a sloping one gets eaves below the ridge when they were at it."""
        self.roof = roof
        if roof != "flat" and self.eave >= self.height - 0.05:
            self.eave = round1(max(0.5, self.height - default_rise(self.outer)))

    def set_height(self, height: float) -> None:
        self.height = min(max(round(height, 2), LOWEST), HIGHEST)
        if self.eave > self.height or self.roof == "flat":
            self.eave = self.height

    def set_eave(self, eave: float) -> None:
        self.eave = min(max(round(eave, 2), 0.5), self.height)

    def differences(self, before: "Model") -> list[str]:
        """What changed since `before` (labels), empty for nothing."""
        out = []
        if self.roof != before.roof:
            out.append("屋根の形")
        if self.directed and not _same_number(self.direction, before.direction):
            out.append("棟の向き")
        if abs(self.height - before.height) > 1e-6:
            out.append("棟の高さ")
        if abs(self.eave_used - before.eave_used) > 1e-6:
            out.append("軒の高さ")
        if self.levels != before.levels:
            out.append("階数")
        old = {o.id: o.values() for o in before.openings}
        new = {o.id: o.values() for o in self.openings}
        if old != new:
            out.append("開口部")
        return out


def _same_number(a: Optional[float], b: Optional[float]) -> bool:
    return (a is None and b is None) or (a is not None and b is not None and abs(a - b) <= 1e-6)


def default_rise(outer: Sequence) -> float:
    """An unknown roof's rise: half the outline's short side × tan 30°, up to ROOF_RISE (m)."""
    frame = bs.frame_of(outer)
    if frame is None:
        return 0.0
    return round1(min(ROOF_RISE, min(frame.hu, frame.hv) * ROOF_SLOPE))


def model_of(building: bl.LedgerBuilding, openings: Sequence[sd.Opening] = (), rows: Sequence[ThreeDRow] = ()) -> Optional[Model]:
    """
    A building's shape to edit: its outline about its centre, its roof
    (empty: flat), its ridge (HEIGHT_M; else its 3D's, else levels × 3 m
    with the roof on top, else 10 m), its eaves (EAVE_HEIGHT_M; else below
    the ridge by the roof's rise) and its openings on its walls. None
    without an outline.
    """
    centre = building.centre
    rings = bl.clean_rings(building.rings)
    if centre is None or not rings:
        return None
    to_local = bs.local_of(centre)
    outer, inners = bs.outline_rings([[to_local(x, y) for x, y in r] for r in rings])
    if len(outer) < 3:
        return None
    roof = bs.shape_key(building.roof_shape) or "flat"
    rise = default_rise(outer) if roof != "flat" else 0.0
    height = building.height
    if height is None:
        tops = [max(p[2] for poly in r.polygons for ring in poly for p in ring) - min(p[2] for poly in r.polygons for ring in poly for p in ring)
                for r in rows if r.polygons]
        if tops:
            height = round(max(tops), 2)
        elif building.levels:
            height = building.levels * LEVEL_M + rise
        else:
            height = HEIGHT
    height = min(max(float(height), LOWEST), HIGHEST)
    if building.eave is not None:
        eave = min(float(building.eave), height)
    else:
        eave = round1(max(0.5, height - rise)) if roof != "flat" else height
    m = Model(building=building, origin=tuple(centre), outer=list(outer), inners=[list(r) for r in inners], roof=roof,
              direction=building.roof_direction if roof in bs.DIRECTED else None, height=height, eave=eave, levels=building.levels)
    for o in openings:
        hit = None
        if o.line:
            hit = bs.on_wall(outer, to_local(*o.line[0]), to_local(*o.line[1]))
        if hit is None:
            m.off_wall.append(o)
            continue
        edge, t, width = hit
        m.openings.append(Opened(o.id, edge, t, round(width, 2), max(0.0, o.bottom), o.top, o.kind if o.kind in KINDS else "その他",
                                 o.state if o.state in STATES else sd.UNKNOWN, o.name, o))
    return m


def opening_row(m: Model, o: Opened, source: str = "") -> sd.Opening:
    """An opening as its row (TBL_BUILDING_OPENING): its line on the wall (lon, lat), facing out of the wall, bottom and top."""
    p, _q, length, e, n = m.wall(o.edge)
    s0 = max(0.0, o.t * length - o.width / 2)
    s1 = min(length, o.t * length + o.width / 2)
    a = bs.lon_lat_of(m.origin, p[0] + e[0] * s0, p[1] + e[1] * s0)
    b = bs.lon_lat_of(m.origin, p[0] + e[0] * s1, p[1] + e[1] * s1)
    facing = round(math.degrees(math.atan2(n[0], n[1])) % 360, 1)
    base = o.row or sd.Opening(id=o.id, facing=facing, top=o.top)
    out = replace(base, facing=facing, top=round(o.top, 2), bottom=round(max(0.0, o.bottom), 2), kind=o.kind, name=o.name,
                  building=m.building.id, state=o.state, line=((round(a[0], 9), round(a[1], 9)), (round(b[0], 9), round(b[1], 9))))
    if o.row is None or o.row.state != o.state:
        out = replace(out, state_date=int(time.time() * 1000), state_source=source or "立体の編集")
    return out


# ---- saving -------------------------------------------------------------------------------------


@dataclass
class ShapeSaved:
    """What saving did: the ledger as saved and its change rows, the openings, and the 3D."""
    building: bl.LedgerBuilding
    changes: list = field(default_factory=list)
    #: Change rows not written (core/buildings.Saved.problem).
    problem: str = ""
    openings_saved: int = 0
    openings_removed: int = 0
    problems: list = field(default_factory=list)
    #: What came of the 3D: written, not written and why ("" when not asked or no table).
    three_d: str = ""
    wrote_3d: bool = False
    #: The openings as saved (their object ids), the window's model after saving.
    model: Optional[Model] = None

    def text(self) -> str:
        parts = [f"「{self.building.label}」の立体を保存（変更の記録 {len(self.changes)} 件"]
        if self.openings_saved or self.openings_removed:
            parts[0] += f"・開口部 {self.openings_saved} 件を保存" + (f"・{self.openings_removed} 件を削除" if self.openings_removed else "")
        parts[0] += "）"
        if self.three_d:
            parts.append(self.three_d)
        if self.problem:
            parts.append(self.problem)
        parts += self.problems
        return "。".join(parts)


def ledger_value(m: Model, heights_only: bool = False) -> bl.LedgerBuilding:
    """The ledger's row as the model says (the roof's shape and way kept as they were with `heights_only`)."""
    b = m.building
    flat_eave = None if b.eave is None else round(m.height, 2)
    out = replace(b, height=round(m.height, 2), eave=round(m.eave_used, 2) if m.roof != "flat" else flat_eave, levels=m.levels)
    if not heights_only:
        out = replace(out, roof_shape=bs.ROOF_NAMES[m.roof], roof_direction=None if not m.directed or m.direction is None
                      else round(m.direction % 360, 1))
    if m.height_source and (b.height is None or abs(out.height - b.height) > 1e-6):
        out = replace(out, height_source=m.height_source)
    return out


def save_model(client: EsriClient, s: bl.BuildingSettings, m: Model, before: Model, source: str = "", image: str = "",
               heights_only: bool = False, token: Optional[str] = None) -> ShapeSaved:
    """
    Saves the shape: the ledger (its changes kept in TBL_BUILDING_CHANGE,
    marked as edited by hand), the openings added, changed and taken off,
    and the 3D made from them in TBL_BUILDING_3D (replacing the building's
    rows) unless `heights_only` (a 3D made elsewhere kept).
    """
    saved = bl.save_building(client, s, ledger_value(m, heights_only), m.building, source, image, token)
    out = ShapeSaved(saved.building, saved.changes, saved.problem)
    after = m.copy()
    after.building = saved.building
    after.removed = []
    # The openings.
    old = {o.id: o.values() for o in before.openings}
    sight = s.sight()
    for o in after.openings:
        if o.row is not None and old.get(o.id) == o.values():
            continue
        if s.openings is None:
            out.problems.append("開口部の表なし（管理者に連絡: buildings.openings）。開口部は未保存")
            break
        try:
            o.row = sd.save_opening(client, sight, opening_row(after, o, source), token, o.row)
            out.openings_saved += 1
        except (EsriError, ValueError) as error:
            out.problems.append(f"開口部「{after.label(o)}」を保存できなかった: {error}")
    for row in m.removed:
        try:
            sd.delete_opening(client, sight, row, token)
            out.openings_removed += 1
        except EsriError as error:
            out.problems.append(f"開口部の削除に失敗: {error}")
    # The 3D.
    if not heights_only:
        out.three_d, out.wrote_3d = write_3d(client, s, after, token)
    out.model = after
    return out


def write_3d(client: EsriClient, s: bl.BuildingSettings, m: Model, token: Optional[str] = None) -> tuple[str, bool]:
    """The shape written to TBL_BUILDING_3D in the place of the building's rows: what came of it, and whether it was written."""
    problem = write_problem(client, s, token)
    if problem is None:
        return "", False
    fallback = "台帳の数値は保存済み（見通しは数値から計算。3D の表は ArcGIS Pro の import_buildings.py --from-ledger で作り直し可能）"
    if problem:
        return f"3D の表には未反映: {problem}。{fallback}", False
    t = s.three_d
    made = m.made()
    base = m.building.base if m.building.base is not None else 0.0
    try:
        layer = client.layer(t.url, token, refresh=True)
        rows = load_3d(client, s, m.building.id, token=token, geometry=False)
        values = {"id": m.building.id, "name": m.building.name or None, "lod": made.lod, "base": base, "source": MIKAGE_SOURCE,
                  "sourceDate": bl.now_ms()}
        attributes = {}
        for role, v in values.items():
            name = t.fields.get(role)
            if name and name in layer.field_types:
                if isinstance(v, str) and layer.field_lengths.get(name):
                    v = v[:layer.field_lengths[name]]
                attributes[name] = fit_value(v, layer.field_types[name])
        feature = {"attributes": attributes, "geometry": multipatch(made, m.origin, base)}
        keep = next((r for r in rows if r.oid is not None), None)
        if keep is not None:
            feature["attributes"][layer.object_id_field] = keep.oid
            result = client.apply_edits(t.url, updates=[feature], deletes=[r.oid for r in rows if r is not keep and r.oid is not None],
                                        token=token)
            first = (result.update_results or [{}])[0]
        else:
            result = client.apply_edits(t.url, adds=[feature], token=token)
            first = (result.add_results or [{}])[0]
    except EsriError as error:
        return f"3D の表への書き込みに失敗（サーバーの応答: {error}）。{fallback}", False
    if not first.get("success"):
        why = (first.get("error") or {}).get("description") or "理由なし"
        return f"3D の表への書き込みに失敗（サーバーの応答: {why}）。{fallback}", False
    return f"3D の表に書き込み済み（LOD {made.lod}）", True


# ---- what the dock shows ------------------------------------------------------------------------


def shape_source(building: bl.LedgerBuilding, rows: Sequence[ThreeDRow]) -> str:
    """Where 見通し takes the building's shape from (the order of core/plan/sight_data.load_buildings)."""
    if building.demolished:
        return "なし（解体済み）"
    if bs.shape_key(building.roof_shape):
        return "数値から作成（屋根の形と高さ）"
    row = next((r for r in rows if r.polygons), None)
    if row is not None:
        return f"3D の表（{row.source or '出典なし'}）"
    # Rows read with their shapes, none of them readable: said, not passed off as a plain box.
    unread = "。3D の表に行はあるが、形は読み込み不可" if rows else ""
    if building.height:
        return f"箱（外形と高さ{unread}）"
    return f"なし（高さなし{unread}）"


def shown_row(rows: Sequence[ThreeDRow]) -> Optional[ThreeDRow]:
    """The 3D row a building is shown with: the finest (highest LOD) with faces, the first of those."""
    with_faces = [r for r in rows if r.polygons]
    return max(with_faces, key=lambda r: r.lod) if with_faces else None


def _foot(row: ThreeDRow) -> float:
    """A 3D row's foot (its z of the ground): its BASE when within 0.5 m of its lowest point, else that point."""
    low = min(p[2] for poly in row.polygons for ring in poly for p in ring)
    return row.base if row.base is not None and abs(row.base - low) < 0.5 else low


def three_d_height(row: Optional[ThreeDRow]) -> Optional[float]:
    """A 3D row's height from its foot to its top (m), None without faces."""
    if row is None or not row.polygons:
        return None
    return round(max(p[2] for poly in row.polygons for ring in poly for p in ring) - _foot(row), 2)


def height_gap(building: bl.LedgerBuilding, rows: Sequence[ThreeDRow]) -> Optional[tuple[float, float]]:
    """
    (ledger, 3D) heights when a 3D made elsewhere is shown as it is and its
    height is not the ledger's (more than 0.1 m apart); None otherwise.
    """
    row = shown_row(rows)
    if row is None or row.ours or building.height is None or bs.shape_key(building.roof_shape):
        return None
    top = three_d_height(row)
    if top is None or abs(top - building.height) <= 0.1:
        return None
    return float(building.height), top


def shown_faces(building: bl.LedgerBuilding, rows: Sequence[ThreeDRow], model: Optional[Model],
                openings: Sequence[sd.Opening] = ()) -> tuple[list, int]:
    """
    The faces the dock's preview draws (local metres, z from the foot) and
    their LOD: from the numbers when the roof's shape is set, else the
    finest 3D row, else the box. A 3D made elsewhere (PLATEAU, ArcGIS Pro…)
    is shown as it is (tsudo 2026-12-06: 外部から流し込んだ LOD3 をちゃんと
    表示); one made from the ledger (SOURCE 「MIKAGE…」) has its roof moved
    to the ledger's height, as 見通し does. Each face's kind: roof, wall or
    floor (_kinds); the openings of the table come as boards (kind
    "opening", their id, kind and state) where the 3D's walls are.
    """
    if model is None:
        return [], 0
    row = shown_row(rows)
    if bs.shape_key(building.roof_shape) or row is None:
        if not bs.shape_key(building.roof_shape) and not building.height:
            return [], 0
        made = model.made()
        return [f for f in made.faces if f["kind"] != "floor"], made.lod
    foot = _foot(row)
    polygons = [[[(x, y, z - foot) for x, y, z in ring] for ring in poly] for poly in row.polygons]
    if building.height and row.ours:
        polygons, _moved = sd.lift_roof(polygons, 0.0, building.height)
    faces = [{"kind": kind, "rings": poly} for kind, poly in zip(_kinds(polygons), polygons)]
    return faces + boards(openings, model.origin), row.lod


def boards(openings: Sequence[sd.Opening], origin: Sequence[float]) -> list:
    """The openings of the table as boards in their walls (local metres about `origin`): kind "opening", their id, kind and state."""
    out = []
    for o in openings:
        rect = sd.opening_rect(o, origin)
        if rect is None or rect.width < 0.05 or o.top - o.bottom < 0.05:
            continue
        (ax, ay), (bx, by) = rect.a, rect.b
        ring = [(ax, ay, o.bottom), (bx, by, o.bottom), (bx, by, o.top), (ax, ay, o.top)]
        out.append({"kind": "opening", "rings": [ring], "id": o.id, "what": o.kind, "state": o.state})
    return out


def _kinds(polygons: Sequence) -> list[str]:
    """
    The kinds of a 3D's faces for drawing (a multipatch keeps none, and its
    rings may run either way): a face steeper than about 70° is a wall; a
    flatter one is a floor on the ground (within 0.3 m) or mostly under
    another face of the building (a terrace under the roof, a soffit), else
    a roof (a penthouse on part of it leaves it a roof).
    """
    flat = [abs(bs.newell(poly[0])[2]) > 0.3 for poly in polygons]
    covers = [(j, [(p[0], p[1]) for p in poly[0]]) for j, poly in enumerate(polygons) if flat[j]]
    kinds = []
    for i, poly in enumerate(polygons):
        if not flat[i]:
            kinds.append("wall")
            continue
        ring = poly[0]
        if max(p[2] for p in ring) < 0.3:
            kinds.append("floor")
            continue
        xy = [(p[0], p[1]) for p in ring]
        cx, cy = sum(p[0] for p in xy) / len(xy), sum(p[1] for p in xy) / len(xy)
        # Points across the face: its middle and halfway from it to each corner (those inside it).
        step = max(1, len(xy) // 12)
        probes = [(cx, cy)] + [((cx + x) / 2, (cy + y) / 2) for x, y in xy[::step]]
        probes = [q for q in probes if _in_xy(q[0], q[1], xy)] or [(cx, cy)]
        under = 0
        for qx, qy in probes:
            z = _z_at(ring, qx, qy)
            if any(j != i and _in_xy(qx, qy, other) and _z_at(polygons[j][0], qx, qy) > z + 0.3 for j, other in covers):
                under += 1
        kinds.append("floor" if under * 2 > len(probes) else "roof")
    return kinds


def _in_xy(x: float, y: float, ring: Sequence) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        (ax, ay), (bx, by) = ring[i], ring[j]
        if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
            inside = not inside
        j = i
    return inside


def _z_at(ring: Sequence, x: float, y: float) -> float:
    """The height of a flat-ish face's plane above (x, y)."""
    n = bs.newell(ring)
    if abs(n[2]) < 1e-9:
        return max(p[2] for p in ring)
    p = ring[0]
    return p[2] - (n[0] * (x - p[0]) + n[1] * (y - p[1])) / n[2]

