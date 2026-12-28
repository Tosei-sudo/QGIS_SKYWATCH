"""
新着画像（ブラウザ） (core/feed.py, tsudo 2026-12-12): the conditions set on the page,
what MIKAGE keeps of them (saved, last), the search and its cards (判読済み and
画像の評価 too), a card's files and features, the thumbnail, the commands; and its
addresses on the page's server (core/analysis_server.py).
"""
from __future__ import annotations

import http.client
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone

import pytest

from mikage.core.analysis_server import AnalysisServer
from mikage.core.catalog.config import catalog_of
from mikage.core.esri import EsriClient
from mikage.core.feed import (
    DEFAULT_INTERVAL, MAX_IMAGES, Feed, FeedError, FeedStore, PlainEnv, conditions_of, interval_of, record_counts,
    search_of,
)
from mikage.core.obs.model import ObservationStoreConfig
from mikage.tests.feed_page import image_key, page_search
from mikage.tests.fake_esri import FakeEsri, FakeLayer

URL = "https://gis.example/arcgis/rest/services/{}/FeatureServer/0"
OBS = "https://gis.example/arcgis/rest/services/Obs/FeatureServer/0"
PLACES = "https://gis.example/arcgis/rest/services/Places/FeatureServer/0"
DONE = "https://gis.example/arcgis/rest/services/Work/FeatureServer/3"
REVIEWS = "https://gis.example/arcgis/rest/services/Work/FeatureServer/2"
TYPES = {"IMG_ID": "esriFieldTypeString", "ACQ": "esriFieldTypeDate", "SENSOR": "esriFieldTypeString", "PATH": "esriFieldTypeString",
         "NOTE": "esriFieldTypeString"}


def utc(*args) -> int:
    return int(datetime(*args, tzinfo=timezone.utc).timestamp() * 1000)


def ring(x0, y0, x1, y1):
    return {"rings": [[[x0, y0], [x0, y1], [x1, y1], [x1, y0], [x0, y0]]]}


def catalog(label, name, **more):
    value = {"label": label, "url": URL.format(name),
             "fields": {"id": "IMG_ID", "acquired": "ACQ", "sensor": "SENSOR", "source": "PATH", **more.pop("fields", {})},
             "columns": [{"field": "NOTE", "label": "備考"}], **more}
    if value.get("imageFiles") is False:
        del value["fields"]["source"]
    problems: list[str] = []
    c = catalog_of(value, problems, 0)
    assert problems == [], problems
    return c


@dataclass
class Where:
    place: str
    files: list = field(default_factory=list)
    more: bool = False


class Env:
    def __init__(self, catalogs, fake, store=None):
        self._catalogs, self.fake, self.store = catalogs, fake, store
        self.commands = []
        self.looked = []
        self.where = {}
        self.shapes = {("region", "港"): {"rings": ring(139.6, 35.2, 139.7, 35.3)["rings"]},
                       ("interest", "岸壁"): {"points": [[139.65, 35.25]]},
                       ("list", "定点"): {"rings": ring(139.6, 35.2, 139.7, 35.3)["rings"]},
                       ("layer", "layer-1"): {"paths": [[[139.6, 35.2], [139.7, 35.3]]]}}
        self.saved = []
        self.done = self.reviews = None
        self.person = "tsudo"

    def done_source(self):
        return self.done

    def view(self):
        return None

    def set_view(self, orientation, match):
        pass

    def review_source(self):
        return self.reviews

    def user(self):
        return self.person

    def ready(self):
        return None

    def catalogs(self):
        return self._catalogs

    def client(self):
        return EsriClient(self.fake)

    def files(self, record, catalog, cancelled):
        self.looked.append(record.id)
        found = self.where.get(record.id)
        if isinstance(found, Exception):
            raise found
        return found

    def sections(self, geometry):
        return [("自分の関心地域・地点（1 件）", [("本港", "#ff0000")])]

    def areas(self):
        from mikage.core.feed_areas import choices

        return choices(saved=self.saved, region=[{"id": "港", "name": "港", "category": ""}], layer=[], pending=["list"])

    def shape(self, area):
        from mikage.core.feed_areas import gone

        found = self.shapes.get((area["kind"], area["id"]))
        if found is None:
            raise FeedError(gone(area))
        return found, ["管理番号リスト「定点」で範囲に入れていない管理番号（見つからない: NA-9）"] if area["kind"] == "list" else []

    def save_area(self, name, rings):
        self.saved.append({"id": str(len(self.saved) + 1), "name": name, "parts": len(rings), "saved": ""})
        return self.saved[-1]

    def thumbnail(self, address):
        return b"\x89PNG-" + address.encode()

    def observation_store(self):
        return self.store

    def command(self, name, catalog, record, extra):
        self.commands.append((name, record.id, extra.get("files"), extra.get("closePrevious")))
        return {"message": "ok"}


