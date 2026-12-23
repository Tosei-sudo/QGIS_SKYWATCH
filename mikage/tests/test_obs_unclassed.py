"""分類の必須化 (tsudo 2026-12-24 「分類の選択は必須に」): a record is of a class of the classification; those kept before without
one are listed thing by thing (「分類なしの記録」), with the class or the 対象物 what is known of them points to."""
import pytest

from mikage.core.esri import EsriClient
from mikage.core.gpkg import open_local
from mikage.core.obs.book import FormValues, ObservationBook, ObservedImage, Prefs
from mikage.core.obs.kind_gate import CHOOSE, kind_problem, settled_kind
from mikage.core.obs.scope import RecordQuery, written_condition
from mikage.core.obs.model import observation_store_of
from mikage.core.obs.stores import EsriObservationStore, LocalAreaStore, LocalObservationStore, LocalTaxonomyStore
from mikage.core.obs.taxonomy import Taxon
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.obs_classes import vocabulary_with
from mikage.tests.test_obs import ALL, DATES, URL, day, obs

TAXA = [Taxon(["船舶"]), Taxon(["船舶", "護衛艦"], members=["いずも"], name_label="艦名"), Taxon(["船舶", "貨物船"], specs={"別名": "cargo"}),
        Taxon(["車両"]), Taxon(["車両", "トラック"]), Taxon(["航空機"]), Taxon(["航空機", "輸送機"]), Taxon(["航空機", "無人機", "輸送機"])]


def test_a_kind_is_a_class_of_the_classification():
    assert kind_problem("船舶", TAXA) == "" and kind_problem("船舶 > 護衛艦", TAXA) == ""
    assert kind_problem("", TAXA) == CHOOSE and kind_problem(" > ", TAXA) == CHOOSE
    assert kind_problem("謎", TAXA) == "「謎」は分類体系にない。分類を選択"
    # Typed short: the one class it can mean (width and case aside), its other name too; two of the name are asked.
    assert [settled_kind(k, TAXA) for k in ("護衛艦", "ﾄﾗｯｸ", "CARGO", "船舶>護衛艦", "謎")] == [
        "船舶 > 護衛艦", "車両 > トラック", "船舶 > 貨物船", "船舶 > 護衛艦", "謎"]
    assert settled_kind("輸送機", TAXA) == "輸送機"
    assert kind_problem("輸送機", TAXA) == "「輸送機」にあたる分類が 2 つ（航空機 > 輸送機、航空機 > 無人機 > 輸送機）。どれかを選択"
    # An individual's name is no class.
    assert kind_problem("いずも", TAXA) == "「いずも」は分類体系にない。分類を選択"
    # The classification not known: only that one is said.
    assert kind_problem("謎", None) == "" and kind_problem("", None) == CHOOSE


@pytest.fixture
def book(tmp_path):
    db = open_local(str(tmp_path / "o.gpkg"))
    said: list[str] = []
    b = ObservationBook(LocalObservationStore(db), LocalAreaStore(db, "ローカル"), LocalTaxonomyStore(db, "ローカル"), vocabulary_with(),
                        observer=lambda: "田中", prefs=Prefs(), say=said.append)
    b.said = said
    b.reload()
    assert b.set_taxonomy(TAXA)
    b.set_open_images([ObservedImage(f"d{i}", f"d{i}.tif", day(i), [139.6, 35.5, 139.8, 35.7], f"L{i}") for i in (1, 2, 3)], "L1")
    yield b
    db.close()


def kept(book, *rows):
    """Records as an older version (or another tool) kept them."""
    book.store.save([obs(**r) for r in rows])
    book.reload()


