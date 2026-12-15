"""
関心地域の離れた部分 (tsudo 2026-12-03 「関心地域、マルチポリゴン対応できないかな」): an area's rings told apart into
parts and holes, in words, a part found by a click and taken away (core/shapes); one ring or several taken as rings.
"""
from mikage.core.shapes import as_rings, is_ring, part_at, parts_text, polygons_of, without_part


def square(x, y, size=1.0, clockwise=False):
    ring = [[x, y], [x + size, y], [x + size, y + size], [x, y + size], [x, y]]
    return list(reversed(ring)) if clockwise else ring


def test_parts_and_holes_in_words():
    assert parts_text([square(0, 0)]) == "頂点 4"
    # Two parts apart, whichever way they turn; a hole in the first.
    rings = [square(0, 0, 4), square(10, 0, clockwise=True), square(1, 1, 1, clockwise=True)]
    assert len(polygons_of(rings)) == 2
    assert parts_text(rings) == "2 か所・頂点 12・穴 1"
    assert parts_text([square(0, 0, 4), square(1, 1)]) == "頂点 8・穴 1"


def test_the_part_at_a_click():
    rings = [square(0, 0, 4), square(1, 1), square(10, 0)]
    assert part_at(rings, 10.5, 0.5) == 1
    assert part_at(rings, 3.5, 3.5) == 0
    # In the hole of the big part: not that part (nor any, out of reach).
    assert part_at(rings, 1.5, 1.5) is None
    # Beside a part: found within the reach only.
    assert part_at(rings, 11.2, 0.5) is None and part_at(rings, 11.2, 0.5, reach=0.3) == 1
    assert part_at([], 0, 0, reach=10) is None


def test_a_part_taken_away_with_its_holes():
    rings = [square(0, 0, 4), square(1, 1), square(10, 0)]
    assert without_part(rings, 0) == [square(10, 0)]
    assert without_part(rings, 1) == [square(0, 0, 4), square(1, 1)]


def test_one_ring_or_several():
    ring = [[0, 0], [1, 0], [1, 1]]
    assert is_ring(ring) and not is_ring([ring]) and not is_ring([]) and not is_ring(None)
    assert as_rings(ring) == [[[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 0.0]]]
    assert as_rings([ring, [[5, 5], [6, 5]]]) == as_rings(ring)
    assert as_rings(None) == [] and as_rings([]) == []


def test_an_outline_crossing_itself_is_told():
    """A 不可範囲 drawn as a polygon (2026-12-15) is refused when its outline crosses itself."""
    from mikage.core.shapes import crosses_itself

    square = [[0, 0], [1, 0], [1, 1], [0, 1], [0, 0]]
    assert not crosses_itself(square) and not crosses_itself(square[:-1])
    # A figure of eight, either closed or not.
    assert crosses_itself([[0, 0], [1, 0], [0, 1], [1, 1], [0, 0]]) and crosses_itself([[0, 0], [1, 0], [0, 1], [1, 1]])
    # Concave (an L): fine.
    assert not crosses_itself([[0, 0], [2, 0], [2, 1], [1, 1], [1, 2], [0, 2]])
    # An edge going back over the one before it, a corner touching another edge.
    assert crosses_itself([[0, 0], [2, 0], [1, 0], [1, 1]])
    assert crosses_itself([[0, 0], [2, 0], [2, 2], [1, 0], [0, 2]])
    # Fewer than four corners never cross.
    assert not crosses_itself([[0, 0], [1, 0], [0, 1]])
