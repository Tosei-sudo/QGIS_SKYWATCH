"""The one shape of what a row of an import comes to (core/import_row.py), over the five importers."""
import pytest

from mikage.core import area_import, import_row, reference_import
from mikage.core.obs import external_import, record_import, taxonomy_import
from mikage.core.reference_info import ReferenceInfo

#: Each importer's rows: the class, all its words, and a row of a word with a reason and a warning.
ROWS = {
    "taxonomy": (taxonomy_import.ClassResult, taxonomy_import.STATUS_LABELS,
                 lambda action: taxonomy_import.ClassResult(["船舶"], action, notes=["注意"]), ""),
    "record": (record_import.Planned, record_import.ACTION_LABELS, lambda action: record_import.Planned(1, action, "理由", ["注意"]), "理由"),
    "external": (external_import.Outcome, external_import.ACTIONS, lambda action: external_import.Outcome(0, "A-1", action, "理由", ["注意"]), "理由"),
    "reference": (reference_import.Planned, reference_import.ACTION_LABELS,
                  lambda action: reference_import.Planned(1, action, problems=["理由", "もう 1 つ"], warnings=["注意"]), "理由、もう 1 つ"),
    "area": (area_import.Line, (area_import.NEW, area_import.UPDATE, area_import.SAME, area_import.ERROR),
             lambda action: area_import.Line("r1", [1], action, problems=["理由"], notes=["注意"]), "理由"),
}


@pytest.mark.parametrize("name", ROWS)
def test_every_word_of_an_importer_comes_to_one_of_the_shared_ones(name):
    row_class, words, row_of, reason = ROWS[name]
    assert set(row_class.COMES_TO) == set(words)
    shared = {import_row.NEW, import_row.UPDATE, import_row.REMOVE, import_row.SAME, import_row.LEFT, import_row.ERROR}
    assert set(row_class.COMES_TO.values()) <= shared
    for word in words:
        row = row_of(word)
        assert row.action == word and row.reason == reason and list(row.warnings) == ["注意"]
        assert row.written == (row.comes_to in ("new", "update", "remove"))
    assert import_row.counted([row_of(w) for w in words], words) == {w: 1 for w in words}


def test_a_duplicate_info_says_which_it_is():
    was = ReferenceInfo(id="REF-1", title="訓練")
    row = reference_import.Planned(1, reference_import.DUPLICATE, was=was)
    assert row.comes_to == import_row.LEFT and row.reason == "同じ題名・日時・出典の参考情報がある（REF-1）" == row.text


def test_the_counts_in_a_line():
    counts = {"new": 3, "same": 0, "error": 1}
    labels = {"new": "新規", "same": "変更なし", "error": "エラー"}
    assert import_row.joined(counts, labels) == "新規 3・エラー 1"
    assert import_row.joined(counts, labels, "、", " 件") == "新規 3 件、エラー 1 件"
    assert import_row.joined({"new": 0}, labels) == ""


def test_what_is_wrong_with_a_row_in_a_line():
    said = import_row.Said()
    assert said.reason == ""
    said.problems += ["題名が空", "日時なし"]
    assert said.reason == "題名が空、日時なし"
