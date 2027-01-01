"""
「外形の入力」 (core/dash_inputs/outline.py, outline_kept.py, core/obs/unmeasured.py; tsudo 2027-01-01): the records of one or two points listed,
measured on their images by metres from the middle of the picture, put off and taken back, against the Esri stand-in and its images.
"""
from __future__ import annotations

import math
import struct
from dataclasses import replace

import pytest

pytest.importorskip("osgeo.gdal")

from mikage.core.dash_inputs.outline_kept import MOST_OFF, Kept  # noqa: E402
from mikage.core.obs.api import Observation, RecordQuery, Unmeasured, find_unmeasured, get_distance, measured_before, outline_points, unmeasured_by  # noqa: E402
from mikage.tests.test_dash_inputs import mock  # noqa: E402,F401 (the fixture)
from mikage.tests.test_dash_inputs_obs_new import FIRST, KIND, SECOND, THIRD, world  # noqa: E402,F401 (the fixture)


class Screen:
    """The screen's window on the stand-in."""

    def __init__(self, world):  # noqa: F811
        self.world = world

    def ask(self, path, body=None):
        return self.world.inputs.handle("GET" if body is None else "POST", f"/outline/{path}", {}, body)

    def ok(self, path, body=None):
        status, value = self.ask(path, body)
        assert status == 200, value
        return value

    def no(self, path, body):
        status, value = self.ask(path, body)
        assert status == 400, value
        return value["error"]["message"]

    def listed(self, without=(), **where):
        return self.ok("list", {"where": where, "without": list(without)})

    def names(self, **where):
        return [r["name"] for r in self.listed(**where)["records"]]

    def save(self, r, **more):
        return self.ok("save", {"id": r["id"], "updatedAt": r["updatedAt"], **more})

    def row(self, r):
        return next(x for x in self.world.records() if x["OBS_ID"] == r["id"])

    def one_point(self, image=SECOND, **more):
        """A new record of one point on an image, as the list has it."""
        form = self.world.form(image, **more)
        made = self.world.ok("save", form)["record"]
        return next(r for r in self.listed()["records"] if r["id"] == made["id"])

    def give(self, r, **values):
        """The record's row changed by someone else."""
        store = self.world.config["observationStores"][0]
        client = self.world.env.client()
        oid = client.layer(store["url"]).object_id_field
        client.apply_edits(store["url"], updates=[{"attributes": {oid: self.row(r)[oid], **values}}])


@pytest.fixture
def screen(world):  # noqa: F811
    return Screen(world)


def test_the_records_without_a_width_are_listed(screen):
    assert screen.ok("state") == {"store": screen.world.env.book().store.label, "where": None, "today": 0}
    got = screen.listed()
    assert got["total"] == len(got["records"]) == 2 and (got["off"], got["today"]) == (0, 0)
    assert {(r["points"], r["width"], r["imageId"]) for r in got["records"]} == {(2, None, FIRST)} and not any("before" in r for r in got["records"])
    one = screen.one_point()
    got = screen.listed()
    # The last image first
    assert [(r["imageId"], r["points"]) for r in got["records"]] == [(SECOND, 1), (FIRST, 2), (FIRST, 2)] and got["records"][0]["id"] == one["id"]
    assert screen.names(points=[1]) == [one["name"]] and len(screen.names(points=[2])) == 2
    # The conditions last used are kept on this PC
    assert screen.ok("state")["where"] == {"points": [2], "kinds": [], "from": None, "to": None, "satellites": [], "observers": [], "area": ""}


