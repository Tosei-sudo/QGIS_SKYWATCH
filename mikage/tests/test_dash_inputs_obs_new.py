"""
ダッシュボードの入力部品「観測記録の作成」 (core/dash_inputs/obs_new.py・obs_work.py, core/obs/elsewhere.py; tsudo 2026-12-25): records
made on an image of the catalog not open in QGIS, against the Esri stand-in and its sample images.
"""
from __future__ import annotations

import pytest

pytest.importorskip("osgeo.gdal")

from mikage.core import audit  # noqa: E402
from mikage.core import classification as cl  # noqa: E402
from mikage.core.analysis_server import _ask_directly  # noqa: E402
from mikage.core.dash_inputs import Inputs  # noqa: E402
from mikage.core.dash_inputs.plain import PlainInputEnv  # noqa: E402
from mikage.core.dash_views import Views  # noqa: E402
from mikage.core.dash_views import obs_flow, places  # noqa: E402
from mikage.core.dash_views.plain import PlainViewEnv  # noqa: E402
from mikage.core.obs.api import get_distance  # noqa: E402
from mikage.core.obs.book import ObservedImage  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.tests.test_dash_inputs import mock  # noqa: E402,F401 (the fixture)

#: The sample's images: the first has the records of two ships (船舶-1 of its own, …), all of one place.
#: The stand-in's three oldest images (their days go with today's).
FIRST, SECOND, THIRD = (plan["id"] for plan in sample.image_plans()[:3])
KIND = "船舶 > 貨物船"


class World:
    """The page's windows on the stand-in, as `python3 -m mikage.core.analysis_server` gives them."""

    def __init__(self, config):
        self.config = config
        self.env = PlainInputEnv(lambda: {"config": self.config}, _ask_directly)
        self.env.dash_views = self.views = Views(PlainViewEnv(lambda: {"config": self.config}, _ask_directly))
        self.inputs = Inputs(self.env)

    def ask(self, path, body, cap=""):
        return self.inputs.handle("POST", f"/obs_new/{path}", {"cap": [cap]} if cap else {}, body)

    def ok(self, path, body, cap=""):
        status, value = self.ask(path, body, cap)
        assert status == 200, value
        return value

    def ok_state(self):
        return self.inputs.state()["parts"]["obs_new"]

    def no(self, path, body, cap=""):
        status, value = self.ask(path, body, cap)
        assert status == 400, value
        return value["error"]["message"]

    def chip(self, **query):
        return self.views.handle("GET", "/obs_flow/chip", {k: [str(v)] for k, v in query.items()}, None)

    def rows(self, url):
        return [r["attributes"] for r in self.env.client().query_all(url, "1=1", None, geometry=False)]

    def records(self, image=""):
        return [r for r in self.rows(self.config["observationStores"][0]["url"]) if not image or r["IMAGE_ID"] == image]

    def work(self):
        return self.rows(self.config["assignments"] if isinstance(self.config["assignments"], str) else self.config["assignments"]["url"])

    def form(self, image=SECOND, **more):
        """A new record's body on an image: the id its form was given, at the middle of the image."""
        got = self.ok("around", {"image": {"id": image}})
        return {"image": {"id": image}, "recordId": got["recordId"], "lon": 139.7423, "lat": 35.3122, "values": {"kind": KIND, "object": ""}, **more}


@pytest.fixture
def world(mock, tmp_path):  # noqa: F811
    _base, config = mock
    for plan in sample._created_plans(str(tmp_path)):
        if plan["id"] in (FIRST, SECOND, THIRD):
            sample.write_image(str(tmp_path), plan)
    return World(config)


def test_the_image_with_its_records_and_the_things_of_the_others(world):
    first, second = (world.ok("around", {"image": {"id": i}}) for i in (FIRST, SECOND))
    assert len(first["records"]) == 2 and first["carried"] == []
    assert second["records"] == [] and {c["name"] for c in second["carried"]} == {r["name"] for r in first["records"]}
    assert {(c["side"], c["imageId"], c["area"], c["unclassed"]) for c in second["carried"]} == {("before", FIRST, "", False)}
    assert second["image"]["satellite"] == "SAR-Y1" and second["gapWhy"] == "" and second["keeps"]["unseen"]
    assert second["work"] == {"on": True, "shared": True, "mine": "", "holders": [], "open": [], "why": ""}
    assert "画像カタログになし" in world.no("around", {"image": {"id": "ZZZ"}}) and "画像なし" in world.no("around", {})
    # QGIS's own: the images, the one recorded on and what is said there are as they were
    book = world.env.book()
    assert book.images == [] and book.current is None and set(book.visitors) == {FIRST, SECOND}


