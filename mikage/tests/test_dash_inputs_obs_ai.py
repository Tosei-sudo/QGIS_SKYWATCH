"""
ダッシュボードの「観測記録の作成」の AI の結果 (core/dash_inputs/obs_ai.py): what the stand-in's 「external AI」 found in its
images beside their records, recorded, recorded as wrong and settled in 「点検して完了」 as 観測記録's dock does. In the second
image the AI found the two ships of the first (0.80 and 0.63), another one (0.97) and a 「plane」 on land (0.31).
"""
from __future__ import annotations

import pytest

pytest.importorskip("osgeo.gdal")

from mikage.core import classification as cl  # noqa: E402
from mikage.core.dash_views import places, raster  # noqa: E402
from mikage.core.obs.api import get_distance  # noqa: E402
from mikage.tests.test_dash_inputs import mock  # noqa: E402,F401 (the fixture)
from mikage.tests.test_dash_inputs_obs_new import FIRST, KIND, SECOND, THIRD, world  # noqa: E402,F401 (the fixture)

LABEL = "モック外部AI"
SURE, OTHER, NEW, PLANE = (f"[AI:{LABEL}#{SECOND}-{n}]" for n in ("0", "1", "2", "fp"))
IMAGE = {"id": SECOND}


def look(world, image=SECOND, cap="", **more):  # noqa: F811
    return world.ok("ai", {"image": {"id": image}, **more}, cap)


def by_tag(got):
    return {r["tag"]: r for r in got["results"]}


def things(world):  # noqa: F811
    """The things of the image before: {name: what `around` says}."""
    return {c["name"]: c for c in world.ok("around", {"image": IMAGE})["carried"]}


def areas(world):  # noqa: F811
    return world.rows(world.config["observationStores"][0]["areas"])


def checked(world, **more):  # noqa: F811
    world.config = {**world.config, "aiContinuation": {"checkScore": 0.6}, **more}


def test_what_the_ai_found_beside_the_records(world):  # noqa: F811
    before, got = things(world), look(world)
    assert (got["on"], got["why"], got["problems"], got["checks"], got["total"], got["below"]) == (True, "", [], False, 4, 0)
    found = by_tag(got)
    assert {t: r["state"] for t, r in found.items()} == {SURE: "matched", OTHER: "matched", NEW: "new", PLANE: "new"}
    # Matched to the ship of the image before (green from 「確認不要の確信度」 up), where and as large as the AI says
    assert found[SURE]["object"] == before["船舶-1"]["objectId"] and (found[SURE]["sure"], found[OTHER]["sure"]) == (True, False)
    assert found[SURE]["distance"] == pytest.approx(22, abs=1) and "長さ 同じ" in found[SURE]["reasons"] and found[SURE]["length"] == 180
    assert not found[SURE]["settled"] and len(found[SURE]["ring"]) == 5 and "確信度 0.80" in found[SURE]["origin"]
    # The surest first of the new ones; its class by the source's `kinds`
    assert [r["tag"] for r in got["results"] if r["state"] == "new"] == [NEW, PLANE] and (found[NEW]["kind"], found[PLANE]["kind"]) == ("船舶", "航空機")
    # 確信度の下限, 確認不要の確信度
    less = look(world, ai={"least": 0.7, "sure": 0.9})
    assert set(by_tag(less)) == {SURE, NEW} and less["below"] == 2 and not by_tag(less)[SURE]["sure"]
    assert less["none"] == [before["船舶-2"]["objectId"]]


