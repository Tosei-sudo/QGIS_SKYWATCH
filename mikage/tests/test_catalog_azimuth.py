"""
`imageCatalogs[].azimuthRules` (tsudo 2026-12-28 「モノによって画像カタログに偽の方位角が入ってる…ひとまず設定ファイルで調整
できないか」; core/catalog/azimuth.py): the images whose 方位角 is left out or turned, the same in what is read and in what the
server is asked.
"""
import random
import sqlite3

import pytest

from mikage.core.catalog import catalog_of
from mikage.core.catalog.azimuth import AzimuthRule, azimuth_condition, azimuth_rules_of, corrected
from mikage.core.catalog.cross import merge_records
from mikage.core.catalog.query import EMPTY_SEARCH, where_of
from mikage.core.catalog.search import catalog_info, cell_text, record_of
from mikage.core.catalog.similar import SimilarTolerance, similar_search
from mikage.core.map_view import Directions, bearing_up

ENTRY = {
    "label": "衛星画像", "url": "https://gis.example.com/arcgis/rest/services/Catalog/FeatureServer/0",
    "fields": {"id": "IMG_ID", "sensor": "SENSOR", "angle": "OFF_NADIR", "azimuth": "AZIMUTH", "source": "PATH"},
}
RULES = [{"match": "SAT-A*", "use": False}, {"match": "SAT-B", "add": 180}, {"field": "MODE", "match": "spot", "add": -90}]


def catalog(rules=RULES, **more):
    problems = []
    c = catalog_of({**ENTRY, "azimuthRules": rules, **more}, problems, 0)
    return c, problems


def test_the_first_rule_an_image_meets_leaves_its_azimuth_out_or_turns_it():
    c, problems = catalog()
    assert problems == [] and [r.column for r in c.azimuth_rules] == ["SENSOR", "SENSOR", "MODE"]

    def of(sensor, azimuth, mode=None):
        r = record_of({"attributes": {"IMG_ID": "X", "SENSOR": sensor, "AZIMUTH": azimuth, "MODE": mode, "PATH": "x.tif"}}, c)
        return r.azimuth, r.azimuth_note

    assert of("SAT-C", 30) == (30, "") and of(None, 30) == (30, "")
    assert of("SAT-A2", 30) == (None, "カタログの値 30° は設定により不使用")
    # Width, case and spaces around aside, as the 対比表 of 機密区分.
    assert of(" ｓａｔ-a ", 30)[0] is None
    assert of("SAT-B", 30.5, "SPOT") == (210.5, "カタログの値 30.5° に設定で 180° を加算した値")
    assert of("SAT-B2", 30) == (30, "")
    assert of("SAT-C", 30, "Spot") == (300, "カタログの値 30° に設定で -90° を加算した値")
    assert of("SAT-B", 180)[0] == 0 and of("SAT-B", -10)[0] == 170
    # None in the catalog: none, whatever the rule.
    assert of("SAT-B", None) == (None, "") and of("SAT-A", "") == (None, "")


def test_the_rules_as_the_page_is_given_them():
    """mikage-analysis' src/feed/azimuth.ts reads them (its test: tests/unit/feed-search.test.ts)."""
    c, _problems = catalog([*RULES, {"match": "*", "use": False}])
    assert [r.to_json() for r in c.azimuth_rules] == [
        {"field": "SENSOR", "match": "SAT-A*", "use": False, "add": 0}, {"field": "SENSOR", "match": "SAT-B", "use": True, "add": 180},
        {"field": "MODE", "match": "spot", "use": True, "add": -90}, {"field": "", "match": "*", "use": False, "add": 0}]


def test_an_exception_before_a_rule_of_every_image():
    c, problems = catalog([{"match": "SAT-B", "use": True}, {"match": "＊", "use": False}], fields={"azimuth": "AZIMUTH", "source": "PATH", "sensor": "SENSOR"})
    assert problems == [] and c.azimuth_rules[1] == AzimuthRule("", "*", False)
    assert corrected(c.azimuth_rules, 10, {"SENSOR": "SAT-B"}.get) == (10, "")
    assert corrected(c.azimuth_rules, 10, {}.get)[0] is None
    # Asked of the server for it alone (as written, or full-width).
    assert azimuth_condition("AZ", 5, 20, c.azimuth_rules) == \
        "(UPPER(SENSOR) = 'SAT-B' OR UPPER(SENSOR) = 'ＳＡＴ－Ｂ') AND AZ >= 5 AND AZ <= 20"
    # Not used for any image: none is found by its direction.
    assert azimuth_condition("AZ", 5, 20, [AzimuthRule("", "*", False)]) == "1=0"


