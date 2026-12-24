"""
1 件ごとの機密区分 (SECURITY_LEVEL, tsudo 2026-12-23 「1件ごとにも付ける」「観測記録にも、機密区分を入れたほうがいいね」):
an image's as its catalog writes it, a record's never below its image's and its table's, and what is
written, reported, handed over and linked raised by what it is made of.
"""
import json
from dataclasses import replace

import pytest

from mikage.core import analysis_cache, analysis_plan, classification as cl
from mikage.core.analysis import Database, Table
from mikage.core.catalog.api import image_levels
from mikage.core.catalog.cross import merge_records
from mikage.core.catalog.search import catalog_info, cell_text, list_columns, record_of, sort_value
from mikage.core.config import parse_config
from mikage.core.esri import EsriClient
from mikage.core.events import LinkItem, add_links, level_of as event_level, load_links, new_event, save_event
from mikage.core.gpkg import open_local
from mikage.core.obs import record_import as ri
from mikage.core.obs.alert_mail import build_mail
from mikage.core.obs.alerts import Moment, build_lines, load_log, select, write_log
from mikage.core.obs.api import record_out
from mikage.core.obs.book import FormValues, ObservationBook, ObservedImage, Prefs
from mikage.core.obs.csv import observations_csv
from mikage.core.obs.export import ExportContext, ExportFilter, export_format_of, items_of, render, settings_for
from mikage.core.obs.handover import HandoverData, keep_memo, level_of as memo_level
from mikage.core.obs.model import DEFAULT_OBSERVATION_FIELDS, ObservationVocabulary, observation_store_of
from mikage.core.obs.output import observation_layers
from mikage.core.obs.report import ReportOptions, ReportSelection, report_level
from mikage.core.obs.stores import EsriObservationStore, LocalAreaStore, LocalObservationStore, LocalTaxonomyStore
from mikage.core.reference_info import load_infos, save_info
from mikage.tests import test_alerts, test_catalog_cross as cross, test_events, test_handover, test_observation_import as external
from mikage.tests import test_reference_import as taken, test_reference_info as reference
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.test_obs import URL, day, obs

S, T = "esriFieldTypeString", "esriFieldTypeDate"
CATALOG = "https://x/arcgis/rest/services/Catalog/FeatureServer/0"
ONE, TWO, THREE = "機密性1", "機密性2", "機密性3"
SETTINGS = {"levels": [{"name": ONE}, {"name": TWO, "mark": "【機2】"}, {"name": THREE, "mark": "【機3】"}], "default": TWO, "tables": {"TBL_EVENT": ONE, "TBL_EVENT_LINK": ONE}}


@pytest.fixture
def levels():
    config, problems = parse_config({"classification": SETTINGS})
    assert problems == []
    cl.use(config.classification)
    yield config.classification
    cl.watch(None)
    cl.use(None)


#: 符号で登録 (tsudo 2026-12-24): the same levels, by code in the tables and by name to a person.
CODED = {**SETTINGS, "levels": [{**v, "code": f"C{i}", "en": f"Level {i}"} for i, v in enumerate(SETTINGS["levels"], 1)]}


@pytest.fixture
def coded(levels):
    config, problems = parse_config({"classification": CODED})
    assert problems == []
    cl.use(config.classification)
    return config.classification


def image(id: str, level: str = "", on: int = 1) -> ObservedImage:
    return ObservedImage(id, f"{id}.tif", day(on), [139.6, 35.5, 139.8, 35.7], f"L-{id}", level=level)


@pytest.fixture
def book(tmp_path):
    db = open_local(str(tmp_path / "o.gpkg"))
    said: list[str] = []
    b = ObservationBook(LocalObservationStore(db), LocalAreaStore(db, "x"), LocalTaxonomyStore(db, "x"), ObservationVocabulary(),
                        observer=lambda: "田中", prefs=Prefs(), say=said.append)
    b.said = said
    b.reload()
    yield b
    db.close()


def put(b: ObservationBook, **values):
    """A record made in the form at the open image."""
    where = {k: values.pop(k) for k in ("editing", "source", "image") if k in values}
    assert b.submit(139.7, 35.6, FormValues(**{"kind": "船舶", "activity": "停泊", **values}), **where)
    return b.records


