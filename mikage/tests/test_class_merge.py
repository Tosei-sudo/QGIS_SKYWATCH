"""分類の統合の計算 (core/obs/class_merge.py): what a merge makes of a classification and of its records, and taking it back."""
from __future__ import annotations

import random

import pytest

from mikage.core.obs.candidates import KindCandidate, candidates_json, candidates_of
from mikage.core.obs.class_ids import ClassIndex, ClassMark
from mikage.core.obs.class_merge import BOTH, RecordReturn, RecordShift, plan_merge, refusal, rows_of, shifted, taxa_of, without
from mikage.core.obs.former_names import FormerNames, NamePair
from mikage.core.obs.taxonomy import Member, SpecField, Taxon, find, kind_of, normalize, path_of, with_ids

A, B = "船舶 > 貨物", "船舶 > 貨物船"


def classes(*said) -> list[Taxon]:
    """Classes of (kind, {what it says}), each with the id of its kind."""
    taxa = normalize(Taxon(path_of(kind), **own) for kind, own in ((s, {}) if isinstance(s, str) else s for s in said))
    for t in taxa:
        t.id = "id " + kind_of(t.path)
        t.member_info = {n: Member(n, **{**{k: getattr(t.member(n), k) for k in ("specs", "photos", "note", "plan", "fields")}, "id": f"m {n}"})
                         for n in t.members or []} or None
    return taxa


def merge(taxa, sources, target, **more):
    return plan_merge(taxa, ["id " + s for s in sources], "id " + target, **more)


def after(taxa, plan) -> list[Taxon]:
    rows = shifted(rows_of(taxa), plan.items, keep_gone=True).rows
    return taxa_of(without(rows, plan.gone)[0])


def kinds(taxa) -> list[str]:
    return [kind_of(t.path) for t in taxa]


def test_a_classification_and_its_rows():
    taxa = classes((A, {"members": ["甲", "乙"], "specs": {"全長": "100"}}), B)
    again = taxa_of(rows_of(taxa))
    assert again == taxa and [t.id for t in again] == [t.id for t in taxa] and again[1].member("甲").id == "m 甲"


def test_the_classes_below_are_made_one_or_move():
    taxa = classes(A, f"{A} > コンテナ船", f"{A} > 冷凍船", B, f"{B} > ｺﾝﾃﾅ船", "船舶 > 客船")
    plan = merge(taxa, [A], B)
    out = after(taxa, plan)
    assert kinds(out) == ["船舶", B, f"{B} > ｺﾝﾃﾅ船", f"{B} > 冷凍船", "船舶 > 客船"]
    assert find(out, path_of(f"{B} > 冷凍船")).id == f"id {A} > 冷凍船" and plan.below == (1, 1)
    # The names it changes: the merged one's, and the one made one with another of the same name written otherwise.
    assert plan.pairs == (NamePair(A, B, f"id {A}", f"id {B}"),
                          NamePair(f"{A} > コンテナ船", f"{B} > ｺﾝﾃﾅ船", f"id {A} > コンテナ船", f"id {B} > ｺﾝﾃﾅ船"))


def test_two_merged_ones_have_a_class_of_one_name_below():
    taxa = classes(A, f"{A} > 冷凍船", "船舶 > 荷物船", "船舶 > 荷物船 > 冷凍船", B)
    out = after(taxa, merge(taxa, [A, "船舶 > 荷物船"], B))
    assert kinds(out) == ["船舶", B, f"{B} > 冷凍船"] and out[2].id == f"id {A} > 冷凍船"


def test_a_class_into_the_one_above_it_and_into_another_large_class():
    taxa = classes(B, f"{B} > コンテナ船", f"{B} > コンテナ船 > 大型", "艦艇", "艦艇 > 補給艦")
    assert kinds(after(taxa, merge(taxa, [f"{B} > コンテナ船"], B))) == ["船舶", B, f"{B} > 大型", "艦艇", "艦艇 > 補給艦"]
    out = after(taxa, merge(taxa, [B, "船舶 > 貨物船 > コンテナ船"], "艦艇 > 補給艦"))
    assert kinds(out) == ["船舶", "艦艇", "艦艇 > 補給艦", "艦艇 > 補給艦 > 大型"]


