"""
回した地図・ピラミッドのない大きな画像の描き方の計算 (core/image_draw.py; tsudo 2026-12-22, 案 B・C): the pixels a turned map's
upright picture is taken on, how a large image is cut in parts, which of its open files reads which.
"""
import math

import pytest

from mikage.core import image_draw as m


@pytest.mark.parametrize("step, levels, size, own", [
    (1.0, (2, 4), 1.0, True),      # 等倍: the image's own pixels
    (1.6, (2, 4), 1.0, True),      # a map pixel covers one or a little more
    (1.9, (2, 4), 2.0, True),      # the level's
    (3.0, (2, 4), 2.0, True),
    (8.0, (2, 4), 8.0, False),     # zoomed out past the levels: the map's (縮小・拡大をなめらかに reads them)
    (0.5, (2, 4), 0.5, False),     # zoomed in: the map's
    (1.8, (), 1.8, False),
])
def test_the_picture_a_turned_map_is_made_from_is_on_the_images_pixels_near_them(step, levels, size, own):
    assert m.grid(step, 1.0, levels) == (size, own)


def test_an_unknown_scale_takes_the_maps_pixels():
    assert m.grid(2.0, 0.0) == (2.0, False)


def whole(parts, width, height):
    """How many of the parts cover each pixel of the picture: one."""
    seen = [[0] * width for _ in range(height)]
    for p in parts:
        for y in range(p.y, p.y + p.height):
            for x in range(p.x, p.x + p.width):
                seen[y][x] += 1
    return {n for row in seen for n in row} == {1}


@pytest.mark.parametrize("block", [(4000, 1), (4000, 16), (256, 256), (512, 128)])
@pytest.mark.parametrize("step", [(10.0, 10.0), (7.3, 7.3), (1.0, 1.0)])
def test_the_parts_cover_the_picture_once_cut_where_the_images_blocks_begin(block, step):
    width, height = 160, 120
    offset = (333.0, 517.0)
    parts = m.parts(width, height, step, offset, (4000, 3000), block, (width, height), pixels=1 << 18)
    assert whole(parts, width, height)
    for p in parts:
        # The first pixel's centre is in a block of its own: the block of the pixel before is another part's.
        for at, off, one, size in ((p.x, offset[0], step[0], block[0]), (p.y, offset[1], step[1], block[1])):
            if at:
                assert math.floor((off + (at + 0.5) * one) / size) > math.floor((off + (at - 0.5) * one) / size)
    if block[0] >= 4000:
        assert all(p.x == 0 and p.width == width for p in parts)  # (strips: whole rows)


@pytest.mark.parametrize("block, wide", [((4000, 1), 1), ((256, 256), 8)])
def test_the_picture_a_little_larger_than_the_image_has_no_parts_of_its_edge(block, wide):
    """The whole image on the screen: QGIS's picture is out to whole map pixels, a pixel more than it. Of its own, that
    pixel's column would read every strip again (the 2026-12-22 bench: twice the time)."""
    parts = m.parts(402, 302, (10.0, 10.0), (-9.0, -9.0), (4000, 3000), block, (500, 400), pixels=1 << 18)
    assert whole(parts, 402, 302) and len({p.x for p in parts}) == wide
    assert min(p.width for p in parts) > 20 and min(p.height for p in parts) > 5


def test_a_place_of_the_image_is_the_same_part_after_a_pan():
    """What a file has read (GDAL's memory) is asked of it again: its places do not depend on where the map begins."""
    args = (8.0, 8.0), (20000, 20000), (256, 256), (400, 300)
    here = {p.places for p in m.parts(400, 300, args[0], (1024.0, 1024.0), *args[1:], pixels=1 << 20)}
    there = {p.places for p in m.parts(400, 300, args[0], (1024.0 + 512, 1024.0 + 256), *args[1:], pixels=1 << 20)}
    assert here & there and len(here | there) < len(here) + len(there)


def test_there_are_not_too_many_parts_nor_thin_ones():
    parts = m.parts(1700, 1000, (60.0, 60.0), (0.0, 0.0), (100000, 60000), (256, 256), (1700, 1000), pixels=1 << 20)
    assert 2 <= len(parts) <= 2 * m.MOST_PARTS
    assert min(p.height for p in parts if p.y + p.height < 1000) >= m.PART_ROWS - 1


def test_the_middle_is_read_first_and_what_a_turned_map_does_not_show_is_not():
    parts = m.parts(400, 400, (10.0, 10.0), (0.0, 0.0), (4000, 4000), (4000, 1), (400, 400),
                    needed=lambda y, rows: m.columns_in([(200, 0), (400, 200), (200, 400), (0, 200)], y, rows), pixels=1 << 18)
    assert abs(parts[0].y + parts[0].height / 2 - 200) <= parts[0].height
    top = min(parts, key=lambda p: p.y)
    assert top.width < 400 and max(p.width for p in parts) == 400
    assert m.parts(0, 10, (1, 1), (0, 0), (10, 10), (10, 1), (10, 10)) == []


def test_columns_a_turned_map_shows():
    diamond = [(5, 0), (10, 5), (5, 10), (0, 5)]
    assert m.columns_in(diamond, 0, 10) == (0, 10)
    assert m.columns_in(diamond, 0, 1) == (4, 6)
    assert m.columns_in(diamond, 20, 1) == (0, 0)


def test_the_coarse_picture_only_where_it_reads_much_less():
    rows = m.coarse_factor(7, 7, 12000, 1, 1700, 1000)   # strips of a row: one of 56 rows
    assert rows == m.COARSE
    assert m.coarse_factor(7, 7, 256, 256, 1700, 1000) is None  # tiles: nearly all of them either way
    assert m.coarse_factor(7, 7, 12000, 1, 20, 20) is None


def test_bands_of_a_large_turned_picture():
    assert m.bands(1000, 1000, lambda y, rows: (0, 1000)) == []
    bands = m.bands(3000, 2000, lambda y, rows: (0, 3000) if y else (0, 0))
    assert bands and all(b.width == 3000 for b in bands) and min(b.y for b in bands) > 0
    assert sum(b.height for b in bands) + min(b.y for b in bands) == 2000


def test_each_open_file_reads_again_what_it_has_read():
    a, b, c = (m.Part(i, 0, 1, 1, ((i, 0),)) for i in range(3))
    read_by = {(0, 0): 7, (1, 0): 8}
    assert m.reader_of(a, read_by, {7, 8}) == 7 and m.reader_of(a, read_by, {8}) is None
    left = [a, b, c]
    assert m.next_part(left, 8, read_by, {7, 8}) is b and left == [a, c]
    assert m.next_part(left, 8, read_by, {7, 8}) is c  # (none of the others has it)
    assert m.next_part(left, 8, read_by, {7, 8}) is None and left == [a]  # (7 has it in memory)
    assert m.next_part(left, 9, read_by, {8, 9}) is a  # (7 is gone)
