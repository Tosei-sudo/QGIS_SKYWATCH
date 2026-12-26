"""長さからの候補 (core/obs/size_match.py): classes and known individuals by a measured length against 全長."""
import pytest

from mikage.core.obs.model import vocabulary_of
from mikage.core.obs.size_match import candidate_text, size_candidates, spec_number
from mikage.core.obs.thing_title import OWN_NAMES
from mikage.core.obs.taxonomy import Member, Taxon


def taxa():
    return [
        Taxon(["船舶"], specs=None),
        Taxon(["船舶", "護衛艦"], specs={"全長": "150"}),
        Taxon(["船舶", "護衛艦", "いずも型"], specs={"全長": "248", "全幅": "38"}, members=["いずも", "かが"]),
        Taxon(["船舶", "護衛艦", "ひゅうが型"], specs={"全長": "197", "全幅": "33"}),
        Taxon(["船舶", "護衛艦", "あきづき型"]),  # inherits 150: the parent stands for it
        Taxon(["船舶", "補給艦", "ましゅう型"], specs={"全長": "221", "全幅": "27"}),
        Taxon(["船舶", "輸送艦", "おおすみ型"], specs={"全長": "178", "全幅": "25.8"}),
        # No class length: the individuals' own, the same for two sisters, another for one.
        Taxon(["船舶", "潜水艦", "そうりゅう型"], members=["そうりゅう", "うんりゅう", "おうりゅう"],
              member_info={"そうりゅう": Member("そうりゅう", {"全長": "84"}), "うんりゅう": Member("うんりゅう", {"全長": "84"}),
                           "おうりゅう": Member("おうりゅう", {"全長": "84.5"})}),
        Taxon(["航空機", "輸送機", "C-2"], specs={"全長": "43.9", "全幅": "44.4"}),
        Taxon(["航空機", "哨戒機", "P-1"], specs={"全長": "38", "全幅": "35.4"}),
    ]


def names(found):
    return [OWN_NAMES.candidate(c) for c in found]


def test_reads_the_number_a_specification_says():
    assert spec_number("248") == 248
    assert spec_number("約 248 m") == 248
    assert spec_number("２４８．５") == 248.5
    assert spec_number("1,200") == 1200
    assert spec_number("") is None and spec_number(None) is None and spec_number("不明") is None and spec_number("0") is None


def test_offers_the_classes_near_the_length_nearest_first_at_most_three():
    found = size_candidates(taxa(), 245)
    assert names(found) == ["いずも型"]
    c = found[0]
    assert c.kind == "船舶 > 護衛艦 > いずも型" and c.member == "" and c.length == 248 and c.width == 38
    assert c.gap == pytest.approx(-3 / 248)
    assert candidate_text(c) == "いずも型 248 m（−1%）"
    # 200 m: ひゅうが型 (+2%), ましゅう型 (−10%), おおすみ型 (+12%: out at ±10%).
    assert names(size_candidates(taxa(), 200)) == ["ひゅうが型", "ましゅう型"]
    assert names(size_candidates(taxa(), 200, tolerance=15)) == ["ひゅうが型", "ましゅう型", "おおすみ型"]
    assert len(size_candidates(taxa(), 200, tolerance=100)) == 3
    assert size_candidates(taxa(), 200, tolerance=100, limit=5)[3:]
    # Nothing near, no length.
    assert size_candidates(taxa(), 500) == [] and size_candidates(taxa(), None) == [] and size_candidates(taxa(), 0) == []


def test_a_class_inheriting_its_parents_length_is_offered_as_the_parent():
    assert names(size_candidates(taxa(), 152)) == ["護衛艦"]


def test_the_width_measured_orders_them_never_leaves_one_out():
    # 40.5 m long: P-1 (38 m) is nearer than C-2 (43.9 m).
    assert names(size_candidates(taxa(), 40.5)) == ["P-1", "C-2"]
    # 44 m wide: C-2's 全幅 44.4 m, not P-1's 35.4 m: C-2 first, P-1 still offered.
    assert names(size_candidates(taxa(), 40.5, 44)) == ["C-2", "P-1"]


def test_only_under_the_top_class_chosen():
    assert names(size_candidates(taxa(), 40, root="航空機")) == ["P-1", "C-2"]
    assert size_candidates(taxa(), 40, root="船舶") == []


def test_individuals_with_their_own_length_sisters_alike_as_their_class():
    # そうりゅう and うんりゅう 84 m (the class says none): the class, once, for them; おうりゅう 84.5 m on its own.
    found = size_candidates(taxa(), 84)
    assert [(OWN_NAMES.candidate(c), c.members) for c in found] == [("そうりゅう型", ["そうりゅう", "うんりゅう"]), ("おうりゅう", [])]
    assert found[1].kind == "船舶 > 潜水艦 > そうりゅう型" and found[1].member == "おうりゅう"


def test_an_individual_longer_than_its_class_is_offered_by_name():
    t = taxa()
    t[2] = Taxon(["船舶", "護衛艦", "いずも型"], specs={"全長": "248", "全幅": "38"}, members=["いずも", "かが"],
                 member_info={"かが": Member("かが", {"全長": "250"}), "いずも": Member("いずも", {"全長": "248"})})
    found = size_candidates(t, 250)
    # かが's own 250 m first; いずも (the class's 248 m) is the class.
    assert [(OWN_NAMES.candidate(c), c.member) for c in found] == [("かが", "かが"), ("いずも型", "")]
    assert found[0].width == 38


def test_the_filter_leaves_out_what_it_does_not_keep():
    kept = []

    def keep(path, member):
        kept.append((tuple(path), member))
        return member != "おうりゅう" and path[-1] != "P-1"
    assert names(size_candidates(taxa(), 84, keep=keep)) == ["そうりゅう型"]
    assert (("船舶", "潜水艦", "そうりゅう型"), "おうりゅう") in kept
    assert names(size_candidates(taxa(), 40, keep=keep)) == ["C-2"]


def test_the_tolerance_is_set_in_the_vocabulary():
    problems = []
    assert vocabulary_of({}, problems).length_tolerance == 10
    assert vocabulary_of({"lengthTolerance": 15}, problems).length_tolerance == 15
    assert problems == []
    assert vocabulary_of({"lengthTolerance": 0}, problems).length_tolerance == 10
    assert problems == ["observationVocabulary.lengthTolerance は 0 より大きく 100 以下の数（%）で指定"]
