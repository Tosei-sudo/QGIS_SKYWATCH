"""
機密区分 = レベル × 情報の種類 (tsudo 2026-12-24 「まずレベル(秘密なのか機密なのか)と、それぞれのレベルの中でも、この情報(営業情報、
技術情報、特許)の組み合わせ」, 「秘密の営業情報と、秘密の技術情報があったら、画面としては秘密、営業情報、技術情報」, 「高いレベルに全種類」),
an outside catalog's rules by its 対比表, and a satellite's own.
"""
import json

import pytest

from mikage.core import analysis_cache, analysis_plan, classification as cl
from mikage.core.analysis import Database, Table
from mikage.core.catalog.api import image_levels
from mikage.core.catalog.search import catalog_info, record_of
from mikage.core.config import parse_config
from mikage.core.esri import EsriClient
from mikage.core.events import LinkItem, add_links, level_of as event_level, load_links, new_event, save_event
from mikage.core.obs import record_import as ri
from mikage.core.obs.alerts import Moment, build_lines, load_log, select, write_log
from mikage.core.obs.csv import observations_csv
from mikage.core.obs.export import ExportContext, ExportFilter, export_format_of, items_of, render, settings_for
from mikage.core.obs.handover import HandoverData, keep_memo
from mikage.core.obs.model import DEFAULT_OBSERVATION_FIELDS, observation_store_of
from mikage.core.obs.output import observation_layers
from mikage.core.obs.stores import EsriObservationStore
from mikage.core.plan.satellites import satellite_catalog_of, satellite_of
from mikage.core.reference_info import load_infos, save_info
from mikage.core.request.day_material import satellite_json
from mikage.tests import test_alerts, test_events, test_handover, test_observation_import as external
from mikage.tests import test_reference_import as taken, test_reference_info as reference
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.test_item_levels import CATALOG, S, book, external_rows, image, put, reference_ring  # noqa: F401 (book: a fixture)
from mikage.tests.test_obs import day, obs
from mikage.tests.test_satellite_kinds import LINE1, LINE2

SETTINGS = {
    "levels": [{"code": "O", "name": "公開"}, {"code": "S", "name": "秘密", "en": "Secret", "mark": "【秘】", "note": "複製は許可制"},
               {"code": "TS", "name": "極秘", "en": "Top Secret", "mark": "【極秘】"}],
    "categories": [{"code": "B", "name": "営業情報", "en": "Business", "mark": "営業"}, {"code": "T", "name": "技術情報", "en": "Technical", "mark": "技術"}, "特許"],
    "default": "秘密",
    "tables": {"TBL_IMAGING_REQUEST": {"level": "秘密", "categories": ["営業情報"]}, "TBL_SATELLITE": {"level": "S", "categories": ["T"]}, "TBL_EVENT": "公開",
               "TBL_EVENT_LINK": "公開"},
}


@pytest.fixture
def levels():
    config, problems = parse_config({"classification": SETTINGS})
    assert [p for p in problems if "なし" not in p] == []
    cl.use(config.classification)
    yield config.classification
    cl.watch(None)
    cl.use(None)


def names(value):
    return value and value.name


