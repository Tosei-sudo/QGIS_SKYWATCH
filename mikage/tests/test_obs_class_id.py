"""
分類 ID と個体 ID (tsudo 2026-12-01 「個体テーブルはIDがあるのに分類がないのはなぜ？」「やりましょうか」,
design approved as recommended). A class has an id (CLASS_ID) kept across a
rename or a move; a record keeps its kind's class id and the id of the known
individual its 対象物の名前 names (確認範囲, which kept a class id too, went
2026-12-05). A rename rewrites the records' kinds; a record kept with an old
path is read by its id; 「記録の種別をそろえる」 and tools/arcgis/class_ids.py
fill the rows kept before, with the same ids.
"""
import os
import sys
import uuid
from datetime import datetime, timezone

import pytest

from mikage.core import edit_stamp
from mikage.core.esri import EsriClient, EsriError
from mikage.core.gpkg import open_local
from mikage.core.obs import taxonomy_import as ti
from mikage.core.obs.api import record_out
from mikage.core.obs.book import FormValues, ObservationBook, ObservedImage, Prefs
from mikage.core.obs.class_ids import ClassIndex, ClassMark, MemberIds, plan_sync
from mikage.core.obs.export import RECORD_SOURCES
from mikage.core.obs.model import Observation, observation_store_of
from mikage.core.obs.scope import RecordQuery, kind_condition
from mikage.core.obs.stores import (
    EsriObservationStore, EsriTaxonomyStore, LocalAreaStore, LocalObservationStore, LocalTaxonomyStore,
)
from mikage.core.obs.taxonomy import (
    CLASS_ID_NAMESPACE, DEFAULT_SPEC_FIELDS, Member, Taxon, class_ids, default_class_id, default_member_id, find, kind_of, move_taxon, normalize,
    rename_member, taxa_from_json, taxonomy_table_of, with_ids,
)
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.obs_classes import vocabulary_with

TOOLS = os.path.join(os.path.dirname(__file__), "..", "..", "tools", "arcgis")
SHIP = ["船舶", "支援船"]
IZUMO = ["船舶", "護衛艦"]


def day(d: int) -> int:
    return int(datetime(2026, 10, d, 1, tzinfo=timezone.utc).timestamp() * 1000)


def obs(**o) -> Observation:
    base = dict(id="o1", image_id="d1", image_name="d1.tif", image_time=day(1), object_id="A", object_name="", kind="船舶 > 支援船",
                activity="", present=True, note="", lon=139.7, lat=35.6, created_at=day(20), updated_at=day(20), deleted_at=None)
    base.update(o)
    return Observation(**base)


def classes():
    return normalize([Taxon(["船舶"]), Taxon(SHIP), Taxon([*SHIP, "補給艦"]),
                      Taxon(IZUMO, members=["いずも", "かが"],
                            member_info={"いずも": Member("いずも", {"別名": "DDH-183"}, id="m-izumo"), "かが": Member("かが", id="m-kaga")}),
                      Taxon(["航空機"])])


# ---- ids of classes ------------------------------------------------------------------------------


