"""
Searching several image catalogs as one (core/catalog/cross.py; tsudo 2026-12-02): `group` and `crossSearch` in
the settings file, the catalog box's entries, the versions of one image put together and the list's columns.
"""
from dataclasses import replace

from mikage.core.catalog.config import catalog_of
from mikage.core.catalog.cross import (
    ALL_LABEL, RecordMerger, catalog_entries, entry_columns, lookup_order, merge_records, unmet, versions_text,
)
from mikage.core.catalog.query import EMPTY_SEARCH
from mikage.core.catalog.search import cell_text, record_of, sort_value

URL = "https://gis.example/arcgis/rest/services/{}/FeatureServer/0"


def catalog(label, name, **more):
    value = {"label": label, "url": URL.format(name), "fields": {"id": "IMG_ID", "acquired": "ACQ", "source": "PATH"}}
    fields = more.pop("fields", {})
    value["fields"].update(fields)
    value.update(more)
    if value.get("imageFiles") is False:
        del value["fields"]["source"]
    problems: list[str] = []
    c = catalog_of(value, problems, 0)
    assert problems == [], problems
    return c


def record(c, attributes, oid=None):
    r = record_of({"attributes": {**attributes, **({"OBJECTID": oid} if oid is not None else {})},
                   "geometry": {"rings": [[[0, 0], [0, 1], [1, 1], [0, 0]]]}}, c.fields)
    r.catalog = c
    return r


def test_group_and_cross_search_in_the_settings_file():
    problems: list[str] = []
    files = catalog_of({"url": URL.format("A"), "group": " 衛星画像 ", "crossSearch": False,
                        "fields": {"id": "IMG_ID", "source": "PATH"}}, problems, 0)
    assert problems == [] and files.group == "衛星画像" and files.cross_search is False
    # Without a group or crossSearch: alone, searched with the others.
    plain = catalog_of({"url": URL.format("B"), "fields": {"source": "PATH"}}, problems, 1)
    assert problems == [] and plain.group is None and plain.cross_search is True
    # A group needs the image id (the versions' images are told apart by it); bad values are named.
    no_id = catalog_of({"url": URL.format("C"), "group": "衛星画像", "fields": {"source": "PATH"}}, problems, 2)
    assert no_id.group is None and "fields.id" in problems[-1]
    bad = catalog_of({"url": URL.format("D"), "group": 3, "crossSearch": "no", "fields": {"id": "ID", "source": "PATH"}}, problems, 3)
    assert bad.group is None and bad.cross_search is True
    assert any("group は" in p for p in problems) and any("crossSearch は" in p for p in problems)


def test_the_entries_all_first_a_groups_versions_as_one():
    files = catalog("衛星画像（画像あり）", "Files", group="衛星画像")
    ledger = catalog("衛星画像（台帳）", "Ledger", group="衛星画像", imageFiles=False)
    radar = catalog("レーダー", "Radar")
    slow = catalog("古い画像", "Old", crossSearch=False)
    entries = catalog_entries([files, radar, ledger, slow])
    assert [(e.label, e.kind) for e in entries] == [(ALL_LABEL, "all"), ("衛星画像", "group"), ("レーダー", "one"), ("古い画像", "one")]
    every, group = entries[0], entries[1]
    # 「すべてのカタログ」: every catalog but `crossSearch: false`; a group's versions in their order.
    assert every.catalogs == [files, ledger, radar]
    assert group.catalogs == [files, ledger] and group.first is files and group.image_files and group.without_files
    # While practising, last (the sample catalog stays first).
    assert catalog_entries([files, radar], every_last=True)[-1].kind == "all"
    # One catalog, or one group: nothing to search across.
    assert [e.label for e in catalog_entries([files, ledger])] == ["衛星画像"]
    assert [e.label for e in catalog_entries([radar, slow])] == ["レーダー", "古い画像"]
    assert [e.label for e in catalog_entries([files, radar], every=False)] == ["衛星画像", "レーダー"]
    # Names given by the screen (「（練習用）」 after practice-only ones).
    assert [e.label for e in catalog_entries([files, ledger], lambda t: t + "（練習用）")] == ["衛星画像（練習用）"]


