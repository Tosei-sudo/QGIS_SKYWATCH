"""
建物と地域の紐付け (core/building_areas.py; tsudo 2026-12-03 「ジオメトリ的に関係が
あるところを簡単に紐付けられるように。ただ、重なってなくてもできるようにして」):
how far a building's outline is from an area (0 when they meet, its centre in
it or not, an area with a hole, a small area in a large hall, a long border),
the areas near a building and the buildings in and around an area, the rows
written (the plugin's 手で紐付け, the import's taken off as 外した and never
read as a link), and the areas under their 上位の地域.
"""
import pytest

from mikage.core import building_areas as ba
from mikage.core import buildings as bl
from mikage.core.esri import EsriClient
from mikage.core.named_areas import OrgArea, area_tree
from mikage.core.plan.api import load_area_links
from mikage.core.training import sample
from mikage.tests.building_fakes import REST, add_building_layers, buildings_config
from mikage.tests.fake_esri import FakeEsri

ring = sample._sight_ring


def area(key, rings=None, parent="", name=""):
    return OrgArea(oid=None, id=key, name=name or key, parent=parent, rings=rings)


@pytest.mark.parametrize("building, other, distance, inside", [
    (ring(-10, -10, 10, 10), ring(-200, -200, 200, 200), 0.0, True),   # in it
    (ring(-10, -10, 10, 10), ring(5, -200, 200, 200), 0.0, False),     # over its edge, the centre outside
    (ring(-10, -10, 10, 10), ring(100, -50, 200, 50), 90.0, False),    # beside it
    (ring(-10, -10, 10, 10), ring(100, 100, 200, 200), 127.3, False),  # off its corner
    (ring(-100, -100, 100, 100), ring(-5, -5, 5, 5), 0.0, True),       # a small area in a large hall: the centre in it
    (ring(-100, -100, 100, 100), ring(20, 20, 30, 30), 0.0, False),    # … off the centre
])
def test_how_far_an_outline_is_from_an_area(building, other, distance, inside):
    r = ba.relation([building], [other], 1000)
    # The sample's metres (latitude at 110,574 m a degree) and the measure's (111,320) differ by under 1 %.
    assert r is not None and r.distance == pytest.approx(distance, rel=0.01, abs=0.01) and r.inside == inside
    assert r.kind == (ba.IN if inside else ba.NEXT)


def test_a_hole_and_the_limit():
    # A building in an area's hole is outside it: as far as the hole's edge.
    holed = [ring(-200, -200, 200, 200), ring(-50, -50, 50, 50)]
    r = ba.relation([ring(-10, -10, 10, 10)], holed, 1000)
    assert not r.inside and r.distance == pytest.approx(40, rel=0.01)
    # Farther than asked: none.
    assert ba.relation([ring(-10, -10, 10, 10)], [ring(100, -50, 200, 50)], 50) is None
    assert ba.relation([], [ring(0, 0, 1, 1)]) is None and ba.relation([ring(0, 0, 1, 1)], []) is None


def test_a_long_border_with_many_points():
    # A city's border of 20,000 points and a long straight edge: the building is measured against the edges near it.
    import math

    pts = [sample._sight_at(5000 * math.cos(t / 20000 * 2 * math.pi), 5000 * math.sin(t / 20000 * 2 * math.pi)) for t in range(20000)]
    shape = ba.AreaShape([pts], cell=500)
    assert shape.relation([ring(-10, -10, 10, 10)], 500).inside
    near_edge = shape.relation([ring(5100, -10, 5120, 10)], 500)
    assert not near_edge.inside and near_edge.distance == pytest.approx(100, rel=0.02)
    assert shape.relation([ring(7000, -10, 7020, 10)], 500) is None
    long = ba.AreaShape([[sample._sight_at(-50000, 0), sample._sight_at(50000, 0), sample._sight_at(50000, 100),
                          sample._sight_at(-50000, 100)]], cell=500)
    r = long.relation([ring(-10, 200, 10, 220)], 500)
    assert r is not None and r.distance == pytest.approx(100, rel=0.02)


