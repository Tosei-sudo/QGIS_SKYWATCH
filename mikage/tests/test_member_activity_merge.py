"""個体の統合・活動の統合 worked out (core/obs/member_merge.py, activity_merge.py), no server asked."""
from __future__ import annotations

import pytest

from mikage.core.obs.activities import joined_words
from mikage.core.obs.activity_merge import ActivityShift, merged_later, plan_words
from mikage.core.obs.candidates import KindCandidate
from mikage.core.obs.class_ids import ClassIndex, ClassMark, MemberIds, plan_sync
from mikage.core.obs.class_merge import RecordReturn, rows_of, shifted, taxa_of
from mikage.core.obs.former_names import FormerNames, MemberPair, NamePair, ThingPair, WordPair, pairs_of
from mikage.core.obs.member_merge import MemberShift, individuals_of, plan_members, plan_things
from mikage.core.obs.taxonomy import Member, SpecField, Taxon, kind_of

SHIP, CARGO, BOX = "船舶", "船舶 > 貨物船", "船舶 > コンテナ船"


def taxa() -> list[Taxon]:
    return [
        Taxon(["船舶"], id="s", activities=["停止: 停泊", "錨泊", "移動: 航行", "入航", "入港"]),
        Taxon(["船舶", "貨物船"], id="c", activities=["入航", "荷役"], members=["あさひ丸", "ＡＢＣ丸"],
              member_info={"あさひ丸": Member("あさひ丸", id="m1", specs={"全長": "120", "別名": "旭"}, note="一つ目"), "ＡＢＣ丸": Member("ＡＢＣ丸", id="m3")}),
        Taxon(["船舶", "コンテナ船"], id="b", members=["アサヒ丸"], member_info={"アサヒ丸": Member("アサヒ丸", id="m2", specs={"全長": "118", "船籍": "日本"}, note="二つ目")}),
        Taxon(["航空機"], id="a", activities=["駐機", "入航"], members=["JA1"], member_info={"JA1": Member("JA1", id="m9")})]


# ---- 活動 ----------------------------------------------------------------------------------------------------

def test_a_word_goes_to_the_place_of_the_one_kept():
    assert joined_words(["停止: 停泊", "錨泊", "移動: 航行", "入航", "入港"], {"入航"}, "入港") == ["停止: 停泊", "錨泊", "移動: 航行", "入港"]
    # The kept one not there yet: at the first one's place, once; a heading left without words goes.
    assert joined_words(["入航", "荷役", "着岸: 入港中"], {"入航", "入港中"}, "入港") == ["入港", "荷役"]


def test_the_classes_of_one_large_class_only():
    plan = plan_words(taxa(), ["入航"], "入港", "船舶")
    after = {kind_of(t.path): t.activities for t in taxa_of(shifted(rows_of(taxa()), plan.items).rows)}
    assert after == {SHIP: ["停止: 停泊", "錨泊", "移動: 航行", "入港"], CARGO: ["入港", "荷役"], BOX: None, "航空機": ["駐機", "入航"]}
    assert plan.classes == (SHIP, CARGO) and plan.pairs == (WordPair("入航", "入港", "船舶"),)
    assert plan_words(taxa(), ["入航"], "入港").classes == (SHIP, CARGO, "航空機")


@pytest.mark.parametrize("sources, target, root, why", [
    ([], "入港", "", "2 つ以上"), (["入港"], "入港", "", "2 つ以上"), (["入航"], "", "", "2 つ以上"), (["入航"], "入港、停泊", "", "使えない"), (["入航"], "入港", "車両", "ない")])
def test_what_cannot_be_put_together(sources, target, root, why):
    with pytest.raises(ValueError, match=why):
        plan_words(taxa(), sources, target, root)


def test_the_records_and_the_conditions_of_that_large_class():
    s = ActivityShift(ClassIndex(taxa()), ["入航"], "入港", "船舶")
    assert s.of(ClassMark("1", CARGO, activity="入航")) == {"activity": "入港"} and s.of(ClassMark("2", "航空機", activity="入航")) == {}
    assert s.of(ClassMark("3", CARGO, activity="荷役")) == {} and s.query().activities == ("入航",)
    assert s.words(["入航", "入港"], CARGO) == ["入港"] and s.words(["入航"], "航空機") == ["入航"]
    # A condition of any class still holds for the records of the others.
    assert s.words(["入航"], "") == ["入航", "入港"] and s.words(["荷役"], "") == ["荷役"]
    assert ActivityShift(ClassIndex(taxa()), ["入航"], "入港").words(["入航", "荷役"], "") == ["入港", "荷役"]


