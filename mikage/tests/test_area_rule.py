"""
画像の評価に出す地域の基準 (tsudo, 2026-12-24: 「画像の評価に出す関心地域、基準って決められないんだっけ
種別が〇〇とか」): `imageReviews.areas` of the settings file, and the named areas over an image by it.
"""
from __future__ import annotations

import pytest

from mikage.core.area_rule import _USE_WORDS, AreaRule, area_rule_of, areas_in, areas_outside
from mikage.core.config import parse_config
from mikage.core.esri import EsriClient, EsriError
from mikage.core.named_areas import OrgArea, area_use_of, settings_for
from mikage.tests.fake_esri import FakeEsri, FakeLayer

REVIEWS = "https://x/arcgis/rest/services/Work/FeatureServer/2"
AREAS = "https://x/arcgis/rest/services/Alerts/FeatureServer/1"
CATEGORIES = "https://x/arcgis/rest/services/Alerts/FeatureServer/4"
S = "esriFieldTypeString"
FOOTPRINT = [[[139.6, 35.5], [139.8, 35.5], [139.8, 35.7], [139.6, 35.7], [139.6, 35.5]]]
SQUARE = {"rings": [[[139.62, 35.62], [139.66, 35.62], [139.66, 35.66], [139.62, 35.66], [139.62, 35.62]]]}
ROWS = [  # (name, KIND, AREA_USE, CATEGORY_ID)
    ("横須賀市", "市町村", None, None), ("横須賀港", "港", "両方", "PORT"), ("長浦港", "港", "関心地域", "PORT-NAVAL"),
    ("追浜の桟橋", "施設", "AOI", "PIER"), ("久里浜港", "港", "地名", "port"),
]


def _config(areas, kinds=("市町村", "港", "施設"), named=True):
    return {"imageReviews": {"url": REVIEWS, **({"areas": areas} if areas is not None else {})},
            **({"namedAreas": {"url": AREAS, "categories": CATEGORIES, "kinds": list(kinds)}} if named else {})}


def _setup(areas, types=None):
    fake = FakeEsri()
    layer = fake.add_layer(AREAS, FakeLayer(types or {"NAME": S, "KIND": S, "NAMED_AREA_ID": S, "AREA_USE": S, "CATEGORY_ID": S},
                                            "esriGeometryPolygon"))
    for i, (name, kind, use, category) in enumerate(ROWS):
        layer.add({"NAME": name, "KIND": kind, "NAMED_AREA_ID": f"NA-{i:06d}", "AREA_USE": use, "CATEGORY_ID": category}, SQUARE)
    table = fake.add_layer(CATEGORIES, FakeLayer({"CATEGORY_ID": S, "CATEGORY_NAME": S, "PARENT_ID": S}, ""))
    for cid, name, parent in (("PORT", "港湾", None), ("PORT-NAVAL", "軍港", "PORT"), ("PIER", "桟橋", None)):
        table.add({"CATEGORY_ID": cid, "CATEGORY_NAME": name, "PARENT_ID": parent})
    config, problems = parse_config(_config(areas))
    assert problems == []
    return fake, EsriClient(fake), settings_for(config), config.image_reviews.areas


def _names(listed):
    return [a.name for a, _rings in listed.found]


def test_the_setting():
    config, problems = parse_config(_config({"kinds": ["港", " 施設 ", "港"], "uses": "関心地域", "categories": ["PORT"]}))
    assert problems == [] and config.image_reviews.areas == AreaRule(("港", "施設"), ("関心地域",), ("PORT",))
    assert config.image_reviews.url == REVIEWS and config.image_reviews.fields["rating"] == "RATING"
    # Without it, or with nothing in it: every area as before.
    for areas in (None, {}, {"kinds": []}):
        config, problems = parse_config(_config(areas))
        assert problems == [] and config.image_reviews.areas is None
    assert parse_config({"imageReviews": REVIEWS})[0].image_reviews.areas is None