def test_a_new_one_is_recorded_as_the_ai_says(world):  # noqa: F811
    got = world.ok("ai_record", {"image": IMAGE, "tags": [NEW]})
    assert got["ok"] and "1 件を記録" in got["said"] and got["records"][0]["name"] == "船舶" and got["wrote"] == [
        world.config["observationStores"][0]["url"], world.config["assignments"]["url"] if isinstance(world.config["assignments"], dict) else world.config["assignments"]]
    (row,) = world.records(SECOND)
    assert (row["SOURCE"], row["AI_LAYER"], row["AI_RESULT_ID"], row["AI_SCORE"], row["AI_MODEL"], row["AI_CONTINUATION"]) == \
        ("外部AI", LABEL, f"{SECOND}-2", 0.97, "mock-detector-1", None)
    assert (row["KIND"], row["ACTIVITY"], row["CONFIDENCE"], row["LENGTH_M"], row["WIDTH_M"], row["OBSERVER"]) == ("船舶", "停泊", "推定", 90, 16, "tester")
    assert row["IMAGE_FILE"] == f"{SECOND}.tif" and row["PIXEL_X"] > 0 and row["PIXEL_Y"] > 0
    assert [(x["IMAGE_ID"], x["STATUS"]) for x in world.work()] == [(SECOND, "作業中")] and ("obs_new", [SECOND]) in world.env.changes
    # Recorded once: not listed any more, nor recorded again
    after = look(world)
    assert NEW not in by_tag(after) and after["recorded"] == 1
    assert "記録済み" in world.no("ai_record", {"image": IMAGE, "tags": [NEW]}) and "最新を取得" in world.no("ai_record", {"image": IMAGE, "tags": ["[AI:x#1]"]})
    assert "選択" in world.no("ai_record", {"image": IMAGE, "tags": []}) and len(world.records(SECOND)) == 1


def test_the_things_matched_go_on_where_the_ai_found_them(world):  # noqa: F811
    before, found = things(world), by_tag(look(world))
    ids = [before["船舶-1"]["objectId"], before["船舶-2"]["objectId"]]
    # 「すべて継続」: the one the page shows as matched where the AI found it, the other where it was
    got = world.ok("carry", {"image": IMAGE, "things": ids, "seen": "present", "found": {ids[0]: SURE}})
    assert "2 の対象物を継続として記録（うち AI の一致 1 件）" in got["said"]
    rows = {r["OBJECT_ID"]: r for r in world.records(SECOND)}
    mine, other = rows[ids[0]], rows[ids[1]]
    assert (mine["SOURCE"], mine["AI_RESULT_ID"], mine["AI_CONTINUATION"], mine["AI_SCORE"]) == ("外部AI", f"{SECOND}-0", "自動継続", 0.8)
    saved = {r["objectId"]: r for r in got["records"]}
    assert (saved[ids[0]]["lon"], saved[ids[0]]["lat"]) == (found[SURE]["lon"], found[SURE]["lat"]) and mine["PIXEL_X"] > 0 and mine["KIND"] == before["船舶-1"]["kind"]
    assert other["SOURCE"] is None and (saved[ids[1]]["lon"], saved[ids[1]]["lat"]) == (before["船舶-2"]["lon"], before["船舶-2"]["lat"])
    # The other result is that record's now
    after = by_tag(look(world))
    assert after[OTHER]["state"] == "here" and after[OTHER]["record"] == other["OBS_ID"] and SURE not in after


def test_a_match_that_no_longer_holds_records_nothing(world):  # noqa: F811
    thing = things(world)["船舶-1"]["objectId"]
    assert "変わった" in world.no("carry", {"image": IMAGE, "things": [thing], "seen": "present", "found": {thing: NEW}})
    assert "変わった" in world.no("carry", {"image": IMAGE, "things": [thing], "seen": "present", "found": {thing: SURE}, "ai": {"picks": {SURE: ""}}})
    # Gone: nothing of the AI's
    world.ok("carry", {"image": IMAGE, "things": [thing], "seen": "gone", "found": {thing: SURE}})
    (row,) = world.records(SECOND)
    assert (row["PRESENT"], row["SOURCE"]) == (0, None)


