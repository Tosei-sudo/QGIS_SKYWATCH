"""
画像を見る (core/dash_views/image_view.py, tsudo 2026-12-20 「ほな全部作って」): an image on a dashboard's
panel as MIKAGE shows it: opened by its catalog id (the record's file found as the catalog writes it,
against mock_esri) or by a layer open in QGIS, its tiles drawn by GDAL with 画像補正's computation (the
same pixels as stretch + process on the same read), the file's values under a place or over a box, the
Sun for 影から高さ, complex SAR images as their amplitude, and nothing for a page without an image.
"""
from __future__ import annotations

import math
import struct
import threading
import zlib
from http.server import ThreadingHTTPServer

import numpy as np
import pytest

gdal = pytest.importorskip("osgeo.gdal")
osr = pytest.importorskip("osgeo.osr")

from mikage.core.analysis_server import _ask_directly  # noqa: E402
from mikage.core.config import load_jsonc, parse_config  # noqa: E402
from mikage.core.dash_views import PARTS, Views  # noqa: E402
from mikage.core.dash_views import image_view  # noqa: E402
from mikage.core.dash_views.common import FoundImage, Placed, ViewError  # noqa: E402
from mikage.core.dash_views.plain import NO_QGIS, PlainViewEnv  # noqa: E402
from mikage.core.dash_views.raster import (  # noqa: E402
    EMPTY_TILE, TILE, box_of, facts, png_bytes, read_box, tile_box,
)
from mikage.core.enhance.api import PRESETS, process, stretch_to_rgba  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.core.training import server as mock_esri  # noqa: E402


def png_pixels(data: bytes) -> np.ndarray:
    """An 8-bit RGBA PNG of png_bytes (filter 0 rows) back to H×W×4."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    w, h = struct.unpack(">II", data[16:24])
    at, idat = 8, b""
    while at < len(data):
        n = struct.unpack(">I", data[at:at + 4])[0]
        kind = data[at + 4:at + 8]
        if kind == b"IDAT":
            idat += data[at + 8:at + 8 + n]
        at += 12 + n
    rows = np.frombuffer(zlib.decompress(idat), dtype=np.uint8).reshape(h, 1 + w * 4)
    assert not rows[:, 0].any()
    return rows[:, 1:].reshape(h, w, 4)


def tile_at(lon, lat, z):
    n = 2 ** z
    x = int((lon + 180) / 360 * n)
    y = int((1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n)
    return x, y


def gcp_image(path, bands=4, kind=None, sun=True):
    """A 16-bit image placed by 4 GCPs (a rotated quad over Yokosuka), its Sun in its metadata."""
    ds = gdal.GetDriverByName("GTiff").Create(str(path), 120, 100, bands, kind or gdal.GDT_UInt16)
    for b in range(bands):
        ds.GetRasterBand(b + 1).WriteArray(np.random.RandomState(b).randint(100, 4000, (100, 120)).astype(np.uint16))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    ds.SetGCPs([gdal.GCP(139.6, 35.3, 0, 0, 0), gdal.GCP(139.7, 35.31, 0, 120, 0), gdal.GCP(139.59, 35.22, 0, 0, 100),
                gdal.GCP(139.69, 35.23, 0, 120, 100)], srs.ExportToWkt())
    if sun:
        ds.SetMetadataItem("SUN_ELEVATION", "45.0")
        ds.SetMetadataItem("SUN_AZIMUTH", "150")
    ds = None
    return str(path)


def rgb_image(path, w=200, h=150):
    rgb = np.random.RandomState(1).randint(0, 255, (h, w, 3)).astype(np.uint8)
    sample.write_geotiff(str(path), w, h, rgb.tobytes(), 139.6, 35.3, 0.0005, 0.0005)
    return str(path), rgb


class Env:
    """The plain env's parts the image needs: images by id from a table, layers from `looks`."""

    def __init__(self, images, layers=None, rules=None):
        self.images, self.layers = images, layers
        self._config, _ = parse_config({"imageRules": rules or []})

    def ready(self):
        return None

    def config(self):
        return self._config

    def image(self, image_id):
        if image_id not in self.images:
            raise ViewError(f"{image_id} は画像カタログになし")
        return self.images[image_id]

    def placed(self, image_id, path, file):
        return Placed(path)

    def qgis(self, name, value):
        if self.layers is None:
            raise ViewError(NO_QGIS)
        assert name == "image_layers"
        return self.layers


def views(env):
    return Views(env, parts={"image_view": image_view})


def ok(v, method, path, query=None, body=None):
    status, value = v.handle(method, f"/image_view/{path}", {k: [str(x)] for k, x in (query or {}).items()}, body)
    assert status == 200, value
    return value


