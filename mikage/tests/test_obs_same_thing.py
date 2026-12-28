"""One 対象物 stays one (想定外データの優先度 高, tsudo 2026-12-24): names written another way, the same name under another
大分類, a kind of another 大分類, a name another thing has, the same thing twice on an image."""
from dataclasses import replace

import pytest

from mikage.core.esri import EsriClient
from mikage.core.gpkg import open_local
from mikage.core.obs.book import FormValues, ObservationBook, ObservedImage, Prefs
from mikage.core.obs.model import observation_store_of
from mikage.core.obs.same_thing import SAID, SPLIT, WHOLE, Identified, name_key, same_writing, spellings
from mikage.core.obs.stores import EsriObservationStore, LocalAreaStore, LocalObservationStore, LocalTaxonomyStore
from mikage.core.obs.taxonomy import Taxon
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.obs_classes import vocabulary_with
from mikage.tests.test_obs import ALL, DATES, URL, day, obs

TAXA = [Taxon(["船舶"], name_label="艦名"), Taxon(["船舶", "護衛艦"]), Taxon(["船舶", "貨物船"]), Taxon(["航空機"], name_label="機番"),
        Taxon(["航空機", "輸送機"]), Taxon(["車両"])]
SHIP, PLANE = "船舶 > 護衛艦", "航空機 > 輸送機"


def test_a_name_written_another_way():
    assert name_key("ＤＤＨ－１８３") == name_key("ddh 183") == name_key("DDHー183") == name_key("DDH183") == "ddh183"
    for a, b, same in (("DDH-183", "ＤＤＨ　１８３", True), ("DDH-183", "DDH-184", False), ("いずも", "いずも ", True), ("カード", "カド", False),
                       ("DDH-183 いずも", "DDH183 いずも", True), ("5-123", "5123", True), ("5-123", "51-23", False), ("-", "ー", False),
                       ("", "", True), ("", "-", False)):
        assert same_writing(a, b) is same, (a, b)
    ways = spellings("ddh183")
    assert ways[0] == "ddh183" and {"DDH-183", "ＤＤＨ－１８３", "DDH 183", "ddh-183"} <= set(ways) and len(ways) <= 40
    assert spellings("いずも") == ("いずも",)


def book_of(store, db, said):
    b = ObservationBook(store, LocalAreaStore(db, "ローカル"), LocalTaxonomyStore(db, "ローカル"), vocabulary_with(),
                        observer=lambda: "田中", prefs=Prefs(), say=said.append)
    b.said = said
    b.reload()
    assert b.set_taxonomy(TAXA)
    b.set_open_images([ObservedImage(f"d{i}", f"d{i}.tif", day(i), [139.6, 35.5, 139.8, 35.7], f"L{i}") for i in (1, 2, 3)], "L1")
    return b


@pytest.fixture
def book(tmp_path):
    db = open_local(str(tmp_path / "o.gpkg"))
    yield book_of(LocalObservationStore(db), db, [])
    db.close()


def on(book, n):
    assert book.go_to(f"d{n}")
    return book


def kept(book, *rows):
    book.store.save([obs(**{"object_name": r.get("object_id"), "kind": SHIP, **r}) for r in rows])
    book.reload()