def test_the_match_let_go_and_another_thing_chosen(world):  # noqa: F811
    before = things(world)
    one, two = before["船舶-1"]["objectId"], before["船舶-2"]["objectId"]
    # 「AI の一致を外す」: a new one, offered as what it may be
    got = look(world, ai={"picks": {SURE: ""}})
    let_go = by_tag(got)[SURE]
    assert let_go["state"] == "new" and [o["object"] for o in let_go["options"]] == [one] and got["none"] == [one] and got["maybe"] == {}
    # 「継続…」: that thing chosen by hand
    world.ok("ai_record", {"image": IMAGE, "tags": [SURE], "ai": {"picks": {SURE: one}}})
    (row,) = world.records(SECOND)
    assert (row["OBJECT_ID"], row["AI_CONTINUATION"]) == (one, "自動継続")
    world.config = {**world.config, "aiContinuation": {"rules": [{"near": 50, "minScore": 0.9}]}}
    maybe = look(world)
    assert maybe["maybe"] == {two: OTHER} and by_tag(maybe)[OTHER]["state"] == "new"
    world.ok("ai_record", {"image": IMAGE, "tags": [OTHER], "ai": {"picks": {OTHER: two}}})
    assert {r["AI_CONTINUATION"] for r in world.records(SECOND) if r["OBJECT_ID"] == two} == {"選択継続"}
    assert "変わった" in world.no("ai_record", {"image": IMAGE, "tags": [NEW], "ai": {"picks": {NEW: two}}})


def test_one_recorded_as_wrong(world):  # noqa: F811
    plane = by_tag(look(world))[PLANE]
    got = world.ok("ai_reject", {"image": IMAGE, "tags": [PLANE]})
    assert got["ok"] and "誤検出 1 件を記録" in got["said"]
    (area,) = [a for a in areas(world) if a["SOURCE"] == "AI誤検出"]
    assert (area["IMAGE_ID"], area["AI_LAYER"], area["AI_RESULT_ID"]) == (SECOND, LABEL, f"{SECOND}-fp")
    kept = next(a for a in world.env.book().areas if a.ai is not None)
    # A little larger than it: 8 m around its 40 m
    assert get_distance(kept.ring[0], kept.ring[1]) == pytest.approx(56, abs=0.5) and kept.ring[0] == kept.ring[-1]
    assert kept.ring[0][0] < plane["lon"] < kept.ring[2][0]
    after = look(world)
    assert PLANE not in by_tag(after) and after["rejected"] == 1
    # Neither again, nor recorded
    assert "誤検出済み" in world.no("ai_reject", {"image": IMAGE, "tags": [PLANE]}) and "誤検出" in world.no("ai_record", {"image": IMAGE, "tags": [PLANE]})


def test_looked_at_in_the_form(world):  # noqa: F811
    new, before = by_tag(look(world))[NEW], things(world)
    form = {**world.form(), "lon": new["lon"], "lat": new["lat"], "found": NEW, "values": {"kind": KIND, "object": "", "length": "95"}}
    got = world.ok("save", form)
    (row,) = world.records(SECOND)
    assert got["ok"] and (row["KIND"], row["LENGTH_M"], row["SOURCE"], row["AI_RESULT_ID"]) == (KIND, 95, "外部AI", f"{SECOND}-2") and row["PIXEL_X"] > 0
    # Pressed again (its answer lost): the same record, still the AI's; by another form it is recorded already
    world.ok("save", {**form, "values": {**form["values"], "note": "直した"}})
    (row,) = world.records(SECOND)
    assert (row["NOTE"], row["AI_RESULT_ID"]) == ("直した", f"{SECOND}-2")
    assert "記録済み" in world.no("save", {**form, "recordId": "11112222-3333-4444-5555-666677778888"})
    # That of a thing carried over: the AI's only where the AI found it
    for name, tag, off in (("船舶-1", SURE, 0), ("船舶-2", OTHER, 0.001)):
        source, at = before[name], by_tag(look(world))[tag]
        body = {**world.form(source=source["id"]), "found": tag, "values": {"kind": KIND, "object": name}}
        for _again in range(2):
            world.ok("save", {**body, "lon": at["lon"] + off, "lat": at["lat"]})
        (row,) = [r for r in world.records(SECOND) if r["OBJECT_ID"] == source["objectId"]]
        assert (row["AI_CONTINUATION"], row["LENGTH_M"]) == (None if off else "自動継続", None), name


