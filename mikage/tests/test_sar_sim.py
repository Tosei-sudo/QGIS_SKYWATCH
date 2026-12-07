"""
SAR シミュレーション の計算 (core/sar_sim.py): where a box building's returns
fall, water, the tiles giving the image one run would, the job and result
files of the server's web tool, and the options' checks.
"""
import ast
import io
import json
import os
import shutil
import zipfile

import numpy as np
import pytest

from mikage.core import sar_sim as ss

BOX = (-100.0, -100.0, 100.0, 100.0)
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOL = os.path.join(REPO, "tools", "arcgis", "sar_sim")


def _box_scene(terrain=None):
    tris, kinds = ss.box_building(-15, -15, 15, 15, 0, 30)
    return ss.Scene(BOX, terrain or ss.flat_terrain(BOX), tris, kinds)


def _xs(picture):
    return picture.x0 + (np.arange(picture.layers[ss.COMPOSITE].shape[1]) + 0.5) * picture.resolution


@pytest.fixture(scope="module")
def box_picture():
    # A 30 m cube, 30 m high, the satellite to the east at 35°.
    return ss.simulate(_box_scene(), ss.Look(35.0, 90.0), ss.Options(resolution=1.0))


def test_the_wall_facing_the_satellite_makes_the_double_bounce_at_its_foot(box_picture):
    L = box_picture.layers
    xs = _xs(box_picture)
    column = L[ss.DOUBLE].sum(0)
    assert column.sum() > 0
    assert 13 <= xs[np.argmax(column)] <= 17   # the east wall stands at x = 15
    assert not (L[ss.DOUBLE][:, xs < 10] > 0).any()
    # The double bounce is the brightest return of the image.
    assert L[ss.DOUBLE].max() > 10 * np.median(L[ss.DIFFUSE][L[ss.DIFFUSE] > 0])


def test_the_shadow_falls_away_from_the_satellite_and_the_roof_leans_towards_it(box_picture):
    L = box_picture.layers
    xs = _xs(box_picture)
    row = 100  # y = 0
    shadow = xs[L[ss.SHADOW][row] > 0]
    # Behind the building: h·tanθ = 30·tan35° ≈ 21 m beyond its west wall (and under it).
    assert -38 <= shadow.min() <= -34 and shadow.max() <= 16
    layover = xs[L[ss.LAYOVER][row] > 0]
    # The roof and the wall come back with the ground up to h / tanθ ≈ 43 m east of the building.
    assert 15 <= layover.min() <= 25 and 55 <= layover.max() <= 60
    assert not L[ss.LAYOVER][:20].any()  # nothing north of the building


def test_the_composite_is_the_sum_of_the_elements(box_picture):
    L = box_picture.layers
    total = L[ss.DIFFUSE] + L[ss.SPECULAR] + L[ss.DOUBLE] + L[ss.MULTI]
    assert np.allclose(L[ss.COMPOSITE], total, rtol=1e-5, atol=1e-9)
    assert set(L) == set(ss.LAYERS)
    assert all(a.shape == (200, 200) for a in L.values())


def test_water_is_dark():
    terrain = ss.flat_terrain(BOX)
    xs = terrain.x0 + np.arange(terrain.z.shape[1]) * terrain.step
    terrain.water = np.broadcast_to(xs > 20, terrain.z.shape).copy()  # the sea east of x = 20
    picture = ss.simulate(_box_scene(terrain), ss.Look(35.0, 90.0), ss.Options(resolution=2.0, quality="粗い"))
    xs = _xs(picture)
    diffuse = picture.layers[ss.DIFFUSE]
    land, sea = diffuse[:, xs < -40].mean(), diffuse[:, xs > 70].mean()
    assert sea < land / 10


def test_the_tiles_give_the_image_one_tile_gives(monkeypatch):
    box = (-60.0, -60.0, 60.0, 60.0)
    a, ka = ss.box_building(-10, -10, 10, 10, 0, 25)
    b, kb = ss.box_building(20, -30, 35, -15, 0, 15)
    scene = ss.Scene(box, ss.flat_terrain(box), np.concatenate([a, b]), np.concatenate([ka, kb]))
    look, options = ss.Look(35.0, 70.0), ss.Options(resolution=2.0, quality="粗い")
    one = ss.simulate(scene, look, options)
    monkeypatch.setattr(ss, "TILE", 30.0)
    plan = ss.plan(scene, look, options)
    assert len(plan.tiles) == 16
    many = ss.picture(scene, plan, ss.run(scene, plan))
    assert np.allclose(many.layers[ss.DIFFUSE], one.layers[ss.DIFFUSE], rtol=1e-4, atol=1e-6)
    assert np.array_equal(many.layers[ss.SHADOW], one.layers[ss.SHADOW])
    assert np.array_equal(many.layers[ss.LAYOVER], one.layers[ss.LAYOVER])
    # Later bounces are traced from every other ray: a tile's edge moves them a little.
    assert many.layers[ss.COMPOSITE].sum() == pytest.approx(one.layers[ss.COMPOSITE].sum(), rel=0.03)