def images_fake():
    fake = FakeEsri()
    layer = fake.add_layer(URL.format("A"), FakeLayer(TYPES, "esriGeometryPolygon"))
    layer.add({"IMG_ID": "OLD", "ACQ": utc(2026, 12, 1), "SENSOR": "S1", "PATH": "\\\\nas\\img\\OLD", "NOTE": "定期"}, ring(139.6, 35.2, 139.8, 35.4))
    layer.add({"IMG_ID": "NEW", "ACQ": utc(2026, 12, 10), "SENSOR": "S2", "PATH": "\\\\nas\\img\\NEW.tif"}, ring(139.6, 35.2, 139.8, 35.4))
    layer.add({"IMG_ID": "FAR", "ACQ": utc(2026, 12, 9), "SENSOR": "S1", "PATH": "x"}, ring(10, 10, 11, 11))
    obs = fake.add_layer(OBS, FakeLayer({"IMAGE_ID": "esriFieldTypeString", "DELETED_AT": "esriFieldTypeDate"}, "esriGeometryPoint"))
    obs.add({"IMAGE_ID": "OLD"}, {"x": 139.7, "y": 35.3})
    obs.add({"IMAGE_ID": "OLD"}, {"x": 139.7, "y": 35.3})
    obs.add({"IMAGE_ID": "OLD", "DELETED_AT": utc(2026, 12, 2)}, {"x": 139.7, "y": 35.3})
    places = fake.add_layer(PLACES, FakeLayer({"NAME": "esriFieldTypeString"}, "esriGeometryPolygon"))
    places.add({"NAME": "横須賀本港"}, ring(139.65, 35.25, 139.7, 35.3))
    done = fake.add_layer(DONE, FakeLayer({"IMAGE_ID": "esriFieldTypeString", "CATALOG_NAME": "esriFieldTypeString",
                                           "SENSOR": "esriFieldTypeString", "IMAGE_TIME": "esriFieldTypeDate",
                                           "DONE_USER": "esriFieldTypeString", "DONE_AT": "esriFieldTypeDate"}, None))
    done.ordered = True
    done.add({"IMAGE_ID": "OLD", "DONE_USER": "TSUDO", "DONE_AT": utc(2026, 12, 11, 20, 10)})
    done.add({"IMAGE_ID": "NEW", "DONE_USER": "sato", "DONE_AT": utc(2026, 12, 11, 21, 0)})
    reviews = fake.add_layer(REVIEWS, FakeLayer({k: "esriFieldTypeString" for k in (
        "REVIEW_ID", "IMAGE_ID", "NAMED_AREA_ID", "NAMED_AREA_NAME", "RATING", "REASONS")} | {"VISIBLE_PCT": "esriFieldTypeDouble"},
        "esriGeometryPolygon"))
    reviews.add({"REVIEW_ID": "R1", "IMAGE_ID": "OLD", "NAMED_AREA_ID": "NA-1", "NAMED_AREA_NAME": "横須賀本港", "RATING": "不可",
                 "VISIBLE_PCT": 20, "REASONS": "雲"})
    reviews.add({"REVIEW_ID": "R2", "IMAGE_ID": "OLD", "NAMED_AREA_ID": "NA-2", "NAMED_AREA_NAME": "長浦", "RATING": "可"})
    return fake


def sources(env):
    from mikage.core.image_done import done_source_of
    from mikage.core.image_reviews import review_source_of

    env.done, env.reviews = done_source_of(DONE, []), review_source_of(REVIEWS, [])


@pytest.fixture
def feed(tmp_path):
    c = catalog("画像", "A", footprintLayers=[{"label": "港湾", "url": PLACES, "fields": ["NAME"]}],
                thumbnail="https://thumbs.example/{id}.png")
    env = Env([c], images_fake(), ObservationStoreConfig("観測記録", OBS))
    f = Feed(env, FeedStore(str(tmp_path / "feed.sqlite")), now=lambda: datetime(2026, 12, 12, 12, 0))
    f.test_env = env
    return f


def test_the_page_conditions_are_checked_and_kept_as_mikage_reads_them():
    c = conditions_of({"catalog": " 画像 ", "area": {"kind": "drawn", "rings": [[[139, 35], [140, 35], [140, 36]]]},
                       "acquired": {"kind": "days", "days": "3"}, "registered": {"kind": "dates", "from": "2026-12-01T09:30", "to": "bad"},
                       "sensors": ["S1", "", "S1", 3], "maxAngle": 120, "azimuthFrom": 350, "azimuthTo": 370, "keyword": " 港 ",
                       "where": "1=1; DROP"})
    assert c["catalog"] == "画像" and c["area"] == {"kind": "drawn", "rings": [[[139, 35], [140, 35], [140, 36], [139, 35]]]}
    assert c["acquired"] == {"kind": "days", "days": 3} and c["registered"] == {"kind": "dates", "from": "2026-12-01 09:30", "to": ""}
    # What the page cannot set (SQL) is never taken; an angle out of range is left out; the azimuth goes round.
    assert c["sensors"] == ["S1"] and "maxAngle" not in c and (c["azimuthFrom"], c["azimuthTo"]) == (350, 10) and "where" not in c
    assert c["keyword"] == "港"
    # Nothing sent: the last 7 days, anywhere, every catalog's first entry.
    assert conditions_of(None) == {"catalog": "", "area": {"kind": "none"}, "acquired": {"kind": "days", "days": 7},
                                   "registered": {"kind": "none"}, "sensors": [], "keyword": ""}
    assert conditions_of({"area": {"kind": "map", "box": [140, 35, 139, 36]}})["area"] == {"kind": "map"}
    assert interval_of(10) == 10 and interval_of(0) == 0 and interval_of(7) == DEFAULT_INTERVAL and interval_of("x") == DEFAULT_INTERVAL


def test_the_last_days_are_counted_from_now_in_this_pcs_time():
    now = datetime(2026, 12, 12, 9, 15)
    s = search_of(conditions_of({"acquired": {"kind": "days", "days": 2}, "registered": {"kind": "days", "days": 0.5},
                                 "sensors": ["S1", "S2"]}), now)
    assert (s.acquired_from, s.acquired_to) == ("2026-12-10 09:15", "") and s.registered_from == "2026-12-11 21:15"
    assert s.sensor == "S1、S2"
    s = search_of(conditions_of({"acquired": {"kind": "dates", "from": "2026-12-01", "to": "2026-12-05"}}), now)
    assert (s.acquired_from, s.acquired_to) == ("2026-12-01", "2026-12-05")


