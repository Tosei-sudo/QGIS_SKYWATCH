"""
自動位置補正 (core/obs/lineup.py, tsudo 2026-12-05): how far an image shows the
things carried into it off where they stood, from the arrangement of its AI
results (missed, wrong and new ones too), else the texture against the image
before, else the basemap; not decided when too few line up or two offsets do
as well. Said as labels (補正基準: …, 補正なし: …).
"""
import math
import random
import re

from mikage.core.obs.continuation import class_relation
from mikage.core.obs.lineup import MIN_MATCHED, Lineup, Spot, candidates, decide
from mikage.core.obs.taxonomy import Taxon

TAXA = [Taxon(["船舶"]), Taxon(["船舶", "護衛艦"]), Taxon(["船舶", "支援船"]), Taxon(["航空機"])]
HERE = (139.65, 35.29)
K = 111_320.0


def relation(a: str, b: str) -> str:
    return class_relation(a, b, TAXA)


def at(east: float, north: float, kind: str = "船舶 > 護衛艦", length=None) -> Spot:
    return Spot(HERE[0] + east / (K * math.cos(math.radians(HERE[1]))), HERE[1] + north / K, kind, length)


def moved(s: Spot, east: float, north: float, kind=None, length=None) -> Spot:
    k = K * math.cos(math.radians(HERE[1]))
    return Spot(s.lon + east / k, s.lat + north / K, s.kind if kind is None else kind, s.length if length is None else length)


def port(seed: int = 1, n: int = 30):
    rng = random.Random(seed)
    return [at(rng.uniform(-1500, 1500), rng.uniform(-800, 800), rng.choice(["船舶 > 護衛艦", "船舶 > 支援船"]), rng.uniform(60, 160))
            for _ in range(n)]


def test_the_ai_results_arrangement_says_the_offset_with_misses_wrong_ones_and_newcomers():
    rng = random.Random(7)
    things = port()
    # This image shows them 18 m east and 6 m south: the AI found 2 in 3 (a few metres off each), 6 wrong, 3 newcomers.
    found = [moved(t, 18 + rng.gauss(0, 3), -6 + rng.gauss(0, 3), length=t.length * rng.uniform(0.85, 1.15))
             for t in things if rng.random() < 0.67]
    found += [at(rng.uniform(-1500, 1500), rng.uniform(-800, 800), "船舶", rng.uniform(20, 200)) for _ in range(9)]
    rng.shuffle(found)
    lineup, why = decide(things, found, relation)
    assert why == "" and lineup.how == "ai"
    assert abs(lineup.east - 18) < 2.5 and abs(lineup.north + 6) < 2.5
    assert lineup.things == 30 and lineup.matched >= 15
    # The image goes back under the things: west and north.
    assert re.fullmatch(r"西 1[789] m・北 [567] m｜補正基準: AI 結果（一致 \d+/30）", lineup.text()), lineup.text()


def test_results_of_another_class_or_length_never_line_up():
    things = port(3, 12)
    # Aircraft where the ships would be, and boats far shorter: nothing to go by.
    planes = [moved(t, 25, 0, kind="航空機") for t in things]
    boats = [moved(t, 25, 0, length=t.length / 3) for t in things]
    for found in (planes, boats):
        lineup, why = decide(things, found, relation)
        assert lineup is None and why == "補正なし: AI 結果の一致不足（0 件）"


def test_too_few_things_lined_up_are_not_enough():
    things = port(5, 10)
    found = [moved(t, 30, 10) for t in things[: MIN_MATCHED - 1]]
    lineup, why = decide(things, found, relation)
    assert lineup is None and why == f"補正なし: AI 結果の一致不足（{MIN_MATCHED - 1} 件）"


def test_things_at_even_spacing_are_not_decided_by_the_arrangement_but_the_texture_chooses():
    # Six ships along a pier 60 m apart, the AI found five: one place along (+78 m) lines up five as well.
    things = [at(60 * k, 0, "船舶 > 護衛艦", 50) for k in range(6)]
    found = [moved(t, 18, 0) for t in things[1:]]
    cands = candidates(things, found, relation)
    assert [c.matched for c in cands[:2]] == [5, 5]
    assert sorted(round(c.east) for c in cands[:2]) == [18, 78]
    lineup, why = decide(things, found, relation)
    assert lineup is None and why == "補正なし: AI 結果の候補が複数（5 件・5 件）"
    # The picture agrees with one of them: that one.
    lineup, _ = decide(things, found, relation, [("texture", lambda: (77.0, 1.0, 3.2))])
    assert lineup.how == "ai+texture" and abs(lineup.east - 78) < 0.5 and lineup.matched == 5 and lineup.strength == 3.2
    assert lineup.text() == "西 78 m・北 0 m｜補正基準: AI 結果（一致 5/6）＋前の画像"
    lineup, _ = decide(things, found, relation, [("texture", lambda: None), ("basemap", lambda: (16.5, -1.0, 2.0))])
    assert lineup.how == "ai+basemap" and abs(lineup.east - 18) < 0.5 and lineup.matched == 5
    assert lineup.basis() == "AI 結果（一致 5/6）＋背景地図"


def test_without_ai_results_the_image_before_then_the_basemap_and_else_nothing():
    things = port(9, 8)
    asked = []
    texture = ("texture", lambda: asked.append("texture") or (-12.0, 4.0, 5.0))
    basemap = ("basemap", lambda: asked.append("basemap") or (3.0, -2.0, 1.8))
    lineup, why = decide(things, [], relation, [texture, basemap])
    assert lineup == Lineup(-12.0, 4.0, "texture", 8, 0, 0, 5.0) and asked == ["texture"]
    assert lineup.text() == "東 12 m・南 4 m｜補正基準: 前の画像"
    # The image before not matched: the basemap (the last resort).
    lineup, _ = decide(things, [], relation, [("texture", lambda: None), basemap])
    assert lineup.how == "basemap" and lineup.text() == "西 3 m・北 2 m｜補正基準: 背景地図"
    assert decide(things, [], relation) == (None, "補正なし: AI 結果なし")
    assert decide(things, [], relation, [("texture", lambda: None), ("basemap", lambda: None)]) == (
        None, "補正なし: AI 結果なし・前の画像と照合不可・背景地図と照合不可")
    # Under a metre: no offset (the image is left).
    lineup, _ = decide(things, [], relation, [("basemap", lambda: (0.4, -0.3, 2.0))])
    assert lineup.text() == "ずれなし（1 m 未満）｜補正基準: 背景地図"
    # Decided by the arrangement: the clues are not read.
    asked.clear()
    found = [moved(t, 5, 5) for t in things]
    lineup, _ = decide(things, found, relation, [texture, basemap])
    assert lineup.how == "ai" and asked == []


def test_an_offset_farther_than_looked_for_is_none():
    things = port(11, 10)
    found = [moved(t, 400, 0) for t in things]
    lineup, why = decide(things, found, relation)
    assert lineup is None and why == "補正なし: AI 結果の一致不足（0 件）"
    lineup, _ = decide(things, found, relation, max_offset=500)
    assert lineup.how == "ai" and abs(lineup.east - 400) < 0.5
