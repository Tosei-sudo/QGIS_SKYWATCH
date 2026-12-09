"""
Footprints whose parts overlap (tsudo 2026-12-09 「レコードの範囲が重なってる部分が、穴開きとして扱われる不具合があると思う」
「重なっている部分はユニオンとして、1つの大きなポリゴンとすること」): a record's footprint of several overlapping parts,
and a joined image's scenes that overlap, are one area (their union), not one with a hole where they overlap. A real
hole (an anticlockwise ring) stays a hole.
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from mikage.core.catalog.api import CatalogRecord  # noqa: E402
from mikage.core.image_joins import ImageJoin  # noqa: E402
from mikage.core.shapes import in_rings, polygons_of  # noqa: E402
from mikage.qgis_io.catalog_io import footprint, listed_record, union_rings  # noqa: E402
from mikage.qgis_io.image_joins_io import joined_image  # noqa: E402
from mikage.qgis_io.listed_layers import footprint_geometry  # noqa: E402

# Clockwise (Esri's outer rings): A 0–2 × 0–2 and B 1–3 × 1–3 share the square 1–2 × 1–2.
A = [[0, 0], [0, 2], [2, 2], [2, 0], [0, 0]]
B = [[1, 1], [1, 3], [3, 3], [3, 1], [1, 1]]
# Far from both.
C = [[10, 0], [10, 1], [11, 1], [11, 0], [10, 0]]
# An anticlockwise ring inside A: a hole.
HOLE = [[0.2, 0.2], [0.6, 0.2], [0.6, 0.6], [0.2, 0.6], [0.2, 0.2]]


def record(image_id, rings, ms=1_700_000_000_000):
    return CatalogRecord({}, {"rings": rings}, image_id, ms, None, None, "ALOS-2", None, None, None)


def test_a_records_overlapping_parts_are_one_area():
    g = footprint({"rings": [A, B]})
    # 4 + 4 − 1 (before: 6, the shared square a hole).
    assert g.area() == pytest.approx(7.0) and g.isGeosValid() and g.isMultipart()
    assert g.contains(g.fromWkt("POINT (1.5 1.5)"))
    # Apart: two parts; a hole stays a hole.
    assert footprint({"rings": [A, C]}).area() == pytest.approx(5.0)
    holed = footprint({"rings": [A, HOLE, B]})
    assert holed.area() == pytest.approx(7.0 - 0.16) and not holed.contains(holed.fromWkt("POINT (0.4 0.4)"))


def test_an_image_without_its_file_covers_the_overlap():
    image = listed_record(record("S-1", [A, B]))
    assert len(polygons_of(image.rings)) == 1 and in_rings(image.rings, 1.5, 1.5)
    assert footprint_geometry(image).area() == pytest.approx(7.0)


def test_a_joined_images_overlapping_scenes_are_one_polygon():
    image = joined_image(ImageJoin("S-1", ("S-1", "S-2", "S-3")), [record("S-1", [A]), record("S-2", [B], 1_700_000_010_000),
                                                                   record("S-3", [C], 1_700_000_020_000)])
    # S-1 and S-2 one polygon over their overlap, S-3 a part of its own.
    assert len(polygons_of(image.rings)) == 2 and in_rings(image.rings, 1.5, 1.5) and in_rings(image.rings, 10.5, 0.5)
    assert footprint_geometry(image).area() == pytest.approx(8.0)
    assert union_rings([]) == []


def test_footprints_overlap_only_when_they_share_area():
    """結合ルール 「範囲が重なるシーンだけつなぐ」 (tsudo 2026-12-09): the polygons, not their boxes; touching is not overlapping."""
    from mikage.qgis_io.catalog_io import footprints_overlap

    # Two diagonal strips whose boxes overlap but whose polygons do not.
    d1 = [[0, 0], [1, 1], [1.2, 0.8], [0.2, -0.2], [0, 0]]
    d2 = [[0.6, 0], [1.6, 1], [1.8, 0.8], [0.8, -0.2], [0.6, 0]]
    assert footprint({"rings": [d1]}).boundingBox().intersects(footprint({"rings": [d2]}).boundingBox())
    assert not footprints_overlap(record("D-1", [d1]), record("D-2", [d2]))
    assert footprints_overlap(record("A", [A]), record("B", [B]))
    touching = [[2, 0], [2, 2], [4, 2], [4, 0], [2, 0]]
    assert not footprints_overlap(record("A", [A]), record("T", [touching]))
    assert not footprints_overlap(record("A", [A]), CatalogRecord({}, None, "N", 0, None, None, "", None, None, None))


def test_the_rule_form_keeps_the_overlap_switch():
    from mikage.core.image_join_rules import JoinRule, same_keys_of
    from mikage.ui.image_join_rules_dialog import JoinRuleForm

    form = JoinRuleForm([], JoinRule("テイク", same_keys_of("sensor")[0], overlap=True))
    assert form.overlap.isChecked() and form.rule()[0].overlap
    form.overlap.setChecked(False)
    assert not form.rule()[0].overlap
    form.close()
    assert not JoinRuleForm([]).overlap.isChecked()