class TestNames:
    def test_written_another_way_it_is_the_same_thing(self, book):
        a = on(book, 1).add(139.7, 35.6, object="DDH-183", kind=SHIP)
        for n, name in ((2, "ＤＤＨ－１８３"), (3, "ddh 183")):
            o = on(book, n).add(139.7, 35.6, object=name, kind=SHIP)
            assert (o.object_id, o.object_name) == (a.object_id, "DDH-183")
        # Said to be another one: a thing of its own, and its own name leads to it from then on.
        b = on(book, 1).submit(139.71, 35.6, FormValues(object="DDH 183", kind=SHIP, apart=SAID))
        assert b.object_id != a.object_id and b.object_name == "DDH 183"
        assert book.flow_by_name("DDH 183", SHIP).object_id == b.object_id and book.flow_by_name("ddh183", SHIP).object_id == a.object_id

    def test_the_same_name_under_another_top_class_is_another_thing(self, book):
        ship = on(book, 1).add(139.7, 35.6, object="5123", kind=SHIP)
        plane = on(book, 2).add(139.7, 35.6, object="5123", kind=PLANE)
        assert plane.object_id != ship.object_id and plane.object_name == "5123"
        assert on(book, 3).add(139.7, 35.6, object="5123", kind="航空機").object_id == plane.object_id
        # Both on one image: neither is the other a second time.
        assert on(book, 1).add(139.71, 35.6, object="5123", kind=PLANE).object_id == plane.object_id

    def test_a_shared_store_is_asked_for_the_other_ways_too(self, tmp_path):
        fake = FakeEsri()
        fake.add_layer(URL, FakeLayer({n: DATES.get(n, "esriFieldTypeString") for n in [*ALL, "UPDATED_BY"]}))
        store = EsriObservationStore(observation_store_of({"url": URL}, [], 0), EsriClient(fake))
        store.save([obs(id="far", image_id="f", image_time=day(2), object_id="K", object_name="DDH-184", kind=SHIP, lon=10.0, lat=10.0),
                    obs(id="fly", image_id="f", image_time=day(2), object_id="P", object_name="DDH-184", kind=PLANE, lon=10.0, lat=10.0)])
        db = open_local(str(tmp_path / "o.gpkg"))
        book = book_of(store, db, [])
        assert book.records == []
        o = book.add(139.7, 35.6, object="ddh184", kind=SHIP)
        assert (o.object_id, o.object_name) == ("K", "DDH-184")
        db.close()

    def test_a_name_changed_on_one_record_is_the_things(self, book):
        kept(book, *(dict(id=i, object_id="A", object_name="あおば", image_id=f"d{n}", image_time=day(n)) for n, i in enumerate("abc", 1)))
        o = on(book, 1).submit(139.7, 35.6, FormValues(object="いずも", kind=SHIP), editing=book.record("a"))
        assert o.object_id == "A" and {r.object_name for r in book.records} == {"いずも"}
        assert book.said[-1] == "いずもを更新。対象物のほかの記録 2 件の名前も変更"
        # A script too; not one another thing has.
        assert book.update("b", object_name="かが") and {r.object_name for r in book.records} == {"かが"}
        kept(book, dict(id="z", object_id="Z", object_name="ひゅうが"))
        assert book.update("b", object_name="ひゅうが") is None and "ほかの対象物" in book.status
        # Typed in the form, the name of another thing: this record is that one's, the rest stay.
        o = on(book, 2).submit(139.7, 35.6, FormValues(object="ひゅうが", kind=SHIP), editing=book.record("b"))
        assert o.object_id == "Z" and book.record("a").object_name == "かが"

    def test_a_name_another_thing_has_is_asked_about(self, book):
        kept(book, dict(id="a", object_id="A", object_name="あおば"), dict(id="k", object_id="K", object_name="DDH-184"),
             dict(id="p", object_id="P", object_name="5123", kind=PLANE))
        assert not book.rename("A", "ddh 184") and book.record("a").object_name == "あおば"
        assert book.status == "「DDH-184」はほかの対象物（船舶 > 護衛艦・記録 1 件）の名前。同じ対象物なら統合する"
        assert book.who_has("A", "ddh 184").object_id == "K" and book.who_has("A", "5123") is None
        assert book.who_has("A", "5123", PLANE).object_id == "P"
        assert book.rename("A", "ddh 184", apart=True) and book.record("a").object_name == "ddh 184"
        # Its own name written another way: no question.
        assert book.rename("A", "ＤＤＨ－１８４", apart=False) is False
        assert book.rename("P", "5-123") and book.record("p").object_name == "5-123"


CARGO = "船舶 > 貨物船"


def names(book):
    return {o.id: (o.object_name, o.kind, book.class_names.thing(o)) for o in book.living()}