class TestClassIds:
    def test_a_class_kept_before_ids_has_its_paths_id_the_same_for_everyone(self):
        assert default_class_id(SHIP) == str(uuid.uuid5(CLASS_ID_NAMESPACE, "船舶 > 支援船"))
        taxa = with_ids(classes())
        assert find(taxa, SHIP).id == default_class_id(SHIP) and len({t.id for t in taxa}) == len(taxa)
        # A class made here gets a new id; one it has is kept, and a copied one (its second holder) another.
        fresh = with_ids([Taxon(["新しい"])], fresh=True)[0]
        assert fresh.id != default_class_id(["新しい"]) and uuid.UUID(fresh.id).version == 4
        a, b = with_ids([Taxon(["a"], id="X"), Taxon(["b"], id="X")])
        assert (a.id, b.id) == ("X", default_class_id(["b"]))
        # The id is not compared: two classes saying the same are equal.
        assert Taxon(["a"], id="1") == Taxon(["a"], id="2")

    def test_the_settings_json_the_tree_and_the_table_carry_the_id(self):
        taxa = with_ids(classes())
        back = taxa_from_json([t.to_json() for t in taxa])
        assert class_ids(back) == class_ids(taxa)
        columns, rows = ti.taxonomy_table(taxa, DEFAULT_SPEC_FIELDS)
        assert columns[-1] == "分類ID"
        assert {r[-1] for r in rows if r[-1]} >= {t.id for t in taxa}
        assert taxonomy_table_of is not None

    def test_a_record_is_read_by_its_kind_and_by_its_id_only_when_its_kind_is_no_class(self):
        taxa = with_ids(classes())
        index = ClassIndex(taxa)
        ship = index.class_id("船舶>支援船")
        assert ship == find(taxa, SHIP).id and index.class_id("") == "" and index.class_id("ない") == ""
        # Its kind a class now: that (whatever its id says: a newer plugin rewrote it, an older one left the id).
        assert index.kind("航空機", ship) == "航空機"
        # An old path with an id: its class now. An empty kind never (an older plugin cleared it), an unknown id nor.
        assert index.kind("船舶 > 補助艦", ship) == "船舶 > 支援船"
        assert index.kind("", ship) == "" and index.kind("船舶 > 補助艦", "x") == "船舶 > 補助艦"
        assert set(index.below("船舶 > 支援船")) == {ship, find(taxa, [*SHIP, "補給艦"]).id}

    def test_an_individuals_id_by_its_name_or_other_name_when_only_one_matches(self):
        taxa = with_ids(classes())
        members = MemberIds(taxa, DEFAULT_SPEC_FIELDS)
        assert members.find("ＤＤＨ－１８３", "船舶 > 護衛艦") == "m-izumo"
        assert members.find("いずも", "船舶") == "m-izumo" and members.find("いずも", "") == "m-izumo"
        # Not of a class unrelated to the record's.
        assert members.find("いずも", "航空機") == ""
        # Its id kept when its name finds none (renamed since) unless the name changed.
        assert members.find("出雲", "船舶 > 護衛艦", "m-izumo") == "m-izumo"
        assert members.find("出雲", "船舶 > 護衛艦", "m-izumo", keep=False) == ""
        # Two individuals of that name: none.
        twice = with_ids([*classes(), Taxon(["船舶", "補助艦"], member_info={"いずも": Member("いずも", id="m-other")}, members=["いずも"])])
        assert MemberIds(twice, DEFAULT_SPEC_FIELDS).find("いずも", "船舶") == ""
        # Only the ids a table of individuals has (one in MEMBERS alone has an id made at each read).
        assert MemberIds(taxa, DEFAULT_SPEC_FIELDS, kept={"m-kaga"}).find("いずも", "船舶") == ""
        # On this computer one kept without an id has the one its class and name make, kept when it is renamed.
        bare = with_ids([Taxon(IZUMO, members=["ひゅうが"])])
        made = default_member_id(IZUMO, "ひゅうが")
        assert MemberIds(bare, DEFAULT_SPEC_FIELDS).find("ひゅうが", "船舶") == made
        assert find(rename_member(bare, IZUMO, "ひゅうが", "日向"), IZUMO).member("日向").id == made

    def test_the_sync_plan_fills_ids_writes_old_paths_as_now_and_leaves_kinds_no_class_has(self):
        taxa = with_ids(classes())
        ship = find(taxa, SHIP).id
        plan = plan_sync(
            [ClassMark("r1", "船舶 > 支援船"), ClassMark("r2", "船舶 > 補助艦", ship), ClassMark("r3", "自由な種別"),
             ClassMark("r4", "船舶 > 護衛艦", object_name="かが"), ClassMark("r5", "", "x"), ClassMark("r6", "航空機", find(taxa, ["航空機"]).id)],
            taxa, DEFAULT_SPEC_FIELDS)
        assert plan.records == {"r1": {"class_id": ship}, "r2": {"kind": "船舶 > 支援船"},
                                "r4": {"class_id": find(taxa, IZUMO).id, "member_id": "m-kaga"}, "r5": {"class_id": ""}}
        assert (plan.filled, plan.renamed, plan.members, dict(plan.unknown), plan.looked) == (2, 1, 1, {"自由な種別": 1}, 6)
        assert "分類体系にない種別の記録 1 件はそのまま" in plan.summary()

    def test_the_query_asks_by_kind_or_by_id(self):
        fields = {"kind": "KIND", "classId": "CLASS_ID"}
        where = kind_condition(fields, ["船舶"], ["i1", "i2"])
        assert where == "(KIND = '船舶' OR KIND LIKE '船舶 > %' ESCAPE '\\' OR CLASS_ID IN ('i1','i2'))"
        assert kind_condition(fields, ["船舶"], ["i"] * 0) == "(KIND = '船舶' OR KIND LIKE '船舶 > %' ESCAPE '\\')"
        assert RecordQuery(kinds=("船舶",), class_ids=("i1",)).matches(obs(kind="昔の名前", class_id="i1"))

    def test_the_outputs_have_them(self):
        assert {"classId", "memberId"} <= set(RECORD_SOURCES)
        out = record_out(obs(class_id="c", member_id="m"))
        assert (out["classId"], out["memberId"]) == ("c", "m")