@pytest.mark.parametrize("rules, words", [
    (5, "配列で指定"), ([5], "azimuthRules[0] は"), ([{"use": False}], "azimuthRules[0].match"), ([{"match": " ", "use": False}], "match"),
    ([{"match": "A"}], "use（false: 使用しない）か add"), ([{"match": "A", "use": "no"}], ".use は true か false"),
    ([{"match": "A", "add": "180"}], ".add は"), ([{"match": "A", "use": False, "add": 180}], "どちらか一方"),
    ([{"field": "撮像", "match": "A", "use": False}], ".field は"),
])
def test_what_is_wrong_with_a_rule_is_said_and_the_others_stay(rules, words):
    c, problems = catalog(rules)
    assert len(problems) == 1 and words in problems[0] and "azimuthRules" in problems[0] and c.azimuth_rules == ()
    if isinstance(rules, list):
        c, _problems = catalog([*rules, RULES[1]])
        assert [r.match for r in c.azimuth_rules] == ["SAT-B"]


def test_the_attributes_the_rules_need():
    c, problems = catalog([{"match": "A", "use": False}], fields={"azimuth": "AZIMUTH", "source": "PATH"})
    assert "fields.sensor があるときのみ" in problems[0] and not c.azimuth_rules
    c, problems = catalog([{"match": "A", "use": False}], fields={"sensor": "SENSOR", "source": "PATH"})
    assert "fields.azimuth" in problems[0] and not c.azimuth_rules
    problems = []
    assert azimuth_rules_of({"azimuthRules": []}, {}, problems, "x") == () == azimuth_rules_of({}, {}, problems, "x") and problems == []


def test_the_list_and_the_image_say_what_was_done():
    c, _problems = catalog()
    turned = record_of({"attributes": {"IMG_ID": "X", "SENSOR": "SAT-B", "AZIMUTH": 30, "PATH": "x.tif"}}, c)
    left_out = record_of({"attributes": {"IMG_ID": "Y", "SENSOR": "SAT-A", "AZIMUTH": 30, "PATH": "x.tif"}}, c)
    assert cell_text(turned, "azimuth") == "210°" and cell_text(left_out, "azimuth") == ""
    assert ("方位角", "210°（カタログの値 30° に設定で 180° を加算した値）") in catalog_info(turned, c)
    assert ("方位角", "なし（カタログの値 30° は設定により不使用）") in catalog_info(left_out, c)
    # What the catalog holds is kept as it is.
    assert turned.feature()["attributes"]["AZIMUTH"] == 30


def test_versions_of_an_image_keep_what_was_done_with_the_azimuth_shown():
    first, _p = catalog(group="画像")
    second, _p = catalog([], group="画像", url=ENTRY["url"].replace("Catalog", "Ledger"), imageFiles=False)

    def version(c, sensor, azimuth):
        r = record_of({"attributes": {"OBJECTID": 1, "IMG_ID": "X", "SENSOR": sensor, "AZIMUTH": azimuth, "PATH": "x.tif"}}, c)
        r.catalog = c
        return r

    [shown] = merge_records([version(second, "SAT-B", 210), version(first, "SAT-B", 30)], [first, second])
    assert (shown.azimuth, shown.azimuth_note) == (210, "カタログの値 30° に設定で 180° を加算した値")
    [shown] = merge_records([version(first, "SAT-A", 30), version(second, "SAT-A", None)], [first, second])
    assert (shown.azimuth, shown.azimuth_note) == (None, "カタログの値 30° は設定により不使用")
    [shown] = merge_records([version(first, "SAT-A", 30), version(second, "SAT-A", 75)], [first, second])
    assert (shown.azimuth, shown.azimuth_note) == (75, "")


