"""
対象物の流れ (core/dash_views/obs_flow.py, tsudo 2026-12-20 「ほな全部作って」): a record's chip cut from its
image (found by the catalog's id as 「開く」 finds it, else an image open in QGIS of that id or name) around the
record, north up, corrected as 画像補正 would (the image rule's correction, else 2 to 98 %; the stretch from the
whole image as it opens in MIKAGE, or with stretch=chip from the chip); centred on the record's own pixel of its file
when the page gives it (a record on a moved image), else on its place.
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
from mikage.core.dash_views import obs_flow  # noqa: E402
from mikage.core.dash_views.common import FoundImage, Placed, ViewError  # noqa: E402
from mikage.core.dash_views.plain import NO_QGIS, PlainViewEnv  # noqa: E402
from mikage.core.dash_views.raster import coarse, facts, mercator, read_box  # noqa: E402
from mikage.core.enhance.api import PRESETS  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.core.training import server as mock_esri  # noqa: E402


def png_pixels(data: bytes) -> np.ndarray:
    """An 8-bit RGBA PNG of png_bytes (filter 0 rows) back to H×W×4."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    w, h = struct.unpack(">II", data[16:24])
    at, idat = 8, b""
    while at < len(data):
        n = struct.unpack(">I", data[at:at + 4])[0]
        if data[at + 4:at + 8] == b"IDAT":
            idat += data[at + 8:at + 8 + n]
        at += 12 + n
    rows = np.frombuffer(zlib.decompress(idat), dtype=np.uint8).reshape(h, 1 + w * 4)
    return rows[:, 1:].reshape(h, w, 4)


def rgb_image(path, w=200, h=150, west=139.6, north=35.3, seed=1):
    rgb = np.random.RandomState(seed).randint(0, 255, (h, w, 3)).astype(np.uint8)
    sample.write_geotiff(str(path), w, h, rgb.tobytes(), west, north, 0.0005, 0.0005)
    return str(path)


def uint16_image(path):
    """A 16-bit image of 4 bands over 139.6–139.66, 35.25–35.3."""
    ds = gdal.GetDriverByName("GTiff").Create(str(path), 120, 100, 4, gdal.GDT_UInt16)
    for b in range(4):
        ds.GetRasterBand(b + 1).WriteArray(np.random.RandomState(b).randint(100, 4000, (100, 120)).astype(np.uint16))
    ds.SetGeoTransform((139.6, 0.0005, 0, 35.3, 0, -0.0005))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    ds.SetProjection(srs.ExportToWkt())
    ds = None
    return str(path)


class Env:
    """The env's parts a chip needs: images by id from a table, QGIS's layers from `layers`, the image rules."""

    def __init__(self, images, layers=None, rules=None):
        self.images, self.layers, self.asked = images, layers, []
        self._config, _ = parse_config({"imageRules": rules or []})

    def ready(self):
        return None

    def config(self):
        return self._config

    def image(self, image_id):
        self.asked.append(image_id)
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
    return Views(env, parts={"obs_flow": obs_flow})


def chip(v, **query):
    status, value = v.handle("GET", "/obs_flow/chip", {k: [str(x)] for k, x in query.items()}, None)
    assert status == 200, value
    assert value.kind == "image/png"
    return png_pixels(value.data)


def fail(v, **query):
    status, value = v.handle("GET", "/obs_flow/chip", {k: [str(x)] for k, x in query.items()}, None)
    assert status == 400
    return value["error"]["message"]


def whole(f, shown, rule=None, no_data=()):
    """What a chip looks like with the whole image's stretch: drawn with the look of the image read coarse."""
    look = obs_flow.look_of(f, shown, coarse(f, shown, None, list(no_data)), rule)
    return lambda bands, valid: obs_flow.drawn(bands, valid, look)


def mercator_box(lon, lat, span):
    half = span / 2 / math.cos(math.radians(lat))
    x, y = mercator(lon, lat)
    return x - half, y - half, x + half, y + half


def test_the_part_is_listed_and_says_whether_it_can_cut_chips():
    assert "obs_flow" in PARTS
    s = views(Env({})).state()["parts"]["obs_flow"]
    assert s["ok"] and s["label"] == "対象物の流れ" and s["chips"] and s["gdal"] and s["chipsWhy"] == ""
    assert s["sizes"] == [32, 2048] and s["spans"] == [10.0, 20000.0]