# ---- a book on this computer --------------------------------------------------------------------------


@pytest.fixture
def book(tmp_path):
    db = open_local(str(tmp_path / "o.gpkg"))
    said: list[str] = []
    b = ObservationBook(LocalObservationStore(db), LocalAreaStore(db, "ローカル"), LocalTaxonomyStore(db, "ローカル"),
                        vocabulary_with("船舶 > 支援船 > 補給艦", "船舶 > 護衛艦", "航空機 > 輸送機"),
                        observer=lambda: "田中", prefs=Prefs(), say=said.append)
    b.said = said
    b.reload()
    assert b.set_taxonomy(classes())
    b.set_open_images([ObservedImage("d1", "d1.tif", day(1), [139.6, 35.5, 139.8, 35.7], "L1")], "L1")
    yield b
    db.close()


def id_of(book, path):
    return find(book.kept_taxonomy(), list(path)).id


class TestTheBook:
    def test_a_record_is_saved_with_its_ids(self, book):
        assert book.class_ids_kept
        r = book.submit(139.7, 35.6, FormValues(object="ＤＤＨ－１８３", kind="船舶 > 護衛艦"))
        assert (r.class_id, r.member_id) == (id_of(book, IZUMO), "m-izumo")
        # One of no class of the classification is not made (分類の必須化, 2026-12-24).
        assert book.submit(139.71, 35.6, FormValues(object="謎の船", kind="自由な種別")) is None
        assert book.said[-1] == "「自由な種別」は分類体系にない。分類を選択"
        book.reload()
        assert {o.id: (o.class_id, o.member_id) for o in book.records}[r.id] == (id_of(book, IZUMO), "m-izumo")
        # The name changed to one of no individual: its individual's id goes.
        again = book.submit(r.lon, r.lat, FormValues(object="別の船", kind="船舶 > 護衛艦"), editing=book.record(r.id))
        assert again.member_id == ""

    def test_a_rename_rewrites_the_records_and_keeps_the_id(self, book):
        ship = id_of(book, SHIP)
        r = book.submit(139.7, 35.6, FormValues(kind="船舶 > 支援船 > 補給艦"))
        assert book.update_class(SHIP, name="補助艦") == ["船舶", "補助艦"]
        assert id_of(book, ["船舶", "補助艦"]) == ship
        assert book.record(r.id).kind == "船舶 > 補助艦 > 補給艦"
        book.reload()
        assert book.record(r.id).kind == "船舶 > 補助艦 > 補給艦"

    def test_a_record_kept_with_an_old_path_is_read_and_written_as_its_class_now(self, book):
        ship = id_of(book, SHIP)
        # As an older plugin, or one that did not rewrite it, left it.
        book.store.save([obs(id="old", kind="船舶 > 補助艦", class_id=ship, updated_at=day(21))])
        book.reload()
        assert book.record("old").kind == "船舶 > 支援船"
        # On this computer the file is put right when read (not its 修正日時).
        [row] = [o for o in book.store.load() if o.id == "old"]
        assert (row.kind, row.updated_at) == ("船舶 > 支援船", day(21))

    def test_the_sync_fills_the_records_kept_before_without_their_times(self, book):
        book.store.save([obs(id="r1", kind="船舶 > 支援船"), obs(id="r2", kind="船舶 > 護衛艦", object_name="かが", object_id="B")])
        assert {(m.id, m.class_id) for m in book.store.class_marks()} == {("r1", ""), ("r2", "")}
        plan = book.plan_class_sync()
        assert (plan.filled, plan.members) == (2, 1) and book.sync_classes(plan) is plan
        assert book.said[-1].startswith("記録の種別をそろえた: 分類 ID を入れる 2 件")
        book.reload()
        plan = book.plan_class_sync()
        assert not plan.changed
        [r1, r2] = sorted(book.store.load(), key=lambda o: o.id)
        assert (r1.class_id, r2.member_id, r1.updated_at) == (id_of(book, SHIP), "m-kaga", day(20))
        assert book.sync_classes(plan) is not None and "そろえる記録なし" in book.said[-1]

    def test_an_import_by_id_renames_the_class_and_its_records_follow(self, book):
        r = book.submit(139.7, 35.6, FormValues(kind="船舶 > 支援船 > 補給艦"))
        columns = ["大分類", "種別", "級", "分類ID"]
        rows = [ti.TableRow(2, dict(zip(columns, ["船舶", "補助艦", "", id_of(book, SHIP)])))]
        uses = ti.guess_uses(columns, book.kept_taxonomy(), DEFAULT_SPEC_FIELDS)
        assert uses[-1].kind == ti.CLASS_ID
        request = ti.ImportRequest(columns, rows, uses, ti.ADD, source="分類.csv")
        tried = book.plan_taxonomy_import(request)
        assert tried.kind_moves["船舶 > 支援船"] == "船舶 > 補助艦" and tried.records_moved == 1
        assert "名前・場所の変更 1" in tried.summary() and "種別が変わる記録 1 件" in tried.summary()
        assert book.import_taxonomy(request, tried.signature(), lambda text: "/tmp/控え.json") is not None
        assert book.record(r.id).kind == "船舶 > 補助艦 > 補給艦"
        assert id_of(book, ["船舶", "補助艦"]) == id_of(book, ["船舶", "補助艦"]) and find(book.kept_taxonomy(), SHIP) is None
        assert "種別が変わった記録 1 件" in book.said[-1]