class TestOneText:
    def test_several_as_a_person_reads_them_are_taken_apart(self, levels):
        def said(text):
            return [c.name for c in levels.categories_of(text)]

        assert said("営業情報・技術情報") == said("B,T") == ["営業情報", "技術情報"]
        assert said("謎・B") == ["営業情報", "謎"] and said("謎・別の謎") == ["謎・別の謎"] and said("・, ") == []
        config, _ = parse_config({"classification": {**SETTINGS, "categories": ["人事・労務", "人事"]}})
        assert [c.name for c in config.classification.categories_of("人事・労務・人事・法務")] == ["人事・労務", "人事", "法務"]

    def test_a_level_and_its_kinds_go_as_one_text(self):
        assert cl.join("S", "B,T") == "S//B,T" and cl.join("S") == cl.join("S", None) == "S" and cl.join("", "B") == "//B"
        assert cl.split("S//B,T") == ("S", "B,T") and cl.split("S") == ("S", "") and cl.split(None) == ("", "") and cl.split("//B") == ("", "B")
        assert cl.cells("S//B") == ("S", "B") and cl.cells("") == (None, None)

    def test_put_together_the_highest_level_has_every_kind(self, levels):
        """tsudo's two: 秘密の営業情報 + 秘密の技術情報, and 極秘の技術情報 + 秘密の営業情報."""
        assert names(cl.highest([levels.named("秘密//営業情報"), levels.named("秘密//技術情報")])) == "秘密・営業情報・技術情報"
        assert names(cl.highest([levels.named("極秘//技術情報"), levels.named("秘密//営業情報")])) == "極秘・営業情報・技術情報"
        assert names(levels.of_tables("TBL_SATELLITE", "TBL_IMAGING_REQUEST")) == "秘密・営業情報・技術情報" == names(cl.of("imaging-plan-csv"))
        assert names(levels.screen()) == "秘密・営業情報・技術情報"

    def test_kinds_are_known_by_name_or_code_in_the_settings_order(self, levels):
        m = levels.named("ｓ//特許、t;B")
        assert m.name == "秘密・営業情報・技術情報・特許" and m.value == "S//B,T,特許"
        assert [levels.named(x).value for x in ("S//営業情報・技術情報", "S//B,営業情報,Ｂ")] == ["S//B,T", "S//B"]
        assert levels.named("S//社外秘,B").name == "秘密・営業情報・社外秘", "one not in the list as it is written"
        assert levels.named("//B").name == "公開・営業情報" and levels.named("//") is None and levels.named("機密//B").name == "極秘・営業情報"

    def test_the_mark_and_the_words(self, levels):
        m = levels.named("S//B,T,特許")
        assert m.mark == "【秘・営業・技術・特許】" and cl.file_name("a.csv", m) == "【秘・営業・技術・特許】a.csv"
        assert (m.name, m.line) == ("秘密・営業情報・技術情報・特許", "秘密・営業情報・技術情報・特許（複製は許可制）")
        assert (m.said("en", "level"), m.said("en", "category"), m.said("code", "category"), m.said(part="category")) == (
            "Secret", "Business, Technical, 特許", "B,T,特許", "営業情報・技術情報・特許")
        assert levels.named("O//B").mark == "" and not levels.named("O//B").shown, "a level without a mark is shown nowhere, its kinds neither"
        plain = cl.Marking(cl.Level("秘密", mark="(秘) "), (cl.Category("特許"),))
        assert plain.mark == "(秘・特許) "

    def test_an_item_never_loses_its_tables_kinds(self, levels):
        assert cl.kept("TBL_SATELLITE", "") == "S//T" and cl.kept("TBL_SATELLITE", "TS//B") == "TS//B,T" and cl.kept("TBL_OBSERVATION", "O//B") == "S//B"
        assert cl.own("TBL_SATELLITE", "TS", part="category") == "技術情報" and cl.own("TBL_SATELLITE", "TS", "en", "level") == "Top Secret"
        assert names(levels.of_image("O//B")) == "公開・営業情報" and names(levels.of_image("//B")) == "秘密・営業情報" and names(levels.of_image("")) == "秘密"

    def test_what_the_screen_is_made_of(self, levels):
        cl.watch(lambda: None)
        cl.hold("画像", ["TS//特許"])
        assert names(cl.screen()) == "極秘・営業情報・技術情報・特許"
        assert [(what, m.name) for what, m in cl.parts()] == [("開いている画像", "極秘・特許"), ("TBL_IMAGING_REQUEST", "秘密・営業情報"), ("TBL_SATELLITE", "秘密・技術情報"),
                                                              ("ほかの表", "秘密")], "those without a mark left out"


class TestSettings:
    def read(self, **more):
        config, problems = parse_config({"classification": {**SETTINGS, **more}})
        return config.classification, problems

    def test_without_kinds_all_is_as_before(self):
        found, problems = parse_config({"classification": {"levels": ["低", "高"], "default": "低"}})[0].classification, []
        assert problems == [] and found.categories == () and found.default.name == "低" and found.default.value == "低"

    def test_what_is_wrong_is_told(self):
        found, problems = self.read(tables={"TBL_A": {"level": "秘密", "categories": ["人事"]}, "TBL_B": {"level": "なぞ"}, "TBL_C": {"categories": ["B"]}, "TBL_D": 3,
                                            "TBL_E": {"level": "秘密", "categories": "B"}})
        said = [p for p in problems if "tables" in p]
        assert len(said) == 5 and "情報の種類「人事」" in said[0] and all("いちばん高い「極秘」" in p for p in said[1:])
        assert found.of_table("TBL_A").name == "秘密・人事" and found.of_table("TBL_B").name == found.of_table("TBL_D").name == "極秘"
        assert found.of_table("TBL_C").name == "極秘・営業情報"
        for bad in ({"name": "a,b"}, {"name": "a", "code": "x//y"}):
            found, problems = self.read(categories=[bad])
            assert any("使用不可" in p for p in problems) and len(found.categories) == 1
        assert any("categories は情報の種類の配列" in p for p in self.read(categories="B")[1])
        assert any("重複" in p for p in self.read(categories=["B", "B"])[1])


