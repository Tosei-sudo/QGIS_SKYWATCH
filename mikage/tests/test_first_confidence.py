"""確度の初期値 (`defaultConfidence`, tsudo 2026-12-25): the settings, for everyone or by the kind of the image's sensor."""
import pytest

from mikage.core.config import parse_config
from mikage.core.gpkg import open_local
from mikage.core.obs.book import ObservationBook
from mikage.core.obs.first_confidence import FirstConfidence, first_confidence_of
from mikage.core.obs.setup import store_vocabulary
from mikage.core.obs.stores import LocalAreaStore, LocalObservationStore, LocalTaxonomyStore
from mikage.core.training.masters import with_production

STORE = "https://x/FeatureServer/0"


def read(vocabulary=None, store=None, **extra):
    value = dict(extra)
    if vocabulary is not None:
        value["observationVocabulary"] = vocabulary
    if store is not None:
        value["observationStores"] = [{"url": STORE, **store}]
    config, problems = parse_config(value)
    of = store_vocabulary(config.observation_stores[0], config.observation_vocabulary) if store is not None else config.observation_vocabulary
    return config, of.first_confidence, problems


def test_none_unless_given():
    _c, first, problems = read()
    assert problems == [] and first == FirstConfidence() and not first.by_kind
    assert [first.of(k) for k in ("", "光学", "SAR")] == [None] * 3


def test_one_level_for_every_image():
    _c, first, problems = read({"defaultConfidence": " 推定 "})
    assert problems == [] and not first.by_kind and [first.of(k) for k in ("", "光学", "SAR")] == ["推定"] * 3


def test_a_level_by_the_kind_of_sensor():
    # The kinds' names as satelliteKinds writes them (full-width, small letters read too); * the others and those not known.
    _c, first, problems = read({"defaultConfidence": {"光学": "確定", "ｓａｒ": "推定", "*": "不明"}})
    assert problems == [] and first.by_kind and first.kinds == {"光学": "確定", "SAR": "推定"}
    assert [first.of(k) for k in ("光学", "SAR", "IR", "")] == ["確定", "推定", "不明", "不明"]
    # Without *: not said (None). '' : 確度なし for that kind.
    _c, first, problems = read({"defaultConfidence": {"SAR": "推定"}})
    assert problems == [] and [first.of(k) for k in ("光学", "SAR", "")] == [None, "推定", None]
    _c, first, problems = read({"defaultConfidence": {"SAR": "", "*": "推定"}})
    assert problems == [] and [first.of(k) for k in ("光学", "SAR", "")] == ["推定", "", "推定"]
    assert read({"defaultConfidence": {"SAR": ""}})[1].by_kind  # 確度なし there, the others not said
    # The same for all: nothing to read of the image.
    assert not read({"defaultConfidence": {"SAR": "推定", "*": "推定"}})[1].by_kind
    # The settings' own kinds.
    _c, first, problems = read({"defaultConfidence": {"熱赤外": "不明"}}, satelliteKinds=["光学", "SAR", "熱赤外"])
    assert problems == [] and first.of("熱赤外") == "不明"


def test_what_cannot_be_used_is_said():
    _c, first, problems = read({"defaultConfidence": "たぶん"})
    assert first == FirstConfidence() and problems == ["observationVocabulary.defaultConfidence の「たぶん」は確度（confidences）になし（確定・推定・不明）"]
    _c, first, problems = read({"defaultConfidence": {"レーザー": "推定", "SAR": "たぶん", "光学": "確定", "IR": 1}})
    assert first == FirstConfidence(None, {"光学": "確定"})
    assert problems == [
        "observationVocabulary.defaultConfidence の「IR」は確度の名前（文字列）で指定",
        "observationVocabulary.defaultConfidence の「レーザー」は衛星の種別（satelliteKinds）になし（光学・SAR・IR。ほかは *）",
        "observationVocabulary.defaultConfidence の「たぶん」は確度（confidences）になし（確定・推定・不明）",
    ]
    problems = []
    assert first_confidence_of(["推定"], problems, "x") is None and len(problems) == 1 and problems[0].startswith("x は確度の名前か")


def test_a_store_has_its_own_or_the_vocabularys():
    assert read({"defaultConfidence": "推定"}, {})[1].of() == "推定"
    assert read({"defaultConfidence": "推定"}, {"defaultConfidence": {"SAR": "不明"}})[1] == FirstConfidence(None, {"SAR": "不明"})
    assert read({"defaultConfidence": "推定"}, {"defaultConfidence": ""})[1].of() == ""
    # Of the store's own levels.
    own = {"confidences": ["確実", "可能性大"]}
    _c, first, problems = read(None, {**own, "defaultConfidence": "可能性大"})
    assert problems == [] and first.of() == "可能性大"
    _c, first, problems = read(None, {**own, "defaultConfidence": "推定"})
    assert first.of() is None and problems == ["observationStores[0].defaultConfidence の「推定」は確度（confidences）になし（確実・可能性大）"]
    # The vocabulary's may be a level only a store has.
    assert read({"defaultConfidence": "可能性大"}, own)[2] == []


def test_the_book_offers_it_only_when_its_store_has_the_level(tmp_path):
    def book(vocabulary, store):
        config, _first, problems = read(vocabulary, store)
        assert problems == []
        db = open_local(str(tmp_path / "local.gpkg"))
        return ObservationBook(LocalObservationStore(db), LocalAreaStore(db, "x"), LocalTaxonomyStore(db, "x"),
                               store_vocabulary(config.observation_stores[0], config.observation_vocabulary))

    b = book({"defaultConfidence": {"SAR": "推定", "*": "確定"}}, {})
    assert [b.first_confidence(k) for k in ("SAR", "光学", "")] == ["推定", "確定", "確定"]
    # The vocabulary's, in a store with levels of its own.
    assert book({"defaultConfidence": "推定"}, {"confidences": ["確実", "可能性大"]}).first_confidence() is None
    assert book({"defaultConfidence": "推定"}, {"confidences": ["確実", "推定"]}).first_confidence() == "推定"
    assert book({"defaultConfidence": ""}, {}).first_confidence() == "" and book({}, {}).first_confidence() is None
    # Scripts and imports say their own: a record made without the form is not given it.
    assert b.last.confidence == ""


@pytest.mark.parametrize("where", ["observationVocabulary", "store"])
def test_the_practice_takes_the_productions(where):
    first = {"SAR": "推定"}
    production = {"observationStores": [{"url": STORE}]}
    if where == "store":
        production["observationStores"][0]["defaultConfidence"] = first
    else:
        production["observationVocabulary"] = {"defaultConfidence": first}
    practice = {"observationStores": [{"url": "https://practice/FeatureServer/0", "defaultConfidence": "不明"}]}
    value, taken = with_production(practice, production, ["taxonomy"], "/x/config.json", "/tmp/out")
    assert taken == ["taxonomy"]
    got = value["observationVocabulary"] if where == "observationVocabulary" else value["observationStores"][0]
    assert got["defaultConfidence"] == first and ("defaultConfidence" in value["observationStores"][0]) == (where == "store")
