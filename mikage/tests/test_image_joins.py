"""結合画像 (core/image_joins.py): joining by hand, the scenes of a take, the joined image without files, the shared table."""
from __future__ import annotations

import pytest

from mikage.core.catalog.api import CatalogRecord
from mikage.core.config import parse_config
from mikage.core.esri import EsriClient, EsriError
from mikage.core.image_joins import (
    ImageJoin, JoinIndex, check_join, delete_join, joined_listed, joins_from_rows, load_joins, moved_into, neighbours, new_join,
    save_join,
)
from mikage.core.image_joins import _Row
from mikage.tests.fake_esri import FakeEsri, FakeLayer, sent_again

URL = "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/53"
S = "esriFieldTypeString"
T0 = 1_765_000_000_000


def scene(image_id: str, seconds: float = 0, sensor: str = "ALOS-2", x: float = 139.0, width: float = 0.1) -> CatalogRecord:
    """A scene of a strip going east: its footprint `width` degrees wide from `x`."""
    ring = [[x, 35.0], [x + width, 35.0], [x + width, 35.1], [x, 35.1], [x, 35.0]]
    return CatalogRecord({}, {"rings": [ring]}, image_id, T0 + int(seconds * 1000), None, None, sensor, None, None, None)


def test_scenes_of_one_take_join_into_the_first_ones_id():
    a, b, c = scene("S-1", 0), scene("S-2", 10, x=139.1), scene("S-3", 20, x=139.2)
    assert check_join([c, a, b]) == []
    join = new_join([c, b, a])
    assert join.id == "S-1" and join.scenes == ("S-1", "S-2", "S-3") and join.manual
    assert join.mark("S-2") == "結合 2/3" and join.place_of("S-9") == 0
    assert join.text() == "結合画像 S-1（3 シーン）"
    index = JoinIndex([join])
    assert index.of("S-3") is join and index.of("S-4") is None
    index.remove("S-1")
    assert index.of("S-2") is None and len(index) == 0


def test_what_cannot_be_joined_is_said():
    a = scene("S-1")
    assert check_join([a]) == ["結合する画像を 2 件以上選択（Ctrl・Shift + クリック）"]
    other = check_join([a, scene("S-2", 5, sensor="ALOS-4")])
    assert any("センサーが違う" in p for p in other)
    apart = check_join([a, scene("S-2", 11 * 60)])
    assert any("10 分を超えて" in p for p in apart)
    taken = ImageJoin("S-2", ("S-2", "S-3"))
    joined = check_join([a, scene("S-2", 5)], lambda i: taken if taken.has(i) else None)
    assert joined == ["S-2 はすでに結合画像 S-2（2 シーン）に入っている（先に「結合を解く」）"]
    untimed = scene("S-3")
    untimed.acquired = None
    assert any("撮像日時の不明な" in p for p in check_join([a, untimed]))


def test_one_scene_chosen_finds_the_rest_of_its_take_in_the_list():
    take = [scene("S-1", 0), scene("S-2", 30, x=139.1), scene("S-3", 60, x=139.2)]
    others = [scene("O-1", 15, sensor="ALOS-4", x=139.05),       # another sensor
              scene("F-1", 45, x=141.0),                          # far away
              scene("L-1", 60 + 5 * 60, x=139.3)]                 # 5 minutes after the last
    found = neighbours(take[1], others + take)
    assert [r.id for r in found] == ["S-1", "S-2", "S-3"]
    # A scene in a joined image already is left out (and what lies past it).
    joined = ImageJoin("S-3", ("S-3", "X-1"))
    assert [r.id for r in neighbours(take[0], take, lambda i: joined if joined.has(i) else None)] == ["S-1", "S-2"]
    # Alone: only itself.
    assert neighbours(others[1], take + others) == [others[1]]


def test_a_joined_image_without_its_files_covers_every_scene():
    a, b = scene("S-1", 0), scene("S-2", 10, x=139.1)
    given = []

    def union(shapes):  # (qgis_io/catalog_io.union_rings joins them; here: what it is given, side by side)
        given.extend(shapes)
        return [ring for rings in shapes for ring in rings]

    listed = joined_listed(ImageJoin("S-1", ("S-1", "S-2")), [b, a], union)
    assert listed.id == "S-1" and listed.name == "S-1" and listed.time == T0 and listed.satellite == "ALOS-2"
    assert listed.box == pytest.approx([139.0, 35.0, 139.2, 35.1])
    # Each scene's rings, in the scenes' order, made one area by `union`.
    assert len(given) == 2 and given[0][0][0][0] == pytest.approx(139.0) and given[1][0][0][0] == pytest.approx(139.1)
    assert len(listed.rings) == 2 and listed.scenes == ["S-1", "S-2"]
    assert listed.to_json()["scenes"] == ["S-1", "S-2"]
    assert joined_listed(ImageJoin("S-1", ("S-1", "S-2")), [], union) is None