class TestAnOutsideCatalog:
    """tsudo 2026-12-24 「外部の画像カタログの機密フィールド規則を、対比表で中の区分に分けたい」."""
    RULES = {"rules": [{"match": "S-TEC*", "level": "秘密", "categories": ["技術情報"]}, {"match": "S-BIZ*", "level": "秘密", "categories": ["営業情報"]},
                       {"match": "TS*", "level": "極秘"}, {"field": "REMARKS", "match": "*PATENT*", "categories": ["特許"]}], "default": "公開"}

    def catalog(self, **more):
        fake = FakeEsri()
        layer = fake.add_layer(CATALOG, FakeLayer({"IMG_ID": S, "PATH": S, "CLS": S, "REMARKS": S}, "esriGeometryPolygon"))
        for id, word, remarks in (("a", "S-TEC-01", None), ("b", "s-biz", "a patent"), ("c", "TS//X", "PATENT"), ("d", None, None), ("e", "U", None), ("f", None, "Patent"),
                                  ("g", "秘密", None)):
            layer.add({"IMG_ID": id, "PATH": f"{id}.tif", "CLS": word, "REMARKS": remarks}, {"rings": reference_ring()})
        entry = {"label": "外部", "url": CATALOG, "fields": {"id": "IMG_ID", "source": "PATH", "securityLevel": "CLS"}, "securityLevel": self.RULES, **more}
        config, problems = parse_config({"imageCatalogs": [entry], "classification": SETTINGS})
        assert [p for p in problems if "imageCatalogs" in p] == []
        return fake, config.image_catalogs[0]

    def test_its_rules_are_put_into_ours(self, levels):
        fake, catalog = self.catalog()
        found = {r["attributes"]["IMG_ID"]: record_of(r, catalog) for r in EsriClient(fake).query_all(CATALOG, "1=1", None)}
        assert {i: cl.label(r.level) for i, r in found.items()} == {
            "a": "秘密・技術情報", "b": "秘密・営業情報・特許", "c": "極秘・特許", "d": "公開", "e": "U", "f": "公開・特許", "g": "秘密"}
        assert names(levels.of_image(found["e"].level)) == "極秘", "a value no line gives a level for: the highest"
        assert dict(catalog_info(found["b"], catalog))["機密区分"] == "秘密・営業情報・特許"
        assert image_levels(EsriClient(fake), [catalog], list("acf")) == {"a": "S//T", "c": "TS//特許", "f": "O//特許"}

    def test_a_catalog_may_have_our_kinds_in_a_column_of_its_own(self, levels):
        _fake, catalog = self.catalog(fields={"id": "IMG_ID", "source": "PATH", "securityLevel": "CLS", "securityCategory": "REMARKS"}, securityLevel=None)
        assert catalog.words.value_of({"CLS": "TS", "REMARKS": "B, 特許"}.get) == "TS//B, 特許"
        assert names(levels.of_image("TS//B, 特許")) == "極秘・営業情報・特許"

    def ask(self, sql, fake, table):
        analysis_cache.clear()
        asked, found = [], fake.found
        fake.found = lambda layer, form: (asked.append((form.get("where") or "", form.get("outFields") or "")), found(layer, form))[1]
        client = EsriClient(fake)
        reading = analysis_plan.prepare_reads(client, [(table, None)], sql, {}, {}, False)
        db = Database()
        for r in analysis_plan.read_tables(client, reading, {}, 1000):
            db.add(r.table.name, r.columns, r.rows)
        return db.run(sql).rows, asked

    def test_the_analyses_have_them_in_two_columns(self, levels):
        fake, catalog = self.catalog()
        table = Table(name="TBL_IMAGE_CATALOG", title="外部", source="esri", kind="catalog", url=CATALOG,
                      roles=cl.analysis_roles(catalog.fields, catalog.words), level_words=catalog.words)
        rows, asked = self.ask("SELECT IMG_ID, SECURITY_LEVEL, SECURITY_CATEGORY, CLS FROM TBL_IMAGE_CATALOG WHERE SECURITY_CATEGORY LIKE '%特許%' ORDER BY 1", fake, table)
        assert [tuple(r) for r in rows] == [("b", "秘密", "営業情報・特許", "s-biz"), ("c", "極秘", "特許", "TS//X"), ("f", "公開", "特許", None)]
        assert not any("SECURITY" in where + fields for where, fields in asked), "the server has no such columns"
        assert any("REMARKS" in fields for _w, fields in asked), "read for the lines of the 対比表"
        rows, _asked = self.ask("SELECT SECURITY_LEVEL, COUNT(*) FROM TBL_IMAGE_CATALOG GROUP BY 1 ORDER BY 1", fake, table)
        assert dict(rows) == {"U": 1, "公開": 2, "秘密": 3, "極秘": 1}

    def test_our_own_tables_codes_are_read_by_name(self, levels):
        fake = FakeEsri()
        layer = fake.add_layer(CATALOG, FakeLayer({"IMG_ID": S, "SECURITY_LEVEL": S, "SECURITY_CATEGORY": S}))
        for id, level, kinds in (("a", "S", "B,T"), ("b", "秘密", "技術情報,営業情報"), ("c", None, None)):
            layer.add({"IMG_ID": id, "SECURITY_LEVEL": level, "SECURITY_CATEGORY": kinds})
        table = Table(name="TBL_IMAGE_CATALOG", title="", source="esri", kind="catalog", url=CATALOG,
                      roles={"id": "IMG_ID", "securityLevel": "SECURITY_LEVEL", "securityCategory": "SECURITY_CATEGORY"})
        rows, asked = self.ask("SELECT SECURITY_LEVEL, SECURITY_CATEGORY, COUNT(*) FROM TBL_IMAGE_CATALOG WHERE SECURITY_CATEGORY = '営業情報・技術情報' GROUP BY 1, 2", fake, table)
        assert [tuple(r) for r in rows] == [("秘密", "営業情報・技術情報", 2)] and not any("SECURITY" in where for where, _f in asked)