def test_the_points_are_rear_front_and_sides(world):
    image, lat, lon = {"id": SECOND}, 35.3122, 139.7423
    got = world.ok("measure", {"image": image, "points": [[lon, lat]]})
    assert (got["lon"], got["lat"], got["length"], got["heading"], got["width"]) == (lon, lat, None, None, None)
    rear, front = [lon, lat], [lon, lat + 0.001]
    got = world.ok("measure", {"image": image, "points": [rear, front], "kind": KIND})
    assert got["heading"] == pytest.approx(0, abs=1e-6) and got["length"] == pytest.approx(get_distance(rear, front)) and got["lat"] == pytest.approx(lat + 0.0005)
    assert {c["name"] for c in got["candidates"]} <= {"船舶-1", "船舶-2"} and got["candidates"][0]["reasons"]
    wide = world.ok("measure", {"image": image, "points": [rear, front, [lon + 0.0001, lat]]})
    assert wide["width"] == pytest.approx(2 * get_distance([lon, lat], [lon + 0.0001, lat]), rel=1e-3)
    assert "1〜4 か所" in world.no("measure", {"image": image, "points": []}) and "不正" in world.no("measure", {"image": image, "points": [[1, 200]]})
    assert "記録不可" in world.no("measure", {"image": image, "points": [[139, 35], [140, 35]]})


def test_a_new_record_as_the_docks_form_makes_it(world):
    form = world.form(pixel={"file": f"{SECOND}.tif", "x": 12.5, "y": 30.25})
    form["values"].update(activity="停泊", confidence="推定", length="１２０．５", heading=370, note="ダッシュボードから", quantity="3")
    got = world.ok("save", form)
    assert got["ok"] and "（停泊）を記録" in got["said"] and got["record"]["name"] == "貨物船" and got["recordId"] != form["recordId"]
    (row,) = world.records(SECOND)
    assert (row["OBS_ID"], row["IMAGE_NAME"], row["SATELLITE"], row["KIND"], row["LENGTH_M"], row["HEADING"], row["QUANTITY"]) == \
        (form["recordId"], SECOND, "SAR-Y1", KIND, 120.5, 10, 3)
    assert (row["IMAGE_FILE"], row["PIXEL_X"], row["PIXEL_Y"], row["OBSERVER"]) == (f"{SECOND}.tif", 12.5, 30.25, "tester")
    # The image is one's 担当 now; the page reads both tables again, QGIS its 分担
    assert [(x["IMAGE_ID"], x["ASSIGNEE"], x["STATUS"]) for x in world.work()] == [(SECOND, "tester", "作業中")]
    assert len(got["wrote"]) == 2 and ("work", [SECOND]) in world.env.changes and ("obs_new", [SECOND]) in world.env.changes
    # Not the dock's: no draft, nothing remembered for its form
    book = world.env.book()
    assert book.drafts() == [] and book.last.kind == ""
    after = world.ok("around", {"image": {"id": SECOND}, "again": False})
    assert [r["id"] for r in after["records"]] == [form["recordId"]] and after["work"]["mine"] == "作業中"


def test_put_on_a_map_its_pixel_is_found_and_a_record_of_the_image_is_set_right(world):
    form = world.form()
    form["values"].update(activity="停泊", length="100", heading="10", note="はじめ")
    saved = world.ok("save", form)["record"]
    assert saved["file"] == f"{SECOND}.tif" and saved["px"] > 0 and saved["py"] > 0
    # The record's own form: the same record, where it is, then moved to where it was measured again; then gone
    right = {**form, "recordId": world.ok("around", {"image": {"id": SECOND}})["recordId"], "edit": saved["id"], "updatedAt": saved["updatedAt"], "lon": 139.743}
    right["values"] = {**form["values"], "object": saved["name"], "activity": "", "confidence": "推定", "length": "110"}
    got = world.ok("save", right)["record"]
    assert (got["id"], got["activity"], got["length"], got["confidence"], got["note"]) == (saved["id"], "", 110, "推定", "はじめ")
    assert (got["lon"], got["px"]) == (saved["lon"], saved["px"])
    assert "開いた後に更新" in world.no("save", right)
    moved = world.ok("save", {**right, "updatedAt": got["updatedAt"], "move": True})["record"]
    assert moved["id"] == saved["id"] and moved["lon"] == pytest.approx(139.743) and moved["px"] > saved["px"]
    gone = world.ok("save", {**right, "updatedAt": moved["updatedAt"], "seen": "gone"})["record"]
    assert gone["id"] == saved["id"] and not gone["present"] and len(world.records(SECOND)) == 1
    assert "見つからない" in world.no("save", {**right, "image": {"id": THIRD}})


