"""
The observations' core (the viewer's observations.test.ts,
observation-extras.test.ts and taxonomy.test.ts): flows, carrying over,
candidates of the same thing, two points, CSV, the stores (a fake Esri
server and the local GeoPackage), checked areas and the report.
"""
import json
import math
from dataclasses import replace
from datetime import datetime, timezone
from itertools import count

import pytest

from mikage.core.esri import ConflictError, EsriClient, EsriError
from mikage.core.gpkg import open_local
from mikage.core.obs.areas import (
    ObsArea, area_contains, area_store_of, box_ring, covering_areas,
)
from mikage.core.obs.csv import observations_csv
from mikage.core.obs.flows import (
    CarryOver, ImageRef, absent_word_of, carried_into, carried_places, carry_overs, ends_of, flows, heading_text, match_candidates,
    away_ids, outline_of, side_points, two_point,
)
from mikage.core.obs.geo import bearing, get_distance, offset
from mikage.core.obs.model import (
    ConfidenceLevel, Observation, observation_store_of, parse_listed_images, recorded_images, state_text, vocabulary_of,
)
from mikage.core.listed_image import ListedImage
from mikage.core.obs.report import ReportContext, ReportOptions, report_file_name, report_html, select_for_report
from mikage.core.obs.stores import (
    EsriAreaStore, EsriObservationStore, EsriTaxonomyStore, LocalAreaStore, LocalObservationStore, LocalPhotoStore,
    LocalTaxonomyStore,
)
from mikage.core.obs.taxonomy import (
    SpecField, Taxon, TaxonomyTableConfig, class_by_name, find, flatten, kind_of, nest, photos_at, place_taxon, specs_at,
    update_taxon,
)
from mikage.tests.fake_esri import FakeEsri, FakeLayer, sent_again


def day(d: int) -> int:
    return int(datetime(2026, 10, d, 1, tzinfo=timezone.utc).timestamp() * 1000)


_n = count(1)


def obs(**o) -> Observation:
    base = dict(id=f"o{next(_n)}", image_id="img", image_name="img.tif", image_time=day(1), object_id="A", object_name="船舶-1",
                kind="船舶", activity="停泊", present=True, note="", lon=139.7, lat=35.6, created_at=day(20), updated_at=day(20),
                deleted_at=None)
    base.update(o)
    return Observation(**base)


class TestFlows:
    def test_orders_a_thing_by_image_time_and_splits_it_where_it_changed(self):
        # Recorded newest first: the flow is still in image-time order.
        records = [
            obs(image_id="d5", image_time=day(5), created_at=day(20), activity="航行", lon=139.8),
            obs(image_id="d1", image_time=day(1), created_at=day(21)),
            obs(image_id="d3", image_time=day(3), created_at=day(22)),
            obs(image_id="d7", image_time=day(7), created_at=day(23), present=False, activity=""),
            obs(image_id="d2", image_time=day(2), created_at=day(24), deleted_at=day(25)),
        ]
        [flow] = flows(records)
        assert [o.image_id for o in flow.observations] == ["d1", "d3", "d5", "d7"]
        assert flow.first == day(1) and flow.last == day(7)
        assert flow.seen == 3
        assert flow.present is False
        assert [(s.activity, s.present, s.count) for s in flow.steps] == [("停泊", True, 2), ("航行", True, 1), ("", False, 1)]
        # 0.1° of longitude at 35.6°N is about 9 km.
        assert flow.steps[1].moved > 8000
        assert flow.distance > 8000

    def test_starts_a_new_step_where_a_thing_moved_even_doing_the_same(self):
        [flow] = flows([obs(image_time=day(1), image_id="a"), obs(image_time=day(2), image_id="b", lon=139.71)])
        assert len(flow.steps) == 2

    def test_keeps_a_thing_as_deep_as_any_record_knows_it(self):
        [flow] = flows([obs(image_time=1, kind="船舶 > 支援船 > 〇〇級"), obs(image_time=2, kind="船舶")])
        assert flow.kind == "船舶 > 支援船 > 〇〇級"
        # A later record that says another class wins.
        [moved] = flows([obs(image_time=1, kind="船舶 > 支援船 > 〇〇級"), obs(image_time=2, kind="船舶 > 護衛艦")])
        assert moved.kind == "船舶 > 護衛艦"