class TestTheWaysIn:
    def test_the_form_a_script_and_the_sample(self, book):
        assert book.submit(139.7, 35.6, FormValues(object="いずも")) is None and book.said[-1] == CHOOSE
        assert book.submit(139.7, 35.6, FormValues(object="A", kind="謎")) is None and book.drafts() == []
        assert book.add(139.7, 35.6, object="A") is None and book.records == []
        ship = book.submit(139.7, 35.6, FormValues(object="A", kind="護衛艦"))
        assert ship.kind == "船舶 > 護衛艦"
        assert book.submit(139.71, 35.6, FormValues(object="B", kind="船舶")).kind == "船舶"
        # The kind changed to none, or to no class: refused; the rest of the record is still changed.
        assert book.submit(ship.lon, ship.lat, FormValues(object="A", kind=""), editing=ship) is None
        assert book.update_many([ship.id], kind="謎").failed == 1 and book.record(ship.id).kind == "船舶 > 護衛艦"
        assert not book.rename(ship.object_id, "A", "謎") and book.said[-1] == "「謎」は分類体系にない。分類を選択"

    def test_a_record_kept_without_a_class_is_changed_but_not_carried_over(self, book):
        kept(book, dict(id="a", object_id="A", object_name="古い船", kind="", image_id="d1", image_name="d1.tif", image_time=day(1)),
             dict(id="b", object_id="B", object_name="船舶", kind="船舶", image_id="d1", image_name="d1.tif", image_time=day(1), lon=139.72),
             dict(id="c", object_id="C", object_name="短い", kind="護衛艦", image_id="d1", image_name="d1.tif", image_time=day(1), lon=139.74))
        assert book.move("a", 139.701, 35.6) is not None and book.record("a").kind == ""
        book.step(1)
        assert book.carry("A") is None and book.said[-1] == f"古い船: {CHOOSE}"
        # All the others; the one typed short of the class it means.
        made = book.carry_all()
        assert sorted((o.object_id, o.kind) for o in made) == [("B", "船舶"), ("C", "船舶 > 護衛艦")]
        assert book.said[-1] == "2 の対象物を継続として記録（分類なしの 1 件を除く）"
        assert book.carry_all() == [] and book.said[-1] == "継続・消失は分類なしの 1 件だけ。フォームで開いて分類を選択"
        # A class said with it: carried over.
        assert book.carry("A", kind="船舶").kind == "船舶"

    def test_a_kind_used_by_a_record_does_not_come_into_the_classification(self, book):
        kept(book, dict(id="a", kind="手入力の種別", image_id="d1"))
        assert "手入力の種別" in [t.path[0] for t in book.taxonomy()] and "手入力の種別" not in [t.path[0] for t in book.offered_taxonomy()]
        assert book.add_class(["船舶", "潜水艦"]) and book.update_class(["車両"], name="車")
        assert "手入力の種別" not in [t.path[0] for t in book.kept_taxonomy()]
        # Edited itself: taken in then.
        assert book.update_class(["手入力の種別"], name="その他の船", parent=["船舶"]) == ["船舶", "その他の船"]
        assert book.record("a").kind == "船舶 > その他の船" and "その他の船" in [t.path[-1] for t in book.kept_taxonomy()]

    def test_a_top_class_with_records_goes_only_with_a_class_for_them(self, book):
        a = book.submit(139.7, 35.6, FormValues(kind="車両 > トラック"))
        assert book.class_records(["車両"]) == 1
        assert not book.remove_class(["車両"]) and book.said[-1] == "大分類「車両」には記録がある。記録の移し先の分類を選択してから削除"
        assert not book.remove_class(["車両"], into=["車両", "トラック"]) and not book.remove_class(["車両"], into=["謎"])
        assert book.remove_class(["車両"], into=["船舶"]) and book.record(a.id).kind == "船舶"
        assert book.said[-1] == "分類「車両」を削除（記録 1 件は「船舶」に）"
        # Without records: as before.
        assert book.remove_class(["航空機"])


def _old(book):
    """「いずも」 recorded without a class twice (two things), once with one; others with this and that."""
    one = dict(image_id="d1", image_name="d1.tif", image_time=day(1))
    two = dict(image_id="d2", image_name="d2.tif", image_time=day(2))
    kept(book, dict(id="i1", object_id="I1", object_name="いずも", kind="", **one), dict(id="i2", object_id="I2", object_name="いずも", kind="", **two),
         dict(id="i3", object_id="I3", object_name="いずも", kind="船舶 > 護衛艦", **two),
         dict(id="t1", object_id="T1", object_name="トラック", kind="", **one), dict(id="s1", object_id="S1", object_name="甲", kind="護衛艦", **one),
         dict(id="m1", object_id="M1", object_name="乙", kind="船舶 > 貨物船", **two), dict(id="m2", object_id="M1", object_name="乙", kind="", **one),
         dict(id="x1", object_id="X1", object_name="丙", kind="手入力", **one), dict(id="z1", object_id="Z1", object_name="丁", kind="船舶", **one))