def test_a_class_the_classification_does_not_have_is_asked_for(world):  # noqa: F811
    (source,) = world.config["aiResultSources"]
    world.config = {**world.config, "aiResultSources": [{**source, "kinds": {}}]}
    found = by_tag(look(world))
    assert found[NEW]["kind"] == "ship" and found[NEW]["problem"]
    asked = world.ok("ai_record", {"image": IMAGE, "tags": [NEW, PLANE]})
    assert (asked["ok"], asked["ask"]) == (False, "classes") and {(n["name"], n["count"]) for n in asked["names"]} == {("ship", 1), ("plane", 1)}
    assert world.records(SECOND) == [] and world.work() == []
    got = world.ok("ai_record", {"image": IMAGE, "tags": [NEW, PLANE], "ai": {"kinds": {"ship": KIND, "plane": ""}}})
    assert got["ok"] and "1 件は" in got["said"] and [r["KIND"] for r in world.records(SECOND)] == [KIND]
    # A thing carried over has its own class
    thing = things(world)["船舶-1"]
    world.ok("carry", {"image": IMAGE, "things": [thing["objectId"]], "seen": "present", "found": {thing["objectId"]: SURE}, "ai": {"picks": {SURE: thing["objectId"]}}})
    assert {r["KIND"] for r in world.records(SECOND) if r["OBJECT_ID"] == thing["objectId"]} == {thing["kind"]}


def test_the_surest_go_on_in_the_check(world):  # noqa: F811
    checked(world)
    before, found = things(world), by_tag(look(world))
    one, two = before["船舶-1"]["objectId"], before["船舶-2"]["objectId"]
    assert found[SURE]["settled"] and found[OTHER]["settled"] and found[OTHER]["sure"]
    world.ok("ai_record", {"image": IMAGE, "tags": [NEW]})
    asked = world.ok("finish", {"image": IMAGE})
    # Listed first, the least sure first: nothing recorded yet
    assert not asked["ok"] and [(m["object"], m["tag"]) for m in asked["check"]["matches"]] == [(two, OTHER), (one, SURE)] and len(world.records(SECOND)) == 1
    assert "確信度 0.63" in asked["check"]["matches"][0]["text"] and asked["check"]["findings"] == []
    # What the list said no longer holds: the 点検 once more
    again = world.ok("finish", {"image": IMAGE, "sure": True, "keep": {one: SURE, two: SURE}})
    assert not again["ok"] and "再点検が必要" in again["text"] and len(world.records(SECOND)) == 1
    done = world.ok("finish", {"image": IMAGE, "sure": True, "keep": {one: SURE}})
    assert done["ok"] and "AI の一致で 1 の対象物を継続" in done["said"] and "担当を完了" in done["said"]
    rows = {r["OBJECT_ID"]: r for r in world.records(SECOND)}
    assert two not in rows and (rows[one]["AI_CONTINUATION"], rows[one]["ACTIVITY"], rows[one]["NOTE"] or "") == ("点検で自動継続", "停泊", "")
    assert {x["STATUS"] for x in world.work()} == {"完了"}


def test_without_a_score_set_the_check_settles_nothing(world):  # noqa: F811
    look(world)
    world.ok("ai_record", {"image": IMAGE, "tags": [NEW]})
    asked = world.ok("finish", {"image": IMAGE})
    assert asked["check"]["matches"] == [] and len(asked["check"]["findings"]) == 2