class TestCarryOvers:
    records = [
        obs(object_id="A", object_name="A", image_id="d1", image_time=day(1)),
        obs(object_id="A", object_name="A", image_id="d3", image_time=day(3), activity="航行"),
        obs(object_id="B", object_name="B", image_id="d1", image_time=day(1)),
        obs(object_id="B", object_name="B", image_id="d2", image_time=day(2), present=False),
        obs(object_id="C", object_name="C", image_id="d9", image_time=day(9), lon=140.5),
    ]

    def test_offers_each_thing_by_its_nearest_earlier_record_else_a_later_one_unless_it_had_gone(self):
        at4 = carry_overs(self.records, ImageRef("d4", time=day(4)))
        assert [(c.source.object_id, c.side, c.source.activity) for c in at4] == [("A", "before", "航行"), ("C", "after", "停泊")]
        # An image between: A's day-1 record, and B still there then.
        assert [c.source.object_id for c in carry_overs(self.records, ImageRef("x", time=day(1) + 3600000))] == ["A", "B", "C"]

    def test_leaves_out_what_is_already_recorded_in_the_image_and_what_is_outside_it(self):
        assert [c.source.object_id for c in carry_overs(self.records, ImageRef("d3", time=day(3)))] == ["C"]
        assert [c.source.object_id for c in carry_overs(self.records, ImageRef("d4", time=day(4)), lambda lon, lat: lon < 140)] == ["A"]

    def test_a_thing_not_come_yet_is_not_gone(self):
        """
        不在 (tsudo 2026-12-18: 「すでに記録がある画像の前の画像にも今、消失オプションが出ると思うんだけど、これ直感的には
        消失じゃなくて不在？」, card 「場面で言い分ける」): a thing first seen on day 5, marked not there on day 1, is not
        gone but not come yet; on day 3, between, it is still offered from day 5; before day 1 not.
        """
        records = [
            obs(id="n1", object_id="N", object_name="N", image_id="d1", image_time=day(1), present=False, activity=""),
            obs(id="n5", object_id="N", object_name="N", image_id="d5", image_time=day(5)),
            obs(id="n7", object_id="N", object_name="N", image_id="d7", image_time=day(7), present=False, activity=""),
            obs(id="u2", object_id="N", object_name="N", image_id="d2", image_time=day(2), present=False, activity="", unseen="雲"),
        ]
        assert away_ids(records) == {"n1"}
        assert [(c.source.id, c.side) for c in carry_overs(records, ImageRef("d3", time=day(3)))] == [("n5", "after")]
        assert carry_overs(records, ImageRef("d0", time=day(1) - 3600000)) == []
        # After day 7's 消失: gone, as always.
        assert carry_overs(records, ImageRef("d8", time=day(8))) == []
        # Its flow: 不在, then seen, then 消失 (a 不可 says neither).
        [flow] = flows(records)
        assert [(s.present, s.unseen, s.away) for s in flow.steps] == [(False, "", True), (False, "雲", False), (True, "", False),
                                                                           (False, "", False)]
        assert flow.away is False
        assert (state_text(records[0], True), state_text(records[2]), state_text(records[3], True)) == ("不在", "消失", "不可（雲）")
        # Never seen in the records: 不在 too.
        assert away_ids([records[0]]) == {"n1"} and flows([records[0]])[0].away is True

    def test_only_the_first_absence_after_a_sighting_is_its_going(self):
        """
        tsudo 2026-12-18: 「画像登録の前後により同じものが2回消失になるけど、これデータガバナンス的にはどうなの？」, card
        「画面と出力で不在に」: seen on day 1, not there on day 3 (recorded first), then day 2's image came and said not
        there too. Both records stay (each image's fact); day 2's is the 消失 (its going), day 3's 不在 (still away). The
        word follows the images' order, not the order of recording: worked out again each time.
        """
        records = [
            obs(id="a1", object_id="A", image_id="d1", image_time=day(1), created_at=day(20)),
            obs(id="a3", object_id="A", image_id="d3", image_time=day(3), present=False, activity="", created_at=day(21)),
        ]
        assert away_ids(records) == set()
        late = obs(id="a2", object_id="A", image_id="d2", image_time=day(2), present=False, activity="", created_at=day(22))
        records.append(late)
        assert away_ids(records) == {"a3"}
        # Still gone after it: day 4 is offered nothing, as before.
        assert carry_overs(records, ImageRef("d4", time=day(4))) == []
        # Its flow: seen, 消失 (its going), 不在 (still away); latest 不在.
        [flow] = flows(records)
        assert [(s.present, s.away, s.count) for s in flow.steps] == [(True, False, 1), (False, False, 1), (False, True, 1)]
        assert flow.away is True and flow.present is False
        # Seen again on day 5, then not there on day 6: that is a 消失 again (it went again); a 不可 between says nothing.
        records += [obs(id="a5", object_id="A", image_id="d5", image_time=day(5)),
                    obs(id="u55", object_id="A", image_id="d55", image_time=day(5) + 3600000, present=False, activity="", unseen="雲"),
                    obs(id="a6", object_id="A", image_id="d6", image_time=day(6), present=False, activity=""),
                    obs(id="a7", object_id="A", image_id="d7", image_time=day(7), present=False, activity="")]
        assert away_ids(records) == {"a3", "a7"}
        # A deleted record does not count: day 2's gone, day 3's is the 消失.
        records[2] = replace(late, deleted_at=day(23))
        assert away_ids(records) == {"a7"}
        # The standard CSV tells them apart; present and 不可 records leave it empty.
        rows = [line.split(",")[-1] for line in observations_csv([records[0], late, records[1], records[4]], away={"a3"}).splitlines()]
        assert rows == ["消失・不在", "", "消失", "不在", ""]
        # Without the ids: from the records given.
        assert [line[-3:] for line in observations_csv([records[0], late, records[1]]).splitlines()[2:]] == [",消失", ",不在"]

    def test_says_gone_or_not_there_yet_by_where_the_things_came_from(self):
        before, after = (CarryOver(obs(), "before"), CarryOver(obs(), "after"))
        assert (absent_word_of([before]), absent_word_of([after, after]), absent_word_of([after, before]), absent_word_of([])) == \
            ("消失", "不在", "消失・不在", "消失")

    def test_copies_a_carried_thing_into_an_image_with_fresh_ids_and_times(self):
        copy = carried_into(self.records[1], ImageRef("d4", "d4.tif", day(4)), day(30))
        assert (copy.object_id, copy.image_id, copy.image_name, copy.image_time, copy.created_at, copy.updated_at, copy.deleted_at, copy.activity) == \
            ("A", "d4", "d4.tif", day(4), day(30), day(30), None, "航行")
        assert copy.id != self.records[1].id

    def test_carries_the_note_but_not_the_ai_result_nor_the_review_and_drops_activity_and_note_when_gone(self):
        # tsudo 2026-12-17: 「継続のとき、備考とか活動とかそのへんも引き継いて欲しい」.
        from mikage.core.obs.ai_origin import AiOrigin
        seen = obs(activity="停泊", note="岸壁の北", confidence="推定", length=150.0, quantity=3, building_id="B1",
                   ai=AiOrigin("AI検出", "検出", "7"), review_state="確認済み")
        copy = carried_into(seen, ImageRef("d4", "d4.tif", day(4)), day(30))
        assert (copy.activity, copy.note, copy.confidence, copy.length, copy.quantity, copy.building_id) == ("停泊", "岸壁の北", "推定", 150.0, 3, "B1")
        # A person carried it: not the AI's result (it was on the other image); a new record, not reviewed yet.
        assert copy.ai is None and copy.review_state == ""
        # Gone or 不可 there: without what was of the thing seen; what is given wins.
        for gone in (carried_into(seen, ImageRef("d4"), day(30), present=False), carried_into(seen, ImageRef("d4"), day(30), unseen="雲")):
            assert (gone.activity, gone.note) == ("", "")
        assert carried_into(seen, ImageRef("d4"), day(30), present=False, note="曳航された").note == "曳航された"
        assert carried_into(seen, ImageRef("d4"), day(30), note="").note == ""

    def test_tells_the_records_whose_place_was_carried_from_another_image(self):
        # tsudo 2026-12-04: a record carried (継続・すべて継続) stands where the thing was in another image, not looked for here.
        a1 = obs(object_id="A", image_id="d1", created_at=day(20))
        a2 = carried_into(a1, ImageRef("d2", time=day(2)), day(21))
        a3 = carried_into(a2, ImageRef("d3", time=day(3)), day(22))
        # Put on its image by a person (clicked, dragged, measured): elsewhere, if only by a few centimetres.
        a4 = replace(carried_into(a3, ImageRef("d4", time=day(4)), day(23)), lon=a1.lon + 3e-7)
        # Carried into an earlier image (the thing seen later first): still the later record's place.
        a0 = carried_into(a1, ImageRef("d0", time=day(1) - 3600000), day(24))
        # Another thing at the same place.
        b1 = obs(object_id="B", image_id="d2", created_at=day(25))
        # The ones read back from a store: within a centimetre (its xy resolution).
        a5 = replace(carried_into(a1, ImageRef("d5", time=day(5)), day(27)), lon=a1.lon + 5e-8, lat=a1.lat - 5e-8)
        gone = replace(carried_into(a1, ImageRef("d6", time=day(6)), day(28)), deleted_at=day(29))
        records = [a4, a3, b1, a2, a0, a1, a5, gone]
        assert carried_places(records) == {a2.id, a3.id, a0.id, a5.id}
        # The first record of a thing is its own, whatever is listed first.
        assert carried_places([a1]) == set() and carried_places(reversed(records)) == {a2.id, a3.id, a0.id, a5.id}


