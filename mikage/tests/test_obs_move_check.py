"""
ありえない移動 (core/obs/move_check.py, 点検; tsudo 2026-12-15): a known
individual recorded too far from its record before or after, by its top
speed (its 諸元, inherited from its class), the time between and a slack.
"""
import math
from itertools import count

import pytest

from mikage.core.obs.geo import RADIUS
from mikage.core.obs.model import Observation
from mikage.core.obs.move_check import (
    PLACE_METRES, TopSpeed, distance_text, move_text, moves_of, span_text, speed_kmh, too_far, top_speeds,
)
from mikage.core.obs.scope import RecordQuery
from mikage.core.obs.self_check import IMPOSSIBLE_MOVE, TWICE, CheckSettings, check_image, check_settings_of
from mikage.core.obs.taxonomy import Member, SpecField, Taxon, default_member_id

_n = count(1)
HOUR = 3_600_000
T0 = 1_765_000_000_000
KAGA = "m-kaga"


def obs(**o) -> Observation:
    base = dict(id=f"r{next(_n)}", image_id="B", image_name="b.tif", image_time=T0, object_id="OBJ-KAGA", object_name="かが",
                kind="船舶 > 護衛艦 > いずも型", activity="航行", present=True, note="", lon=139.7, lat=35.0, created_at=10,
                updated_at=10, recorded_by="田中", member_id=KAGA)
    base.update(o)
    return Observation(**base)


def mine(name: str) -> bool:
    return name == "田中"


def taxonomy(top: str = "30", unit: str = "kn", own: str = "") -> list[Taxon]:
    member = Member("かが", {"最大速力": own} if own else None, id=KAGA)
    return [
        Taxon(["船舶"], fields=[SpecField("最大速力", "number", unit)] if unit else None),
        Taxon(["船舶", "護衛艦"], specs={"最大速力": top} if top else None),
        Taxon(["船舶", "護衛艦", "いずも型"], members=["かが", "いずも"], member_info={"かが": member}),
    ]


def km_east(km: float) -> float:
    """Longitude `km` east of 139.7 at latitude 35 (near enough: along the parallel)."""
    return 139.7 + math.degrees(km * 1000 / (RADIUS * math.cos(math.radians(35))))


# ---- speeds ---------------------------------------------------------------------------


@pytest.mark.parametrize("value, unit, kmh", [
    ("30", "kn", 55.56), ("30", None, 30), ("約 30 ノット", None, 55.56), ("56 km/h", "kn", 56), ("時速 900 km", None, 900),
    ("マッハ 2", None, 2450), ("10", "m/s", 36), ("３０", "kt", 55.56), ("30 knots (56 km/h)", None, 55.56),
])
def test_a_speed_is_read_in_its_unit(value, unit, kmh):
    assert speed_kmh(value, unit) == pytest.approx(kmh)


def test_no_speed_from_nothing():
    assert speed_kmh("", "kn") is None and speed_kmh("不明", None) is None and speed_kmh("0", "kn") is None


def test_the_top_speed_is_the_individuals_else_its_classs():
    tops = top_speeds(taxonomy(), [KAGA])
    assert tops[KAGA].kmh == pytest.approx(55.56) and tops[KAGA].text == "最大速力 30 kn"
    # Its own says more.
    assert top_speeds(taxonomy(own="32"), [KAGA])[KAGA].kmh == pytest.approx(32 * 1.852)
    # The unit as its field says, else km/h.
    assert top_speeds(taxonomy(unit=""), [KAGA])[KAGA].kmh == pytest.approx(30)
    # 最大速度 too; the first of the names the nearest says.
    t = taxonomy(top="")
    t[1].specs = {"最大速度": "60 km/h"}
    assert top_speeds(t, [KAGA])[KAGA].text == "最大速度 60 km/h"
    # None said: none. An individual kept by name alone has the id its class and name make.
    assert top_speeds(taxonomy(top=""), [KAGA]) == {}
    izumo = default_member_id(["船舶", "護衛艦", "いずも型"], "いずも")
    assert top_speeds(taxonomy(), [izumo])[izumo].kmh == pytest.approx(55.56)
    assert top_speeds(taxonomy(), ["unknown"]) == {}
    # Other names of the field (settings).
    assert top_speeds(taxonomy(), [KAGA], names=("巡航速度",)) == {}


