"""
画像の欠け (tsudo 2026-12-05: 「画像がノーデータのところ…そもそも出さないとかできないの？」 → 「出さない」):
the things of the images before or after whose place lies in an image's gap are not carried into it (not
listed, not in すべて継続・すべて消失 nor in 点検); nothing is recorded; the next image carries them as always.
"""
from dataclasses import replace
from datetime import datetime, timezone

import pytest

from mikage.core.gpkg import open_local
from mikage.core.listed_image import ListedImage
from mikage.core.obs.book import ObservationBook, ObservedImage, Prefs
from mikage.core.obs.gaps import ALL_GAP, MIN_REACH_M, GapMemory, GapsUnread, place_of, reach_of
from mikage.core.obs.model import Observation, ObservationVocabulary
from mikage.core.obs.self_check import UNHANDLED, check_image
from mikage.core.obs.stores import LocalAreaStore, LocalObservationStore, LocalTaxonomyStore

BOX = [139.6, 35.5, 139.8, 35.7]
#: The gap of image d3 (its west half): what lies west of 139.7 there.
GAP_EAST = 139.7


def day(d: int) -> int:
    return int(datetime(2026, 10, d, 1, tzinfo=timezone.utc).timestamp() * 1000)


def obs(**o) -> Observation:
    base = dict(id="o1", image_id="d1", image_name="d1.tif", image_time=day(1), object_id="A", object_name="A", kind="船舶",
                activity="停泊", present=True, note="", lon=139.65, lat=35.6, created_at=day(20), updated_at=day(20), deleted_at=None)
    base.update(o)
    return Observation(**base)


class Reader:
    """A fake of the plugin's reading (qgis_io/image_gaps.py): d3's west half is its gap."""

    def __init__(self):
        self.asked: list = []

    def __call__(self, image_id, places):
        self.asked.append((image_id, list(places)))
        if image_id != "d3":
            return [False] * len(places)
        return [lon < GAP_EAST for lon, _lat, _reach in places]


@pytest.fixture
def book(tmp_path):
    db = open_local(str(tmp_path / "o.gpkg"))
    said: list[str] = []
    b = ObservationBook(LocalObservationStore(db), LocalAreaStore(db, "ローカル"), LocalTaxonomyStore(db, "ローカル"), ObservationVocabulary(),
                        observer=lambda: "田中", prefs=Prefs(), say=said.append)
    b.said = said
    b.reload()
    b.set_open_images([ObservedImage("d1", "d1.tif", day(1), list(BOX), "L1"),
                       ObservedImage("d3", "d3.tif", day(3), list(BOX), "L3"),
                       ObservedImage("d5", "d5.tif", day(5), list(BOX), "L5")], "L1")
    b.add(139.65, 35.6, object="西の対象物", kind="船舶", activity="停泊")
    b.add(139.75, 35.6, object="東の対象物", kind="船舶", activity="停泊")
    b.read_gaps = Reader()
    yield b
    db.close()


def names(carried) -> list[str]:
    return sorted(c.source.object_name for c in carried)


class TestMemory:
    def test_the_reach_is_half_the_length_at_least_ten_metres(self):
        assert reach_of(obs()) == MIN_REACH_M and reach_of(obs(length=180.0)) == 90.0 and reach_of(obs(length=8.0)) == MIN_REACH_M
        assert place_of(obs(lon=139.123456789, lat=35.5)) == (139.1234568, 35.5, 10.0)

    def test_a_new_look_of_the_layers_forgets_what_was_read(self):
        m = GapMemory()
        assert m.look("d3", "a") is False
        m.note("d3", [place_of(obs())], [True], "a")
        assert m.in_gap("d3", obs()) and m.unknown("d3", [obs()]) == []
        assert m.look("d3", "a") is False and m.in_gap("d3", obs())
        # Moved (位置ずらし) or a no-data value changed: read again.
        assert m.look("d3", "b") is True and not m.in_gap("d3", obs()) and m.unknown("d3", [obs()]) == [place_of(obs())]
        # A read on the old look comes back late: dropped.
        m.note("d3", [place_of(obs())], [True], "a")
        assert not m.in_gap("d3", obs())
        # A read that failed on the old look says nothing of the new one; on this one, until its look changes.
        m.fail("d3", "読み込み不可", "a")
        assert m.failed("d3") == ""
        m.fail("d3", "読み込み不可", "b")
        assert m.failed("d3") == "読み込み不可"
        m.look("d3", "c")
        assert m.failed("d3") == ""
        m.keep_only(["d1"])
        assert m.look_of("d3") is None


