"""
The Esri stand-in (練習モード's server, mikage/core/training/server.py; its
command line scripts/mock_esri/mock_esri.py), driven over HTTP by the
plugin's own Esri code (EsriClient, catalog search, stores) with the settings
file it writes.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
import urllib.request
from dataclasses import replace
from http.server import ThreadingHTTPServer
from urllib.error import URLError

import pytest

from mikage.core.catalog.query import CatalogSearch
from mikage.core.catalog.search import read_catalog_layer, search_catalog, sensors_of
from mikage.core.config import read_config_file
from mikage.core.esri import EsriClient, EsriError, form_body
from mikage.core.obs.model import Observation
from mikage.core.obs.stores import EsriAreaStore, EsriObservationStore, EsriTaxonomyStore
from mikage.core.plan.satellites import satellite_of

from mikage.core.training import sample
from mikage.core.training import server as mock_esri  # (scripts/mock_esri/mock_esri.py is its command line)


def transport(url: str, form: dict[str, str]) -> bytes:
    request = urllib.request.Request(url, data=form_body(form), headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(request, timeout=10) as answer:
            return answer.read()
    except URLError as error:
        raise EsriError(str(error)) from None


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    """The folder of the sample images (made once: drawing them takes a few seconds)."""
    return str(tmp_path_factory.mktemp("mock_files"))


@pytest.fixture
def server(tmp_path, files):
    """The mock with its sample data, on a free port; (base URL, store, files folder, settings file)."""
    store = mock_esri.Store(str(tmp_path / "mock.sqlite"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), mock_esri.make_handler(mock_esri.Service(store, log=lambda *_: None), files, quiet=True))
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    mock_esri.load_services(store, sample.services(files, base))
    sample.write_images(files)
    config = str(tmp_path / "config.mock.jsonc")
    sample.write_config(config, base, files)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield base, store, files, config
    httpd.shutdown()
    httpd.server_close()


def test_the_settings_file_it_writes_reads_without_problems(server):
    _, _, _, path = server
    config, problems = read_config_file(path)
    assert problems == []
    assert [len(x) for x in (config.image_catalogs, config.satellite_catalogs, config.observation_stores,
                             config.ai_result_sources, config.detection_outputs)] == [1, 1, 1, 1, 1]


def test_catalog_search_newest_first_over_an_area_and_by_sensor(server):
    _, _, files, path = server
    config, _ = read_config_file(path)
    catalog = config.image_catalogs[0]
    client = EsriClient(transport)
    layer = read_catalog_layer(client, catalog, None)
    assert sorted(sensors_of(client, catalog, None)) == ["OPT-X1", "OPT-X2", "SAR-Y1", "SAR-Y2"]
    result = search_catalog(client, catalog, layer, CatalogSearch(), [139.70, 35.25, 139.80, 35.35], None)
    assert result.total == 6 and len(result.records) == 6
    times = [r.attributes["ACQ_TIME"] for r in result.records]
    assert times == sorted(times, reverse=True)
    assert all(os.path.exists(r.attributes["FILE_PATH"]) for r in result.records)
    # Far away: nothing. By sensor: only its images.
    assert search_catalog(client, catalog, layer, CatalogSearch(), [130, 30, 131, 31], None).total == 0
    only = search_catalog(client, catalog, layer, CatalogSearch(sensor="OPT-X1"), None, None)
    assert {r.attributes["SENSOR_NAME"] for r in only.records} == {"OPT-X1"}


def test_the_free_word_is_looked_for_in_the_keyword_fields(server):
    """「フリーワード」 against the mock's SQLite: LIKE with its escape, capitals, the full-width letters of the catalog."""
    _, _, _, path = server
    config, _ = read_config_file(path)
    catalog = config.image_catalogs[0]
    assert catalog.keyword_fields == ["NOTE", "IMG_ID"]
    client = EsriClient(transport)
    layer = read_catalog_layer(client, catalog, None)

    def ids(keyword):
        return {r.id for r in search_catalog(client, catalog, layer, CatalogSearch(keyword=keyword), None, None).records}

    every = ids("")
    urgent = ids("臨時")
    assert len(every) == 6 and len(urgent) == 3
    assert ids("ev01") == urgent  # ＥＶ０１ in the catalog
    assert ids("横須賀港 臨時") == urgent and ids("定期 臨時") == set()
    assert ids("optx1") == {i for i in every if i.startswith("OPTX1_")} != set()
    # Wildcards are characters: no image has a % in it; every image ID has an _.
    assert ids("%") == set() and ids("_") == every
    assert ids("x' OR '1'='1") == set()


