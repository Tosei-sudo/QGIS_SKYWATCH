"""手元用ダッシュボードの入力部品「観測記録の直し」 (core/dash_inputs/obs_edit.py): what may be set, and the save through the book."""
from __future__ import annotations

from dataclasses import replace

import pytest

from mikage.core.dash_inputs import obs_edit as part
from mikage.core.esri import EsriClient
from mikage.core.gpkg import open_local
from mikage.core.obs.book import ObservationBook, ObservedImage, Prefs
from mikage.core.obs.model import ObservationVocabulary, observation_store_of
from mikage.core.obs.stores import EsriObservationStore, LocalAreaStore, LocalTaxonomyStore
from mikage.core.dash_inputs.common import InputError
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.fake_input_env import FakeInputEnv
from mikage.tests.obs_classes import offer
from mikage.tests.test_obs import ALL, DATES, URL, day, obs


def test_what_may_be_set():
    assert part.change_of({"set": {"kind": " 船舶 > 護衛艦 ", "quantity": "3", "note": "x", "activity": None}}) == \
        {"kind": "船舶 > 護衛艦", "quantity": 3, "note": "x"}
    assert part.change_of({"set": {"note": ""}}) == {"note": ""}
    for bad, why in (({}, "変える項目なし"), ({"set": {}}, "変える項目なし"), ({"set": {"quantity": 0}}, "1 以上の整数"),
                     ({"set": {"quantity": 1.5}}, "1 以上の整数"), ({"set": {"kind": ""}}, "種別を選択"), ({"set": {"name": " "}}, "個体"),
                     ({"set": {"note": 3}}, "文字でない")):
        with pytest.raises(part.ObsEditError, match=why):
            part.change_of(bad)
    with pytest.raises(part.ObsEditError, match="表・地図"):
        part._ids({"ids": []})


def ask_of(book, features=None):
    """MIKAGE's 観測記録 (its book over a shared layer), without QGIS: the dock's queue runs the work at once."""
    env = FakeInputEnv(book=book, features=features)
    return env, env.ask(day(30))


@pytest.fixture
def shared(tmp_path):
    fake = FakeEsri()
    fake.add_layer(URL, FakeLayer({n: DATES.get(n, "esriFieldTypeString") for n in ALL + ["CONFIDENCE", "UPDATED_BY"]}))
    config = observation_store_of({"url": URL}, [], 0)
    store, theirs = EsriObservationStore(config, EsriClient(fake)), EsriObservationStore(config, EsriClient(fake))
    store.save([obs(id="a", object_id="A"), obs(id="b", object_id="A", image_id="img2"), obs(id="c", object_id="C", present=False, activity="")])
    db = open_local(str(tmp_path / "o.gpkg"))
    said: list = []
    book = ObservationBook(store, LocalAreaStore(db, "x"), LocalTaxonomyStore(db, "x"), ObservationVocabulary(), observer=lambda: "田中",
                           prefs=Prefs(), say=said.append)
    book.set_open_images([ObservedImage("other", "other.tif", day(1), None, "L1")], "L1")
    yield book, theirs, said
    db.close()


def test_records_and_save(shared):
    book, theirs, _said = shared
    env, ask = ask_of(book)
    s = part.state(ask)
    assert s["store"] == book.store.label and s["confidences"] == ["確定", "推定", "不明"]
    # Records not around the image open: read from the layer by id.
    got = part.ROUTES[("POST", "/records")](ask, {"ids": ["a", "c", "zz"], "kind": "船舶 > 護衛艦"})
    assert [r["id"] for r in got["records"]] == ["a", "c"] and got["missing"] == 1 and got["things"] == 2
    assert set(got["activities"]) == {"船舶", "船舶 > 護衛艦"}
    out = part.ROUTES[("POST", "/save")](ask, {"ids": ["a", "c"], "set": {"activity": "航行", "confidence": "確定", "note": "直した"}})
    assert env.runs[-1] == ("観測記録の直し（ダッシュボード）", False) and out["saved"] == 2 and out["wrote"] == [URL]
    assert env.changes == [("obs_edit", ["img"])]
    assert "消失の 1 件は活動なしのまま" in out["said"]
    server = {o.id: o for o in theirs.load()}
    assert (server["a"].activity, server["a"].confidence, server["a"].note, server["a"].updated_by) == ("航行", "確定", "直した", "田中")
    assert (server["c"].activity, server["c"].note) == ("", "直した")


def test_only_a_class_of_the_classification(shared):
    """分類の必須化 (2026-12-24): a kind that is none is refused, nothing written; one typed short is written out."""
    book, theirs, _said = shared
    offer(book, "船舶 > 護衛艦")
    _env, ask = ask_of(book)
    with pytest.raises(part.ObsEditError, match="「潜水艦」は分類体系にない"):
        part.ROUTES[("POST", "/save")](ask, {"ids": ["a"], "set": {"kind": "潜水艦", "note": "x"}})
    assert next(o for o in theirs.load() if o.id == "a").note == ""
    part.ROUTES[("POST", "/save")](ask, {"ids": ["a"], "set": {"kind": "護衛艦"}})
    assert next(o for o in theirs.load() if o.id == "a").kind == "船舶 > 護衛艦"


def test_the_individual_of_one_thing(shared):
    book, theirs, _said = shared
    _env, ask = ask_of(book)
    with pytest.raises(part.ObsEditError, match="1 つの対象物"):
        part.ROUTES[("POST", "/save")](ask, {"ids": ["a", "c"], "set": {"name": "いずも"}})
    out = part.ROUTES[("POST", "/save")](ask, {"ids": ["a"], "set": {"name": "いずも"}})
    assert out["said"].startswith("対象物の個体を「いずも」に")
    # Every record of the thing (the 同定 of MIKAGE's 名前の変更).
    assert {o.id: o.object_name for o in theirs.load()} == {"a": "いずも", "b": "いずも", "c": "船舶-1"}


def test_someone_elses_change_is_kept(shared):
    """The records are read again just before they are changed: someone else's change since the page read them stays."""
    book, theirs, _said = shared
    _env, ask = ask_of(book)
    part.ROUTES[("POST", "/records")](ask, {"ids": ["a"]})
    a = next(o for o in theirs.load() if o.id == "a")
    theirs.save([replace(a, note="ほかの人", updated_at=day(25))])
    # Read again just before the change: only what the page changes is written, the other's 備考 stays.
    part.ROUTES[("POST", "/save")](ask, {"ids": ["a"], "set": {"confidence": "推定"}})
    a = next(o for o in theirs.load() if o.id == "a")
    assert (a.note, a.confidence) == ("ほかの人", "推定")
    with pytest.raises(InputError, match="観測記録の直しは担当「観測記録の担当」"):
        part.state(ask_of(book, features=set())[1])
    with pytest.raises(InputError, match="観測記録の保存先が未選択"):
        part.state(ask_of(None)[1])
