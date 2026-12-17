"""
判読済み (core/image_done.py, tsudo 2026-12-18 「既読というより、履歴みたいに完了ボタン」):
the person's own rows of TBL_IMAGE_DONE, marked once an image, taken back, and
read back as the history, newest first.
"""
from __future__ import annotations

import pytest

from mikage.core.esri import EsriClient, EsriError
from mikage.core.image_done import DEFAULT_DONE_FIELDS, Done, done_of, done_source_of, history, mark, unmark
from mikage.tests.fake_esri import FakeEsri, FakeLayer

URL = "https://gis.example/arcgis/rest/services/Work/FeatureServer/3"
TYPES = {"IMAGE_ID": "esriFieldTypeString", "CATALOG_NAME": "esriFieldTypeString", "SENSOR": "esriFieldTypeString",
         "IMAGE_TIME": "esriFieldTypeDate", "DONE_USER": "esriFieldTypeString", "DONE_AT": "esriFieldTypeDate"}
DAY = 86_400_000


def table(types=TYPES):
    fake = FakeEsri()
    layer = fake.add_layer(URL, FakeLayer(types, None))
    layer.ordered = True
    problems: list[str] = []
    source = done_source_of(URL, problems)
    assert problems == [] and source.fields == DEFAULT_DONE_FIELDS
    return EsriClient(fake), source, layer


def test_an_image_is_marked_once_for_the_person_and_taken_back():
    client, source, layer = table()
    at = mark(client, source, "tsudo", [Done("IMG-1", catalog="衛星", sensor="SAR", image_time=5 * DAY), Done("IMG-2"), Done(" ")], 10 * DAY)
    assert at == {"IMG-1": 10 * DAY, "IMG-2": 10 * DAY} and len(layer.rows) == 2
    first = layer.rows[0]["attributes"]
    assert (first["IMAGE_ID"], first["CATALOG_NAME"], first["SENSOR"], first["IMAGE_TIME"], first["DONE_USER"], first["DONE_AT"]) == \
        ("IMG-1", "衛星", "SAR", 5 * DAY, "tsudo", 10 * DAY)
    # Marked again: nothing added, the first time kept.
    assert mark(client, source, "TSUDO", [Done("IMG-1")], 11 * DAY) == {"IMG-1": 10 * DAY} and len(layer.rows) == 2
    # Another person's marks are theirs (the same image too); each sees their own only.
    mark(client, source, "sato", [Done("IMG-1")], 12 * DAY)
    assert done_of(client, source, "Tsudo", ["IMG-1", "IMG-2", "IMG-3"]) == {"IMG-1": 10 * DAY, "IMG-2": 10 * DAY}
    assert done_of(client, source, "sato", ["IMG-1", "IMG-2"]) == {"IMG-1": 12 * DAY}
    # Taken back: the person's rows of it go, nobody else's.
    assert unmark(client, source, "tsudo", ["IMG-1"]) == 1
    assert done_of(client, source, "tsudo", ["IMG-1", "IMG-2"]) == {"IMG-2": 10 * DAY}
    assert done_of(client, source, "sato", ["IMG-1"]) == {"IMG-1": 12 * DAY}
    assert unmark(client, source, "tsudo", ["IMG-9"]) == 0


def test_the_history_is_the_persons_own_newest_first_and_cut():
    client, source, _layer = table()
    for n in range(5):
        mark(client, source, "tsudo", [Done(f"IMG-{n}", sensor="SAR")], (10 + n) * DAY)
    mark(client, source, "sato", [Done("OTHER")], 20 * DAY)
    items, cut = history(client, source, "tsudo", since=11 * DAY)
    assert [d.image_id for d in items] == ["IMG-4", "IMG-3", "IMG-2", "IMG-1"] and cut is False
    assert items[0].value() == {"imageId": "IMG-4", "at": 14 * DAY, "catalog": "", "sensor": "SAR", "imageTime": None}
    items, cut = history(client, source, "tsudo", limit=2)
    assert [d.image_id for d in items] == ["IMG-4", "IMG-3"] and cut is True


def test_a_table_without_what_it_needs_or_a_person_without_a_name_is_told():
    client, source, _layer = table({"IMAGE_ID": "esriFieldTypeString", "DONE_AT": "esriFieldTypeDate"})
    with pytest.raises(EsriError, match="判読済みの表に必要な項目なし（管理者に連絡: DONE_USER）"):
        done_of(client, source, "tsudo", ["IMG-1"])
    client, source, _layer = table()
    with pytest.raises(EsriError):
        done_of(client, source, " ", ["IMG-1"])
    # Nothing asked for nothing.
    assert done_of(client, source, "tsudo", []) == {} and mark(client, source, "tsudo", [], 1) == {}


def test_the_settings_take_a_url_or_the_fields():
    problems: list[str] = []
    source = done_source_of({"url": URL, "fields": {"user": "WHO"}}, problems)
    assert problems == [] and source.fields["user"] == "WHO" and source.fields["imageId"] == "IMAGE_ID"
    assert done_source_of(None, problems) is None