class TestClassChosenAgain:
    """tsudo 2026-12-28: 「モノを選び直しても、オブジェクトタイトルは変わらない」."""

    def rows(self, book, name="貨物船", kind=CARGO):
        kept(book, *(dict(id=i, object_id="A", object_name=name, kind=kind, image_id=f"d{n}", image_time=day(n)) for n, i in enumerate("ab", 1)))
        return on(book, 2).record("a"), book.record("b")

    def test_the_name_given_after_the_class_follows_it(self, book):
        _, b = self.rows(book)
        # The name as the form had it, or left out; on this record alone (the other is of the class it was read as).
        for said in ("貨物船", ""):
            book.submit(139.7, 35.6, FormValues(object=said, kind=SHIP), editing=book.record("b"))
            assert names(book) == {"a": ("貨物船", CARGO, "貨物船"), "b": ("護衛艦", SHIP, "護衛艦")}
            assert book.said[-1] == "護衛艦を更新"
            book.submit(139.7, 35.6, FormValues(object="護衛艦", kind=CARGO), editing=book.record("b"))
            assert names(book)["b"] == ("貨物船", CARGO, "貨物船")
        # A script, 一括編集, 同定 (every record of the thing).
        assert book.update("b", kind=SHIP).object_name == "護衛艦" and names(book)["a"][0] == "貨物船"
        book.update_many(["b"], kind=CARGO)
        assert names(book)["b"][0] == "貨物船"
        book.update_many(["b"], kind="航空機", across=WHOLE)
        assert {n for n, _k, _t in names(book).values()} == {"航空機"}
        assert book.rename("A", "航空機", SHIP) and {n for n, _k, _t in names(book).values()} == {"護衛艦"}

    def test_a_name_of_its_own_stays(self, book):
        _, b = self.rows(book, "あおば")
        book.submit(139.7, 35.6, FormValues(object="あおば", kind=SHIP), editing=b)
        assert names(book)["b"] == ("あおば", SHIP, "護衛艦(あおば)")
        assert book.update("b", kind=CARGO).object_name == "あおば"
        book.update_many(["b"], kind=SHIP)
        assert book.rename("A", "あおば", CARGO) and {n for n, _k, _t in names(book).values()} == {"あおば"}
        # Typed over with its class's name: taken off, each record's class's.
        book.update("b", kind=SHIP)
        book.submit(139.7, 35.6, FormValues(object="護衛艦", kind=SHIP), editing=book.record("b"))
        assert names(book) == {"a": ("貨物船", CARGO, "貨物船"), "b": ("護衛艦", SHIP, "護衛艦")}

    def test_one_left_after_another_class_before_follows_it_too(self, book):
        """Recorded before 2026-12-28: a 護衛艦 still called 「貨物船」, which is no individual's name."""
        kept(book, dict(id="a", object_id="A", object_name="貨物船", kind=SHIP, image_id="d1"), dict(id="x", object_id="X", object_name="護衛艦", kind=CARGO))
        on(book, 1).submit(139.7, 35.6, FormValues(object="貨物船", kind=CARGO), editing=book.record("a"))
        book.submit(139.7, 35.6, FormValues(object="貨物船", kind="船舶"), editing=book.record("a"))
        assert names(book)["a"] == ("船舶", "船舶", "船舶")
        book.submit(139.7, 35.6, FormValues(object="船舶", kind=SHIP), editing=book.record("a"))
        assert names(book)["a"][0] == "護衛艦" and book.record("a").object_id == "A"  # (not the 貨物船 still called so)

    def test_carried_over_with_another_class(self, book):
        kept(book, dict(id="a", object_id="A", object_name="貨物船", kind=CARGO, image_id="d1", image_time=day(1), activity="停泊"))
        a = on(book, 2).record("a")
        o = book.submit(139.7, 35.6, FormValues(object="貨物船", kind=SHIP), source=a)
        assert (o.object_id, o.object_name, o.kind) == ("A", "護衛艦", SHIP) and book.record("a") == a and not book.carried()
        assert on(book, 3).carry("A", kind=CARGO).object_name == "貨物船"
        # 消失 with it too.
        book.store.save([replace(o, deleted_at=1)])
        book.reload()
        gone = on(book, 2).submit(139.7, 35.6, FormValues(object="貨物船", kind=SHIP), present=False, source=book.record("a"))
        assert (gone.object_id, gone.object_name, gone.present) == ("A", "護衛艦", False)