def test_mikage_keeps_the_saved_and_last_conditions_and_what_was_read(tmp_path):
    store = FeedStore(str(tmp_path / "sub" / "feed.sqlite"))
    assert store.saved() == [] and store.last() is None
    store.save("横須賀", {"catalog": "画像"}, 10, now=1)
    store.save("厚木", {"acquired": {"kind": "days", "days": 1}}, 1, now=2)
    assert [(s["name"], s["interval"], s["conditions"]["catalog"]) for s in store.saved()] == [("厚木", 1, ""), ("横須賀", 10, "画像")]
    store.set_last({"conditions": {"catalog": "画像"}, "interval": 30, "name": "横須賀"})
    store.rename("横須賀", "横須賀港")
    assert store.last()["name"] == "横須賀港" and store.last()["interval"] == 30
    with pytest.raises(FeedError, match="もうある"):
        store.rename("厚木", "横須賀港")
    with pytest.raises(FeedError, match="名前"):
        store.save("  ", {}, 5)
    store.delete("横須賀港")
    assert [s["name"] for s in store.saved()] == ["厚木"] and store.last()["name"] == ""
    # Another start reads the same file.
    assert [s["name"] for s in FeedStore(store.path).saved()] == ["厚木"]


def test_the_search_gives_the_cards_oldest_first_with_records(feed):
    found = page_search(feed, {"area": {"kind": "map", "box": [139, 35, 140, 36]}, "acquired": {"kind": "days", "days": 30}})
    images = found["images"]
    # FAR is outside the map; the newest at the bottom (the page lays them out so).
    assert [i["id"] for i in images] == ["OLD", "NEW"] and found["catalog"] == "画像" and found["notes"] == []
    old, new = images
    # Without imageDone and imageReviews: no button, no ratings.
    assert old["key"] == "id:old" and old["markable"] is False and old["done"] is None and old["review"] is None
    # 観測記録 not deleted, by image id.
    assert old["records"] == 2 and new["records"] == 0
    assert old["rows"][0] == ["カタログ", "画像"] and ["備考", "定期"] in old["rows"] and old["files"] and old["thumb"] and old["details"]
    assert old["footprint"][0][0] == [139.6, 35.2] and found["area"]["rings"][0][0] == [139, 35]
    # The search went to the catalog with the last 30 days and the map's box.
    queries = [f for u, f in feed.test_env.fake.asked if u == URL.format("A") + "/query"]
    assert "ACQ >=" in queries[-1]["where"] and json.loads(queries[-1]["geometry"])["xmin"] == 139
    # A sensor narrows it; anywhere finds FAR too.
    assert [i["id"] for i in page_search(feed, {"sensors": ["S1"], "acquired": {"kind": "days", "days": 30}})["images"]] == ["OLD", "FAR"]


def test_the_cards_carry_the_persons_marks_and_the_images_ratings(feed):
    """判読済み (one's own, from imageDone) and 画像の評価 (imageReviews), read again at every search (tsudo 2026-12-18)."""
    sources(feed.test_env)
    found = page_search(feed, {"area": {"kind": "map", "box": [139, 35, 140, 36]}, "acquired": {"kind": "days", "days": 30}})
    old, new = found["images"]
    # The person's own mark only (user names compared in capitals): sato's mark of NEW is not tsudo's.
    assert old["markable"] is True and old["done"] == utc(2026, 12, 11, 20, 10) and new["done"] is None and new["markable"] is True
    # The catalog's 評価 column (one 不可 of two areas: 一部), a line a row, each named area's by its key.
    assert old["review"] == {"text": "一部（不可 1/2）", "rating": "一部", "lines": ["横須賀本港: 不可（可視率 20%・雲）", "長浦: 可"],
                             "whole": "", "areas": {"NA-1": "不可（可視率 20%・雲）", "NA-2": "可"}}
    assert new["review"] is None
    # A table that cannot be read: the cards without them, and why.
    from mikage.core.image_done import done_source_of
    from mikage.core.image_reviews import review_source_of

    feed.test_env.done = done_source_of(DONE.replace("/3", "/9"), [])
    feed.test_env.reviews = review_source_of(REVIEWS.replace("/2", "/8"), [])
    found = page_search(feed, {"area": {"kind": "map", "box": [139, 35, 140, 36]}, "acquired": {"kind": "days", "days": 30}})
    assert [i["done"] for i in found["images"]] == [None, None] and [i["markable"] for i in found["images"]] == [False, False]
    assert [n[:10] for n in found["notes"]] == ["判読済みの取得に失敗", "画像の評価の取得に失"]


