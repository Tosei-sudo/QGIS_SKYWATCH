"""
The tiles given to a trainer outside MIKAGE (core/ai/train/tiles.py): each object whole in one of
them, what a tile's edge cuts, those held back to check on by place; and a model's metadata written
into another's ONNX file.
"""
import numpy as np
import pytest

from mikage.core.ai.api import (
    InputSpec, TrainError, held_back, in_tile, label_line, load_model, new_model, place_share, read_meta, rectangle, tile_starts, with_meta,
)
from mikage.core.ai.train.dataset import read_dota, read_voc, read_yolo


def box(cx, cy, w, h, degrees=0.0):
    a = np.radians(degrees)
    u, v = np.array([np.cos(a), np.sin(a)]) * w / 2, np.array([-np.sin(a), np.cos(a)]) * h / 2
    c = np.array([cx, cy], float)
    return np.array([c - u - v, c + u - v, c + u + v, c - u + v])


def same_corners(a, b, tolerance=1e-6):
    return all(min(np.hypot(*(p - q)) for q in b) < tolerance for p in a)


@pytest.mark.parametrize("degrees", [0, 20, 45, 90, 135, 170])
def test_the_rectangle_round_points_keeps_its_direction(degrees):
    ring = box(50, 40, 30, 10, degrees)
    points = np.concatenate([ring, (ring + np.roll(ring, -1, axis=0)) / 2])
    assert same_corners(rectangle(points), ring)


def test_what_has_no_area_is_no_rectangle():
    assert rectangle(np.array([[0, 0], [1, 1], [2, 2]])) is None


def test_an_object_inside_is_as_it_is_in_the_tiles_own_pixels():
    here, sliver = in_tile(box(150, 120, 30, 10, 30), 100, 100, 100)
    assert same_corners(here, box(50, 20, 30, 10, 30)) and not sliver


def test_an_object_cut_by_the_edge_is_what_is_seen_of_it_or_left_blank():
    here, sliver = in_tile(box(100, 50, 40, 10), 0, 0, 100)  # half of it inside
    assert same_corners(here, box(90, 50, 20, 10)) and not sliver
    assert in_tile(box(115, 50, 40, 10), 0, 0, 100) == (None, True)  # 1/8 of it
    assert in_tile(box(150, 50, 40, 10), 0, 0, 100) == (None, False)


def test_every_object_is_whole_in_a_tile_inside_the_image():
    rng = np.random.default_rng(1)
    rings = [box(x, y, 40, 12, a) for x, y, a in zip(rng.uniform(30, 970, 60), rng.uniform(30, 670, 60), rng.uniform(0, 180, 60))]
    starts = tile_starts(rings, 256, 1000, 700)
    assert len(set(starts)) == len(starts)
    assert all(0 <= x <= 1000 - 256 and 0 <= y <= 700 - 256 for x, y in starts)
    for ring in rings:
        assert any((ring.min(axis=0) >= (x, y)).all() and (ring.max(axis=0) <= (x + 256, y + 256)).all() for x, y in starts)
    assert tile_starts([box(40, 40, 10, 10)], 256, 100, 80) == [(0, 0)]  # an image smaller than a tile
    assert tile_starts([box(-40, 40, 10, 10)], 256, 100, 80) == []  # outside the image


def test_the_same_places_are_held_back_in_every_training():
    def tiles(image, count):
        return [(image, 256 * i, 0, place_share(139 + 0.011 * i, 35)) for i in range(count)]

    train, check = held_back(tiles("a", 60), 256, 0.15)
    assert sorted(train + check) == list(range(60)) and 3 <= len(check) <= 18
    # Another image of the same ground, and more ground: the same places.
    both = tiles("a", 60) + tiles("b", 90)
    more = held_back(both, 256, 0.15)[1]
    assert {i for i in more if i < 60} == set(check) and {i - 60 for i in more if i >= 60} >= set(check)


def test_few_tiles_or_one_place():
    here = place_share(139, 35)
    assert held_back([("a", 256 * i, 0, here) for i in range(7)], 256, 0.15) == (list(range(7)), [])
    assert held_back([("a", 256 * i, 0, here) for i in range(20)], 256, 0)[1] == []
    train, check = held_back([("a", 256 * i, 0, here) for i in range(20)], 256, 0.15)  # all in one place: single tiles instead
    assert check and len(train) + len(check) == 20 and len(check) <= 8


def test_a_tile_reaching_into_one_held_back_is_left_out():
    tiles = [("a", 256 * i, 0, 0.1 if i < 2 else 0.5) for i in range(10)] + [("a", 400, 0, 0.5), ("b", 400, 0, 0.5)]
    train, check = held_back(tiles, 256, 0.15)
    assert check == [0, 1] and 10 not in train and 11 in train


def test_a_row_of_a_turned_box():
    assert label_line(2, box(50, 50, 120, 20), 100) == "2 " + " ".join(["0.000000 0.400000", "1.000000 0.400000", "1.000000 0.600000", "0.000000 0.600000"])


def test_annotations_keep_their_corners():
    yolo = read_yolo("0 0.1 0.2 0.3 0.1 0.4 0.3 0.2 0.4", ["船舶"])[0]
    assert yolo.in_pixels(100, 200).corners == pytest.approx((10, 40, 30, 20, 40, 60, 20, 80))
    assert read_yolo("0 0.5 0.5 0.2 0.2", ["船舶"])[0].in_pixels(100, 100).ring() == pytest.approx((40, 40, 60, 40, 60, 60, 40, 60))
    assert read_dota("1 2 3 4 5 6 7 8 ship 0")[0].corners == (1, 2, 3, 4, 5, 6, 7, 8)
    voc = read_voc("<a><object><name>ship</name><robndbox><cx>51</cx><cy>41</cy><w>30</w><h>10</h><angle>0.5</angle></robndbox></object></a>")[0]
    assert same_corners(np.array(voc.corners).reshape(4, 2), box(50, 40, 30, 10, np.degrees(0.5)))


def test_metadata_written_into_a_model():
    data = new_model(["船舶"], InputSpec(), 256, "small").onnx()
    changed = with_meta(data, {"names": "{0: \"航空機\"}", "more": "あ"})
    was, now = read_meta(data), read_meta(changed)
    assert now == {**was, "names": "{0: \"航空機\"}", "more": "あ"}
    assert load_model(changed).classes == ["船舶"]  # (the weights, and its own state, as they were)


def test_a_model_of_another_plugin_says_what_is_missing():
    import json

    from mikage.core.ai.train import onnx_io

    data = with_meta(new_model(["船舶"], InputSpec(), 256, "small").onnx(), {"satobs": json.dumps(
        {"format": "satobs-detector", "version": 1, "outside": "LibreYOLO26", "arch": {"name": "libreyolo26", "size": "small"}})})
    # Real ones hold weights of kinds not read here (an int32 kept as such): told whose they are all the same.
    odd = onnx_io._bytes(7, onnx_io._bytes(5, onnx_io._int(1, 1) + onnx_io._int(2, 6) + onnx_io._bytes(5, b"\x01") + onnx_io._str(8, "odd")))
    for model in (data, data + odd):
        with pytest.raises(TrainError, match="LibreYOLO26 で学習したモデル。追加学習には、そのプラグインが必要"):
            load_model(model)
    with pytest.raises(TrainError, match="このプラグインで学習したモデルのみ追加学習可能"):
        load_model(odd)
