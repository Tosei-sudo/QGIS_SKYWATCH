"""
光学と IR の両方を積む衛星 (tsudo 2026-12-25: 「光学衛星で、IRも積んでる場合の最適な登録方法を考えてほしい」, card
「センサー名が別」): one row of the satellite catalog (its main kind), a sensor mode of each kind, and the alias table's
種別 (`satelliteAliases` `fields.kind`) for each name its images have. The request's kind goes by the mode, an image's by
its name: the catalog search, the reports, the names offered for a record, what a request's images are; the satellite list
names the satellite under both kinds; the daily material carries the names' kinds.
"""
from dataclasses import replace

import pytest

from mikage.core.catalog.sensors import pick_sensors, sensor_kind
from mikage.core.config import parse_config
from mikage.core.obs.alert_sensors import SatelliteRow, sensor_of
from mikage.core.obs.satellites import SatelliteChoices
from mikage.core.plan.kinds import satellite_kinds_of, set_kinds
from mikage.core.plan.modes import sensor_catalog_of, sensor_mode_of, with_modes
from mikage.core.plan.names import SatelliteNames, alias_tables_of, load_satellite_names
from mikage.core.plan.tree import SatelliteChoice, label_of
from mikage.core.request import day_material as dm
from mikage.core.request.follow import fitting_images
from mikage.core.request.model import ImagingRequest
from mikage.core.request.route import why_not
from mikage.core.request.store import HistoryRow
from mikage.tests.test_satellite_kinds import sat

TABLE = "https://example.com/arcgis/rest/services/sat/FeatureServer/2"
FIELDS = {"satellite": "SAT", "alias": "ALIAS", "kind": "SENSOR_TYPE"}
ROWS = [{"SAT": "KOMPSAT-3A", "ALIAS": "K3A", "SENSOR_TYPE": "光学"}, {"SAT": "KOMPSAT-3A", "ALIAS": "K3A-IR", "SENSOR_TYPE": "中間赤外"},
        {"SAT": "WorldView-3", "ALIAS": "WV03", "SENSOR_TYPE": None}]


@pytest.fixture(autouse=True)
def built_in_kinds():
    set_kinds(None)
    yield
    set_kinds(None)


class Tables:
    """The alias table; one without its 種別 column refuses to be asked for it."""

    def __init__(self, rows, column=True, down=False):
        self.rows, self.column, self.down, self.asked = rows, column, down, []

    def query_all(self, url, where="1=1", token=None, out_fields="*", geometry=True, cancelled=None, **_):
        self.asked.append(out_fields)
        if self.down or (not self.column and "SENSOR_TYPE" in out_fields):
            raise RuntimeError("属性なし")
        return [{"attributes": {k: v for k, v in r.items() if k in out_fields.split(",")}} for r in self.rows]


def read(rows=ROWS, fields=FIELDS, **kw):
    client = Tables(rows, **kw)
    names, problems = load_satellite_names(client, alias_tables_of({"url": TABLE, "fields": fields}, []))
    return names, problems, client.asked


def kompsat():
    """KOMPSAT-3A as registered: one satellite (光学), a 光学 mode (the usual one) and an IR one."""
    table = sensor_catalog_of({"url": TABLE, "fields": {"sensor": "SENSOR", "mode": "SENSOR_MODE", "kind": "SENSOR_TYPE", "primary": "IS_DEFAULT"}}, [], 0)
    modes = [sensor_mode_of({"SENSOR": "KOMPSAT-3A", "SENSOR_MODE": mode, "SENSOR_TYPE": kind, "IS_DEFAULT": usual}, table)
             for mode, kind, usual in (("光学", "光学", 1), ("中間赤外", "IR", None))]
    return with_modes([sat("KOMPSAT-3A", "光学", "KOMPSAT", sensor="KOMPSAT-3A")], modes)


def image(sensor, id=None):
    return {"attributes": {"SENSOR": sensor, "IMAGE_ID": id or sensor}}


