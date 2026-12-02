"""全長の列 LENGTH_M (tsudo 2026-12-02) of the shared classification's tables: written with SPECS, winning when read; and
tools/arcgis/spec_lengths.py, which fills it in rows from before."""
import json
import os
import sys

import pytest

from mikage.core.esri import EsriClient
from mikage.core.obs.stores import EsriTaxonomyStore
from mikage.core.obs.taxonomy import Member, Taxon, find, taxonomy_table_of
from mikage.tests.fake_esri import FakeEsri, FakeLayer

TOOLS = os.path.join(os.path.dirname(__file__), "..", "..", "tools", "arcgis")
CLASSES = "https://x/FeatureServer/3"
MEMBERS = "https://x/FeatureServer/4"
CLASS_FIELDS = ("PATH", "MEMBERS", "SPECS", "SORT_ORDER", "CLASS_ID")
MEMBER_FIELDS = ("MEMBER_ID", "CLASS_PATH", "MEMBER_NAME", "ALIASES", "SPECS", "PHOTOS", "NOTE", "SORT_ORDER")


def tables(fake, length=True):
    def layer(names):
        types = {n: "esriFieldTypeString" for n in names}
        if length:
            types["LENGTH_M"] = "esriFieldTypeDouble"
        return FakeLayer(types, "")
    classes = fake.add_layer(CLASSES, layer(CLASS_FIELDS))
    members = fake.add_layer(MEMBERS, layer(MEMBER_FIELDS))
    store = EsriTaxonomyStore(taxonomy_table_of({"url": CLASSES, "members": MEMBERS}, [], "t"), EsriClient(fake), "分類")
    return classes, members, store


def rows(layer, key):
    return {r["attributes"][key]: r["attributes"] for r in layer.rows}


TAXA = [Taxon(["船舶"]),
        Taxon(["船舶", "いずも型"], specs={"全長": "約 248 m", "全幅": "38"}, members=["いずも", "かが"],
              member_info={"かが": Member("かが", {"全長": "250"})}),
        Taxon(["船舶", "ひゅうが型"], specs={"全幅": "33"})]


def test_the_length_is_written_beside_the_specs_and_wins_when_read():
    fake = FakeEsri()
    classes, members, store = tables(fake)
    store.load()
    store.save(TAXA)
    c = rows(classes, "PATH")
    assert c["船舶 > いずも型"]["LENGTH_M"] == 248 and json.loads(c["船舶 > いずも型"]["SPECS"])["全長"] == "約 248 m"
    assert c["船舶 > ひゅうが型"]["LENGTH_M"] is None and c["船舶"]["LENGTH_M"] is None
    m = rows(members, "MEMBER_NAME")
    assert m["かが"]["LENGTH_M"] == 250 and m["いずも"]["LENGTH_M"] is None
    # Read again: the same (SPECS's 「約 248 m」 kept, it says the same number); saved as read: nothing sent.
    taxa = store.load()
    assert find(taxa, ["船舶", "いずも型"]).specs["全長"] == "約 248 m"
    asked = len(fake.asked)
    store.save(taxa)
    assert not any("applyEdits" in url for url, _ in fake.asked[asked:])
    # Changed in ArcGIS Pro or SQL: LENGTH_M wins (classes and individuals), and SPECS follows with the next save.
    classes.rows[[r["attributes"]["PATH"] for r in classes.rows].index("船舶 > ひゅうが型")]["attributes"]["LENGTH_M"] = 197.0
    members.rows[[r["attributes"]["MEMBER_NAME"] for r in members.rows].index("かが")]["attributes"]["LENGTH_M"] = 248.5
    taxa = store.load()
    assert find(taxa, ["船舶", "ひゅうが型"]).specs == {"全幅": "33", "全長": "197"}
    assert find(taxa, ["船舶", "いずも型"]).member("かが").specs["全長"] == "248.5"
    store.save(taxa)
    assert json.loads(rows(classes, "PATH")["船舶 > ひゅうが型"]["SPECS"])["全長"] == "197"
    assert json.loads(rows(members, "MEMBER_NAME")["かが"]["SPECS"])["全長"] == "248.5"
    # A 全長 cleared: the column too.
    taxa = [t if t.path != ["船舶", "ひゅうが型"] else Taxon(t.path, specs={"全幅": "33"}, id=t.id) for t in taxa]
    store.save(taxa)
    assert rows(classes, "PATH")["船舶 > ひゅうが型"]["LENGTH_M"] is None


def test_tables_without_the_column_keep_the_length_in_the_specs_only():
    fake = FakeEsri()
    classes, members, store = tables(fake, length=False)
    store.load()
    store.save(TAXA)
    assert "LENGTH_M" not in rows(classes, "PATH")["船舶 > いずも型"]
    assert find(store.load(), ["船舶", "いずも型"]).member("かが").specs["全長"] == "250"


@pytest.fixture
def tool():
    sys.path.insert(0, TOOLS)
    try:
        import spec_lengths as tool_module

        yield tool_module
    finally:
        sys.path.remove(TOOLS)


def test_the_tool_fills_the_empty_lengths_from_the_specs(tool):
    found = [{"OID@": 1, "PATH": "船舶", "SPECS": None, "LENGTH_M": None},
             {"OID@": 2, "PATH": "船舶 > いずも型", "SPECS": '{"全長":"約 248 m","全幅":"38"}', "LENGTH_M": None},
             {"OID@": 3, "PATH": "船舶 > ひゅうが型", "SPECS": '{"全長":"197"}', "LENGTH_M": 197.0},
             {"OID@": 4, "PATH": "船舶 > ましゅう型", "SPECS": '{"全長":"221"}', "LENGTH_M": 220.0},
             {"OID@": 5, "PATH": "船舶 > 不明型", "SPECS": '{"全長":"不明"}', "LENGTH_M": None},
             {"OID@": 6, "PATH": "#諸元項目", "SPECS": '["全長"]', "LENGTH_M": None},
             {"OID@": 7, "SPECS": '{"全長":"１２０"}', "LENGTH_M": None}]
    updates, unreadable, differ = tool.plan(found)
    assert updates == {2: 248.0, 7: 120.0} and unreadable == 1 and differ == 1
    # Run again after it wrote them: nothing more.
    for a in found:
        if a["OID@"] in updates:
            a["LENGTH_M"] = updates[a["OID@"]]
    assert tool.plan(found)[0] == {}