def test_a_record_set_right_to_another_large_class_is_asked_about(world):
    thing = world.ok("around", {"image": {"id": SECOND}})["carried"][0]
    here = world.ok("carry", {"image": {"id": SECOND}, "things": [thing["objectId"]], "seen": "present"})["records"][0]
    other = next(k for k in world.ok("around", {"image": {"id": SECOND}})["kinds"] if not k.startswith("船舶"))
    body = {"image": {"id": SECOND}, "recordId": world.ok("around", {"image": {"id": SECOND}})["recordId"], "edit": here["id"], "updatedAt": here["updatedAt"],
            "lon": here["lon"], "lat": here["lat"], "values": {"kind": other, "object": here["name"]}}
    asked = world.ok("save", body)
    assert (asked["ok"], asked["ask"]) == (False, "across")
    assert "他の記録 1 件" in world.ok("save", {**body, "across": "whole"})["said"]
    assert {r["KIND"] for r in world.records() if r["OBJECT_ID"] == thing["objectId"]} == {other}


def test_pressed_again_it_is_the_same_record(world):
    """The answer lost on the way (a break after the server took it): 保存 again with the same form changes that record."""
    form = world.form()
    first = world.ok("save", form)
    form["values"].update(note="直した")
    again = world.ok("save", {**form, "lon": 139.7424})
    (row,) = world.records(SECOND)
    assert row["OBS_ID"] == form["recordId"] and row["NOTE"] == "直した" and again["record"]["objectId"] == first["record"]["objectId"]
    assert row["OBSERVER"] == "tester" and again["record"]["lon"] == 139.7424
    # An id no form was given (an old page): looked for first, then a record of its own
    world.ok("save", {**form, "recordId": "11112222-3333-4444-5555-666677778888"})
    assert len(world.records(SECOND)) == 2
    assert "記録の ID なし" in world.no("save", {**form, "recordId": "x'; --"})


def test_a_save_that_fails_leaves_nothing_behind(world, monkeypatch):
    form, book = world.form(), world.env.book()
    real = book.store.save

    def refuses(rows):
        raise RuntimeError("保存先の応答なし")

    monkeypatch.setattr(book.store, "save", refuses)
    assert "保存に失敗" in world.no("save", form)
    assert book.drafts() == [] and world.records(SECOND) == [] and not any(o.image_id == SECOND for o in book.records)
    monkeypatch.setattr(book.store, "save", real)
    world.ok("save", form)
    assert [r["OBS_ID"] for r in world.records(SECOND)] == [form["recordId"]]


def test_what_the_form_stops_on(world):
    form = world.form()
    for change, why in (({"kind": ""}, "分類を選択"), ({"kind": "潜水艦"}, "分類体系にない"), ({"length": "長い"}, "長さは数値"), ({"width": "-3"}, "0 より大きい"),
                        ({"quantity": "0"}, "1 以上の整数")):
        assert why in world.no("save", {**form, "values": {**form["values"], **change}})
    assert "引き継ぐ対象物" in world.no("save", {**form, "source": "nobody"})
    assert world.records(SECOND) == [] and world.work() == []


def test_what_the_form_offers_for_a_class(world):
    got = world.ok("kind", {"kind": KIND})
    # The sample's classes name their activities: one of another class goes when the class is chosen again (`own`)
    assert (got["kind"], got["problem"], got["own"]) == (KIND, "", True) and "停泊" in got["activities"]
    assert world.ok("kind", {"kind": ""})["own"] is False