# ---- the judgement -----------------------------------------------------------------------


TOP = TopSpeed(55.56, "最大速力 30 kn")


def test_too_far_for_its_top_speed():
    before = obs(id="a", image_id="A", image_time=T0 - 2 * HOUR, recorded_by="鈴木")
    # 2 hours at 30 kn (+10%): about 122 km and the slack.
    assert too_far(obs(lon=km_east(100)), before, TOP) is None
    move = too_far(obs(lon=km_east(150)), before, TOP)
    assert move is not None and move.before and move.needed == pytest.approx(75, abs=1)
    # No top speed: nothing said (unless at the same time).
    assert too_far(obs(lon=km_east(150)), before, None) is None


def test_two_places_at_one_time():
    other = obs(id="b", image_id="C", image_name="c.tif")
    assert too_far(obs(lon=km_east(0.2)), other, None) is None  # within the slack
    move = too_far(obs(lon=km_east(2)), other, None)
    assert move is not None and move.needed is None
    assert move_text(move) == "かが が同じ時刻に 2.0 km 離れた 2 か所（もう一方: c.tif・田中 さん）"


def test_only_the_records_just_before_and_after_are_compared():
    far_back = obs(id="old", image_id="A0", image_time=T0 - 10 * HOUR, lon=km_east(500))
    before = obs(id="a", image_id="A", image_time=T0 - 1 * HOUR)
    after = obs(id="c", image_id="C", image_time=T0 + 1 * HOUR, lon=km_east(300))
    gone = obs(id="g", image_id="D", image_time=T0 + 0.5 * HOUR, present=False, lon=km_east(900))
    record = obs(id="b")
    moves = moves_of(record, [far_back, before, after, gone, record], TOP)
    assert [m.other.id for m in moves] == ["c"]
    assert not moves[0].before and "1 時間で 300 km 移動（時速 300 km、最大速力 30 kn。後の記録: " in move_text(moves[0])


def test_what_is_not_compared():
    before = obs(id="a", image_id="A", image_time=T0 - HOUR, lon=km_east(500))
    for record in (obs(member_id=""), obs(image_time=None), obs(quantity=3), obs(unseen="雲"), obs(present=False),
                   obs(deleted_at=5)):
        assert moves_of(record, [before], TOP) == []
    # Another individual's records are not its.
    assert moves_of(obs(), [obs(id="x", member_id="m-other", image_id="A", image_time=T0 - HOUR, lon=km_east(500))], TOP) == []


def test_texts():
    assert distance_text(850) == "850 m" and distance_text(1234) == "1.2 km" and distance_text(123_456) == "123 km"
    assert span_text(45 * 60_000) == "45 分" and span_text(2 * HOUR + 10 * 60_000) == "2 時間 10 分"
    assert span_text(-(3 * 24 + 4) * HOUR) == "3 日 4 時間" and span_text(1000) == "1 分"


# ---- in the 点検 -----------------------------------------------------------------------------


def test_the_check_says_an_impossible_move_of_ones_record():
    before = obs(id="a", image_id="A", image_time=T0 - 2 * HOUR, recorded_by="鈴木")
    here = obs(id="b", lon=km_east(150))
    r = check_image("B", "b.tif", [before, here], mine, carried=[], taxonomy=taxonomy())
    assert [f.check for f in r.findings] == [IMPOSSIBLE_MOVE]
    f = r.findings[0]
    assert f.record_ids == ("b", "a") and f.label == "ありえない移動"
    assert f.text.startswith("かが が 2 時間で 150 km 移動（時速 75 km、最大速力 30 kn。前の記録: ") and f.text.endswith("・鈴木 さん）")
    assert r.summary() == "点検: ありえない移動 1 件"
    # Off by the settings; nearer is fine; someone else's record in the image is theirs to look over.
    assert check_image("B", "b.tif", [before, here], mine, carried=[], taxonomy=taxonomy(),
                       settings=CheckSettings(off=(IMPOSSIBLE_MOVE,))).clean
    assert check_image("B", "b.tif", [before, obs(lon=km_east(100))], mine, carried=[], taxonomy=taxonomy()).clean
    assert check_image("B", "b.tif", [before, obs(lon=km_east(150), recorded_by="佐藤")], mine, carried=[],
                       taxonomy=taxonomy()).clean
    # Without a top speed in the classification: only two places at one time.
    assert check_image("B", "b.tif", [before, here], mine, carried=[], taxonomy=taxonomy(top="")).clean