# ---- Esri ----------------------------------------------------------------------------------------


OBS_URL = "https://x/FeatureServer/0"
CLASSES = "https://x/FeatureServer/3"
MEMBERS = "https://x/FeatureServer/4"
MEMBER_FIELDS = ("MEMBER_ID", "CLASS_PATH", "MEMBER_NAME", "ALIASES", "SPECS", "PHOTOS", "NOTE", "SORT_ORDER")


def obs_layer(fake, ids=True):
    names = ["OBS_ID", "IMAGE_ID", "OBJECT_ID", "OBJECT_NAME", "KIND", "PRESENT", "CREATED_AT", "UPDATED_AT", "DELETED_AT",
             *(["CLASS_ID", "MEMBER_ID"] if ids else [])]
    types = {n: "esriFieldTypeDate" if n.endswith("_AT") else "esriFieldTypeSmallInteger" if n == "PRESENT" else "esriFieldTypeString"
             for n in names}
    return fake.add_layer(OBS_URL, FakeLayer(types))


def taxonomy_store(fake, ids=True, members=True):
    names = ("PATH", "MEMBERS", "SORT_ORDER", *(("CLASS_ID",) if ids else ()))
    layer = fake.add_layer(CLASSES, FakeLayer({n: "esriFieldTypeString" for n in names}, ""))
    table = fake.add_layer(MEMBERS, FakeLayer({n: "esriFieldTypeString" for n in MEMBER_FIELDS}, "")) if members else None
    config = taxonomy_table_of({"url": CLASSES, **({"members": MEMBERS} if members else {})}, [], "t")
    return layer, table, EsriTaxonomyStore(config, EsriClient(fake), "分類")


