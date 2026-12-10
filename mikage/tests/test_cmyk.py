"""CMYK を RGB に (core.cmyk): the formula, the inks' 100 % value, which bands are C・M・Y・K, and the no-data value."""
import numpy as np
import pytest

from mikage.core import cmyk


def rgb_of(c, m, y, k, full=255, out_dtype=np.uint8, out_full=255, **kw):
    a = [np.array([[v]]) for v in (c, m, y, k)]
    return cmyk.to_rgb(*a, full=full, out_dtype=out_dtype, out_full=out_full, **kw)[:, 0, 0].tolist()


def test_the_formula():
    assert rgb_of(0, 0, 0, 0) == [255, 255, 255]  # paper
    assert rgb_of(0, 0, 0, 255) == [0, 0, 0]  # black ink
    assert rgb_of(255, 0, 0, 0) == [0, 255, 255]  # cyan
    assert rgb_of(0, 255, 0, 0) == [255, 0, 255]  # magenta
    assert rgb_of(0, 0, 255, 0) == [255, 255, 0]  # yellow
    assert rgb_of(0, 255, 255, 0) == [255, 0, 0]  # red
    # Half the black: half of every light; libtiff's own conversion of (40, 80, 120, 160) is (80, 65, 50).
    assert rgb_of(0, 0, 0, 127) == [128, 128, 128]
    assert rgb_of(40, 80, 120, 160) == [80, 65, 50]
    # 16 bits in and out, and 16 bits made 8 bits; values beyond 100 % are 100 %.
    assert rgb_of(65535, 0, 32768, 0, full=65535, out_dtype=np.uint16, out_full=65535) == [0, 65535, 32767]
    assert rgb_of(65535, 0, 32768, 0, full=65535) == [0, 255, 127]
    assert rgb_of(300, 0, 0, -5) == [0, 255, 255]
    # Floats: in their own range.
    assert rgb_of(0.25, 0, 0, 0.5, full=1.0, out_dtype=np.float32, out_full=1.0) == pytest.approx([0.375, 0.5, 0.5])


def test_the_full_ink_value():
    assert cmyk.full_of(np.uint8) == 255 and cmyk.full_of(np.uint16) == 65535 and cmyk.full_of(np.int16) == 32767
    assert cmyk.full_of(np.uint16, nbits=12) == 4095 and cmyk.full_of(np.uint8, nbits=8) == 255
    assert cmyk.full_of(np.float32, 0.93) == 1 and cmyk.full_of(np.float32, 87.5) == 100
    assert cmyk.full_of(np.float64, 200) == 255 and cmyk.full_of(np.float32, 1e6) == 65535
    assert cmyk.full_of(np.float32, None) == 1


def test_which_bands_are_c_m_y_k():
    assert cmyk.band_order(["Cyan", "Magenta", "Yellow", "Black"]) == ((1, 2, 3, 4), "marked")
    assert cmyk.band_order(["Black", "Yellow", "Magenta", "Cyan", "Alpha"], [5]) == ((4, 3, 2, 1), "marked")
    # Not marked: the first four value bands (an alpha band left out).
    assert cmyk.band_order(["Gray", "Undefined", "Undefined", "Undefined"]) == ((1, 2, 3, 4), "guessed")
    assert cmyk.band_order(["Alpha", "Gray", "Undefined", "Undefined", "Undefined"], [1]) == ((2, 3, 4, 5), "guessed")
    # Four bands written as RGB (GDAL's default for 4 bands of 8 bits): guessed too.
    assert cmyk.band_order(["Red", "Green", "Blue", "Undefined"]) == ((1, 2, 3, 4), "guessed")
    # RGB(A) images and too few bands: none.
    assert cmyk.band_order(["Red", "Green", "Blue", "Alpha"], [4]) == (None, "rgb")
    assert cmyk.band_order(["Gray", "Undefined", "Undefined"]) == (None, "few")
    # One mark twice: not marked.
    assert cmyk.band_order(["Cyan", "Cyan", "Yellow", "Black"])[1] == "guessed"


def test_the_no_data_value():
    assert cmyk.out_no_data(None, False, np.uint8) is None
    assert cmyk.out_no_data(0, False, np.uint8) == 0 and cmyk.out_no_data(255, False, np.uint8) == 255
    # Kept when the output type holds it, else 0; transparent pixels without one: 0, or NaN for floats.
    assert cmyk.out_no_data(65535, False, np.uint8) == 0 and cmyk.out_no_data(-1, False, np.uint16) == 0
    assert cmyk.out_no_data(None, True, np.uint16) == 0 and np.isnan(cmyk.out_no_data(None, True, np.float32))
    assert cmyk.out_no_data(-9999, False, np.float32) == -9999 and np.isnan(cmyk.out_no_data(float("nan"), False, np.float32))


def test_no_data_and_the_real_pixels_that_equal_it():
    c = np.array([[0, 255, 0]])
    m = np.array([[0, 0, 0]])
    y = np.array([[0, 0, 0]])
    k = np.array([[0, 0, 255]])
    valid = np.array([[False, True, True]])
    out = cmyk.to_rgb(c, m, y, k, 255, np.uint8, 255, valid=valid, no_data=0)
    # No value: 0 in every band. Cyan's red 0 and black's 0s move to 1 (QGIS hides a pixel when one band is no data).
    assert out[:, 0, :].T.tolist() == [[0, 0, 0], [1, 255, 255], [1, 1, 1]]
    # No data at white: down one step.
    out = cmyk.to_rgb(c, m, y, np.zeros_like(k), 255, np.uint8, 255, valid=np.ones((1, 3), bool), no_data=255)
    assert out[:, 0, :].T.tolist() == [[254, 254, 254], [0, 254, 254], [254, 254, 254]]
    # Floats: NaN where there is no value.
    out = cmyk.to_rgb(c, m, y, k, 255, np.float32, 1.0, valid=valid, no_data=float("nan"))
    assert np.isnan(out[:, 0, 0]).all() and out[:, 0, 1].tolist() == [0, 1, 1]