class TestWords:
    def test_an_image_may_be_lower_than_its_table_and_a_record_may_not(self, levels):
        assert levels.of_image(ONE).name == ONE and levels.of_image("").name == TWO and levels.of_image("極秘").name == THREE
        assert levels.of_item("TBL_OBSERVATION", ONE).name == TWO and levels.of_item("TBL_OBSERVATION", "", THREE).name == THREE
        assert (cl.image_value(ONE), cl.image_value(""), cl.image_value("機密性３")) == (ONE, TWO, THREE)
        assert (cl.kept("TBL_OBSERVATION", ""), cl.kept("TBL_OBSERVATION", ONE, THREE), cl.kept("TBL_EVENT", "")) == (TWO, THREE, ONE)
        assert (cl.own("TBL_OBSERVATION", ""), cl.own("TBL_OBSERVATION", THREE)) == (TWO, THREE)
        assert cl.highest_value(["", ONE, THREE, TWO]) == THREE and cl.highest_value([]) == ""
        assert levels.unknown("極秘").startswith("機密区分「極秘」") and levels.unknown("機密性３") == levels.unknown("") == ""

    def test_what_is_made_of_items_is_raised_by_theirs(self, levels):
        assert cl.of_items("observations-csv", ["", ONE]).name == TWO and cl.of_items("observations-csv", ["", THREE]).name == THREE
        assert cl.of_images([ONE]).name == ONE and cl.of_images([ONE, ""]).name == TWO and cl.of_images([]) is None

    def test_without_the_setting_the_words_stay_as_they_are(self):
        assert cl.image_value(" 極秘 ") == "極秘" and cl.kept("TBL_OBSERVATION", "極秘", THREE) == "極秘" and cl.own("TBL_OBSERVATION", "") == ""
        assert cl.of_items("observations-csv", [THREE]) is None and cl.of_images([THREE]) is None and cl.NONE.unknown("極秘") == ""

    def test_the_screen_is_raised_while_something_above_it_is_open(self, levels):
        told = []
        cl.watch(lambda: told.append(cl.screen().name))
        cl.hold("画像", [ONE, TWO])
        assert told == [] and cl.screen().name == TWO and cl.held("画像").name == TWO
        cl.hold("画像", [THREE])
        cl.hold("観測記録", [THREE])
        cl.hold("画像", [])
        assert told == [THREE] and cl.held("画像") is None, "the records still are"
        cl.hold("観測記録")
        assert told == [THREE, TWO]
        cl.hold("参考情報", [THREE])
        cl.watch(None)
        assert cl.screen().name == TWO, "nothing is held by a plugin gone"