class TestNamesCsvAndConfig:
    def test_writes_csv_with_a_bom_quoted_where_needed(self):
        text = observations_csv([obs(note='a, "b"')])
        assert text.startswith("﻿観測ID,対象物ID,対象物")
        assert '"a, ""b"""' in text

    def test_writes_a_csv_column_per_level(self):
        text = observations_csv([obs(kind="船舶 > 支援船 > 〇〇級"), obs(kind="航空機")])
        assert "種別,分類1,分類2,分類3,活動" in text.split("\r\n")[0]
        assert "船舶 > 支援船 > 〇〇級,船舶,支援船,〇〇級,停泊" in text
        assert "航空機,航空機,,,停泊" in text

    def test_writes_length_heading_confidence_and_who_recorded(self):
        text = observations_csv([obs(length=152.25, heading=45.04), obs()])
        assert "経度,緯度,長さ（m）,向き（度）,幅（m）,備考" in text.split("\r\n")[0]
        assert ",152.3,45.0," in text
        head, row = observations_csv([obs(confidence="推定", recorded_by="tanaka", updated_by="sato")])[1:].strip().split("\r\n")
        assert "有無,確度,撮像日時" in head and "備考,記録者,更新者,登録日時" in head
        assert ",あり,推定," in row and ",tanaka,sato," in row

    def test_reads_observation_stores_and_the_vocabulary(self):
        problems: list[str] = []
        store = observation_store_of({"label": "観測", "url": "https://x/FeatureServer/2", "fields": {"kind": "TYPE", "bogus": "X"}, "softDelete": False,
                                      "activities": ["入港", ""]}, problems, 0)
        assert store.fields["kind"] == "TYPE" and store.fields["id"] == "OBS_ID"
        assert store.soft_delete is False
        assert store.activities == ["入港"]
        assert problems == ["observationStores[0] の fields.bogus は使用不可の役割"]
        assert observation_store_of({"url": "https://x/MapServer/2"}, problems, 1) is None
        assert vocabulary_of({"kinds": ["艦艇"]}, problems).kinds == ["艦艇"]


class TestTwoPoints:
    def test_measures_a_thing_from_its_front_and_rear_and_gives_its_ends_back(self):
        # About 200 m apart, the front to the north-east of the rear.
        rear = [139.7, 35.6]
        front = [139.7 + 0.001556, 35.6 + 0.001272]
        m = two_point(front, rear)
        assert 195 < m.length < 205
        assert 40 < m.heading < 50
        assert m.lon == pytest.approx(139.700778, abs=5e-6)
        assert m.lat == pytest.approx(35.600636, abs=5e-6)
        ends = ends_of(m.lon, m.lat, m.length, m.heading)
        assert ends[0] == pytest.approx(front, abs=5e-7)
        assert ends[1] == pytest.approx(rear, abs=5e-7)
        assert ends_of(0, 0, None, None) is None
        assert bearing([0, 0], [-1, 0]) == pytest.approx(270, abs=1e-6)
        assert heading_text(5.4) == "005°"


class TestImagesWithoutTheirFile:
    def test_lists_the_images_the_records_name_newest_first(self):
        listed = recorded_images([
            obs(image_id="EXT-1", image_name="", image_time=None),
            obs(image_id="EXT-1", image_name="", image_time=day(2)),
            obs(image_id="EXT-2", image_name="外部 2", image_time=day(5)),
            obs(image_id="EXT-3", image_time=day(9), deleted_at=day(10)),
        ])
        assert listed == [ListedImage("EXT-2", "外部 2", day(5), None), ListedImage("EXT-1", "EXT-1", day(2), None)]

    def test_reads_the_kept_list_back_leaving_bad_entries_out(self):
        assert parse_listed_images(None) == []
        assert parse_listed_images("{") == []
        assert parse_listed_images('{"id":"x"}') == []
        text = json.dumps([{"id": "A", "name": "", "time": 5, "box": [1, 2, 3, 4]}, {"id": "A"}, {"id": " "}, {"name": "no id"}, {"id": "B", "time": "x", "box": [1, 2]}])
        assert parse_listed_images(text) == [ListedImage("A", "A", 5, [1, 2, 3, 4]), ListedImage("B", "B", None, None)]


class TestCandidates:
    # About 111 m per 0.001° of latitude.
    records = [
        obs(object_id="A", object_name="タンカーA", kind="船舶 > タンカー", image_id="d1", lat=35.6, length=180, heading=90),
        obs(object_id="B", object_name="漁船B", kind="船舶 > 漁船", image_id="d1", lat=35.6005, heading=270),
        obs(object_id="C", object_name="F-15", kind="航空機", image_id="d1", lat=35.6002),
        obs(object_id="D", object_name="遠い船", image_id="d1", lat=35.7),
        # Already recorded in this image: not offered.
        obs(object_id="E", object_name="もうある", image_id="d3", image_time=day(3)),
        obs(object_id="E", object_name="もうある", image_id="d1", lat=35.6001),
    ]
    image = ImageRef("d3", time=day(3))

    def test_offers_the_near_things_not_in_this_image_likeliest_first(self):
        found = match_candidates(self.records, self.image, 139.7, 35.6003, kind="船舶 > タンカー", length=175, heading=92)
        assert [c.name for c in found] == ["タンカーA", "漁船B", "F-15"]
        assert found[0].reasons == ["33 m", "同じ分類", "長さ ±3%", "向き差 2°"]
        # Another branch counts against: the aircraft comes last though nearest.
        assert found[2].score > 1

    def test_keeps_to_the_radius_and_judges_by_the_record_nearest_in_time(self):
        moved = [*self.records, obs(object_id="D", object_name="遠い船", image_id="d2", image_time=day(2), lat=35.60032)]
        assert [c.name for c in match_candidates(moved, self.image, 139.7, 35.6003, radius=100)] == ["遠い船", "F-15", "漁船B", "タンカーA"]
        assert match_candidates(self.records, self.image, 139.7, 35.6003, radius=10) == []


def area(**a) -> ObsArea:
    base = dict(id=f"a{next(_n)}", image_id="d3", image_name="d3.tif", image_time=day(3), ring=box_ring([139.69, 35.59, 139.71, 35.61]),
                note="", created_at=day(20), updated_at=day(20), deleted_at=None, unseen="雲")
    base.update(a)
    return ObsArea(**base)


