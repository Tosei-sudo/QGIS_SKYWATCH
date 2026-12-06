"""
「3D マップで見る」 (tsudo 2026-12-06 「建物の立体表示、編集はできなくていいから
外部から流し込んだLOD3とかちゃんと表示できない？」; cards 「立体タブ＋3D マップ」,
「SDE の 3D の表だけ」): the buildings of the map's view as faces for QGIS's
own 3D map view, which draws them properly (by depth, lit, over the images
draped on the ground) where the plugin only lists them.

QGIS reads no multipatch from a feature service (QgsArcGisRestUtils has no
such geometry), so the plugin reads TBL_BUILDING_3D itself and gives QGIS
each building's faces as polygons in 3D: one piece per building and kind
(roofs, walls, floors, and the openings of TBL_BUILDING_OPENING as boards:
windows, doors, open ones), lon, lat and the height above the building's
foot (the 3D view puts them on its ground). A building is shown as the
「立体」 tab shows it (building_3d.shown_faces): the finest 3D row as it is
(one made from the ledger moved to its height), else the shape from its
numbers or its box; none when demolished or without a height.

At most MOST buildings, the nearest to the view's middle. Plain Python.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Optional, Sequence

from . import building_3d as b3
from . import building_shape as bs
from . import buildings as bl
from .esri import EsriClient, quote
from .plan import api as sd

#: Buildings shown at most.
MOST = 1000
#: The pieces' kinds (the value of KIND in the layer): a face's, and an opening's board by its state and kind.
ROOF, WALL, FLOOR = "屋根", "壁", "床"
WINDOW, DOOR, OPEN, OTHER = "窓", "扉", "開口部（開）", "開口部"
KINDS = (ROOF, WALL, FLOOR, WINDOW, DOOR, OPEN, OTHER)
_FACE_KINDS = {"roof": ROOF, "wall": WALL, "floor": FLOOR}


@dataclass
class Piece:
    """A building's faces of one kind: polygons (outer ring, then holes) of (lon, lat, height above its foot)."""
    building: str
    name: str
    kind: str
    lod: int
    source: str
    polygons: list = field(default_factory=list)


@dataclass
class Scene:
    """What was read for the 3D map: the pieces, the buildings shown, those left out (more than MOST) and why some are not shown."""
    pieces: list = field(default_factory=list)
    shown: int = 0
    left_out: int = 0
    no_height: int = 0
    demolished: int = 0
    with_3d: int = 0
    problems: list = field(default_factory=list)

    def text(self) -> str:
        parts = [f"{self.shown} 棟（3D の表から {self.with_3d} 棟）"]
        if self.left_out:
            parts.append(f"地図の中心から遠い {self.left_out} 棟は出していない（{MOST} 棟まで）")
        if self.no_height:
            parts.append(f"高さがない {self.no_height} 棟は出していない")
        return "・".join(parts)


def board_kind(what: str, state: str) -> str:
    """An opening's board's kind: an open one, else a window, a door, or another opening."""
    if state == sd.OPEN:
        return OPEN
    return WINDOW if what == "窓" else DOOR if what == "扉" else OTHER


def nearest_first(buildings: Sequence[bl.LedgerBuilding], centre: Sequence[float], most: int = MOST
                  ) -> tuple[list[bl.LedgerBuilding], int]:
    """The buildings with an outline, the nearest to `centre` (lon, lat) first, `most` of them; and how many were left out."""
    lon0, lat0 = float(centre[0]), float(centre[1])
    kx = math.cos(math.radians(lat0))
    placed = [b for b in buildings if b.centre is not None]
    placed.sort(key=lambda b: ((b.centre[0] - lon0) * kx) ** 2 + (b.centre[1] - lat0) ** 2)
    return placed[:most], max(0, len(placed) - most)