def test_marking_done_and_taking_it_back_and_the_history(feed):
    env = feed.test_env
    sources(env)
    page_search(feed, {"acquired": {"kind": "days", "days": 30}})
    rows = lambda: [(r["attributes"]["IMAGE_ID"], r["attributes"]["DONE_USER"]) for r in env.fake.layers[DONE].rows]  # noqa: E731
    status, value, _k = feed.handle("POST", "/done", {}, {"keys": ["id:new", "id:far", "id:old"], "done": True})
    # OLD was marked already (kept, its time); NEW and FAR added with the catalog, sensor and acquisition time.
    assert status == 200 and value["done"]["id:old"] == utc(2026, 12, 11, 20, 10) and value["done"]["id:new"] > value["done"]["id:old"]
    assert rows() == [("OLD", "TSUDO"), ("NEW", "sato"), ("NEW", "tsudo"), ("FAR", "tsudo")]
    added = env.fake.layers[DONE].rows[2]["attributes"]
    assert (added["CATALOG_NAME"], added["SENSOR"], added["IMAGE_TIME"]) == ("画像", "S2", utc(2026, 12, 10))
    status, value, _k = feed.handle("GET", "/history", {"days": ["7"]}, None)
    assert status == 200 and value["days"] == 7 and [i["imageId"] for i in value["items"]][:2] in (["NEW", "FAR"], ["FAR", "NEW"])
    assert value["items"][0]["catalog"] == "画像" and value["cut"] is False
    # Taken back: only the person's rows.
    status, value, _k = feed.handle("POST", "/done", {}, {"keys": ["id:new"], "done": False})
    assert status == 200 and value["done"] == {"id:new": None} and value["wrote"] == [DONE] and ("NEW", "sato") in rows() and ("NEW", "tsudo") not in rows()
    # A card gone, or no table: told.
    assert feed.handle("POST", "/done", {}, {"keys": ["id:nothing"], "done": True})[1]["error"]["message"] == \
        "この画像はもう一覧になし（最新を取得）"
    env.done = None
    assert "imageDone" in feed.handle("POST", "/done", {}, {"keys": ["id:new"], "done": True})[1]["error"]["message"]
    assert "imageDone" in feed.handle("GET", "/history", {}, None)[1]["error"]["message"]
    status, value, _k = feed.handle("GET", "/state", {}, None)
    assert value["done"] is False and value["reviews"] is True and value["historyDays"] == 30


def test_the_shared_areas_lines_carry_their_keys_for_the_ratings():
    from mikage.core.feed import _lines, org_lines, review_value
    from mikage.core.named_areas import OrgArea

    areas = [OrgArea(id="NA-2", name="長浦", category="C1", rings=[]), OrgArea(id="", name="本港", rings=[])]
    lines = org_lines(areas)
    # In the card's order (by name); each with its key.
    assert sorted((t, k) for t, _c, k in lines) == [("本港", "名前:本港"), ("長浦", "NA-2")]
    assert _lines([("長浦", "#ff0000", "NA-2"), ("本港", None), "なし"]) == \
        [{"text": "長浦", "color": "#ff0000", "key": "NA-2"}, {"text": "本港", "color": None}, {"text": "なし", "color": None}]
    assert review_value([]) is None


def test_a_shared_area_of_interest_is_read_by_mikage_and_a_gone_one_is_told(feed):
    found = page_search(feed, {"area": {"kind": "region", "id": "港", "name": "港"}, "acquired": {"kind": "days", "days": 30}})
    assert [i["id"] for i in found["images"]] == ["OLD", "NEW"] and found["area"]["rings"][0][0] == [139.6, 35.2]
    with pytest.raises(FeedError, match="共有の関心地域「消えた」なし"):
        page_search(feed, {"area": {"kind": "region", "id": "x", "name": "消えた"}})
    with pytest.raises(FeedError, match="画像カタログ「ない」"):
        page_search(feed, {"catalog": "ない"})


def test_the_areas_chosen_of_mikages_are_read_at_each_search_with_their_notes(feed):
    """保存した範囲・個人の関心地域・地点・管理番号リスト・レイヤー (tsudo 2026-12-12 「全てほしいな」): the page names one, MIKAGE reads its shape."""
    queries = lambda: [f for u, f in feed.test_env.fake.asked if u == URL.format("A") + "/query"]  # noqa: E731
    found = page_search(feed, {"area": {"kind": "interest", "id": "岸壁", "name": "サンプルの岸壁"}, "acquired": {"kind": "days", "days": 30}})
    assert [i["id"] for i in found["images"]] == ["OLD", "NEW"] and found["area"] == {"points": [[139.65, 35.25]]}
    assert queries()[-1]["geometryType"] == "esriGeometryMultipoint"
    found = page_search(feed, {"area": {"kind": "list", "id": "定点", "name": "定点"}, "acquired": {"kind": "days", "days": 30}})
    assert found["notes"] == ["管理番号リスト「定点」で範囲に入れていない管理番号（見つからない: NA-9）"]
    found = page_search(feed, {"area": {"kind": "layer", "id": "layer-1", "name": "航路", "selectedOnly": True}, "acquired": {"kind": "days", "days": 30}})
    assert queries()[-1]["geometryType"] == "esriGeometryPolyline" and found["conditions"]["area"]["selectedOnly"] is True
    with pytest.raises(FeedError, match="保存した範囲「前の範囲」なし"):
        page_search(feed, {"area": {"kind": "saved", "id": "9", "name": "前の範囲"}})
    # An area named by nothing is no area; what the page sends of it is kept as MIKAGE reads it.
    assert conditions_of({"area": {"kind": "saved", "id": " "}})["area"] == {"kind": "none"}
    assert conditions_of({"area": {"kind": "list", "id": "定点", "name": "定点", "rings": [[1, 2]]}})["area"] == \
        {"kind": "list", "id": "定点", "name": "定点"}
    assert conditions_of({"area": {"kind": "layer", "id": "l", "selectedOnly": "yes"}})["area"]["selectedOnly"] is False