def attributes(layer):
    return [{k: v for k, v in r["attributes"].items() if k != "OBJECTID"} for r in layer.rows]


class TestARenamedClassKeepsItsRow:
    """
    2026-12-31: a class renamed or moved was deleted and added again, and every class below it: their 作成者 and 作成日時
    were whoever renamed it and that day, and what someone else had changed of them since went.
    """

    CARGO, SHIPS = ["船舶", "貨物"], ["船舶", "貨物船"]

    def made(self, ids=True):
        fake = FakeEsri()
        layer, _, store = taxonomy_store(fake, ids=ids, members=False)
        layer.types.update({"CREATED_USER": "esriFieldTypeString", "UPDATED_USER": "esriFieldTypeString"})
        for i, path in enumerate(("船舶", "船舶 > 貨物", "船舶 > 貨物 > コンテナ船", "航空機")):
            layer.add({"PATH": path, "SORT_ORDER": i, "MEMBERS": "", "CREATED_USER": "佐藤", **({"CLASS_ID": f"c{i}"} if ids else {})})
        edit_stamp.set_tracking(edit_stamp.EditTracking(user="田中"))
        return fake, layer, store, store.load()

    @staticmethod
    def rows(layer):
        return {a["PATH"]: (a["OBJECTID"], a["CREATED_USER"]) for a in (r["attributes"] for r in layer.rows)}

    def test_with_those_below_it_and_what_others_changed_of_them(self):
        _, layer, store, taxa = self.made()
        layer.rows[2]["attributes"]["MEMBERS"] = "第二丸"  # by someone else since
        store.save(move_taxon(taxa, self.CARGO, self.SHIPS))
        assert self.rows(layer) == {"船舶": (1, "佐藤"), "船舶 > 貨物船": (2, "佐藤"), "船舶 > 貨物船 > コンテナ船": (3, "佐藤"), "航空機": (4, "佐藤")}
        assert [a["CLASS_ID"] for a in attributes(layer)] == ["c0", "c1", "c2", "c3"]
        assert (layer.rows[1]["attributes"]["UPDATED_USER"], layer.rows[2]["attributes"]["MEMBERS"]) == ("田中", "第二丸")
        # Moved elsewhere, and a new class at the place it left: that one is new.
        taxa = store.load()
        store.save(with_ids(normalize([*move_taxon(taxa, self.SHIPS, ["航空機", "貨物機"]), Taxon(self.SHIPS)]), fresh=True))
        rows = self.rows(layer)
        assert (rows["航空機 > 貨物機"], rows["航空機 > 貨物機 > コンテナ船"], rows["船舶 > 貨物船"]) == ((2, "佐藤"), (3, "佐藤"), (5, "田中"))

    def test_rows_without_an_id_yet_get_the_one_they_were_read_with(self):
        """(CLASS_ID empty: a class's id is its path's until the row says one, so another after a rename.)"""
        _, layer, store, _taxa = self.made()
        for row in layer.rows:
            row["attributes"]["CLASS_ID"] = None
        taxa = store.load()
        ids = [t.id for t in taxa]
        store.save(move_taxon(taxa, self.CARGO, self.SHIPS))
        assert [t.id for t in store.load()] == ids and [a["CLASS_ID"] for a in attributes(layer)] == [None, ids[1], ids[2], None]

    def test_a_table_without_ids_deletes_and_adds_as_before(self):
        _, layer, store, taxa = self.made(ids=False)
        store.save(move_taxon(taxa, self.CARGO, self.SHIPS))
        assert self.rows(layer)["船舶 > 貨物船"] == (5, "田中") and len(layer.rows) == 4

    def test_a_row_someone_else_added_at_the_new_path_is_not_doubled(self):
        _, layer, store, taxa = self.made()
        layer.add({"PATH": "船舶 > 貨物船", "SORT_ORDER": 9, "CLASS_ID": "other", "MEMBERS": "", "CREATED_USER": "鈴木"})
        store.save(move_taxon(taxa, self.CARGO, self.SHIPS))
        assert sorted(a["PATH"] for a in attributes(layer)) == sorted(["船舶", "船舶 > 貨物船", "船舶 > 貨物船 > コンテナ船", "航空機"])

    def test_one_someone_deleted_is_said_but_not_one_below_it(self):
        _, layer, store, taxa = self.made()
        del layer.rows[2]  # コンテナ船
        store.save(move_taxon(taxa, self.CARGO, self.SHIPS))
        assert store.gone == ["船舶 > 貨物船 > コンテナ船"] and self.rows(layer)["船舶 > 貨物船"] == (2, "佐藤")
        taxa = store.load()
        del layer.rows[1]  # 貨物船 itself
        with pytest.raises(EsriError) as said:
            store.save(move_taxon(taxa, self.SHIPS, self.CARGO))
        assert said.value.code == "E302" and "船舶 > 貨物" in str(said.value)

    @pytest.mark.parametrize("landed", [True, False])
    @pytest.mark.parametrize("again", [True, False])
    def test_a_rename_whose_save_failed_is_as_the_next_save_says(self, landed, again):
        """`landed`: the server took it and its answer was lost; `again`: renamed again, else another change with the old name."""
        fake, layer, store, taxa = self.made()
        real = fake.answer

        def answer(url, form):
            if not url.endswith("/applyEdits"):
                return real(url, form)
            fake.answer = real
            if landed:
                real(url, form)
            raise EsriError("時間切れ")

        fake.answer = answer
        with pytest.raises(EsriError):
            store.save(move_taxon(taxa, self.CARGO, self.SHIPS))
        store.save(move_taxon(taxa, self.CARGO, self.SHIPS) if again else taxa)
        name = "貨物船" if again else "貨物"
        assert self.rows(layer) == {"船舶": (1, "佐藤"), f"船舶 > {name}": (2, "佐藤"), f"船舶 > {name} > コンテナ船": (3, "佐藤"), "航空機": (4, "佐藤")}


