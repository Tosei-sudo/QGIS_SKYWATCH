"""
データ管理 (core/data_manage, tsudo 2026-12-30: the design approved, 段階 1 分類の統合) through its addresses against the Esri stand-in with
the settings file it writes: what is counted, written, gone on with after a break at any step, and taken back.
"""
from __future__ import annotations

import json
import threading
from http.server import ThreadingHTTPServer

import pytest

from mikage.core import classification
from mikage.core.analysis_server import PlainRowFiles, _ask_directly
from mikage.core.config import load_jsonc, parse_config
from mikage.core.dash_inputs import Inputs
from mikage.core.dash_inputs.plain import PlainInputEnv
from mikage.core.data_manage import desk as desk_module, job
from mikage.core.knowledge.api import KnowledgeDesk
from mikage.core.obs.api import load_rules
from mikage.core.obs.candidates import KindCandidate
from mikage.core.obs.model import Observation
from mikage.core.obs.stores import EsriObservationStore, EsriTaxonomyStore
from mikage.core.obs.taxonomy import Member, Taxon, kind_of
from mikage.core.training import sample
from mikage.core.training import server as mock_esri
from mikage.core.training.table_columns import COLUMNS

CARGO, CARGO_SHIP, OLD_BOX, BOX, RORO, SUPPORT = (
    ["船舶", "貨物"], ["船舶", "貨物船"], ["船舶", "貨物", "コンテナ船"], ["船舶", "貨物船", "コンテナ船"], ["船舶", "貨物", "RORO船"], ["船舶", "支援船"])
IDS = {kind_of(p): f"class-{n}" for n, p in enumerate((CARGO, OLD_BOX, RORO))}


def record(i: str, path: list[str], class_id: str = "", **more) -> Observation:
    return Observation(**{**dict(id=i, image_id="IMG-1", image_name="IMG-1", image_time=1_798_000_000_000, object_id=f"thing-{i}", object_name=path[-1], kind=kind_of(path),
                       activity="", present=True, note="", lon=139.7, lat=35.3, created_at=1, updated_at=1, class_id=class_id), **more})