def test_place_names_are_searched_by_name_reading_and_alias(server):
    """The mock's 地名 layer, as its settings file has it (field: NAME, NAME_KANA, ALIAS)."""
    from mikage.core.geocode import PlaceSearch

    _, _, _, path = server
    config, _ = read_config_file(path)
    client = EsriClient(transport)
    search = PlaceSearch([g for g in config.geocoders if g.type == "features"], lambda url: b"", lambda url, params, token: client.ask(url, params, token))
    assert search.geocoders[0].fields == ("NAME", "NAME_KANA", "ALIAS")
    places, errors = search.search("ヨコスカ")  # the reading, typed in katakana
    assert errors == [] and [(p.name, p.detail) for p in places] == [("横須賀港", "読み: よこすかこう")]
    places, _ = search.search("東京")  # the name of one, an alias of another: both, the name's match first
    assert [(p.name, p.detail) for p in places] == [("東京港", None), ("羽田空港", "別名: 東京国際空港,HND")]


def test_satellites_have_tles_the_plugin_reads(server):
    _, _, _, path = server
    config, _ = read_config_file(path)
    catalog = config.satellite_catalogs[0]
    rows = EsriClient(transport).query_all(catalog.url, catalog.where, geometry=False)
    sats = [satellite_of(f["attributes"], catalog) for f in rows]
    assert [s.name for s in sats] == ["OPT-X1", "OPT-X2", "SAR-Y1", "SAR-Y2"]
    assert all(s.tle1.startswith("1 ") and s.tle2.startswith("2 ") for s in sats)


@pytest.mark.parametrize("zone", ["UTC", "Asia/Tokyo"])
def test_the_sample_satellites_pass_at_the_same_hours_whenever_the_data_is_made(tmp_path, monkeypatch, zone):
    # (Elements of the moment the data was made moved the passes with the hour: made before about 11:30 JST,
    # the plan course's tomorrow had no shot and it stopped at 3-2, 2026-11-23.)
    from datetime import date, datetime, timedelta, timezone

    from mikage.core.plan.orbit import Orbit, eci_to_geodetic
    from mikage.core.request.model import day_bounds

    if not hasattr(time, "tzset"):
        pytest.skip("time zones are set with tzset")
    monkeypatch.setenv("TZ", zone)
    time.tzset()
    try:
        def places(made: str) -> list:
            """Each sample satellite's longitude and latitude 10 h after the start of the plan's tomorrow (JST)."""
            now = int(datetime.fromisoformat(made).replace(tzinfo=timezone.utc).timestamp() * 1000)
            tomorrow = datetime.fromtimestamp(now / 1000).date() + timedelta(days=1)
            at = day_bounds(date(tomorrow.year, tomorrow.month, tomorrow.day))[0] + 10 * sample.HOUR
            sats = next(s for s in sample.services(str(tmp_path / made[:13]), "http://x", now=now)["services"] if s["name"] == "Satellites")
            out = []
            for f in sats["layers"][0]["features"]:
                state = Orbit(f["attributes"]["TLE_LINE1"], f["attributes"]["TLE_LINE2"]).state(at)
                lon, lat, _ = eci_to_geodetic(state.eci, state.gmst)
                out.append((round(math.degrees(lon), 1), round(math.degrees(lat), 1)))
            return out

        first = places("2026-11-23T01:07:00")
        for made in ("2026-11-23T04:00:00", "2026-11-23T20:00:00", "2027-03-01T13:00:00", "2027-06-21T23:30:00"):
            assert places(made) == first, made
    finally:
        monkeypatch.undo()
        time.tzset()


