"""データ管理's 「削除データの復元」 through its addresses against the Esri stand-in (test_data_manage.py's World): what was deleted is listed by press, and brought back."""
from __future__ import annotations

import time

import pytest

from mikage.core import edit_stamp
from mikage.core.data_manage import deleted as deleted_module
from mikage.core.esri import EsriError
from mikage.core.obs.ai_origin import AI_REJECTED, AiOrigin
from mikage.core.obs.areas import ObsArea, box_ring
from mikage.core.obs.reviews import DONE, RETURNED, WAITING, WORKING
from mikage.core.obs.stores import EsriAreaStore
from mikage.tests.test_data_manage import CARGO_SHIP, SUPPORT, World, record, world  # noqa: F401 (world: the fixture)

DAY = 86_400_000
SHIP = "船舶 > 貨物船"


def area(i: str, image: str = "IMG-1", unseen: str = "雲", **more) -> ObsArea:
    return ObsArea(**{**dict(id=i, image_id=image, image_name=image, image_time=1_798_000_000_000, ring=box_ring([139.6, 35.2, 139.8, 35.4]), note="", created_at=1, updated_at=1,
                             recorded_by="佐藤", unseen=unseen), **more})


class Bin:
    """The stand-in with things deleted by two people, as QGIS deletes them."""

    def __init__(self, w: World, monkeypatch):
        self.world, self.monkeypatch = w, monkeypatch
        self.store, self.areas = w.store, EsriAreaStore("範囲", w.parsed.observation_stores[0].areas, w.client)
        #: (The stand-in's own samples and test_data_manage's a7 were deleted long before.)
        self.now = int(time.time() * 1000)
        self.since = self.now - 10 * DAY
        ship = w.ids[SHIP]
        self.records = {r.id: r for r in [
            *(record(f"k{n}", CARGO_SHIP, ship, object_id="sazanami", object_name="さざなみ", image_id=f"IMG-{n}", image_name=f"画像{n}", image_time=1_798_000_000_000 + n * DAY,
                     recorded_by="鈴木", created_at=10) for n in range(1, 4)),
            record("one", SUPPORT, w.ids["船舶 > 支援船"], object_id="one", object_name="一号", created_at=10, review_state=WAITING),
            record("u1", CARGO_SHIP, ship, object_id="under", object_name="雲の下", unseen="雲", present=False, created_at=10)]}
        self.store.save(list(self.records.values()))
        self.marks = [area("A-1"), area("A-2", unseen="", ai=AiOrigin(source=AI_REJECTED, layer="船舶の検出", result_id="7"))]
        self.areas.save(self.marks)

    def delete(self, *ids: str, by: str, days: float = 1, areas: bool = False) -> int:
        """`by` pressed 「削除」 so many days ago."""
        at = self.now - int(days * DAY)
        self.monkeypatch.setenv("USERNAME", by)
        self.store.load()
        with self.monkeypatch.context() as m:
            m.setattr(edit_stamp, "now_ms", lambda: at)
            if areas:
                self.areas.remove([a for a in self.marks if a.id in ids], at)
            else:
                self.store.remove([self.records[i] for i in ids], at)
        self.monkeypatch.setenv("USERNAME", "tester")
        return at

    def lines(self, **query) -> list[dict]:
        return self.world.get("deleted", **{"from": str(self.since), **query})["lines"]

    def row(self, i: str) -> dict:
        return next(r for r in self.world.rows("records") if r["OBS_ID"] == i)

    def area_row(self, i: str) -> dict:
        return next(f["attributes"] for f in self.world.client.query_all(self.areas.config.url, f"AREA_ID = '{i}'", geometry=False))


@pytest.fixture
def bin_(world, monkeypatch):  # noqa: F811
    return Bin(world, monkeypatch)


def test_each_press_of_delete_is_a_line_the_last_first(bin_):
    at = bin_.delete("k1", "k2", "k3", by="sato", days=2)
    bin_.delete("one", by="suzuki", days=1)
    bin_.delete("A-2", by="sato", days=3, areas=True)
    lines = bin_.lines()
    assert [(x["type"], x["by"], x["names"], x["things"], x["kinds"], len(x["images"]), len(x["records"]), x["areas"]) for x in lines] == [
        ("record", "suzuki", ["一号"], 1, ["船舶 > 支援船"], 1, 1, []), ("record", "sato", ["さざなみ"], 1, [SHIP], 3, 3, []), ("wrong", "sato", [], 0, [], 1, 0, ["A-2"])]
    assert lines[1]["at"] == at and lines[1]["records"] == ["k3", "k2", "k1"]
    # What is not deleted, and what was deleted before the period, is not there.
    assert [x["names"] for x in bin_.lines(**{"from": str(bin_.now - int(1.5 * DAY))})] == [["一号"]]
    whole = bin_.world.get("deleted")
    assert {"a7", "one", "k1"} <= {i for x in whole["lines"] for i in x["records"]} and whole["total"] == sum(len(x["records"]) + len(x["areas"]) for x in whole["lines"])
    assert (whole["over"], whole["forGood"]) == (False, [])


