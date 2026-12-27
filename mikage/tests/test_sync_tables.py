"""
scripts/sync_tables.py: what is made from the table definitions (tools/arcgis/mikage_schema.py) is as they have it, and
a table or a column added there comes into the document and the practice's columns by the script alone.
"""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "scripts"))

import sync_tables  # noqa: E402

from mikage.core.training import sample  # noqa: E402
from mikage.core.training.table_columns import COLUMNS  # noqa: E402

schema = sync_tables.schema


def _document() -> str:
    with open(os.path.join(sync_tables.ROOT, sync_tables.DOCUMENT), encoding="utf-8") as f:
        return f.read()


def test_every_file_is_as_the_definitions_have_it():
    assert not list(sync_tables.behind()), "表の定義と違う: python3 scripts/sync_tables.py で書き直す"
    assert sync_tables.TO_WRITE not in _document(), "docs/admin/esri-tables.md に、中身をまだ書いていない所がある"


@pytest.fixture
def changed(monkeypatch):
    """The definitions with a column more in 衛星名の対応表, one fewer in 画像カタログ, and a table after it."""
    new = schema.Table("TBL_IMAGE_TAG", "画像の札", "POINT", writable=True, setting="imageTags", fields=(
        schema.F("TAG_ID", "札ID", "TEXT", 64, "id"), schema.F("TAGGED_AT", "付けた日時", "DATE", None, "at")), indexes=("TAG_ID",))
    tables = []
    for t in schema.TABLES:
        if t.name == "TBL_SATELLITE_ALIAS":
            t = t._replace(fields=(*t.fields[:1], schema.F("ALIAS_RANK", "順", "LONG", None, "rank"), *t.fields[1:]))
        if t.name == "TBL_IMAGE_CATALOG":
            t = t._replace(fields=tuple(f for f in t.fields if f.name != "OFF_NADIR"))
        tables.append(t)
        if t.name == "TBL_IMAGE_CATALOG":
            tables.append(new)
    monkeypatch.setattr(schema, "TABLES", tuple(tables))
    monkeypatch.setattr(schema, "BY_NAME", {t.name: t for t in tables})


def test_an_added_column_and_table_come_into_the_document(changed):
    before, after = _document(), sync_tables.document(_document())
    told = sync_tables.TO_WRITE
    was, now = before.splitlines(), after.splitlines()
    assert [line for line in was if line not in now] == [line for line in was if line.startswith("| `OFF_NADIR` | オフナディア角 |")][:1]
    assert [line for line in now if line not in was] == [
        f"| [`TBL_IMAGE_TAG`](#tbl_image_tag画像の札) | ポイント | 書き込み | {told} | `imageTags` |",
        f"| `TBL_IMAGE_TAG` | `TAG_ID` | {told} |",
        "### `TBL_IMAGE_TAG`（画像の札）", told,
        f"| `TAG_ID` | 札ID | `String(64)` | {told} | `id` |", f"| `TAGGED_AT` | 付けた日時 | `Date` | {told} | `at` |",
        f"| `ALIAS_RANK` | 順 | `Integer` | {told} | `rank` |"]
    headings = re.findall(r"^### `(TBL_\w+)`", after, re.MULTILINE)
    assert headings == [t.name for t in schema.TABLES]
    assert sync_tables.document(after) == after


def test_an_added_column_and_table_come_into_the_practice(changed):
    made: dict = {}
    exec(compile(sync_tables.columns(), "table_columns.py", "exec"), made)
    columns = made["COLUMNS"]
    assert list(columns["TBL_SATELLITE_ALIAS"])[:2] == ["SAT_NAME", "ALIAS_RANK"]
    assert columns["TBL_IMAGE_TAG"] == {"TAG_ID": {"type": "string", "length": 64}, "TAGGED_AT": "date"}
    assert "OFF_NADIR" not in columns["TBL_IMAGE_CATALOG"]


#: The practice's layers that are no table of MIKAGE's (the catalog, the AI's results, where the detections are sent, the place search).
OTHERS = {("Catalog", 0), ("AI", 0), ("Detections", 0), ("Places", 0)}
#: What the sample has besides a table's columns.
ADDED = {("Satellites", 0): {"STATUS"}, ("Observations", 0): {"PROJECT"}, ("Alerts", 2): {"KIND"}}


def test_the_practice_takes_what_the_production_takes(tmp_path):
    for service in sample.services(str(tmp_path), "http://localhost", with_features=False)["services"]:
        for layer in service["layers"]:
            place = (service["name"], layer["id"])
            if place in OTHERS:
                continue
            given = {name: spec for name, spec in layer["fields"].items() if name not in sample.EDIT_FIELDS and name not in ADDED.get(place, ())}
            assert any(given == {name: spec for name, spec in table.items() if name in given} for table in COLUMNS.values()), (place, layer["name"])


def test_a_table_given_up_is_told(monkeypatch):
    monkeypatch.setattr(schema, "BY_NAME", {k: t for k, t in schema.BY_NAME.items() if k != "TBL_NOTICE"})
    with pytest.raises(SystemExit, match="TBL_NOTICE"):
        sync_tables.document(_document())