class World:
    """The stand-in with a class 船舶 > 貨物 beside 船舶 > 貨物船, and what names it."""

    def __init__(self, config: dict):
        self.config = config
        self.parsed = parse_config(config)[0]
        self.env = PlainInputEnv(lambda: {"config": config}, _ask_directly, None, row_files=PlainRowFiles())
        self.client = self.env.client()
        self.inputs = Inputs(self.env)
        s = self.parsed.observation_stores[0]
        self.store = EsriObservationStore(s, self.client)
        self.urls = {
            "records": s.url, "classes": s.taxonomy_table.url, "members": s.taxonomy_table.members.url, "rules": self.parsed.alert_reports.rules.url,
            "references": self.parsed.reference_info.layer.url, "knowledge": self.parsed.knowledge.tables["links"].url,
            "figures": self.parsed.knowledge.tables["figures"].url, "drafts": self.parsed.knowledge.tables["revisions"].url, "orgs": self.parsed.organizations.links.url,
            "exercises": self.parsed.training.exercises.exercises, "answers": self.parsed.training.exercises.answers, "glossary": self.parsed.glossary.url}
        self.fill()

    def taxonomy(self) -> EsriTaxonomyStore:
        return EsriTaxonomyStore(self.parsed.observation_stores[0].taxonomy_table, self.client, "分類の表")

    def taxa(self) -> dict[str, Taxon]:
        return {kind_of(t.path): t for t in self.taxonomy().load()}

    def rows(self, name: str) -> list[dict]:
        return [f["attributes"] for f in self.client.query_all(self.urls[name], "1=1", geometry=False)]

    def add(self, name: str, **attributes) -> None:
        self.client.apply_edits(self.urls[name], adds=[{"attributes": attributes}])

    def fill(self) -> None:
        store = self.taxonomy()
        taxa = store.load()
        self.ids = {**{kind_of(t.path): t.id for t in taxa}, **IDS}
        ship = next(t for t in taxa if t.path == CARGO_SHIP)
        ship.activities, ship.members = ["航行", "停泊"], ["第一丸"]
        ship.member_info = {"第一丸": Member("第一丸", id="member-ship")}
        store.save([*taxa, Taxon(CARGO, id=IDS["船舶 > 貨物"], activities=["航行", "荷役"], members=["第一丸", "第二丸"], specs={"別名": "カーゴ"},
                                 member_info={"第一丸": Member("第一丸", id="member-1"), "第二丸": Member("第二丸", id="member-2")}),
                    Taxon(OLD_BOX, id=IDS[kind_of(OLD_BOX)]), Taxon(RORO, id=IDS[kind_of(RORO)])])
        old, box, support = IDS["船舶 > 貨物"], self.ids[kind_of(BOX)], self.ids[kind_of(SUPPORT)]
        self.store.save([
            record("a1", CARGO, old, review_state="CONFIRMED", read_kind="船舶 > 貨物"), record("a2", CARGO), record("a3", OLD_BOX, IDS[kind_of(OLD_BOX)]),
            record("a4", RORO, IDS[kind_of(RORO)]), record("a5", CARGO, old, member_id="member-1", object_name="第一丸"),
            record("a6", CARGO, old, member_id="member-2", object_name="第二丸"), record("a7", CARGO, old, deleted_at=2),
            record("b1", BOX, box), record("b2", SUPPORT, support, object_name="貨物"),
            record("c1", ["船舶"], self.ids["船舶"], candidates=(KindCandidate("船舶 > 貨物", old), KindCandidate("船舶 > 貨物船", self.ids["船舶 > 貨物船"]))),
            record("c2", ["船舶"], self.ids["船舶"], candidates=(KindCandidate("船舶 > 貨物", old), KindCandidate("船舶 > 支援船", support))),
        ])
        self.add("rules", KIND="船舶 > 貨物", ACTIVITIES="*", ACTIVE=1)
        self.add("references", INFO_ID="RI-1", TITLE="参考", KIND="船舶 > 貨物 > RORO船")
        self.add("knowledge", LINK_ID="KL-1", KNOWLEDGE_ID="KN-1", TARGET_KIND="CLASS", TARGET_ID=old, TARGET_NAME="船舶 > 貨物")
        self.add("knowledge", LINK_ID="KL-2", KNOWLEDGE_ID="KN-1", TARGET_KIND="MEMBER", TARGET_ID="member-1", TARGET_NAME="第一丸")
        self.add("figures", FIGURE_ID="KF-1", KNOWLEDGE_ID="KN-1", KIND="船舶 > 貨物")
        self.add("drafts", REVISION_ID="KR-1", KNOWLEDGE_ID="KN-1", REVISION=2, STATE="DRAFT", TITLE="書きかけ",
                 LINKS=json.dumps([{"kind": "CLASS", "id": old, "name": "船舶 > 貨物"}, {"kind": "CLASS", "id": self.ids["船舶 > 貨物船"], "name": "船舶 > 貨物船"}]).replace(">", "\\u003e"))
        self.add("orgs", LINK_ID="OL-1", ORG_ID="ORG-1", ITEM_TYPE="class", ITEM_ID=old, ITEM_LABEL="船舶 > 貨物")
        self.add("answers", ANSWER_ID="TA-1", EXERCISE_ID="TX-1", KIND="船舶 > 貨物")
        self.add("exercises", EXERCISE_ID="TX-1", TITLE="問題", TARGET_KINDS="船舶 > 貨物; 船舶 > 貨物船; 航空機")

    # ---- the page ----

    def get(self, name: str, **query) -> dict:
        return self.answer(self.inputs.handle("GET", f"/data_manage/{name}", {k: [v] for k, v in query.items()}, None))

    def post(self, name: str, **body) -> dict:
        return self.answer(self.inputs.handle("POST", f"/data_manage/{name}", {}, body))

    @staticmethod
    def answer(answer: tuple) -> dict:
        assert answer[0] == 200, answer[1]
        return answer[1]

    def refused(self, name: str, **body) -> str:
        status, answer = self.inputs.handle("POST", f"/data_manage/{name}", {}, body)
        assert status == 400, answer
        return answer["error"]["message"]

    def wait(self) -> str:
        """Until the work ends; why it stopped."""
        mine = self.inputs.kept["data_manage"]["job"]
        mine.thread.join(60)
        assert not mine.alive
        return mine.problem

    def merge(self, **more) -> str:
        ask = {"sources": [IDS["船舶 > 貨物"]], "target": self.ids["船舶 > 貨物船"], "reason": "同じ物", **more}
        shown = self.post("preview", **ask)["preview"]
        change = self.post("merge", **ask, expect=shown["expect"])["change"]
        return change["id"]

    def everything(self) -> dict:
        """All that names a class, as it is said (not when, nor in which row of the table)."""
        def said(name: str, key: str) -> dict:
            return {r[key]: {k: v for k, v in r.items() if k not in ("OBJECTID", "SORT_ORDER", "GLOBALID") and not k.startswith(("UPDATED_", "CREATED_"))}
                    for r in self.rows(name)}

        out = {name: said(name, "OBJECTID") for name in self.urls if name not in ("classes", "members", "records")}
        return {**out, "records": said("records", "OBS_ID"), "members": said("members", "MEMBER_ID"), "classes": said("classes", "PATH"),
                "order": [kind_of(t.path) for t in self.taxonomy().load()]}


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("USERNAME", "tester")
    store = mock_esri.Store(str(tmp_path / "mock.sqlite"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), mock_esri.make_handler(mock_esri.Service(store, log=lambda *_: None), str(tmp_path), quiet=True))
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    exercises = {"name": "Exercises", "layers": [{"id": n, "name": table, "fields": COLUMNS[table], "features": []} for n, table in enumerate(
        ("TBL_TRAINING_EXERCISE", "TBL_TRAINING_ANSWER", "TBL_TRAINING_RESULT"))]}
    mock_esri.load_services(store, {"services": [*sample.services(str(tmp_path), base)["services"], exercises]})
    path = str(tmp_path / "config.mock.jsonc")
    sample.write_config(path, base, str(tmp_path))
    with open(path, encoding="utf-8") as f:
        config = load_jsonc(f.read())
    config["training"] = {"exercises": {k: f"{base}/arcgis/rest/services/Exercises/FeatureServer/{n}" for n, k in enumerate(("exercises", "answers", "results"))}}
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield World(config)
    classification.use(None)
    httpd.shutdown()
    httpd.server_close()


