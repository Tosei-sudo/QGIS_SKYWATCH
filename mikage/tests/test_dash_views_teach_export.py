"""
AI教師データの書き出し (core/dash_views/teach_export.py, tsudo 2026-12-26): the records of the images a dashboard's panel names, each image's as
the GeoJSON 「観測記録をピクセル座標で書き出す」 writes, against the Esri stand-in and its sample images (test_qgis_pixel_boxes.py compares
the two in QGIS).
"""
from __future__ import annotations

import json
import os

import pytest

pytest.importorskip("osgeo.gdal")

from mikage.core import classification as cl  # noqa: E402
from mikage.core.analysis_server import _ask_directly  # noqa: E402
from mikage.core.dash_inputs import Inputs  # noqa: E402
from mikage.core.dash_inputs.plain import PlainInputEnv  # noqa: E402
from mikage.core.dash_views import Views  # noqa: E402
from mikage.core.dash_views.plain import PlainViewEnv  # noqa: E402
from mikage.core.dash_views.raster import facts, pixel_of, place_of  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.tests.test_dash_inputs import mock  # noqa: E402,F401 (the fixture)

FIRST, SECOND, THIRD = (plan["id"] for plan in sample.image_plans()[:3])


class World:
    """The page's windows on the stand-in, as `python3 -m mikage.core.analysis_server` gives them."""

    def __init__(self, config, folder, roles=None):
        self.config, self.folder = config, folder
        self.env = PlainInputEnv(lambda: {"config": self.config}, _ask_directly, roles)
        self.views = Views(PlainViewEnv(lambda: {"config": self.config}, _ask_directly, roles=roles))
        self.env.dash_views, self.views.env.dash_inputs = self.views, Inputs(self.env)

    def ask(self, body, cap=""):
        return self.views.handle("POST", "/teach_export/boxes", {"cap": [cap]} if cap else {}, body)

    def boxes(self, images, cap="", **more):
        status, value = self.ask({"images": images, **more}, cap)
        assert status == 200, value
        return value["images"]

    @property
    def store(self):
        return self.config["observationStores"][0]["url"]

    def rows(self, image):
        return [r["attributes"] for r in self.env.client().query_all(self.store, "1=1", None, geometry=False) if r["attributes"]["IMAGE_ID"] == image]

    def change(self, image, n, **values):
        """The n-th record of an image given other values."""
        row = self.rows(image)[n]
        self.env.client().apply_edits(self.store, updates=[{"attributes": {"OBJECTID": row["OBJECTID"], **values}}])
        return row["OBS_ID"]

    def path(self, image):
        return os.path.join(self.folder, "catalog", image + ".tif")


@pytest.fixture
def world(mock, tmp_path):  # noqa: F811
    _base, config = mock
    for plan in sample._created_plans(str(tmp_path)):
        if plan["id"] in (FIRST, SECOND):
            sample.write_image(str(tmp_path), plan)
    return World(config, str(tmp_path))


def test_each_image_is_its_own_geojson_of_all_its_records(world):
    first, second, third = world.boxes([FIRST, SECOND, THIRD])
    rows = world.rows(FIRST)
    assert (first["id"], first["why"], first["count"], first["moved"], first["unplaced"]) == (FIRST, "", len(rows), False, 0) and len(rows) == 2
    data = json.loads(first["text"])
    assert data["type"] == "FeatureCollection" and data["mikage"]["format"] == "mikage-pixel-boxes"
    size = facts(world.path(FIRST))
    assert data["mikage"]["images"] == [{"image_id": FIRST, "image_name": first["name"], "image_file": FIRST + ".tif", "width": size.width, "height": size.height,
                                         "georeferenced": True}]
    by_id = {f["properties"]["obs_id"]: f for f in data["features"]}
    assert set(by_id) == {r["OBS_ID"] for r in rows}
    for r in rows:
        f = by_id[r["OBS_ID"]]
        p = f["properties"]
        # The box is about the pixel of the record's place, its polygon where the file puts that pixel (written to 1/100 pixel)
        assert (p["cx"], p["cy"]) == pytest.approx((r["PIXEL_X"], r["PIXEL_Y"]) if r.get("PIXEL_X") is not None else pixel_of(size, p["lon"], p["lat"]), abs=0.02)
        ring = f["geometry"]["coordinates"][0][:-1]
        assert (sum(x for x, _y in ring) / 4, sum(y for _x, y in ring) / 4) == pytest.approx(place_of(size, p["cx"], p["cy"]), abs=1e-6)
    # An image nothing was recorded on is a file without a feature (all of it background); one not found is told, the others written
    assert second["count"] == len(world.rows(SECOND)) and json.loads(second["text"])["mikage"]["images"][0]["image_id"] == SECOND
    assert "text" not in third and third["id"] == THIRD and "ファイルなし" in third["why"]
    assert "画像カタログになし" in world.boxes(["ZZZ"])[0]["why"]


