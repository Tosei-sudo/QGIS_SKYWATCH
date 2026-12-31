"""
建物の立体を数値から作る (core/building_shape.py; tsudo 2026-11-30 「じゃおすすめで」): the same faces as the OSM
tool's making (tools/osm_buildings.html, run by node), the roof along a direction given, the arched roof (かまぼこ),
doors and windows as holes, and the doors of the openings' table placed on the walls.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess

import pytest

from mikage.core import building_shape as bs

HERE = os.path.dirname(__file__)
HTML = os.path.join(HERE, "..", "..", "tools", "osm_buildings.html")
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node なし（OSM ツールの計算は node で動かす）")


def rect(length, width, az, cx=0.0, cy=0.0):
    """A rectangle (anticlockwise) whose long side runs `az` degrees from north; edges 0 and 2 are the long sides."""
    r = math.radians(az)
    a, n = (math.sin(r), math.cos(r)), (-math.cos(r), math.sin(r))
    return [(cx + a[0] * s * length / 2 + n[0] * t * width / 2, cy + a[1] * s * length / 2 + n[1] * t * width / 2)
            for s, t in ((-1, -1), (1, -1), (1, 1), (-1, 1))]


L_SHAPE = [(-20.0, -15.0), (20.0, -15.0), (20.0, -1.0), (-4.0, -1.0), (-4.0, 15.0), (-20.0, 15.0)]
COURTYARD = ([(0.0, 0.0), (30.0, 0.0), (30.0, 30.0), (0.0, 30.0)], [[(10.0, 10.0), (10.0, 20.0), (20.0, 20.0), (20.0, 10.0)]])


def js_faces(cases):
    """OsmLod.volumeFaces of each case ({outer, inners, v, doors}) as [{kind, rings}]."""
    html = open(HTML, encoding="utf-8").read()
    core = re.search(r'<script id="osm-lod-core">(.*?)</script>', html, re.S).group(1)
    js = (f"const cases = {json.dumps(cases)};\n"
          "console.log(JSON.stringify(cases.map(c => { const m = OsmLod.volumeFaces({outer: c.outer, inners: c.inners}, c.v, c.doors);"
          " return {shape: m.shape, faces: m.faces.map(f => ({kind: f.kind, rings: f.rings})), placed: m.placed.length}; })));")
    done = subprocess.run([NODE, "-"], input=core + "\n" + js, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def py_made(c):
    doors = [bs.Door(d["id"], d["edge"], d["t"], d["width"], d["top"], d["bottom"]) for d in c["doors"]]
    v = c["v"]
    return bs.volume_faces(c["outer"], c["inners"], v["base"], v["eave"], v["top"], v["shape"], v.get("pyDirection"), doors)


def same_faces(js, made):
    assert js["shape"] == made.shape
    assert js["placed"] == len(made.placed)
    assert [f["kind"] for f in js["faces"]] == [f["kind"] for f in made.faces]
    for fj, fp in zip(js["faces"], made.faces):
        assert len(fj["rings"]) == len(fp["rings"])
        for rj, rp in zip(fj["rings"], fp["rings"]):
            assert len(rj) == len(rp), (fj["kind"], rj, rp)
            for pj, pp in zip(rj, rp):
                assert all(abs(a - b) < 1e-6 for a, b in zip(pj, pp)), (fj["kind"], pj, pp)


def case(outer, shape, eave=9.0, top=14.0, inners=(), doors=(), direction=None, across=False, py_direction=None):
    v = {"base": 0.0, "eave": eave, "top": top, "shape": shape, "across": across, "direction": direction, "kind": "",
         "pyDirection": py_direction if py_direction is not None else (direction if shape == "skillion" else None)}
    return {"outer": [list(p) for p in outer], "inners": [[list(p) for p in r] for r in inners], "v": v,
            "doors": [{"ring": 0, **d} for d in doors]}


HANGAR_DOORS = [{"id": "o1", "edge": 1, "t": 0.5, "width": 26.0, "bottom": 0.0, "top": 10.0},
                {"id": "o2", "edge": 0, "t": 0.18, "width": 1.2, "bottom": 0.0, "top": 2.1},
                {"id": "o3", "edge": 0, "t": 0.2, "width": 3.0, "bottom": 0.0, "top": 2.1},  # on o2
                {"id": "o4", "edge": 2, "t": 0.5, "width": 3.0, "bottom": 0.0, "top": 30.0}]  # up to the eaves


#: An L in a box all but square: its notch's corner on the diagonal of the first ear (the roof spilt into the notch till 2026-11-30).
NEAR_SQUARE_L = [(x * 0.99998, y * 1.0000313) for x, y in [(-10, -10), (10, -10), (10, 0), (0, 0), (0, 10), (-10, 10)]]


@needs_node
def test_the_same_faces_as_the_osm_tool():
    hangar = rect(48, 36, 110)
    cases = [case(hangar, s, doors=HANGAR_DOORS) for s in ("flat", "gabled", "hipped", "pyramidal")]
    cases += [case(hangar, "skillion", doors=HANGAR_DOORS), case(hangar, "skillion", direction=200.0)]
    cases += [case(L_SHAPE, s, eave=5.5, top=8.0) for s in ("gabled", "hipped", "pyramidal")]
    cases += [case(COURTYARD[0], "gabled", inners=COURTYARD[1]), case(rect(30, 0.6, 0), "gabled"), case(NEAR_SQUARE_L, "hipped")]
    # ROOF_DIRECTION across the long side: OSM's roof:orientation=across.
    cases += [case(hangar, s, across=True, py_direction=20.0, doors=HANGAR_DOORS) for s in ("gabled", "hipped")]
    for js, c in zip(js_faces(cases), cases):
        same_faces(js, py_made(c))


def test_the_roofs_heights_and_holes():
    hangar = rect(48, 36, 110)
    doors = [bs.Door(d["id"], d["edge"], d["t"], d["width"], d["top"], d["bottom"]) for d in HANGAR_DOORS]
    made = bs.volume_faces(hangar, (), 0.0, 9.0, 14.0, "gabled", None, doors)
    assert made.lod == 3 and made.shape == "gabled" and round(made.frame.azimuth) == 110
    roofs = [p for f in made.faces if f["kind"] == "roof" for p in f["rings"][0]]
    assert max(p[2] for p in roofs) == pytest.approx(14.0) and min(p[2] for p in roofs) == pytest.approx(9.0)
    assert [p.id for p in made.placed] == ["o2", "o1", "o4"]
    assert made.notes == ["開口部 o3 は他の開口部と重なる"]
    # The gable wall's door below the roof's line; the tall one stopped under the eaves.
    o2, o1, o4 = made.placed
    assert o1.top_z == pytest.approx(10.0) and o1.bottom_z == pytest.approx(0.1)
    assert o4.top_z == pytest.approx(9.0 - bs.TOP_GAP)
    assert round(o4.facing) == (110 - 90) % 360 and round(o2.facing) == (110 + 90) % 360
    wall = next(f for f in made.faces if f["kind"] == "wall" and f["edge"] == 1)
    assert len(wall["rings"]) == 2 and wall["holes"] == ["o1"]
    assert max(p[2] for p in wall["rings"][0]) == pytest.approx(14.0)
    # The ridge along a direction given, the roof then across.
    across = bs.volume_faces(hangar, (), 0.0, 9.0, 14.0, "gabled", 20.0)
    assert round(across.frame.azimuth) == 20 and across.frame.hu == pytest.approx(18.0)
    # Flat: one roof at the top; the eaves not used.
    flat = bs.volume_faces(hangar, (), 0.0, 9.0, 14.0, "flat")
    assert flat.lod == 1 and {p[2] for f in flat.faces if f["kind"] == "roof" for p in f["rings"][0]} == {14.0}
    assert [f["kind"] for f in flat.faces].count("wall") == 4
    # A skillion down to the direction given: its low side there.
    sk = bs.volume_faces(rect(20, 10, 90), (), 0.0, 4.0, 6.0, "skillion", 0.0)
    pts = sk.faces[0]["rings"][0]
    assert {round(p[2], 6) for p in pts if p[1] > 0} == {4.0} and {round(p[2], 6) for p in pts if p[1] < 0} == {6.0}


def test_the_arched_roof():
    made = bs.volume_faces(rect(48, 36, 0), (), 0.0, 8.0, 16.0, "round")
    roofs = [f for f in made.faces if f["kind"] == "roof"]
    assert made.shape == "round" and made.lod == 2 and len(roofs) == bs.ROUND_STRIPS
    zs = sorted({round(p[2], 6) for f in roofs for p in f["rings"][0]})
    assert zs[0] == 8.0 and zs[-1] == 16.0 and len(zs) == bs.ROUND_STRIPS // 2 + 1
    # Its ends follow the arch; its sides stop at the eaves.
    ends = [f for f in made.faces if f["kind"] == "wall" and len(f["rings"][0]) > 4]
    assert len(ends) == 2 and all(len(f["rings"][0]) == 2 + bs.ROUND_STRIPS + 1 for f in ends)


def test_an_l_shaped_building_and_a_courtyard():
    made = bs.volume_faces(L_SHAPE, (), 0.0, 5.5, 8.0, "hipped")
    walls = [f for f in made.faces if f["kind"] == "wall"]
    assert made.shape == "hipped" and len(walls) == 6
    # The walls rise to the roof's line: none lower than the eaves.
    assert min(max(p[2] for p in w["rings"][0]) for w in walls) >= 5.5 - 1e-9
    # Its roof stays over it, not over its notch.
    for outer in (L_SHAPE, NEAR_SQUARE_L):
        made = bs.volume_faces(outer, (), 0.0, 3.0, 8.0, "hipped")
        roofs = [f["rings"][0] for f in made.faces if f["kind"] == "roof"]
        assert sum(abs(bs.area2(r)) for r in roofs) == pytest.approx(bs.area2(outer), rel=1e-4)
    court = bs.volume_faces(*COURTYARD, 0.0, 9.0, 14.0, "gabled")
    assert court.shape == "flat" and court.notes == ["中庭のある屋根は平らとして作成"] and len(court.faces[0]["rings"]) == 2
    assert [f["ring"] for f in court.faces if f["kind"] == "wall"] == [0] * 4 + [1] * 4


def test_the_values_and_the_openings_on_the_walls():
    assert bs.shape_key("切妻") == "gabled" and bs.shape_key("かまぼこ") == "round" and bs.shape_key("hipped") == "hipped"
    assert bs.shape_key("") is None and bs.shape_key(None) is None and bs.shape_key("ドーム") is None
    assert bs.ROOF_NAMES["skillion"] == "片流れ"
    # An outline turned and cleaned (a point in line dropped).
    outer, inners = bs.outline_rings([[(0, 0), (0, 10), (5, 10), (10, 10), (10, 0)]])
    assert bs.area2(outer) > 0 and len(outer) == 4 and inners == []
    # A door's line on a wall, within a metre.
    edge, t, width = bs.on_wall(outer, (2.0, -0.3), (5.0, -0.2))
    assert outer[edge][1] == 0 and outer[(edge + 1) % 4][1] == 0
    assert width == pytest.approx(3.0) and (t * 10 if outer[edge][0] == 0 else 10 - t * 10) == pytest.approx(3.5)
    assert bs.on_wall(outer, (2.0, 3.0), (5.0, 3.0)) is None


def js_triangles(faces):
    """The OSM tool's triangulate3d of each face (its rings), by node."""
    html = open(HTML, encoding="utf-8").read()
    core = re.search(r'<script id="osm-lod-core">(.*?)</script>', html, re.S).group(1)
    js = f"const faces = {json.dumps(faces)};\nconsole.log(JSON.stringify(faces.map(f => OsmLod.triangulate3d(f))));"
    done = subprocess.run([NODE, "-"], input=core + "\n" + js, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
def test_faces_with_holes_become_the_same_triangles_as_the_osm_tools():
    hangar = rect(48, 36, 110)
    doors = [bs.Door(d["id"], d["edge"], d["t"], d["width"], d["top"], d["bottom"]) for d in HANGAR_DOORS]
    faces = [[[list(p) for p in r] for r in f["rings"]]
             for f in bs.volume_faces(hangar, (), 0.0, 9.0, 14.0, "gabled", None, doors).faces]
    faces += [[[list(p) for p in r] for r in f["rings"]] for f in bs.volume_faces(*COURTYARD, 0.0, 9.0, 14.0, "flat").faces]
    for face, tris in zip(faces, js_triangles(faces)):
        assert [list(t) for t in bs.triangulate3d(face)] == tris
    # The triangles fill each face: their areas add up to the face's (holes taken out).
    for face in faces:
        pts = [p for r in face for p in r]
        n = bs.newell(face[0])
        k = max(range(3), key=lambda i: abs(n[i]))

        def flat(r, k=k):
            return [tuple(p[i] for i in range(3) if i != k) for p in r]

        want = abs(bs.area2(flat(face[0]))) - sum(abs(bs.area2(flat(r))) for r in face[1:])
        got = sum(abs(bs.area2(flat([pts[i] for i in t]))) for t in bs.triangulate3d(face))
        assert got == pytest.approx(want, rel=1e-6)
