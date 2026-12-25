"""
衛星とモードの紐付け (tsudo, 2026-12-25: 衛星A はモードα・β、衛星B は β、衛星C は α・θ; 「必要な衛星だけ
紐付ける」): `satelliteModes` (TBL_SATELLITE_MODE_LINK) says which modes a satellite has, by SAT_ID and
MODE_ID; a satellite without links has its sensor's modes, as before.
"""
from dataclasses import replace

from mikage.core.config import parse_config
from mikage.core.esri import EsriClient
from mikage.core.plan.catalogs import load_mode_links, load_with_modes
from mikage.core.plan.modes import ModeLink, SensorMode, link_problems, mode_link_of, sensor_catalog_of, sensor_mode_of, with_modes
from mikage.core.plan.satellites import satellite_catalog_of, satellite_of
from mikage.core.request.day_material import satellite_json
from mikage.tests.test_plan import LINE1, LINE2, iss

from .fake_esri import FakeEsri, FakeLayer

ALPHA = SensorMode("共通", "α", swath=10, resolution=1, primary=True, modeId="MODE-000001")
BETA = SensorMode("共通", "β", swath=30, resolution=3, modeId="MODE-000002")
THETA = SensorMode("共通", "θ", swath=100, resolution=15, modeId="MODE-000003")
MODES = [ALPHA, BETA, THETA]
LINKS = [ModeLink("SAT-000001", "MODE-000002", primary=True), ModeLink("SAT-000001", "MODE-000001"),
         ModeLink("SAT-000002", "MODE-000002"),
         ModeLink("SAT-000003", "MODE-000001"), ModeLink("SAT-000003", "MODE-000003")]


def sat(name, sat_id, **more):
    return iss(**{**dict(name=name, id=name, series=name, sensor=name, satId=sat_id), **more})


def listed(sats):
    return [(s.name, s.mode, s.primary) for s in sats]


def test_each_satellite_has_the_modes_linked_to_it():
    sats = [sat("衛星A", "SAT-000001"), sat("衛星B", "SAT-000002"), sat("衛星C", "SAT-000003")]
    out = with_modes(sats, MODES, LINKS)
    assert listed(out) == [("衛星A", "α", False), ("衛星A", "β", True), ("衛星B", "β", None), ("衛星C", "α", True), ("衛星C", "θ", False)]
    # One row of a mode for all who share it: its values are theirs, their own sensor stays (上限・障害 are matched by it).
    assert [s.swath for s in out] == [10, 30, 30, 10, 100]
    assert [s.sensor for s in out] == ["衛星A", "衛星A", "衛星B", "衛星C", "衛星C"]
    assert [s.sensor for s in with_modes([sat("衛星D", "SAT-000002", sensor=None)], MODES, LINKS)] == ["共通"]


def test_a_satellite_without_links_has_its_sensors_modes_as_before():
    plain = [sat("衛星E", "SAT-000009", sensor="共通"), sat("衛星F", "", sensor="共通"), sat("衛星G", "SAT-000010")]
    assert with_modes(plain, MODES, LINKS) == with_modes(plain, MODES)
    assert [n for n, _m, _p in listed(with_modes(plain, MODES, LINKS))] == ["衛星E"] * 3 + ["衛星F"] * 3 + ["衛星G"]


def test_links_win_over_the_sensors_name():
    # 衛星 H's sensor has all three; linked, only the one.
    assert listed(with_modes([sat("衛星H", "sat-000002 ", sensor="共通")], MODES, LINKS)) == [("衛星H", "β", None)]


def test_the_default_of_a_link_is_the_satellites_own():
    one = sat("衛星A", "SAT-000001")
    # α's own IS_DEFAULT counts only while no link of the satellite is marked.
    unmarked = [replace(link, primary=False) for link in LINKS]
    assert listed(with_modes([one], MODES, unmarked)) == [("衛星A", "α", True), ("衛星A", "β", False)]
    assert ALPHA.primary is True and BETA.primary is None  # the shared modes themselves are left as they are


def test_a_link_to_no_mode_is_told_and_left_out():
    lost = [*LINKS, ModeLink("SAT-000002", "MODE-000099"), ModeLink("SAT-000009", "MODE-000099")]
    assert link_problems(MODES, LINKS) == []
    assert link_problems(MODES, lost) == ["衛星とモードの紐付け: センサーモードにないモード ID MODE-000099（1 件）"]
    assert listed(with_modes([sat("衛星B", "SAT-000002")], MODES, lost)) == [("衛星B", "β", None)]
    # All its links lost: as without links.
    assert len(with_modes([sat("衛星I", "SAT-000009", sensor="共通")], MODES, lost)) == 3


def test_a_satellite_in_a_row_a_mode_takes_the_linked_modes_values():
    rows = [sat("衛星A", "SAT-000001", mode="α", swath=1), sat("衛星A", "SAT-000001", mode="β", swath=1), sat("衛星A", "SAT-000001", mode="θ", swath=1)]
    assert [(s.mode, s.swath, s.primary) for s in with_modes(rows, MODES, LINKS)] == [("α", 10, False), ("β", 30, True), ("θ", 1, False)]