def test_a_job_file_computes_what_this_pc_computes(tmp_path):
    scene = _box_scene()
    plan = ss.plan(scene, ss.Look(40.0, 250.0), ss.Options(resolution=2.0, quality="粗い", bounces=2))
    job = ss.tile_job(scene, plan, 0)
    here = ss.run_tile(job)
    (tmp_path / "job.zip").write_bytes(ss.pack_job(job))
    there = ss.serve(str(tmp_path / "job.zip"), str(tmp_path / "result.zip"))
    back = ss.unpack_part((tmp_path / "result.zip").read_bytes(), plan.slant)
    assert (back.i0, back.j0) == (here.i0, here.j0) == (there.i0, there.j0)
    for name in ss._PART_ARRAYS:
        assert np.array_equal(back.arrays[name], here.arrays[name]), name
    total = ss.Total(plan.slant)
    total.add(back)
    assert total.arrays["rays"].sum() > 0


def test_the_sample_job_runs():
    job = ss.unpack_job(ss.sample_job())
    part = ss.run_tile(job)
    assert part.arrays["double"].sum() > 0


def _rezip(data: bytes, change) -> bytes:
    """data's zip with its entries changed by change(name, bytes) → bytes or None (dropped)."""
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for info in src.infolist():
            raw = change(info.filename, src.read(info))
            if raw is not None:
                z.writestr(info.filename, raw)
    return out.getvalue()


def _with_head(data: bytes, name: str, **values) -> bytes:
    def change(entry, raw):
        if entry != name:
            return raw
        head = json.loads(raw)
        head.update(values)
        return json.dumps(head)
    return _rezip(data, change)


def test_files_that_are_not_ours_are_refused():
    job = ss.sample_job()
    with pytest.raises(ss.SarSimError, match="zip でない"):
        ss.unpack_job(b"not a zip")
    with pytest.raises(ss.SarSimError, match="版"):
        ss.unpack_job(_with_head(job, "job.json", version=99))
    with pytest.raises(ss.SarSimError, match="job.json がない"):
        ss.unpack_job(_rezip(job, lambda name, raw: None if name == "job.json" else raw))
    with pytest.raises(ss.SarSimError, match="入射角"):
        ss.unpack_job(_with_head(job, "job.json", look=[90.0, 0.0]))
    with pytest.raises(ss.SarSimError, match="区画"):
        ss.unpack_job(_with_head(job, "job.json", margin=10_000))
    # A pickled array is not loaded (allow_pickle=False).
    pickled = io.BytesIO()
    np.save(pickled, np.array([object()], dtype=object), allow_pickle=True)
    with pytest.raises(ss.SarSimError, match="tris.npy"):
        ss.unpack_job(_rezip(job, lambda name, raw: pickled.getvalue() if name == "tris.npy" else raw))
    with pytest.raises(ss.SarSimError, match="数でない"):
        def nan_tris(name, raw):
            if name != "tris.npy":
                return raw
            a = np.load(io.BytesIO(raw))
            a[0, 0, 0] = np.nan
            out = io.BytesIO()
            np.save(out, a)
            return out.getvalue()
        ss.unpack_job(_rezip(job, nan_tris))


def test_a_result_must_fit_the_slant_grid():
    scene = _box_scene()
    plan = ss.plan(scene, ss.Look(35.0, 90.0), ss.Options(resolution=4.0, quality="粗い", bounces=1))
    part = ss.run_tile(ss.tile_job(scene, plan, 0))
    data = ss.pack_part(part)
    assert ss.unpack_part(data, plan.slant).i0 == part.i0
    with pytest.raises(ss.SarSimError, match="格子の外"):
        ss.unpack_part(_with_head(data, "part.json", i0=plan.slant.nr), plan.slant)
    with pytest.raises(ss.SarSimError, match="版"):
        ss.unpack_part(_with_head(data, "part.json", version=0), plan.slant)