def fail(v, method, path, query=None, body=None):
    status, value = v.handle(method, f"/image_view/{path}", {k: [str(x)] for k, x in (query or {}).items()}, body)
    assert status == 400
    return value["error"]["message"]


def test_the_part_is_listed_and_says_what_it_offers():
    assert "image_view" in PARTS
    s = views(Env({})).state()["parts"]["image_view"]
    assert s["ok"] and s["label"] == "画像を見る" and s["complex"] == "dB"
    assert {"id": "satellite", "label": "衛星画像", "ops": list(PRESETS["satellite"].ops)} in s["presets"] and s["gdal"]


def test_an_image_by_its_catalog_id_is_opened_with_what_it_is(tmp_path):
    path, _rgb = rgb_image(tmp_path / "a.tif")
    v = views(Env({"A": FoundImage("A", [(path, "a.tif")], 1734660000000, "モック画像カタログ")}))
    a = ok(v, "POST", "open", body={"image": "A"})
    assert (a["name"], a["image"], a["catalog"], a["files"], a["file"]) == ("a.tif", "A", "モック画像カタログ", ["a.tif"], 0)
    assert a["bands"] == ["B1", "B2", "B3"] and a["eight"] and a["placed"] == "geotransform" and a["size"] == [200, 150]
    assert a["box"] == pytest.approx([139.6, 35.225, 139.7, 35.3]) and a["footprint"][0] == a["footprint"][-1]
    assert 40 < a["resolution"] < 60 and a["time"] == 1734660000000 and a["sun"] is None
    # No layer's correction, no rule: the page's preset over bands 1, 2, 3
    assert a["look"] == {"bands": [0, 1, 2], "ops": None, "noData": [], "from": ""}
    assert fail(v, "POST", "open", body={"image": "Z"}) == "Z は画像カタログになし"
    assert fail(v, "POST", "open", body={}).startswith("画像なし")


def test_an_image_open_in_qgis_is_opened_by_its_layer_with_its_correction(tmp_path):
    path = gcp_image(tmp_path / "b.tif")
    enhance = '{"bands": [4, 3, 2], "pipeline": {"version": 1, "ops": [{"op": "contrast", "amount": 0.2}]}, "no_data": [0]}'
    layers = [{"layer": "L1", "name": "b", "image": "B", "time": 5, "path": path, "enhance": enhance}]
    v = views(Env({}, layers))
    # The page sees the layers but never their paths
    assert ok(v, "GET", "layers") == {"layers": [{"layer": "L1", "name": "b", "image": "B", "time": 5}], "why": ""}
    b = ok(v, "POST", "open", body={"layer": "L1"})
    assert b["placed"] == "gcps" and b["types"] == ["UInt16"] * 4 and not b["eight"]
    assert b["look"] == {"bands": [3, 2, 1], "ops": [{"op": "contrast", "amount": 0.2}], "noData": [0.0], "from": "layer"}
    assert b["sun"] == {"elevation": 45.0, "azimuth": 150.0, "origin": "metadata", "item": "SUN_ELEVATION"}
    assert fail(v, "POST", "open", body={"layer": "gone"}) == "そのレイヤーは QGIS で閉じられたため表示不可（再選択）"
    # Without QGIS: none, and why
    assert ok(views(Env({})), "GET", "layers") == {"layers": [], "why": NO_QGIS}


def test_an_image_rule_gives_the_first_correction_and_bands(tmp_path):
    path = gcp_image(tmp_path / "WV3_b.tif")
    rules = [{"match": "^WV3_", "preset": "vivid", "bands": [3, 2, 1], "noData": {"values": [0]}}]
    v = views(Env({"B": FoundImage("B", [(path, "WV3_b.tif")])}, rules=rules))
    look = ok(v, "POST", "open", body={"image": "B"})["look"]
    assert look["from"] == "rule" and look["bands"] == [2, 1, 0] and look["noData"] == [0.0]
    assert look["ops"] == list(PRESETS["vivid"].ops)