def test_a_former_word_is_read_as_what_it_became():
    after = taxa_of(shifted(rows_of(taxa()), plan_words(taxa(), ["入航"], "入港", "船舶").items).rows)
    index = ClassIndex(after, FormerNames([(WordPair("入航", "入港", "船舶"),)]))
    assert index.activity("入航", CARGO) == "入港" and index.activity("入航", "航空機") == "入航" and index.activity("荷役", CARGO) == "荷役"
    assert index.activities(["入航"], CARGO) == ["入港"] and index.activities(["入航"], "") == ["入航", "入港"]
    # A word named again is itself; one put with another after goes on; a class renamed since is still its 大分類.
    assert ClassIndex(taxa(), index.former).activity("入航", CARGO) == "入航"
    later = FormerNames([(WordPair("入航", "入港", "船舶"),), (NamePair("船舶", "艦船"),), (WordPair("入港", "着岸"),)])
    now = [Taxon(["艦船"], id="s", activities=["着岸"]), Taxon(["航空機"], id="a")]
    assert ClassIndex(now, later).activity("入航", "艦船") == "着岸" and ClassIndex(now, later).activity("入航", "航空機") == "入航"
    assert later.plus(WordPair("着岸", "接岸")).words[-1] == (WordPair("着岸", "接岸"),) and len(later.changes) == 1
    assert merged_later("入港", "船舶", later.words[1:]) == "着岸" and merged_later("入港", "船舶", []) is None


def test_words_as_kept():
    kept = [WordPair("入航", "入港", "船舶").to_json(), WordPair("入航", "入港").to_json(), {"word": ""}, NamePair("A", "B").to_json()]
    assert kept[0] == {"word": "入航", "to": "入港", "root": "船舶"}
    assert pairs_of(kept) == [WordPair("入航", "入港", "船舶"), WordPair("入航", "入港"), NamePair("A", "B")]


# ---- 個体 ----------------------------------------------------------------------------------------------------

def member(taxa_, i: str) -> tuple[str, Member]:
    return next((kind_of(t.path), t.member(n)) for t in taxa_ for n in t.members or [] if t.member(n).id == i)


def test_an_individual_registered_twice_is_made_one():
    plan = plan_members(taxa(), ["m2"], "m1", fields=[SpecField("全長")])
    assert [(c.label, c.chosen, [(o.id, o.kinds, o.text) for o in c.options]) for c in plan.choices] == [
        ("全長", "m1", [("m1", ("あさひ丸",), "120"), ("m2", ("アサヒ丸",), "118")])]
    after = taxa_of(shifted(rows_of(taxa()), plan.items).rows)
    kind, kept = member(after, "m1")
    assert kind == CARGO and kept.specs == {"全長": "120", "船籍": "日本", "別名": "旭、アサヒ丸"} and kept.note == "一つ目\n二つ目"
    assert [x.id for x in individuals_of(after)] == ["m1", "m3", "m9"]
    other = plan_members(taxa(), ["m2"], "m1", {"m1|spec:全長": "m2"}, keep_names=False)
    kept = member(taxa_of(shifted(rows_of(taxa()), other.items).rows), "m1")[1]
    assert (kept.specs["全長"], kept.specs["別名"]) == ("118", "旭")
    # Taken back: as it was.
    done = shifted(rows_of(after), plan.items, back=True)
    assert [t.to_json() for t in taxa_of(done.rows)] == [t.to_json() for t in taxa()] and done.left == {}


@pytest.mark.parametrize("sources, target, why", [
    (["m1"], "m1", "2 つ以上"), ([], "m1", "2 つ以上"), (["m7"], "m1", "ない"), (["m9"], "m1", "大分類が違う個体は統合不可")])
def test_individuals_that_cannot_be_made_one(sources, target, why):
    with pytest.raises(ValueError, match=why):
        plan_members(taxa(), sources, target)