def test_the_areas_near_a_building_and_the_buildings_near_an_area():
    port = area("NA-1", [ring(-200, -200, 200, 200)], name="港")
    quay = area("NA-2", [ring(100, -50, 200, 50)], parent="NA-1", name="岸壁")
    city = area("NA-0", [ring(-3000, -3000, 3000, 3000)], name="市")
    far = area("NA-9", [ring(3000, 3000, 3100, 3100)], name="沖")
    shapeless = area("NA-8", None, name="形なし")
    found = ba.nearby_areas([ring(-10, -10, 10, 10)], [far, city, quay, port, shapeless], 500)
    # Those meeting it first, the smallest first; then by distance; none farther than asked or without a shape.
    assert [(n.item.name, n.kind) for n in found] == [("港", ba.IN), ("市", ba.IN), ("岸壁", ba.NEXT)]
    assert ba.distance_text(found[2].distance) == "90 m" and ba.distance_text(0) == "重なる" and ba.distance_text(1234) == "1.2 km"
    b = [bl.LedgerBuilding(id="B1", name="中", rings=[ring(-10, -10, 10, 10)]),
         bl.LedgerBuilding(id="B2", name="外", rings=[ring(250, -10, 270, 10)]),
         bl.LedgerBuilding(id="B3", name="遠く", rings=[ring(2000, -10, 2020, 10)]),
         bl.LedgerBuilding(id="B4", name="外形なし")]
    near = ba.nearby_buildings(port.rings, b, 500)
    assert [(n.item.id, n.relation.inside) for n in near] == [("B1", True), ("B2", False)]
    assert near[1].distance == pytest.approx(50, rel=0.02)
    box = ba.around_box(port.rings, 100)
    assert box[0] < sample._sight_at(-299, 0)[0] and box[2] > sample._sight_at(299, 0)[0]


def test_the_areas_under_their_parents():
    a = [area("C", parent="B"), area("A"), area("B", parent="A"), area("X", parent="nowhere"), area("L1", parent="L2"),
         area("L2", parent="L1")]
    assert [(d, x.id) for d, x in area_tree(a)] == [(0, "A"), (1, "B"), (2, "C"), (0, "X"), (0, "L1"), (1, "L2")]


def test_what_is_written():
    rows = [ba.AreaLink("B1", "NA-1", ba.IN, ba.AUTO_SOURCE, oid=1), ba.AreaLink("B1", "NA-2", ba.NEXT, ba.MANUAL_SOURCE, "メモ", oid=2),
            ba.AreaLink("B1", "NA-3", ba.REMOVED, ba.MANUAL_SOURCE, oid=3)]
    # New: a row of the plugin's.
    e = ba.plan_add(rows, "B1", "NA-4", ba.RELATED)
    assert e.adds == [ba.AreaLink("B1", "NA-4", ba.RELATED, ba.MANUAL_SOURCE)] and not e.updates
    # The import's changed: the plugin's from now on (the import keeps it).
    e = ba.plan_add(rows, "b1", "na-1", ba.NEXT)
    assert [(x.oid, x.kind, x.source) for x in e.updates] == [(1, ba.NEXT, ba.MANUAL_SOURCE)]
    # As it is: nothing; a 外した row linked again.
    assert not ba.plan_add(rows, "B1", "NA-2", ba.NEXT)
    assert [(x.oid, x.kind) for x in ba.plan_add(rows, "B1", "NA-3", ba.IN).updates] == [(3, ba.IN)]
    # The note kept unless given.
    assert ba.plan_change(rows[1], ba.IN).updates[0].note == "メモ" and ba.plan_change(rows[1], ba.IN, " 別 ").updates[0].note == "別"
    # Taken off: the import's kept as 外した, the plugin's deleted.
    assert [(x.oid, x.kind) for x in ba.plan_remove(rows[0]).updates] == [(1, ba.REMOVED)]
    assert [x.oid for x in ba.plan_remove(rows[1]).deletes] == [2] and not ba.plan_remove(rows[2])
    with pytest.raises(ValueError):
        ba.plan_add(rows, "B1", "NA-5", ba.REMOVED)


