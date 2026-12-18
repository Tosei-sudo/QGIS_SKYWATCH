"""縮小時のピラミッド (core/coarser_level.py): which level is read, how many pixels, which one each map pixel shows."""
import numpy as np

from mikage.core.coarser_level import GDAL_PICKS, enlarge, level, picks, sizes
from mikage.core.config import parse_config
from mikage.core.raster_speed import COARSER_LEVEL, RasterSpeedOptions, raster_speed_of

LEVELS = (2.0, 4.0, 8.0, 16.0)


def test_the_coarser_level_is_read_between_two_levels():
    # Between two levels GDAL (3.8) reads the finer one; up to twice as coarse as a map pixel is read instead.
    assert level(LEVELS, 1.05, 1.05, 2) == 2
    assert level(LEVELS, 1.5, 1.5, 2) == 2
    assert level(LEVELS, 3.0, 3.0, 2) == 4
    assert level(LEVELS, 5.0, 5.0, 2) == 8
    # Near a level GDAL reads it by itself (less than 1.2 times as coarse): as before.
    assert GDAL_PICKS == 1.2
    assert level(LEVELS, 1.8, 1.8, 2) is None
    assert level(LEVELS, 3.5, 3.5, 2) is None
    assert level(LEVELS, 7.0, 7.0, 2) is None
    assert level(LEVELS, 2.0, 2.0, 2) is None  # (exactly a level)
    # 等倍, zoomed in, no pyramid, beyond the coarsest (GDAL reads that one), the setting at 1: as before.
    assert level(LEVELS, 1.0, 1.0, 2) is None
    assert level(LEVELS, 0.5, 0.5, 2) is None
    assert level((), 1.5, 1.5, 2) is None
    assert level(LEVELS, 40.0, 40.0, 2) is None
    assert level(LEVELS, 1.5, 1.5, 1) is None
    # A larger setting reaches further: three times as coarse.
    assert level(LEVELS, 1.5, 1.5, 3) == 4
    # GDAL counts the axis less reduced (pixels not square, or a map at another scale each way).
    assert level(LEVELS, 1.5, 6.0, 2) == 2


def test_the_pixels_read_make_gdal_read_that_level():
    # 1/1.5 on a 1700 × 1073 map, level 2: 1275 × 805 read, GDAL's factor 2 (at most the map's on each axis).
    assert sizes(1700, 1073, 1.5, 1.5, 2) == (1275, 805)
    assert sizes(1700, 1073, 1.5, 6.0, 2) == (1275, 1073)
    assert sizes(3, 2, 1.05, 1.05, 2) == (2, 1)


def test_each_map_pixel_shows_the_one_under_its_centre():
    assert picks(4, 2).tolist() == [0, 0, 1, 1]
    assert picks(3, 2).tolist() == [0, 1, 1]
    assert picks(5, 5).tolist() == [0, 1, 2, 3, 4]
    assert picks(4, 3).tolist() == [0, 1, 1, 2]
    read = np.arange(6, dtype=np.uint32)  # 3 wide, 2 high
    assert enlarge(read, 3, picks(4, 2), picks(4, 3)).tolist() == [[0, 1, 1, 2], [0, 1, 1, 2], [3, 4, 4, 5], [3, 4, 4, 5]]
    assert enlarge(read.reshape(2, 3), 3, picks(2, 2), picks(3, 3)).tolist() == [[0, 1, 2], [3, 4, 5]]


def test_the_settings_file():
    problems: list = []
    assert COARSER_LEVEL == 2.0
    assert raster_speed_of({}, problems).coarser_level == 2.0
    assert raster_speed_of({"coarserLevel": 1}, problems).coarser_level == 1.0
    assert raster_speed_of({"coarserLevel": "3"}, problems).coarser_level == 3.0
    assert not problems
    for bad in (0.5, "x", True, None, -2):
        found: list = []
        assert raster_speed_of({"coarserLevel": bad}, found).coarser_level == 2.0
        assert found and found[0].startswith("rasterSpeed.coarserLevel"), bad
    # A speed setting: off with the others.
    assert raster_speed_of({"coarserLevel": 3}, problems).coarser() == 3.0
    assert raster_speed_of(False, problems).coarser() == 1.0
    assert raster_speed_of({"enabled": False, "coarserLevel": 3}, problems).coarser() == 1.0
    assert parse_config({"rasterSpeed": {"coarserLevel": 1.5}})[0].raster_speed.coarser_level == 1.5
    # Kept by the plugin (the last settings file read) and back.
    options = RasterSpeedOptions(coarser_level=3.0)
    assert RasterSpeedOptions.from_json(options.to_json()) == options
    assert RasterSpeedOptions.from_json({"enabled": True}).coarser_level == 2.0
