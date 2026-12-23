"""
点検 (core/obs/self_check.py; tsudo 2026-12-05): what one looks over in one's
own work on an image before its 担当 goes 完了, and the 担当 not closed
(core/obs/assignments.py: open_elsewhere, is_stale).
"""
from itertools import count

from mikage.core.obs.assignments import Assignment, assignment_source_of, is_stale, open_elsewhere
from mikage.core.obs.flows import CarryOver
from mikage.core.obs.model import Observation
from mikage.core.obs.self_check import (
    OVERLAP, TWICE, UNHANDLED, UNKNOWN_KIND, AiMatch, CheckSettings, check_image, check_settings_of,
)
from mikage.core.obs.taxonomy import Taxon

_n = count(1)
HOUR = 3_600_000


def obs(**o) -> Observation:
    base = dict(id=f"r{next(_n)}", image_id="B", image_name="b.tif", image_time=2_000, object_id=f"t{next(_n)}", object_name="あおば",
                kind="船舶 > 護衛艦", activity="停泊", present=True, note="", lon=139.7, lat=35.6, created_at=10, updated_at=10,
                recorded_by="田中")
    base.update(o)
    return Observation(**base)


def mine(name: str) -> bool:
    return name == "田中"


def checks(result) -> list[str]:
    return [f.check for f in result.findings]


def test_nothing_found_on_tidy_work():
    r = check_image("B", "b.tif", [obs(), obs(lon=139.71)], mine, carried=[])
    assert r.clean and r.own_records == 2 and r.summary() == "点検: 注意なし"


def test_the_same_thing_twice_in_the_image():
    a = obs(object_id="X", object_name="あおば")
    b = obs(object_id="X", object_name="あおば", lon=139.8)
    other_image = obs(object_id="X", image_id="A")
    r = check_image("B", "b.tif", [a, b, other_image], mine, carried=[])
    assert checks(r) == [TWICE]
    assert set(r.findings[0].record_ids) == {a.id, b.id} and "2 回" in r.findings[0].text


def test_own_close_records_are_left_alone_but_someone_elses_alike_one_is_said():
    # A car park: one's own alike records side by side are normal (tsudo 2026-12-05).
    mine1, mine2 = obs(kind="車両"), obs(kind="車両", lon=139.70005)
    assert check_image("B", "b.tif", [mine1, mine2], mine, carried=[]).clean
    # Someone else's record of the same kind (or one under the other) a few metres off: the same thing twice?
    theirs = obs(kind="船舶", recorded_by="鈴木", lon=139.70003)
    r = check_image("B", "b.tif", [obs(), theirs], mine, carried=[])
    assert checks(r) == [OVERLAP] and "鈴木 さん" in r.findings[0].text
    # Another kind, or farther than nearMeters: nothing.
    assert check_image("B", "b.tif", [obs(), obs(kind="航空機", recorded_by="鈴木", lon=139.70003)], mine, carried=[]).clean
    assert check_image("B", "b.tif", [obs(), theirs], mine, carried=[], settings=CheckSettings(near_m=1)).clean


def test_things_of_an_earlier_image_not_handled():
    before = obs(image_id="A", object_id="P", object_name="むらさめ", recorded_by="鈴木")
    after = obs(image_id="C", object_id="Q", recorded_by="鈴木")
    carried = [CarryOver(before, "before"), CarryOver(after, "after")]
    r = check_image("B", "b.tif", [obs()], mine, carried=carried)
    assert checks(r) == [UNHANDLED] and r.findings[0].record_ids == (before.id,) and "むらさめ" in r.findings[0].text
    # 協業: a 大分類 someone else works on here (and oneself not) is theirs.
    plane = obs(image_id="A", object_id="J", kind="航空機 > 戦闘機", recorded_by="鈴木")
    theirs_here = obs(kind="航空機", recorded_by="鈴木", lon=140.5)
    r = check_image("B", "b.tif", [obs(), theirs_here], mine, carried=[CarryOver(plane, "before")])
    assert r.clean
    r = check_image("B", "b.tif", [obs(), theirs_here], mine, carried=[CarryOver(plane, "before")], shared=False)
    assert checks(r) == [UNHANDLED]
    # The image not open: that check cannot be done, and says so.
    r = check_image("B", "b.tif", [obs()], mine, carried=None)
    assert r.clean and r.skipped