class TestImages:
    def catalog(self, **fields):
        fake = FakeEsri()
        layer = fake.add_layer(CATALOG, FakeLayer({"IMG_ID": S, "ACQ": T, "PATH": S, "SECURITY_LEVEL": S}, "esriGeometryPolygon"))
        for id, level in (("a", THREE), ("b", ONE), ("c", None), ("d", "極秘")):
            layer.add({"IMG_ID": id, "ACQ": day(1), "PATH": f"{id}.tif", "SECURITY_LEVEL": level}, {"rings": reference_ring()})
        entry = {"label": "衛星画像", "url": CATALOG, "fields": {"id": "IMG_ID", "acquired": "ACQ", "source": "PATH", "securityLevel": "SECURITY_LEVEL", **fields}}
        config, problems = parse_config({"imageCatalogs": [entry]})
        assert problems == []
        return fake, config.image_catalogs

    def test_the_catalogs_word_for_an_image_is_shown_and_ordered(self, levels):
        fake, [catalog] = self.catalog()
        found = {r["attributes"]["IMG_ID"]: record_of(r, catalog) for r in EsriClient(fake).query_all(CATALOG, "1=1", None)}
        assert [found[i].level for i in "abcd"] == [THREE, ONE, "", "極秘"]
        assert ("機密区分", THREE) in catalog_info(found["a"], catalog) and "機密区分" not in dict(catalog_info(found["c"], catalog))
        assert list_columns(catalog)[-1].label == "機密区分" and cell_text(found["a"], "securityLevel") == THREE
        assert [sort_value(found[i], "securityLevel") for i in "badc"] == [0, 2, 2, None]

    def test_images_not_open_are_asked_of_their_catalogs(self, levels):
        fake, catalogs = self.catalog()
        assert image_levels(EsriClient(fake), catalogs, ["a", "b", "c", "d", "zz"]) == {"a": THREE, "b": ONE, "c": TWO, "d": THREE}
        fake.layers.clear()
        assert image_levels(EsriClient(fake), catalogs, ["a", ""]) == {"a": THREE}, "a catalog that cannot be read: the highest"
        cl.use(None)
        assert image_levels(EsriClient(fake), catalogs, ["a"]) == {}, "nothing is asked without the setting"


    def test_a_catalog_with_other_words_is_read_by_the_settings_file(self, levels):
        """tsudo 2026-12-24 「画像カタログ、外部のやつもあるから、コンフィグで読み替え」, by a 対比表 of its field."""
        fake = FakeEsri()
        layer = fake.add_layer(CATALOG, FakeLayer({"IMG_ID": S, "PATH": S, "CLS": "esriFieldTypeInteger"}, "esriGeometryPolygon"))
        for id, word in (("a", 3), ("b", 1), ("c", None), ("d", 9)):
            layer.add({"IMG_ID": id, "PATH": f"{id}.tif", "CLS": word}, {"rings": reference_ring()})
        entry = {"label": "外部", "url": CATALOG, "fields": {"id": "IMG_ID", "source": "PATH", "securityLevel": "CLS"},
                 "securityLevel": {"rules": [{"match": 3, "level": THREE}, {"match": "２", "level": TWO}, {"match": "1", "level": ONE}], "default": ONE}}
        config, problems = parse_config({"imageCatalogs": [entry], "classification": SETTINGS})
        assert problems == []
        [catalog] = config.image_catalogs
        found = {r["attributes"]["IMG_ID"]: record_of(r, catalog) for r in EsriClient(fake).query_all(CATALOG, "1=1", None)}
        assert [found[i].level for i in "abcd"] == [THREE, ONE, ONE, "9"], "one without a word is the catalog's default"
        assert [cl.image_value(found[i].level) for i in "abcd"] == [THREE, ONE, ONE, THREE], "a word not told of: the highest"
        assert dict(catalog_info(found["a"], catalog))["機密区分"] == cell_text(found["a"], "securityLevel") == THREE
        assert catalog.words.value_of({"CLS": "2"}.get) == TWO and catalog.words.value_of({"CLS": THREE}.get) == THREE, "the levels' own names stay"
        assert image_levels(EsriClient(fake), [catalog], ["a", "c", "d"]) == {"a": THREE, "c": ONE, "d": THREE}

    def test_a_catalog_without_the_column_is_of_one_level(self, levels):
        fake = FakeEsri()
        fake.add_layer(CATALOG, FakeLayer({"IMG_ID": S, "PATH": S}, "esriGeometryPolygon")).add({"IMG_ID": "a", "PATH": "a.tif"}, {"rings": reference_ring()})
        entry = {"url": CATALOG, "fields": {"id": "IMG_ID", "source": "PATH"}}
        plain, public = (parse_config({"imageCatalogs": [{**entry, **more}]})[0].image_catalogs[0] for more in ({}, {"securityLevel": {"default": ONE}}))
        client = EsriClient(fake)
        assert image_levels(client, [plain], ["a"]) == {} and image_levels(client, [public], ["a"]) == {"a": ONE}
        [record] = [record_of(r, public) for r in client.query_all(CATALOG, "1=1", None)]
        assert record.level == ONE and dict(catalog_info(record, public))["機密区分"] == ONE
        assert "機密区分" not in [c.label for c in list_columns(public)], "the same on every row"

    def test_what_is_wrong_with_a_catalogs_words(self):
        entry = {"label": "外部", "url": CATALOG, "fields": {"id": "IMG_ID", "source": "PATH", "securityLevel": "CLS"}}

        def problems(level, **more):
            return parse_config({"imageCatalogs": [{**entry, **more, "securityLevel": level}], "classification": SETTINGS})[1]

        def rule(**r):
            return problems({"rules": [r]})

        assert problems({"rules": [{"match": "S", "level": THREE}], "default": "機密性１"}) == []
        [a, b] = problems({"rules": [{"match": "S", "level": "極秘"}], "default": "公開"})
        assert "rules の「S」" in a and ONE in a and "default" in b and f"いちばん高い「{THREE}」" in b
        [kind] = rule(match="S-TEC*", level=THREE, categories=["技術情報"])
        assert "情報の種類「技術情報」" in kind and "classification.categories（なし）" in kind
        assert len(problems("S")) == len(problems({"rules": {"S": THREE}})) == len(problems({"rules": ["S"]})) == len(problems({"default": 1})) == 1
        assert len(rule(match="S", level=3)) == len(rule(match="S")) == len(rule(match="S", categories="技術情報")) == len(rule(level=ONE)) == 1
        assert ".default で指定" in rule(match=" ", level=ONE)[0]
        assert "fields.securityLevel" in problems({"rules": [{"match": "S", "level": THREE}]}, fields={"id": "IMG_ID", "source": "PATH"})[0]
        assert problems({"rules": [{"field": "GRP", "match": "S", "level": THREE}]}, fields={"id": "IMG_ID", "source": "PATH"}) == []
        assert "classification（機密区分の表示）がない" in parse_config({"imageCatalogs": [{**entry, "securityLevel": {"default": ONE}}]})[1][0]

    def test_versions_of_an_image_are_at_the_highest_of_theirs(self, levels):
        fields = {"securityLevel": "LV"}
        a, b = (cross.catalog(label, label, group="衛星", fields=fields) for label in "AB")
        made = [cross.record(c, {"IMG_ID": "X", "LV": level}) for c, level in ((a, ONE), (b, THREE))]
        [one] = merge_records(made, [a, b])
        assert one.level == THREE and [r.level for r in made] == [ONE, THREE]