class TestTheList:
    def test_the_things_without_a_class_and_what_they_may_be(self, book):
        _old(book)
        got = {t.object_id: (t.kinds, t.records, t.candidate) for t in book.unclassed_things()}
        assert got == {
            "I1": (("",), 1, "「いずも」（船舶 > 護衛艦）に統合"),
            # On the image the other is on too: not the same ship recorded twice by itself; its class only.
            "I2": (("",), 1, "船舶 > 護衛艦（既知の個体）"),
            "T1": (("",), 1, "車両 > トラック（名前と同じ分類）"),
            "S1": (("護衛艦",), 1, "船舶 > 護衛艦（種別の書き方）"),
            "M1": (("",), 1, "船舶 > 貨物船（この対象物のほかの記録）"),
            "X1": (("手入力",), 1, ""),
        }

    def test_a_class_chosen_is_set_on_all_the_records_of_the_things(self, book):
        _old(book)
        assert book.class_things({"X1": "謎"}) is None and book.said[-1] == "「謎」は分類体系にない。分類を選択"
        assert book.class_things({"X1": "船舶", "M1": "船舶 > 護衛艦"}) == 3
        assert book.said[-1] == "2 の対象物の分類を設定（記録 3 件）"
        assert {o.id: (o.kind, o.read_kind) for o in book.records if o.object_id in ("X1", "M1")} == {
            "x1": ("船舶", "手入力"), "m1": ("船舶 > 護衛艦", "船舶 > 貨物船"), "m2": ("船舶 > 護衛艦", "船舶 > 護衛艦")}
        assert {t.object_id for t in book.unclassed_things()} == {"I1", "I2", "T1", "S1"}

    def test_the_candidates_taken(self, book):
        _old(book)
        assert book.take_candidates([t for t in book.unclassed_things() if t.candidate]) == (4, 1)
        assert book.said[-1] == "4 の対象物の分類を設定、1 の対象物を統合"
        assert {o.id: (o.object_id, o.kind) for o in book.records if o.object_name == "いずも"} == {
            "i1": ("I3", "船舶 > 護衛艦"), "i2": ("I2", "船舶 > 護衛艦"), "i3": ("I3", "船舶 > 護衛艦")}
        assert [t.object_id for t in book.unclassed_things()] == ["X1"]


def test_the_condition_of_kinds_written_so():
    assert written_condition("KIND", ["", "手入力", "it's"]) == "(KIND IS NULL OR KIND = '' OR KIND IN ('手入力','it''s'))"
    query = RecordQuery(written=("", "手入力"))
    assert not query.everything() and query.wheres({"kind": "KIND"}, {"KIND": ""}) == ["(KIND IS NULL OR KIND = '' OR KIND IN ('手入力'))"]
    assert query.matches(obs(kind="")) and query.matches(obs(kind="手入力")) and not query.matches(obs(kind="船舶"))


def test_a_shared_store_is_asked_for_those_records_only(book):
    fake = FakeEsri()
    fake.add_layer(URL, FakeLayer({n: DATES.get(n, "esriFieldTypeString") for n in ALL + ["CONFIDENCE", "UPDATED_BY", "RECORDED_BY"]}))
    store = EsriObservationStore(observation_store_of({"url": URL}, [], 0), EsriClient(fake))
    store.save([obs(id="a", object_id="A", object_name="いずも", kind=""), obs(id="b", object_id="B", object_name="いずも", kind="船舶 > 護衛艦", image_id="d2"),
                obs(id="c", object_id="C", object_name="丙", kind="手入力"), obs(id="d", object_id="D", object_name="丁", kind="船舶"),
                obs(id="e", object_id="E", object_name="戊", kind="", deleted_at=day(21))])
    shared = ObservationBook(EsriObservationStore(store.config, EsriClient(fake)), book.area_store, book.taxonomy_store, vocabulary_with(),
                             observer=lambda: "田中", prefs=Prefs(), say=book.said.append)
    shared.reload()
    assert sorted(shared.store.written_kinds()) == ["", "手入力", "船舶", "船舶 > 護衛艦"]
    del fake.asked[:]
    got = {t.object_id: t.candidate for t in shared.unclassed_things()}
    assert got == {"A": "「いずも」（船舶 > 護衛艦）に統合", "C": ""}
    # Never every record; 丁 and the deleted one not read.
    assert not any(f.get("where") == "1=1" and f.get("outFields") == "*" for u, f in fake.asked if u.endswith("/query"))
    assert "d" not in {o.id for o in shared.records} and "e" not in {o.id for o in shared.records}
    assert shared.take_candidates(shared.unclassed_things()[:1]) == (0, 1)
    assert {o.id: (o.object_id, o.kind) for o in store.load() if o.object_name == "いずも"} == {"a": ("B", "船舶 > 護衛艦"), "b": ("B", "船舶 > 護衛艦")}
