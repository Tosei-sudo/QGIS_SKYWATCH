"""
クリーニング（光学） (core/enhance/cleaning.py): the values put where the network was taught pictures and back, pixels that
do not count filled from those near them, tiles meeting without seams, one band, what is brighter than the network was
taught, and 仕上げ.
"""
import numpy as np
import pytest

from mikage.core.enhance import cleaning as c


def enlarge(x):
    """Stands for the network: 1 × 3 × H × W at twice its pixels, bilinear."""
    padded = np.pad(x[0], ((0, 0), (1, 1), (1, 1)), mode="edge")
    return c.enlarged(padded)[None]


def smooth(h, w, bands=3, seed=1):
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    rng = np.random.default_rng(seed)
    return np.stack([0.4 + 0.2 * np.sin(x / (9 + b)) * np.cos(y / (11 - b)) + rng.normal(0, 0.02, (h, w)) for b in range(bands)]).astype(np.float32)


def test_values_go_where_the_network_was_taught_and_come_back():
    bands = [np.array([[300, 900], [1500, 4095]], np.uint16), np.array([[-5.5, 0.0], [10.0, 99.0]])]
    black, white = [300, 0], [1500, 10]
    picture = c.put(bands, black, white)
    assert picture.dtype == np.float32
    assert picture[0, 0, 0] == pytest.approx(c.DARK) and picture[0, 1, 0] == pytest.approx(c.LIGHT)
    assert picture[1, 0, 1] == pytest.approx(c.DARK) and picture[1, 1, 0] == pytest.approx(c.LIGHT)
    for band, again in zip(bands, c.back(picture, black, white)):
        assert np.allclose(again, band, atol=1e-3)
    # One value everywhere: nothing to stretch by, and no division by 0.
    assert np.isfinite(c.put([np.full((2, 2), 7.0)], [7.0], [7.0])).all()


def test_pixels_that_do_not_count_take_the_mean_of_those_near_them():
    picture = np.stack([np.full((37, 50), 0.2, np.float32), np.full((37, 50), 0.6, np.float32)])
    picture[:, :, 30:] += 0.2
    valid = np.ones((37, 50), bool)
    valid[:, :20] = False
    valid[5, 40] = False
    given = np.where(valid, picture, np.nan)
    out = c.filled(given, valid)
    assert np.isfinite(out).all() and np.array_equal(out[:, valid], picture[:, valid])
    assert np.allclose(out[0, :, :16], 0.2, atol=0.12) and out[1, 5, 40] == pytest.approx(0.8)
    assert c.filled(picture, np.ones_like(valid)) is picture
    assert not c.filled(given, np.zeros_like(valid)).any()


def test_tiles_meet_without_seams_and_one_is_twice_the_image():
    whole = smooth(c.TILE + c.STEP, c.TILE + c.STEP)
    parts = [[c.restored(whole[:, y:y + c.TILE, x:x + c.TILE], enlarge) for x in (0, c.STEP)] for y in (0, c.STEP)]
    assert parts[0][0].shape == (3, 2 * c.STEP, 2 * c.STEP)
    joined = np.concatenate([np.concatenate(row, axis=2) for row in parts], axis=1)
    inner = whole[:, c.MARGIN - 1:1 - c.MARGIN, c.MARGIN - 1:1 - c.MARGIN]
    assert np.allclose(joined, c.enlarged(inner), atol=1e-6)
    assert np.allclose(c.halved(joined), inner[:, 1:-1, 1:-1], atol=0.05)
    assert list(c.tiles(0, c.STEP - 1)) == [0] and list(c.tiles(c.STEP - 1, 2 * c.STEP)) == [0, 1, 2]


def test_one_band_goes_in_as_gray_and_comes_back_as_one():
    seen = []

    def run(x):
        seen.append(x)
        return enlarge(x)
    out = c.restored(smooth(c.TILE, c.TILE, 1), run)
    assert out.shape == (1, 2 * c.STEP, 2 * c.STEP)
    assert seen[0].shape == (1, 3, c.TILE, c.TILE) and np.array_equal(seen[0][0, 0], seen[0][0, 2])


def test_what_is_brighter_than_the_network_was_taught_stays_as_bright():
    tile = smooth(c.TILE, c.TILE)
    tile[:, 100:140, 100:140] = 6.0  # (a cloud over a dark sea)
    given = []

    def run(x):
        given.append(float(x.max()))
        return enlarge(x)
    out = c.restored(tile, run)
    assert given[0] == pytest.approx(c.HIGHEST)
    inner = tile[:, c.MARGIN - 1:1 - c.MARGIN, c.MARGIN - 1:1 - c.MARGIN]
    assert np.allclose(out, c.enlarged(inner), atol=1e-5) and out.max() == pytest.approx(6.0)


@pytest.mark.parametrize("finer", (1, 2))
def test_finishing_a_part_gives_the_whole_s_pixels(finer):
    picture = np.maximum(smooth(160 * finer, 200 * finer), 0)
    picture[:, 60 * finer:80 * finer, 70 * finer:120 * finer] += 0.3
    whole = c.finished(picture, finer)
    assert whole.shape == picture.shape
    # A part from an even image pixel on, REACH image pixels at its edges cut off.
    y, x, r = 40 * finer, 50 * finer, c.REACH * finer
    part = c.finished(picture[:, y:y + 101 * finer, x:x + 99 * finer], finer)
    assert np.allclose(part[:, r:-r, r:-r], whole[:, y + r:y + 101 * finer - r, x + r:x + 99 * finer - r], atol=2e-3)


def test_finishing_lifts_detail_and_colour_but_not_a_flat_or_black_area():
    flat = np.stack([np.full((64, 64), v, np.float32) for v in (0.3, 0.3, 0.3)])
    assert np.allclose(c.finished(flat, 1), flat, atol=1e-4)
    black = np.random.default_rng(3).normal(0, 0.002, (3, 64, 64)).astype(np.float32)
    assert abs(c.finished(black, 1)).max() < 0.02  # (no coloured specks)
    detail = smooth(64, 64)
    lifted = c.finished(detail, 1)
    assert lifted.mean(axis=0).std() > 1.05 * detail.mean(axis=0).std()
    assert (lifted - lifted.mean(axis=0)).std() > 1.1 * (detail - detail.mean(axis=0)).std()
    gray = c.finished(detail[:1], 1)
    assert gray.shape == (1, 64, 64) and gray.std() > detail[:1].std()