def reference_ring():
    return [[[139.6, 35.5], [139.8, 35.5], [139.8, 35.7], [139.6, 35.7], [139.6, 35.5]]]


class TestRecords:
    def test_a_record_takes_its_images_and_is_only_raised(self, levels, book):
        book.set_open_images([image("a", THREE), image("b", ONE, 2)], "L-a")
        assert book.keeps_level()
        [first] = put(book, object="A")
        assert first.level == THREE
        assert book.level_floor("a") == THREE and book.level_floor("b") == TWO, "never below the table's"
        put(book, object="A", editing=first, level=ONE)
        assert book.records[0].level == THREE, "lowered by no one"
        # Carried over to an image of a lower one: that image's, not the last record's.
        put(book, object="A", source=book.records[0], image=book.images[1])
        carried = next(o for o in book.records if o.image_id == "b")
        assert carried.level == TWO
        put(book, object="A", editing=carried, level=THREE)
        raised = next(o for o in book.records if o.id == carried.id)
        assert raised.level == THREE
        # Changed otherwise: kept. Back to its image's by hand, as that is known here.
        put(book, object="A", editing=raised, note="直し")
        raised = next(o for o in book.records if o.id == carried.id)
        assert (raised.level, raised.note) == (THREE, "直し")
        put(book, object="A", editing=raised, level=TWO)
        assert next(o for o in book.records if o.id == carried.id).level == TWO

    def test_a_record_of_an_image_no_catalog_tells_of_keeps_its_own(self, levels, book):
        book.set_open_images([image("a", THREE)], "L-a")
        [first] = put(book)
        book.set_open_images([image("a")], "L-a")  # the same image, opened from its file
        assert book.level_floor("a", first) == THREE
        put(book, editing=first, level=TWO, note="x")
        assert (book.records[0].level, book.records[0].note) == (THREE, "x")

    def test_an_image_raised_later_raises_the_record_when_it_is_changed(self, levels, book):
        book.set_open_images([image("a", TWO)], "L-a")
        [first] = put(book)
        book.set_open_images([image("a", THREE)], "L-a")
        assert book.records[0].level == TWO, "what was recorded is not rewritten"
        put(book, editing=first, note="見直し")
        assert book.records[0].level == THREE

    def test_several_at_once_are_raised_not_lowered(self, levels, book):
        book.set_open_images([image("a", THREE), image("b", TWO, 2)], "L-a")
        put(book)
        put(book, image=book.images[1])
        by_image = {o.image_id: o for o in book.records}
        book.update_many([o.id for o in book.records], level=TWO)
        assert {o.image_id: o.level for o in book.records} == {"a": THREE, "b": TWO}
        book.update_many([by_image["b"].id], level=THREE)
        assert {o.level for o in book.records} == {THREE}
        book.update_many([o.id for o in book.records], note="まとめて")
        assert {(o.level, o.note) for o in book.records} == {(THREE, "まとめて")}

    def test_an_unseen_area_takes_its_images_too(self, levels, book):
        book.set_open_images([image("a", THREE)], "L-a")
        book.add_area([[139.65, 35.55], [139.7, 35.55], [139.7, 35.6], [139.65, 35.55]], "雲", "")
        assert [a.level for a in book.areas] == [THREE]

    def test_without_the_setting_nothing_is_said_of_them(self, book):
        book.set_open_images([image("a")], "L-a")
        [first] = put(book)
        assert first.level == "" and "機密区分" not in observations_csv([first]).splitlines()[0]

    def test_the_stores_keep_it_and_a_table_without_the_column_goes_on(self, levels, tmp_path):
        def store(without=()):
            fake = FakeEsri()
            layer = external.obs_layer(fake, without)
            return EsriObservationStore(observation_store_of({"url": external.OBS_URL}, [], 0), EsriClient(fake)), layer

        kept, layer = store()
        kept.save([obs(id="a", level=THREE), obs(id="b")])
        assert [r["attributes"]["SECURITY_LEVEL"] for r in layer.rows] == [THREE, None] and [o.level for o in kept.load()] == [THREE, ""]
        assert kept.keeps_level()
        old, layer = store([DEFAULT_OBSERVATION_FIELDS["securityLevel"]])
        old.save([obs(id="a", level=THREE)])
        assert "SECURITY_LEVEL" not in layer.rows[0]["attributes"] and not old.keeps_level() and old.load()[0].level == ""