def test_the_table_gives_each_names_kind():
    names, problems, asked = read()
    assert problems == [] and asked == ["SAT,ALIAS,SENSOR_TYPE"]
    # The words of the kind as the satellite catalog's (中間赤外 is IR); all are still one satellite's names.
    assert [names.kind_of(n) for n in ("K3A", "k3a", "K3A-IR", "K3AIR")] == ["光学", "光学", "IR", "IR"]
    assert names.same("K3A-IR", "KOMPSAT-3A") and names.same("K3A", "K3A-IR")
    # A product's name: the longest name it begins with.
    assert [names.kind_of(n) for n in ("K3A PAN", "K3A-IR 2")] == ["光学", "IR"]
    # No kind given, not in the table, nothing.
    assert [names.kind_of(n) for n in ("WV03", "KOMPSAT-3A", "K3B", "", None)] == [None] * 5


def test_only_some_names_with_a_kind():
    names, _, _ = read([ROWS[0], {**ROWS[1], "SENSOR_TYPE": " "}])
    # A name the table lists without a kind is not taken for a product of another.
    assert (names.kind_of("K3A"), names.kind_of("K3A-IR")) == ("光学", None)
    # One name of two kinds: not known.
    names, _, _ = read([ROWS[0], {**ROWS[0], "SENSOR_TYPE": "IR"}])
    assert names.kind_of("K3A") is None


def test_the_kinds_of_the_settings():
    names, _, _ = read()
    set_kinds(satellite_kinds_of([{"name": "可視"}, {"name": "中間赤外"}, "SAR"], []))
    assert [names.kind_of(n) for n in ("K3A", "K3A-IR")] == ["可視", "中間赤外"]


def test_the_kind_may_be_left_out():
    config, problems = parse_config({"satelliteAliases": {"url": TABLE, "fields": {"satellite": "SAT", "alias": "ALIAS"}}})
    assert problems == [] and config.satellite_aliases[0].fields == {"satellite": "SAT", "alias": "ALIAS", "satId": "SAT_ID"}
    config, problems = parse_config({"satelliteAliases": {"url": TABLE, "fields": FIELDS}})
    assert problems == [] and config.satellite_aliases[0].fields == {**FIELDS, "satId": "SAT_ID"}
    config, problems = parse_config({"satelliteAliases": {"url": TABLE, "fields": {**FIELDS, "kind": "1 = 1"}}})
    assert problems == ["satelliteAliases の fields.kind は属性名（英数字と _）で指定"]


def test_a_table_without_the_column_is_read_for_its_names():
    names, problems, asked = read(column=False)
    assert asked == ["SAT,ALIAS,SENSOR_TYPE", "SAT,ALIAS"]
    assert problems == ["衛星名の対応表 1 の種別（SENSOR_TYPE）は読み込み不可: 属性なし"]
    assert names.same("K3A-IR", "KOMPSAT-3A") and names.kind_of("K3A-IR") is None
    # The table itself not to be read: said once.
    names, problems, _ = read(down=True)
    assert not names and problems == ["衛星名の対応表 1 の取得に失敗: 属性なし"]


def test_a_request_takes_the_mode_of_its_kind():
    camera, infrared = kompsat()
    optical, ir = (ImagingRequest(id="R", name="R", kind=k) for k in ("光学", "IR"))
    assert [why_not(optical, s) for s in (camera, infrared)] == [None, "種別"]
    assert [why_not(ir, s) for s in (camera, infrared)] == ["種別", None]
    assert (camera.daylight, infrared.daylight) == (True, False)


def test_the_satellite_list_names_the_satellite_under_both_kinds():
    choice = SatelliteChoice()
    choice.set(kompsat())
    assert [label_of(l) for l in choice.listed] == ["KOMPSAT-3A（光学）", "KOMPSAT-3A（中間赤外）"]
    assert [k.name for k in choice.tree()] == ["光学", "IR"]
    # Several modes of one kind: listed under the satellite's name, as before.
    choice.set([*kompsat(), replace(kompsat()[1], mode="中間赤外（広域）")])
    assert [label_of(l) for l in choice.listed] == ["KOMPSAT-3A（光学）", "中間赤外", "中間赤外（広域）"]