class TestRecords:
    def test_a_record_takes_its_images_kinds_and_a_person_adds(self, levels, book):  # noqa: F811
        book.set_open_images([image("a", "TS//T"), image("b", "S//B", 2)], "L-a")
        assert book.keeps_category()
        [first] = put(book, object="A")
        assert first.level == "TS//T" and book.level_floor("b") == "S//B"
        put(book, object="A", editing=first, level="TS//B")
        assert book.records[0].level == "TS//B,T", "its image's kind stays"
        put(book, object="A", editing=book.records[0], level="TS")
        assert book.records[0].level == "TS//T", "one added by hand may be taken away again"
        put(book, image=book.images[1])
        other = next(o for o in book.records if o.image_id == "b")
        assert other.level == "S//B"
        book.update_many([o.id for o in book.records], category="特許")
        assert {o.image_id: o.level for o in book.records} == {"a": "TS//T,特許", "b": "S//B,特許"}, "added to each, their levels as they were"
        book.update_many([other.id], level="極秘")
        assert next(o for o in book.records if o.id == other.id).level == "TS//B,特許"

    def test_the_stores_keep_them_in_two_columns(self, levels):
        def store(without=()):
            fake = FakeEsri()
            layer = external.obs_layer(fake, without)
            return EsriObservationStore(observation_store_of({"url": external.OBS_URL}, [], 0), EsriClient(fake)), layer

        kept, layer = store()
        kept.save([obs(id="a", level="TS//B,T"), obs(id="b", level="S"), obs(id="c")])
        assert [(r["attributes"]["SECURITY_LEVEL"], r["attributes"]["SECURITY_CATEGORY"]) for r in layer.rows] == [("TS", "B,T"), ("S", None), (None, None)]
        assert [o.level for o in kept.load()] == ["TS//B,T", "S", ""]
        old, layer = store([DEFAULT_OBSERVATION_FIELDS["securityCategory"]])
        old.save([obs(id="a", level="TS//B")])
        assert layer.rows[0]["attributes"]["SECURITY_LEVEL"] == "TS" and "SECURITY_CATEGORY" not in layer.rows[0]["attributes"]
        assert old.load()[0].level == "TS"

    def test_files_have_a_column_for_each_and_a_format_chooses_the_words(self, levels):
        rows = [obs(id="a", level="TS//B,T"), obs(id="b", object_id="B")]
        head, *lines = observations_csv(rows).strip().splitlines()
        assert head.endswith(",機密区分,情報の種類") and [x.split(",")[-2:] for x in lines] == [["極秘", "営業情報・技術情報"], ["秘密", ""]]
        out = json.loads(render(items_of(rows), ExportContext(settings_for(None).format("標準（JSON）"), ExportFilter(), day(3))).text)
        assert [(d["SECURITY_LEVEL"], d["SECURITY_CATEGORY"]) for d in out] == [("極秘", "営業情報・技術情報"), ("秘密", "")]
        problems = []
        keys = ("securityLevel.en", "securityCategory", "securityCategory.en", "securityCategory.code")
        fmt = export_format_of({"name": "日英", "format": "json", "columns": [{"key": k, "source": k} for k in keys]}, problems, "f")
        assert problems == []
        out = json.loads(render(items_of(rows[:1]), ExportContext(fmt, ExportFilter(), day(3))).text)
        assert list(out[0].values()) == ["Top Secret", "営業情報・技術情報", "Business, Technical", "B,T"]
        fields = observation_layers(rows, [])[0].features[0][1]
        assert (fields["security_level"], fields["security_category"]) == ("極秘", "営業情報・技術情報")

    def test_a_report_line_and_its_row(self, levels):
        fake, _, _, log = test_alerts.esri()
        log.types.update(SECURITY_LEVEL=S, SECURITY_CATEGORY=S)
        client = EsriClient(fake)
        s = test_alerts.settings({"formats": [{"name": "区分", "delimiter": "/", "fields": ["securityLevel", "securityCategory", "securityCategory.en"]}]})
        items = select([test_alerts.obs(id="a", level="TS//B,T"), test_alerts.obs(id="b")], s, test_alerts.load_rules(client, s.rules),
                       test_alerts.load_geofences(client, s.geofences), test_alerts.DEFAULT_CONFIDENCES)
        at = Moment(now=test_alerts.T0, user="tsudo", count=2)
        lines = build_lines(items, s.format(), at)
        assert lines[0] == "極秘/営業情報・技術情報/Business, Technical" and lines[1].startswith("秘密")
        write_log(client, s, s.format(), items, lines, at)
        assert [(r["attributes"]["SECURITY_LEVEL"], r["attributes"]["SECURITY_CATEGORY"]) for r in log.rows] == [("TS", "B,T"), ("S", None)]
        assert names(cl.of_items("alert-feed", [r.level for r in load_log(client, s, start=test_alerts.T0 - 1000)])) == "極秘・営業情報・技術情報"

    def test_a_memo_an_event_and_an_info(self, levels):
        fake, _work, memo, config = test_handover.esri()
        memo.types.update(SECURITY_LEVEL=S, SECURITY_CATEGORY=S)
        start, end = test_handover.T0, test_handover.T0 + 8 * test_handover.H
        keep_memo(EsriClient(fake), config.handover.table, "本文", HandoverData(start=start, end=end, now=end, user="sato", memo="", levels=["S//T", "TS"]))
        assert (memo.rows[0]["attributes"]["SECURITY_LEVEL"], memo.rows[0]["attributes"]["SECURITY_CATEGORY"]) == ("TS", "B,T"), "the 依頼's kind too"
        client, s, _events, links = test_events.setup()
        links.types.update(SECURITY_LEVEL=S, SECURITY_CATEGORY=S)
        e = save_event(client, s, new_event("地震"))
        add_links(client, s, [e.id], [LinkItem("image", "I1", "I1", 1, "cat", level="S//B"), LinkItem("image", "I2", "I2", level="S//T")])
        assert names(event_level(e, load_links(client, s))) == "秘密・営業情報・技術情報"
        client, s, infos, _links = reference.setup()
        infos.types.update(SECURITY_LEVEL=S, SECURITY_CATEGORY=S)
        save_info(client, s, reference.info("a", reference.NOW, level="極秘//特許,B"))
        assert load_infos(client, s)[0].level == "TS//B,特許" and infos.rows[0]["attributes"]["SECURITY_CATEGORY"] == "B,特許"