def test_a_class_that_would_take_a_merged_ones_name_is_told():
    taxa = classes(B, f"{B} > 小型", f"{B} > 小型 > 小型", f"{B} > 大型", f"{B} > 大型 > 小型")
    with pytest.raises(ValueError, match="小型 > 小型」が「船舶 > 貨物船 > 小型」になり"):
        merge(taxa, [f"{B} > 小型"], B)
    with pytest.raises(ValueError, match="先に名前を変更"):
        merge(taxa, [f"{B} > 小型", f"{B} > 大型"], B)


def test_refused():
    taxa = classes(A, f"{A} > コンテナ船", B)
    ids = {k: f"id {k}" for k in kinds(taxa)}
    assert "残せない" in refusal(taxa, [ids[A]], ids[f"{A} > コンテナ船"])
    assert "2 つ以上" in refusal(taxa, [], ids[B]) and "2 つ以上" in refusal(taxa, [ids[B]], ids[B])
    assert "分類体系になし" in refusal(taxa, ["none"], ids[B])
    with pytest.raises(ValueError):
        merge(taxa, [A], f"{A} > コンテナ船")


def test_what_only_one_says_is_kept_and_what_both_say_is_chosen():
    taxa = classes((A, {"specs": {"全長": "100", "幅": "20", "用途": "ばら積み、鉱石"}, "activities": ["停止: 停泊", "錨泊", "移動: 航行"],
                        "photos": ["p1", "p2"], "name_label": "船名"}),
                   (B, {"specs": {"全長": "120", "用途": "ばら積み、雑貨"}, "activities": ["停止: 停泊", "移動: 入港", "荷役"], "photos": ["p2"]}))
    fields = [SpecField("用途", type="list")]
    plan = merge(taxa, [A], B, fields=fields)
    choices = {c.label: c for c in plan.choices}
    assert set(choices) == {"活動", "全長", "用途"}
    assert choices["活動"].both and choices["活動"].chosen == BOTH and choices["活動"].options[0].text == "停止: 停泊／移動: 入港、荷役"
    assert not choices["全長"].both and choices["全長"].chosen == f"id {B}" and [o.text for o in choices["全長"].options] == ["120", "100"]
    kept = find(after(taxa, plan), path_of(B))
    assert kept.specs == {"全長": "120", "幅": "20", "用途": "ばら積み、雑貨、鉱石", "別名": "貨物"}
    assert kept.activities == ["停止: 停泊", "錨泊", "移動: 入港", "荷役", "航行"]
    assert kept.photos == ["p2", "p1"] and kept.name_label == "船名"
    # The merged one's chosen; its name not kept.
    plan = merge(taxa, [A], B, fields=fields, keep_names=False,
                 chosen={choices["全長"].key: f"id {A}", choices["活動"].key: f"id {A}", choices["用途"].key: "none"})
    kept = find(after(taxa, plan), path_of(B))
    assert kept.specs["全長"] == "100" and "別名" not in kept.specs and kept.activities == ["停止: 停泊", "錨泊", "移動: 航行"]


def test_what_the_kept_class_takes_from_above_counts_as_said():
    taxa = classes(("船舶", {"activities": ["停泊", "航行"], "name_label": "船名"}), (A, {"activities": ["停泊", "航行"], "name_label": "船名"}), B)
    plan = merge(taxa, [A], B)
    assert plan.choices == [] and find(after(taxa, plan), path_of(B)).activities is None
    taxa = classes(("船舶", {"activities": ["停泊", "航行"]}), (A, {"activities": ["荷役"]}), B)
    plan = merge(taxa, [A], B)
    assert [c.label for c in plan.choices] == ["活動"] and find(after(taxa, plan), path_of(B)).activities == ["停泊", "航行", "荷役"]
    assert find(after(taxa, merge(taxa, [A], B, chosen={plan.choices[0].key: f"id {B}"})), path_of(B)).activities is None