def test_what_the_ai_settles_goes_with_the_completion():
    """Listed, the least sure first; one taken out of the list is 未処理 again (tsudo 2026-12-24)."""
    before = [obs(image_id="A", object_id=i, object_name=i) for i in ("P", "Q", "R")]
    after = obs(image_id="C", object_id="S", object_name="S")
    carried = [*(CarryOver(o, "before") for o in before), CarryOver(after, "after")]

    def match(o, score) -> AiMatch:
        return AiMatch(o.object_id, o.id, f"d-{o.object_id}", o.object_name, o.kind, score, 8.4, o.lon, o.lat)

    r = check_image("B", "b.tif", [obs()], mine, carried=carried, matches=[match(before[0], 0.97), match(before[1], 0.91), match(after, 0.95)])
    assert [m.object_id for m in r.matches] == ["Q", "S", "P"] and checks(r) == [UNHANDLED] and not r.clean
    assert r.matches[0].text == "Q（船舶 > 護衛艦）  確信度 0.91・前の位置から 8 m"
    assert r.summary() == "点検: 前の画像の対象物が未処理 1 件、AI の一致で継続 3 件"
    left = r.settle({"P"})
    assert [m.object_id for m in left.matches] == ["P"]
    # (Nothing is said of a thing of an image after only, continued or not.)
    assert sorted(f.record_ids[0] for f in left.findings) == sorted([before[1].id, before[2].id])
    assert len(r.matches) == 3 and len(r.findings) == 1  # (as it was)
    # Someone else's 大分類 here (協業) is theirs to handle, matched or not.
    theirs = obs(kind="航空機", recorded_by="鈴木", lon=140.5)
    plane = obs(image_id="A", object_id="J", kind="航空機 > 戦闘機")
    assert check_image("B", "b.tif", [obs(), theirs], mine, carried=[CarryOver(plane, "before")], matches=[match(plane, 0.99)]).clean


def test_kinds_not_in_the_classification():
    taxonomy = [Taxon(["船舶"]), Taxon(["船舶", "護衛艦"])]
    r = check_image("B", "b.tif", [obs(), obs(kind="潜水艦")], mine, carried=[], taxonomy=taxonomy)
    assert checks(r) == [UNKNOWN_KIND] and "潜水艦" in r.findings[0].text
    assert r.summary() == "点検: 分類なし 1 件"
    # One without any kind (kept before a class was required) too.
    r = check_image("B", "b.tif", [obs(), obs(kind="")], mine, carried=[], taxonomy=taxonomy)
    assert checks(r) == [UNKNOWN_KIND] and r.findings[0].text.endswith("の分類が未選択")
    # Left out by the settings.
    r = check_image("B", "b.tif", [obs(), obs(kind="潜水艦")], mine, carried=[], taxonomy=taxonomy,
                    settings=CheckSettings(off=(UNKNOWN_KIND,)))
    assert r.clean


def test_settings_are_read_and_wrong_ones_told():
    problems: list[str] = []
    assert check_settings_of({"nearMeters": 5, "off": ["overlap"]}, problems) == CheckSettings(5.0, ("overlap",)) and not problems
    assert check_settings_of({"nearMeters": -1, "off": ["x"]}, problems) == CheckSettings()
    assert len(problems) == 2
    source = assignment_source_of({"url": "https://x/FeatureServer/0", "staleHours": 3, "checks": {"off": ["twice"]}}, problems)
    assert source.stale_hours == 3 and source.checks.off == ("twice",)


def test_open_elsewhere_and_stale():
    rows = [
        Assignment("A", "田中", status="作業中", taken_at=5, oid=1),
        Assignment("B", "田中", status="保留", taken_at=3, oid=2),
        Assignment("C", "田中", status="完了", taken_at=1, oid=3),
        Assignment("D", "鈴木", status="作業中", taken_at=1, oid=4),
    ]
    # 保留 is not closed (tsudo 2026-12-05); the image recorded on now is not asked about.
    assert [x.image_id for x in open_elsewhere(rows, "田中", "A")] == ["B"]
    assert [x.image_id for x in open_elsewhere(rows, " 田中 ")] == ["B", "A"]
    x = rows[0]
    assert not is_stale(x, None, 5 + 11 * HOUR, 12) and is_stale(x, None, 5 + 13 * HOUR, 12)
    assert not is_stale(x, 5 + 2 * HOUR, 5 + 13 * HOUR, 12)
    assert not is_stale(rows[2], None, 10**12, 12) and not is_stale(x, None, 10**12, 0)