class TestAreas:
    def test_a_cloud_holds_a_place_inside_its_outline_of_its_image(self):
        a = area()
        assert area_contains(a, 139.7, 35.6) and not area_contains(a, 139.72, 35.6)
        assert covering_areas([a], "d3", 139.7, 35.6) == [a]
        assert covering_areas([a], "d1", 139.7, 35.6) == []
        assert covering_areas([replace(a, deleted_at=1)], "d3", 139.7, 35.6) == []
        # A 誤検出 covers nothing (only a 不可範囲 hides what is there).
        assert covering_areas([replace(a, unseen="")], "d3", 139.7, 35.6) == []

    def test_reads_its_layer_from_the_settings(self):
        problems: list[str] = []
        a = area_store_of({"url": "https://x/FeatureServer/3", "fields": {"unseen": "WHY", "kind": "TARGET"}, "softDelete": False}, problems, "a")
        assert (a.url, a.soft_delete, a.fields["unseen"], a.fields["id"]) == ("https://x/FeatureServer/3", False, "WHY", "AREA_ID")
        assert area_store_of("https://x/MapServer/3", problems, "b") is None
        # 確認範囲's kind went with it (2026-12-05).
        assert problems == ["a の fields.kind は使用不可の役割", "b は編集可能 …/FeatureServer/1 のようなポリゴンレイヤーの URL で指定"]

    def test_is_kept_in_an_esri_polygon_layer_and_old_checked_areas_are_not_read(self):
        fake = FakeEsri()
        url = "https://x/FeatureServer/2"
        layer = fake.add_layer(url, FakeLayer({n: "esriFieldTypeDate" if n.endswith("_AT") else "esriFieldTypeString"
                                               for n in ("AREA_ID", "IMAGE_ID", "KIND", "NOTE", "UNSEEN_REASON", "CREATED_AT", "UPDATED_AT", "DELETED_AT")},
                                              "esriGeometryPolygon"))
        store = EsriAreaStore("不可範囲", area_store_of(url, [], "a"), EsriClient(fake))
        store.save([area(id="n1", note="メモ")])
        adds = json.loads(next(f for u, f in fake.asked if u.endswith("/applyEdits"))["adds"])
        assert {k: adds[0]["attributes"][k] for k in ("AREA_ID", "IMAGE_ID", "UNSEEN_REASON", "NOTE")} == {
            "AREA_ID": "n1", "IMAGE_ID": "d3", "UNSEEN_REASON": "雲", "NOTE": "メモ"}
        assert "OBSERVER" not in adds[0]["attributes"] and "KIND" not in adds[0]["attributes"]
        assert len(adds[0]["geometry"]["rings"][0]) == 5
        # A 確認範囲 made before (no reason, no AI result): not read.
        layer.add({"AREA_ID": "old", "IMAGE_ID": "d3", "KIND": "船舶"}, {"rings": [box_ring([139.69, 35.59, 139.71, 35.61])]})
        # Another person reads it back and deletes it (marked).
        other = EsriAreaStore("不可範囲", area_store_of(url, [], "a"), EsriClient(fake))
        [loaded] = other.load()
        assert (loaded.id, loaded.image_id, loaded.unseen, loaded.deleted_at) == ("n1", "d3", "雲", None)
        [marked] = other.remove([loaded], day(21))
        assert marked.deleted_at == day(21)
        assert layer.rows[0]["attributes"]["DELETED_AT"] == day(21)


ALL = ["OBS_ID", "IMAGE_ID", "IMAGE_NAME", "IMAGE_TIME", "OBJECT_ID", "OBJECT_NAME", "KIND", "ACTIVITY", "PRESENT", "NOTE", "CREATED_AT", "UPDATED_AT", "DELETED_AT"]
DATES = {"IMAGE_TIME": "esriFieldTypeDate", "CREATED_AT": "esriFieldTypeDate", "UPDATED_AT": "esriFieldTypeDate", "DELETED_AT": "esriFieldTypeDate",
         "PRESENT": "esriFieldTypeSmallInteger"}
URL = "https://x/FeatureServer/0"


def esri_layer(names, types=None):
    fake = FakeEsri()
    layer = fake.add_layer(URL, FakeLayer({n: (types or {}).get(n, "esriFieldTypeString") for n in names}))
    return fake, layer