def test_the_individuals_of_one_name_are_made_one():
    taxa = classes((A, {"members": ["ＡＢＣ丸", "第三丸"], "member_info": {"ＡＢＣ丸": Member("ＡＢＣ丸", specs={"全長": "90", "別名": "旧丸"}, note="改装")}}),
                   (B, {"members": ["abc丸"], "member_info": {"abc丸": Member("abc丸", specs={"別名": "エービーシー丸"}, note="母港は横須賀")}}))
    plan = merge(taxa, [A], B)
    kept = find(after(taxa, plan), path_of(B))
    assert kept.members == ["abc丸", "第三丸"] and plan.individuals == (1, 1) and plan.members == {"m ＡＢＣ丸": "m abc丸"}
    m = kept.member("abc丸")
    assert m.id == "m abc丸" and m.specs == {"全長": "90", "別名": "エービーシー丸、旧丸"} and m.note == "母港は横須賀\n改装"
    assert kept.member("第三丸").id == "m 第三丸"


def _random_taxa(rng) -> list[Taxon]:
    names, said = ["甲", "乙", "丙", "ﾃｲ", "テイ"], []
    for _ in range(rng.randint(3, 14)):
        kind = " > ".join(["根", *rng.choices(names, k=rng.randint(1, 3))])
        own = {}
        if rng.random() < .5:
            own["specs"] = {k: str(rng.randint(1, 3)) for k in rng.sample(["全長", "幅", "別名"], 2)}
        if rng.random() < .4:
            own["activities"] = rng.sample(["停泊", "航行", "荷役"], 2)
        if rng.random() < .4:
            own["members"] = rng.sample(["一号", "１号", "二号", "三号"], 2)
        said.append((kind, own))
    taxa = normalize(Taxon(path_of(k), **own) for k, own in said)
    for n, t in enumerate(taxa):
        t.id = f"c{n}"
        t.member_info = {m: Member(m, id=f"m{n}-{m}") for m in t.members or []} or None
    return taxa


def _said(taxa):
    return sorted((kind_of(t.path), t.id, repr(sorted((t.specs or {}).items())), repr(t.activities), sorted((m, t.member(m).id) for m in t.members or []))
                  for t in taxa)


def test_any_merge_leaves_whole_classes_and_can_be_taken_back():
    rng, done = random.Random(20261230), 0
    for _ in range(400):
        taxa = _random_taxa(rng)
        ids = [t.id for t in taxa]
        if len(ids) < 3:
            continue
        target, *sources = rng.sample(ids, rng.randint(2, min(4, len(ids))))
        if refusal(taxa, sources, target):
            continue
        try:
            plan = plan_merge(taxa, sources, target)
        except ValueError as error:
            assert "先に名前を変更" in str(error)
            continue
        done += 1
        rows = rows_of(taxa)
        half = shifted(rows, plan.items, keep_gone=True).rows
        # Carried on with after a break: the same.
        assert taxa_of(shifted(half, plan.items, keep_gone=True).rows) == taxa_of(half)
        full, stay = without(half, plan.gone)
        assert not stay
        new = taxa_of(full)
        assert len(new) == len(taxa) - len(plan.gone) == len({kind_of(t.path) for t in new})
        assert all(find(new, t.path[:-1]) for t in new if len(t.path) > 1)
        assert {t.member(m).id for t in new for m in t.members or []} == {t.member(m).id for t in taxa for m in t.members or []} - set(plan.members)
        # Every kind is what the pairs say of it.
        index = ClassIndex(new, FormerNames([plan.pairs]))
        by_id = {t.id: kind_of(t.path) for t in new}
        for t in taxa:
            kind = kind_of(t.path)
            assert RecordShift(ClassIndex(taxa), ClassIndex(new), plan.pairs, plan.members).kind(kind) in by_id.values()
            if t.id in plan.gone:
                assert index.of_id(t.id) in by_id.values()
            elif kind not in by_id.values():
                assert index.kind(kind, "") == index.kind(kind, t.id) == by_id[t.id]
        # Taken back, whole and half way.
        for at in (full, half):
            back = shifted(at, plan.items, back=True)
            assert not back.left and _said(taxa_of(back.rows)) == _said(taxa)
    assert done > 150


