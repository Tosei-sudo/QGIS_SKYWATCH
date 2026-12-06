"""
外部の LOD3 を正しく表示する (tsudo 2026-12-06 「建物の立体表示、編集はできなくて
いいから外部から流し込んだLOD3とかちゃんと表示できない？」; cards 「立体タブ＋3D
マップ」「SDE の 3D の表だけ」): faces drawn by depth pixel by pixel
(core/zbuffer.py), a 3D made elsewhere shown as it is with its openings as
boards and its faces' kinds told by where they lie (core/building_3d.py),
and the map's buildings as pieces for QGIS's 3D map (core/building_scene.py).
"""
import math

import numpy as np
import pytest

from mikage.core import building_3d as b3
from mikage.core import building_scene as bscene
from mikage.core import building_shape as bs
from mikage.core import buildings as bl
from mikage.core import zbuffer as zb
from mikage.core.esri import EsriClient
from mikage.core.plan import sight_data as sd
from mikage.core.training import sample
from mikage.tests.building_fakes import REST, add_building_layers
from mikage.tests.fake_esri import FakeEsri

SETTINGS = bl.building_settings_of({"url": f"{REST}/2", "changes": f"{REST}/5", "threeD": f"{REST}/3", "areaLinks": f"{REST}/4",
                                    "openings": f"{REST}/0"}, [])


def camera(w=200, h=150, yaw=35.0, pitch=30.0, dist=60.0, target=(0.0, 0.0, 3.0)):
    """BuildingView's camera (ui/building_view.py) without a widget."""
    cp, sp = math.cos(math.radians(pitch)), math.sin(math.radians(pitch))
    sy, cy = math.sin(math.radians(yaw)), math.cos(math.radians(yaw))
    eye = (target[0] - dist * cp * sy, target[1] - dist * cp * cy, target[2] + dist * sp)
    f = tuple((target[i] - eye[i]) / dist for i in range(3))
    r = (f[1], -f[0], 0.0)
    rl = math.hypot(r[0], r[1])
    r = (r[0] / rl, r[1] / rl, 0.0)
    u = (r[1] * f[2] - r[2] * f[1], r[2] * f[0] - r[0] * f[2], r[0] * f[1] - r[1] * f[0])
    return {"eye": eye, "f": f, "r": r, "u": u, "fpx": min(w, h) * 1.25, "w": w, "h": h}


def box_faces(x0, y0, x1, y1, z0, z1):
    """A box's six faces (outer rings)."""
    c = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    faces = [[(x, y, z1) for x, y in c], [(x, y, z0) for x, y in reversed(c)]]
    for i in range(4):
        (ax, ay), (bx, by) = c[i], c[(i + 1) % 4]
        faces.append([(ax, ay, z0), (bx, by, z0), (bx, by, z1), (ax, ay, z1)])
    return [[f] for f in faces]


def project(cam, p):
    d = [p[i] - cam["eye"][i] for i in range(3)]
    z = sum(d[i] * cam["f"][i] for i in range(3))
    x = cam["w"] / 2 + sum(d[i] * cam["r"][i] for i in range(3)) * cam["fpx"] / z
    y = cam["h"] / 2 - sum(d[i] * cam["u"][i] for i in range(3)) * cam["fpx"] / z
    return int(x), int(y)


def test_the_nearest_face_at_each_pixel():
    # A big roof slab over a pillar: seen from above, the roof hides the pillar however their middles lie.
    roof = [{"rings": [[(-10, -10, 6), (10, -10, 6), (10, 10, 6), (-10, 10, 6)]]}]
    pillar = [{"rings": p} for p in box_faces(4, -9, 5, -8, 0, 5.9)]
    faces = roof + pillar
    cam = camera(pitch=60)
    ids = zb.nearest_faces(*zb.triangles_of(faces), cam, cam["w"], cam["h"])
    x, y = project(cam, (4.5, -8.5, 5.9))
    assert ids[y, x] == 0
    # From below the roof's edge, looking across: the pillar's side is seen.
    low = camera(pitch=3, target=(4.5, -8.5, 2.0), dist=30)
    ids = zb.nearest_faces(*zb.triangles_of(faces), low, low["w"], low["h"])
    x, y = project(low, (4.5, -8.5, 2.0))
    assert ids[y, x] >= 1
    # Nothing behind the eye, nothing outside the view.
    assert (ids == -1).any()