def test_the_areas_offered_and_an_area_drawn_saved(feed):
    status, value, _k = feed.handle("GET", "/areas", {}, None)
    assert status == 200 and value["region"][0]["id"] == "港" and value["interest"] is None and value["pending"] == ["list"]
    assert value["labels"]["saved"] == "保存した範囲" and value["layer"] == []
    status, value, _k = feed.handle("POST", "/areas/save", {}, {"name": "湾の入口", "rings": [[[139, 35], [139.1, 35], [139.1, 35.1]]]})
    assert status == 200 and value["saved"]["name"] == "湾の入口" and value["areas"]["saved"][0]["name"] == "湾の入口"
    assert feed.handle("POST", "/areas/save", {}, {"name": "x", "rings": [[[139, 35]]]})[1]["error"]["message"] == \
        "頂点が 3 つ以上の範囲だけ保存可能"
    assert feed.handle("POST", "/areas/save", {}, {"name": " ", "rings": [[[139, 35], [139.1, 35], [139.1, 35.1]]]})[1]["error"]["message"] == \
        "範囲の名前を入力"


def test_a_large_shape_is_drawn_on_the_page_as_its_box():
    from mikage.core.feed_areas import MAX_SHOWN_POINTS, polygon, shown, side_by_side

    big = {"points": [[139 + i / MAX_SHOWN_POINTS, 35] for i in range(MAX_SHOWN_POINTS + 1)] + [[139.5, 36]]}
    assert shown(big) == {"rings": [[[139, 35], [140, 35], [140, 36], [139, 36], [139, 35]]], "box": True}
    assert shown({"paths": [[[1, 2], [3, 4]]]}) == {"paths": [[[1, 2], [3, 4]]]} and shown(None) is None
    # Rings of an area of several parts with a hole: outer rings clockwise, the hole the other way (as Esri wants).
    outer, hole = ring(0, 0, 10, 10)["rings"][0], ring(2, 2, 3, 3)["rings"][0]
    rings = polygon([outer, hole])["rings"]
    assert len(rings) == 2 and rings[0][0] == [0, 0]
    # Without QGIS, a list's areas side by side: one inside another is not its hole.
    assert len(side_by_side([[outer], [hole]])["rings"]) == 2 and side_by_side([]) is None


def test_every_catalog_together_leaves_out_one_without_the_condition(tmp_path):
    fake = images_fake()
    other = fake.add_layer(URL.format("B"), FakeLayer({"IMG_ID": "esriFieldTypeString", "ACQ": "esriFieldTypeDate"}, "esriGeometryPolygon"))
    other.add({"IMG_ID": "new", "ACQ": utc(2026, 12, 10)}, ring(139.6, 35.2, 139.8, 35.4))
    other.add({"IMG_ID": "LEDGER", "ACQ": utc(2026, 12, 11)}, ring(139.6, 35.2, 139.8, 35.4))
    a = catalog("画像", "A", group="衛星")
    b = catalog("台帳", "B", group="衛星", imageFiles=False, fields={"sensor": None})
    env = Env([a, b], fake)
    f = Feed(env, FeedStore(str(tmp_path / "f.sqlite")), now=lambda: datetime(2026, 12, 12))
    found = page_search(f, {"acquired": {"kind": "days", "days": 30}, "area": {"kind": "map", "box": [139, 35, 140, 36]}})
    # The group's versions of an image as one (the one with the file first); no store: no counts.
    assert [(i["id"], i["catalog"]) for i in found["images"]] == [("OLD", "画像"), ("NEW", "画像"), ("LEDGER", "台帳")]
    assert found["images"][1]["rows"][0] == ["カタログ", "画像・台帳"] and found["images"][0]["records"] is None
    assert found["images"][2]["files"] is False
    with_sensor = page_search(f, {"acquired": {"kind": "days", "days": 30}, "sensors": ["S2"]})
    assert [i["id"] for i in with_sensor["images"]] == ["NEW"] and "台帳: センサーの属性がないため対象外" in with_sensor["notes"]


def test_the_page_searches_by_mikages_plan_and_mikage_reads_a_card_only_when_it_needs_it(feed):
    """
    2026-12-19 (tsudo 「画像カタログの検索とか回るとミカゲ側がちと重くなる」): the page asks the catalog
    itself. MIKAGE gives the query (plan: no catalog query of its own), keeps what the page found
    (marks: no catalog query either), and reads the records of a page of cards at once when one is needed.
    """
    asked = feed.test_env.fake.asked
    queries = lambda: [f for u, f in asked if u == URL.format("A") + "/query"]  # noqa: E731
    plan = feed.plan({"acquired": {"kind": "days", "days": 30}, "area": {"kind": "map", "box": [139, 35, 140, 36]}})
    (one,) = plan["catalogs"]
    assert queries() == [] and plan["max"] == MAX_IMAGES and plan["area"]["rings"][0][0] == [139, 35]
    assert one["params"]["geometryType"] == "esriGeometryEnvelope" and one["params"]["outSR"] == "4326"
    assert one["order"] == "ACQ" and one["paging"] is True and one["objectIdField"] == "OBJECTID"
    assert one["fields"]["sensor"] == "SENSOR" and one["source"] == ["PATH"] and one["columns"] == [{"field": "NOTE", "label": "備考"}]
    assert one["azimuthRules"] == []
    assert one["labels"]["acquired"] == "撮像日時" and one["thumb"] and one["sections"] and plan["personal"]
    rows = {r["attributes"]["IMG_ID"]: r["attributes"]["OBJECTID"] for r in feed.test_env.fake.layers[URL.format("A")].rows}
    found = [{"key": f"id:{i.lower()}", "id": i, "sensor": "S1", "acquired": 1, "versions": [{"catalog": "画像", "oid": oid}], "stamp": "a"}
             for i, oid in rows.items()]
    marks = feed.marks({"images": found})
    assert queries() == [] and marks["records"] == {"OLD": 2} and marks["done"] is None and marks["reviews"] is None
    # One card's thumbnail: the records of every card found not read yet, in one question
    feed.thumb("id:new")
    assert len(queries()) == 1 and sorted(queries()[0]["objectIds"].split(",")) == sorted(str(o) for o in rows.values())
    feed.details("id:old")
    feed.thumb("id:far")
    assert len(queries()) == 1
    # Found again with other attributes (another stamp): read again
    feed.marks({"images": [{**found[0], "stamp": "b"}]})
    feed.thumb(found[0]["key"])
    assert len(queries()) == 2
    # Not one the page found, or bad: nothing to read
    with pytest.raises(FeedError, match="もう一覧になし"):
        feed.thumb("id:nothing")
    assert feed.marks({"images": [{"key": "x", "versions": [{"catalog": "画像", "oid": "a"}]}, 3]})["records"] == {}
    with pytest.raises(FeedError, match="画像の一覧なし"):
        feed.marks({})