def test_what_was_changed_since_is_left_when_taken_back():
    taxa = classes((A, {"specs": {"全長": "100"}}), f"{A} > 冷凍船", B)
    plan = merge(taxa, [A], B)
    now = after(taxa, plan)
    find(now, path_of(B)).specs["全長"] = "105"
    now = with_ids(normalize([*now, Taxon(path_of(f"{B} > 冷凍船 > 小型"), id="new")]))
    back = shifted(rows_of(now), plan.items, back=True)
    assert back.left == {f"C:id {B}": ["全長"]}
    out = taxa_of(back.rows)
    assert kinds(out) == ["船舶", A, f"{A} > 冷凍船", f"{A} > 冷凍船 > 小型", B]
    assert find(out, path_of(B)).specs == {"全長": "105"} and find(out, path_of(A)).specs == {"全長": "100"}


def test_taken_back_under_a_parent_renamed_since_or_not_over_another_class():
    taxa = classes(A, B)
    plan = merge(taxa, [A], B)
    now = after(taxa, plan)
    renamed = [Taxon(["艦船", *t.path[1:]], id=t.id) for t in now]
    former = FormerNames([plan.pairs, (NamePair("船舶", "艦船"),)])
    assert kinds(taxa_of(shifted(rows_of(renamed), plan.items, back=True, former=former).rows)) == ["艦船", "艦船 > 貨物", "艦船 > 貨物船"]
    with pytest.raises(ValueError, match="同じ名前"):
        shifted(rows_of(normalize([*now, Taxon(path_of(A), id="other")])), plan.items, back=True)


def test_a_merged_class_somebody_put_another_under_stays():
    taxa = classes(A, B)
    plan = merge(taxa, [A], B)
    rows = shifted(rows_of([*taxa, Taxon(path_of(f"{A} > 新型"), id="new")]), plan.items, keep_gone=True).rows
    out, stay = without(rows, plan.gone)
    assert stay == [A] and kinds(taxa_of(out)) == ["船舶", A, f"{A} > 新型", B]


# ---- the records -----------------------------------------------------------------------------------

def shift_of(taxa, sources, target, former=()):
    plan = merge(taxa, sources, target)
    return RecordShift(ClassIndex(taxa, FormerNames(former)), ClassIndex(after(taxa, plan)), plan.pairs, plan.members)


def test_a_record_of_a_merged_class():
    taxa = classes(A, f"{A} > 冷凍船", B, "船舶 > 客船")
    s = shift_of(taxa, [A], B)
    assert s.of(ClassMark("1", A, f"id {A}", "貨物", "", A)) == {"kind": B, "class_id": f"id {B}", "object_name": "貨物船", "read_kind": B}
    # Of a class below that moves: its id stays; a name of its own too. What was read first is kept.
    assert s.of(ClassMark("2", f"{A} > 冷凍船", f"id {A} > 冷凍船", "ひかり丸", "", "船舶 > 客船")) == {"kind": f"{B} > 冷凍船"}
    assert s.of(ClassMark("3", "船舶 > 客船", "id 船舶 > 客船", "客船", "", A)) == {"read_kind": B}
    # Not about it.
    assert s.of(ClassMark("4", B, f"id {B}", "貨物船", "", B)) == {} and s.of(ClassMark("5", "船舶 > 客船", "", "はやて")) == {}
    # Called after the merged class though of another: that name is no class's any more.
    assert s.of(ClassMark("6", B, f"id {B}", "貨物", "", B)) == {"object_name": "貨物船"}


def test_the_kept_ones_own_records_are_left_as_they_are():
    # (A record without a 分類 ID, called after a class with the name of one that moves in: an ID alone is nothing to write, or to count.)
    taxa = classes(A, f"{A} > コンテナ船", B, f"{B} > コンテナ船")
    s = shift_of(taxa, [A], B)
    assert s.of(ClassMark("1", f"{B} > コンテナ船", "", "コンテナ船")) == {} and s.of(ClassMark("2", B, "", "貨物船")) == {}
    assert s.of(ClassMark("3", f"{A} > コンテナ船", "", "コンテナ船")) == {"kind": f"{B} > コンテナ船", "class_id": f"id {B} > コンテナ船"}