def test_a_thing_carried_over_and_asked_about_when_it_is_there(world):
    carried = world.ok("around", {"image": {"id": SECOND}})["carried"]
    source = next(c for c in carried if c["name"] == "船舶-1")
    form = world.form(source=source["id"])
    form["values"].update(object="船舶-1", length="150")
    got = world.ok("save", form)
    assert got["record"]["objectId"] == source["objectId"] and got["record"]["length"] == 150
    # Once an image: asked, then the record there changed, or a second one
    more = {**world.form(source=source["id"]), "values": {"kind": KIND, "object": "船舶-1", "note": "もう一度"}}
    asked = world.ok("save", more)
    assert (asked["ok"], asked["ask"], asked["record"]["id"]) == (False, "twice", form["recordId"]) and len(world.records(SECOND)) == 1
    over = world.ok("save", {**more, "twice": "over"})
    (row,) = world.records(SECOND)
    assert over["record"]["id"] == form["recordId"] and (row["NOTE"], row["LENGTH_M"]) == ("もう一度", 150)
    world.ok("save", {**more, "twice": "second"})
    assert len(world.records(SECOND)) == 2 and len({r["OBJECT_ID"] for r in world.records(SECOND)}) == 1
    # Another 大分類 than its other records: asked, and a thing of its own when so said
    other = {**world.form(THIRD, source=source["id"]), "values": {"kind": "車両", "object": ""}}
    world.ok("finish", {"image": {"id": SECOND}, "sure": True})
    asked = world.ok("save", other)
    assert asked["ask"] == "across" and "別の対象物に分割するか" in asked["text"]
    split = world.ok("save", {**other, "across": "split"})
    assert split["record"]["objectId"] != source["objectId"] and split["record"]["kind"] == "車両"


def test_several_things_at_once(world):
    carried = world.ok("around", {"image": {"id": SECOND}})["carried"]
    ids = [c["objectId"] for c in carried]
    got = world.ok("carry", {"image": {"id": SECOND}, "things": [*ids, "OBJ-NONE"], "seen": "present"})
    assert "2 の対象物を継続として記録" in got["said"] and "1 件は記録済みか" in got["said"] and len(got["records"]) == 2
    rows = world.records(SECOND)
    assert {r["PRESENT"] for r in rows} == {1} and {r["IMAGE_FILE"] for r in rows} == {f"{SECOND}.tif"}
    # Where its place is in the file, as the chip of the image shows it
    facts = obs_flow.on_map(world.views.ask({}), SECOND)[0][0].facts
    assert all(0 < r["PIXEL_X"] < facts.width and 0 < r["PIXEL_Y"] < facts.height for r in rows)
    assert world.no("carry", {"image": {"id": SECOND}, "things": ids, "seen": "gone"}).startswith("この画像に記録済み")
    # Gone, 不可 (why): on the next image
    world.ok("finish", {"image": {"id": SECOND}, "sure": True})
    world.ok("carry", {"image": {"id": THIRD}, "things": ids[:1], "seen": "gone"})
    world.ok("carry", {"image": {"id": THIRD}, "things": ids[1:], "seen": "unseen", "reason": "雲"})
    assert sorted((r["PRESENT"] is None, r["UNSEEN_REASON"] or "", r["ACTIVITY"] or "") for r in world.records(THIRD)) == [(False, "", ""), (True, "雲", "")]
    assert "対象物を選択" in world.no("carry", {"image": {"id": THIRD}, "things": []})


def test_the_things_in_the_images_gap_are_not_offered(world, tmp_path, monkeypatch):
    from osgeo import gdal

    # The second image without data up to between the two ships
    records = sorted(world.ok("around", {"image": {"id": FIRST}})["records"], key=lambda r: r["lon"])
    path = str(tmp_path / "catalog" / f"{SECOND}.tif")
    ds = gdal.Open(path, gdal.GA_Update)
    west, dx = ds.GetGeoTransform()[0], ds.GetGeoTransform()[1]
    cut = int(((records[0]["lon"] + records[1]["lon"]) / 2 - west) / dx)
    for b in range(1, ds.RasterCount + 1):
        band = ds.GetRasterBand(b)
        values = band.ReadAsArray().clip(1)
        values[:, :cut] = 0
        band.WriteArray(values)
        band.SetNoDataValue(0)
    ds = band = None
    asked = []
    drawn = places._drawn
    monkeypatch.setattr(places, "_drawn", lambda x, lon, lat, reach: asked.append(lon) or drawn(x, lon, lat, reach))
    for _again in range(2):
        got = world.ok("around", {"image": {"id": SECOND}})
        assert [c["name"] for c in got["carried"]] == [records[1]["name"]] and (got["gap"], got["gapWhy"]) == (1, "")
    assert sorted(asked) == pytest.approx([r["lon"] for r in records])  # read once
    # 点検 does not look for it either
    world.ok("carry", {"image": {"id": SECOND}, "things": [records[1]["objectId"]], "seen": "present"})
    assert "前の画像の対象物" not in str(world.ok("finish", {"image": {"id": SECOND}}).get("check"))