class TestEsriObservationStore:
    def test_adds_updates_reads_back_and_marks_deleted_records(self):
        fake, layer = esri_layer(ALL, DATES)
        config = observation_store_of({"url": URL}, [], 0)
        store = EsriObservationStore(config, EsriClient(fake))
        a = obs(id="r1", present=False, note="見当たらない")
        store.save([a])
        attrs = layer.rows[0]["attributes"]
        assert (attrs["OBS_ID"], attrs["PRESENT"], attrs["IMAGE_TIME"], attrs["OBJECTID"]) == ("r1", 0, day(1), 1)
        assert (layer.rows[0]["geometry"]["x"], layer.rows[0]["geometry"]["y"]) == (139.7, 35.6)
        store.save([replace(a, note="直した", lon=139.75)])
        assert len(layer.rows) == 1 and layer.rows[0]["attributes"]["NOTE"] == "直した"
        # A new store (another person) reads it back, and can update it.
        other = EsriObservationStore(config, EsriClient(fake))
        [read] = other.load()
        assert (read.id, read.present, read.note, read.lon, read.image_time, read.deleted_at) == ("r1", False, "直した", 139.75, day(1), None)
        [marked] = other.remove([read], day(30))
        assert marked.deleted_at == day(30)
        assert len(layer.rows) == 1 and layer.rows[0]["attributes"]["DELETED_AT"] == day(30)

    def test_leaves_the_named_area_objectid_to_the_attribute_rule(self):
        """NAMED_AREA_OBJECTID (2026-11-17) is filled by the enterprise geodatabase's attribute rule: never sent, so never cleared."""
        fake, layer = esri_layer(ALL + ["NAMED_AREA_OBJECTID"], {**DATES, "NAMED_AREA_OBJECTID": "esriFieldTypeInteger"})
        config = observation_store_of({"url": URL}, [], 0)
        assert config.fields["namedAreaObjectId"] == "NAMED_AREA_OBJECTID"
        store = EsriObservationStore(config, EsriClient(fake))
        a = obs(id="r1")
        store.save([a])
        layer.rows[0]["attributes"]["NAMED_AREA_OBJECTID"] = 7  # as the rule does
        store.save([replace(a, note="直した", lon=139.75)])
        for _, form in (x for x in fake.asked if x[0].endswith("/applyEdits")):
            for key in ("adds", "updates"):
                assert all("NAMED_AREA_OBJECTID" not in f["attributes"] for f in json.loads(form.get(key) or "[]"))
        assert layer.rows[0]["attributes"]["NAMED_AREA_OBJECTID"] == 7 and layer.rows[0]["attributes"]["NOTE"] == "直した"
        # Another name for it in the settings is taken; a role the plugin does not know is not.
        problems = []
        assert observation_store_of({"url": URL, "fields": {"namedAreaObjectId": "AREA_OID"}}, problems, 0).fields["namedAreaObjectId"] == "AREA_OID"
        assert problems == []

    def test_writes_only_the_fields_the_layer_has_and_deletes_features_when_it_cannot_mark_them(self):
        fake, layer = esri_layer(["OBS_ID", "OBJECT_ID", "ACTIVITY", "IMAGE_TIME"])
        store = EsriObservationStore(observation_store_of({"url": URL}, [], 0), EsriClient(fake))
        a = obs(id="r2")
        store.save([a])
        sent = json.loads(next(f for u, f in fake.asked if u.endswith("/applyEdits"))["adds"])[0]["attributes"]
        assert sorted(sent) == ["ACTIVITY", "IMAGE_TIME", "OBJECT_ID", "OBS_ID"]
        # A date in a text field is written as ISO text, and read back.
        assert layer.rows[0]["attributes"]["IMAGE_TIME"] == "2026-10-01T01:00:00.000Z"
        assert store.load()[0].image_time == day(1)
        assert store.remove([a]) == []
        assert layer.rows == []

    def test_keeps_a_record_the_server_did_not_delete_and_says_so(self):
        fake, layer = esri_layer(["OBS_ID", "OBJECT_ID"])

        def refusing(url, form):
            if url.endswith("/deleteFeatures"):
                return json.dumps({"deleteResults": [{"objectId": 1, "success": False, "error": {"description": "権限なし"}}]}).encode()
            return fake(url, form)

        store = EsriObservationStore(observation_store_of({"url": URL}, [], 0), EsriClient(refusing))
        a = obs(id="r3")
        store.save([a])
        with pytest.raises(EsriError, match="1 件の削除をサーバーが受け付けない［E305］"):
            store.remove([a])
        # Still known by its object id: saved again, it is updated, not added twice.
        store.save([replace(a, note="再保存")])
        assert len(layer.rows) == 1

    def test_says_which_required_field_is_missing(self):
        fake, _ = esri_layer(["OBS_ID"])
        store = EsriObservationStore(observation_store_of({"label": "観測", "url": URL}, [], 0), EsriClient(fake))
        with pytest.raises(EsriError, match=r"観測に必要な項目なし（管理者に連絡: OBJECT_ID）［E704］"):
            store.load()

    def test_writes_and_reads_length_and_heading(self):
        fake, layer = esri_layer(["OBS_ID", "OBJECT_ID", "LENGTH_M", "HEADING"], {"LENGTH_M": "esriFieldTypeDouble", "HEADING": "esriFieldTypeDouble"})
        layer.add({"OBS_ID": "a", "OBJECT_ID": "A", "LENGTH_M": 99.5, "HEADING": None}, {"x": 1, "y": 2})
        store = EsriObservationStore(observation_store_of({"url": URL}, [], 0), EsriClient(fake))
        [read] = store.load()
        assert read.length == 99.5 and read.heading is None
        store.save([obs(id="b", length=10, heading=90)])
        adds = json.loads([f for u, f in fake.asked if u.endswith("/applyEdits")][-1]["adds"])[0]["attributes"]
        assert (adds["LENGTH_M"], adds["HEADING"]) == (10, 90)

    def test_reads_present_as_text_and_pages_past_the_record_limit(self):
        fake, layer = esri_layer(["OBS_ID", "OBJECT_ID", "PRESENT"])
        layer.max_record_count = 3
        for i in range(7):
            layer.add({"OBS_ID": f"r{i}", "OBJECT_ID": "A", "PRESENT": "なし" if i == 0 else "あり"}, {"x": 1, "y": 2})
        rows = EsriObservationStore(observation_store_of({"url": URL}, [], 0), EsriClient(fake)).load()
        assert len(rows) == 7
        assert [o.present for o in rows[:2]] == [False, True]


TABLE = "https://x/FeatureServer/3"


def taxonomy_store(fake, label="分類"):
    return EsriTaxonomyStore(TaxonomyTableConfig(TABLE), EsriClient(fake), label)


class TestEsriTaxonomyStore:
    def test_writes_a_row_per_class_and_deletes_the_rows_of_classes_gone(self):
        fake = FakeEsri()
        layer = fake.add_layer(TABLE, FakeLayer({n: "esriFieldTypeString" for n in ("PATH", "LEVELS", "MEMBERS", "SORT_ORDER")}, ""))
        layer.add({"PATH": "船舶 > 支援船", "LEVELS": "大分類,艦種", "MEMBERS": "", "SORT_ORDER": 1})
        layer.add({"PATH": "船舶", "LEVELS": "大分類,艦種", "SORT_ORDER": 0})
        store = taxonomy_store(fake)
        taxa = store.load()
        assert [kind_of(t.path) for t in taxa] == ["船舶", "船舶 > 支援船"]
        assert taxa[0].levels == ["大分類", "艦種"]
        store.save([Taxon(["船舶"]), Taxon(["航空機"], members=["A", "B"])])
        edit = fake.asked[-1][1]
        assert edit["deletes"] == "1"
        assert json.loads(edit["updates"]) == [{"attributes": {"LEVELS": "", "OBJECTID": 2}}]  # (what is changed of it only)
        # NAME_LABEL is not in the table: left out.
        assert json.loads(edit["adds"]) == [{"attributes": {"PATH": "航空機", "LEVELS": "", "MEMBERS": "A,B", "SORT_ORDER": 1}}]

    def test_reads_a_class_saved_first_first_wherever_its_row_comes(self):
        fake = FakeEsri()
        layer = fake.add_layer(TABLE, FakeLayer({"PATH": "esriFieldTypeString", "SORT_ORDER": "esriFieldTypeString"}, ""))
        for path, order in (("車両", 2), ("航空機", 1), ("船舶", 0)):
            layer.add({"PATH": path, "SORT_ORDER": order})
        assert [kind_of(t.path) for t in taxonomy_store(fake).load()] == ["船舶", "航空機", "車両"]

    def test_writes_specifications_as_json_photos_one_per_line_and_the_fields_in_a_row_of_their_own(self):
        fake = FakeEsri()
        layer = fake.add_layer(TABLE, FakeLayer({n: "esriFieldTypeString" for n in ("PATH", "SPECS", "PHOTOS")}, ""))
        layer.add({"PATH": "船舶", "SPECS": '{"全長":"100"}', "PHOTOS": "https://x/a.jpg\nhttps://x/b.jpg"})
        layer.add({"PATH": "#諸元項目", "SPECS": '[{"name":"全長","type":"number","unit":"m"}]'})
        store = taxonomy_store(fake)
        assert store.load() == [Taxon(["船舶"], specs={"全長": "100"}, photos=["https://x/a.jpg", "https://x/b.jpg"])]
        assert store.load_fields() == [SpecField("全長", "number", "m")]
        # The fields' row is not a class: saving the classes leaves it.
        store.save([Taxon(["船舶"], specs={"全長": "120"})])
        edit = fake.asked[-1][1]
        assert "deletes" not in edit
        assert json.loads(edit["updates"]) == [{"attributes": {"SPECS": '{"全長":"120"}', "PHOTOS": "", "OBJECTID": 1}}]
        store.save_fields([SpecField("英名", "text")])
        assert json.loads(fake.asked[-1][1]["updates"]) == [{"attributes": {"PATH": "#諸元項目", "SPECS": '[{"name":"英名","type":"text"}]', "OBJECTID": 2}}]


    def test_reads_and_writes_a_classs_activities_and_says_when_the_table_has_no_attribute_for_them(self):
        fake = FakeEsri()
        layer = fake.add_layer(TABLE, FakeLayer({n: "esriFieldTypeString" for n in ("PATH", "ACTIVITIES")}, ""))
        layer.add({"PATH": "船舶", "ACTIVITIES": "停泊、航行,入港"})
        store = taxonomy_store(fake)
        assert store.load() == [Taxon(["船舶"], activities=["停泊", "航行", "入港"])]
        assert store.lacks("activities") is None
        store.save([Taxon(["船舶"], activities=["停泊"])])
        assert json.loads(fake.asked[-1][1]["updates"]) == [{"attributes": {"ACTIVITIES": "停泊", "OBJECTID": 1}}]
        bare = FakeEsri()
        bare.add_layer(TABLE, FakeLayer({"PATH": "esriFieldTypeString"}, ""))
        assert taxonomy_store(bare).lacks("activities") == "ACTIVITIES"