def test_the_classes_are_listed_with_their_records(world):
    home = world.get("home")
    by = {kind_of(c["path"]): c for c in home["classes"]}
    assert (by["船舶 > 貨物"]["rows"], by["船舶 > 貨物"]["below"], by["船舶 > 貨物"]["members"], by["船舶 > 貨物"]["aliases"]) == (4, 6, 2, ["カーゴ"])
    assert by["船舶 > 貨物"]["last"] == 1_798_000_000_000 and by["船舶 > 貨物 > RORO船"]["below"] == 1
    assert home["why"] == "" and home["open"] is None and home["changes"] == []
    assert {"user", "name"} == set(home["people"][0]) and home["user"] == "tester"


def test_what_a_merge_writes_is_shown_first_then_written(world):
    ask = {"sources": [IDS["船舶 > 貨物"]], "target": world.ids["船舶 > 貨物船"]}
    shown = world.post("preview", **ask)["preview"]
    assert (shown["before"], shown["after"], shown["deleted"], shown["others"]) == (["船舶 > 貨物"], "船舶 > 貨物船", 1, None)
    assert {c["key"]: c["rows"] for c in shown["counts"]} == {
        "records": 10, "alertRules": 1, "knowledge": 2, "knowledgeDrafts": 1, "knowledgeFigures": 1, "references": 1, "organizations": 1, "exercises": 1, "answers": 1, "glossary": 0, "referenceLinks": 0}
    assert shown["below"] == {"joined": 1, "moved": 1} and shown["individuals"] == {"joined": 1, "moved": 1}
    assert [(c["label"], c["both"], c["chosen"], [o["text"] for o in c["options"]]) for c in shown["choices"]] == [
        ("活動", True, "both", ["航行、停泊", "航行、荷役"])]
    # Nothing was written yet.
    assert "船舶 > 貨物" in world.taxa() and world.get("changes")["changes"] == []
    change = world.post("merge", **ask, reason="同じ物", expect=shown["expect"])["change"]
    assert (change["state"], change["before"], change["after"], change["total"], change["by"]) == ("RUNNING", ["船舶 > 貨物"], "船舶 > 貨物船", 19, "tester")
    assert world.wait() == ""

    taxa = world.taxa()
    assert "船舶 > 貨物" not in taxa and {"船舶 > 貨物船 > RORO船", "船舶 > 貨物船 > コンテナ船"} <= set(taxa) and "船舶 > 貨物 > コンテナ船" not in taxa
    kept = taxa["船舶 > 貨物船"]
    assert (kept.activities, kept.members, kept.specs["別名"]) == (["航行", "停泊", "荷役"], ["第一丸", "第二丸"], "カーゴ、貨物")
    ship, box, roro = world.ids["船舶 > 貨物船"], world.ids[kind_of(BOX)], IDS[kind_of(RORO)]
    said = {m.id: (m.kind, m.class_id, m.object_name, m.member_id) for m in world.store.class_marks()}
    assert {k: said[k] for k in ("a1", "a2", "a3", "a4", "a5", "a6", "a7", "b1", "b2", "c1", "c2")} == {
        "a1": ("船舶 > 貨物船", ship, "貨物船", ""), "a2": ("船舶 > 貨物船", ship, "貨物船", ""), "a3": ("船舶 > 貨物船 > コンテナ船", box, "コンテナ船", ""),
        "a4": ("船舶 > 貨物船 > RORO船", roro, "RORO船", ""), "a5": ("船舶 > 貨物船", ship, "第一丸", "member-ship"),
        "a6": ("船舶 > 貨物船", ship, "第二丸", "member-2"), "a7": ("船舶 > 貨物船", ship, "貨物船", ""), "b1": ("船舶 > 貨物船 > コンテナ船", box, "コンテナ船", ""),
        "b2": ("船舶 > 支援船", world.ids[kind_of(SUPPORT)], "支援船", ""), "c1": ("船舶 > 貨物船", ship, "貨物船", ""), "c2": ("船舶", world.ids["船舶"], "船舶", "")}
    one = next(o for o in world.store.load() if o.id == "a1")
    assert (one.review_state, one.read_kind, one.updated_at) == ("CONFIRMED", "船舶 > 貨物船", 1)
    assert [r["KIND"] for r in world.rows("rules")][-1] == "船舶 > 貨物船"
    assert [r["KIND"] for r in world.rows("references") if r["INFO_ID"] == "RI-1"] == ["船舶 > 貨物船 > RORO船"]
    assert [(r["TARGET_ID"], r["TARGET_NAME"]) for r in world.rows("knowledge") if r["KNOWLEDGE_ID"] == "KN-1"] == [(ship, "船舶 > 貨物船"), ("member-ship", "第一丸")]
    assert [json.loads(r["LINKS"]) for r in world.rows("drafts") if r["REVISION_ID"] == "KR-1"] == [[{"kind": "CLASS", "id": ship, "name": "船舶 > 貨物船"}]]
    assert [r["ITEM_ID"] for r in world.rows("orgs") if r["LINK_ID"] == "OL-1"] == [ship]
    assert [r["TARGET_KINDS"] for r in world.rows("exercises") if r["EXERCISE_ID"] == "TX-1"] == ["船舶 > 貨物船; 航空機"]
    done = world.get("change", id=change["id"])["change"]
    assert (done["state"], done["rows"], done["total"], done["reason"], done["failed"], done["stay"]) == ("DONE", 19, 19, "同じ物", [], [])
    assert done["can"] == {"resume": False, "undo": True} and world.env.changes[-1] == ("data_manage", [])
    # What still comes in the former name is read as the class it became.
    assert world.env.book().reload() and world.env.book().settled_kind("船舶 > 貨物 > コンテナ船") == "船舶 > 貨物船 > コンテナ船"