def test_an_image_that_cannot_be_read_offers_every_thing(world, tmp_path):
    (tmp_path / "catalog" / f"{SECOND}.tif").unlink()
    got = world.ok("around", {"image": {"id": SECOND}})
    assert len(got["carried"]) == 2 and "ファイルなし" in got["gapWhy"]
    world.ok("carry", {"image": {"id": SECOND}, "things": [c["objectId"] for c in got["carried"]], "seen": "present"})
    assert {r["PIXEL_X"] for r in world.records(SECOND)} == {None}


def test_the_work_open_elsewhere_comes_first(world):
    world.ok("save", world.form(SECOND))
    form = world.form(THIRD)
    asked = world.ok("save", form)
    assert (asked["ok"], asked["ask"]) == (False, "open") and [x["image"] for x in asked["work"]["open"]] == [SECOND]
    assert world.records(THIRD) == [] and world.ok("carry", {"image": {"id": THIRD}, "things": ["OBJ-1"], "seen": "present"})["ask"] == "open"
    # One's own record is there: closed by 点検して完了, not given back
    assert "担当の解除は不可" in world.no("release", {"image": {"id": SECOND}})
    found = world.ok("finish", {"image": {"id": SECOND}})
    assert not found["ok"] and {f["label"] for f in found["check"]["findings"]} and found["check"]["own"] == 1 and found["work"]["mine"] == "作業中"
    kept = []
    audit_was, audit._log = audit._log, type("Log", (), {"put": lambda self, *a: kept.append(a)})()
    try:
        done = world.ok("finish", {"image": {"id": SECOND}, "sure": True, "why": "小さいので"})
    finally:
        audit._log = audit_was
    assert done["ok"] and "担当を完了" in done["said"] and "確認待ちに 1 件" in done["said"] and done["work"]["mine"] == ""
    (line,) = [a for a in kept if a[1] == "obs-check"]
    assert line[2]["result"] == "warning" and "小さいので" in line[2]["detail"]["note"]
    assert {x["STATUS"] for x in world.work()} == {"完了"} and world.records(SECOND)[0]["REVIEW_STATE"] == "確認待ち"
    assert world.ok("save", form)["ok"]


def test_a_work_with_nothing_recorded_is_given_back(world):
    world.inputs.handle("POST", "/work/take", {}, {"image": {"id": SECOND}})
    assert world.ok("around", {"image": {"id": SECOND}})["work"]["mine"] == "作業中"
    got = world.ok("release", {"image": {"id": SECOND}})
    assert "担当を解除" in got["said"] and world.work() == [] and got["work"]["mine"] == ""
    assert "自分の担当なし" in world.no("finish", {"image": {"id": SECOND}})


def test_one_person_an_image(world):
    """排他: not recorded on an image someone else holds; nor when who holds it cannot be read."""
    table = world.config["assignments"]
    url = table if isinstance(table, str) else table["url"]
    world.config = {**world.config, "assignments": {"url": url, "mode": "exclusive"}}
    world.env.client().apply_edits(url, adds=[{"attributes": {"IMAGE_ID": SECOND, "ASSIGNEE": "鈴木", "STATUS": "作業中"}}])
    form = world.form()
    assert "鈴木 さんが担当中" in world.no("save", form) and world.records(SECOND) == []
    world.config = {**world.config, "assignments": {"url": url, "mode": "shared"}}
    assert world.ok("save", form)["ok"] and len(world.work()) == 2


def test_without_the_table_no_one_is_asked(world):
    world.config = {**world.config, "assignments": None, "observationStores": [{**world.config["observationStores"][0], "reviews": None}]}
    assert world.ok("around", {"image": {"id": SECOND}})["work"]["on"] is False
    assert world.ok("save", world.form())["ok"] and world.ok("save", world.form(THIRD))["ok"]
    assert "分担の表が未設定" in world.no("finish", {"image": {"id": SECOND}})


