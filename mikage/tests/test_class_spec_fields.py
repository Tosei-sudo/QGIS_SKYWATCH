"""
諸元の項目を分類・個体ごとに (tsudo 2026-12-02: 「大分類ごと（もっと言えば
対象物ごとにも）別々の諸元項目持たせられないかな」): fields set for the whole
classification, a class (for it and below) or an individual; inherited
downward, set again (override) or taken off (off) below.
"""
import json

from mikage.core.esri import EsriClient
from mikage.core.gpkg import open_local
from mikage.core.obs.model import default_taxonomy
from mikage.core.obs.stores import EsriTaxonomyStore, LocalTaxonomyStore
from mikage.core.obs.taxonomy import (
    DEFAULT_SPEC_FIELDS, Member, SpecField, Taxon, fields_at, find, inherited_fields, known_fields, nest, taxonomy_of,
    taxonomy_table_of, update_member, update_taxon,
)
from mikage.tests.fake_esri import FakeEsri, FakeLayer

WHOLE = [SpecField("英名"), SpecField("全長", "number", "m"), SpecField("番号", use="member")]
SHIP = ["船舶"]
CARRIER = ["船舶", "空母"]
SUB = ["船舶", "潜水艦"]


def taxa() -> list[Taxon]:
    return [
        Taxon(SHIP, fields=[SpecField("排水量", "number", "t"), SpecField("母港", use="member")]),
        Taxon(CARRIER, members=["かが"], fields=[SpecField("搭載機数", "number", "機"), SpecField("全長", "number", "ft")],
              member_info={"かが": Member("かが", fields=[SpecField("改修年"), SpecField("排水量", off=True)])}),
        Taxon(SUB, fields=[SpecField("排水量", off=True), SpecField("水中排水量", "number", "t")]),
        Taxon(["航空機"]),
    ]


def names(xs) -> list[str]:
    return [x.field.name for x in xs]


class TestFieldsAt:
    def test_the_whole_then_the_classes_down_the_path_then_the_individual(self):
        assert names(fields_at(WHOLE, taxa(), ["航空機"])) == ["英名", "全長"]
        assert names(fields_at(WHOLE, taxa(), SHIP)) == ["英名", "全長", "排水量"]
        assert names(fields_at(WHOLE, taxa(), CARRIER)) == ["英名", "全長", "排水量", "搭載機数"]
        # The individual: the fields individuals use (番号・母港), its own (改修年); 排水量 taken off for it alone.
        assert names(fields_at(WHOLE, taxa(), CARRIER, "かが")) == ["英名", "全長", "番号", "母港", "搭載機数", "改修年"]
        # Where each is set.
        at = {x.field.name: (x.at, x.member) for x in fields_at(WHOLE, taxa(), CARRIER, "かが")}
        assert at["英名"] == ([], False) and at["母港"] == (SHIP, False) and at["改修年"] == ([*CARRIER, "かが"], True)

    def test_set_again_below_says_how_it_is_from_there_and_keeps_its_place(self):
        [length] = [x for x in fields_at(WHOLE, taxa(), CARRIER) if x.field.name == "全長"]
        assert length.field.unit == "ft" and length.at == CARRIER
        assert names(fields_at(WHOLE, taxa(), CARRIER))[1] == "全長"
        # Not above it.
        [length] = [x for x in fields_at(WHOLE, taxa(), SHIP) if x.field.name == "全長"]
        assert length.field.unit == "m" and length.at == []

    def test_taken_off_below_it_is_gone_there_and_further_down(self):
        assert names(fields_at(WHOLE, taxa(), SUB)) == ["英名", "全長", "水中排水量"]
        assert names(fields_at(WHOLE, taxa(), [*SUB, "そうりゅう型"])) == ["英名", "全長", "水中排水量"]

    def test_what_comes_from_above_for_the_small_window(self):
        # A class: every field of the class above (both uses: its 使わない is for its individuals too).
        assert names(inherited_fields(WHOLE, taxa(), CARRIER)) == ["英名", "全長", "番号", "排水量", "母港"]
        assert names(inherited_fields(WHOLE, taxa(), SHIP)) == ["英名", "全長", "番号"]
        # An individual: what its class gives individuals.
        assert names(inherited_fields(WHOLE, taxa(), CARRIER, "かが")) == ["英名", "全長", "番号", "排水量", "母港", "搭載機数"]

    def test_every_field_set_anywhere_once_as_first_set(self):
        known = known_fields(WHOLE, taxa())
        assert [f.name for f in known] == ["英名", "全長", "番号", "排水量", "母港", "搭載機数", "水中排水量", "改修年"]
        assert next(f for f in known if f.name == "全長").unit == "m"

    def test_the_default_classification_gives_ships_their_displacement(self):
        assert "排水量" not in [f.name for f in DEFAULT_SPEC_FIELDS]
        assert names(fields_at(DEFAULT_SPEC_FIELDS, default_taxonomy(), SHIP))[-1] == "排水量"
        assert "排水量" not in names(fields_at(DEFAULT_SPEC_FIELDS, default_taxonomy(), ["航空機"]))