def test_rows_read_and_written_and_never_read_as_links_when_taken_off(monkeypatch):
    monkeypatch.setenv("USERNAME", "田中")
    fake = FakeEsri()
    add_building_layers(fake)
    client = EsriClient(fake)
    problems = []
    s = bl.building_settings_of(buildings_config()["buildings"], problems)
    links = ba.load_links(client, s, ["BLD-0001", "BLD-0002"])
    assert [(x.area, x.kind) for x in links["BLD-0001"]] == [("NA-000101", ba.IN), ("NA-000102", ba.IN)]
    table = fake.layers[f"{REST}/4"]
    table.add({"BUILDING_ID": "BLD-0002", "NAMED_AREA_ID": "NA-000101", "LINK_KIND": ba.IN, "SOURCE": ba.AUTO_SOURCE})
    rows = ba.load_links(client, s, ["BLD-0002"])["BLD-0002"]
    auto = next(x for x in rows if x.automatic)
    edits = ba.plan_remove(auto)
    edits += ba.plan_add(rows, "BLD-0002", "NA-000110", ba.RELATED, "岸壁の隣")
    saved = ba.save_links(client, s, edits)
    assert (saved.added, saved.updated, saved.deleted, saved.problem) == (1, 1, 0, "")
    by_area = {r["attributes"]["NAMED_AREA_ID"]: r["attributes"] for r in table.rows if r["attributes"]["BUILDING_ID"] == "BLD-0002"}
    # The stored word (docs/admin/esri-tables.md): the rows already in the tables have it, whatever the screens say.
    assert by_area["NA-000101"]["LINK_KIND"] == ba.REMOVED == "外した" and by_area["NA-000101"]["SOURCE"] == ba.MANUAL_SOURCE
    assert by_area["NA-000110"]["SOURCE"] == ba.MANUAL_SOURCE and by_area["NA-000110"]["NOTE"] == "岸壁の隣"
    assert by_area["NA-000110"]["CREATED_USER"] == "田中"
    # 見通し reads no 外した row as a link.
    assert load_area_links(client, s.sight(), ["BLD-0002"]) == {"BLD-0002": [("NA-000102", "隣接"), ("NA-000110", "関連")]}
    # One area's rows (the buildings linked to it), 外した too.
    assert sorted(x.building for x in ba.load_area_rows(client, s, "na-000101")) == ["BLD-0001", "BLD-0002"]
    # Without the table: said.
    with pytest.raises(Exception, match="areaLinks"):
        ba.load_links(client, bl.building_settings_of({"url": f"{REST}/2"}, []), ["BLD-0001"])


def _links_of(table, building, area):
    return [(a["OBJECTID"], a["LINK_KIND"], a.get("NOTE") or "") for a in (r["attributes"] for r in table.rows)
            if (a["BUILDING_ID"], a["NAMED_AREA_ID"]) == (building, area)]


def test_a_building_and_an_area_have_one_row_whatever_happens_to_the_save():
    """2026-12-28: a link saved again after a lost answer, or by two people, was a second row (counted twice, 「外す」 left one)."""
    fake = FakeEsri()
    add_building_layers(fake)
    client, table = EsriClient(fake), fake.layers[f"{REST}/4"]
    s = bl.building_settings_of(buildings_config()["buildings"], [])
    new = ba.plan_add([], "BLD-0002", "NA-000110", ba.RELATED)
    # Someone else linked them meanwhile, with a note: that row, its note kept.
    table.add({"BUILDING_ID": "BLD-0002", "NAMED_AREA_ID": "NA-000110", "LINK_KIND": ba.NEXT, "SOURCE": ba.MANUAL_SOURCE, "NOTE": "岸壁"})
    saved = ba.save_links(client, s, new)
    assert (saved.added, saved.updated, saved.problem) == (0, 1, "")
    assert [x[1:] for x in _links_of(table, "BLD-0002", "NA-000110")] == [(ba.RELATED, "岸壁")]
    # Pressed again (the answer never came): nothing more to write.
    saved = ba.save_links(client, s, new)
    assert (saved.added, saved.updated, saved.deleted, saved.problem) == (0, 0, 0, "")
    # Taken twice by the server, no answer to either: the next save takes the second off.
    for _ in range(2):
        table.add({"BUILDING_ID": "BLD-0002", "NAMED_AREA_ID": "NA-000111", "LINK_KIND": ba.IN, "SOURCE": ba.MANUAL_SOURCE})
    ba.save_links(client, s, ba.plan_add([], "BLD-0002", "NA-000111", ba.IN))
    assert len(_links_of(table, "BLD-0002", "NA-000111")) == 1


def test_a_link_the_server_took_twice_is_one_row():
    """Qt sends a request again by itself when the connection ends before the answer (core/added_rows.py)."""
    fake = FakeEsri()
    add_building_layers(fake)
    table = fake.layers[f"{REST}/4"]

    def again(url, form):
        if url.endswith("/4/applyEdits") and form.get("adds"):
            fake(url, form)
        return fake(url, form)

    s = bl.building_settings_of(buildings_config()["buildings"], [])
    saved = ba.save_links(EsriClient(again), s, ba.plan_add([], "BLD-0002", "NA-000110", ba.IN))
    assert (saved.added, saved.problem) == (1, "")
    assert len(_links_of(table, "BLD-0002", "NA-000110")) == 1