def test_the_records_under_a_cloud_go_and_come_back_with_their_area(bin_):
    at = bin_.delete("A-1", by="sato", days=1, areas=True)
    bin_.monkeypatch.setattr(bin_, "now", bin_.now + 4000)
    bin_.delete("u1", by="sato", days=1)
    (line,) = bin_.lines()
    assert (line["type"], line["at"], line["areas"], line["records"], line["kinds"]) == ("unseen", at, ["A-1"], ["u1"], ["雲"])
    rows = bin_.world.post("deleted_rows", records=line["records"], areas=line["areas"])["rows"]
    assert [(r["type"], r["name"], r["kind"], r["unseen"], r["why"]) for r in rows] == [("unseen", "不可範囲", "雲", "雲", ""), ("record", "雲の下", SHIP, "雲", "")]
    told = bin_.world.post("restore", records=line["records"], areas=line["areas"])
    assert (sorted(told["restored"]), told["left"], told["problem"]) == (["A-1", "u1"], [], "")
    assert bin_.lines() == [] and bin_.area_row("A-1")["DELETED_AT"] is None and bin_.area_row("A-1")["UNSEEN_REASON"] == "雲"
    # Deleted on their own (another day), they are a line of their own.
    bin_.delete("A-1", by="sato", days=3, areas=True)
    bin_.delete("u1", by="sato", days=1)
    assert [(x["type"], len(x["records"])) for x in bin_.lines()] == [("record", 1), ("unseen", 0)]


def test_a_record_comes_back_as_it_was(bin_):
    before = bin_.row("k1")
    bin_.delete("k1", "k2", by="sato")
    shown = bin_.world.post("deleted_rows", records=["k1", "k2"])["rows"]
    assert [(r["id"], r["imageName"], r["recorder"], r["created"], r["why"]) for r in shown] == [("k2", "画像2", "鈴木", 10, ""), ("k1", "画像1", "鈴木", 10, "")]
    assert bin_.world.post("restore", records=["k1"])["restored"] == ["k1"]
    after = bin_.row("k1")
    changed = {k for k in before if before[k] != after[k]}
    assert changed <= {"UPDATED_AT", "UPDATED_BY", "UPDATED_DATE", "UPDATED_USER"} and after["DELETED_AT"] is None and after["UPDATED_AT"] > bin_.now - DAY
    assert (after["UPDATED_USER"], after["UPDATED_BY"]) == ("tester", "tester")
    assert bin_.row("k2")["DELETED_AT"] is not None and bin_.world.env.changes[-1] == ("data_manage", [])
    # Someone brought it back first: nothing is written.
    told = bin_.world.post("restore", records=["k1", "k2"])
    assert told["restored"] == ["k2"] and [(x["id"], x["why"][:4]) for x in told["left"]] == [("k1", "復元済み")]


def test_one_recorded_again_on_the_image_stays_deleted(bin_):
    bin_.delete("k1", "k2", by="sato", days=2)
    bin_.store.save([record("k1-again", CARGO_SHIP, bin_.world.ids[SHIP], object_id="sazanami", object_name="さざなみ", image_id="IMG-1", created_at=bin_.now - DAY)])
    rows = {r["id"]: r["why"] for r in bin_.world.post("deleted_rows", records=["k1", "k2"])["rows"]}
    assert "記録し直して" in rows["k1"] and rows["k2"] == ""
    told = bin_.world.post("restore", records=["k1", "k2"])
    assert told["restored"] == ["k2"] and [(x["id"], x["name"]) for x in told["left"]] == [("k1", "さざなみ")]
    assert bin_.row("k1")["DELETED_AT"] is not None


@pytest.mark.parametrize("was, then", [(WAITING, WORKING), (RETURNED, WORKING), (DONE, DONE), (WORKING, WORKING)])
def test_one_waiting_to_be_reviewed_is_worked_on_again(bin_, was, then):
    bin_.store.set_review_states({"one": was})
    bin_.records["one"].review_state = was
    bin_.delete("one", by="sato")
    bin_.world.post("restore", records=["one"])
    assert bin_.row("one")["REVIEW_STATE"] == then


def test_who_deleted_is_not_who_merged_since(bin_):
    bin_.delete("k1", by="sato", days=2)
    change = bin_.world.merge(sources=[bin_.world.ids[SHIP]], target=bin_.world.ids["船舶 > 支援船"])
    assert bin_.world.wait() == "" and change
    (line,) = bin_.lines()
    assert (line["by"], line["kinds"]) == ("", ["船舶 > 支援船"])
    # It comes back of the class it is now.
    bin_.world.post("restore", records=["k1"])
    assert (bin_.row("k1")["KIND"], bin_.row("k1")["DELETED_AT"]) == ("船舶 > 支援船", None)


def test_broken_off_half_way_what_came_back_is_told(bin_, monkeypatch):
    bin_.delete("k1", "k2", "k3", by="sato")
    monkeypatch.setattr(deleted_module, "CHUNK", 2)
    asked, back = [], deleted_module.Table.bring_back

    def broken(self, rows, who, now):
        asked.append(len(rows))
        if len(asked) == 2:
            raise EsriError("通信が切れた")
        return back(self, rows, who, now)

    monkeypatch.setattr(deleted_module.Table, "bring_back", broken)
    told = bin_.world.post("restore", records=["k1", "k2", "k3"])
    assert len(told["restored"]) == 2 and "通信が切れた" in told["problem"]
    assert sum(bin_.row(i)["DELETED_AT"] is None for i in ("k1", "k2", "k3")) == 2


def test_too_many_and_nothing_asked_and_a_table_that_keeps_none(bin_, monkeypatch):
    assert bin_.world.refused("restore", records=[]) == "復元するものを選択" == bin_.world.refused("deleted_rows")
    monkeypatch.setattr(deleted_module, "AT_ONCE", 1)
    assert "1 件まで" in bin_.world.refused("restore", records=["k1", "k2"])
    bin_.delete("k1", "k2", by="sato")
    monkeypatch.setattr(deleted_module, "MOST", 1)
    found = bin_.world.get("deleted", **{"from": str(bin_.since)})
    assert (found["total"], found["over"], found["most"], found["lines"]) == (2, True, 1, [])
    bin_.world.config["observationStores"][0]["softDelete"] = False
    found = bin_.world.get("deleted", **{"from": str(bin_.since)})
    assert (found["total"], found["forGood"]) == (0, ["モック観測記録"])