def shift(things=None) -> MemberShift:
    plan = plan_members(taxa(), ["m2"], "m1")
    return MemberShift(ClassIndex(taxa()), MemberIds(taxa()), plan.kept, plan.gone, things)


def test_its_records_are_the_kept_ones():
    s = shift({"t2": "t1"})
    mine = ClassMark("1", BOX, "b", "アサヒ丸", "m2", BOX, object_id="t2")
    assert s.of(mine) == {"object_id": "t1", "member_id": "m1", "object_name": "あさひ丸", "kind": CARGO, "class_id": "c"}
    # Known only to be a ship then: what it was read as stays. One of a name of its own keeps it; another class said stays.
    assert s.of(ClassMark("2", SHIP, "s", "不審船", "m2", object_id="t9")) == {"member_id": "m1", "kind": CARGO, "class_id": "c", "read_kind": SHIP}
    assert s.of(ClassMark("3", CARGO, "c", "アサヒ丸", "m2", CARGO)) == {"member_id": "m1", "object_name": "あさひ丸"}
    # By the name, without a 個体 ID; the 対象物 of a record of nobody's; another's is left.
    assert s.of(ClassMark("4", BOX, "b", "ｱｻﾋ丸"))["member_id"] == "m1"
    assert s.of(ClassMark("5", BOX, "b", "コンテナ船", object_id="t2")) == {"object_id": "t1"}
    assert s.of(ClassMark("6", CARGO, "c", "ＡＢＣ丸", "m3")) == {} and s.of(ClassMark("7", CARGO, "c", "あさひ丸", "m1")) == {}
    back = RecordReturn(ClassIndex(taxa()))
    before = {k: getattr(mine, k) for k in s.of(mine)}
    assert back.of(ClassMark("1", CARGO, "c", "あさひ丸", "m1", BOX, object_id="t1"), before, s.of(mine)) == before
    assert back.of(ClassMark("1", CARGO, "c", "あさひ丸", "m1", BOX, object_id="t5"), before, s.of(mine)) is None


def test_the_things_of_one_individual_are_one():
    marks = [ClassMark("1", CARGO, "c", "あさひ丸", "m1", object_id="t1", image="I1"), ClassMark("2", CARGO, "c", "あさひ丸", "m1", object_id="t0", image="I2"),
             ClassMark("3", CARGO, "c", "あさひ丸", "m1", object_id="t1", image="I3"),
             *(ClassMark(f"x{n}", BOX, "b", "アサヒ丸", "m2", object_id="t2", image=f"I{n}") for n in range(3, 8)),
             ClassMark("9", BOX, "b", "アサヒ丸", "m2", object_id="t3", image="I9"), ClassMark("10", CARGO, "c", "ＡＢＣ丸", "m3", object_id="t3", image="I8"),
             ClassMark("11", CARGO, "c", "ＡＢＣ丸", "m3", object_id="t4", image="I8")]
    found = plan_things(marks, shift())
    # To the kept one's of the most records; one another individual's records are in too is left, and told.
    assert found.things == {"t0": "t1", "t2": "t1"} and found.mixed == ["アサヒ丸"]
    # On one image twice: it may be two ships after all.
    assert found.twice == {"I3": ["あさひ丸", "アサヒ丸"]}
    # The kept one never recorded: the other's 対象物 stays.
    assert plan_things([m for m in marks if m.object_id == "t2"], shift()).things == {}


MERGED = (MemberPair("m2", "m1", ("アサヒ丸",), BOX), ThingPair("t2", "t1"))


def merged(keep_names: bool = True) -> list[Taxon]:
    return taxa_of(shifted(rows_of(taxa()), plan_members(taxa(), ["m2"], "m1", keep_names=keep_names).items).rows)


def ids(changes, of=None) -> MemberIds:
    return MemberIds(of or merged(), kept={"m1", "m3", "m9"}, former=FormerNames(changes))