def test_a_tile_is_the_file_warped_and_corrected_as_the_dock_draws_it(tmp_path):
    path, _rgb = rgb_image(tmp_path / "a.tif")
    v = views(Env({"A": FoundImage("A", [(path, "a.tif")])}))
    a = ok(v, "POST", "open", body={"image": "A"})
    ops = [{"op": "contrast", "amount": 0.3}, {"op": "saturation", "amount": 0.2}]
    look = ok(v, "POST", "look", body={"handle": a["handle"], "bands": [2, 1, 0], "ops": ops})
    assert look["eight"] and look["black"] == [0, 0, 0] and look["white"] == [255, 255, 255] and not look["dra"]
    x, y = tile_at(139.65, 35.26, 15)
    status, picture = v.handle("GET", "/image_view/tile", {"look": [look["look"]], "z": ["15"], "x": [str(x)], "y": [str(y)]}, None)
    assert status == 200 and picture.kind == "image/png"
    got = png_pixels(picture.data)
    assert got.shape == (TILE, TILE, 4) and (got[..., 3] == 255).all()
    # The same as 画像補正's steps on the same read
    f = facts(path)
    bands, valid = read_box(f, [2, 1, 0], tile_box(15, x, y), TILE, TILE)
    want = process(stretch_to_rgba(bands, valid, [0.0] * 3, [255.0] * 3), ops, mode="rgb")
    assert np.array_equal(got, want)
    # Outside the image: transparent; a wrong number or a stale correction: told
    status, picture = v.handle("GET", "/image_view/tile", {"look": [look["look"]], "z": ["15"], "x": ["0"], "y": ["0"]}, None)
    assert status == 200 and picture.data == EMPTY_TILE
    assert fail(v, "GET", "tile", {"look": look["look"], "z": 3, "x": 9, "y": 0}) == "タイルの番号が不正"
    assert fail(v, "GET", "tile", {"look": "old", "z": 3, "x": 0, "y": 0}) == "表示の設定が古い（再読み込み）"
    assert fail(v, "POST", "look", body={"handle": a["handle"], "bands": [0, 1], "ops": []}).startswith("バンドは 1 つ")
    assert fail(v, "POST", "look", body={"handle": a["handle"], "bands": [5], "ops": []}).startswith("バンドは 1 つ")
    assert fail(v, "POST", "look", body={"handle": "gone", "bands": [0], "ops": []}).startswith("画像の再表示が必要")


def test_dra_takes_the_view_and_a_16_bit_image_is_stretched_from_its_values(tmp_path):
    path = gcp_image(tmp_path / "b.tif")
    v = views(Env({"B": FoundImage("B", [(path, "b.tif")])}))
    b = ok(v, "POST", "open", body={"image": "B"})
    whole = ok(v, "POST", "look", body={"handle": b["handle"], "bands": [3, 2, 1], "ops": []})
    # DRA off: the whole image's 2–98 %
    assert 100 < whole["black"][0] < 300 and 3700 < whole["white"][0] < 4000
    dra = ok(v, "POST", "look", body={"handle": b["handle"], "bands": [3, 2, 1], "ops": list(PRESETS["satellite"].ops),
                                      "view": [139.62, 35.24, 139.66, 35.28]})
    assert dra["dra"] and dra["black"] != whole["black"]
    kept = image_view._kept(v.ask()).looks[dra["look"]]
    assert not any(op["op"] == "autoStretch" for op in kept["ops"]) and kept["margin"] > 0
    # Outside the image's quad: transparent; inside: drawn
    x, y = tile_at(139.645, 35.265, 11)
    picture = v.handle("GET", "/image_view/tile", {"look": [dra["look"]], "z": ["11"], "x": [str(x)], "y": [str(y)]}, None)[1]
    alpha = png_pixels(picture.data)[..., 3]
    assert alpha.any() and not alpha.all()
    # An 8-bit image's DRA becomes a stretch of the view's histogram
    path_a, _ = rgb_image(tmp_path / "a.tif")
    v.env.images["A"] = FoundImage("A", [(path_a, "a.tif")])
    a = ok(v, "POST", "open", body={"image": "A"})
    look = ok(v, "POST", "look", body={"handle": a["handle"], "bands": [0], "ops": [{"op": "autoStretch"}], "view": [139.6, 35.25, 139.65, 35.3]})
    ops = image_view._kept(v.ask()).looks[look["look"]]["ops"]
    assert [op["op"] for op in ops] == ["stretch"]


def test_the_values_under_a_place_and_over_a_box_are_the_files_own(tmp_path):
    path, rgb = rgb_image(tmp_path / "a.tif")
    v = views(Env({"A": FoundImage("A", [(path, "a.tif")])}))
    a = ok(v, "POST", "open", body={"image": "A"})
    # Pixel (100, 80): 139.6 + 100.5 × 0.0005, 35.3 − 80.5 × 0.0005
    got = ok(v, "GET", "value", {"handle": a["handle"], "lon": 139.65025, "lat": 35.25975})
    assert got == {"labels": ["B1", "B2", "B3"], "pixel": [100, 80], "values": [float(c) for c in rgb[80, 100]]}
    assert fail(v, "GET", "value", {"handle": a["handle"], "lon": 140, "lat": 35}) == "画像の外"
    box = ok(v, "GET", "value", {"handle": a["handle"], "box": "139.6,35.29,139.605,35.3"})
    assert box["window"] == [0, 0, 10, 20] and box["pixels"] == 200 and not box["thinned"]
    assert box["stats"][0]["mean"] == pytest.approx(rgb[0:20, 0:10, 0].mean())
    assert fail(v, "GET", "value", {"handle": a["handle"], "box": "1,2,3"}) == "範囲が不正"


