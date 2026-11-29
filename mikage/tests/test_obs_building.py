"""
建物 ID of 観測記録 (建物台帳 段階 2, tsudo 2026-11-29 「全部」): a record is
at a building of the ledger (BUILDING_ID). The form says it (FormValues.building:
'' not said, NO_BUILDING taken off), a thing carried over keeps its last one's,
the stores keep it (local always, an Esri layer with the field), a query asks by
it, and the buildings near a point are found nearest first.
"""
import math
from datetime import datetime, timezone

import pytest

from mikage.core import buildings as bl
from mikage.core.esri import EsriClient
from mikage.core.gpkg import open_local
from mikage.core.obs.api import NO_BUILDING, record_out
from mikage.core.obs.book import FormValues, ObservationBook, ObservedImage, Prefs
from mikage.core.obs.export import RECORD_SOURCES
from mikage.core.obs.model import Observation, ObservationVocabulary, observation_store_of
from mikage.core.obs.scope import RecordQuery
from mikage.core.obs.stores import EsriObservationStore, LocalAreaStore, LocalObservationStore, LocalTaxonomyStore, building_supported
from mikage.tests.fake_esri import FakeEsri, FakeLayer


def day(d: int) -> int:
    return int(datetime(2026, 10, d, 1, tzinfo=timezone.utc).timestamp() * 1000)


def obs(**o) -> Observation:
    base = dict(id="o1", image_id="d1", image_name="d1.tif", image_time=day(1), object_id="A", object_name="F-15", kind="航空機",
                activity="駐機", present=True, note="", lon=139.7, lat=35.6, created_at=day(20), updated_at=day(20), deleted_at=None)
    base.update(o)
    return Observation(**base)


@pytest.fixture
def book(tmp_path):
    db = open_local(str(tmp_path / "o.gpkg"))
    b = ObservationBook(LocalObservationStore(db), LocalAreaStore(db, "ローカル"), LocalTaxonomyStore(db, "ローカル"), ObservationVocabulary(),
                        observer=lambda: "田中", prefs=Prefs(), say=lambda _m: None)
    b.reload()
    b.set_open_images([ObservedImage("d1", "d1.tif", day(1), [139.6, 35.5, 139.8, 35.7], "L1"),
                       ObservedImage("d3", "d3.tif", day(3), [139.6, 35.5, 139.8, 35.7], "L3")], "L1")
    yield b
    db.close()


class TestTheForm:
    def test_a_new_record_takes_the_building_said_and_none_without(self, book):
        assert book.keeps_building()
        r = book.submit(139.7, 35.6, FormValues(object="F-15", kind="航空機", building="BLD-A"))
        assert r.building_id == "BLD-A"
        other = book.submit(139.71, 35.6, FormValues(object="F-16", kind="航空機"))
        assert other.building_id == ""

    def test_a_record_changed_keeps_its_own_unless_chosen_or_taken_off(self, book):
        r = book.submit(139.7, 35.6, FormValues(object="F-15", kind="航空機", building="BLD-A"))
        kept = book.submit(r.lon, r.lat, FormValues(object="F-15", kind="航空機", note="翼を畳む"), editing=r)
        assert kept.building_id == "BLD-A"
        moved = book.submit(r.lon, r.lat, FormValues(object="F-15", kind="航空機", building="BLD-B"), editing=kept)
        assert moved.building_id == "BLD-B"
        off = book.submit(r.lon, r.lat, FormValues(object="F-15", kind="航空機", building=NO_BUILDING), editing=moved)
        assert off.building_id == "" and book.record(r.id).building_id == ""

    def test_a_thing_carried_over_keeps_its_last_building(self, book):
        first = book.submit(139.7, 35.6, FormValues(object="F-15", kind="航空機", building="BLD-A"))
        other = book.submit(139.75, 35.65, FormValues(object="F-16", kind="航空機", building="BLD-C"))
        book.reload()
        assert book.record(first.id).building_id == "BLD-A"
        book.step(1)
        assert book.current.id == "d3"
        # 継続 (the row's, and すべて継続) and the form opened on the thing: its building.
        assert book.carry(first.object_id).building_id == "BLD-A"
        again = book.submit(first.lon, first.lat, FormValues(object="F-15", kind="航空機"), editing=book.living()[-1])
        assert again.building_id == "BLD-A" and again.image_id == "d3"
        gone = book.submit(other.lon, other.lat, FormValues(kind="航空機"), False, source=other)
        assert not gone.present and gone.building_id == "BLD-C"
        # Taken into another building as it was carried over.
        third = book.submit(first.lon, first.lat, FormValues(object="F-15", kind="航空機", building="BLD-B"), editing=again)
        assert third.building_id == "BLD-B"

    def test_the_query_by_building_and_the_record_out(self, book):
        book.submit(139.7, 35.6, FormValues(object="F-15", kind="航空機", building="BLD-A"))
        book.submit(139.71, 35.6, FormValues(object="F-16", kind="航空機"))
        found = book.fetch(RecordQuery(building_ids=("BLD-A",), living=True))
        assert [o.object_name for o in found] == ["F-15"]
        assert record_out(found[0])["buildingId"] == "BLD-A"
        assert "buildingId" in RECORD_SOURCES