def test_what_is_left_out_is_counted_and_the_kinds_and_sizes_asked_for(world):
    gone = world.change(FIRST, 0, PRESENT=0)
    left = world.boxes([FIRST])[0]
    assert left["count"] == 1 and left["skipped"] == {"消失の記録": 1} and gone not in left["text"]
    kind = world.rows(FIRST)[1]["KIND"]
    assert world.boxes([FIRST], kinds=[kind.split(" > ")[0]])[0]["count"] == 1
    assert world.boxes([FIRST], kinds=["航空機"])[0]["skipped"] == {"消失の記録": 1, "対象外の種別": 1}
    world.change(FIRST, 1, LENGTH_M=None, WIDTH_M=None, HEADING=None)
    assert world.boxes([FIRST])[0]["count"] == 1
    assert world.boxes([FIRST], measuredOnly=True)[0]["skipped"] == {"消失の記録": 1, "長さを測っていない記録": 1}
    # A deleted record is not one
    world.change(FIRST, 1, DELETED_AT=5)
    assert world.boxes([FIRST])[0] | {"text": ""} == {**left, "count": 0, "text": ""}


def test_asked_wrongly_or_by_who_may_not(world):
    assert world.ask({})[1]["error"]["message"] == "画像なし（書き出す画像を選ぶ）"
    part = lambda w: w.views.state()["parts"]["teach_export"]  # noqa: E731
    assert part(world)["ok"] and part(world)["capped"] and part(world)["store"]
    other = World(world.config, world.folder, roles=["OBSERVER"])
    assert not part(other)["ok"] and "AI教師データの書き出しは" in part(other)["why"]
    assert other.ask({"images": [FIRST]})[0] == 400
    # MIKAGE without a store of records, without the window beside it
    bare = World({**world.config, "observationStores": []}, world.folder)
    assert not part(bare)["ok"] and "保存先" in bare.ask({"images": [FIRST]})[1]["error"]["message"]
    world.views.env.dash_inputs = None
    assert not part(world)["ok"]


def test_under_a_cap_the_records_and_images_over_it_are_left_out(world):
    top = "極秘"
    catalog = world.config["imageCatalogs"][0]
    world.config = {**world.config, "classification": {"levels": ["公開", top], "default": "公開"}, "imageCatalogs": [
        {**catalog, "securityLevel": {"rules": [{"field": catalog["fields"]["id"], "match": m, "level": level} for m, level in (("*", "公開"), (SECOND, top))]}}]}
    cl.use(world.env.config().classification)
    try:
        hidden = world.change(FIRST, 0, SECURITY_LEVEL=top)
        first, second = world.boxes([FIRST, SECOND], cap="公開")
        assert first["count"] == 1 and hidden not in first["text"]
        assert second["why"] == "表示の上限を超える画像" and "text" not in second
        both = world.boxes([FIRST, SECOND])
        assert [(x["count"], x["level"]) for x in both] == [(2, top), (len(world.rows(SECOND)), top)] and first["level"] == "公開"
    finally:
        cl.use(None)


def test_a_joined_image_is_written_with_its_scenes_files(world, monkeypatch):
    """結合画像: its records keep 「scene/file」; every scene's file is among the images of its one GeoJSON."""
    from mikage.core import image_joins

    sample.write_image(world.folder, next(p for p in sample._created_plans(world.folder) if p["id"] == THIRD))
    world.config = {**world.config, "imageJoins": world.store}
    monkeypatch.setattr(image_joins, "load_joins", lambda client, source, ids: [image_joins.ImageJoin(SECOND, (SECOND, THIRD))])
    kept = world.change(FIRST, 0, IMAGE_ID=SECOND, IMAGE_FILE=f"{THIRD}/{THIRD}.tif", PIXEL_X=100, PIXEL_Y=200)
    data = json.loads(world.boxes([SECOND])[0]["text"])
    assert [i["image_file"] for i in data["mikage"]["images"]] == [f"{SECOND}/{SECOND}.tif", f"{THIRD}/{THIRD}.tif"]
    p = next(f["properties"] for f in data["features"] if f["properties"]["obs_id"] == kept)
    assert (p["image_file"], p["cx"], p["cy"], p["position_from"]) == (f"{THIRD}/{THIRD}.tif", 100, 200, "記録時の画素")