class TestEsri:
    def test_a_table_without_the_column_keeps_no_ids_and_one_with_it_is_filled_without_a_change_sent(self):
        fake = FakeEsri()
        layer, _, store = taxonomy_store(fake, ids=False, members=False)
        layer.add({"PATH": "船舶", "SORT_ORDER": 0})
        store.load()
        assert not store.keeps_class_ids
        fake = FakeEsri()
        layer, _, store = taxonomy_store(fake, members=False)
        layer.add({"PATH": "船舶", "SORT_ORDER": 0})
        taxa = store.load()
        assert store.keeps_class_ids and taxa[0].id == default_class_id(["船舶"])
        # Saved as read: nothing sent (its id is the one its path makes).
        asked = len(fake.asked)
        store.save(taxa)
        assert not any("applyEdits" in url for url, _ in fake.asked[asked:])
        # A class added: its new id written; the first one's (empty) too, with the next change of it.
        store.save(with_ids([*taxa, Taxon(["航空機"])], fresh=True))
        rows = {r["PATH"]: r for r in attributes(layer)}
        assert rows["航空機"]["CLASS_ID"] and rows["航空機"]["CLASS_ID"] != default_class_id(["航空機"])

    def test_the_layer_keeps_the_ids_and_relabels_without_the_times(self):
        fake = FakeEsri()
        layer = obs_layer(fake)
        store = EsriObservationStore(observation_store_of({"url": OBS_URL}, [], 0), EsriClient(fake))
        store.save([obs(id="r1", class_id="c1", member_id="m1"), obs(id="r2", object_id="B", kind="航空機")])
        assert store.keeps_class_ids()
        read = {o.id: (o.class_id, o.member_id) for o in EsriObservationStore(observation_store_of({"url": OBS_URL}, [], 0),
                                                                                EsriClient(fake)).load()}
        assert read == {"r1": ("c1", "m1"), "r2": ("", "")}
        marks = {m.id: m for m in store.class_marks(kinds=["航空機"])}
        assert set(marks) == {"r2"}
        before = [r["attributes"]["UPDATED_AT"] for r in layer.rows]
        assert store.relabel({"r2": {"kind": "航空機 > 輸送機", "class_id": "c2"}}) == {"r2"}
        assert [r["attributes"]["UPDATED_AT"] for r in layer.rows] == before
        assert {r["OBS_ID"]: (r["KIND"], r["CLASS_ID"]) for r in attributes(layer)}["r2"] == ("航空機 > 輸送機", "c2")

    def test_a_layer_without_the_columns_keeps_none(self):
        fake = FakeEsri()
        layer = obs_layer(fake, ids=False)
        store = EsriObservationStore(observation_store_of({"url": OBS_URL}, [], 0), EsriClient(fake))
        store.save([obs(id="r1", class_id="c1", member_id="m1")])
        assert "CLASS_ID" not in layer.rows[0]["attributes"] and not store.keeps_class_ids()
        assert store.as_kept([obs(id="r1", class_id="c1", member_id="m1")])[0].class_id == ""

    def _book(self, fake, tmp_path, taxonomy):
        db = open_local(str(tmp_path / "o.gpkg"))
        store = EsriObservationStore(observation_store_of({"url": OBS_URL}, [], 0), EsriClient(fake))
        b = ObservationBook(store, LocalAreaStore(db, "x"), taxonomy, vocabulary_with("船舶 > 支援船 > 補給艦", "船舶 > 護衛艦", "航空機 > 輸送機"), observer=lambda: "田中", prefs=Prefs(),
                            say=lambda _m: None)
        b.set_open_images([ObservedImage("d1", "d1.tif", day(1), [139.6, 35.5, 139.8, 35.7], "L1")], "L1")
        b.reload()
        return b

    def test_a_shared_book_takes_only_the_individuals_the_table_of_individuals_has(self, tmp_path):
        fake = FakeEsri()
        obs_layer(fake)
        classes_layer, members, taxonomy = taxonomy_store(fake)
        classes_layer.add({"PATH": "船舶", "SORT_ORDER": 0})
        classes_layer.add({"PATH": "船舶 > 護衛艦", "MEMBERS": "いずも,かが", "SORT_ORDER": 1})
        members.add({"MEMBER_ID": "m-kaga", "CLASS_PATH": "船舶 > 護衛艦", "MEMBER_NAME": "かが"})
        book = self._book(fake, tmp_path, taxonomy)
        assert book.class_ids_kept
        kaga = book.submit(139.7, 35.6, FormValues(object="かが", kind="船舶 > 護衛艦"))
        izumo = book.submit(139.71, 35.6, FormValues(object="いずも", kind="船舶 > 護衛艦"))
        assert (kaga.class_id, kaga.member_id) == (default_class_id(IZUMO), "m-kaga")
        # いずも has no row yet: its id is made at each read, not one to keep.
        assert izumo.member_id == ""

    def test_a_class_deleted_by_someone_else_leaves_the_list_and_stops_no_save(self, tmp_path):
        """2026-12-28: every class added after it was refused (E305), though its row went in, and was not shown."""
        fake = FakeEsri()
        obs_layer(fake)
        layer, _members, taxonomy = taxonomy_store(fake)
        for i, path in enumerate(("船舶", "航空機", "車両")):
            layer.add({"PATH": path, "SORT_ORDER": i})
        book = self._book(fake, tmp_path, taxonomy)
        layer.rows = [r for r in layer.rows if r["attributes"]["PATH"] != "航空機"]
        layer.add({"PATH": "建物", "SORT_ORDER": 3})
        assert book.update_class(["車両"], before=["船舶"]) == ["車両"]
        assert "「航空機」を一覧から除外" in book.status
        assert [kind_of(t.path) for t in book.kept_taxonomy()] == ["車両", "船舶", "建物"]
        # The class someone deleted changed here: said why, and the list as it is now.
        layer.rows = [r for r in layer.rows if r["attributes"]["PATH"] != "建物"]
        assert book.update_class(["建物"], members=["本館"]) is None
        assert "「建物」はほかの人が削除済み［E302］" in book.status
        assert [kind_of(t.path) for t in book.kept_taxonomy()] == ["車両", "船舶"]
        assert book.add_class(["自分の分類"]) and book.status == "分類「自分の分類」を追加"

    def test_shared_records_with_a_classification_kept_on_this_computer_get_no_ids(self, tmp_path):
        fake = FakeEsri()
        layer = obs_layer(fake)
        db = open_local(str(tmp_path / "t.gpkg"))
        local = LocalTaxonomyStore(db, "x")
        local.save(with_ids(classes()))
        book = self._book(fake, tmp_path, local)
        assert not book.class_ids_kept
        r = book.submit(139.7, 35.6, FormValues(kind="船舶 > 支援船"))
        assert r.class_id == "" and not layer.rows[0]["attributes"].get("CLASS_ID")
        db.close()