def test_render_colours_edges_and_smooth_edges():
    faces = [{"rings": p} for p in box_faces(-5, -5, 5, 5, 0, 8)]
    colors = [(200, 100, 50)] * 6
    cam = camera()
    drawn = zb.render(faces, colors, cam)
    assert drawn.rgba.shape == (150, 200, 4) and drawn.faces.shape == (150, 200)
    on = drawn.rgba[..., 3] == 255
    assert on.any() and (drawn.rgba[..., 3] == 0).any()
    # A face's inside is its colour; where two faces meet, darker.
    edge = zb.edges(drawn.faces)
    inside = on & ~edge
    assert tuple(drawn.rgba[inside][0][:3]) == (200, 100, 50)
    assert (drawn.rgba[edge][:, 0] < 200).all()
    # Twice the size made small again: the same picture with soft edges (alpha between 0 and 255).
    smooth = zb.render(faces, colors, cam, scale=2)
    assert smooth.rgba.shape == (150, 200, 4) and smooth.faces.shape == (300, 400)
    alpha = smooth.rgba[..., 3]
    assert ((alpha > 0) & (alpha < 255)).any()


def test_a_board_in_its_wall_comes_in_front():
    wall = {"rings": [[(-5, 0, 0), (5, 0, 0), (5, 0, 6), (-5, 0, 6)]]}
    board = {"rings": [[(-1, 0, 0), (1, 0, 0), (1, 0, 2.5), (-1, 0, 2.5)]]}
    cam = camera(yaw=0, pitch=10, target=(0, 0, 2), dist=25)
    tris = zb.triangles_of([wall, board])
    ids = zb.nearest_faces(*tris, cam, cam["w"], cam["h"], bias=np.array([0.0, 0.03]))
    x, y = project(cam, (0, 0, 1.2))
    assert ids[y, x] == 1
    # A wall with a hole: the hole is not filled (triangulate3d keeps holes out).
    holed = {"rings": [wall["rings"][0], [(-1, 0, 0.01), (-1, 0, 2.5), (1, 0, 2.5), (1, 0, 0.01)]]}
    ids = zb.nearest_faces(*zb.triangles_of([holed]), cam, cam["w"], cam["h"])
    assert ids[y, x] == -1 and ids[project(cam, (3, 0, 4))[1], project(cam, (3, 0, 4))[0]] == 0


def test_the_kinds_of_faces_from_where_they_lie():
    # A gabled roof over a raised terrace and pillars (a station hall), a penthouse on a flat roof.
    hall = [
        [[(-10, -5, 0.2), (10, -5, 0.2), (10, 5, 0.2), (-10, 5, 0.2)]],  # the ground floor
        [[(-10, -5, 1.0), (10, -5, 1.0), (10, 0, 1.0), (-10, 0, 1.0)]],  # a terrace under the roof
        [[(-11, -6, 6), (11, -6, 6), (11, 0, 9), (-11, 0, 9)]],  # the roof's south slope
        [[(-11, 6, 6), (11, 6, 6), (11, 0, 9), (-11, 0, 9)]],  # its north slope
        [[(-10, -5, 0), (10, -5, 0), (10, -5, 1), (-10, -5, 1)]],  # a wall
    ]
    assert b3._kinds(hall) == ["floor", "floor", "roof", "roof", "wall"]
    tower = [
        [[(-20, -20, 30), (20, -20, 30), (20, 20, 30), (-20, 20, 30)]],  # the main roof
        [[(-3, -3, 34), (3, -3, 34), (3, 3, 34), (-3, 3, 34)]],  # a penthouse over its middle
    ]
    assert b3._kinds(tower) == ["roof", "roof"]


def external_row(source="PLATEAU 大阪市 2025年度", lod=3, top=12.0):
    """A 3D made elsewhere: a box 20 × 10 m, `top` high, its foot at 3 m (T.P.)."""
    polygons = [[[(x, y, z + 3.0) for x, y, z in ring] for ring in poly] for poly in box_faces(-10, -5, 10, 5, 0, top)]
    return b3.ThreeDRow(oid=1, building="B", lod=lod, base=3.0, source=source, polygons=polygons)


def ledger(height=20.0, roof=None):
    ring = [sample._sight_at(x, y) for x, y in ((-10, -5), (10, -5), (10, 5), (-10, 5), (-10, -5))]
    return bl.LedgerBuilding("B", name="駅舎", rings=[ring], height=height, roof_shape=roof or "")


def test_a_3d_made_elsewhere_is_shown_as_it_is():
    b = ledger(height=20.0)
    row = external_row(top=12.0)
    rows = [row]
    m = b3.model_of(b, [], rows)
    faces, lod = b3.shown_faces(b, rows, m)
    assert lod == 3 and max(p[2] for f in faces for p in f["rings"][0]) == pytest.approx(12.0)
    assert b3.height_gap(b, rows) == (20.0, 12.0)
    # Made from the ledger (MIKAGE…): moved to the ledger's height, as 見通し does.
    ours = external_row(source=b3.MIKAGE_SOURCE, top=12.0)
    faces, _lod = b3.shown_faces(b, [ours], b3.model_of(b, [], [ours]))
    assert max(p[2] for f in faces for p in f["rings"][0]) == pytest.approx(20.0)
    assert b3.height_gap(b, [ours]) is None
    # The finest row is shown (LOD2 and LOD3 both there).
    coarse = external_row(lod=2, top=11.0)
    assert b3.shown_row([coarse, row]) is row
    assert b3.shown_row([b3.ThreeDRow(oid=2, building="B", lod=4)]) is None
    # The roof's shape set: the numbers win, no gap said.
    assert b3.height_gap(ledger(roof="切妻"), rows) is None