@pytest.mark.parametrize("areas, said", (
    (["港"], "imageReviews.areas は {"),
    ({"kind": ["港"]}, "imageReviews.areas.kind は使用不可のキー（kinds・uses・categories）"),
    ({"kinds": ["港", ""]}, "imageReviews.areas.kinds は種類の配列"),
    ({"kinds": 3}, "imageReviews.areas.kinds は種類の配列"),
    ({"uses": ["関心地域", "AOI"]}, "imageReviews.areas.uses は 地名・関心地域・両方 から指定（AOI は不可）"),
    ({"kinds": ["湊"]}, "imageReviews.areas.kinds の「湊」は namedAreas.kinds にない種類"),
))
def test_what_is_wrong_is_said(areas, said):
    _config_read, problems = parse_config(_config(areas))
    assert len(problems) == 1 and problems[0].startswith(said), problems


def test_the_kinds_are_checked_only_against_a_list_there_is():
    assert parse_config(_config({"kinds": ["湊"]}, kinds=()))[1] == []
    _read, problems = parse_config(_config({"kinds": ["港"]}, named=False))
    assert problems == ["imageReviews.areas は地名の表（namedAreas）といっしょに指定"]
    assert area_rule_of(False, "x", problems := []) is None and problems == []


@pytest.mark.parametrize("areas, listed, others", (
    ({"kinds": ["港"]}, ["横須賀港", "長浦港", "久里浜港"], ["横須賀市", "追浜の桟橋"]),
    ({"uses": ["関心地域", "両方"]}, ["横須賀港", "長浦港", "追浜の桟橋"], ["横須賀市", "久里浜港"]),
    ({"uses": ["地名"]}, ["横須賀市", "久里浜港"], ["横須賀港", "長浦港", "追浜の桟橋"]),  # (an empty 用途 is a place name)
    ({"categories": ["PORT"]}, ["横須賀港", "長浦港", "久里浜港"], ["横須賀市", "追浜の桟橋"]),  # (those under it, a–z either case)
    ({"kinds": ["港", "施設"], "uses": ["関心地域"]}, ["長浦港", "追浜の桟橋"], ["横須賀市", "横須賀港", "久里浜港"]),
))
def test_the_areas_of_the_rule_and_the_others(areas, listed, others):
    _fake, client, named, rule = _setup(areas)
    assert _names(areas_in(client, named, FOOTPRINT, rule)) == listed
    assert _names(areas_outside(client, named, FOOTPRINT, rule)) == others


def test_the_server_leaves_out_the_others():
    """A wide image shows thousands of place names: the most read at once are of the rule."""
    fake, client, named, rule = _setup({"kinds": ["港"], "uses": ["関心地域", "両方"], "categories": ["PORT"]})
    asked = areas_in(client, named, FOOTPRINT, rule)
    assert asked.text == "種類 港、用途 関心地域・両方、カテゴリー 港湾" and not asked.more
    where = next(form["where"] for url, form in reversed(fake.asked) if url == f"{AREAS}/query")
    assert "KIND IN ('港')" in where and "UPPER(CATEGORY_ID) IN ('PORT', 'PORT-NAVAL')" in where and "UPPER(AREA_USE) IN (" in where
    # The words asked for are those read as that 用途.
    assert all(area_use_of(w) == use for use, words in _USE_WORDS.items() for w in words)


def test_without_a_rule_every_area_and_the_same_question_as_before():
    fake, client, named, _rule = _setup({"kinds": ["港"]})
    listed = areas_in(client, named, FOOTPRINT)
    assert _names(listed) == [r[0] for r in ROWS] and listed.text == ""
    assert [form["where"] for url, form in fake.asked if url == f"{AREAS}/query"] == ["1=1"]


def test_a_layer_without_the_attribute_is_said():
    _fake, client, named, rule = _setup({"kinds": ["港"]}, types={"NAME": S, "NAMED_AREA_ID": S})
    with pytest.raises(EsriError, match="基準の項目なし（管理者に連絡: KIND）"):
        areas_in(client, named, FOOTPRINT, rule)


def test_takes_by_its_own_categories():
    rule = AreaRule(categories=("PORT",))
    assert rule.takes(OrgArea(category="port")) and not rule.takes(OrgArea(category="PORT-NAVAL")) and not rule.takes(OrgArea())