def test_options_are_checked():
    options = ss.Options(resolution=0.5, bounces=4, quality="細かい", speckle=True)
    options.materials["水面"] = ss.Material(0.01, 0.8, 5.0)
    back = ss.Options.from_json(json.loads(json.dumps(options.to_json())))
    assert back == options
    for bad, what in (({"resolution": 0}, "分解能"), ({"bounces": 9}, "反射の回数"), ({"quality": "x"}, "細かさ"),
                      ({"materials": {"鉄": [0.1, 0.1, 2]}}, "鉄"), ({"materials": {"壁": [0.1, 2.0, 2]}}, "壁")):
        value = {**ss.Options().to_json(), **bad}
        with pytest.raises(ss.SarSimError, match=what):
            ss.Options.from_json(value)
    with pytest.raises(ss.SarSimError, match="入射角"):
        ss.plan(_box_scene(), ss.Look(85.0, 0.0), ss.Options())


def test_the_plan_cuts_tiles_and_estimates():
    box = (0.0, 0.0, 1000.0, 1000.0)
    scene = ss.Scene(box, ss.flat_terrain(box))
    plan = ss.plan(scene, ss.Look(35.0, 100.0), ss.Options(resolution=1.0))
    assert len(plan.tiles) == 16 and plan.pixels == 1_000_000
    assert plan.margin == ss.BOUNCE_REACH  # flat: nothing hides farther than a mirror ray goes
    coarse = ss.plan(scene, ss.Look(35.0, 100.0), ss.Options(resolution=1.0, quality="粗い"))
    fine = ss.plan(scene, ss.Look(35.0, 100.0), ss.Options(resolution=1.0, quality="細かい"))
    assert coarse.seconds() < plan.seconds() < fine.seconds()
    assert 20 < plan.seconds() < 600


def test_a_run_stops_when_cancelled():
    scene = _box_scene()
    plan = ss.plan(scene, ss.Look(35.0, 90.0), ss.Options(resolution=2.0))
    with pytest.raises(ss.Cancelled):
        ss.run(scene, plan, cancelled=lambda: True)
    calls = []

    def cancel_later():
        calls.append(1)
        return len(calls) > 3

    with pytest.raises(ss.Cancelled):
        ss.run_tile(ss.tile_job(scene, plan, 0), cancelled=cancel_later)


def test_terrain_heights_and_water_triangles():
    t = ss.Terrain(0.0, 0.0, 10.0, np.array([[0, 10], [20, 30]], dtype=np.float32), np.array([[1, 1], [0, 0]], dtype=bool))
    assert float(t.at(5.0, 5.0)) == pytest.approx(15.0)
    assert float(t.at(-50.0, 0.0)) == 0.0  # the edge's height beyond the grid
    tris, kinds = t.triangles((0, 0, 10, 10))
    assert len(tris) == 2
    # Triangle a-b-c has two corners on water (a, b), a-c-d one (a).
    assert list(kinds) == [ss.WATER, ss.GROUND]


def test_the_web_tool_computes_with_this_file():
    """tools/arcgis/sar_sim/sar_sim.py is mikage/core/sar_sim.py (published with the web tool's .pyt)."""
    with open(os.path.join(REPO, "mikage", "core", "sar_sim.py"), "rb") as f, open(os.path.join(TOOL, "sar_sim.py"), "rb") as g:
        assert f.read() == g.read(), "tools/arcgis/sar_sim/sar_sim.py が古い: python3 -m mikage.tests.test_sar_sim で写す"


def _strings(path: str) -> set:
    """The plain string literals of a script (an f-string is one string as written, its parts not on their own)."""
    tree = ast.parse(open(path, encoding="utf-8").read())
    inside = {id(c) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for c in ast.walk(n)}
    # (Docstrings are prose, in no variable.)
    inside |= {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
    return {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in inside}


@pytest.mark.parametrize("name", ["MikageSarSim.pyt", "sar_sim.py"])
def test_the_web_tool_names_no_data(name):
    """
    Sharing a web tool, ArcGIS Pro takes each quoted string of the script (and
    of what it imports) that names data from the script's folder or the
    project as data to copy to the server, and may rewrite it: none must.
    """
    found = []
    for text in _strings(os.path.join(TOOL, name)):
        if not text.strip() or len(text) > 200:
            continue
        if not any(c.isspace() for c in text) and ("/" in text or "\\" in text or ".." in text):
            found.append(text)
        elif any(os.path.exists(os.path.join(base, text)) for base in (TOOL, REPO)):
            found.append(text)
    assert found == []


if __name__ == "__main__":  # python3 -m mikage.tests.test_sar_sim: the web tool's copy brought up to date
    shutil.copyfile(os.path.join(REPO, "mikage", "core", "sar_sim.py"), os.path.join(TOOL, "sar_sim.py"))
    print("updated", os.path.join(TOOL, "sar_sim.py"))