def test_a_cards_files_and_features_are_found_once(feed):
    page_search(feed, {"acquired": {"kind": "days", "days": 30}})
    env = feed.test_env
    env.where["NEW"] = Where("\\\\nas\\img\\NEW.tif")
    env.where["OLD"] = Where("\\\\nas\\img\\OLD", ["a/OLD_1.tif", "a/OLD_2.tif"], more=True)
    details = feed.details("id:old")
    assert details["files"] == {"names": ["a/OLD_1.tif", "a/OLD_2.tif"], "more": True}
    assert details["sections"][0] == {"heading": "自分の関心地域・地点（1 件）", "lines": [{"text": "本港", "color": "#ff0000"}]}
    assert details["sections"][1] == {"heading": "港湾（1 件）", "lines": [{"text": "横須賀本港", "color": None}]}
    feed.details("id:old")
    assert env.looked == ["OLD"] and sum(1 for u, _f in env.fake.asked if u == PLACES + "/query") == 1
    assert feed.details("id:new")["files"] == {"names": ["NEW.tif"], "more": False}
    # A failure is told and looked for again next time.
    env.where["FAR"] = ValueError("フォルダが見つからない")
    assert feed.details("id:far")["files"] == {"names": [], "problem": "フォルダが見つからない"}
    env.where["FAR"] = Where("x")
    assert feed.details("id:far")["files"]["names"] == ["x"]
    with pytest.raises(FeedError, match="もう一覧になし"):
        feed.details("id:nothing")


def test_a_card_is_read_again_after_a_new_settings_file(feed):
    """tsudo 2026-12-28: 公開した設定を読み込んでも、カードの画像ファイルは QGIS を起動し直すまで前の `imagePatterns` のまま。"""
    page_search(feed, {"acquired": {"kind": "days", "days": 30}})
    env = feed.test_env
    before = list(env._catalogs)
    env.where["OLD"] = Where("\\\\nas\\img\\OLD", ["PAN/1_P.tif", "PAN/2_P.tif"])
    assert feed.details("id:old")["files"]["names"] == ["PAN/1_P.tif", "PAN/2_P.tif"]
    feed.details("id:new")
    # Another settings file read: its catalogs are made anew (the image is by another attribute, say).
    env._catalogs = [catalog("画像", "A", fields={"sensor": "NOTE"})]
    env.where["OLD"] = Where("\\\\nas\\img\\OLD", ["MS/1_M.tif"])
    asked = len(env.fake.asked)
    # A number into the names shown before does not pick one of today's: MIKAGE looks for the files itself (and asks).
    feed.command("open", {"key": "id:old", "files": [1]})
    assert env.commands[-1] == ("open", "OLD", None, False)
    details = feed.details("id:old")
    assert details["files"]["names"] == ["MS/1_M.tif"] and [s["heading"] for s in details["sections"]] == ["自分の関心地域・地点（1 件）"]
    # Every card's record read again at once (the layer's information and one question), by today's attributes.
    feed.details("id:new")
    assert sum(1 for u, f in env.fake.asked[asked:] if u.endswith("/query") and "objectIds" in f) == 1
    known = feed._known["id:old"]
    assert known.catalog is env._catalogs[0] and known.record.sensor == "定期" and known.catalog not in before
    assert feed.details("id:old")["files"]["names"] == ["MS/1_M.tif"] and env.looked == ["OLD", "NEW", "OLD", "NEW"]


def test_the_commands_take_numbers_into_mikages_own_file_list(feed):
    page_search(feed, {"acquired": {"kind": "days", "days": 30}})
    env = feed.test_env
    env.where["OLD"] = Where("\\\\nas\\img\\OLD", ["a/OLD_1.tif", "a/OLD_2.tif"])
    feed.details("id:old")
    assert feed.command("open", {"key": "id:old", "files": [1, 7, "a"], "closePrevious": True})["ok"]
    assert env.commands[-1] == ("open", "OLD", ["a/OLD_2.tif"], True)
    with pytest.raises(FeedError, match="チェックなし"):
        feed.command("open", {"key": "id:old", "files": []})
    feed.command("open", {"key": "id:new"})
    assert env.commands[-1] == ("open", "NEW", None, False)
    feed.command("map", {"key": "id:far"})
    # None of them marks the image 判読済み (tsudo 2026-12-18: the person says when).
    assert not [u for u, f in env.fake.asked if u.startswith(DONE)]
    # 「ファイルなしで記録」 is for a catalog without files only.
    with pytest.raises(FeedError, match="画像ファイルのある"):
        feed.command("record", {"key": "id:new"})