def test_a_merge_is_taken_back(world):
    before = world.everything()
    change = world.merge()
    assert world.wait() == ""
    assert world.everything() != before
    world.post("undo", id=change)
    assert world.wait() == ""
    assert world.everything() == before
    done = world.get("change", id=change)["change"]
    assert (done["state"], done["undoneBy"], done["leftCount"]) == ("UNDONE", "tester", 0) and done["can"] == {"resume": False, "undo": False}
    assert world.refused("undo", id=change) == "元に戻し済み"


def test_what_was_changed_since_is_left_as_it_is(world):
    change = world.merge()
    world.wait()
    world.store.class_marks()
    world.store.relabel({"a2": {"kind": "船舶 > 支援船", "class_id": world.ids[kind_of(SUPPORT)], "object_name": "支援船"}})
    world.post("undo", id=change)
    assert world.wait() == ""
    said = {m.id: m.kind for m in world.store.class_marks()}
    assert (said["a1"], said["a2"]) == ("船舶 > 貨物", "船舶 > 支援船")
    done = world.get("change", id=change)["change"]
    assert [(x["id"], x["what"]) for x in done["left"]] == [("a2", "支援船")] and done["leftCount"] == 1


class Break(Exception):
    pass


def broken_at(monkeypatch, n: int) -> list[str]:
    """The next work stops at its `n`th step; the steps taken."""
    steps: list[str] = []
    made = desk_module.DataManageDesk._work

    def work(self, change):
        out = made(self, change)

        def step(name: str) -> None:
            steps.append(name)
            if len(steps) == n:
                raise Break(name)

        out.step = step
        return out

    monkeypatch.setattr(desk_module.DataManageDesk, "_work", work)
    return steps