class TestSpecifications:
    taxa = flatten([
        {"name": "船舶", "specs": {"開発国": "日本"}, "photos": ["https://x/ship.jpg"],
         "children": [{"name": "支援船", "specs": {"別名": "AOE、補給艦", "全長": "221"}, "children": [{"name": "〇〇級", "specs": {"全長": "167", "英名": "Oo class"}}]}]},
        {"name": "航空機"},
    ])

    def test_reads_a_classs_specifications_with_those_above_the_nearest_winning(self):
        specs = specs_at(self.taxa, ["船舶", "支援船", "〇〇級"])
        assert specs["全長"] == ("167", ["船舶", "支援船", "〇〇級"])
        assert specs["開発国"] == ("日本", ["船舶"])
        assert photos_at(self.taxa, ["船舶", "支援船"]) == (["https://x/ship.jpg"], ["船舶"])
        assert photos_at(self.taxa, ["航空機"])[0] == []

    def test_finds_a_class_by_its_name_another_name_or_its_english_name(self):
        assert class_by_name(self.taxa, "〇〇級") == ["船舶", "支援船", "〇〇級"]
        assert class_by_name(self.taxa, "補給艦") == ["船舶", "支援船"]
        assert class_by_name(self.taxa, "oo CLASS") == ["船舶", "支援船", "〇〇級"]
        assert class_by_name(self.taxa, "戦車") is None

    def test_changes_and_clears_specifications_and_photos_keeping_the_rest(self):
        changed = update_taxon(self.taxa, ["船舶", "支援船"], specs={"全長": "220", "空": ""})
        assert find(changed, ["船舶", "支援船"]) == Taxon(["船舶", "支援船"], specs={"全長": "220"})
        assert find(update_taxon(self.taxa, ["船舶"], photos=[]), ["船舶"]) == Taxon(["船舶"], specs={"開発国": "日本"})
        assert flatten(nest(self.taxa)) == self.taxa

    def test_places_a_branch_before_a_sibling_or_last(self):
        tree = flatten([{"name": "A", "children": [{"name": "a1"}, {"name": "a2"}, {"name": "a3", "children": [{"name": "x"}]}]}, {"name": "B"}])

        def names(items):
            return [kind_of(t.path) for t in items]

        assert names(place_taxon(tree, ["A", "a3"], ["A", "a1"])) == ["A", "A > a3", "A > a3 > x", "A > a1", "A > a2", "B"]
        assert names(place_taxon(tree, ["A", "a1"], None)) == ["A", "A > a2", "A > a3", "A > a3 > x", "A > a1", "B"]
        assert names(place_taxon(tree, ["B"], ["A"])) == ["B", "A", "A > a1", "A > a2", "A > a3", "A > a3 > x"]


class TestLocalStores:
    def test_keep_records_areas_the_classification_and_photos_in_the_geopackage(self, tmp_path):
        with open_local(str(tmp_path / "o.gpkg")) as db:
            store = LocalObservationStore(db)
            a = obs(id="x1", length=12.5, heading=30.0, width=4.0, confidence="推定", recorded_by="tanaka")
            b = obs(id="x2", image_time=None, present=False, activity="")
            store.save([a, b])
            read = {o.id: o for o in store.load()}
            assert read["x1"] == a
            assert read["x2"] == b
            [marked] = store.remove([a], day(22))
            assert {o.id: o for o in store.load()}["x1"].deleted_at == day(22) == marked.deleted_at
            # Areas: one set per observation store.
            mine, theirs = LocalAreaStore(db, "観測"), LocalAreaStore(db, "別")
            mine.save([area(id="z1"), area(id="old", unseen="")])
            assert [x.id for x in mine.load()] == ["z1"] and theirs.load() == []
            assert mine.load()[0].ring == box_ring([139.69, 35.59, 139.71, 35.61])
            # The classification and its fields, per store.
            tax = LocalTaxonomyStore(db, "観測")
            assert tax.load() is None and tax.load_fields() is None
            tax.save([Taxon(["航空機"], levels=["大分類", "型式"]), Taxon(["船舶", "支援船"], members=["△△"], specs={"全長": "100"}, photos=["local:p"])])
            tax.save_fields([SpecField("全長", "number", "m")])
            assert [kind_of(t.path) for t in tax.load()] == ["航空機", "船舶", "船舶 > 支援船"]
            assert find(tax.load(), ["船舶", "支援船"]) == Taxon(["船舶", "支援船"], members=["△△"], specs={"全長": "100"}, photos=["local:p"])
            assert tax.load_fields() == [SpecField("全長", "number", "m")]
            tax.save([Taxon(["船舶"])])
            assert [kind_of(t.path) for t in tax.load()] == ["船舶"]
            assert tax.load_fields() == [SpecField("全長", "number", "m")]
            assert LocalTaxonomyStore(db, "別").load() is None
            photos = LocalPhotoStore(db)
            ref = photos.add(b"\x89PNG", "a.png", "image/png")
            assert ref.startswith("local:") and photos.get(ref) == b"\x89PNG"
            photos.remove(ref)
            assert photos.get(ref) is None