def test_observations_areas_and_taxonomy_are_stored_and_read_back(server):
    _, _, _, path = server
    config, _ = read_config_file(path)
    c = config.observation_stores[0]
    client = EsriClient(transport)
    store = EsriObservationStore(c, client)
    seeded = store.load()
    assert len(seeded) == 2 and {o.kind for o in seeded} == {"船舶 > 貨物船", "船舶 > 支援船"}
    now = int(time.time() * 1000)
    new = Observation(id="mock-1", image_id="X", image_name="x.tif", image_time=now, object_id="o-1", object_name="船舶-9",
                      kind="船舶", activity="入港", present=True, note="テスト", lon=139.75, lat=35.3, created_at=now, updated_at=now, length=120.0)
    store.save([new])
    other = EsriObservationStore(c, EsriClient(transport))
    read = next(o for o in other.load() if o.id == "mock-1")
    assert (read.kind, read.activity, read.length, round(read.lon, 6), read.image_time) == ("船舶", "入港", 120.0, 139.75, now)
    [marked] = other.remove([read], now + 1)
    assert marked.deleted_at == now + 1
    taxa = EsriTaxonomyStore(c.taxonomy_table, client, "分類").load()
    ships = next(t for t in taxa if t.path == ["船舶"])
    assert ships.activities == ["入港", "出港", "停泊", "航行", "荷役"] and ships.levels == ["大分類", "種別", "級"]
    # The known individuals' other names and specifications (TBL_TAXONOMY_MEMBER).
    sankaku = next(t for t in taxa if t.path[-1] == "〇〇級").member("△△")
    assert sankaku.aliases() == ["AA-101", "Sankaku"] and sankaku.specs["番号"] == "101" and sankaku.id
    assert EsriAreaStore("不可範囲", c.areas, client).load() == []


def test_a_records_parts_go_to_their_own_layer_and_back(server):
    from mikage.core.obs.parts import PartValue

    _, store_db, _, path = server
    config, _ = read_config_file(path)
    c = config.observation_stores[0]
    assert c.parts is not None
    store = EsriObservationStore(c, EsriClient(transport))
    store.load()
    assert store.keeps_parts()
    now = int(time.time() * 1000)
    boom = PartValue("boom", "ブーム", "起立", 45.0, 60.0)
    new = Observation(id="mock-p", image_id="X", image_name="x.tif", image_time=now, object_id="o-p", object_name="クレーン船",
                      kind="船舶", activity="停泊", present=True, note="", lon=139.75, lat=35.3, created_at=now, updated_at=now,
                      parts=(boom, PartValue("ramp", "ランプ", "上げ")))
    store.save([new])
    assert store.parts_problem == ""
    read = next(o for o in EsriObservationStore(c, EsriClient(transport)).load() if o.id == "mock-p")
    assert [(p.name, p.state, p.angle, p.value) for p in read.parts] == [("ブーム", "起立", 45.0, 60.0), ("ランプ", "上げ", None, None)]
    # The boom lowered and the ramp not said: one row changed, one gone.
    again = EsriObservationStore(c, EsriClient(transport))
    mine = next(o for o in again.load() if o.id == "mock-p")
    again.save([replace(mine, parts=(PartValue("boom", "ブーム", "伏せ", 270.0),), updated_at=now + 1)])
    read = next(o for o in EsriObservationStore(c, EsriClient(transport)).load() if o.id == "mock-p")
    assert [(p.state, p.angle, p.value) for p in read.parts] == [("伏せ", 270.0, None)]


def test_the_attribute_rule_gives_each_record_its_named_area(server):
    """As the enterprise geodatabase's attribute rule (docs/arcgis-setup.md): NAMED_AREA_OBJECTID = the smallest named area's OBJECTID."""
    _, store, _, path = server
    config, _ = read_config_file(path)
    c, places = config.observation_stores[0], config.alert_reports.named_areas
    client = EsriClient(transport)
    oid = {a["attributes"]["NAME"]: (a["attributes"]["OBJECTID"], a["attributes"]["NAMED_AREA_ID"])
           for a in client.query_all(places.url, "1=1", None, geometry=False)}
    assert oid["横須賀本港"][1] == "NA-000102"

    def area_of(record_id):
        [f] = client.query_all(c.url, f"OBS_ID = '{record_id}'", None, geometry=False)
        return f["attributes"]["NAMED_AREA_OBJECTID"]

    # The sample's records (added before the named areas' service): calculated once all are there.
    assert all(f["attributes"]["NAMED_AREA_OBJECTID"] is not None for f in client.query_all(c.url, "1=1", None, geometry=False))
    records = EsriObservationStore(c, client)
    now = int(time.time() * 1000)
    new = Observation(id="rule-1", image_id="X", image_name="x.tif", image_time=now, object_id="o-1", object_name="船舶-9",
                      kind="船舶", activity="入港", present=True, note="", lon=139.75, lat=35.30, created_at=now, updated_at=now)
    records.save([new])
    assert area_of("rule-1") == oid["横須賀本港"][0]
    # Moved: again on the update (the plugin sends no value of its own).
    records.save([replace(new, lon=139.71, lat=35.27, updated_at=now + 1)])
    assert area_of("rule-1") == oid["横須賀港"][0]
    records.save([replace(new, lon=150.0, lat=30.0, updated_at=now + 2)])
    assert area_of("rule-1") is None
    # A named area put out of use is not taken.
    layer = store.layer("Alerts", 3)
    store.db.execute(f"UPDATE {layer.table} SET ACTIVE = 0 WHERE NAME = '横須賀本港'")
    records.save([replace(new, updated_at=now + 3)])
    assert area_of("rule-1") == oid["横須賀港"][0]