@pytest.mark.parametrize("n", range(1, 17))
def test_a_merge_broken_off_at_any_step_is_gone_on_with_or_taken_back(world, monkeypatch, n):
    before = world.everything()
    monkeypatch.setattr(job, "CHUNK", 4)
    with monkeypatch.context() as m:
        steps = broken_at(m, n)
        change = world.merge()
        why = world.wait()
    if len(steps) < n:
        assert why == "" and n > 15, steps
        return
    half = world.get("changes")
    assert half["open"] == change and half["changes"][0]["can"] == {"resume": True, "undo": True} and half["changes"][0]["problem"]
    assert "途中の変更あり" in world.refused("merge", sources=[world.ids["船舶 > 貨物船"]], target=world.ids[kind_of(SUPPORT)])
    if n % 2:
        world.post("resume", id=change)
        assert world.wait() == ""
        assert world.get("change", id=change)["change"]["state"] == "DONE"
        assert not [k for k in world.taxa() if k.startswith("船舶 > 貨物 ") or k == "船舶 > 貨物"]
        assert not [m for m in world.store.class_marks() if m.kind.split(" > ")[1:2] == ["貨物"]]
    with monkeypatch.context() as m:  # Taken back, that broken off too.
        broken_at(m, 1 + n % 7)
        world.post("undo", id=change)
        why = world.wait()
    if why:
        assert world.get("change", id=change)["change"]["state"] == "UNDOING"
        world.post("resume", id=change)
        assert world.wait() == ""
    assert world.everything() == before


def test_another_count_than_was_shown_is_shown_again(world):
    ask = {"sources": [IDS["船舶 > 貨物"]], "target": world.ids["船舶 > 貨物船"]}
    shown = world.post("preview", **ask)["preview"]
    world.store.save([record("a9", CARGO)])
    answer = world.post("merge", **ask, expect=shown["expect"])
    assert answer["changed"] and answer["preview"]["counts"][0]["rows"] == 11 and world.get("changes")["changes"] == []


def test_a_table_that_is_read_only_is_left_and_told(world, monkeypatch):
    layer = world.client.layer(world.urls["rules"])
    monkeypatch.setitem(layer.raw, "capabilities", "Query")
    ask = {"sources": [IDS["船舶 > 貨物"]], "target": world.ids["船舶 > 貨物船"]}
    shown = world.post("preview", **ask)["preview"]
    rules = next(c for c in shown["counts"] if c["key"] == "alertRules")
    assert (rules["rows"], rules["writable"]) == (1, False) and rules["why"] and shown["total"] == 18
    world.post("merge", **ask, expect=shown["expect"])
    assert world.wait() == ""
    assert [r["KIND"] for r in world.rows("rules")][-1] == "船舶 > 貨物"