class TestReport:
    levels = [ConfidenceLevel("確定"), ConfidenceLevel("推定"), ConfidenceLevel("不明")]
    records = [
        obs(object_id="A", object_name="タンカー<A>", kind="船舶 > タンカー", confidence="確定", image_id="d1", image_name="d1.tif", image_time=day(1)),
        obs(object_id="A", object_name="タンカー<A>", kind="船舶 > タンカー", confidence="推定", image_id="d3", image_name="d3.tif", image_time=day(3), activity="航行", lon=139.75),
        obs(object_id="B", object_name="F-15", kind="航空機", confidence="不明", activity="駐機", image_id="d3", image_name="d3.tif", image_time=day(3)),
        obs(object_id="C", object_name="古い", image_id="d0", image_time=int(datetime(2026, 9, 1, tzinfo=timezone.utc).timestamp() * 1000)),
        obs(object_id="D", object_name="削除", deleted_at=day(21)),
    ]

    def test_holds_the_period_class_and_confidence_asked_for(self):
        base = ReportOptions(start=day(1) - 3600_000, end=day(4))
        assert sorted(f.name for f in select_for_report(self.records, [], base, self.levels).flows) == ["F-15", "タンカー<A>"]
        assert len(select_for_report(self.records, [], replace(base, kind="船舶"), self.levels).records) == 2
        # At least 推定: 不明 and records without a level are left out.
        assert [o.confidence for o in select_for_report(self.records, [], replace(base, confidence="推定"), self.levels).records] == ["確定", "推定"]
        s = select_for_report(self.records, [area(id="s1"), area(id="s2", unseen=""), area(image_time=day(9))], replace(base, kind="船舶 > タンカー"), self.levels)
        assert [a.id for a in s.areas] == ["s1"]
        assert [i.id for i in s.images] == ["d1", "d3"]

    def test_is_one_page_with_the_summary_counts_flows_and_areas_its_text_escaped(self):
        options = ReportOptions(title="週報", records=True)
        s = select_for_report(self.records, [area(note="港の上に雲")], options, self.levels)
        page = report_html(s, options, ReportContext("ローカル", "田中", day(25), self.levels, "data:image/jpeg;base64,AAAA"))
        assert "<title>週報</title>" in page
        assert "対象物 3 件（最新で所在 3・消失 0）・記録 4 件・画像 3 枚・不可範囲 1 件" in page
        assert '<img src="data:image/jpeg;base64,AAAA"' in page
        assert "タンカー&lt;A&gt;" in page and "タンカー<A>" not in page
        assert "港の上に雲" in page and "<h2>不可範囲</h2>" in page and "<h2>記録一覧</h2>" in page and "田中" in page
        made = int(datetime(2026, 10, 25, 12).timestamp() * 1000)
        assert report_file_name("週報 10/25", made) == "週報_10_25_20261025.html"

    def test_tells_its_going_from_its_staying_away_by_all_its_records(self):
        # 2026-12-18 (card 「画面と出力で不在に」): seen before the period, 消失 on day 2, still away on day 3 (不在); E not come
        # yet on day 2, seen on day 3.
        records = [obs(id="g1", object_id="G", object_name="G", image_id="d1", image_time=day(1)),
                   obs(id="g2", object_id="G", object_name="G", image_id="d2", image_time=day(2), present=False, activity=""),
                   obs(id="g3", object_id="G", object_name="G", image_id="d3", image_time=day(3), present=False, activity=""),
                   obs(id="e2", object_id="E", object_name="E", image_id="d2", image_time=day(2), present=False, activity=""),
                   obs(id="e3", object_id="E", object_name="E", image_id="d3", image_time=day(3))]
        options = ReportOptions(start=day(2) - 3600_000, end=day(4), records=True)
        s = select_for_report(records, [], options, self.levels)
        assert {f.name: [(st.present, st.away) for st in f.steps] for f in s.flows} == {"G": [(False, False), (False, True)],
                                                                                        "E": [(False, True), (True, False)]}
        page = report_html(s, options, ReportContext("ローカル", "田中", day(25), self.levels, ""))
        assert "対象物 2 件（最新で所在 1・消失 0・不在 1）" in page and "最新: 不在" in page
        # The records: G's going once, then 不在 (as E's before it came).
        assert page.count("<td>消失</td>") == 2 and page.count("<td>不在</td>") == 4


def test_three_and_four_points_measure_the_width():
    rear, front = [139.7, 35.6], [139.7, 35.6018]
    two = two_point(front, rear)
    # One side 15 m to the right: as wide again on the left; the centre stays on the line.
    side = offset(offset(rear, 60, 0), 15, math.pi / 2)
    m = side_points(front, rear, [side])
    assert m.length == pytest.approx(two.length) and m.heading == pytest.approx(0, abs=1e-9)
    assert m.width == pytest.approx(30, abs=0.01) and (m.lon, m.lat) == pytest.approx((two.lon, two.lat))
    # Both sides, 15 m right and 5 m left: 20 m wide, the centre 5 m to the right of the line.
    left = offset(offset(rear, 120, 0), 5, -math.pi / 2)
    m4 = side_points(front, rear, [side, left])
    assert m4.width == pytest.approx(20, abs=0.01)
    assert get_distance((two.lon, two.lat), (m4.lon, m4.lat)) == pytest.approx(5, abs=0.01) and m4.lon > two.lon
    # On the line: no width.
    assert side_points(front, rear, [offset(rear, 50, 0)]).width is None
    assert side_points(front, rear, []).width is None
    corners = outline_of(m4.lon, m4.lat, m4.length, m4.width, m4.heading)
    rl, fl, fr, rr = corners
    assert get_distance(rl, fl) == pytest.approx(m4.length, rel=1e-6) and get_distance(fl, fr) == pytest.approx(20, abs=0.01)
    assert fl[0] < fr[0] and fl[1] > rl[1]
    assert outline_of(0, 0, 10, None, 0) is None and outline_of(0, 0, 10, 5, None) is None


def _losing_answers(fake, times=1):
    """The fake saves the next `times` edits but the answer is lost (a timeout after the server applied them)."""
    real = fake.answer
    state = {"left": times}

    def answer(url, form):
        value = real(url, form)
        if url.endswith("/applyEdits") and state["left"] > 0:
            state["left"] -= 1
            raise EsriError("応答なし（タイムアウト）")
        return value

    fake.answer = answer


