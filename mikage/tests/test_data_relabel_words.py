"""
活動の付け直し (docs/features/data-management.md 「記録の付け直し」): some records given another 活動 each by itself, gone on with after a break, and taken
back; and the records of a result of SQL as a condition of either 付け直し.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Optional

import pytest

from mikage.core.data_manage import conditions, job, relabel_job, relabel_words
from mikage.core.data_manage.records import Managed
from mikage.core.esri import EsriError
from mikage.core.obs.stores import EsriObservationStore
from mikage.tests.test_data_manage import SUPPORT, World, broken_at, world  # noqa: F401 (world: the fixture)
from mikage.tests.test_data_relabel import AID, SHIP, T0, begin, names, ships  # noqa: F401 (ships: the fixture)

MINE = ("p1", "p2", "p3", "p4", "q1", "n1", "m1", "m2", "x1", "x2")


def listed(world: World, **where) -> list[dict]:  # noqa: F811
    """(Those of this test: the stand-in has samples of its own.)"""
    return [r for r in world.post("records", kind="ACTIVITY_RELABEL", where=where)["found"]["records"] if r["id"] in MINE]


def ask_of(world: World, records: list[str], word: str, where: Optional[dict] = None) -> dict:  # noqa: F811
    return {"kind": "ACTIVITY_RELABEL", "where": where or {"classes": [world.ids["船舶"]], "below": True}, "records": records, "activity": word}


def everything(world: World) -> dict:  # noqa: F811
    """(No 活動 is "" or NULL, which are the same in Oracle.)"""
    said = world.everything()
    return {**said, "records": {i: {**r, "ACTIVITY": r["ACTIVITY"] or None} for i, r in said["records"].items()}}


def words(world: World) -> dict[str, str]:  # noqa: F811
    return {m.id: m.activity for m in world.store.class_marks() if m.id in MINE}


def test_the_records_that_saw_it_are_listed_by_themselves(ships):  # noqa: F811
    w = ships
    rows = listed(w, classes=[w.ids["船舶"]], below=True)
    assert [r["id"] for r in rows] == ["p2", "m1", "p1", "q1", "x1", "x2", "m2", "p3"]  # (The last first; not n1, 消失, nor p4, deleted.)
    p1, m1 = (next(r for r in rows if r["id"] == i) for i in ("p1", "m1"))
    assert {k: p1[k] for k in ("name", "kind", "classId", "member", "length", "activity", "observer")} == {
        "name": "貨物船", "kind": SHIP, "classId": w.ids[SHIP], "member": False, "length": 280.0, "activity": "停泊", "observer": "sato"}
    assert p1["record"]["id"] == "p1" and m1["member"] and (m1["name"], m1["activity"]) == ("第一丸", "")
    assert [r["id"] for r in listed(w, activities=["停泊"], classes=[w.ids[SHIP]])] == ["p1"]


def test_a_record_says_the_place_it_is_in(ships):  # noqa: F811
    w = ships
    called = {a["id"]: a["name"] for a in w.get("conditions")["areas"]}
    # (The stand-in's attribute rule says which polygon each record is in.)
    placed = {r["OBS_ID"]: called[str(r["NAMED_AREA_OBJECTID"])] if r["NAMED_AREA_OBJECTID"] else "" for r in w.rows("records")}
    said = {r["id"]: r["area"] for r in listed(w, classes=[w.ids[SHIP]])}
    assert said == {i: placed[i] for i in ("p1", "p3", "q1", "m1", "x1", "x2")} and said["p1"] and said["q1"] == ""


def test_they_are_given_the_word_and_taken_back(ships):  # noqa: F811
    w, before = ships, everything(ships)
    ask = ask_of(w, ["p1", "p2", "q1", "n1", "gone"], "荷役")
    shown = w.post("relabel_preview", **ask)["preview"]
    assert (shown["before"], shown["after"], shown["total"], shown["things"], shown["same"], shown["gone"]) == (["記入なし", "停泊"], "荷役", 3, 2, 0, 2)
    change = begin(w, **ask)
    assert w.wait() == ""
    assert {i: x for i, x in words(w).items() if x} == {"p1": "荷役", "p2": "荷役", "q1": "荷役"}
    done = w.get("change", id=change)["change"]
    assert (done["kind"], done["state"], done["before"], done["after"], done["rows"], done["left"]) == ("ACTIVITY_RELABEL", "DONE", ["記入なし", "停泊"], "荷役", 3, [])
    assert done["relabel"] == {"things": 2, "moved": 0, "made": False} and done["can"] == {"resume": False, "undo": True}
    row = next(r for r in w.rows("records") if r["OBS_ID"] == "p1")
    assert row["UPDATED_BY"] and row["UPDATED_AT"] != 1  # Who and when, for a QGIS left open.
    again = w.post("relabel_preview", **ask)["preview"]
    assert (again["total"], again["same"]) == (0, 3) and w.refused("relabel", **ask, expect=again["expect"]) == "付け直す記録なし"
    w.post("undo", id=change)
    assert w.wait() == "" and everything(w) == before


@pytest.mark.parametrize("what", ("class", "word"))
def test_a_qgis_left_open_does_not_write_the_old_one_back(ships, what):  # noqa: F811
    """(The former class is there still, so it could not be told from one chosen on purpose: the 修正日時 tells.)"""
    w = ships
    open_ = EsriObservationStore(w.parsed.observation_stores[0], w.client)
    mine = next(o for o in open_.load() if o.id == "p1")
    begin(w, **(ask_of(w, ["p1"], "荷役") if what == "word" else {"kind": "CLASS_RELABEL", "where": {"classes": [w.ids[SHIP]]}, "things": ["big"], "target": w.ids[AID]}))
    assert w.wait() == ""
    with pytest.raises(EsriError, match="ほかの人が先に変更"):
        open_.save([replace(mine, note="前の様子のまま保存")])
    now = next(o for o in open_.load() if o.id == "p1")
    assert (now.kind, now.activity, now.note) == ((SHIP, "荷役", "") if what == "word" else (AID, "停泊", ""))


def test_none_may_be_said_and_a_name_that_parts_the_list_is_refused(ships):  # noqa: F811
    w = ships
    shown = w.post("relabel_preview", **ask_of(w, ["p1", "p2"], ""))["preview"]
    assert (shown["before"], shown["after"], shown["total"], shown["same"], shown["unlisted"]) == (["停泊"], "記入なし", 1, 1, [])
    begin(w, **ask_of(w, ["p1"], ""))
    assert w.wait() == "" and words(w)["p1"] == ""
    assert "区切りの文字" in w.refused("relabel_preview", **ask_of(w, ["p1"], "停泊、荷役"))
    assert w.refused("relabel_preview", **ask_of(w, [], "停泊")) == "付け直す記録を選択"
    assert "長すぎる" in w.refused("relabel_preview", **ask_of(w, ["p1"], "あ" * 2000))


def test_the_classes_without_the_word_and_the_rules_met_no_more_are_told(ships):  # noqa: F811
    w = ships
    w.add("rules", KIND=SHIP, ACTIVITIES="停泊", ACTIVE=1, NOTE="毎日")
    w.add("rules", KIND="船舶", ACTIVITIES="停泊・聞かない活動", ACTIVE=1)
    w.add("rules", KIND=SHIP, ACTIVITIES="*", ACTIVE=1)
    w.add("rules", KIND=AID, ACTIVITIES="停泊", ACTIVE=1)
    shown = w.post("relabel_preview", **ask_of(w, ["p1", "p2"], "聞かない活動"))["preview"]
    assert shown["unlisted"] == [{"kind": SHIP, "rows": 1}, {"kind": "船舶", "rows": 1}]
    assert [r for r in shown["rules"]["list"] if r["note"]] == [{"kind": SHIP, "activities": "停泊", "area": "", "note": "毎日"}]
    assert {r["kind"] for r in shown["rules"]["list"]} == {SHIP}


def test_one_changed_after_the_button_or_after_it_was_given_is_left(ships, monkeypatch):  # noqa: F811
    w = ships
    ask = ask_of(w, ["p1", "p2"], "荷役")
    keep = relabel_job.keep

    def meanwhile(work, items):
        keep(work, items)
        w.store.relabel({"p1": {"activity": "航行"}})

    monkeypatch.setattr(relabel_job, "keep", meanwhile)
    change = begin(w, **ask)
    assert w.wait() == ""
    done = w.get("change", id=change)["change"]
    assert [x["id"] for x in done["left"]] == ["p1"] and (done["rows"], words(w)["p1"], words(w)["p2"]) == (1, "航行", "荷役")
    w.store.relabel({"p2": {"activity": "航行"}})
    w.post("undo", id=change)
    assert w.wait() == ""
    assert [x["id"] for x in w.get("change", id=change)["change"]["left"]] == ["p1", "p2"] and words(w)["p2"] == "航行"


def test_one_put_with_another_word_since_is_taken_back(ships):  # noqa: F811
    w = ships
    change = begin(w, **ask_of(w, ["p2"], "停泊"))
    assert w.wait() == ""
    merge = {"kind": "ACTIVITY_MERGE", "sources": ["停泊"], "target": "荷役", "root": "船舶"}
    w.post("merge", **merge, expect=w.post("preview", **merge)["preview"]["expect"])
    assert w.wait() == "" and words(w)["p2"] == "荷役"
    w.post("undo", id=change)
    assert w.wait() == ""
    assert w.get("change", id=change)["change"]["left"] == [] and words(w)["p2"] == ""


@pytest.mark.parametrize("n", range(1, 8))
def test_broken_off_at_any_step_it_is_gone_on_with_or_taken_back(ships, monkeypatch, n):  # noqa: F811
    w, before = ships, everything(ships)
    monkeypatch.setattr(relabel_job, "CHUNK", 2)
    monkeypatch.setattr(job, "CHUNK", 2)
    with monkeypatch.context() as m:
        steps = broken_at(m, n)
        change = begin(w, **ask_of(w, ["p1", "p2", "q1"], "荷役"))
        why = w.wait()
    if len(steps) < n:
        assert why == "" and n > 4, steps
        return
    if n % 2:
        w.post("resume", id=change)
        if "keep" not in steps[-1:]:
            assert w.wait() == ""
            assert [words(w)[i] for i in ("p1", "p2", "q1")] == ["荷役"] * 3 and w.get("change", id=change)["change"]["rows"] == 3
            return
    else:
        w.post("undo", id=change)
        assert w.wait() == ""
    assert w.get("change", id=change)["change"]["state"] == "UNDONE" and everything(w) == before


# ---- the records of a result of SQL --------------------------------------------------------------------------------------

def test_the_records_of_a_result_are_a_condition(ships, monkeypatch):  # noqa: F811
    w = ships
    monkeypatch.setattr(conditions, "BY_ID", 2)
    these = ["p1", "p3", "p4", "q1", "n1", "none"]
    assert names(w, records=these) == ["big", "named", "small"] and names(w, records=these, observers=["kato"]) == ["big", "small"]
    assert [r["id"] for r in listed(w, records=these)] == ["p1", "q1", "p3"]
    ask = {"kind": "CLASS_RELABEL", "where": {"records": these}, "things": ["big"], "target": w.ids[AID]}
    shown = w.post("relabel_preview", **ask)["preview"]
    assert (shown["total"], shown["rest"]["rows"]) == (4, 1)  # (p2 is not of the result; p4, deleted, is.)
    change = begin(w, **ask)
    assert w.wait() == "" and Managed.of(w.parsed, w.client).changes.change(change)["detail"]["ask"]["where"] == {"records": 6}


def test_only_the_chosen_of_the_result_are_asked_for(ships, monkeypatch):  # noqa: F811
    w = ships
    monkeypatch.setattr(relabel_words, "ONE_BY_ONE", 1)
    shown = w.post("relabel_preview", **ask_of(w, ["p1", "q1"], "荷役", {"records": ["p1", "p3"]}))["preview"]
    assert (shown["total"], shown["gone"]) == (1, 1)
    assert w.post("relabel_preview", **ask_of(w, ["p1", "q1"], "荷役"))["preview"]["total"] == 2
    monkeypatch.setattr(conditions, "MOST", 1)
    assert "超えた" in w.refused("relabel_preview", **ask_of(w, ["p1", "q1"], "荷役"))
