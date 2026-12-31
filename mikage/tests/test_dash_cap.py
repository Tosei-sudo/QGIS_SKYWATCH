"""
ダッシュボードの「表示の上限」 (tsudo 2026-12-25 「設定しだいでは、機密区分を設定しておいて、それを超えるデータは出さない」「1 件ごとに
除く」): what the page's windows (core/dash_inputs・core/dash_views・core/feed.py) leave out of a request that says one (`cap`),
one item at a time, against the Esri stand-in; and the parts that cannot, refused.
"""
from __future__ import annotations

import pytest

from mikage.core import classification as cl
from mikage.core.analysis_server import _ask_directly
from mikage.core.dash_inputs import PARTS, Inputs
from mikage.core.dash_inputs.common import NOT_CAPPED
from mikage.core.dash_inputs.plain import PlainInputEnv
from mikage.core.dash_views import PARTS as VIEWS, Views
from mikage.core.dash_views.common import OVER, FoundImage
from mikage.core.dash_views.plain import PlainViewEnv
from mikage.core.feed import record_counts
from mikage.tests.test_dash_inputs import first_image, mock  # noqa: F401 (the fixture)

OPEN, SECRET, TOP = "公開", "秘密", "極秘"
SETTINGS = {"levels": [OPEN, SECRET, TOP], "categories": ["営業", "技術"], "default": OPEN, "tables": {"TBL_IMAGE_REVIEW": OPEN}}


@pytest.fixture
def world(mock):  # noqa: F811
    """The stand-in's settings file with 機密区分; the newest image of its catalog 極秘 (対比表)."""
    _base, config = mock
    image = first_image(PlainInputEnv(lambda: {"config": config}, _ask_directly))
    catalog = config["imageCatalogs"][0]
    config = {**config, "classification": SETTINGS, "imageCatalogs": [
        {**catalog, "securityLevel": {"rules": [{"field": catalog["fields"]["id"], "match": match, "level": level} for match, level in (("*", OPEN), (image, TOP))]}}]}
    env = PlainInputEnv(lambda: {"config": config}, _ask_directly)
    cl.use(env.config().classification)
    yield config, env, image
    cl.use(None)


def ask(window, path, body=None, cap=""):
    return window.handle("GET" if body is None else "POST", path, {"cap": [cap]} if cap else {}, body)


def raise_rows(env, url, key, ids, level, kinds=""):
    """The rows of `ids` given their own 機密区分."""
    client = env.client()
    rows = [r["attributes"] for r in client.query_all(url, "1=1", None, geometry=False)]
    client.apply_edits(url, updates=[{"attributes": {"OBJECTID": r["OBJECTID"], "SECURITY_LEVEL": level, "SECURITY_CATEGORY": kinds}} for r in rows if r[key] in ids])


def test_the_parts_say_whether_they_can_leave_items_out_and_the_others_are_refused(world):
    config, env, _image = world
    inputs, views = Inputs(env), Views(PlainViewEnv(lambda: {"config": config}, _ask_directly))
    parts = ask(inputs, "/state", cap=SECRET)[1]["parts"]
    assert {name for name in PARTS if not parts[name]["capped"]} == {"check", "handover", "plan_files"}
    parts = ask(views, "/state", cap=SECRET)[1]["parts"]
    assert {name for name in VIEWS if parts[name]["ok"] and not parts[name]["capped"]} == {"logs"}
    status, refused = ask(inputs, "/handover/last", {}, SECRET)
    assert status == 400 and refused["error"]["message"] == NOT_CAPPED
    assert ask(inputs, "/handover/last", {})[0] == 200