def test_a_chip_is_the_box_around_the_record_north_up_stretched_as_the_image(tmp_path):
    path = rgb_image(tmp_path / "a.tif")
    v = views(Env({"A": FoundImage("A", [(path, "a.tif")])}))
    got = chip(v, image="A", lon=139.65, lat=35.27, span=500, size=64)
    assert got.shape == (64, 64, 4) and (got[..., 3] == 255).all()
    # The same as reading that box and drawing it with the whole image's stretch (2–98 %)
    f = facts(path)
    bands, valid = read_box(f, [0, 1, 2], mercator_box(139.65, 35.27, 500), 64, 64)
    assert np.array_equal(got, whole(f, [0, 1, 2])(bands, valid))
    # stretch=chip: DRA over the chip
    own = chip(v, image="A", lon=139.65, lat=35.27, span=500, size=64, stretch="chip")
    assert np.array_equal(own, obs_flow.corrected(f, [0, 1, 2], bands, valid, None))
    assert fail(v, image="A", lon=139.65, lat=35.27, stretch="view") == "明るさの調整方法が不正（image か chip）"
    # Part of the box outside the image: transparent there
    edge = chip(v, image="A", lon=139.6, lat=35.27, span=500, size=64)
    assert edge[..., 3].any() and not edge[..., 3].all() and not edge[:, 0, 3].any()
    # Wholly outside, no place, a missing image: told (the image looked up once a while)
    assert fail(v, image="A", lon=140.5, lat=35.27) == "記録の場所が画像の外"
    assert fail(v, image="A", lon="", lat=35.27) == "記録の場所（経度・緯度）なし"
    assert fail(v, image="Z", lon=139.65, lat=35.27) == "Z は画像カタログになし"
    assert fail(v, image="Z", lon=139.65, lat=35.28) == "Z は画像カタログになし"
    assert v.env.asked.count("Z") == 1
    assert fail(v, image="", lon=139.65, lat=35.27) == "画像 ID なし"


def test_the_size_and_the_ground_are_kept_within_bounds(tmp_path):
    path = rgb_image(tmp_path / "a.tif")
    v = views(Env({"A": FoundImage("A", [(path, "a.tif")])}))
    assert chip(v, image="A", lon=139.65, lat=35.27, span=500, size=4000, tall=64).shape == (64, 2048, 4)
    assert chip(v, image="A", lon=139.65, lat=35.27, span=500, size=1).shape == (32, 32, 4)
    assert chip(v, image="A", lon=139.65, lat=35.27).shape == (128, 128, 4)
    assert fail(v, image="A", lon=139.65, lat=35.27, span="wide") == "広さが不正"


def test_the_records_own_pixel_of_its_file_is_the_centre(tmp_path):
    # Two files of one image side by side; the record's (b.tif) named by IMAGE_FILE
    a = rgb_image(tmp_path / "a.tif")
    b = rgb_image(tmp_path / "b.tif", west=139.7, seed=2)
    v = views(Env({"AB": FoundImage("AB", [(a, "scene/a.tif"), (b, "scene/b.tif")])}))
    # Pixel (100, 50) of b.tif is at 139.7 + 100.5 × 0.0005, 35.3 − 50.5 × 0.0005
    lon, lat = 139.7 + 100.5 * 0.0005, 35.3 - 50.5 * 0.0005
    want = chip(v, image="AB", lon=lon, lat=lat, span=300, size=48)
    # The record's place says elsewhere (the image was moved when it was recorded): its pixel wins
    moved = chip(v, image="AB", lon=lon + 0.004, lat=lat - 0.002, span=300, size=48, file="b.tif", px=100.5, py=50.5)
    assert np.array_equal(moved, want)
    # Without the file named, its place picks the file it falls in (and a pixel is not trusted then)
    assert np.array_equal(chip(v, image="AB", lon=lon, lat=lat, span=300, size=48, px=3, py=3), want)
    in_a = chip(v, image="AB", lon=139.65, lat=35.27, span=300, size=48)
    f = facts(a)
    bands, valid = read_box(f, [0, 1, 2], mercator_box(139.65, 35.27, 300), 48, 48)
    assert np.array_equal(in_a, whole(f, [0, 1, 2])(bands, valid))