class TestTakenIn:
    def test_a_table_may_have_a_column_of_kinds(self, levels, book):  # noqa: F811
        book.set_open_images([image("a", "S//B")], "L-a")
        columns = ["画像ID", "種別", "機密区分", "情報の種類"]
        mapping = ri.guess_mapping(columns)
        assert (mapping["level"], mapping["category"]) == ("機密区分", "情報の種類")
        said = [("極秘", "技術情報"), ("", "特許"), ("", "")]
        source = external_rows(*({"画像ID": "a", "種別": "船舶", "機密区分": a, "情報の種類": b} for a, b in said), points=[(139.7 + i / 100, 35.6) for i in range(3)])
        planned = ri.plan(source, mapping, book.records)
        assert ri.apply(book, planned).added == 3
        assert sorted(o.level for o in book.records) == ["S//B", "S//B,特許", "TS//B,T"]
        one = next(o for o in book.records if o.level == "TS//B,T")
        columns = ri.guess_mapping(["観測ID", "情報の種類"])
        for word, changes in (("営業情報・技術情報", None), ("営業情報,技術情報,特許", {"level": ("極秘・営業情報・技術情報", "極秘・営業情報・技術情報・特許")})):
            [p] = ri.plan(external_rows({"観測ID": one.id, "情報の種類": word}, points=[(one.lon, one.lat)]), columns, book.records, update_existing=True)
            assert (p.changes or None) == changes, "its level as it was"

    def test_a_file_of_infos(self, levels):
        client, s, infos, _links = taken.setup()
        infos.types.update(SECURITY_LEVEL=S, SECURITY_CATEGORY=S)
        for name, length in (("SECURITY_LEVEL", 64), ("SECURITY_CATEGORY", 255)):
            infos.extra["fields"].append({"name": name, "type": S, "length": length})
        what, _asked = taken.known()
        at = {"time": "2026-11-20T09:00:00+09:00"}
        value = taken.file({"title": "a", **at, "securityLevel": "極秘", "securityCategory": ["技術情報", "B"]}, {"title": "b", **at, "securityCategory": ["特許"]}, {"title": "c", **at})
        assert value.usable and value.row_problems == {}
        assert taken.ri.apply_import(client, s, value, what).added == 3
        rows = {x.title: x for x in load_infos(client, s)}
        assert {k: x.level for k, x in rows.items()} == {"a": "TS//B,T", "b": "S//特許", "c": "S"}
        again = taken.file({"id": rows["a"].id, "title": "a", **at, "securityCategory": ["B", "T", "特許"]}, {"id": rows["b"].id, "title": "b", **at, "securityLevel": "秘密"})
        planned = taken.ri.plan_import(client, s, again, what).rows
        assert [p.changes for p in planned] == [["機密区分"], []]
        assert not taken.file({"title": "x", **at, "securityCategory": "技術情報"}).row_problems == {}, "a list"