def test_an_image_open_in_qgis_is_recorded_on_as_it_is_there(world):
    book = world.env.book()
    here = ObservedImage("scan.tif", "scan.tif", 1797800000000, [139.7, 35.28, 139.8, 35.34], "L1", "typed", satellite="手入力")
    book.set_open_images([here], "L1")
    asked = []
    book.locate = lambda image, lon, lat: asked.append(image) or ("scan.tif", 5.0, 6.0)
    got = world.ok("around", {"image": {"id": "scan.tif"}})
    assert got["image"]["qgis"] and got["image"]["satellite"] == "手入力" and len(got["carried"]) == 2
    world.ok("carry", {"image": {"id": "scan.tif"}, "things": [got["carried"][0]["objectId"]], "seen": "present"})
    (row,) = world.records("scan.tif")
    assert (row["PIXEL_X"], row["PIXEL_Y"], row["SATELLITE"]) == (5, 6, "手入力") and asked and book.visitors == {}


def test_a_scene_is_recorded_on_as_its_joined_image(world, monkeypatch):
    """結合画像: any scene is the whole image (its first scene's id), the record's file named with the scene."""
    from mikage.core import image_joins

    world.config = {**world.config, "imageJoins": world.config["observationStores"][0]["url"]}
    monkeypatch.setattr(image_joins, "load_joins", lambda client, source, ids: [image_joins.ImageJoin(SECOND, (SECOND, THIRD))])
    got = world.ok("around", {"image": {"id": THIRD}})
    assert (got["image"]["id"], got["image"]["scenes"]) == (SECOND, 2) and len(got["carried"]) == 2 and got["gapWhy"] == ""
    assert {c["scene"] for c in got["carried"]} == {SECOND} and got["image"]["ids"] == [SECOND, THIRD]
    world.ok("save", {**world.form(THIRD), "pixel": {"file": f"{THIRD}.tif", "x": 1, "y": 2}})
    world.ok("carry", {"image": {"id": THIRD}, "things": [got["carried"][0]["objectId"]], "seen": "present"})
    # The picture of a record of the joined image is cut from its scene's file, not from the first scene's
    seen = []
    whole = obs_flow._pick_file
    monkeypatch.setattr(obs_flow, "_pick_file", lambda ask, found, *rest: seen.append((found.id, rest[0])) or whole(ask, found, *rest))
    status, _picture = world.chip(image=SECOND, file=f"{THIRD}/{THIRD}.tif", lon=139.7423, lat=35.3122, span=200)
    assert status == 200 and seen == [(THIRD, f"{THIRD}.tif")]
    assert sorted(r["IMAGE_FILE"] for r in world.records(SECOND)) == [f"{THIRD}/{THIRD}.tif", f"{SECOND}/{SECOND}.tif"] and world.records(THIRD) == []


def test_nothing_over_the_limit_and_nothing_below_the_images_level(world):
    world.config = {**world.config, "classification": {"levels": ["公開", "秘密", "極秘"], "default": "公開"}}
    catalog = world.config["imageCatalogs"][0]
    world.config["imageCatalogs"] = [{**catalog, "securityLevel": {"rules": [{"field": catalog["fields"]["id"], "match": "*", "level": "公開"},
                                                                             {"field": catalog["fields"]["id"], "match": THIRD, "level": "秘密"}]}}]
    cl.use(world.env.config().classification)
    try:
        world.ok("save", world.form(THIRD))
        assert world.records(THIRD)[0]["SECURITY_LEVEL"] == "秘密"
        assert world.no("around", {"image": {"id": THIRD}}, "公開") == "表示の上限を超える画像"
        assert world.no("save", world.form(THIRD), "公開") == "表示の上限を超える画像"
        # The record of the secret image is not among those of the images before and after; without the limit it is
        world.ok("finish", {"image": {"id": THIRD}, "sure": True})
        seen = lambda cap: {c["imageId"] for c in world.ok("around", {"image": {"id": SECOND}}, cap)["carried"]}  # noqa: E731
        assert seen("公開") == {FIRST} and seen("") == {FIRST, THIRD}
    finally:
        cl.use(None)


def test_only_for_those_who_record(world):
    world.env.roles = []
    status, value = world.inputs.handle("GET", "/state", {}, None)
    assert status == 200 and value["parts"]["obs_new"]["ok"]
    world.env.allows = lambda feature: feature != "observations.record"
    assert not world.inputs.state()["parts"]["obs_new"]["ok"]
    assert "担当" in world.no("save", {"image": {"id": SECOND}})