def test_the_catalog_search_tells_the_images_apart():
    names, _, _ = read()
    values = ["K3A", "K3A-IR", "WV03"]
    sats = [*kompsat(), sat("WorldView-3", "光学")]
    assert {v: sensor_kind(v, sats, names) for v in values} == {"K3A": "光学", "K3A-IR": "IR", "WV03": "光学"}
    assert pick_sensors(["IR"], values, sats, names).sensors == ["K3A-IR"]
    assert pick_sensors(["光学"], values, sats, names).sensors == ["K3A", "WV03"]
    assert pick_sensors(["KOMPSAT-3A"], values, sats, names).sensors == ["K3A", "K3A-IR"]
    # Without the kinds in the table: the satellite's usual mode's, not 「not known」.
    plain_names, _, _ = read(fields={"satellite": "SAT", "alias": "ALIAS"})
    assert sensor_kind("K3A", sats, plain_names) == "光学"


def test_the_reports_kind():
    names, _, _ = read()
    rows = [SatelliteRow(name="KOMPSAT-3A", id="KOMPSAT-3A", series="KOMPSAT", kind="光学")]
    got = {n: sensor_of(n, rows, names) for n in ("K3A", "K3A-IR", "KOMPSAT-3A")}
    assert {n: (s.kind, s.by, len(s.rows)) for n, s in got.items()} == {
        "K3A": ("光学", "alias", 1), "K3A-IR": ("IR", "alias", 1), "KOMPSAT-3A": ("光学", "catalog", 1)}


def test_the_names_offered_for_a_record_keep_the_kinds_apart():
    names, _, _ = read()
    choices = SatelliteChoices(catalog=("K3A", "K3A-IR", "WV03"), satellites=("KOMPSAT-3A", "WorldView-3"), names=names)
    assert choices.offered() == ["K3A", "K3A-IR", "WV03"]
    assert choices.spelled("k3a ir") == "K3A-IR" and choices.spelled("WorldView-3") == "WV03"
    # A catalog with the 光学 name only: an IR image's name stays as written, not the camera's.
    camera = SatelliteChoices(catalog=("K3A",), satellites=("KOMPSAT-3A",), names=names)
    assert camera.spelled("K3A-IR") == "K3A-IR"
    assert choices.in_file_name("20261225_K3A_001.tif") == "K3A" and choices.in_file_name("20261225_K3A-IR_001.tif") == "K3A-IR"


def test_an_image_of_another_kind_does_not_settle_a_request():
    names, _, _ = read()
    row = HistoryRow("RUN", 0, "2026-12-25", "R", "SYS-A", "KOMPSAT-3A")
    found = [image("K3A"), image("K3A-IR"), image("WV03")]

    def ids(req, names=names):
        return [f["attributes"]["IMAGE_ID"] for f in fitting_images(found, "SENSOR", row, req, names)]

    base = ImagingRequest(id="R", name="R")
    assert ids(replace(base, kind="IR", satellites=["KOMPSAT-3A"])) == ["K3A-IR"]
    assert ids(replace(base, kind="光学", satellites=["KOMPSAT-3A"])) == ["K3A"]
    # Any satellite: only the images known to be of another kind are left out.
    assert ids(replace(base, kind="IR")) == ["K3A-IR", "WV03"] and ids(replace(base, kind="光学")) == ["K3A", "WV03"]
    # Any kind, or a table without kinds: as before.
    assert ids(replace(base, kind="任意", satellites=["KOMPSAT-3A"])) == ["K3A", "K3A-IR"]
    plain_names, _, _ = read(fields={"satellite": "SAT", "alias": "ALIAS"})
    assert ids(replace(base, kind="光学", satellites=["KOMPSAT-3A"]), plain_names) == ["K3A", "K3A-IR"]


def test_the_daily_material_carries_the_kinds():
    names, _, _ = read()
    kinds = dm.name_kinds_json(names)
    assert kinds == {"nameKinds": [["K3A", "光学"], ["K3A-IR", "中間赤外"]]}
    back = dm.names_of(dm.names_json(names), kinds["nameKinds"])
    assert [back.kind_of(n) for n in ("K3A", "K3A-IR 2")] == ["光学", "IR"] and back.same("K3A", "KOMPSAT-3A")
    # None with a kind: the material as before.
    assert dm.name_kinds_json(SatelliteNames.of([("WorldView-3", "WV03")])) == {}
    assert dm.name_kinds_json(None) == {} and dm.names_of(None, None) is None