def test_records_kept_without_an_id_or_with_a_name_of_before():
    taxa = classes(A, B)
    s = shift_of(taxa, [A], B, [(NamePair("船舶 > 荷船", A),)])
    assert s.of(ClassMark("1", "船舶>貨物", "")) == {"kind": B, "class_id": f"id {B}"}
    assert s.of(ClassMark("2", "船舶 > 荷船", "", "荷船")) == {"kind": B, "class_id": f"id {B}", "object_name": "貨物船"}
    assert s.of(ClassMark("3", "船舶 > 昔の名前", f"id {A}")) == {"kind": B, "class_id": f"id {B}"}
    # A kind under it that is no class.
    assert s.of(ClassMark("4", f"{A} > 小型", "")) == {"kind": f"{B} > 小型"}


def _candidates(*kinds_):
    return candidates_json(KindCandidate(k, f"id {k}") for k in kinds_)


def test_candidates_made_one_settle_the_record():
    taxa = classes(A, f"{A} > 冷凍船", B, "船舶 > 客船")
    s = shift_of(taxa, [A], B)
    assert s.of(ClassMark("1", "船舶", "id 船舶", "船舶", "", "船舶", _candidates(A, B))) == {
        "kind": B, "class_id": f"id {B}", "read_kind": B, "candidates": "", "object_name": "貨物船"}
    out = s.of(ClassMark("2", "船舶", "id 船舶", "", "", "船舶", _candidates(A, "船舶 > 客船")))
    assert set(out) == {"candidates"} and [(c.kind, c.class_id) for c in candidates_of(out["candidates"])] == [(B, f"id {B}"), ("船舶 > 客船", "id 船舶 > 客船")]
    # Their common class is a deeper one now.
    taxa = classes(A, f"{A} > 冷凍船", B, f"{B} > 油送船")
    out = shift_of(taxa, [A], B).of(ClassMark("3", "船舶", "id 船舶", "", "", "船舶", _candidates(f"{A} > 冷凍船", f"{B} > 油送船")))
    assert out["kind"] == B and len(candidates_of(out["candidates"])) == 2


def test_a_record_of_an_individual_made_one_with_another():
    taxa = classes((A, {"members": ["ＡＢＣ丸"]}), (B, {"members": ["abc丸"]}))
    s = shift_of(taxa, [A], B)
    assert s.of(ClassMark("1", A, f"id {A}", "ＡＢＣ丸", "m ＡＢＣ丸", A))["member_id"] == "m abc丸"


def test_records_taken_back():
    taxa = classes(A, B)
    plan = merge(taxa, [A], B)
    new = after(taxa, plan)
    mark = ClassMark("1", A, f"id {A}", "貨物", "", A)
    changed = RecordShift(ClassIndex(taxa), ClassIndex(new), plan.pairs, plan.members).of(mark)
    before = {k: getattr(mark, k) for k in changed}
    now = ClassMark("1", B, f"id {B}", "貨物船", "", B)
    back = RecordReturn(ClassIndex(taxa))
    assert back.of(now, before, changed) == before
    # Given another class, or a name, since: left.
    assert back.of(ClassMark("1", "船舶", "id 船舶", "貨物船", "", B), before, changed) is None
    assert back.of(ClassMark("1", B, f"id {B}", "ひかり丸", "", B), before, changed) is None
    # Already as it was (taken back half way).
    assert back.of(mark, before, changed) == {}
    # The kept class renamed since: still as the merge left it.
    later = [Taxon(["船舶"], id="id 船舶"), Taxon(["船舶", "一般貨物船"], id=f"id {B}")]
    index = ClassIndex([*later, Taxon(path_of(A), id=f"id {A}")], FormerNames([(NamePair(B, "船舶 > 一般貨物船"),)]))
    renamed = ClassMark("1", "船舶 > 一般貨物船", f"id {B}", "貨物船", "", "船舶 > 一般貨物船")
    assert RecordReturn(index).of(renamed, before, changed) == before
