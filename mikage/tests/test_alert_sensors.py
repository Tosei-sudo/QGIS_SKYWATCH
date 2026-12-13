"""通報のセンサーの種類 (2026-12-02): sensorKind・sensorKind.en・satellite.<key>, from the 衛星名, the alias table and the catalogs."""
import pytest

from mikage.core.config import parse_config
from mikage.core.esri import EsriClient
from mikage.core.obs.alert_sensors import (
    forget_satellite_rows, image_sensors, load_satellite_rows, name_sensors, needs, read_sensors, row_key_problems, sensor_note,
    sensor_of,
)
from mikage.core.obs.alerts import AlertItem, Moment, build_lines
from mikage.core.plan.api import SatelliteNames, satellite_kinds_of, set_kinds
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.test_alerts import T0, obs

SATS = "https://x/Satellites/FeatureServer/0"
IMAGES = "https://x/Images/FeatureServer/0"
TLE1 = "1 90001U 26901A   26280.50000000  .00000100  00000-0  40000-4 0  9990"
TLE2 = "2 90001  98.5700 350.5000 0001100  90.0000 270.0000 14.30820000    13"


@pytest.fixture(autouse=True)
def _fresh():
    forget_satellite_rows()
    set_kinds(None)
    yield
    forget_satellite_rows()
    set_kinds(None)


def esri():
    fake = FakeEsri()
    sats = fake.add_layer(SATS, FakeLayer({"SAT_NAME": "esriFieldTypeString", "SAT_ID": "esriFieldTypeString", "SERIES": "esriFieldTypeString",
                                           "SENSOR_TYPE": "esriFieldTypeString", "TLE": "esriFieldTypeString", "RESOLUTION": "esriFieldTypeDouble",
                                           "OPERATOR": "esriFieldTypeString"}, geometry=""))
    tle = f"{TLE1}\n{TLE2}"
    sats.add({"SAT_NAME": "WorldView-3", "SAT_ID": "WV3", "SENSOR_TYPE": "光学", "TLE": tle, "RESOLUTION": 0.31, "OPERATOR": "Maxar"})
    sats.add({"SAT_NAME": "ICEYE-X2", "SERIES": "ICEYE", "SENSOR_TYPE": "SAR", "TLE": tle, "RESOLUTION": 1.0, "OPERATOR": "ICEYE"})
    sats.add({"SAT_NAME": "ICEYE-X4", "SERIES": "ICEYE", "SENSOR_TYPE": "SAR", "TLE": tle, "RESOLUTION": 0.5, "OPERATOR": "ICEYE"})
    sats.add({"SAT_NAME": "Mix-1", "SERIES": "Mix", "SENSOR_TYPE": "光学", "TLE": tle})
    sats.add({"SAT_NAME": "Mix-2", "SERIES": "Mix", "SENSOR_TYPE": "熱赤外", "TLE": tle})
    sats.add({"SAT_NAME": "NoKind-1", "TLE": tle})
    # No name: the TLE's name line.
    sats.add({"TLE": f"SAMPLE SAT\n{TLE1}\n{TLE2}", "SENSOR_TYPE": "SAR"})
    images = fake.add_layer(IMAGES, FakeLayer({"IMAGE_ID": "esriFieldTypeString", "SENSOR": "esriFieldTypeString"}))
    images.add({"IMAGE_ID": "IMG-OLD", "SENSOR": "WV03"})
    images.add({"IMAGE_ID": "IMG-SAR", "SENSOR": "ICEYE-X27"})
    return fake


def config(formats, sats=True, **extra):
    value = {**extra,
        "imageCatalogs": [{"label": "衛星画像", "url": IMAGES, "imageFiles": False, "fields": {"id": "IMAGE_ID", "sensor": "SENSOR"}}],
        "alertReports": {"formats": formats},
    }
    if sats:
        value["satelliteCatalogs"] = [{"label": "衛星", "url": SATS, "fields": {"name": "SAT_NAME", "id": "SAT_ID", "series": "SERIES",
                                                                            "kind": "SENSOR_TYPE", "tle": "TLE"}}]
    c, problems = parse_config(value)
    return c, problems


#: The alias table: WV03 is WorldView-3.
NAMES = SatelliteNames.of([("WorldView-3", "WV3", "WV03")])
FIELDS = ["satellite", "sensorKind", "sensorKind.en", "satellite.name", {"source": "satellite.RESOLUTION", "join": "/"},
          {"source": "sensorKind", "empty": "不明"}]