def test_openings_are_boards_in_the_3d():
    b = ledger()
    row = external_row()
    origin = b.centre
    a, c = bs.lon_lat_of(origin, -2.0, -5.0), bs.lon_lat_of(origin, 0.0, -5.0)
    door = sd.Opening(id="PLATEAU-door", facing=180.0, top=2.5, bottom=0.0, line=(a, c), kind="扉", building="B", state=sd.CLOSED)
    window = sd.Opening(id="PLATEAU-win", facing=180.0, top=5.0, bottom=3.5, line=(a, c), kind="窓", building="B", state=sd.OPEN)
    no_line = sd.Opening(id="X", facing=0.0, top=2.0, building="B")
    m = b3.model_of(b, [door, window, no_line], [row])
    faces, _lod = b3.shown_faces(b, [row], m, [door, window, no_line])
    boards = [f for f in faces if f["kind"] == "opening"]
    assert [(f["id"], f["what"], f["state"]) for f in boards] == [("PLATEAU-door", "扉", sd.CLOSED), ("PLATEAU-win", "窓", sd.OPEN)]
    ring = boards[0]["rings"][0]
    assert [round(p[2], 2) for p in ring] == [0.0, 0.0, 2.5, 2.5]
    assert ring[0][0] == pytest.approx(-2.0, abs=0.01) and ring[1][0] == pytest.approx(0.0, abs=0.01)
    assert bscene.board_kind("扉", sd.CLOSED) == bscene.DOOR and bscene.board_kind("窓", sd.OPEN) == bscene.OPEN
    assert bscene.board_kind("すき間", sd.UNKNOWN) == bscene.OTHER


def test_pieces_of_a_building_in_lon_lat():
    b = ledger()
    pieces = bscene.pieces_of(b, [external_row()])
    assert {p.kind for p in pieces} == {bscene.ROOF, bscene.WALL, bscene.FLOOR}
    wall = next(p for p in pieces if p.kind == bscene.WALL)
    assert (wall.building, wall.name, wall.lod, wall.source) == ("B", "駅舎", 3, "PLATEAU 大阪市 2025年度") and len(wall.polygons) == 4
    lon, lat, z = wall.polygons[0][0][0]
    assert abs(lon - b.centre[0]) < 0.001 and abs(lat - b.centre[1]) < 0.001 and 0.0 <= z <= 12.0
    # Demolished, or without a height and a 3D: nothing.
    gone = ledger()
    gone.state = bl.DEMOLISHED
    assert bscene.pieces_of(gone, [external_row()]) == []
    assert bscene.pieces_of(bl.LedgerBuilding("C", rings=ledger().rings), []) == []


def test_the_nearest_buildings_first():
    near = ledger()
    far = bl.LedgerBuilding("F", rings=[[sample._sight_at(x, y) for x, y in ((500, 500), (510, 500), (510, 510), (500, 500))]])
    nowhere = bl.LedgerBuilding("N")
    chosen, left = bscene.nearest_first([far, nowhere, near], near.centre, most=1)
    assert [b.id for b in chosen] == ["B"] and left == 1


def test_the_map_view_as_pieces_from_the_tables():
    fake = FakeEsri()
    add_building_layers(fake)
    client = EsriClient(fake)
    w, s = sample._sight_at(-150, -150)
    e, n = sample._sight_at(150, 150)
    scene = bscene.load_scene(client, SETTINGS, (w, s, e, n))
    assert scene.problems == [] and scene.shown == 3 and scene.with_3d == 1 and scene.left_out == 0
    by = {}
    for p in scene.pieces:
        by.setdefault(p.building, set()).add(p.kind)
    # The warehouse from its numbers with its open eaves' opening as a board; the hangar from its 3D (made elsewhere: モック).
    assert by["BLD-0001"] >= {bscene.ROOF, bscene.WALL, bscene.OPEN}
    assert {p.source for p in scene.pieces if p.building == "BLD-0003"} == {"モック"}
    assert "3 棟（3D の表から 1 棟）" in scene.text()
    # At most one: the nearest to the view's middle, the others said.
    one = bscene.load_scene(client, SETTINGS, (w, s, e, n), most=1)
    assert one.shown == 1 and one.left_out == 2 and "2 棟は出していない" in one.text()
    # The 3D table refused: the ledger's shapes still shown, the problem said.
    broken = bl.building_settings_of({"url": f"{REST}/2", "threeD": f"{REST}/9", "openings": f"{REST}/0"}, [])
    scene = bscene.load_scene(client, broken, (w, s, e, n))
    assert scene.problems and scene.problems[0].startswith("3D:") and scene.shown >= 2
