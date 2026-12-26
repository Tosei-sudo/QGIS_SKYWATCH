"""上の分類名も表示する階層 (Taxon.parent_name_levels, tsudo 2026-12-26: 「改良型（個体名）」になる): kept with the class, everywhere it is kept."""
from mikage.core.esri import EsriClient
from mikage.core.gpkg import open_local
from mikage.core.obs.api import nest
from mikage.core.obs.stores import EsriTaxonomyStore, LocalTaxonomyStore
from mikage.core.obs.taxonomy import TaxonomyTableConfig, Taxon, find, taxa_from_json, taxonomy_of, update_taxon
from mikage.tests.fake_esri import FakeEsri, FakeLayer

TABLE = "https://x/FeatureServer/3"
TREE = [{"name": "船舶", "levels": ["大分類", "級", "派生型"], "parentNameLevels": ["派生型"],
         "children": [{"name": "あさひ級", "children": [{"name": "改良型"}]}]}]


def said(taxa):
    return find(taxa, ["船舶"]).parent_name_levels


def test_the_settings_and_the_json_of_a_classification_keep_them():
    problems = []
    taxa = taxonomy_of(TREE, problems)
    assert problems == [] and said(taxa) == ["派生型"] and nest(taxa) == TREE
    assert said(taxa_from_json([t.to_json() for t in taxa])) == ["派生型"]
    # Another setting changed leaves them; none checked takes them away.
    assert said(update_taxon(taxa, ["船舶"], name_label="艦名")) == ["派生型"]
    assert said(update_taxon(taxa, ["船舶"], parent_name_levels=[])) is None


def _table(fake, *more):
    layer = fake.add_layer(TABLE, FakeLayer({n: "esriFieldTypeString" for n in ("PATH", "LEVELS", *more, "SORT_ORDER")}, ""))
    layer.add({"PATH": "船舶", "LEVELS": "大分類,級,派生型", "SORT_ORDER": 0})
    return layer, EsriTaxonomyStore(TaxonomyTableConfig(TABLE), EsriClient(fake), "分類")


def test_the_esri_table_keeps_them_in_a_column_of_their_own():
    layer, store = _table(FakeEsri(), "PARENT_NAME_LEVELS")
    taxa = store.load()
    assert said(taxa) is None and store.lacks("parentNameLevels") is None
    store.save(update_taxon(taxa, ["船舶"], parent_name_levels=["派生型"]))
    row = layer.rows[0]["attributes"]
    assert row["PARENT_NAME_LEVELS"] == "派生型" and row["LEVELS"] == "大分類,級,派生型"
    assert said(store.load()) == ["派生型"]


def test_a_table_without_the_column_keeps_the_rest():
    fake = FakeEsri()
    _, store = _table(fake)
    taxa = store.load()
    assert said(taxa) is None and store.lacks("parentNameLevels") == "PARENT_NAME_LEVELS"
    store.save(update_taxon(taxa, ["船舶"], parent_name_levels=["派生型"], levels=["大分類", "級"]))
    assert find(store.load(), ["船舶"]).levels == ["大分類", "級"] and said(store.load()) is None


def test_the_file_on_this_computer_keeps_them(tmp_path):
    with open_local(str(tmp_path / "o.gpkg")) as db:
        store = LocalTaxonomyStore(db, "観測")
        store.save([Taxon(["船舶"], levels=["大分類", "級", "派生型"], parent_name_levels=["派生型"])])
        assert said(store.load()) == ["派生型"]