def test_a_late_record_of_the_merged_one_is_the_kept_ones():
    known = ids([MERGED])
    late = ClassMark("1", BOX, "b", "アサヒ丸", "m2", object_id="t2")
    assert known.settled(late) == {"member_id": "m1", "object_name": "あさひ丸", "kind": CARGO, "object_id": "t1"}
    # A name of its own and another class said stay; a record of nobody's on its 対象物 goes with it.
    assert known.settled(ClassMark("2", CARGO, "c", "不審船", "m2", object_id="t9")) == {"member_id": "m1"}
    assert known.settled(ClassMark("3", BOX, "b", "コンテナ船", object_id="t2")) == {"object_id": "t1"}
    # By the name alone (a form left open), as long as the kept one goes by it; one of another 大分類 or another individual is not it.
    assert known.settled(ClassMark("4", BOX, object_name="ｱｻﾋ丸")) == {"member_id": "m1", "object_name": "あさひ丸", "kind": CARGO}
    assert known.settled(ClassMark("5", "航空機", object_name="アサヒ丸")) == {} and known.settled(ClassMark("6", CARGO, "c", "ＡＢＣ丸", "m3")) == {}
    assert ids([MERGED], merged(False)).settled(ClassMark("7", BOX, object_name="アサヒ丸")) == {}
    assert ids([MERGED], merged(False)).settled(late)["object_name"] == "あさひ丸"
    assert known.settled(ClassMark("8", CARGO, "c", "アサヒ丸", "m1", object_id="t5")) == {"object_name": "あさひ丸"}
    assert known.find("アサヒ丸", BOX, "m2") == "m1" and known.candidate(KindCandidate(BOX, "b", "アサヒ丸", "m2")) == KindCandidate(CARGO, "", "あさひ丸", "m1")
    # Registered again, or the merge taken back: itself.
    assert MemberIds(taxa(), former=FormerNames([MERGED])).settled(ClassMark("9", BOX, "b", "アサヒ丸", "m2")) == {}
    assert ids([]).settled(late) == {}


def test_individuals_merged_one_after_another():
    then = FormerNames([MERGED, (MemberPair("m1", "m3", ("あさひ丸", "アサヒ丸"), CARGO), ThingPair("t1", "t2"))])
    assert (then.member_now("m2"), then.thing_now("t2"), then.thing_now("t1"), then.thing_now("t7")) == ("m3", "t2", "t2", "t7")
    assert then.members_became(["m3"]) == ["m1", "m2"] and then.things_became(["t2"]) == ["t1"]
    known = MemberIds([Taxon(["船舶", "貨物船"], id="c", members=["ＡＢＣ丸"], member_info={"ＡＢＣ丸": Member("ＡＢＣ丸", id="m3", specs={"別名": "あさひ丸、アサヒ丸"})})],
                      kept={"m3"}, former=then)
    assert known.settled(ClassMark("1", BOX, "b", "アサヒ丸", "m2", object_id="t2")) == {"member_id": "m3", "object_name": "ＡＢＣ丸", "kind": CARGO}
    # A later merge finds the late ones of the merged ones before.
    s = MemberShift(ClassIndex(taxa(), then), known, individuals_of(taxa())[0], [], {"t8": "t2"})
    assert s.who(ClassMark("1", BOX, "b", "アサヒ丸", "m2")) == "" and s.query().objects == ("t8", "t1")


def test_late_records_are_put_right_together():
    plan = plan_sync([ClassMark("1", BOX, "b", "アサヒ丸", "m2", BOX, object_id="t2"), ClassMark("2", CARGO, "c", "あさひ丸", "m1", CARGO, object_id="t1")],
                     merged(), kept_members=["m1", "m3", "m9"], former=FormerNames([MERGED]))
    assert plan.records == {"1": {"kind": CARGO, "class_id": "c", "object_name": "あさひ丸", "member_id": "m1", "object_id": "t1"}}
    assert plan.things == 1 and "統合した個体の名前と対象物をそろえる 1 件" in plan.summary()


def test_individuals_as_kept():
    kept = [p.to_json() for p in MERGED]
    assert kept == [{"member": "m2", "to": "m1", "names": ["アサヒ丸"], "kind": BOX}, {"thing": "t2", "to": "t1"}]
    assert pairs_of([*kept, {"member": "m2"}, {"thing": "", "to": "t1"}, {"member": "m5", "to": "m1", "names": None}, "x"]) == [*MERGED, MemberPair("m5", "m1")]