class TestStores:
    URL = "https://x/FeatureServer/0"

    def layer(self, building=True):
        fake = FakeEsri()
        names = ["OBS_ID", "IMAGE_ID", "OBJECT_ID", "OBJECT_NAME", "KIND", "ACTIVITY", "PRESENT", "CREATED_AT", "UPDATED_AT", "DELETED_AT",
                 *(["BUILDING_ID"] if building else [])]
        types = {n: "esriFieldTypeDate" if n.endswith("_AT") else "esriFieldTypeSmallInteger" if n == "PRESENT" else "esriFieldTypeString"
                 for n in names}
        return fake, fake.add_layer(self.URL, FakeLayer(types))

    def test_the_esri_layer_keeps_it_and_is_asked_by_it(self):
        fake, layer = self.layer()
        config = observation_store_of({"url": self.URL}, [], 0)
        store = EsriObservationStore(config, EsriClient(fake))
        assert not building_supported(store)  # nothing asked yet
        store.save([obs(id="r1", building_id="BLD-A"), obs(id="r2", object_id="B")])
        assert [r["attributes"]["BUILDING_ID"] for r in layer.rows] == ["BLD-A", None] and building_supported(store)
        read = {o.id: o.building_id for o in EsriObservationStore(config, EsriClient(fake)).load()}
        assert read == {"r1": "BLD-A", "r2": ""}
        assert [o.id for o in store.find(RecordQuery(building_ids=("BLD-A",), living=True))] == ["r1"]

    def test_a_layer_without_it_keeps_none(self):
        fake, layer = self.layer(building=False)
        store = EsriObservationStore(observation_store_of({"url": self.URL}, [], 0), EsriClient(fake))
        store.save([obs(id="r1", building_id="BLD-A")])
        assert "BUILDING_ID" not in layer.rows[0]["attributes"] and not store.keeps_building()
        assert store.as_kept([obs(id="r1", building_id="BLD-A")])[0].building_id == ""
        # Not asked of a layer without it: nothing found.
        assert store.find(RecordQuery(building_ids=("BLD-A",), living=True)) == []

    def test_the_local_store_keeps_it(self, tmp_path):
        db = open_local(str(tmp_path / "o.gpkg"))
        store = LocalObservationStore(db)
        store.save([obs(id="r1", building_id="BLD-A"), obs(id="r2", object_id="B")])
        assert {o.id: o.building_id for o in store.load()} == {"r1": "BLD-A", "r2": ""} and building_supported(store)
        db.close()


def square(lon, lat, half_m):
    k = 111_320.0 * math.cos(math.radians(lat))
    dx, dy = half_m / k, half_m / 110_574.0
    return [[[lon - dx, lat - dy], [lon - dx, lat + dy], [lon + dx, lat + dy], [lon + dx, lat - dy], [lon - dx, lat - dy]]]


class TestNear:
    LON, LAT = 139.7, 35.6

    def test_inside_is_nought_and_outside_the_edge_distance(self):
        assert bl.distance_to(square(self.LON, self.LAT, 20), self.LON, self.LAT) == 0
        east = self.LON + 50 / (111_320.0 * math.cos(math.radians(self.LAT)))
        assert bl.distance_to(square(east, self.LAT, 20), self.LON, self.LAT) == pytest.approx(30, abs=0.5)
        assert bl.distance_to([], self.LON, self.LAT) == math.inf

    def test_nearest_first_the_smallest_holding_it_and_the_demolished_last(self):
        k = 111_320.0 * math.cos(math.radians(self.LAT))
        hangar = bl.LedgerBuilding("H", "格納庫", state="使用中", rings=square(self.LON, self.LAT, 20))
        site = bl.LedgerBuilding("S", "敷地の建物", state="使用中", rings=square(self.LON, self.LAT, 60))
        old = bl.LedgerBuilding("D", "旧格納庫", state=bl.DEMOLISHED, rings=square(self.LON, self.LAT, 10))
        next_door = bl.LedgerBuilding("N", "隣", state="使用中", rings=square(self.LON + 80 / k, self.LAT, 20))
        far = bl.LedgerBuilding("F", "遠く", state="使用中", rings=square(self.LON + 300 / k, self.LAT, 20))
        got = bl.nearest([far, next_door, old, site, hangar], self.LON, self.LAT)
        assert [b.id for b, _d in got] == ["H", "S", "N", "D"]
        assert [round(d) for _b, d in got] == [0, 0, 60, 0]
        w, s, e, n = bl.near_box(self.LON, self.LAT)
        assert (e - w) * k == pytest.approx(2 * bl.NEAR_M, rel=1e-3) and (n - s) * 111_320.0 == pytest.approx(2 * bl.NEAR_M, rel=1e-3)