def test_the_versions_of_an_image_as_one_the_one_with_its_file_first():
    files = catalog("画像あり", "Files", group="衛星画像", fields={"sensor": "SENSOR"})
    ledger = catalog("台帳", "Ledger", group="衛星画像", imageFiles=False, fields={"id": "SCENE", "angle": "ANGLE"})
    radar = catalog("レーダー", "Radar")
    merger = RecordMerger([ledger, files, radar])
    # The ledger answers first: its images listed.
    a_ledger = record(ledger, {"SCENE": "img-a ", "ACQ": 5, "ANGLE": 12}, 1)
    b_ledger = record(ledger, {"SCENE": "IMG-B", "ACQ": 4, "ANGLE": 3}, 2)
    new, changed = merger.add([a_ledger, b_ledger])
    assert [r.id for r in new] == ["img-a ", "IMG-B"] and changed == []
    shown_a = new[0]
    assert shown_a.catalog is ledger and shown_a.source is None
    # The version with files: the same row (its id letter case and spaces aside), opened from it, the angle kept.
    a_files = record(files, {"IMG_ID": "IMG-A", "ACQ": 5, "SENSOR": "WV3", "PATH": "\\\\nas\\a.tif"}, 7)
    c_files = record(files, {"IMG_ID": "IMG-C", "ACQ": 3, "SENSOR": "WV3", "PATH": "\\\\nas\\c.tif"}, 8)
    # Another catalog (not of the group) with the same id: never merged.
    a_radar = record(radar, {"IMG_ID": "IMG-A", "ACQ": 6, "PATH": "https://x/a.tif"}, 1)
    new, changed = merger.add([a_files, c_files, a_radar])
    assert [r.id for r in new] == ["IMG-C", "IMG-A"] and new[1] is a_radar
    assert changed == [shown_a]
    assert shown_a.catalog is files and shown_a.id == "IMG-A" and shown_a.source.value == "\\\\nas\\a.tif"
    assert shown_a.sensor == "WV3" and shown_a.angle == 12 and shown_a.object_id == 7
    assert [v.catalog for v in shown_a.other_versions] == [ledger]
    assert versions_text(shown_a) == "画像あり・台帳"
    # Read again (a 続き after new images came): once.
    assert merger.add([record(files, {"IMG_ID": "IMG-C", "ACQ": 3, "PATH": "x"}, 8)]) == ([], [])
    assert len(merger.records) == 4 and merger.read == 5
    # A version without its file's place: the one of the settings file's first catalog stays.
    d_ledger = record(ledger, {"SCENE": "D", "ACQ": 1}, 3)
    d_files = record(files, {"IMG_ID": "D", "ACQ": 1, "PATH": None}, 9)
    merged = merge_records([d_files, d_ledger], [ledger, files])
    assert len(merged) == 1 and merged[0].catalog is ledger


def test_the_columns_of_several_catalogs_and_their_values():
    files = catalog("画像あり", "Files", group="衛星画像", fields={"sensor": "SENSOR"},
                    labels={"id": "シーン"}, columns=[{"field": "NOTE", "label": "備考"}])
    ledger = catalog("台帳", "Ledger", group="衛星画像", imageFiles=False, fields={"angle": "ANGLE"},
                     columns=[{"field": "MEMO", "label": "備考"}, {"field": "AREA", "label": "地域"}])
    group = catalog_entries([files, ledger])[0]
    columns = entry_columns(group)
    assert [(c.key, c.label) for c in columns] == [
        ("id", "シーン"), ("acquired", "撮像日時"), ("sensor", "センサー"), ("angle", "角度"),
        ("heading:備考", "備考"), ("heading:地域", "地域")]
    # A catalog alone: its own columns as before.
    assert [c.key for c in entry_columns(catalog_entries([files])[0])] == ["id", "acquired", "sensor", "column:NOTE"]
    shown = merge_records([record(files, {"IMG_ID": "A", "ACQ": 1, "PATH": "a", "NOTE": ""}, 1),
                           record(ledger, {"IMG_ID": "A", "ACQ": 1, "MEMO": "雲あり", "AREA": "横須賀"}, 1)], [files, ledger])[0]
    # Each column from the version that has a value (the one opened first).
    assert cell_text(shown, "heading:備考") == "雲あり" and cell_text(shown, "heading:地域") == "横須賀"
    assert sort_value(shown, "heading:地域") == "横須賀" and cell_text(shown, "heading:ない") == ""


def test_a_catalog_that_cannot_apply_a_condition_is_named():
    plain = catalog("レーダー", "Radar")
    full = catalog("光学", "Optical", fields={"sensor": "S", "angle": "A", "azimuth": "AZ", "registered": "REG", "keywords": "NOTE"})
    search = replace(EMPTY_SEARCH, sensor="WV3", max_angle=20, azimuth_from=10, registered_from="2026-11-01")
    assert unmet(plain, search) == ["登録日時", "センサー", "角度", "方位角"]
    assert unmet(full, search) == []
    # The image id is always a free word field (fields.id).
    no_id = catalog_of({"url": URL.format("X"), "fields": {"source": "PATH"}}, [], 0)
    assert unmet(no_id, replace(EMPTY_SEARCH, keyword="港")) == ["フリーワード"]
    assert unmet(plain, replace(EMPTY_SEARCH, keyword="港", acquired_from="2026-11-01")) == []


def test_an_image_id_is_looked_for_in_the_version_with_files_first():
    ledger = catalog("台帳", "Ledger", group="衛星画像", imageFiles=False)
    files = catalog("画像あり", "Files", group="衛星画像")
    radar = catalog("レーダー", "Radar")
    entries = catalog_entries([ledger, files, radar])
    assert lookup_order([ledger, files, radar]) == [files, radar, ledger]
    # The entry chosen first.
    radar_entry = next(e for e in entries if e.label == "レーダー")
    assert lookup_order([ledger, files, radar], radar_entry) == [radar, files, ledger]