def test_the_thumbnail_comes_through_mikage(feed):
    page_search(feed, {"acquired": {"kind": "days", "days": 30}})
    status, body, kind = feed.handle("GET", "/thumb", {"key": ["id:new"]}, None)
    assert status == 200 and kind == "image/png" and body == b"\x89PNG-https://thumbs.example/NEW.png"


def test_the_records_are_counted_by_the_server(feed):
    client = EsriClient(images_fake())
    assert record_counts(client, ObservationStoreConfig("観測記録", OBS), ["OLD", "NEW", " OLD "]) == {"OLD": 2}
    asked = [f for u, f in client.transport.asked if u == OBS + "/query"][-1]
    assert "DELETED_AT IS NULL" in asked["where"] and asked["groupByFieldsForStatistics"] == "IMAGE_ID"


def test_how_the_map_is_turned_is_read_and_chosen(tmp_path):
    """「向き」・「投影法を画像に合わせる」 (tsudo 2026-12-22): on the page as MIKAGE has them, either chosen alone."""
    env = PlainEnv(lambda: {}, lambda url, form: {})
    feed = Feed(env, FeedStore(str(tmp_path / "v.sqlite")))
    view = feed.handle("GET", "/state", {}, None)[1]["view"]
    assert view == {"orientation": "north", "matchCrs": False, "orientations": [
        {"id": "north", "label": "北が上"}, {"id": "look", "label": "撮像方向が上（衛星が下）"},
        {"id": "satellite", "label": "衛星が上（撮像方向が下）"}, {"id": "flight", "label": "進行方向が上（SAR）"}]}
    assert feed.handle("POST", "/view", {}, {"orientation": "flight"})[1]["orientation"] == "flight"
    view = feed.handle("POST", "/view", {}, {"matchCrs": True})[1]
    assert (view["orientation"], view["matchCrs"]) == ("flight", True) and feed.handle("GET", "/view", {}, None)[1] == view
    status, value, _k = feed.handle("POST", "/view", {}, {"orientation": "up"})
    assert status == 400 and "向き" in value["error"]["message"] and env.map_view == ("flight", True)
    # QGIS busy: nothing on the page's first answer (its boxes not shown), why when asked again.
    env.map_view = None
    assert feed.handle("GET", "/state", {}, None)[1]["view"] is None
    assert "応答しない" in feed.handle("GET", "/view", {}, None)[1]["error"]["message"]


def test_saving_renaming_and_deleting_through_the_addresses(feed):
    status, value, _k = feed.handle("POST", "/save", {}, {"name": "横須賀", "conditions": {"catalog": "画像"}, "interval": 1})
    assert status == 200 and value["name"] == "横須賀" and feed.store.last()["name"] == "横須賀"
    status, value, _k = feed.handle("POST", "/rename", {}, {"name": "横須賀", "to": "横須賀港"})
    assert [s["name"] for s in value["saved"]] == ["横須賀港"] and value["last"]["name"] == "横須賀港"
    status, value, _k = feed.handle("POST", "/rename", {}, {"name": "ない", "to": "x"})
    assert status == 400 and "ない" in value["error"]["message"]
    status, value, _k = feed.handle("GET", "/state", {}, None)
    assert value["catalogs"][0]["label"] == "画像" and value["catalogs"][0]["roles"]["sensor"] == "センサー"
    assert value["saved"][0]["name"] == "横須賀港" and value["areas"]["region"][0]["id"] == "港" and value["observations"] is True
    assert value["maxImages"] == MAX_IMAGES
    assert feed.handle("POST", "/nothing", {}, {})[0] == 404


# ---- on the page's server ---------------------------------------------------------------------------