class TestKept:
    def test_the_settings_file_writes_and_reads_a_classs_and_an_individuals_fields(self):
        problems: list[str] = []
        back = taxonomy_of(nest(taxa()), problems)
        assert problems == []
        assert find(back, SUB).fields == [SpecField("排水量", off=True), SpecField("水中排水量", "number", "t")]
        assert find(back, CARRIER).member("かが").fields == [SpecField("改修年"), SpecField("排水量", off=True)]
        assert nest([Taxon(SHIP, fields=[SpecField("排水量", "number", "t")])]) == [
            {"name": "船舶", "fields": [{"name": "排水量", "type": "number", "unit": "t"}]}]

    def test_moves_and_copies_take_a_classs_fields_and_an_update_sets_them(self):
        items = update_taxon(taxa(), ["航空機"], fields=[SpecField("最大離陸重量", "number", "t")])
        assert find(items, ["航空機"]).fields == [SpecField("最大離陸重量", "number", "t")]
        items = update_taxon(items, ["航空機"], fields=[])
        assert find(items, ["航空機"]).fields is None
        items = update_member(taxa(), CARRIER, "かが", fields=[SpecField("艦載機")])
        assert find(items, CARRIER).member("かが").fields == [SpecField("艦載機")]
        # A field alone makes an individual say something (kept).
        assert Member("x", fields=[SpecField("y")]).says()

    def test_the_local_geopackage_keeps_them_in_spec_fields_and_member_info(self, tmp_path):
        with open_local(str(tmp_path / "o.gpkg")) as db:
            store = LocalTaxonomyStore(db, "観測")
            store.save(taxa())
            back = store.load()
            assert find(back, SUB).fields == find(taxa(), SUB).fields
            assert find(back, CARRIER).fields == find(taxa(), CARRIER).fields
            assert find(back, CARRIER).member("かが").fields == [SpecField("改修年"), SpecField("排水量", off=True)]

    def test_an_esri_table_keeps_them_in_spec_fields_and_does_without(self):
        classes_url, members_url = "https://x/FeatureServer/3", "https://x/FeatureServer/4"
        fake = FakeEsri()
        classes = fake.add_layer(classes_url, FakeLayer({n: "esriFieldTypeString" for n in ("PATH", "SPECS", "SPEC_FIELDS", "SORT_ORDER")}, ""))
        table = fake.add_layer(members_url, FakeLayer({n: "esriFieldTypeString" for n in (
            "MEMBER_ID", "CLASS_PATH", "MEMBER_NAME", "ALIASES", "SPECS", "PHOTOS", "NOTE", "SPEC_FIELDS", "SORT_ORDER")}, ""))
        config = taxonomy_table_of({"url": classes_url, "members": members_url}, [], "t")
        store = EsriTaxonomyStore(config, EsriClient(fake), "分類")
        store.load()
        store.save(taxa())
        row = next(r["attributes"] for r in classes.rows if r["attributes"]["PATH"] == "船舶 > 潜水艦")
        assert json.loads(row["SPEC_FIELDS"]) == [{"name": "排水量", "off": True}, {"name": "水中排水量", "type": "number", "unit": "t"}]
        member = next(r["attributes"] for r in table.rows if r["attributes"]["MEMBER_NAME"] == "かが")
        assert json.loads(member["SPEC_FIELDS"]) == [{"name": "改修年", "type": "text"}, {"name": "排水量", "off": True}]
        back = EsriTaxonomyStore(config, EsriClient(fake), "分類").load()
        assert find(back, SUB).fields == find(taxa(), SUB).fields
        assert find(back, CARRIER).member("かが").fields == [SpecField("改修年"), SpecField("排水量", off=True)]
        assert store.lacks("fields") is None and store.lacks_member("fields") is None
        # Without the column: the rest is kept, the store says so.
        fake = FakeEsri()
        fake.add_layer(classes_url, FakeLayer({n: "esriFieldTypeString" for n in ("PATH", "SPECS", "SORT_ORDER")}, ""))
        store = EsriTaxonomyStore(taxonomy_table_of({"url": classes_url}, [], "t"), EsriClient(fake), "分類")
        store.load()
        store.save(taxa())
        assert store.lacks("fields") == "SPEC_FIELDS"
        assert find(store.load(), SUB).fields is None