class TestIndividualOfAThingCarriedOver:
    """tsudo 2026-12-28: 「継続を押さずにものを直した場合でも継続されてものが変わるようにして」."""

    def thing(self, book, name, *more):
        kept(book, dict(id="a", object_id="A", object_name=name, kind=SHIP, image_id="d1", image_time=day(1)), *more)
        return on(book, 2).record("a")

    def test_a_thing_without_a_name_is_that_one(self, book):
        a, said = self.thing(book, "護衛艦"), FormValues(object="いずも", kind=SHIP)
        assert book.form_identified("d2", said, None, a) is None and book.touches_rest(said, None, a)
        o = book.submit(139.7, 35.6, said, source=a)
        assert o.object_id == "A" and {r.object_name for r in book.records} == {"いずも"} and not book.carried()
        assert book.said[-1] == "いずもを記録。対象物のほかの記録 1 件の名前も変更"

    def test_one_with_a_name_is_asked_about(self, book):
        a, said = self.thing(book, "かが"), FormValues(object="いずも", kind=SHIP)
        assert book.form_identified("d2", said, None, a) == Identified("かが", "いずも", 1, 0)
        # Its own name written another way, one of another 大分類, a class's: nothing to ask.
        for v in (FormValues(object="か が", kind=SHIP), FormValues(object="5123", kind=PLANE), FormValues(object="護衛艦", kind=SHIP)):
            assert book.form_identified("d2", v, None, a) is None
        # Another one there now (what is done when nobody is asked): the one before is still to be judged.
        o = book.submit(139.7, 35.6, said, source=a)
        assert o.object_id != "A" and book.record("a").object_name == "かが" and [c.source.id for c in book.carried()] == ["a"]
        # The same one, named wrong before.
        o = on(book, 3).submit(139.7, 35.6, FormValues(object="ひゅうが", kind=SHIP, across=WHOLE), source=a)
        assert o.object_id == "A" and book.record("a").object_name == "ひゅうが"

    def test_one_recorded_elsewhere_is_asked_about(self, book):
        a = self.thing(book, "護衛艦", dict(id="k", object_id="K", object_name="DDH-184", kind=SHIP, image_id="d9", image_time=day(9)))
        said = FormValues(object="ddh184", kind=SHIP)
        assert book.form_identified("d2", said, None, a) == Identified("護衛艦", "DDH-184", 1, 1)
        o = book.submit(139.7, 35.6, replace(said, across=WHOLE), source=a)
        assert {(r.object_id, r.object_name) for r in book.records} == {("K", "DDH-184")} and o.object_id == "K" and not book.carried()
        assert book.said[-1] == "DDH-184を記録。1 件の記録を「DDH-184」に統合"

    def test_two_seen_at_once_are_two(self, book):
        a = self.thing(book, "護衛艦", dict(id="k", object_id="K", object_name="かが", kind=SHIP, image_id="d1", image_time=day(1)))
        said = FormValues(object="かが", kind=SHIP)
        assert book.form_identified("d2", said, None, a) is None
        assert book.submit(139.7, 35.6, said, source=a).object_id == "K" and book.record("a").object_id == "A"