def request(s, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", s.port, timeout=10)
    h = {"Host": f"127.0.0.1:{s.port}", "Sec-Fetch-Site": "same-origin", **(headers or {})}
    data = json.dumps(body).encode() if body is not None else None
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    out = r.status, dict(r.getheaders()), r.read()
    c.close()
    return out


def test_the_feed_addresses_on_the_server(feed):
    s = AnalysisServer(lambda: b"<!doctype html>", lambda: {"name": "c", "config": {}, "problem": ""}, lambda u, p: {}, feed=feed)
    try:
        status, _h, body = request(s, "GET", "/mikage/feed/state")
        assert status == 200 and json.loads(body)["catalogs"][0]["label"] == "画像"
        origin = {"Origin": f"http://127.0.0.1:{s.port}"}
        # The page's search: MIKAGE's plan (the query the page sends the catalog), what it found (marks), then the cards
        status, _h, body = request(s, "POST", "/mikage/feed/plan", {"conditions": {"acquired": {"kind": "days", "days": 30}}}, origin)
        plan = json.loads(body)
        assert status == 200 and [c["label"] for c in plan["catalogs"]] == ["画像"] and plan["catalogs"][0]["url"] == URL.format("A")
        assert "ACQ >=" in plan["catalogs"][0]["params"]["where"] and plan["catalogs"][0]["fields"]["id"] == "IMG_ID"
        new_oid = next(r["attributes"]["OBJECTID"] for r in feed.test_env.fake.layers[URL.format("A")].rows if r["attributes"]["IMG_ID"] == "NEW")
        status, _h, body = request(s, "POST", "/mikage/feed/marks",
                                   {"images": [{"key": "id:new", "id": "NEW", "versions": [{"catalog": "画像", "oid": new_oid}]}]}, origin)
        assert status == 200 and json.loads(body)["records"] == {}
        status, headers, body = request(s, "GET", "/mikage/feed/thumb?key=id%3Anew")
        assert status == 200 and headers["Content-Type"] == "image/png" and body.startswith(b"\x89PNG")
        # Another page can neither command MIKAGE nor ask it.
        sources(feed.test_env)
        rows = lambda: [r["attributes"]["IMAGE_ID"] for r in feed.test_env.fake.layers[DONE].rows]  # noqa: E731
        assert request(s, "POST", "/mikage/feed/done", {"keys": ["id:new"], "done": True}, {"Origin": "http://evil.example"})[0] == 403
        assert rows() == ["OLD", "NEW"]
        assert request(s, "GET", "/mikage/feed/state", headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
        status, _h, body = request(s, "POST", "/mikage/feed/done", {"keys": ["id:new"], "done": True}, origin)
        assert status == 200 and json.loads(body)["done"]["id:new"] > 0 and rows() == ["OLD", "NEW", "NEW"]
        status, _h, body = request(s, "GET", "/mikage/feed/history?days=3650")
        assert status == 200 and [i["imageId"] for i in json.loads(body)["items"]][0] == "NEW" and json.loads(body)["days"] == 366
        status, _h, body = request(s, "POST", "/mikage/feed/plan", {"conditions": {"catalog": "ない"}}, origin)
        assert status == 400 and "ない" in json.loads(body)["error"]["message"]
    finally:
        s.stop()
    plain = AnalysisServer(lambda: b"<!doctype html>", lambda: {"name": "c", "config": {}, "problem": ""}, lambda u, p: {})
    try:
        status, _h, body = request(plain, "GET", "/mikage/feed/state")
        assert status == 404 and "新着画像" in json.loads(body)["error"]["message"]
    finally:
        plain.stop()


def test_without_qgis_the_commands_are_kept(tmp_path):
    fake = images_fake()
    config = {"imageCatalogs": [{"label": "画像", "url": URL.format("A"),
                                 "fields": {"id": "IMG_ID", "acquired": "ACQ", "sensor": "SENSOR", "source": "PATH"}}]}

    def ask(url, form):
        return json.loads(fake(url, form))

    env = PlainEnv(lambda: {"config": config}, ask)
    assert env.ready() is None and [c.label for c in env.catalogs()] == ["画像"] and env.observation_store() is None
    # The settings file read again only when it says something else (what is known of an image goes by it).
    [c] = env.catalogs()
    assert env.catalogs()[0] is c
    config["imageCatalogs"][0]["label"] = "別の画像"
    assert [x.label for x in env.catalogs()] == ["別の画像"]
    config["imageCatalogs"][0]["label"] = "画像"
    f = Feed(env, FeedStore(str(tmp_path / "f.sqlite")))
    images = page_search(f, {"acquired": {"kind": "none"}})["images"]
    assert [i["id"] for i in images] == ["OLD", "FAR", "NEW"]
    f.command("map", {"key": image_key_of(images, "NEW")})
    assert env.commands == [{"name": "map", "id": "NEW", "catalog": "画像"}]
    # Thumbnails: a file read, a URL fetched (not without `fetch`), a failure told.
    (tmp_path / "t.png").write_bytes(b"\x89PNG\r\n\x1a\nfile")
    assert env.thumbnail(str(tmp_path / "t.png")).endswith(b"file") and env.thumbnail("https://ql.example/a.png") is None
    fetched = PlainEnv(lambda: {"config": config}, ask, lambda url: b"\x89PNG\r\n\x1a\n" + url.encode())
    assert fetched.thumbnail("https://ql.example/a.png").endswith(b"a.png")
    with pytest.raises(FeedError, match="サムネイルは取得不可"):
        env.thumbnail(str(tmp_path / "none.png"))
    # The image's file as the record writes it: there (its name on the card), not there (why), a URL as it is.
    from mikage.core.catalog.search import record_of

    c = env.catalogs()[0]
    (tmp_path / "NEW.tif").write_bytes(b"x")
    here = env.files(record_of({"attributes": {"IMG_ID": "NEW", "PATH": str(tmp_path / "NEW.tif")}}, c), c, lambda: False)
    assert here.place == str(tmp_path / "NEW.tif") and here.files == [] and not here.more
    with pytest.raises(FeedError, match="ファイルなし"):
        env.files(record_of({"attributes": {"IMG_ID": "OLD", "PATH": str(tmp_path / "OLD.tif")}}, c), c, lambda: False)
    assert env.files(record_of({"attributes": {"IMG_ID": "U", "PATH": "https://cog.example/U.tif"}}, c), c, lambda: False).place == \
        "https://cog.example/U.tif"
    assert env.files(record_of({"attributes": {"IMG_ID": "N"}}, c), c, lambda: False) is None


def image_key_of(images, image_id):
    return next(i["key"] for i in images if i["id"] == image_id)


def test_image_keys_are_the_ids_as_versions_match_them():
    c = catalog("画像", "A")
    from mikage.core.catalog.search import record_of

    assert image_key(record_of({"attributes": {"IMG_ID": " Ａbc ", "OBJECTID": 3}}, c), c) == "id:abc"
    no_id = catalog("画像", "B", fields={"id": None})
    assert image_key(record_of({"attributes": {"OBJECTID": 3}}, no_id), no_id) == f"oid:{URL.format('B').lower()}#3"