def test_errors_look_like_arcgis_errors(server):
    base, _, _, _ = server
    client = EsriClient(transport)
    url = f"{base}/arcgis/rest/services/Catalog/FeatureServer/0"
    with pytest.raises(EsriError, match="サーバーが要求を受け付けない［E104］") as said:
        client.ask(f"{url}/query", {"where": "NOPE = 1"})
    assert "where に存在しない属性" in said.value.detail
    # A text too long for its field fails that feature only.
    result = client.apply_edits(f"{base}/arcgis/rest/services/AI/FeatureServer/0", adds=[{"attributes": {"DET_ID": "x" * 200}}])
    assert result.failures() == ["DET_ID が長すぎる（200 文字、上限 128）"]


def test_paging_ids_and_web_mercator(server):
    base, store, _, _ = server
    layer = store.define("Many", {"id": 0, "geometryType": "point", "maxRecordCount": 7, "fields": {"N": "integer"}})
    for i in range(20):
        store.add(layer, {"attributes": {"N": i}, "geometry": {"x": 139 + i / 100, "y": 35}})
    client = EsriClient(transport)
    url = f"{base}/arcgis/rest/services/Many/FeatureServer/0"
    assert [f["attributes"]["N"] for f in client.query_all(url, "N >= 3")] == list(range(3, 20))
    assert client.ask(f"{url}/query", {"where": "N < 5", "returnIdsOnly": "true"})["objectIds"] == [1, 2, 3, 4, 5]
    merc = client.ask(f"{url}/query", {"where": "N = 0", "outSR": "102100", "outFields": "N"})["features"][0]["geometry"]
    assert round(merc["x"]) == 15473409
    box = json.dumps({"xmin": 15473000, "ymin": 4160000, "xmax": 15474000, "ymax": 4180000, "spatialReference": {"wkid": 102100}})
    assert client.ask(f"{url}/query", {"geometry": box, "returnCountOnly": "true"})["count"] == 1