def test_a_thing_of_two_large_classes_goes_whole_when_asked(world):
    car = world.ids["車両"]
    world.store.save([record("v1", CARGO, IDS["船舶 > 貨物"], object_id="one"), record("v2", SUPPORT, world.ids[kind_of(SUPPORT)], object_id="one")])
    ask = {"sources": [IDS["船舶 > 貨物"]], "target": car}
    shown = world.post("preview", **ask)["preview"]
    assert shown["others"] == {"rows": 1, "names": ["支援船"]}
    whole = world.post("preview", **ask, together=True)["preview"]
    assert whole["total"] == shown["total"] + 1
    change = world.post("merge", **ask, together=True, expect=whole["expect"])["change"]["id"]
    assert world.wait() == ""
    assert {m.id: m.kind for m in world.store.class_marks() if m.id in ("v1", "v2")} == {"v1": "車両", "v2": "車両"}
    world.post("undo", id=change)
    assert world.wait() == ""
    assert {m.id: m.kind for m in world.store.class_marks() if m.id in ("v1", "v2")} == {"v1": "船舶 > 貨物", "v2": "船舶 > 支援船"}


def test_a_merge_into_what_was_merged_since_is_taken_back_last(world):
    first = world.merge()
    world.wait()
    shown = world.post("preview", sources=[world.ids["船舶 > 貨物船"]], target=world.ids[kind_of(SUPPORT)])["preview"]
    second = world.post("merge", sources=shown["sources"], target=shown["target"], expect=shown["expect"])["change"]["id"]
    assert world.wait() == ""
    assert "あとの統合を先に元に戻す" in world.refused("undo", id=first)
    for change in (second, first):
        world.post("undo", id=change)
        assert world.wait() == ""
    assert {m.id: m.kind for m in world.store.class_marks()}["a1"] == "船舶 > 貨物"


def test_only_the_administrators_are_answered(world):
    world.env.roles = ["OBSERVER"]
    status, answer = world.inputs.handle("GET", "/data_manage/home", {}, None)
    assert status == 400 and "管理者" in answer["error"]["message"]
    world.env.roles = ["ADMIN"]
    assert world.get("home")["user"] == "tester"


def test_a_condition_and_a_link_left_in_the_former_name_still_hold(world, monkeypatch):
    monkeypatch.setitem(world.client.layer(world.urls["rules"]).raw, "capabilities", "Query")
    monkeypatch.setitem(world.client.layer(world.urls["knowledge"]).raw, "capabilities", "Query")
    book = world.env.book()
    book.reload()
    rules = load_rules(world.client, world.parsed.alert_reports.rules, None, book.rule_now)
    assert [r.kind for r in rules][-1] == CARGO
    world.merge()
    assert world.wait() == ""
    book.reload_taxonomy()
    rules = load_rules(world.client, world.parsed.alert_reports.rules, None, book.rule_now)
    assert [r.kind for r in rules][-1] == CARGO_SHIP and ["船舶"] in [r.kind for r in rules]
    classes = KnowledgeDesk(world.client, world.parsed, "suzuki", False, PlainRowFiles(), {}).classes()
    link = {"kind": "CLASS", "id": IDS["船舶 > 貨物"], "name": "船舶 > 貨物"}
    assert classes.link(link)["name"] == "船舶 > 貨物船" and classes.class_of(link) == world.ids["船舶 > 貨物船"]


def test_a_class_renamed_in_qgis_is_listed_and_its_records_counted(world):
    book = world.env.book()
    book.reload()
    assert book.update_class(CARGO, name="カーゴ船") == ["船舶", "カーゴ船"]
    home = world.get("home")
    renamed = home["changes"][0]
    assert (renamed["kind"], renamed["state"], renamed["before"], renamed["after"]) == ("CLASS_RENAME", "DONE", ["船舶 > 貨物"], "船舶 > カーゴ船")
    assert renamed["can"] == {"resume": False, "undo": False} and "元に戻せるのは統合だけ" in world.refused("undo", id=renamed["id"])
    # One sent late, in the name of before: it is of the class now, and goes with it.
    world.store.save([record("late", CARGO)])
    assert next(c for c in world.get("home")["classes"] if c["path"] == ["船舶", "カーゴ船"])["rows"] == 5
    world.merge()
    assert world.wait() == ""
    assert {m.id: m.kind for m in world.store.class_marks()}["late"] == "船舶 > 貨物船"