class TestWrittenOut:
    ROWS = [obs(id="a", level=THREE), obs(id="b", object_id="B")]

    def test_files_and_layers_have_a_column(self, levels):
        head, *lines = observations_csv(self.ROWS).strip().splitlines()
        assert head.endswith(",機密区分") and [x.rsplit(",", 1)[1] for x in lines] == [THREE, TWO]
        out = render(items_of(self.ROWS), ExportContext(settings_for(None).format("標準（JSON）"), ExportFilter(), day(3)))
        assert [d["SECURITY_LEVEL"] for d in json.loads(out.text)] == [THREE, TWO]
        points = observation_layers(self.ROWS, [])[0]
        assert [v["security_level"] for _g, v in points.features] == [THREE, TWO]
        assert record_out(self.ROWS[0])["securityLevel"] == THREE

    def test_a_report_is_raised_by_its_records_and_by_the_images_under_its_map(self, levels):
        low, high = ReportSelection([self.ROWS[1]], [], []), ReportSelection(self.ROWS, [], [])
        assert report_level(low, ReportOptions()).name == TWO and report_level(high, ReportOptions(map=False)).name == THREE
        cl.hold("画像", [THREE])
        assert report_level(low, ReportOptions(map=False)).name == TWO and report_level(low, ReportOptions(map=True)).name == THREE

    def test_a_report_row_keeps_the_records_level_for_the_mail(self, levels):
        fake, _, _, log = test_alerts.esri()
        log.types["SECURITY_LEVEL"] = S
        client, s = EsriClient(fake), test_alerts.settings({"mail": {"to": ["desk@example.test"], "subject": "通報 {count} 件"}})
        items = select([test_alerts.obs(id="a", level=THREE), test_alerts.obs(id="b")], s, test_alerts.load_rules(client, s.rules),
                       test_alerts.load_geofences(client, s.geofences), test_alerts.DEFAULT_CONFIDENCES)
        at = Moment(now=test_alerts.T0, user="tsudo", count=2)
        assert write_log(client, s, s.format(), items, ["あ", "い"], at) == 2
        rows = sorted(load_log(client, s, start=test_alerts.T0 - 1000), key=lambda r: r.obs_id)
        assert [r.level for r in rows] == [THREE, TWO] and [r["attributes"]["SECURITY_LEVEL"] for r in log.rows] == [THREE, TWO]
        assert build_mail(s, rows, at).subject.startswith("【機3】") and build_mail(s, rows[1:], at).subject.startswith("【機2】")

    def test_a_memo_takes_the_highest_of_what_it_tells(self, levels):
        fake, _work, memo, config = test_handover.esri()
        memo.types["SECURITY_LEVEL"] = S
        start, end = test_handover.T0, test_handover.T0 + 8 * test_handover.H

        def data(**kw):
            return HandoverData(**{**dict(start=start, end=end, now=end, user="sato", memo=""), **kw})

        old = test_handover.obs(id="r0", created_at=start - 9 * test_handover.H, updated_at=start - 9 * test_handover.H, level=THREE)
        assert memo_level(data(records=[old, test_handover.obs()])).name == TWO, "a record of another shift is not in it"
        high = data(records=[test_handover.obs(level=THREE)])
        assert memo_level(high).name == THREE and memo_level(data(records=[], levels=[THREE])).name == THREE
        keep_memo(EsriClient(fake), config.handover.table, "本文", high)
        assert memo.rows[0]["attributes"]["SECURITY_LEVEL"] == THREE

    def test_an_events_files_are_raised_by_what_is_linked(self, levels):
        client, s, _events, links = test_events.setup()
        links.types["SECURITY_LEVEL"] = S
        e = save_event(client, s, new_event("地震"))
        add_links(client, s, [e.id], [LinkItem("image", "IMG1", "IMG1", 1, "cat", level=THREE), LinkItem("image", "IMG2", "IMG2")])
        got = load_links(client, s)
        assert sorted(x.level for x in got) == ["", THREE] and event_level(e, got).name == THREE
        assert event_level(e, [replace(x, level="") for x in got]).name == TWO