def test_an_image_rule_gives_the_bands_and_the_correction(tmp_path):
    path = uint16_image(tmp_path / "WV3_b.tif")
    rules = [{"match": "^WV3_", "preset": "vivid", "bands": [3, 2, 1], "noData": {"values": [0]}}]
    v = views(Env({"B": FoundImage("B", [(path, "WV3_b.tif")])}, rules=rules))
    got = chip(v, image="B", lon=139.63, lat=35.275, span=800, size=40)
    rule = v.env.config().image_rules[0]
    assert list(rule.pipeline.ops) == list(PRESETS["vivid"].ops)
    f = facts(path)
    bands, valid = read_box(f, [2, 1, 0], mercator_box(139.63, 35.275, 800), 40, 40, [0.0])
    assert np.array_equal(got, whole(f, [2, 1, 0], rule, [0.0])(bands, valid))
    own = chip(v, image="B", lon=139.63, lat=35.275, span=800, size=40, stretch="chip")
    assert np.array_equal(own, obs_flow.corrected(f, [2, 1, 0], bands, valid, rule))
    # A 16-bit image without a rule: bands 1–3 stretched (2–98 %)
    plain = views(Env({"B": FoundImage("B", [(path, "b.tif")])}))
    other = chip(plain, image="B", lon=139.63, lat=35.275, span=800, size=40)
    assert other.shape == got.shape and not np.array_equal(other, got) and (other[..., 3] == 255).all()


def test_empty_sea_stays_dark_with_the_images_stretch_and_turns_to_grain_with_the_chips(tmp_path, monkeypatch):
    # Land (120–220) in the west, dark sea (10–20) in the east: a chip of the empty sea
    sea = np.random.RandomState(3).randint(10, 21, (150, 200)).astype(np.uint8)
    sea[:, :80] = np.random.RandomState(4).randint(120, 221, (150, 80))
    path = str(tmp_path / "sea.tif")
    sample.write_geotiff(path, 200, 150, np.dstack([sea] * 3).tobytes(), 139.6, 35.3, 0.0005, 0.0005)
    reads = []
    monkeypatch.setattr(obs_flow, "coarse", lambda *a: reads.append(a[2]) or coarse(*a))
    v = views(Env({"S": FoundImage("S", [(path, "sea.tif")])}))
    dark = chip(v, image="S", lon=139.68, lat=35.26, span=300, size=48)
    grain = chip(v, image="S", lon=139.68, lat=35.26, span=300, size=48, stretch="chip")
    assert dark[..., :3].mean() < 60 and dark[..., :3].max() < 128
    assert grain[..., :3].max() == 255 and grain[..., :3].std() > 50
    # The whole image is read once (coarse) for its stretch, then kept
    chip(v, image="S", lon=139.67, lat=35.27, span=300, size=48)
    assert reads == [None]


def test_an_image_not_in_the_catalogs_is_found_open_in_qgis(tmp_path):
    path = rgb_image(tmp_path / "local_7.tif")
    layers = [{"layer": "L1", "name": "local_7", "image": "", "time": None, "path": path, "enhance": ""}]
    v = views(Env({}, layers))
    # By the record's image id (a file's name for an image outside the catalogs) or its name
    assert chip(v, image="local_7.tif", lon=139.65, lat=35.27, span=300, size=32).shape == (32, 32, 4)
    assert chip(v, image="X1", name="local_7.tif", lon=139.65, lat=35.27, span=300, size=32).shape == (32, 32, 4)
    assert fail(v, image="other", lon=139.65, lat=35.27) == "other は画像カタログになし"
    # Without QGIS: the catalog's answer
    assert fail(views(Env({})), image="local_7.tif", lon=139.65, lat=35.27) == "local_7.tif は画像カタログになし"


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


def test_a_sample_ship_is_cut_from_its_catalog_image(mock):
    config, plans = mock
    v = Views(PlainViewEnv(lambda: {"config": config}, _ask_directly))
    assert v.state()["parts"]["obs_flow"]["chips"]
    plan = plans[0]
    ship = plan["ships"][0]
    got = chip(v, image=plan["id"], lon=ship["lon"], lat=ship["lat"], span=ship["length"] * 2.5, size=96)
    assert got.shape == (96, 96, 4) and (got[..., 3] == 255).all()
    # The ship is lighter than the sea around it (the sample draws ships light on dark water)
    centre = got[40:56, 40:56, :3].astype(int).mean()
    corner = got[:12, :12, :3].astype(int).mean()
    assert centre > corner