def test_an_image_over_it_is_refused(world):
    config, env, image = world
    inputs = Inputs(env)
    status, refused = ask(inputs, "/review/form", {"image": {"id": image}}, SECRET)
    assert status == 400 and refused["error"]["message"] == "表示の上限を超える画像"
    # Up to it, and without one: as before
    assert ask(inputs, "/review/form", {"image": {"id": image}}, TOP)[0] == 200 and ask(inputs, "/review/form", {"image": {"id": image}})[0] == 200
    # A level the settings do not list: nothing is within it
    other = next(str(r["attributes"][config["imageCatalogs"][0]["fields"]["id"]]) for r in env.client().query_all(
        config["imageCatalogs"][0]["url"], "1=1", None, geometry=False) if str(r["attributes"][config["imageCatalogs"][0]["fields"]["id"]]) != image)
    assert ask(inputs, "/review/form", {"image": {"id": other}}, SECRET)[0] == 200 and ask(inputs, "/review/form", {"image": {"id": other}}, "最高")[0] == 400


def test_records_over_it_are_not_found(world):
    config, env, _image = world
    store = config["observationStores"][0]["url"]
    ids = [r["attributes"]["OBS_ID"] for r in env.client().query_all(store, "1=1", None, geometry=False, limit=3, cut=True)]
    assert len(ids) == 2
    raise_rows(env, store, "OBS_ID", ids[:1], TOP)
    inputs = Inputs(env)
    seen = lambda cap: [r["id"] for r in ask(inputs, "/obs_edit/records", {"ids": ids}, cap)[1]["records"]]  # noqa: E731
    assert seen("") == ids and seen(TOP) == ids and seen(SECRET) == ids[1:]
    # The kinds of information allowed: a record of another is out, one of none is in
    raise_rows(env, store, "OBS_ID", ids[1:], SECRET, "技術")
    assert seen(f"{TOP}//営業") == ids[:1] and seen(f"{TOP}//営業,技術") == ids and seen(f"{SECRET}//") == [] and seen(OPEN) == []
    # Not written over either
    status, refused = ask(inputs, "/obs_edit/save", {"ids": ids[:1], "set": {"note": "x"}}, SECRET)
    assert status == 400 and "観測記録にない" in refused["error"]["message"]


def test_the_cards_count_the_records_within_it(world):
    config, env, _image = world
    source = env.config().observation_stores[0]
    rows = [r["attributes"] for r in env.client().query_all(source.url, "DELETED_AT IS NULL", None, geometry=False)]
    image = next(r["IMAGE_ID"] for r in rows if r["IMAGE_ID"])
    mine = [r["OBS_ID"] for r in rows if r["IMAGE_ID"] == image]
    raise_rows(env, source.url, "OBS_ID", mine[:1], TOP)
    count = lambda cap: record_counts(env.client(), source, [image], cl.cap_of(cap)).get(image, 0)  # noqa: E731
    assert count("") == count(TOP) == len(mine) and count(SECRET) == len(mine) - 1


def test_reference_infos_and_what_an_event_holds(world):
    config, env, _image = world
    inputs = Inputs(env)
    saved = [ask(inputs, "/reference/save", {"info": {"title": t, "time": inputs.now(), "level": level}, "links": [{"type": "thing", "id": "OBJ-1"}]})[1]["info"]["id"]
             for t, level in (("ひとつめ", ""), ("ふたつめ", TOP))]
    listed = lambda cap: {x["id"] for x in ask(inputs, "/reference/recent", {}, cap)[1]["infos"]} & set(saved)  # noqa: E731
    assert listed("") == set(saved) and listed(SECRET) == {saved[0]}
    of = ask(inputs, "/reference/of", {"items": [{"type": "thing", "id": "OBJ-1"}]}, SECRET)[1]
    assert [x["id"] for x in of["infos"]] == [x["info"] for x in of["links"]] == [saved[0]]
    # What would not be seen once saved is not offered
    offered = lambda cap: [ask(inputs, "/state", cap=cap)[1]["parts"]["reference"][k] for k in ("levels", "categories")]  # noqa: E731
    assert offered("") == [[OPEN, SECRET, TOP], ["営業", "技術"]] and offered(f"{SECRET}//営業") == [[OPEN, SECRET], ["営業"]]
    assert ask(inputs, "/reference/link", {"ids": saved[1:], "items": [{"type": "thing", "id": "OBJ-2"}]}, SECRET)[0] == 400