class TestSatellites:
    """tsudo 2026-12-24 「衛星にも機密区分を追加」 → 「衛星の情報だけ」."""

    def spec(self, **attributes):
        catalog = satellite_catalog_of({"url": "https://x/FeatureServer/1", "fields": {
            "name": "SAT_NAME", "tle1": "TLE_LINE1", "tle2": "TLE_LINE2", "securityLevel": "SECURITY_LEVEL", "securityCategory": "SECURITY_CATEGORY"}}, [], 0)
        return satellite_of({"SAT_NAME": "X", "TLE_LINE1": LINE1, "TLE_LINE2": LINE2, **attributes}, catalog)

    def test_its_row_says_its_own(self, levels):
        plain, high = self.spec(), self.spec(SECURITY_LEVEL="TS", SECURITY_CATEGORY="特許")
        assert (plain.level, high.level) == ("", "TS//特許")
        assert names(cl.of_items("imaging-plan-csv", [plain.level])) == "秘密・営業情報・技術情報"
        assert names(cl.of_items("imaging-plan-csv", [plain.level, high.level])) == "極秘・営業情報・技術情報・特許"

    def test_the_days_material_does_not_carry_it(self, levels):
        assert "level" not in satellite_json(self.spec(SECURITY_LEVEL="TS"))


def test_a_plan_files_level_is_in_the_audit_log_alone(levels):
    """A 撮像計画ファイル is another system's to read (never marked): what it was is in the log."""
    from types import SimpleNamespace

    from mikage.core.request.day_files import level_of

    def taken(system, level):
        return SimpleNamespace(system=SimpleNamespace(system=system), satellite=SimpleNamespace(level=level))

    plan = SimpleNamespace(candidates=[taken("A", ""), taken("A", "TS//特許"), taken("B", ""), SimpleNamespace(system=None, satellite=None)])
    assert names(level_of(plan, "A")) == "極秘・営業情報・技術情報・特許" and names(level_of(plan, "B")) == "秘密・営業情報・技術情報"
    assert names(level_of(SimpleNamespace(), "A")) == "秘密・営業情報・技術情報", "worked out by the page or the web tool"
    cl.use(None)
    assert level_of(plan, "A") is None