class TestReferenceInfo:
    def test_an_info_is_kept_at_its_own_level_or_its_tables(self, levels):
        client, s, infos, _links = reference.setup()
        infos.types["SECURITY_LEVEL"] = S
        for title, level in (("a", THREE), ("b", ONE), ("c", "")):
            save_info(client, s, reference.info(title, reference.NOW, level=level))
        assert {x.title: x.level for x in load_infos(client, s)} == {"a": THREE, "b": TWO, "c": TWO}

    def test_a_file_taken_in_says_it_and_a_name_not_known_is_the_highest(self, levels):
        client, s, infos, _links = taken.setup()
        infos.types["SECURITY_LEVEL"] = S
        infos.extra["fields"].append({"name": "SECURITY_LEVEL", "type": S, "length": 64})
        what, _asked = taken.known()
        at = {"time": "2026-11-20T09:00:00+09:00"}
        value = taken.file({"title": "a", **at, "securityLevel": THREE}, {"title": "b", **at, "securityLevel": "極秘"}, {"title": "c", **at})
        assert value.usable and value.row_problems == {}
        planned = taken.ri.plan_import(client, s, value, what).rows
        assert [any("機密区分「極秘」" in w for w in p.warnings) for p in planned] == [False, True, False]
        assert taken.ri.apply_import(client, s, value, what).added == 3
        assert {x.title: x.level for x in load_infos(client, s)} == {"a": THREE, "b": THREE, "c": TWO}


class TestTakenIn:
    def test_a_table_taken_in_is_never_below_its_images(self, levels, book):
        """画像を開いていない: カタログに聞く。"""
        asked = []
        book.image_levels = lambda ids: asked.append(list(ids)) or {"d1": THREE}
        book.set_open_images([image("a", ONE)], "L-a")
        source = external_rows({"画像ID": "d1", "種別": "船舶"}, {"画像ID": "d2", "種別": "船舶", "機密区分": "極秘"},
                               {"画像ID": "a", "種別": "船舶", "機密区分": ONE}, {"画像ID": "d3", "種別": "船舶"})
        columns = ["画像ID", "種別", "機密区分"]
        mapping = ri.guess_mapping(columns)
        assert mapping["level"] == "機密区分"
        planned = ri.plan(source, mapping, book.records)
        assert [bool(p.warnings) for p in planned] == [False, True, False, False] and "極秘" in planned[1].warnings[0]
        assert ri.apply(book, planned).added == 4
        assert {o.image_id: o.level for o in book.records} == {"d1": THREE, "d2": THREE, "a": TWO, "d3": TWO}
        assert asked == [["d1", "d2", "d3"]], "once, and not of an image open here"

    def test_an_external_reading_is_never_below_its_images(self, levels):
        fake = FakeEsri()
        layer = external.obs_layer(fake)
        catalog = fake.add_layer(CATALOG, FakeLayer({"IMG_ID": S, "ACQ": T, "PATH": S, "SECURITY_LEVEL": S}, "esriGeometryPolygon"))
        catalog.add({"IMG_ID": "IMG-1", "ACQ": day(1), "PATH": "a.tif", "SECURITY_LEVEL": THREE}, {"rings": reference_ring()})
        config, problems = parse_config({
            "observationStores": [{"label": "共有", "url": external.OBS_URL}], "observationVocabulary": {"taxonomy": external.TAXONOMY},
            "imageCatalogs": [{"label": "衛星画像", "url": CATALOG,
                               "fields": {"id": "IMG_ID", "acquired": "ACQ", "source": "PATH", "securityLevel": "SECURITY_LEVEL"}}],
        })
        assert problems == []
        value = external.data(external.record("A-1", image={"id": "IMG-1"}), external.record("A-2"))
        external.run(fake, value, config)
        assert {k: r["SECURITY_LEVEL"] for k, r in external.rows(layer).items()} == {"A-1": THREE, "A-2": TWO}
        # Sent again: what a person raised stays.
        layer.rows[1]["attributes"]["SECURITY_LEVEL"] = THREE
        external.run(fake, external.data(external.record("A-2", note="直し")), config, now=external.T0 + 60_000)
        assert external.rows(layer)["A-2"]["SECURITY_LEVEL"] == THREE and external.rows(layer)["A-2"]["NOTE"] == "直し"