def test_tokens_are_asked_for_when_set(server, tmp_path):
    base, store, files, _ = server
    secured = ThreadingHTTPServer(("127.0.0.1", 0), mock_esri.make_handler(mock_esri.Service(store, "secret", log=lambda *_: None), files, quiet=True))
    threading.Thread(target=secured.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{secured.server_address[1]}/arcgis/rest/services/Places/FeatureServer/0"
        with pytest.raises(EsriError, match="サインインが必要［E203］"):
            EsriClient(transport).layer(url)
        assert EsriClient(transport).layer(url, "secret").geometry_type == "esriGeometryPoint"
    finally:
        secured.shutdown()
        secured.server_close()


def test_new_image_adds_a_catalog_record_and_its_ai_results(server):
    base, store, files, _ = server
    image_id = sample.add_new_image(store, files, base)
    client = EsriClient(transport)
    found = client.ask(f"{base}/arcgis/rest/services/Catalog/FeatureServer/0/query",
                       {"where": f"IMG_ID = '{image_id}' AND REG_TIME >= TIMESTAMP '2000-01-01 00:00:00'", "outFields": "*"})["features"]
    assert len(found) == 1 and os.path.exists(found[0]["attributes"]["FILE_PATH"])
    results = client.query_all(f"{base}/arcgis/rest/services/AI/FeatureServer/0", f"IMAGE_ID = '{image_id}'")
    assert len(results) >= 2


def test_files_are_served_with_ranges(server):
    base, _, files, _ = server
    name = sorted(os.listdir(os.path.join(files, "catalog")))[0]
    request = urllib.request.Request(f"{base}/files/catalog/{name}", headers={"Range": "bytes=0-3"})
    with urllib.request.urlopen(request) as answer:
        assert answer.status == 206 and answer.read() == b"II*\0"


def test_every_layer_written_gets_who_and_when(server, monkeypatch):
    """Plan store, request ledger, observations: CREATED_* / UPDATED_* from USERNAME, not from the sign-in."""
    from mikage.core import edit_stamp

    _, _, _, path = server
    config, _ = read_config_file(path)
    edit_stamp.set_tracking(config.edit_tracking)
    monkeypatch.setenv("USERNAME", "tester-a")
    client = EsriClient(transport)
    c = config.observation_stores[0]
    store = EsriObservationStore(c, client)
    store.load()
    now = int(time.time() * 1000)
    new = Observation(id="stamp-1", image_id="X", image_name="x.tif", image_time=now, object_id="o-9", object_name="船舶-9",
                      kind="船舶", activity="入港", present=True, note="", lon=139.75, lat=35.3, created_at=now, updated_at=now)
    store.save([new])

    def row():
        [f] = client.query_all(c.url, "OBS_ID = 'stamp-1'", geometry=False)
        return f["attributes"]

    first = row()
    assert (first["CREATED_USER"], first["UPDATED_USER"]) == ("tester-a", "tester-a")
    assert abs(first["CREATED_DATE"] - now) < 60_000 and first["UPDATED_DATE"] == first["CREATED_DATE"]
    monkeypatch.setenv("USERNAME", "tester-b")
    store.save([replace(new, note="直した", updated_at=now + 5)])
    second = row()
    assert (second["CREATED_USER"], second["UPDATED_USER"]) == ("tester-a", "tester-b")
    assert second["CREATED_DATE"] == first["CREATED_DATE"] and second["UPDATED_DATE"] >= first["UPDATED_DATE"]
    # Every layer of the sample has the fields.
    for s in sample.services(server[2], server[0], with_features=False)["services"]:
        for layer in s["layers"]:
            if (s["name"], layer["id"]) in sample.NO_EDIT_FIELDS:  # 機能の使われ方: no name in it
                assert not set(sample.EDIT_FIELDS) & set(layer["fields"]), (s["name"], layer["id"])
                continue
            assert set(sample.EDIT_FIELDS) <= set(layer["fields"]), (s["name"], layer["id"])


def test_alerts_rules_geofence_and_log_over_http(server):
    from mikage.core.obs.alerts import (
        Moment, build_lines, load_geofences, load_log, load_named_areas, load_rules, reported_ids, select, write_log,
    )
    from mikage.core.obs.model import DEFAULT_CONFIDENCES

    _, _, _, path = server
    config, _ = read_config_file(path)
    s = config.alert_reports
    assert [f.name for f in s.formats] == ["速報", "English", "ファイル（タブ区切り）"] and s.default == "速報"
    assert s.format("ファイル（タブ区切り）").delimiter == "\t"
    client = EsriClient(transport)
    rules, fences = load_rules(client, s.rules), load_geofences(client, s.geofences)
    assert [r.note for r in rules] == ["港内の船舶の動き", "航空機"] and [g.name for g in fences] == ["横須賀"]
    now = int(time.time() * 1000)
    ship = Observation(id="mock-a", image_id="i", image_name="i", image_time=now, object_id="o", object_name="船X", kind="船舶 > 護衛艦",
                       activity="出港", present=True, note="", lon=139.75, lat=35.30, created_at=now, updated_at=now, confidence="確定")
    named = load_named_areas(client, s.named_areas, max_age=0)
    assert [a.name for a in named] == ["東京湾", "横須賀港", "横須賀本港"]
    # The same from the squares the records are in (place_cache): ids by envelope, then the features by ids.
    from mikage.core.obs.place_cache import PlaceCache

    cache = PlaceCache()
    assert [a.name for a in cache.areas_at(client, s.named_areas, [(139.75, 35.30)])] == ["東京湾", "横須賀港", "横須賀本港"]
    assert cache.areas_at(client, s.named_areas, [(150.0, 30.0)]) == []
    assert [(c.code, c.name_en) for c in cache.areas_at(client, s.countries, [(139.75, 35.30)])] == [("JP", "Japan")]
    items = select([ship, replace(ship, id="mock-b", lon=139.9)], s, rules, fences, DEFAULT_CONFIDENCES, named=named)
    assert [i.record.id for i in items] == ["mock-a"] and items[0].areas == ["横須賀"]
    assert [a.name for a in items[0].places] == ["横須賀本港", "横須賀港", "東京湾"]
    at = Moment(now=now, user="tester", count=1)
    assert write_log(client, s, s.format(), items, build_lines(items, s.format(), at), at) == 1
    assert reported_ids(client, s) == {"mock-a"}
    rows = load_log(client, s, start=now - 60_000)
    assert [(r.obs_id, r.format) for r in rows] == [("mock-a", "速報")] and rows[0].text.split("|")[2] == "護衛艦(船X)" and rows[0].text.split("|")[5] == "横須賀本港"
    # The countries and the English names; the coordinates where no place has an English name.
    countries = load_named_areas(client, s.countries, max_age=0)
    assert [(c.code, c.name_en) for c in countries] == [("JP", "Japan")]
    english = s.format("English")
    items = select([ship, replace(ship, id="mock-c", lon=150.0, lat=30.0)], s, None, fences, DEFAULT_CONFIDENCES, named=named,
                   countries=countries)
    by = {i.record.id: line.split("/")[1:] for i, line in zip(items, build_lines(items, english, at))}
    assert by["mock-a"] == ["船X", "Confirmed", "JP", "Yokosuka Main Port", "35°18'00\"N 139°45'00\"E", "Yokosuka"]
    assert by["mock-c"] == ["船X", "Confirmed", "--", "300000N 1500000E", "30°00'00\"N 150°00'00\"E"]


def test_assignments_and_handover_memos_over_http(server):
    from mikage.core.obs.assignments import TakenError, holders, take
    from mikage.core.obs.handover import HandoverData, keep_memo, last_memo

    _, _, _, path = server
    config, _ = read_config_file(path)
    client = EsriClient(transport)
    now = int(time.time() * 1000)
    mine = take(client, config.assignments, "IMG-A", "tester", now, "a.tif", now - 3_600_000)
    assert mine.oid is not None
    from dataclasses import replace

    with pytest.raises(TakenError):
        take(client, replace(config.assignments, shared=False), "IMG-A", "other", now)
    assert [h.assignee for h in holders(client, config.assignments, "IMG-A")] == ["tester"]
    # 協業 (the default): the other one takes it beside.
    take(client, config.assignments, "IMG-A", "other", now)
    assert [h.assignee for h in holders(client, config.assignments, "IMG-A")] == ["tester", "other"]
    table = config.handover.table
    keep_memo(client, table, "引き継ぎ本文", HandoverData(start=now - 3_600_000, end=now, now=now, user="tester", memo="申し送り"))
    last = last_memo(client, table, since=now - 86_400_000)
    assert (last.text, last.memo, last.written_by) == ("引き継ぎ本文", "申し送り", "tester")


def test_the_mock_passes_the_connection_check(server):
    """「接続と表の点検」 over the mock and its settings file: every service answers with the attributes the file names."""
    from mikage.core.health import OK, check_all, report_text

    _, _, _, path = server
    config, _ = read_config_file(path)
    results = check_all(EsriClient(transport), config)
    text = report_text(results)
    assert len(results) >= 15
    # The settings' Esri basemap is on the internet (not the mock).
    assert [r.target.name for r in results if r.level != OK and "127.0.0.1" in r.target.url] == [], text


def test_a_team_renamed_keeps_everything_that_points_at_it(server):
    """The sample's tables have the teams' IDs (as the database after assign_ids.py): a new name reaches them, the log keeps the old one."""
    from mikage.core import config_links
    from mikage.core.request.api import RequestRepository, load_requests

    base, store, _, path = server
    config, _ = read_config_file(path)
    config_links.use(config)
    client = EsriClient(transport)
    ledger = config.request_stores[0]
    client.apply_edits(ledger.history, adds=[{"attributes": {"RUN_ID": "R1", "REQ_NAME": "横須賀 定点", "REQUEST_GROUP": "第1班"}}])
    repo = RequestRepository(client, ledger, None)
    first = next(g for g in repo.load_groups() if g.name == "第1班")
    repo.save_group(replace(first, name="港湾班"))
    assert repo.rename_group("第1班", "港湾班") == ({"依頼": 1, "年間撮像上限の配分": 1, "共有の関心地域": 2, "管理番号リスト": 1}, [])

    def written(service: str, layer: int, column: str) -> list:
        """What the table itself says."""
        return sorted({f["attributes"][column] or "" for f in EsriClient(transport).ask(
            f"{base}/arcgis/rest/services/{service}/FeatureServer/{layer}/query?x=1", {"where": "1=1", "outFields": column, "f": "json"})["features"]})

    assert {r.name: r.group for r in load_requests(client, ledger, None)} == {"横須賀 定点": "港湾班", "木更津 臨時": "第2班", "浦賀水道 夜間": ""}
    history = client.query_all(ledger.history, "1=1", out_fields="REQUEST_GROUP,TEAM_ID", geometry=False)
    assert [r["attributes"]["REQUEST_GROUP"] for r in history] == ["港湾班"] and history[0]["attributes"]["TEAM_ID"] == "TEAM-000001"
    config_links.name_links.use([])
    assert written("Requests", 1, "REQUEST_GROUP") == ["第1班"]
    assert written("Requests", 0, "REQUEST_GROUP") == ["", "港湾班", "第2班"]
    assert written("Alerts", 6, "TEAM_NAME") == ["", "港湾班"]


def test_the_mock_portals_web_map_and_the_service_only_it_names(tmp_path, files):
    """mock_esri.py's Web Map (the dashboards' 重ねるレイヤー): its item and data, nothing else of a portal; 練習モード has none."""
    store = mock_esri.Store(str(tmp_path / "mock.sqlite"))
    service = mock_esri.Service(store, log=lambda *_: None)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), mock_esri.make_handler(service, files, quiet=True))
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        client = EsriClient(transport)
        item = f"{base}/arcgis/sharing/rest/content/items/{sample.WEB_MAP_ID}"
        with pytest.raises(EsriError):
            client.ask(item)  # 練習モード: no Web Maps
        mock_esri.load_services(store, sample.web_map_services())
        service.web_maps = sample.web_maps(base)
        assert client.ask(item)["type"] == "Web Map"
        data = client.ask(item + "/data")
        named = [l.get("url") for l in data["operationalLayers"]] + [l.get("url") for g in data["operationalLayers"] for l in g.get("layers", [])]
        assert f"{base}/arcgis/rest/services/Harbor/FeatureServer/0" in named and f"{base}/arcgis/rest/services/Harbor/FeatureServer/1" in named
        zones = client.ask(f"{base}/arcgis/rest/services/Harbor/FeatureServer/1/query", {"where": "ACTIVE = 1", "outFields": "NAME"})
        assert sorted(f["attributes"]["NAME"] for f in zones["features"]) == ["第1区", "第2区"]
        for no in (item + "/update", f"{base}/arcgis/sharing/rest/content/items/{'0' * 32}/data"):
            with pytest.raises(EsriError):
                client.ask(no)
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_practice_begun_again_answers_those_still_connected(tmp_path):
    """
    2026-12-28: QGIS keeps its connection to the practice's server; 練習モード ended and begun again on the same port
    went on with the one before, whose data was closed (every list 「サーバーが要求を受け付けない」).
    """
    from http.client import HTTPConnection

    def ask(connection) -> dict:
        connection.request("GET", "/arcgis/rest/services/Alerts/FeatureServer/3/query?f=json&where=1%3D1&returnCountOnly=true")
        return json.loads(connection.getresponse().read())

    training = mock_esri.TrainingServer(str(tmp_path / "data"))
    training.start(reset=True)
    port = training.port
    connection = HTTPConnection("127.0.0.1", port, timeout=5)
    count = ask(connection)["count"]
    assert count > 0 and connection.sock is not None
    training.stop()
    training.start(port)
    try:
        assert training.port == port
        try:
            answer = ask(connection)
        except (ConnectionError, OSError):  # ended with the first: asked again, as QGIS does
            connection.close()
            answer = ask(connection)
        assert answer == {"count": count}
    finally:
        connection.close()
        training.stop()