# ---- the ArcPy tool ---------------------------------------------------------------------------------


@pytest.fixture
def tool():
    sys.path.insert(0, TOOLS)
    try:
        import class_ids as tool_module

        yield tool_module
    finally:
        sys.path.remove(TOOLS)


def test_the_tool_fills_the_ids_the_plugin_gives(tool):
    taxonomy = [{"OID@": 1, "PATH": "船舶", "CLASS_ID": None, "SORT_ORDER": 0},
                {"OID@": 2, "PATH": "船舶 > 護衛艦", "CLASS_ID": "", "MEMBERS": "いずも,かが", "SORT_ORDER": 1},
                {"OID@": 3, "PATH": "航空機", "CLASS_ID": "keep-me", "SORT_ORDER": 2},
                {"OID@": 4, "PATH": "#諸元項目", "SPECS": '["別名","英名"]'}]
    members = [{"MEMBER_ID": "m-1", "CLASS_PATH": "船舶 > 護衛艦", "MEMBER_NAME": "いずも", "ALIASES": "DDH-183"}]
    records = [{"OBS_ID": "r1", "KIND": "船舶 > 護衛艦", "OBJECT_NAME": "ＤＤＨ－１８３"},
               {"OBS_ID": "r2", "KIND": "船舶 > 護衛艦", "OBJECT_NAME": "かが"},
               {"OBS_ID": "r3", "KIND": "自由", "OBJECT_NAME": ""},
               {"OBS_ID": "r4", "KIND": "航空機", "CLASS_ID": "keep-me"}]
    updates, sync = tool.plan(taxonomy, members, records)
    assert updates == {1: default_class_id(["船舶"]), 2: default_class_id(IZUMO)}
    assert sync.records == {"r1": {"class_id": default_class_id(IZUMO), "member_id": "m-1"},
                            "r2": {"class_id": default_class_id(IZUMO)}}
    assert dict(sync.unknown) == {"自由": 1}
    # Again with what it wrote: nothing left.
    done = [{**r, "CLASS_ID": updates.get(r["OID@"], r.get("CLASS_ID"))} for r in taxonomy]
    recs = [{**r, **{k.upper(): v for k, v in sync.records.get(r["OBS_ID"], {}).items()}} for r in records]
    updates, sync = tool.plan(done, members, recs)
    assert updates == {} and not sync.changed