class TestCodes:
    """tsudo 2026-12-24 「区分の登録、符号だけにして、表示のとき読み替え」「日英を登録しておいて、エクスポート時に対照表翻訳で」."""

    def test_records_are_kept_by_code_and_shown_by_name(self, coded, book):
        book.set_open_images([image("a", THREE), image("b", "c1", 2)], "L-a")
        [first] = put(book)
        assert first.level == "C3" and book.level_floor("b") == "C2" and cl.label(first.level) == THREE
        put(book, image=book.images[1])
        other = next(o for o in book.records if o.image_id == "b")
        book.update_many([other.id], level=THREE)  # 一括編集: by the name chosen
        assert {o.level for o in book.records} == {"C3"}
        book.add_area([[139.65, 35.55], [139.7, 35.55], [139.7, 35.6], [139.65, 35.55]], "雲", "")
        assert [a.level for a in book.areas] == ["C3"]
        assert (cl.image_value(""), cl.highest_value([ONE, "C2"]), cl.label("極秘"), cl.label("")) == ("C2", "C2", "極秘", "")

    def test_what_was_kept_by_name_is_read_and_goes_to_the_code_when_changed(self, levels, book):
        book.set_open_images([image("a", THREE)], "L-a")
        [first] = put(book)
        assert first.level == THREE
        cl.use(parse_config({"classification": CODED})[0].classification)
        assert cl.of_items("observations-csv", [first.level]).name == THREE and cl.own("TBL_OBSERVATION", first.level, "en") == "Level 3"
        put(book, editing=first, note="見直し")
        assert book.records[0].level == "C3"

    def test_a_format_says_which_words_a_column_takes(self, coded):
        rows = [obs(id="a", level="C3"), obs(id="b", object_id="B")]
        head, *lines = observations_csv(rows).strip().splitlines()
        assert head.endswith(",機密区分") and [x.rsplit(",", 1)[1] for x in lines] == [THREE, TWO], "the standard one: Japanese"
        keys = {"日本語": "securityLevel", "EN": "securityLevel.en", "CODE": "securityLevel.code"}
        problems = []
        fmt = export_format_of({"name": "日英", "format": "json", "columns": [{"key": k, "source": s} for k, s in keys.items()]}, problems, "f")
        assert problems == []
        out = render(items_of(rows), ExportContext(fmt, ExportFilter(), day(3)))
        assert json.loads(out.text) == [{"日本語": THREE, "EN": "Level 3", "CODE": "C3"}, {"日本語": TWO, "EN": "Level 2", "CODE": "C2"}]
        assert [v["security_level"] for _g, v in observation_layers(rows, [])[0].features] == [THREE, TWO]
        assert record_out(rows[0])["securityLevel"] == THREE

    def test_a_report_line_takes_them_and_its_row_the_code(self, coded):
        fake, _, _, log = test_alerts.esri()
        log.types["SECURITY_LEVEL"] = S
        client = EsriClient(fake)
        s = test_alerts.settings({"formats": [{"name": "日英", "delimiter": "/", "fields": ["securityLevel", "securityLevel.en", "securityLevel.code"]}]})
        items = select([test_alerts.obs(id="a", level="C3"), test_alerts.obs(id="b")], s, test_alerts.load_rules(client, s.rules),
                       test_alerts.load_geofences(client, s.geofences), test_alerts.DEFAULT_CONFIDENCES)
        at = Moment(now=test_alerts.T0, user="tsudo", count=2)
        lines = build_lines(items, s.format(), at)
        assert lines == [f"{THREE}/Level 3/C3", f"{TWO}/Level 2/C2"]
        write_log(client, s, s.format(), items, lines, at)
        assert [r["attributes"]["SECURITY_LEVEL"] for r in log.rows] == ["C3", "C2"]
        assert cl.of_items("alert-feed", [r.level for r in load_log(client, s, start=test_alerts.T0 - 1000)]).name == THREE

    def test_a_memo_and_an_info_are_kept_by_code(self, coded):
        fake, _work, memo, config = test_handover.esri()
        memo.types["SECURITY_LEVEL"] = S
        start, end = test_handover.T0, test_handover.T0 + 8 * test_handover.H
        keep_memo(EsriClient(fake), config.handover.table, "本文", HandoverData(start=start, end=end, now=end, user="sato", memo="", levels=[THREE]))
        assert memo.rows[0]["attributes"]["SECURITY_LEVEL"] == "C3"
        client, s, infos, _links = reference.setup()
        infos.types["SECURITY_LEVEL"] = S
        for title, level in (("a", THREE), ("b", "C1"), ("c", "")):
            save_info(client, s, reference.info(title, reference.NOW, level=level))
        assert {x.title: x.level for x in load_infos(client, s)} == {"a": "C3", "b": "C2", "c": "C2"}

    def test_a_table_taken_in_may_say_the_name_or_the_code(self, coded, book):
        book.set_open_images([image("a", "C1")], "L-a")
        said = [THREE, "ｃ3", "C3", "C1", ""]
        source = external_rows(*({"画像ID": "a", "種別": "船舶", "機密区分": x} for x in said), points=[(139.7 + i / 100, 35.6) for i in range(5)])
        planned = ri.plan(source, ri.guess_mapping(["画像ID", "種別", "機密区分"]), book.records)
        assert not any(p.warnings for p in planned) and ri.apply(book, planned).added == 5
        assert sorted(o.level for o in book.records) == ["C2", "C2", "C3", "C3", "C3"]
        # Given back as it was written out (by name): nothing to change; another one: told by name.
        one = next(o for o in book.records if o.level == "C2")
        columns = ri.guess_mapping(["観測ID", "機密区分"])
        for word, changes in ((TWO, None), (THREE, {"level": (TWO, THREE)})):
            [p] = ri.plan(external_rows({"観測ID": one.id, "機密区分": word}, points=[(one.lon, one.lat)]), columns, book.records, update_existing=True)
            assert (p.changes or None) == changes

    def test_a_catalog_may_write_the_codes_or_its_words_lead_to_them(self, coded):
        fake, [catalog] = TestImages().catalog()
        fake.layers[CATALOG].rows[1]["attributes"]["SECURITY_LEVEL"] = "C1"
        client = EsriClient(fake)
        found = {r["attributes"]["IMG_ID"]: record_of(r, catalog) for r in client.query_all(CATALOG, "1=1", None)}
        assert [cell_text(found[i], "securityLevel") for i in "abcd"] == [THREE, ONE, "", "極秘"] and dict(catalog_info(found["b"], catalog))["機密区分"] == ONE
        assert image_levels(client, [catalog], ["a", "b", "c", "d"]) == {"a": "C3", "b": "C1", "c": "C2", "d": "C3"}
        entry = {"label": "外部", "url": CATALOG, "fields": {"id": "IMG_ID", "source": "PATH", "securityLevel": "CLS"}, "securityLevel": {"rules": [{"match": "S", "level": "C3"}], "default": "C1"}}
        config, problems = parse_config({"imageCatalogs": [entry], "classification": CODED})
        assert problems == [] and config.image_catalogs[0].words.value_of({"CLS": "s"}.get) == "C3"


