"""前の名前の読み替え (core/obs/former_names.py): a class merged, renamed or moved is still found by what it was called."""
from __future__ import annotations

from mikage.core.obs.class_ids import ClassIndex
from mikage.core.obs.former_names import FormerNames, NamePair, pairs_of
from mikage.core.obs.kind_gate import settled_kind
from mikage.core.obs.taxonomy import Taxon

MERGED = (NamePair("船舶 > 貨物", "船舶 > 貨物船", "id-old", "id-new"),)


def test_a_former_name_and_the_classes_below_it_are_read_as_what_they_became():
    former, known = FormerNames([MERGED]), {"船舶", "船舶 > 貨物船", "船舶 > 貨物船 > コンテナ船"}
    assert former.kind_now("船舶 > 貨物", known) == "船舶 > 貨物船"
    assert former.kind_now("船舶>貨物>コンテナ船", known) == "船舶 > 貨物船 > コンテナ船"
    # Not there: left as it was said.
    assert former.kind_now("船舶 > 貨物 > 冷凍船", known) == "船舶 > 貨物 > 冷凍船"
    assert former.kind_now("航空機 > 貨物", known) == "航空機 > 貨物"


def test_the_changes_are_followed_in_order():
    known = {"船舶 > 一般貨物船", "船舶 > 貨物"}
    former = FormerNames([MERGED, (NamePair("船舶 > 貨物船", "船舶 > 一般貨物船"),)])
    assert former.kind_now("船舶 > 貨物船", known) == "船舶 > 一般貨物船"
    # A class made again under a former name is itself.
    assert former.kind_now("船舶 > 貨物", known) == "船舶 > 貨物"
    assert former.kind_now("船舶 > 貨物", {"船舶 > 一般貨物船"}) == "船舶 > 一般貨物船"


def test_there_and_back_again():
    a, b = "船舶 > 貨物", "船舶 > 貨物船"
    former = FormerNames([(NamePair(a, b),), (NamePair(b, a),)])
    assert former.kind_now(b, {a}) == a and former.kind_now(a, {a}) == a
    # Renamed again and again round: it ends.
    assert former.kind_now(a, {"船舶"}) == a


def test_the_last_change_of_a_name_used_twice_counts():
    former = FormerNames([(NamePair("A", "B"),), (NamePair("A", "C"),)])
    assert former.kind_now("A", {"B", "C"}) == "C"


def test_ids():
    former = FormerNames([MERGED, (NamePair("船舶 > 貨物船", "船舶 > 一般貨物船", "id-new", "id-last"),)])
    assert former.id_now("id-old", {"id-last"}) == "id-last"
    assert former.id_now("id-old", {"id-old", "id-last"}) == "id-old"
    assert former.id_now("id-none", {"id-last"}) == "" and former.id_now("", {"id-last"}) == ""
    assert sorted(former.became(["id-last"], {"id-last"})) == ["id-new", "id-old"]


def test_an_index_reads_old_kinds_and_old_ids():
    taxa = [Taxon(["船舶"], id="s"), Taxon(["船舶", "貨物船"], id="id-new")]
    index = ClassIndex(taxa, FormerNames([MERGED]))
    assert index.kind("船舶 > 貨物", "") == "船舶 > 貨物船"
    assert index.kind("何か", "id-old") == "船舶 > 貨物船"
    assert index.kind("", "id-old") == ""
    assert index.class_id("船舶 > 貨物") == "id-new" and index.class_id("船舶 > 客船") == ""
    assert index.below("船舶 > 貨物船") == ["id-new", "id-old"]
    assert ClassIndex(taxa).kind("船舶 > 貨物", "") == "船舶 > 貨物"


def test_a_kind_typed_short_may_be_a_former_name():
    taxa = [Taxon(["船舶"]), Taxon(["船舶", "貨物船"]), Taxon(["航空機"])]
    former = FormerNames([MERGED])
    assert settled_kind("船舶 > 貨物", taxa, former) == "船舶 > 貨物船"
    assert settled_kind("貨物", taxa, former) == "船舶 > 貨物船"
    assert settled_kind("貨物", taxa) == "貨物"
    # A class now called so comes first.
    assert settled_kind("貨物", [*taxa, Taxon(["航空機", "貨物"])], former) == "航空機 > 貨物"


def test_pairs_as_kept():
    kept = [p.to_json() for p in MERGED]
    assert kept == [{"from": "船舶 > 貨物", "to": "船舶 > 貨物船", "fromId": "id-old", "toId": "id-new"}]
    assert tuple(pairs_of(kept)) == MERGED
    assert NamePair("A", "B", "x", "x").to_json() == {"from": "A", "to": "B"}
    assert pairs_of([{"from": "A"}, 3, {"from": "A>B", "to": "C"}]) == [NamePair("A > B", "C")] and pairs_of("x") == []
