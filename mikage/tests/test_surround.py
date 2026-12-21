"""周囲の先描き (core/surround.py): the picture's size, what an image costs to read, how coarse the next picture is."""
import pytest

from mikage.core import surround as sr


def test_the_picture_covers_three_screens_a_side_at_half_the_pixels():
    assert sr.size_of(1200, 800, 1.0, 2.0) == (1800, 1200, 2.0)
    # A screen of 1.5 device pixels to one: as fine for the eye, so more pixels.
    w, h, step = sr.size_of(1200, 800, 1.5, 2.0)
    assert (w, h) == (2700, 1800) and step == pytest.approx(2.0 / 1.5)
    # A large screen: never more than MOST_PIXELS, still the same area.
    w, h, step = sr.size_of(3840, 2160, 1.0, 2.0)
    assert w * h <= sr.MOST_PIXELS * 1.01 and step > 2.0
    assert w * step == pytest.approx(3 * 3840, rel=0.01) and h * step == pytest.approx(3 * 2160, rel=0.01)


def test_what_an_image_costs_to_read():
    # 1/8 in size: with a pyramid the level read is about as large as the picture, without one the whole area.
    assert sr.pixels_read(64_000_000, 1_000_000, [2, 4, 8, 16]) == 1_000_000
    assert sr.pixels_read(64_000_000, 1_000_000, []) == 64_000_000
    # A pyramid that stops short of it.
    assert sr.pixels_read(64_000_000, 1_000_000, [2]) == 16_000_000
    assert sr.pixels_read(0, 1_000_000, [2]) == 0 and sr.pixels_read(5, 0, []) == 0


def test_slow_pictures_get_coarser_then_rest():
    now = [100.0]
    pace = sr.Pace(lambda: now[0])
    assert pace.coarse() == sr.FINE
    pace.took(100)
    assert pace.coarse() == sr.FINE
    # Slow, or called off after as long: coarser.
    pace.took(900, finished=False)
    assert pace.coarse() == sr.COARSE
    pace.took(50, finished=False)  # (called off early says nothing)
    assert pace.coarse() == sr.COARSE
    pace.took(500)
    assert pace.coarse() == sr.COARSE
    pace.took(100)
    assert pace.coarse() == sr.FINE
    # Too slow even coarse: none for a while, then again.
    pace.took(5000)
    assert pace.coarse() == sr.COARSE
    pace.took(5000)
    assert pace.coarse() is None
    now[0] += sr.REST + 1
    assert pace.coarse() == sr.COARSE
    pace.took(5000)
    assert pace.coarse() is None
    pace.again()  # other layers
    assert pace.coarse() == sr.FINE