def test_ids_are_read_and_stay_out_of_the_days_material():
    catalog = satellite_catalog_of({"url": "https://example.com/arcgis/rest/services/M/FeatureServer/1",
                                    "fields": {"name": "SAT_NAME", "tle1": "L1", "tle2": "L2", "satId": "SAT_ID"}}, [], 0)
    got = satellite_of({"SAT_NAME": "A", "L1": LINE1, "L2": LINE2, "SAT_ID": " SAT-000001 "}, catalog)
    assert got.satId == "SAT-000001"
    assert satellite_of({"SAT_NAME": "A", "L1": LINE1, "L2": LINE2, "SAT_ID": None}, catalog).satId == ""
    assert "satId" not in satellite_json(got)
    table = sensor_catalog_of({"url": "https://example.com/arcgis/rest/services/M/FeatureServer/2",
                               "fields": {"sensor": "SENSOR", "mode": "SENSOR_MODE", "modeId": "MODE_ID"}}, [], 0)
    mode = sensor_mode_of({"SENSOR": "共通", "SENSOR_MODE": "α", "MODE_ID": "MODE-000001"}, table)
    assert mode.modeId == "MODE-000001" and mode.values() == {"sensor": "共通", "mode": "α"}
    fields = {"id": "LINK_ID", "satellite": "SAT_ID", "mode": "MODE_ID", "primary": "IS_DEFAULT"}
    assert mode_link_of({"SAT_ID": "SAT-000001", "MODE_ID": "MODE-000001", "IS_DEFAULT": 1}, fields) == ModeLink("SAT-000001", "MODE-000001", True)
    assert mode_link_of({"SAT_ID": "SAT-000001", "MODE_ID": None}, fields) is None


BASE = "https://example.com/arcgis/rest/services/MIKAGE/FeatureServer"
SETTINGS = {
    "satelliteCatalogs": [{"url": f"{BASE}/1", "fields": {"name": "SAT_NAME", "tle1": "L1", "tle2": "L2", "satId": "SAT_ID"}}],
    "sensorCatalogs": [{"url": f"{BASE}/2", "fields": {"sensor": "SENSOR", "mode": "SENSOR_MODE", "modeId": "MODE_ID"}}],
    "satelliteModes": f"{BASE}/64",
}


def test_the_table_in_the_settings():
    config, problems = parse_config(SETTINGS)
    assert problems == []
    assert config.satellite_modes.url == f"{BASE}/64" and config.satellite_modes.fields["satellite"] == "SAT_ID"
    # Without the attributes of the IDs no link would mean anything: told.
    bare = {**SETTINGS, "satelliteCatalogs": [{"url": f"{BASE}/1", "fields": {"tle1": "L1", "tle2": "L2"}}],
            "sensorCatalogs": [{"url": f"{BASE}/2", "fields": {"sensor": "SENSOR"}}]}
    assert parse_config(bare)[1] == ["satelliteModes には satelliteCatalogs の fields.satId（衛星 ID の属性）が必要",
                                     "satelliteModes には sensorCatalogs の fields.modeId（モード ID の属性）が必要"]
    assert parse_config({**SETTINGS, "satelliteModes": "https://example.com/x"})[1][0].startswith("satelliteModes は ")


def test_read_from_the_tables():
    text = "esriFieldTypeString"
    fake = FakeEsri()
    modes = fake.add_layer(f"{BASE}/2", FakeLayer({"SENSOR": text, "SENSOR_MODE": text, "MODE_ID": text}))
    for m in MODES:
        modes.add({"SENSOR": m.sensor, "SENSOR_MODE": m.mode, "MODE_ID": m.modeId})
    links = fake.add_layer(f"{BASE}/64", FakeLayer({"LINK_ID": text, "SAT_ID": text, "MODE_ID": text, "IS_DEFAULT": "esriFieldTypeSmallInteger"}))
    for i, link in enumerate(LINKS):
        links.add({"LINK_ID": str(i), "SAT_ID": link.satellite, "MODE_ID": link.mode, "IS_DEFAULT": 1 if link.primary else None})
    config, _ = parse_config(SETTINGS)
    client = EsriClient(fake)
    assert load_mode_links(client, config.satellite_modes) == LINKS and load_mode_links(client, None) == []
    sats = [sat("衛星A", "SAT-000001"), sat("衛星B", "SAT-000002")]
    out, problems = load_with_modes(client, sats, config.sensor_catalogs, config.satellite_modes)
    assert listed(out) == [("衛星A", "α", False), ("衛星A", "β", True), ("衛星B", "β", None)] and problems == []
    # The table cannot be read: said, and each satellite as without links.
    config.satellite_modes.url = f"{BASE}/99"
    out, problems = load_with_modes(client, sats, config.sensor_catalogs, config.satellite_modes)
    assert listed(out) == [("衛星A", None, None), ("衛星B", None, None)]
    assert len(problems) == 1 and problems[0].startswith("衛星とモードの紐付けの取得に失敗")