def test_the_results_not_read_are_said(world):  # noqa: F811
    checked(world)
    (source,) = world.config["aiResultSources"]
    world.config = {**world.config, "aiResultSources": [source, {**source, "label": "止まった AI", "url": source["url"].replace("/AI/", "/Nothing/")}]}
    got = look(world)
    assert len(got["results"]) == 4 and len(got["problems"]) == 1 and got["problems"][0].startswith("止まった AI")
    # Read once; again when asked
    world.env.client().apply_edits(source["url"], adds=[{"attributes": {"DET_ID": "late", "IMAGE_ID": SECOND, "CLASS": "ship", "SCORE": 0.9, "STATUS": "ok"},
                                                         "geometry": {"x": 139.73, "y": 35.31}}])
    assert look(world)["total"] == 4 and look(world, again=True)["total"] == 5
    world.config = {**world.config, "aiResultSources": [], "detectionOutputs": []}
    assert look(world) == {"on": False}


def test_a_detection_sent_to_a_table_and_the_record_made_of_it_before(world):  # noqa: F811
    """検出結果の転記先: its classes by the classification; recorded from the detection layer before it was sent, known by its run and place."""
    from mikage.core.ai_results import ImportEntry
    from mikage.core.obs.api import AiOrigin

    url, run = world.config["detectionOutputs"][0]["url"], 1797820000000
    world.config = {**world.config, "aiResultSources": []}

    def box(lon, lat):
        return {"rings": [[[lon, lat], [lon, lat + 0.0002], [lon + 0.001, lat + 0.0002], [lon + 0.001, lat], [lon, lat]]]}

    world.env.client().apply_edits(url, adds=[
        {"attributes": {"IMAGE_ID": SECOND, "CLASS": "貨物船", "CONFIDENCE": 0.9, "MODEL": "yolo", "DETECTED_AT": run}, "geometry": box(lon, 35.3)}
        for lon in (139.73, 139.74)])
    kinds = {r["lon"]: r["kind"] for r in look(world)["results"]}
    assert set(kinds.values()) == {KIND} and len(kinds) == 2
    book = world.env.book()
    book.add_many([ImportEntry(139.7305, 35.3001, "", KIND, "", "", "", None, None, ai=AiOrigin("AI検出", "物体検出（yolo）", "7", 0.9, "yolo", run))], image=SECOND)
    got = look(world)
    assert got["recorded"] == 1 and [round(r["lon"], 4) for r in got["results"]] == [139.7405]


def test_what_is_over_the_limit_is_neither_offered_nor_new(world):  # noqa: F811
    world.config = {**world.config, "aiContinuation": {"checkScore": 0.6}, "classification": {"levels": ["公開", "秘密"], "default": "公開"}}
    cl.use(world.env.config().classification)
    try:
        book = world.env.book()
        world.ok("around", {"image": IMAGE})
        thing = next(o for o in book.records if o.object_name == "船舶-1")
        book.update_many([thing.id], level="秘密")
        got = look(world, cap="公開")
        assert (got["over"], set(by_tag(got))) == (1, {OTHER, NEW, PLANE}) and thing.object_name not in str(got)
        assert len(look(world)["results"]) == 4
        world.ok("ai_record", {"image": IMAGE, "tags": [NEW]})
        assert [m["tag"] for m in world.ok("finish", {"image": IMAGE}, "公開")["check"]["matches"]] == [OTHER]
    finally:
        cl.use(None)


def test_a_joined_image_has_the_results_of_all_its_scenes(world, monkeypatch):  # noqa: F811
    from mikage.core import image_joins

    world.config = {**world.config, "imageJoins": world.config["observationStores"][0]["url"]}
    monkeypatch.setattr(image_joins, "load_joins", lambda client, source, ids: [image_joins.ImageJoin(SECOND, (SECOND, THIRD))])
    got = look(world, THIRD)
    assert got["total"] == 8 and {SECOND, THIRD} == {t.split("#")[1].rsplit("-", 1)[0] for t in by_tag(got)}
    # (The scene its picture is cut from.)
    assert by_tag(got)[NEW]["scene"] == SECOND
    world.ok("ai_record", {"image": {"id": THIRD}, "tags": [NEW]})
    (row,) = world.records(SECOND)
    assert (row["AI_RESULT_ID"], row["IMAGE_FILE"]) == (f"{SECOND}-2", f"{SECOND}/{SECOND}.tif")