class TestCarried:
    def test_until_read_every_thing_is_shown_then_those_in_the_gap_are_left_out(self, book):
        assert book.go_to("d3")
        assert names(book.carried()) == ["東の対象物", "西の対象物"] and book.gap_carried() == []
        assert len(book.unknown_gaps()) == 2
        assert book.find_gaps() == 1
        assert names(book.carried()) == ["東の対象物"] and names(book.gap_carried()) == ["西の対象物"]
        assert book.unknown_gaps() == []
        # Read once: asked again only for places not read yet.
        assert book.find_gaps() == 0 and len(book.read_gaps.asked) == 1

    def test_carry_all_and_absent_all_leave_the_gap_alone_and_read_it_first(self, book):
        book.go_to("d3")
        made = book.carry_all()
        assert [o.object_name for o in made] == ["東の対象物"]
        assert not any(o.image_id == "d3" and o.object_name == "西の対象物" for o in book.living())
        # Nothing recorded for it: the next image carries it from its last record that saw it.
        book.go_to("d5")
        book.find_gaps()
        assert {c.source.object_name: c.source.image_id for c in book.carried()} == {"東の対象物": "d3", "西の対象物": "d1"}

    def test_absent_all_too(self, book):
        book.go_to("d3")
        made = book.absent_all()
        assert [o.object_name for o in made] == ["東の対象物"] and not made[0].present

    def test_another_image_and_the_check(self, book):
        book.go_to("d3")
        book.find_gaps()
        book.go_to("d5")
        # Another image (not the one recorded on): its footprint and its gap, as known.
        assert names(book.carried_for("d3")) == ["東の対象物"] and names(book.carried_split("d3")[1]) == ["西の対象物"]
        found = check_image("d3", "d3.tif", book.records, lambda n: n == "田中", carried=book.carried_for("d3"))
        unhandled = [f for f in found.findings if f.check == UNHANDLED]
        assert len(unhandled) == 1 and "東の対象物" in unhandled[0].text

    def test_a_thing_outside_an_image_is_not_carried_into_it_either(self, book):
        book.set_open_images([*book.images[:1], replace(book.images[1], box=[139.7, 35.5, 139.8, 35.7]), book.images[2]], "L1")
        # Before: an image not recorded on looked at no footprint.
        assert names(book.carried_for("d3")) == ["東の対象物"]

    def test_no_reader_or_an_image_it_cannot_read_shows_every_thing(self, book):
        book.go_to("d3")
        book.read_gaps = lambda image_id, places: None
        assert book.find_gaps() == 0 and len(book.carried()) == 2

        def broken(image_id, places):
            raise OSError("読み込み不可")

        book.read_gaps = broken
        assert book.find_gaps() == 0 and len(book.carried()) == 2
        assert book.gaps.failed("d3") == "読み込み不可"
        book.read_gaps = None
        assert book.find_gaps() == 0 and len(book.carried()) == 2

    def test_an_image_that_can_no_longer_be_read_shows_every_thing_until_it_is_read_again(self, book):
        """tsudo 2026-12-24: 「失敗時はすべて出す」, those already known to be in the gap too."""
        reads = book.read_gaps
        book.go_to("d3")
        book.find_gaps()
        assert names(book.carried()) == ["東の対象物"] and book.gaps.failed("d3") == ""

        def broken(image_id, places):
            raise GapsUnread("共有フォルダが応答しない")

        book.go_to("d1")
        book.add(139.66, 35.6, object="もう一つの西", kind="船舶", activity="停泊")
        book.go_to("d3")
        book.read_gaps = broken
        assert book.find_gaps() == 0 and book.gaps.failed("d3") == "共有フォルダが応答しない"
        assert names(book.carried()) == ["もう一つの西", "東の対象物", "西の対象物"] and book.gap_carried() == []
        assert len(book.unknown_gaps()) == 3
        book.read_gaps = reads
        assert book.find_gaps() == 2 and book.gaps.failed("d3") == ""
        assert names(book.carried()) == ["東の対象物"]

    def test_all_of_them_transparent_every_thing_is_shown_and_can_be_carried_over(self, book):
        """tsudo 2026-12-28: 「フェールセーフ的に、全て透明だったときだけ全部継続押せるように出す」."""
        book.go_to("d3")
        book.read_gaps = lambda image_id, places: [True] * len(places)
        assert book.find_gaps() == 0 and book.gaps.failed("d3") == ALL_GAP
        assert names(book.carried()) == ["東の対象物", "西の対象物"] and book.gap_carried() == []
        assert len(book.carry_all()) == 2 and book.carried() == []

    def test_one_of_them_seen_the_others_are_in_the_gap_also_once_it_is_recorded(self, book):
        book.go_to("d3")
        book.find_gaps()
        [east] = book.carried()
        book.carry(east.source.object_id)
        assert book.carried() == [] and names(book.gap_carried()) == ["西の対象物"]
        # The image chosen anew: only the one in the gap is left to ask about, and what is recorded in it was seen.
        book.gaps = GapMemory()
        assert names(book.carried()) == ["西の対象物"]
        assert book.find_gaps() == 1 and book.gaps.failed("d3") == ""
        assert book.carried() == [] and names(book.gap_carried()) == ["西の対象物"]
        # What is recorded in it as not seen says nothing.
        [mine] = [o for o in book.living() if o.image_id == "d3"]
        book.update(mine.id, present=False)
        book.gaps = GapMemory()
        assert book.find_gaps() == 0 and names(book.carried()) == ["西の対象物"]

    def test_a_long_thing_asks_for_its_length(self, book):
        book.go_to("d1")
        first = next(o for o in book.living() if o.object_name == "西の対象物")
        book.update(first.id, length=300.0)
        book.go_to("d3")
        book.find_gaps()
        [(image_id, places)] = book.read_gaps.asked
        assert image_id == "d3" and sorted(p[2] for p in places) == [10.0, 150.0]


class TestWithoutFile:
    def test_the_catalogs_outline_is_the_footprint(self, book):
        # A slanted strip: its box holds both things, its outline only the east one.
        strip = [[[139.72, 35.5], [139.8, 35.5], [139.8, 35.7], [139.72, 35.7], [139.72, 35.5]]]
        book.list_images([ListedImage("F", "f.tif", day(4), list(BOX), strip)])
        assert book.current.id == "F" and not book.current.file
        assert names(book.carried()) == ["東の対象物"]
        # No file: no pixels read.
        assert book.unknown_gaps() == [] and book.find_gaps() == 0

    def test_without_an_outline_its_box(self, book):
        book.list_images([ListedImage("G", "g.tif", day(4), list(BOX))])
        assert names(book.carried()) == ["東の対象物", "西の対象物"]