class TestOneTopClass:
    def rows(self, book):
        kept(book, *(dict(id=i, object_id="A", object_name="5123", image_id=f"d{n}", image_time=day(n)) for n, i in enumerate("abc", 1)))

    def test_the_form(self, book):
        self.rows(book)
        a, plane = on(book, 1).record("a"), FormValues(object="5123", kind=PLANE)
        assert book.submit(139.7, 35.6, plane, editing=a) is None and book.record("a").kind == SHIP and book.drafts() == []
        assert book.status == ("「5123」のほかの記録 2 件は「船舶」。対象物のすべての記録を「航空機」にするか、別の対象物に分けるかを選択")
        across = book.form_across(plane, a, None)
        assert (across.name, across.was, across.rest) == ("5123", "船舶", 2)
        # Within its 大分類, and the name of another thing: no question.
        assert book.form_across(FormValues(object="5123", kind="船舶 > 貨物船"), a, None) is None
        o = book.submit(139.7, 35.6, FormValues(object="5123", kind=PLANE, across=SPLIT), editing=a)
        assert o.object_id != "A" and (o.object_name, o.kind) == ("5123", PLANE) and book.record("b").kind == SHIP
        o = on(book, 2).submit(139.7, 35.6, FormValues(object="5123", kind=PLANE, across=WHOLE), editing=book.record("b"))
        assert o.object_id == "A" and [(book.record(i).kind, book.record(i).read_kind) for i in "bc"] == [(PLANE, PLANE), (PLANE, SHIP)]
        assert "対象物のほかの記録 1 件の種別も変更" in book.said[-1]

    def test_carried_over(self, book):
        kept(book, dict(id="a", object_id="A", object_name="5123", image_id="d1", image_time=day(1)))
        a = on(book, 2).record("a")
        assert book.submit(139.7, 35.6, FormValues(object="5123", kind=PLANE), source=a) is None
        assert book.carry("A", kind=PLANE) is None and "選択" in book.status
        o = book.submit(139.7, 35.6, FormValues(object="5123", kind=PLANE, across=SPLIT), source=a)
        assert o.object_id != "A" and o.object_name == "5123"
        o = on(book, 3).submit(139.7, 35.6, FormValues(object="5123", kind=PLANE, across=WHOLE), source=a)
        assert o.object_id == "A" and book.record("a").kind == PLANE

    def test_a_thing_named_after_its_class_is_named_after_the_new_one(self, book):
        kept(book, *(dict(id=i, object_id="A", object_name="護衛艦", image_id=f"d{n}", image_time=day(n)) for n, i in enumerate("ab", 1)))
        o = on(book, 1).submit(139.7, 35.6, FormValues(object="護衛艦", kind="車両", across=SPLIT), editing=book.record("a"))
        assert (o.object_name, book.record("b").object_name) == ("車両", "護衛艦")

    def test_several_at_once(self, book):
        self.rows(book)
        out = book.update_many(["a", "b"], kind=PLANE)
        assert not out.saved and out.failed == 2 and [(x.name, x.rest) for x in out.across] == [("5123", 1)] and "分けるかを選択" in out.text()
        out = book.update_many(["a", "b"], kind=PLANE, across=SPLIT)
        assert len({book.record(i).object_id for i in "ab"}) == 1 and book.record("a").object_id != "A" and len(out.saved) == 2
        assert book.record("c").kind == SHIP
        self.rows(book)
        out = book.update_many(["a"], kind=PLANE, across=WHOLE)
        assert out.rest == 2 and {o.kind for o in book.records if o.object_id == "A"} == {PLANE}
        # Every record of the thing chosen: nothing to ask.
        self.rows(book)
        assert not book.update_many(["a", "b", "c"], kind=PLANE).across

    def test_a_script_says_which(self, book):
        self.rows(book)
        assert book.update("a", kind=PLANE) is None and "選択" in book.status
        assert book.update("a", kind=PLANE, across=SPLIT).object_id != "A"
        assert book.update("b", kind=PLANE, across=WHOLE).object_id == "A" and book.record("c").kind == PLANE

    def test_things_of_two_top_classes_are_not_merged(self, book):
        kept(book, dict(id="a", object_id="A", object_name="5123"), dict(id="p", object_id="P", object_name="P-1", kind=PLANE, image_id="d2"),
             dict(id="x", object_id="X", object_name="X", kind="", image_id="d3"))
        assert not book.merge("A", "P") and book.record("a").object_id == "A"
        assert book.status == "大分類が違う対象物は統合不可（「5123」は船舶、「P-1」は航空機）。先に種別を直す"
        # One without a class (an older record) can be.
        assert book.merge("X", "P") and book.record("x").kind == PLANE


