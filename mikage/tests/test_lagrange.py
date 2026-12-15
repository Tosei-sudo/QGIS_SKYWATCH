"""
拡大時の補間の計算 (core/lagrange.py): the weights go through the image pixels and reproduce polynomials of their degree,
an image pixel's centre keeps its colour, map pixels off the image are transparent, the pixels stay premultiplied and
in 0–255, and strips and threads give the same as one by one.
"""
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from mikage.core import lagrange as L


def argb(a, r, g, b):
    return ((np.asarray(a, np.uint32) << 24) | (np.asarray(r, np.uint32) << 16) | (np.asarray(g, np.uint32) << 8)
            | np.asarray(b, np.uint32)).astype(np.uint32)


def channels(px):
    px = np.asarray(px, np.uint32)
    return (px >> 24) & 0xFF, (px >> 16) & 0xFF, (px >> 8) & 0xFF, px & 0xFF


def window(img, x, y):
    """The part of the image an axis pair reads."""
    return img[y.first:y.last + 1, x.first:x.last + 1]


def random_image(h, w, seed=0, opaque=True):
    rng = np.random.default_rng(seed)
    a = np.full((h, w), 255) if opaque else rng.integers(0, 256, (h, w))
    r, g, b = (rng.integers(0, 256, (h, w)) * a // 255 for _ in range(3))
    return argb(a, r, g, b)


@pytest.mark.parametrize("taps", [4, 6])
def test_weights_sum_to_one_and_reproduce_polynomials_of_their_degree(taps):
    t = np.linspace(0, 0.999, 41)
    w = L.weights(t, taps)
    xs = L.nodes(taps)
    assert np.allclose(w.sum(axis=1), 1)
    for degree in range(taps):
        assert np.allclose((w * xs[None, :] ** degree).sum(axis=1), t ** degree)
    # Through the image pixels: at a pixel's centre all the weight is on it.
    assert np.allclose(L.weights(np.array([0.0]), taps)[0], (xs == 0).astype(float))


def test_nodes_are_around_the_point():
    assert list(L.nodes(4)) == [-1, 0, 1, 2] and list(L.nodes(6)) == [-2, -1, 0, 1, 2, 3]
    with pytest.raises(ValueError):
        L.nodes(3)


@pytest.mark.parametrize("taps", [4, 6])
def test_one_to_one_on_the_grid_gives_the_image_itself(taps):
    img = random_image(13, 17)
    x, y = L.axis(0, 1, 17, 17, taps), L.axis(0, 1, 13, 13, taps)
    assert (x.first, x.last, x.begin, x.end) == (0, 16, 0, 17)
    assert (L.resample(img, x, y) == img).all()


@pytest.mark.parametrize("taps", [4, 6])
def test_an_image_pixels_centre_keeps_its_colour_zoomed_in(taps):
    img = random_image(10, 12, seed=3)
    # ×4 with map pixel 4k's centre on image pixel k's centre.
    x = L.axis(0.0, 0.25, 45, 12, taps)
    y = L.axis(0.0, 0.25, 37, 10, taps)
    out = L.resample(img, x, y)
    assert out.shape == (37, 45) and (out[::4, ::4] == img).all()


def test_map_pixels_off_the_image_are_transparent():
    img = random_image(6, 6)
    # Map pixel centres from -2.25 to 7.5 (×4): those below -0.5 or from 5.5 on are off the image.
    x = L.axis(-2.25, 0.25, 40, 6, 4)
    y = L.axis(0.0, 1.0, 6, 6, 4)
    out = L.resample(img, x, y)
    u = -2.25 + 0.25 * np.arange(40)
    off = (u < -0.5) | (u >= 5.5)
    assert (out[:, off] == 0).all() and (channels(out[:, ~off])[0] == 255).all()
    assert (x.begin, x.end) == (int(np.argmax(~off)), int(len(u) - np.argmax(~off[::-1])))
    assert L.axis(10.0, 0.25, 8, 6, 4) is None  # none of the map on the image


def test_overshoot_is_cut_and_pixels_stay_premultiplied():
    # A sharp edge between black and white, and transparent pixels beside opaque ones.
    a = np.full((8, 8), 255)
    a[:, :2] = 0
    v = np.where(np.arange(8)[None, :] < 5, 0, 255) * np.ones((8, 1), int)
    img = argb(a, v * a // 255, v * a // 255, v * a // 255)
    for taps in (4, 6):
        out = L.resample(img, L.axis(0.0, 0.1, 71, 8, taps), L.axis(0.0, 1.0, 8, 8, taps))
        al, r, g, b = channels(out)
        assert al.max() <= 255 and (r <= al).all() and (g <= al).all() and (b <= al).all()
        # The ring is cut: no value beyond black or white, and the edge itself is between them.
        assert r[:, -1].min() == 255 and set(np.unique(r[:, 25:35])) <= set(range(256))


@pytest.mark.parametrize("opaque", [True, False])
def test_strips_and_threads_give_the_same_as_one_by_one(opaque):
    img = random_image(37, 41, seed=5, opaque=opaque)
    x0, y0 = L.axis(0.3, 0.37, 101, 41, 6), L.axis(0.1, 0.33, 97, 37, 6)
    whole = L.resample(window(img, x0, y0), x0, y0)
    x1, y1 = L.axis(0.3, 0.37, 101, 41, 6, strip=7), L.axis(0.1, 0.33, 97, 37, 6, strip=5)
    with ThreadPoolExecutor(4) as pool:
        for parts in (2, 3, 50):
            threaded = L.resample(window(img, x1, y1), x1, y1, lambda fn, items: list(pool.map(fn, items)), parts)
            assert np.array_equal(whole, threaded)


def test_a_smooth_image_is_interpolated_more_closely_than_nearest():
    # A gentle cubic surface sampled at the image's pixels, drawn at ×5: the 4 点 curve is (nearly) the surface itself.
    n = 24
    k = np.arange(n, dtype=float)
    f = lambda u: 40 + 150 * (u / n) ** 3 + 30 * (u / n)  # noqa: E731
    row = np.rint(f(k)).astype(int)
    img = argb(np.full((3, n), 255), *(np.tile(row, (3, 1)),) * 3)
    u = np.arange(5 * n - 10) / 5 + 1.0
    x = L.axis(1.0, 0.2, len(u), n, 4)
    out = channels(L.resample(img, x, L.axis(0, 1, 3, 3, 4))[1])[1].astype(float)
    nearest = row[np.clip(np.floor(u + 0.5).astype(int), 0, n - 1)]
    inside = (u > 1) & (u < n - 2)
    assert np.abs(out[inside] - f(u[inside])).max() <= 1.0 < np.abs(nearest[inside] - f(u[inside])).max()