def test_without_rules_the_server_is_asked_as_before():
    plain = catalog_of(ENTRY, [], 0)
    assert where_of(plain, {}, EMPTY_SEARCH.with_(azimuth_from=350, azimuth_to=10)) == "(AZIMUTH >= 350 OR AZIMUTH <= 10)"
    assert where_of(plain, {}, EMPTY_SEARCH.with_(azimuth_from=90)) == "AZIMUTH >= 90"
    assert where_of(catalog()[0], {}, EMPTY_SEARCH) == "1=1"


def test_similar_images_are_looked_for_by_the_azimuth_put_right():
    c, _problems = catalog()
    reference = record_of({"attributes": {"IMG_ID": "X", "SENSOR": "SAT-B", "AZIMUTH": 30, "PATH": "x.tif"}}, c)
    search = similar_search(c, reference, SimilarTolerance(azimuth=20))
    assert (search.azimuth_from, search.azimuth_to) == (190, 230)
    left_out = record_of({"attributes": {"IMG_ID": "Y", "SENSOR": "SAT-A", "AZIMUTH": 30, "PATH": "x.tif"}}, c)
    assert similar_search(c, left_out, SimilarTolerance(azimuth=20)).azimuth_from is None


def test_what_the_server_finds_is_what_the_list_shows():
    """Random rules, images and ranges: the images the `where` finds are those whose 方位角, as read, is in the range."""
    rnd = random.Random(20261228)
    sensors = ["SAT-A", "SAT-A1", "sat-b", "ＳＡＴ-Ｂ", "SAT_B", "SATxB", "O'NEIL", "", None, "50%", "500"]
    matches = ["SAT-A", "SAT-A*", "*B", "SAT_B", "O'*", "5*%", "ｓａｔ*", "*", "50%", "*-*"]
    types = {"SENSOR": "esriFieldTypeString", "MODE": "esriFieldTypeInteger"}
    db = sqlite3.connect(":memory:")
    db.create_function("UPPER", 1, lambda v: v.upper() if isinstance(v, str) else v)
    db.execute("CREATE TABLE t (I INTEGER, SENSOR TEXT, MODE INTEGER, AZ REAL)")
    images = [{"SENSOR": rnd.choice(sensors), "MODE": rnd.choice([None, 1, 2, 30]), "AZ": rnd.choice([None, *range(-180, 361)])} for _ in range(400)]
    db.executemany("INSERT INTO t VALUES (?, ?, ?, ?)", [(i, a["SENSOR"] or None, a["MODE"], a["AZ"]) for i, a in enumerate(images)])
    found = 0
    for _ in range(400):
        rules = []
        for _n in range(rnd.randint(0, 4)):
            use = rnd.random() < 0.7
            column, match = ("MODE", rnd.choice(["1", "30", "3*", "x", "*"])) if rnd.random() < 0.3 else ("SENSOR", rnd.choice(matches))
            rules.append(AzimuthRule(column, match, use, rnd.choice([0, 90, 180, -90, 12.25, 360, 270]) if use else 0))
        low, high = (rnd.choice([None, rnd.randint(0, 359) + 0.1]) for _n in range(2))

        def inside(value):
            if value is None:
                return False
            if low is not None and high is not None and low > high:
                return value >= low or value <= high
            return (low is None or value >= low) and (high is None or value <= high)

        where = azimuth_condition("AZ", low, high, rules, types)
        if low is None and high is None:
            assert where == ""
            continue
        asked = {i for (i,) in db.execute(f"SELECT I FROM t WHERE {where} AND 1=1")}
        shown = {i for i, a in enumerate(images) if inside(corrected(rules, a["AZ"], a.get)[0])}
        assert asked == shown, (rules, low, high, where)
        found += len(shown)
    assert found > 1000


def test_the_map_says_where_the_direction_is_from_or_why_not():
    assert bearing_up("look", Directions(toward=210, toward_from="adjusted")) == (30, "設定で補正したカタログの方位角")
    assert "カタログの方位角は設定により不使用" in bearing_up("look", Directions(not_used=True))[1]
    assert "カタログの方位角・画像のメタデータになし" in bearing_up("look", Directions())[1]