def test_by_class_time_satellite_and_who(screen):
    one = screen.one_point()
    top = KIND.split(" > ")[0]
    assert one["name"] in screen.names(kinds=[top]) and screen.names(kinds=[KIND], points=[1]) == [one["name"]] and screen.names(kinds=["航空機"]) == []
    assert screen.names(satellites=[one["satellite"]]) == [one["name"]] and screen.names(observers=["tester"]) == [one["name"]]
    assert screen.names(**{"from": one["imageTime"]}) == [one["name"]] and len(screen.names(to=one["imageTime"] - 1)) == 2
    offered = screen.ok("choices", {})
    assert {k["name"]: k["rows"] for k in offered["kinds"] if k["rows"]}[KIND] >= 1 and sum(k["rows"] for k in offered["kinds"]) == 3
    assert {"name": "tester", "rows": 1} in offered["observers"] and {"name": one["satellite"], "rows": 1} in offered["satellites"]
    # A 地域: the records inside its polygon
    port = next(a["id"] for a in offered["areas"] if a["name"] == "横須賀本港")
    far = screen.one_point(lon=139.95, lat=35.5)
    assert one["id"] in [r["id"] for r in screen.listed(area=port)["records"]] and len(screen.names()) == 4 == len(screen.names(area=port)) + 1
    assert far["id"] not in [r["id"] for r in screen.listed(area=port)["records"]]
    assert "地域なし" in screen.no("list", {"where": {"area": "999999"}})


def test_what_cannot_be_measured_is_not_listed(screen):
    first, second = screen.listed()["records"]
    screen.give(first, QUANTITY=3)
    assert screen.names() == [second["name"]]
    screen.give(first, QUANTITY=1)
    screen.give(second, PRESENT=0)
    assert screen.names() == [first["name"]]
    screen.give(second, PRESENT=1, DELETED_AT=1)
    assert screen.names() == [first["name"]] and screen.listed(without=[FIRST])["records"] == []


def test_three_points_from_the_middle_of_the_picture(screen):
    r = screen.one_point()
    # Rear 50 m south of the record, front 70 m north, a side 10 m to the east: 120 m × 20 m, the middle 10 m north
    got = screen.save(r, points=[[0, -50], [0, 70], [10, 5]])
    # (A metre of the map is 0.1 % longer than MIKAGE's, whose earth is the mean sphere.)
    assert got["ok"] and "長さ 119.9 m・幅 20 m・向き 000°" in got["said"] and got["today"] == 1
    saved = got["record"]
    assert (saved["length"], saved["width"], saved["points"]) == (119.9, 20, 3) and saved["heading"] % 360 == 0
    assert saved["lat"] > r["lat"] and get_distance([r["lon"], r["lat"]], [saved["lon"], saved["lat"]]) == pytest.approx(10, abs=0.1) and saved["lon"] == pytest.approx(r["lon"])
    # Its pixel moves with it, in its own file; what was seen stays, and who recorded it
    row = screen.row(r)
    assert row["IMAGE_FILE"] == r["file"] and row["PIXEL_Y"] < r["py"] and row["PIXEL_X"] == pytest.approx(r["px"], abs=0.1)
    assert (row["KIND"], row["OBSERVER"], row["WIDTH_M"], row["UPDATED_BY"]) == (KIND, "tester", 20, "tester")
    assert r["id"] not in [x["id"] for x in screen.listed()["records"]]
    # Measured again from the picture around its new place: once today
    again = screen.save(saved, points=[[-40, 0], [40, 0], [0, 12]])
    assert (again["record"]["length"], again["record"]["width"], again["record"]["heading"], again["today"]) == (79.9, 24, 90, 1)
    # … or on the picture first cut (the page's prefetched one), which says where that was
    cut = {k: r[k] for k in ("lon", "lat", "file", "px", "py")}
    again = screen.save(again["record"], points=[[0, -50], [0, 70], [10, 5]], at=cut)
    assert [again["record"][k] for k in ("length", "width")] == [119.9, 20] and again["record"]["lat"] == pytest.approx(saved["lat"], abs=2e-7)
    assert "場所が不正" in screen.no("save", {"id": r["id"], "updatedAt": again["record"]["updatedAt"], "points": [[0, -50], [0, 70], [10, 5]], "at": {**cut, "lat": 20}})
    # Taken back: as it was before the first
    was = screen.ok("back", {"id": r["id"], "updatedAt": again["record"]["updatedAt"]})
    assert {k: was["record"][k] for k in ("lon", "lat", "length", "width", "heading", "file", "px", "py", "points")} == \
        {k: r[k] for k in ("lon", "lat", "length", "width", "heading", "file", "px", "py", "points")} and was["today"] == 0
    assert "元の外形が不明" in screen.no("back", {"id": r["id"], "updatedAt": was["record"]["updatedAt"]})


