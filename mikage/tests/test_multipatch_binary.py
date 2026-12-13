"""
A multipatch as ArcGIS sends it (`binaryPatches`: Esri's shape buffer,
compressed): read into faces, as rings were (tsudo 2026-12-06: PLATEAU の
建物が立体タブで平らになる — the plugin did not read it and drew boxes).
"""
from __future__ import annotations

from mikage.core import building_3d as b3
from mikage.core import buildings as bl
from mikage.core.plan import sight_data as sd
from mikage.tests.fake_esri import binary_patches_of, footprint_of

LON, LAT = 139.7, 35.6
#: About a metre in degrees here.
DX, DY = 1 / 90_400, 1 / 110_950


def at(x, y, z):
    return [LON + x * DX, LAT + y * DY, z]


def wall_with_a_window():
    """A 10 m wall (y = 0, up to 6 m) with a 2 × 1.5 m window, as triangles."""
    outer = [(0, 0), (10, 0), (10, 6), (0, 6)]
    hole = [(4, 2), (6, 2), (6, 3.5), (4, 3.5)]
    # The frame between the outer ring and the window, in 8 triangles.
    tris = []
    for i in range(4):
        o0, o1, h0, h1 = outer[i], outer[(i + 1) % 4], hole[i], hole[(i + 1) % 4]
        tris += [(o0, o1, h1), (o0, h1, h0)]
    return [at(x, 0, z) for t in tris for x, z in t]


def roof_and_walls():
    """A 4 × 4 m box with a ridge (gable) as outer rings: walls and two roof slopes."""
    pts = {"a": (0, 0, 0), "b": (4, 0, 0), "c": (4, 4, 0), "d": (0, 4, 0), "A": (0, 0, 3), "B": (4, 0, 3), "C": (4, 4, 3),
           "D": (0, 4, 3), "E": (0, 2, 5), "F": (4, 2, 5)}
    faces = ["abBA", "bcCFB", "cdDC", "daAED", "ABFE", "CDEF"]
    return [(2, [at(*pts[k]) for k in face] + [at(*pts[face[0]])]) for face in faces]


def local(geometry):
    from mikage.core import building_shape as bs
    return sd.multipatch_polygons(geometry, bs.local_of((LON, LAT)))


def test_triangles_sent_compressed_come_back_as_a_wall_with_its_window():
    tris = wall_with_a_window()
    for compressed in (True, False):
        geometry = {"hasZ": True, "binaryPatches": binary_patches_of({}, compressed=compressed, parts=[(6, tris)])}
        polygons = local(geometry)
        assert len(polygons) == 1 and len(polygons[0]) == 2, polygons
        zs = sorted({round(p[2], 3) for ring in polygons[0] for p in ring})
        assert zs == [0.0, 2.0, 3.5, 6.0]


def test_rings_sent_as_outer_rings_keep_their_heights():
    geometry = {"hasZ": True, "binaryPatches": binary_patches_of({}, parts=roof_and_walls())}
    polygons = local(geometry)
    assert len(polygons) == 6
    assert max(p[2] for poly in polygons for ring in poly for p in ring) == 5.0
    # Sloped roofs, not a flat top.
    slopes = [poly for poly in polygons if 3.0 in {p[2] for p in poly[0]} and 5.0 in {p[2] for p in poly[0]}]
    assert len(slopes) == 4  # the two roof faces and the two gable walls


def test_what_cannot_be_read_gives_nothing():
    assert sd.binary_patches("not base64 at all ***") == []
    assert sd.binary_patches("AAAA") == []
    assert sd.binary_patches(None) == [] and sd.binary_patches(12) == []
    # The flat footprint ArcGIS sends without a multipatchOption: one flat ring at z 0.
    flat = local(footprint_of({"parts": [{"type": 2, "points": p} for _k, p in roof_and_walls()]}))
    assert len(flat) == 1 and {p[2] for p in flat[0][0]} == {0.0}


def test_a_3d_row_whose_shape_cannot_be_read_is_said():
    building = bl.LedgerBuilding("B1", rings=[[(LON, LAT), (LON + 4 * DX, LAT), (LON + 4 * DX, LAT + 4 * DY)]], height=5.0)
    unread = b3.ThreeDRow(oid=1, building="B1", lod=2, source="PLATEAU")
    assert b3.shape_source(building, [unread]) == "箱（外形と高さ。3D の表に行はあるが、形は読み込み不可）"
    assert b3.shape_source(building, []) == "箱（外形と高さ）"