def external_rows(*dicts, points=None):
    from mikage.tests.test_record_import import rows

    return rows(*dicts, points=points or [(139.7, 35.6)] * len(dicts))


class TestSql:
    """データ分析・ミカゲと話す: the column is read by the levels' names, and the server is not asked about it."""
    CATALOG = "https://example.com/arcgis/rest/services/Images/FeatureServer/0"

    def server(self, *values):
        fake = FakeEsri()
        layer = fake.add_layer(self.CATALOG, FakeLayer({"IMG_ID": "esriFieldTypeString", "SECURITY_LEVEL": "esriFieldTypeString"}))
        for i, v in enumerate(values):
            layer.add({"IMG_ID": f"i{i}", "SECURITY_LEVEL": v})
        return fake

    def ask(self, sql, fake, **words):
        table = Table(name="TBL_IMAGE_CATALOG", title="画像カタログ", source="esri", kind="catalog", url=self.CATALOG,
                      roles={"id": "IMG_ID", "securityLevel": "SECURITY_LEVEL"}, **words)
        asked = []
        found = fake.found
        fake.found = lambda layer, form: (asked.append(form.get("where") or ""), found(layer, form))[1]
        client = EsriClient(fake)
        reading = analysis_plan.prepare_reads(client, [(table, None)], sql, {}, {}, False)
        db = Database()
        for r in analysis_plan.read_tables(client, reading, {}, 1000):
            db.add(r.table.name, r.columns, r.rows)
        return db.run(sql).rows, [w for w in asked if "SECURITY_LEVEL" in w]

    def test_codes_and_names_count_as_one(self, coded):
        analysis_cache.clear()
        fake = self.server("C3", THREE, TWO, "C2", None, "Level 2")
        rows, sent = self.ask("SELECT SECURITY_LEVEL, COUNT(*) FROM TBL_IMAGE_CATALOG GROUP BY 1 ORDER BY 1", fake)
        assert dict(rows) == {None: 1, TWO: 2, THREE: 2, "Level 2": 1}, "the English is not read back"
        rows, sent = self.ask(f"SELECT IMG_ID FROM TBL_IMAGE_CATALOG WHERE SECURITY_LEVEL = '{THREE}'", fake)
        assert [r[0] for r in rows] == ["i0", "i1"] and sent == [], "asked of the server, the row of the code would be left out"

    def test_a_catalog_with_its_own_words(self, levels):
        analysis_cache.clear()
        words = cl.Words("SECURITY_LEVEL", rules=(cl.Rule("SECURITY_LEVEL", "S", THREE), cl.Rule("SECURITY_LEVEL", "U", ONE)))
        rows, sent = self.ask("SELECT SECURITY_LEVEL FROM TBL_IMAGE_CATALOG ORDER BY IMG_ID", self.server("S", "u", TWO), level_words=words)
        assert [r[0] for r in rows] == [THREE, ONE, TWO] and sent == []

    def test_names_as_they_are_are_still_asked_of_the_server(self, levels):
        analysis_cache.clear()
        rows, sent = self.ask(f"SELECT IMG_ID FROM TBL_IMAGE_CATALOG WHERE SECURITY_LEVEL = '{THREE}'", self.server(THREE, TWO))
        assert [r[0] for r in rows] == ["i0"] and len(sent) >= 1
