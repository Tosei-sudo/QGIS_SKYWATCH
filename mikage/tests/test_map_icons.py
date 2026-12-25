"""The icons at the middle of the footprints (core/catalog/map_icons.py): their signs, and those put together."""
import random

import pytest

from mikage.core.catalog.api import (
    IMAGE_SIGN, OPTICAL_SIGN, RADAR_SIGN, THERMAL_SIGN, common_sign, icon_places, sign_of,
)
from mikage.core.plan.api import SatelliteKind, SatelliteKinds, set_kinds


@pytest.fixture
def own_kinds():
    yield set_kinds
    set_kinds(None)


def test_each_kind_has_its_sign():
    assert [sign_of(k) for k in ("光学", "SAR", "IR", None, "", "知らない種別")] == [
        OPTICAL_SIGN, RADAR_SIGN, THERMAL_SIGN, IMAGE_SIGN, IMAGE_SIGN, IMAGE_SIGN]


def test_the_kinds_of_the_settings_have_the_sign_of_what_they_are(own_kinds):
    own_kinds(SatelliteKinds((SatelliteKind("可視"), SatelliteKind("レーダー衛星", daylight=False, clouds=False),
                              SatelliteKind("熱", words=("赤外",), daylight=False), SatelliteKind("夜間光", daylight=False))))
    assert [sign_of(k) for k in ("可視", "レーダー衛星", "熱", "夜間光")] == [OPTICAL_SIGN, RADAR_SIGN, THERMAL_SIGN, OPTICAL_SIGN]


def test_icons_of_one_kind_keep_its_sign_and_of_several_are_a_picture():
    assert common_sign([RADAR_SIGN, RADAR_SIGN]) == RADAR_SIGN
    assert common_sign([RADAR_SIGN, OPTICAL_SIGN]) == IMAGE_SIGN
    assert common_sign([]) == IMAGE_SIGN


def test_icons_near_one_before_them_go_into_it():
    points = [("a", 100, 100), ("b", 110, 105), ("c", 200, 100), ("d", -3, -3), ("e", 3, 3), ("f", 123, 100), ("g", 125, 100)]
    icons = icon_places(points, 24)
    # The icon stays at its first image; one on the other side of a square's edge (0) counts too; 25 away does not.
    assert [(i.x, i.y, i.rows) for i in icons] == [
        (100, 100, ("a", "b", "f")), (200, 100, ("c",)), (-3, -3, ("d", "e")), (125, 100, ("g",))]
    assert [i.rows for i in icon_places(points, 0)] == [(name,) for name, _x, _y in points]


def test_every_image_is_in_one_icon_and_no_two_icons_overlap():
    random.seed(1)
    points = [(i, random.uniform(-500, 500), random.uniform(-500, 500)) for i in range(800)]
    icons = icon_places(points, 24)
    assert sorted(r for i in icons for r in i.rows) == list(range(800))
    assert all((a.x - b.x) ** 2 + (a.y - b.y) ** 2 >= 24 ** 2 for n, a in enumerate(icons) for b in icons[:n])