def lines(c, items):
    fmt = c.alert_reports.format()
    return build_lines(items, fmt, Moment(now=T0, count=len(items)))


def test_kinds_have_english_names():
    problems = []
    kinds = satellite_kinds_of(["光学", {"name": "SAR", "en": "Radar"}, "EO", "熱赤外", {"name": "X", "en": 1}], problems)
    assert [k.en for k in kinds] == ["Optical", "Radar", "EO", "", "X"]
    assert any("en" in p for p in problems)
    assert [k.en for k in satellite_kinds_of(["光学", "SAR", "IR"], [])] == ["Optical", "SAR", "IR"]


def test_the_kind_by_the_satellite_its_alias_and_its_series():
    c, problems = config([{"name": "速報", "delimiter": "|", "fields": FIELDS}])
    assert problems == []
    client = EsriClient(esri())
    rows, failed = load_satellite_rows(client, c.satellite_catalogs)
    assert failed == [] and [r.name for r in rows][-1] == "SAMPLE SAT"
    items = [AlertItem(obs(id="a", satellite="WV03")), AlertItem(obs(id="b", satellite="ICEYE-X27")),
             AlertItem(obs(id="c", satellite="TerraSAR-X")), AlertItem(obs(id="d", satellite="Mix-9")),
             AlertItem(obs(id="e", satellite="NoKind-1")), AlertItem(obs(id="f", satellite="")),
             AlertItem(obs(id="g", satellite="SAMPLE SAT"))]
    name_sensors(items, rows, NAMES)
    got = lines(c, items)
    # WV03 is WorldView-3 by the alias table: its catalog row's kind and values.
    assert got[0] == "WV03|光学|Optical|WorldView-3|0.31|光学"
    # Not in the catalog: the satellites of its series (all SAR), their values joined.
    assert got[1] == "ICEYE-X27|SAR|SAR|ICEYE-X2・ICEYE-X4|1/0.5|SAR"
    # Of no satellite there: its letters.
    assert got[2] == "TerraSAR-X|SAR|SAR|||SAR"
    # Satellites of two kinds (the series 「Mix」): not known, nor guessed from the letters; one the catalog gives no kind.
    assert got[3] == "Mix-9|||Mix-1・Mix-2||不明"
    assert got[4] == "NoKind-1|||NoKind-1||不明"
    assert got[5] == "|||||不明"
    # A row without a name: the TLE's name line.
    assert got[6] == "SAMPLE SAT|SAR|SAR|SAMPLE SAT||SAR"
    assert [i.sensor.by for i in items] == ["catalog", "catalog", "name", "", "", "", "catalog"]
    # Without the alias table WV03 names no satellite of the catalog (nor a kind by its letters).
    alone = sensor_of("WV03", rows)
    assert (alone.kind, alone.rows) == ("", [])


def test_a_record_without_a_satellite_takes_the_image_catalogs_sensor():
    c, _ = config([{"name": "速報", "delimiter": "|", "fields": ["imageId", "satellite", "sensorKind"]}])
    fake = esri()
    client = EsriClient(fake)
    items = [AlertItem(obs(id="a", image_id="IMG-OLD", satellite="")), AlertItem(obs(id="b", image_id="IMG-SAR", satellite="")),
             AlertItem(obs(id="c", image_id="ext_20251107.tif", satellite="")), AlertItem(obs(id="d", image_id="IMG-OLD", satellite="GeoEye-1"))]
    problems = read_sensors(client, items, c.alert_reports, c.satellite_catalogs, c.image_catalogs, lambda: NAMES)
    assert problems == []
    assert lines(c, items) == ["IMG-OLD|WV03|光学", "IMG-SAR|ICEYE-X27|SAR", "ext_20251107.tif||", "IMG-OLD|GeoEye-1|"]
    assert items[0].sensor.from_catalog and not items[3].sensor.from_catalog
    # Only the records with no 衛星名 were looked for in the image catalog.
    asked = [f["where"] for u, f in fake.asked if u.startswith(IMAGES) and u.endswith("/query")]
    assert asked and all("IMG-OLD" in w and "ext_20251107.tif" in w for w in asked)
    assert sensor_note(items[0].sensor) == "センサー: 光学（WV03・画像カタログ）"
    assert sensor_note(items[1].sensor) == "センサー: SAR（ICEYE-X27・画像カタログ）"
    assert sensor_note(items[2].sensor) == "センサー: 不明（衛星名なし）"
    assert sensor_note(items[3].sensor) == "センサー: 不明（GeoEye-1）"
    assert sensor_note(None) == ""