def test_the_tables_rows_make_joined_images_in_their_order():
    rows = [_Row("S-1", "S-3", 3, 7), _Row("S-1", "S-1", 1, 5), _Row("S-1", "S-2", 2, 6), _Row("A", "A", 1, 1), _Row("", "x", 1, 2)]
    joins = joins_from_rows(rows)
    # A joined image of one scene is none.
    assert joins == [ImageJoin("S-1", ("S-1", "S-2", "S-3"))]


def esri():
    fake = FakeEsri()
    table = fake.add_layer(URL, FakeLayer({"JOIN_ID": S, "IMAGE_ID": S, "SORT_ORDER": "esriFieldTypeInteger"}, ""))
    source = parse_config({"imageJoins": URL})[0].image_joins
    return EsriClient(fake), table, source


def test_a_joined_image_is_shared_one_row_per_scene():
    client, table, source = esri()
    join = ImageJoin("S-1", ("S-1", "S-2", "S-3"))
    save_join(client, source, join)
    assert [(r["attributes"]["JOIN_ID"], r["attributes"]["IMAGE_ID"], r["attributes"]["SORT_ORDER"]) for r in table.rows] == [
        ("S-1", "S-1", 1), ("S-1", "S-2", 2), ("S-1", "S-3", 3)]
    # Any scene finds the whole of it.
    assert load_joins(client, source, ["S-3", "Z"]) == [join]
    assert load_joins(client, source, ["Z"]) == []
    # Saved again (the answer lost on the way): nothing added.
    save_join(client, source, join)
    assert len(table.rows) == 3
    # A scene joined meanwhile by someone else: refused.
    with pytest.raises(EsriError) as caught:
        save_join(client, source, ImageJoin("S-3", ("S-3", "S-4")))
    assert caught.value.code == "E301" and "S-3" in str(caught.value)
    assert delete_join(client, source, "S-1") == 3 and table.rows == []
    assert delete_join(client, source, "S-1") == 0


def test_a_join_qt_sent_again_is_one_row_per_scene():
    client, table, source = esri()
    sent_again(client.transport, 3)
    join = ImageJoin("S-1", ("S-1", "S-2"))
    save_join(client, source, join)
    assert len(table.rows) == 6 and load_joins(client, source, ["S-2"]) == [join]
    assert [(r["attributes"]["JOIN_ID"], r["attributes"]["IMAGE_ID"]) for r in table.rows] == [("S-1", "S-1"), ("S-1", "S-2")]


def test_the_settings_and_a_table_without_its_attributes():
    config, problems = parse_config({"imageJoins": {"url": URL, "fields": {"order": "SEQ"}}})
    assert problems == [] and config.image_joins.fields == {"joinId": "JOIN_ID", "imageId": "IMAGE_ID", "order": "SEQ"}
    assert parse_config({})[0].image_joins is None
    fake = FakeEsri()
    fake.add_layer(URL, FakeLayer({"IMAGE_ID": S}, ""))
    with pytest.raises(EsriError, match="JOIN_ID"):
        load_joins(EsriClient(fake), parse_config({"imageJoins": URL})[0].image_joins, ["x"])


def test_records_made_on_the_scenes_before_they_were_joined_move_onto_the_joined_image():
    from mikage.core.obs.areas import ObsArea
    from mikage.core.obs.model import Observation

    def obs(record_id, image_id, image_file="", **kw):
        return Observation(id=record_id, image_id=image_id, image_name=image_id, image_time=T0 + 10_000 if image_id == "S-2" else T0,
                           object_id="O", object_name="船A", kind="船舶", activity="", present=True, note="", lon=139.0, lat=35.0,
                           created_at=1, updated_at=1, confidence="確定", recorded_by="sato", image_file=image_file, **kw)

    join = ImageJoin("S-1", ("S-1", "S-2"))
    moved = moved_into(join, T0, [
        obs("a", "S-1", "S1.TIF"),                     # the first scene's: its file named after it
        obs("b", "S-2", "S2.TIF"),                     # the second's: the joined image's, its time, its file
        obs("c", "S-1", "S-2/S2.TIF"),                 # moved before: as it is
        obs("d", "S-1"),                               # no file (recorded without it): as it is
        obs("e", "S-2", deleted_at=5),                 # deleted: left
        obs("f", "X-1", "X.TIF"),                      # another image: left
    ], now=99, by="ito")
    assert [(o.id, o.image_id, o.image_name, o.image_time, o.image_file, o.updated_at, o.updated_by, o.recorded_by) for o in moved] == [
        ("a", "S-1", "S-1", T0, "S-1/S1.TIF", 99, "ito", "sato"),
        ("b", "S-1", "S-1", T0, "S-2/S2.TIF", 99, "ito", "sato")]
    area = ObsArea("u1", "S-2", "S-2", T0 + 10_000, [[139, 35], [139.1, 35], [139, 35.1], [139, 35]], "雲", 1, 1, unseen="雲")
    [a] = moved_into(join, T0, [area], now=7)
    assert (a.image_id, a.image_name, a.image_time, a.updated_at, a.unseen) == ("S-1", "S-1", T0, 7, "雲")