def run_again(world, image, job, hours):  # noqa: F811
    """The AI's model run again on an image, finding the same once more ({DET_ID before: after})."""
    url = world.config["aiResultSources"][0]["url"]
    found = [f for f in world.env.client().query_all(url, f"IMAGE_ID = '{image}'", None) if not f["attributes"]["DET_ID"].endswith("again")]
    rows = [{"attributes": {**{k: v for k, v in f["attributes"].items() if k != "OBJECTID"}, "DET_ID": f["attributes"]["DET_ID"] + "-again", "JOB_ID": job,
                            "DETECTED_AT": f["attributes"]["DETECTED_AT"] + hours * 3_600_000}, "geometry": f["geometry"]} for f in found]
    assert world.env.client().apply_edits(url, adds=rows).failures() == []


def test_a_model_run_again_takes_the_place_of_its_run_before(world):  # noqa: F811
    world.ok("ai_record", {"image": IMAGE, "tags": [NEW]})
    world.ok("ai_reject", {"image": IMAGE, "tags": [PLANE]})
    run_again(world, SECOND, "JOB-2", 24)
    got = look(world, again=True)
    # Not each ship twice: the run after's alone, its new one the record made from the run before's, its false alarm wrong still.
    again = {t: t.replace("]", "-again]") for t in (SURE, OTHER, NEW, PLANE)}
    assert got["total"] == 4 and {t: r["state"] for t, r in by_tag(got).items()} == {again[SURE]: "matched", again[OTHER]: "matched", again[NEW]: "here"}
    assert got["rejected"] == 1 and len(world.records(SECOND)) == 1
    # Without fields.jobId, both runs as before.
    (entry,) = world.config["aiResultSources"]
    world.config = {**world.config, "aiResultSources": [{**entry, "fields": {k: v for k, v in entry["fields"].items() if k != "jobId"}}]}
    assert look(world, again=True)["total"] == 8


def test_only_for_those_who_record_the_ais_results(world):  # noqa: F811
    world.env.allows = lambda feature: feature != "ai_results.import"
    got = look(world)
    assert "担当" in got["why"] and len(got["results"]) == 4
    assert "担当" in world.no("ai_record", {"image": IMAGE, "tags": [NEW]}) and "担当" in world.no("ai_reject", {"image": IMAGE, "tags": [PLANE]})
    # The things of the image before go on without it
    assert world.ok("carry", {"image": IMAGE, "things": [things(world)["船舶-1"]["objectId"]], "seen": "present"})["ok"]


def test_moved_with_the_image(world, tmp_path):  # noqa: F811
    """位置ずらし: the results are where the moved image shows them, their pixel the file's (as ui/ai_results_feed.py `_moved`)."""
    from osgeo import gdal

    file = str(tmp_path / "catalog" / f"{SECOND}.tif")
    facts, x = raster.facts(file), by_tag(look(world))[NEW]
    ds = gdal.Open(file)
    gt = ds.GetGeoTransform()
    moved = gdal.Translate(str(tmp_path / "moved.vrt"), ds)
    moved.SetGeoTransform([gt[0] + 0.001, *gt[1:3], gt[3] - 0.002, *gt[4:]])
    crs, moved = ds.GetProjection(), None
    shown = places.OnMap(f"{SECOND}.tif", raster.facts(str(tmp_path / "moved.vrt")), own=facts, shift=(0.001, -0.002, crs))
    lon, lat = places.mover([shown])(x["lon"], x["lat"])
    assert (lon, lat) == (pytest.approx(x["lon"] + 0.001), pytest.approx(x["lat"] - 0.002))
    assert places.own_pixel_at([shown], x["lon"], x["lat"]) == pytest.approx(places.pixel_at([shown], lon, lat), abs=0.02) or \
        places.own_pixel_at([shown], x["lon"], x["lat"])[1:] == pytest.approx(places.pixel_at([shown], lon, lat)[1:], abs=0.02)
    assert places.mover([places.OnMap("a.tif", facts)]) is None and FIRST != THIRD