class TestEsriSavesTwiceAndTogether:
    def test_an_add_whose_answer_was_lost_is_not_added_again(self):
        """#73: saving again after a timeout changes the record the server already has."""
        fake, layer = esri_layer(ALL, DATES)
        store = EsriObservationStore(observation_store_of({"url": URL}, [], 0), EsriClient(fake))
        a = obs(id="lost")
        _losing_answers(fake)
        with pytest.raises(EsriError):
            store.save([a])
        assert len(layer.rows) == 1
        store.save([replace(a, note="もう一度")])
        assert len(layer.rows) == 1 and layer.rows[0]["attributes"]["NOTE"] == "もう一度"

    @pytest.mark.parametrize("lost", [False, True])
    def test_an_add_qt_sent_again_is_one_record_and_stays_deleted(self, lost):
        """The connection ended before the answer: the server holds the record three times, one of them known here."""
        fake, layer = esri_layer(ALL, DATES)
        store = EsriObservationStore(observation_store_of({"url": URL}, [], 0), EsriClient(fake))
        theirs = EsriObservationStore(observation_store_of({"url": URL}, [], 0), EsriClient(fake))
        store.save([obs(id="other")])
        a = obs(id="again")
        store.expect_new(["again"])
        sent_again(fake, 3, lost)
        if lost:
            with pytest.raises(EsriError):
                store.save([a])
        else:
            store.save([a])
        assert len(layer.rows) == 4
        # Deleted before any read: the others do not bring it back.
        store.remove([a])
        assert [r["attributes"]["DELETED_AT"] is not None for r in layer.rows if r["attributes"]["OBS_ID"] == "again"] == [True]
        assert {o.id for o in theirs.load() if o.deleted_at is None} == {"other"}

    def test_a_record_changed_by_someone_else_is_not_overwritten(self):
        """#74: the 更新日時 read is checked before an update."""
        fake, layer = esri_layer(ALL, DATES)
        config = observation_store_of({"url": URL}, [], 0)
        mine, theirs = EsriObservationStore(config, EsriClient(fake)), EsriObservationStore(config, EsriClient(fake))
        mine.save([obs(id="r1", note="最初")])
        [a] = mine.load()
        [b] = theirs.load()
        theirs.save([replace(b, note="ほかの人", updated_at=day(25))])
        with pytest.raises(ConflictError):
            mine.save([replace(a, note="自分", updated_at=day(26))])
        assert layer.rows[0]["attributes"]["NOTE"] == "ほかの人"
        # Read again, then it saves.
        [a] = mine.load()
        mine.save([replace(a, note="自分", updated_at=day(27))])
        assert layer.rows[0]["attributes"]["NOTE"] == "自分"

    def test_an_area_add_whose_answer_was_lost_is_not_added_again(self):
        fake = FakeEsri()
        url = "https://x/FeatureServer/1"
        layer = fake.add_layer(url, FakeLayer({n: "esriFieldTypeDate" if n.endswith("_AT") else "esriFieldTypeString"
                                               for n in ("AREA_ID", "IMAGE_ID", "UNSEEN_REASON", "CREATED_AT", "UPDATED_AT")}, "esriGeometryPolygon"))
        store = EsriAreaStore("不可範囲", area_store_of(url, [], "a"), EsriClient(fake))
        _losing_answers(fake)
        with pytest.raises(EsriError):
            store.save([area(id="A1")])
        store.save([area(id="A1")])
        assert len(layer.rows) == 1

    def test_the_taxonomy_sends_only_the_classes_changed_here(self):
        """#74: a class someone else changed is not written back with the old content."""
        fake = FakeEsri()
        layer = fake.add_layer(TABLE, FakeLayer({n: "esriFieldTypeString" for n in ("PATH", "MEMBERS", "SORT_ORDER")}, ""))
        layer.add({"PATH": "船舶", "MEMBERS": "", "SORT_ORDER": 0})
        layer.add({"PATH": "航空機", "MEMBERS": "", "SORT_ORDER": 1})
        mine, theirs = taxonomy_store(fake), taxonomy_store(fake)
        taxa = mine.load()
        other = theirs.load()
        theirs.save([other[0], replace(other[1], members=["F-15"])])
        mine.save([replace(taxa[0], members=["護衛艦"]), taxa[1]])
        rows = {r["attributes"]["PATH"]: r["attributes"]["MEMBERS"] for r in layer.rows}
        assert rows == {"船舶": "護衛艦", "航空機": "F-15"}
        before = len(fake.asked)
        mine.save([replace(taxa[0], members=["護衛艦"]), taxa[1]])
        assert not any(u.endswith("/applyEdits") for u, _ in fake.asked[before:])  # nothing changed: nothing sent

    def test_two_people_on_one_class_and_on_one_that_goes(self):
        """
        2026-12-28: a class added put back the activities someone had given another since (its order moves with it),
        and a class someone had deleted stopped every save after.
        """
        fake = FakeEsri()
        layer = fake.add_layer(TABLE, FakeLayer({n: "esriFieldTypeString" for n in ("PATH", "ACTIVITIES", "PHOTOS", "SORT_ORDER")}, ""))
        for i, path in enumerate(("船舶", "航空機", "車両", "建物")):
            layer.add({"PATH": path, "ACTIVITIES": "", "SORT_ORDER": i})
        mine = taxonomy_store(fake)
        taxa = mine.load()
        rows = {r["attributes"]["PATH"]: r["attributes"] for r in layer.rows}
        rows["車両"]["ACTIVITIES"] = "走行,駐車"  # by someone else, and 航空機 deleted
        layer.rows = [r for r in layer.rows if r["attributes"]["PATH"] != "航空機"]
        # Added first: every class after it only moves.
        mine.save([Taxon(["自分の分類"]), *taxa])
        assert [(p, rows[p]["ACTIVITIES"], rows[p]["SORT_ORDER"]) for p in ("車両", "建物")] == [("車両", "走行,駐車", 3), ("建物", "", 4)]
        assert mine.gone == ["航空機"] and [r["attributes"]["PATH"] for r in layer.rows] == ["船舶", "車両", "建物", "自分の分類"]
        # What is changed of a class goes, what someone else changed of it stays.
        mine.save([Taxon(["自分の分類"]), taxa[0], replace(taxa[2], photos=["a.jpg"]), taxa[3]])
        assert (rows["車両"]["PHOTOS"], rows["車両"]["ACTIVITIES"]) == ("a.jpg", "走行,駐車") and mine.gone == []
        # A class changed here that is gone: said so (its change has nowhere to go).
        layer.rows = [r for r in layer.rows if r["attributes"]["PATH"] != "建物"]
        with pytest.raises(EsriError) as said:
            mine.save([Taxon(["自分の分類"]), taxa[0], replace(taxa[2], photos=["a.jpg"]), replace(taxa[3], photos=["b.jpg"])])
        assert said.value.code == "E302" and "建物" in str(said.value)
        # One deleted here that is gone already: done.
        layer.rows = [r for r in layer.rows if r["attributes"]["PATH"] != "船舶"]
        mine.save([Taxon(["自分の分類"]), replace(taxa[2], photos=["a.jpg"])])
        assert [r["attributes"]["PATH"] for r in layer.rows] == ["車両", "自分の分類"]


def test_an_area_the_server_keeps_stays_known():
    """#81: an area whose delete was refused is not forgotten (it would come back on reading)."""
    fake = FakeEsri()
    url = "https://x/FeatureServer/1"
    fake.add_layer(url, FakeLayer({n: "esriFieldTypeString" for n in ("AREA_ID", "IMAGE_ID", "UNSEEN_REASON")}, "esriGeometryPolygon"))
    store = EsriAreaStore("不可範囲", area_store_of(url, [], "a"), EsriClient(fake))
    a = area(id="KEEP")
    store.save([a])
    oid = store.oids["KEEP"]
    fake.fail_next = {"deleteResults": [{"objectId": oid, "success": False, "error": {"description": "ロック中"}}]}
    with pytest.raises(EsriError, match="不可範囲・誤検出 1 件の削除をサーバーが受け付けない［E305］") as said:
        store.remove([a])
    assert "ロック中" in said.value.detail and store.oids["KEEP"] == oid
    assert store.remove([a]) == [] and "KEEP" not in store.oids