def test_one_individual_as_two_things_in_one_image():
    a = obs(id="a", object_id="X", object_name="かが")
    b = obs(id="b", object_id="Y", object_name="船舶-3", lon=km_east(5))
    r = check_image("B", "b.tif", [a, b], mine, carried=[], taxonomy=taxonomy())
    # 同じ対象物を 2 回 says it (not ありえない移動 again).
    assert [f.check for f in r.findings] == [TWICE]
    assert "同じ個体を 2 つの対象物（かが・船舶-3）としてこの画像で記録" in r.findings[0].text
    # With that check off, the two places at one time are said once.
    r = check_image("B", "b.tif", [a, b], mine, carried=[], taxonomy=taxonomy(), settings=CheckSettings(off=(TWICE,)))
    assert [f.check for f in r.findings] == [IMPOSSIBLE_MOVE] and "2 か所" in r.findings[0].text
    # Near each other: still the same individual twice.
    near = obs(id="c", object_id="Z", lon=km_east(0.05))
    assert [f.check for f in check_image("B", "b.tif", [a, near], mine, carried=[]).findings] == [TWICE]


def test_settings_for_the_move():
    problems: list[str] = []
    s = check_settings_of({"placeMeters": 500, "speedMargin": 20, "speedFields": ["巡航速度"]}, problems)
    assert not problems and s.place_m == 500 and s.speed_margin == 20 and s.speed_fields == ("巡航速度",)
    assert check_settings_of({}, problems).place_m == PLACE_METRES
    s = check_settings_of({"placeMeters": -1, "speedFields": "最大速度"}, problems)
    assert len(problems) == 2 and s == CheckSettings()


def test_a_query_of_individuals():
    q = RecordQuery(member_ids=("m1",))
    assert q.lists and q.matches(obs(member_id="m1")) and not q.matches(obs(member_id="m2"))
    fields = {"memberId": "MEMBER_ID", "kind": "KIND"}
    assert q.wheres(fields, {"MEMBER_ID": "esriFieldTypeString"}) == ["MEMBER_ID IN ('m1')"]
    # A layer without the column: nothing asked of it.
    assert q.wheres(fields, {}) == []


def test_a_shared_book_reads_the_individuals_records_around_the_image(tmp_path):
    from mikage.core.esri import EsriClient
    from mikage.core.obs.model import observation_store_of
    from mikage.core.obs.stores import EsriObservationStore
    from mikage.tests.fake_esri import FakeEsri, FakeLayer
    from mikage.tests.test_obs import obs as row, day
    from mikage.tests.test_obs_scope import FAR, IMAGES, TYPES, URL, book_of

    fake = FakeEsri()
    fake.add_layer(URL, FakeLayer({**TYPES, "MEMBER_ID": "esriFieldTypeString"}))
    store = EsriObservationStore(observation_store_of({"url": URL}, [], 0), EsriClient(fake))
    store.save([row(id="here", image_id="d5", image_time=day(5), object_id="H", member_id=KAGA),
                # Far from the image, a day before: not read around it, but its individual's.
                row(id="far", image_id="f", image_time=day(4), object_id="F", member_id=KAGA, lon=FAR[0], lat=FAR[1]),
                row(id="other", image_id="f", image_time=day(4), object_id="G", member_id="m-other", lon=FAR[0], lat=FAR[1])])
    said: list = []
    book = book_of(store, tmp_path, said, images=IMAGES[:1])
    book.reload()
    assert sorted(o.id for o in book.records) == ["here"]
    assert sorted(o.id for o in book.fetch_individuals("d5")) == ["far", "here"]
    assert "far" in {o.id for o in book.records} and "other" not in {o.id for o in book.records}
    # Out of the days looked at: not read.
    assert sorted(o.id for o in book.fetch_individuals("d5", days=0.5)) == ["here"]
    # An image with no individual recorded: nothing asked.
    assert book.fetch_individuals("none") == []