class Looks(PlainViewEnv):
    """QGIS showing two images, one 極秘, and records of both; the catalogs' images by their ids."""
    def qgis(self, name, value):
        image = {"id": "IMG-2", "name": "画像 2", "time": 1, "satellite": "", "level": TOP}
        return {"image_layers": [{"layer": f"L{n}", "name": f"画像 {n}", "image": f"IMG-{n}", "level": level, "time": n, "path": f"/x/{n}.tif"}
                                 for n, level in ((1, OPEN), (2, TOP))],
                "follow": {"image": image, "records": [{"id": "R1", "image": "IMG-1", "level": ""}, {"id": "R2", "image": "IMG-2", "level": TOP}],
                           "extent": None}}[name]

    def image(self, image_id):
        return FoundImage(image_id, [], None, "カタログ", {"IMG-1": OPEN, "IMG-2": TOP}[image_id])


def test_the_views_show_no_image_nor_record_over_it(world):
    config, _env, _image = world
    views = Views(Looks(lambda: {"config": config}, _ask_directly))
    names = lambda cap: [x["image"] for x in ask(views, "/image_view/layers", cap=cap)[1]["layers"]]  # noqa: E731
    assert names("") == ["IMG-1", "IMG-2"] and names(SECRET) == ["IMG-1"]
    assert ask(views, "/image_view/open", {"image": "IMG-2"}, SECRET)[1]["error"]["message"] == OVER
    seen = lambda cap: ask(views, "/follow/now", cap=cap)[1]  # noqa: E731
    assert seen("")["image"]["id"] == "IMG-2" and [r["id"] for r in seen("")["records"]] == ["R1", "R2"]
    assert seen(SECRET)["image"] is None and [r["id"] for r in seen(SECRET)["records"]] == ["R1"]
    for cap, why in ((SECRET, OVER), ("", "")):
        status, chip = views.handle("GET", "/obs_flow/chip", {"image": ["IMG-2"], "lon": ["139"], "lat": ["35"], **({"cap": [cap]} if cap else {})}, None)
        assert status == 400 and (chip["error"]["message"] == OVER) is (why == OVER)


def test_a_satellite_over_it_is_not_worked_with(world):
    from mikage.core.dash_inputs.sats import satellites

    config, env, _image = world
    source = config["satelliteCatalogs"][0]
    names = [s.name for s in satellites(Inputs(env).ask())]
    url = source["url"]
    name = (source.get("fields") or {}).get("name", "SAT_NAME")
    raise_rows(env, url, name, names[:1], TOP)
    if "securityLevel" not in (source.get("fields") or {}):
        config["satelliteCatalogs"][0] = {**source, "fields": {**(source.get("fields") or {}), "securityLevel": "SECURITY_LEVEL"}}
    fresh = PlainInputEnv(lambda: {"config": {**config}}, _ask_directly)
    assert [s.name for s in satellites(Inputs(fresh).ask())] == names
    assert [s.name for s in satellites(Inputs(fresh).ask({"cap": SECRET}))] == names[1:]


def test_the_last_image_of_an_area_is_one_within_it(world):
    config, env, image = world
    inputs = Inputs(env)
    catalog = env.config().image_catalogs[0]
    shape = env.client().query_all(catalog.url, f"{catalog.fields['id']}='{image}'", None)[0]["geometry"]["rings"]
    whole, within = (ask(inputs, "/org_areas/images", {"rings": shape}, cap)[1] for cap in ("", SECRET))
    assert whole["last"] is not None and within["last"] is None or within["last"]["id"] != image
    assert within["recent"] <= whole["recent"]