def test_the_catalogs_are_read_only_when_a_format_writes_it():
    fake = esri()
    client = EsriClient(fake)
    c, _ = config([{"name": "速報", "fields": ["objectName", "area"]}])
    assert needs(c.alert_reports) == (False, False)
    items = [AlertItem(obs(id="a", satellite=""))]
    assert read_sensors(client, items, c.alert_reports, c.satellite_catalogs, c.image_catalogs) == []
    assert fake.asked == [] and items[0].sensor is None
    # `satellite` alone: the image catalogs (a record without one takes their sensor), not the satellite catalogs.
    c, _ = config([{"name": "速報", "fields": ["objectName"], "columns": {"SAT": "satellite"}}])
    assert needs(c.alert_reports) == (False, True)
    read_sensors(client, [AlertItem(obs(id="a", image_id="IMG-OLD", satellite=""))], c.alert_reports, c.satellite_catalogs,
                 c.image_catalogs)
    assert {u.split("/FeatureServer")[0] for u, _f in fake.asked} == {"https://x/Images"}
    # sensorKind in a fallback: the satellite catalogs too, read once in 10 minutes.
    c, _ = config([{"name": "速報", "fields": [{"source": "note", "fallback": "sensorKind"}]}])
    assert needs(c.alert_reports) == (True, True)
    fake.asked.clear()
    for _ in range(2):
        read_sensors(client, [AlertItem(obs(id="a", satellite="WV03"))], c.alert_reports, c.satellite_catalogs, c.image_catalogs)
    assert len([u for u, _f in fake.asked if u.startswith(SATS) and u.endswith("/query")]) == 1


def test_settings_and_attribute_problems():
    c, problems = config([{"name": "速報", "fields": ["sensorKind", "sensorKind.en", "satellite.OPERATOR"]}], sats=False)
    assert problems == [
        "alertReports.formats「速報」: satellite.OPERATOR は satelliteCatalogs（衛星カタログ）がないので常に空",
        "alertReports.formats「速報」: sensorKind・sensorKind.en は satelliteCatalogs（衛星カタログ）がないので、衛星名の文字（TerraSAR-X の SAR など）からだけ判断",
    ]
    c, problems = config([{"name": "速報", "fields": [{"source": "satellite.operator", "join": "、"}, "satellite.series", "satellite.NOPE"]}])
    assert problems == []
    client = EsriClient(esri())
    rows, _ = load_satellite_rows(client, c.satellite_catalogs)
    found = row_key_problems(c.alert_reports, rows)
    assert len(found) == 1 and "satellite.NOPE" in found[0] and "OPERATOR" in found[0]
    items = [AlertItem(obs(id="a", satellite="ICEYE-X27"))]
    assert read_sensors(client, items, c.alert_reports, c.satellite_catalogs, c.image_catalogs) == found
    assert lines(c, items) == ["ICEYE|ICEYE|"]  # (the two ICEYE rows: one operator, written once)


def test_unreadable_catalogs_are_said_and_the_lines_still_written():
    c, _ = config([{"name": "速報", "delimiter": "|", "fields": ["satellite", "sensorKind"]}])
    fake = FakeEsri()  # no layers: every read fails
    client = EsriClient(fake)
    items = [AlertItem(obs(id="a", satellite="TerraSAR-X")), AlertItem(obs(id="b", image_id="IMG-OLD", satellite=""))]
    problems = read_sensors(client, items, c.alert_reports, c.satellite_catalogs, c.image_catalogs)
    assert any("衛星 は読み込み不可" in p for p in problems) and any("衛星画像 のセンサーは読み込み不可" in p for p in problems)
    assert lines(c, items) == ["TerraSAR-X|SAR", "|"]
    assert image_sensors(client, c.image_catalogs, []) == {}


def test_a_kind_of_the_settings_and_its_english_name():
    c, _ = config([{"name": "速報", "delimiter": "|", "fields": ["sensorKind", "sensorKind.en"]}],
                  satelliteKinds=["光学", "SAR", {"name": "熱赤外", "match": "熱|IR", "en": "Thermal IR"}])
    set_kinds(c.satellite_kinds)  # (as the plugin does when it reads the settings)
    client = EsriClient(esri())
    items = [AlertItem(obs(id="a", satellite="Mix-2")), AlertItem(obs(id="b", satellite="Landsat TIRS IR"))]
    read_sensors(client, items, c.alert_reports, c.satellite_catalogs, c.image_catalogs)
    assert lines(c, items) == ["熱赤外|Thermal IR", "熱赤外|Thermal IR"]