class TestOnceAnImage:
    def test_a_second_record_is_asked_about(self, book):
        a = on(book, 1).add(139.7, 35.6, object="いずも", kind=SHIP)
        again = FormValues(object="いずも", kind=SHIP, activity="停泊")
        assert book.form_twice("d1", again, None, None).id == a.id and book.form_twice("d2", again, None, None) is None
        assert book.submit(139.71, 35.6, again) is None and book.drafts() == [] and len(book.living()) == 1
        assert book.submit(139.71, 35.6, FormValues(object="いずも", kind=SHIP, twice=SAID)).object_id == a.object_id
        assert book.form_twice("d1", FormValues(object="いずも", kind=SHIP), a, None) is None  # the record itself changed

    def test_the_present_record_updated_with_what_is_typed(self, book):
        a = on(book, 1).submit(139.7, 35.6, FormValues(object="いずも", kind=SHIP, note="前の備考", length="248"))
        over = book.typed_over(a, FormValues(object="ｲｽﾞﾓ", kind="船舶", activity="航行"))
        o = book.submit(139.71, 35.61, over, editing=a)
        assert (o.id, o.object_name, o.kind, o.activity, o.note, o.length, o.lon) == (a.id, "いずも", SHIP, "航行", "前の備考", 248, 139.71)

    def test_several_at_once(self, book):
        class E:
            def __init__(self, name, lon, kind=SHIP):
                self.lon, self.lat, self.object, self.kind = lon, 35.6, name, kind
                self.activity = self.confidence = self.note = ""
                self.length = self.heading = self.width = None

        on(book, 1).add(139.7, 35.6, object="いずも", kind=SHIP)
        saved = book.add_many([E("いずも", 139.71), E("かが", 139.72), E("ｶｶﾞ", 139.73), E("かが", 139.74), E("5", 139.75, PLANE), E("5", 139.75)])
        assert [(o.object_name, o.kind) for o in saved] == [("かが", SHIP), ("ｶｶﾞ", SHIP), ("5", PLANE), ("5", SHIP)]
        assert book.said[-1] == "4 件を記録。この画像に記録済みの対象物 2 件は除く"

    def test_a_deleted_record_does_not_come_back_beside_the_new_one(self, book):
        a = on(book, 1).add(139.7, 35.6, object="いずも", kind=SHIP)
        b = on(book, 2).add(139.7, 35.6, object="いずも", kind=SHIP)
        book.remove([a, b])
        gone = [book.record(i) for i in (a.id, b.id)]
        # Made again (its thing's, as 継続 makes it).
        book.store.save([obs(id="again", object_id=a.object_id, object_name="いずも", kind=SHIP, image_id="d1", image_time=day(1),
                             created_at=gone[0].deleted_at + 60_000)])
        book.reload()
        assert book.restore(gone)
        assert book.record(a.id).deleted_at is not None and book.record(b.id).deleted_at is None
        assert "今の記録がある 1 件は復元せず" in book.status
        assert not book.restore([book.record(a.id)])
        # That one deleted too: both chosen, the later one comes back; the first alone does.
        book.store.save([replace(book.record("again"), deleted_at=gone[0].deleted_at + 120_000)])
        book.reload()
        assert [o.id for o in book.restorable([book.record(a.id), book.record("again")])] == ["again"]
        assert book.restore([book.record(a.id)])

    def test_two_kept_side_by_side_come_back(self, book):
        a = on(book, 1).add(139.7, 35.6, object="いずも", kind=SHIP)
        b = book.submit(139.71, 35.6, FormValues(object="いずも", kind=SHIP, twice=SAID))
        for gone in ([a], [b], [a, b]):
            book.remove(gone)
            assert book.restore([book.record(o.id) for o in gone]) and len(book.living()) == 2