def test_the_side_alone_of_one_with_its_length(screen):
    r = screen.listed()["records"][0]
    h = math.radians(r["heading"])
    side = [9 * math.cos(h) + 30 * math.sin(h), -9 * math.sin(h) + 30 * math.cos(h)]  # 9 m to the right, 30 m ahead
    got = screen.save(r, points=[side])["record"]
    assert got["width"] == 18 and {k: got[k] for k in ("lon", "lat", "length", "heading", "px", "file")} == {k: r[k] for k in ("lon", "lat", "length", "heading", "px", "file")}
    assert "3 点を指定" in screen.no("save", {"id": screen.one_point()["id"], "updatedAt": screen.listed()["records"][0]["updatedAt"], "points": [[1, 1]]})


def test_the_shape_it_had_on_another_image(screen):
    world = screen.world  # noqa: F811
    first = next(r for r in screen.listed()["records"])
    world.ok("around", {"image": {"id": SECOND}})
    world.ok("carry", {"image": {"id": SECOND}, "things": [first["objectId"]], "seen": "present"})
    there = next(r for r in screen.listed()["records"] if r["imageId"] == SECOND)
    assert "before" not in there
    screen.give(there, LENGTH_M=None, HEADING=None)
    screen.save(first, points=[[9 * math.cos(math.radians(first["heading"])), -9 * math.sin(math.radians(first["heading"]))]])
    there = next(r for r in screen.listed()["records"] if r["imageId"] == SECOND)
    assert there["points"] == 1 and (there["before"]["id"], there["before"]["imageId"], there["before"]["width"]) == (first["id"], FIRST, 18)
    got = screen.save(there, before=first["id"])["record"]
    assert (got["length"], got["width"], got["heading"], got["lon"], got["lat"]) == (first["length"], 18, first["heading"], there["lon"], there["lat"])
    assert "前回の外形の記録なし" in screen.no("save", {"id": there["id"], "updatedAt": got["updatedAt"], "before": "nothing"})


def test_changed_since_it_was_listed_it_is_left_as_it_is(screen):
    first, second = screen.listed()["records"]
    screen.give(first, NOTE="別の人", UPDATED_AT=first["updatedAt"] + 60_000)
    got = screen.save(first, points=[[5, 5]])
    assert got["ok"] is False and "変更されたため" in got["why"] and screen.row(first)["WIDTH_M"] is None
    screen.give(second, DELETED_AT=1)
    assert screen.save(second, points=[[5, 5]]) == {"ok": False, "why": "記録は削除済み"}


@pytest.mark.parametrize("points, why", [
    ([[0, 0], [0, 0], [5, 5]], "長さが 0 m"), ([[0, 0], [0, 50], [0, 25]], "幅が 0 m"), ([[0, 0], [0, 6000], [5, 25]], "長さ 5,99"), ([[0, 0], [0, 50]], "3 点を指定"),
    ([[0, 0], ["x", 50], [1, 1]], "場所が不正"), ([[0, 0], [0, 50_000], [1, 1]], "場所が不正"),
])
def test_a_slip_of_the_mouse_is_said(screen, points, why):
    r = screen.listed()["records"][0]
    assert why in screen.no("save", {"id": r["id"], "updatedAt": r["updatedAt"], "points": points}) and screen.row(r)["WIDTH_M"] is None


def test_the_review_and_the_work_stay_as_they_are(screen):
    r = screen.listed()["records"][0]
    had = screen.row(r).get("REVIEW_STATE")
    work = screen.world.work()
    screen.save(r, points=[[5, 5]])
    assert screen.row(r).get("REVIEW_STATE") == had and screen.world.work() == work