def test_the_sun_comes_from_the_metadata_else_from_the_time_at_the_place(tmp_path):
    path_b = gcp_image(tmp_path / "b.tif")
    path_c = gcp_image(tmp_path / "c.tif", sun=False)
    v = views(Env({"B": FoundImage("B", [(path_b, "b.tif")]), "C": FoundImage("C", [(path_c, "c.tif")], 1734660000000),
                   "D": FoundImage("D", [(path_c, "c.tif")])}))
    b, c, d = (ok(v, "POST", "open", body={"image": i})["handle"] for i in "BCD")
    assert ok(v, "GET", "sun", {"handle": b, "lon": 139.65, "lat": 35.26})["sun"]["origin"] == "metadata"
    from mikage.core.plan.api import sun_angles

    s = ok(v, "GET", "sun", {"handle": c, "lon": 139.65, "lat": 35.26})
    el, az = sun_angles((139.65, 35.26), 1734660000000)
    assert s["sun"] == {"elevation": pytest.approx(el), "azimuth": pytest.approx(az % 360), "origin": "time", "item": ""}
    assert ok(v, "GET", "sun", {"handle": d, "lon": 139.65, "lat": 35.26}) == {"sun": None, "time": None, "why": "太陽高度が不明（メタデータ・撮像日時なし）"}


def test_a_complex_sar_image_is_read_as_its_amplitude_in_db(tmp_path):
    path = str(tmp_path / "slc.tif")
    ds = gdal.GetDriverByName("GTiff").Create(path, 40, 30, 1, gdal.GDT_CInt16)
    i = np.full((30, 40), 3, dtype=np.int16)
    q = np.full((30, 40), 4, dtype=np.int16)
    ds.GetRasterBand(1).WriteArray(i + 1j * q)
    ds.SetGeoTransform((139.6, 0.001, 0, 35.3, 0, -0.001))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    ds.SetProjection(srs.ExportToWkt())
    ds = None
    v = views(Env({"S": FoundImage("S", [(path, "slc.tif")])}))
    s = ok(v, "POST", "open", body={"image": "S"})
    assert s["bands"] == ["B1 dB"] and s["complex"] == "dB" and s["types"] == ["Float32"]
    got = ok(v, "GET", "value", {"handle": s["handle"], "lon": 139.61, "lat": 35.29})["values"]
    assert got == [pytest.approx(20 * math.log10(5), rel=1e-5)]
    look = ok(v, "POST", "look", body={"handle": s["handle"], "bands": [0], "ops": []})
    x, y = tile_at(139.62, 35.285, 13)
    assert v.handle("GET", "/image_view/tile", {"look": [look["look"]], "z": ["13"], "x": [str(x)], "y": [str(y)]}, None)[0] == 200


def test_png_bytes_round_trip():
    a = np.random.RandomState(3).randint(0, 255, (7, 5, 4)).astype(np.uint8)
    assert np.array_equal(png_pixels(png_bytes(a)), a)
    assert box_of([0, 0, 1, 1])[0] == 0


# ---- through the plain env against the Esri stand-in --------------------------------------------------

@pytest.fixture
def mock(tmp_path, monkeypatch):
    monkeypatch.setenv("USERNAME", "tester")
    store = mock_esri.Store(str(tmp_path / "mock.sqlite"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), mock_esri.make_handler(mock_esri.Service(store, log=lambda *_: None), str(tmp_path),
                                                                          quiet=True))
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    mock_esri.load_services(store, sample.services(str(tmp_path), base))
    sample.write_images(str(tmp_path))
    path = str(tmp_path / "config.mock.jsonc")
    sample.write_config(path, base, str(tmp_path))
    with open(path, encoding="utf-8") as f:
        config = load_jsonc(f.read())
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield config, sample._created_plans(str(tmp_path))
    httpd.shutdown()
    httpd.server_close()


def test_the_plain_env_finds_a_catalog_image_by_its_id_and_its_file(mock):
    config, plans = mock
    env = PlainViewEnv(lambda: {"config": config}, _ask_directly)
    plan = plans[0]
    found = env.image(plan["id"])
    assert found.id == plan["id"] and found.catalog == "モック画像カタログ" and found.acquired == plan["acquired"]
    assert found.files == [(found.files[0][0], plan["id"] + ".tif")] and found.files[0][0].endswith(plan["id"] + ".tif")
    with pytest.raises(ViewError, match="は画像カタログになし"):
        env.image("NO_SUCH_IMAGE")
    v = Views(env)
    a = ok(v, "POST", "open", body={"image": plan["id"]})
    assert a["box"] == pytest.approx(list(plan["box"]), abs=1e-6) and a["bands"] == ["B1", "B2", "B3"]