def pieces_of(building: bl.LedgerBuilding, rows: Sequence[b3.ThreeDRow], openings: Sequence[sd.Opening] = ()) -> list[Piece]:
    """A building's pieces (rows with their faces about its centre): as the 「立体」 tab shows it, in lon, lat."""
    model = b3.model_of(building, openings, rows)
    if model is None or building.demolished:
        return []
    faces, lod = b3.shown_faces(building, rows, model, openings)
    if not faces:
        return []
    row = b3.shown_row(rows)
    source = row.source if row is not None and not bs.shape_key(building.roof_shape) else ""
    what = {o.id: o.kind for o in model.openings}
    states = {o.id: o.state for o in model.openings}
    origin = model.origin
    by_kind: dict[str, list] = {}

    def put(kind: str, rings: Sequence) -> None:
        polygon = []
        for ring in rings:
            pts = [(*bs.lon_lat_of(origin, p[0], p[1]), round(float(p[2]), 3)) for p in ring]
            if len(pts) >= 3:
                polygon.append([(round(x, 9), round(y, 9), z) for x, y, z in pts])
        if polygon:
            by_kind.setdefault(kind, []).append(polygon)

    for f in faces:
        rings = f["rings"]
        if f["kind"] == "opening":
            put(board_kind(f.get("what", ""), f.get("state", "")), rings[:1])
            continue
        put(_FACE_KINDS.get(f["kind"], WALL), rings)
        # The holes of a shape made from the numbers: its doors and windows, as boards.
        for k, hole in enumerate(f.get("holes") or []):
            if k + 1 < len(rings):
                put(board_kind(what.get(hole, ""), states.get(hole, "")), [rings[k + 1]])
    return [Piece(building.id, building.name, kind, lod, source, polygons) for kind, polygons in by_kind.items()]


def load_openings_of(client: EsriClient, s: bl.BuildingSettings, building_ids: Sequence[str], token: Optional[str] = None,
                     cancelled: Optional[Callable[[], bool]] = None) -> dict[str, list[sd.Opening]]:
    """The openings (TBL_BUILDING_OPENING) of many buildings: building id → openings."""
    o = s.openings
    out: dict[str, list] = {}
    if o is None:
        return out
    info = client.layer(o.url, token, refresh=True)
    if o.fields.get("building") not in info.field_types:
        return out
    wanted = sorted({i for i in building_ids if i})
    for k in range(0, len(wanted), bl.BATCH):
        if cancelled is not None and cancelled():
            break
        chunk = wanted[k:k + bl.BATCH]
        where = bl._where(o, f"{o.fields['building']} IN ({','.join(quote(i) for i in chunk)})")
        for r in client.query_all(o.url, where, token, geometry=True, limit=len(chunk) * 200, cut=True, cancelled=cancelled):
            x = sd.opening_of(r, o.fields, info.object_id_field)
            if x is not None and x.building:
                out.setdefault(x.building, []).append(x)
    return out


def load_scene(client: EsriClient, s: bl.BuildingSettings, box: Sequence[float], token: Optional[str] = None,
               most: int = MOST, cancelled: Optional[Callable[[], bool]] = None) -> Scene:
    """
    The buildings meeting `box` (west, south, east, north) as pieces for the
    3D map: their ledger rows, 3D rows and openings, `most` buildings at
    most (the nearest to the box's middle). A 3D or openings table that
    cannot be read is said in `problems`; the ledger's shapes are shown then.
    """
    w, south, e, n = (float(v) for v in box)
    found = bl.load_in_box(client, s, box, token, cancelled=cancelled)
    chosen, left_out = nearest_first(found, ((w + e) / 2, (south + n) / 2), most)
    scene = Scene(left_out=left_out)
    ids = [b.id for b in chosen]
    raw: dict = {}
    if s.three_d is not None:
        try:
            raw = b3.load_3d_of(client, s, ids, token, cancelled)
        except Exception as error:  # noqa: BLE001 (an Esri error: the ledger's shapes still shown)
            scene.problems.append(f"3D: {error}")
    openings: dict = {}
    try:
        openings = load_openings_of(client, s, ids, token, cancelled)
    except Exception as error:  # noqa: BLE001
        scene.problems.append(f"開口部: {error}")
    for b in chosen:
        if cancelled is not None and cancelled():
            break
        if b.demolished:
            scene.demolished += 1
            continue
        to_local = bs.local_of(b.centre)
        rows = [b3.row_of(r, g, to_local) for r, g in raw.get(b.id, [])]
        pieces = pieces_of(b, rows, openings.get(b.id, []))
        if not pieces:
            scene.no_height += 1
            continue
        scene.pieces += pieces
        scene.shown += 1
        if b3.shown_row(rows) is not None and not bs.shape_key(b.roof_shape):
            scene.with_3d += 1
    return scene