def test_put_off_and_called_back(screen):
    first, second = screen.listed()["records"]
    screen.ok("off", {"ids": [first["id"]]})
    got = screen.listed()
    assert [r["id"] for r in got["records"]] == [second["id"]] and (got["total"], got["off"]) == (1, 1)
    screen.ok("off", {"ids": [first["id"]], "on": False})
    assert screen.listed()["off"] == 0
    screen.ok("off", {"ids": [first["id"], second["id"]]})
    assert screen.listed()["records"] == [] and screen.listed()["off"] == 2
    screen.ok("off", {"back": True})
    assert screen.listed()["total"] == 2


def test_only_for_those_who_record(world):  # noqa: F811
    world.env.roles = ["PLANNER"]
    status, value = world.inputs.handle("POST", "/outline/list", {}, {})
    assert status == 400 and "外形の入力は" in value["error"]["message"]


def test_the_picture_may_be_wide_and_beside_the_record(world):  # noqa: F811
    r = Screen(world).listed()["records"][0]
    at = dict(image=r["imageId"], lon=r["lon"], lat=r["lat"], file=r["file"])
    status, wide = world.chip(**at, size=640, tall=320, span=640)
    assert status == 200 and struct.unpack(">II", wide.data[16:24]) == (640, 320)
    status, far = world.chip(**at, size=64, span=200, dx=19_000, dy=0)
    assert status == 400 and "画像の外" in far["error"]["message"]


# ---- without a server -----------------------------------------------------------------------------

def rec(record_id, **more):
    return Observation(**{**dict(id=record_id, image_id="I1", image_name="I1", image_time=None, object_id=f"T-{record_id}", object_name=record_id, kind=KIND, activity="",
                                 present=True, note="", lon=139.7, lat=35.6, created_at=1, updated_at=1), **more})


def test_of_a_store_on_this_computer():
    rows = [rec("a", image_id="I1", image_time=10), rec("b", image_id="I2", image_time=20, length=50.0, heading=10.0),
            rec("c", image_id="I2", image_time=20, length=50.0, heading=10.0, width=9.0), rec("d", image_id="I3", image_time=30, present=False),
            rec("e", image_id="", image_time=30), rec("f", image_id="I3", image_time=30, quantity=4)]
    found, total, off = find_unmeasured(rows, Unmeasured(), 10)
    assert ([o.id for o in found], total, off) == (["b", "a"], 2, 0) and [outline_points(o) for o in rows[:3]] == [1, 2, 3]
    assert find_unmeasured(rows, Unmeasured(records_out=("b",)), 10)[1:] == (1, 1) and [o.id for o in find_unmeasured(rows, Unmeasured(one=False), 1)[0]] == ["b"]
    assert unmeasured_by(rows, Unmeasured(RecordQuery(living=True)), "kind") == {rows[0].kind: 2}
    same = [replace(o, object_id="T") for o in rows[:3]]
    assert {i: o.id for i, o in measured_before(same, same[:2]).items()} == {"a": "c", "b": "c"} and measured_before(same, [same[2]]) == {}


def test_what_is_kept_on_this_pc(tmp_path):
    kept = Kept(str(tmp_path))
    kept.put_off("S", ["a", "b"])
    kept.put_off("T", ["c"])
    kept.keep_conditions("S", {"kinds": ["船舶"]})
    assert kept.measured("S", "a") == 1 and kept.measured("S", "a") == 1 and kept.measured("S", "b") == 2 and kept.measured("S", "a", on=False) == 1
    again = Kept(str(tmp_path))
    assert set(again.off("S")) == {"a", "b"} and again.off("T") == ("c",) and again.conditions("S") == {"kinds": ["船舶"]} and again.conditions("T") is None
    assert again.count("S") == 1 and again.count("T") == 0
    again.put_off("S", [f"r{n}" for n in range(MOST_OFF + 5)])
    assert len(again.off("S")) == MOST_OFF
    again.all_back("S")
    assert again.off("S") == () and again.off("T") == ("c",)
