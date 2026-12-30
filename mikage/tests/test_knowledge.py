"""
ナレッジ's desk (core/knowledge, tsudo 2026-12-30: the design approved, 段階 1・2) against the Esri stand-in with the settings file it
writes, several people at once, and its addresses (mikage/input/knowledge/…).
"""
from __future__ import annotations

import base64
import threading
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer

import pytest

from mikage.core import classification
from mikage.core.analysis_server import PlainRowFiles, _ask_directly
from mikage.core.config import load_jsonc, parse_config
from mikage.core.dash_inputs import Inputs
from mikage.core.dash_inputs.plain import PlainInputEnv
from mikage.core.dash_views.common import Picture
from mikage.core.knowledge.api import citation, cited, Classes, fitting, KnowledgeDesk, KnowledgeError, rules, span_of
from mikage.core.obs.api import Taxon
from mikage.core.obs.former_names import FormerNames, MemberPair, NamePair
from mikage.core.obs.taxonomy import default_class_id, Member
from mikage.core.training import sample
from mikage.core.training import server as mock_esri

DAY = 86_400_000
NOW = int(datetime(2026, 12, 30, tzinfo=timezone.utc).timestamp() * 1000)
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
CONTAINER, CARGO, SUPPORT = (["船舶", "貨物船", "コンテナ船"], ["船舶", "貨物船"], ["船舶", "支援船", "〇〇級"])


def link(path: list[str]) -> dict:
    return {"kind": "CLASS", "id": default_class_id(path)}


class World:
    """The stand-in, a clock that moves by hand, and the desks of the people."""

    def __init__(self, config: dict):
        self.config, self.time = config, NOW
        self.env = PlainInputEnv(lambda: {"config": config}, _ask_directly, None, row_files=PlainRowFiles())

    def now(self) -> int:
        self.time += 1000
        return self.time

    def desk(self, user: str = "suzuki", manager: bool = False) -> KnowledgeDesk:
        # (A request each: what was read together is thrown away, so that others' writes are seen.)
        return KnowledgeDesk(self.env.client(), parse_config(self.config)[0], user, manager, PlainRowFiles(), {}, self.now)

    def write(self, user: str = "suzuki", manager: bool = False, **values) -> dict:
        given = {"kind": "IDENTIFY", "title": "題名", "summary": "要点", "body": "## 見る所\n\n本文", "links": [link(CONTAINER)], "reviewMonths": 0, "base": 0, **values}
        return self.desk(user, manager).save(given)


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("USERNAME", "tester")
    store = mock_esri.Store(str(tmp_path / "mock.sqlite"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), mock_esri.make_handler(mock_esri.Service(store, log=lambda *_: None), str(tmp_path), quiet=True))
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    mock_esri.load_services(store, sample.services(str(tmp_path), base))
    path = str(tmp_path / "config.mock.jsonc")
    sample.write_config(path, base, str(tmp_path))
    with open(path, encoding="utf-8") as f:
        config = load_jsonc(f.read())
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield World(config)
    classification.use(None)
    httpd.shutdown()
    httpd.server_close()


# ---- writing and its versions ------------------------------------------------------------------------


def test_anyone_writes_how_to_tell_and_it_is_published_at_once(world):
    home = world.desk().home()
    assert [k["id"] for k in home["kinds"]] == ["IDENTIFY", "METHOD", "CLASS_RULE", "WORK_RULE"] and home["attachments"] and not home["manager"]
    assert {"id": default_class_id(CONTAINER), "path": CONTAINER, "aliases": [], "members": []} in home["classes"]
    answer = world.write(id="KN-ABCDEFGH", note="書き始め")
    assert (answer["state"], answer["article"], answer["revision"], len(answer["wrote"])) == ("PUBLISHED", "KN-ABCDEFGH", 1, 3)
    # Another goes on from it; the versions stay, with their texts.
    world.write("sato", id="KN-ABCDEFGH", base=1, body="直した < 本文", links=[link(CONTAINER), link(SUPPORT)], note="直し")
    whole = world.desk().article({"id": "KN-ABCDEFGH"})
    a = whole["article"]
    assert (a["revision"], a["firstBy"], a["by"], a["body"]) == (2, "suzuki", "sato", "直した ＜ 本文")
    assert [x["name"] for x in a["links"]] == ["船舶 > 貨物船 > コンテナ船", "船舶 > 支援船 > 〇〇級"]
    assert [(r["revision"], r["by"], r["note"]) for r in whole["revisions"]] == [(2, "sato", "直し"), (1, "suzuki", "書き始め")]
    assert world.desk().revision({"article": "KN-ABCDEFGH", "revision": "1"})["body"] == "## 見る所\n\n本文"
    # A link taken off goes.
    world.write(id="KN-ABCDEFGH", base=2, links=[link(SUPPORT)])
    assert [x["name"] for x in world.desk().article({"id": "KN-ABCDEFGH"})["article"]["links"]] == ["船舶 > 支援船 > 〇〇級"]


def test_the_later_of_two_is_told_and_nothing_is_lost(world):
    world.write(id="KN-ABCDEFGH")
    world.write("sato", id="KN-ABCDEFGH", base=1, body="佐藤の直し", note="佐藤")
    answer = world.write("suzuki", id="KN-ABCDEFGH", base=1, body="鈴木の直し")
    assert {k: answer["conflict"][k] for k in ("revision", "by", "note")} == {"revision": 2, "by": "sato", "note": "佐藤"} and answer["wrote"] == []
    assert world.desk().article({"id": "KN-ABCDEFGH"})["article"]["body"] == "佐藤の直し"
    assert world.write("suzuki", id="KN-ABCDEFGH", base=1, body="鈴木の直し", over=True)["revision"] == 3
    assert world.desk().revision({"article": "KN-ABCDEFGH", "revision": 2})["body"] == "佐藤の直し"
    # The same save sent once more (its answer was lost) is that version, not a new one.
    assert world.write("suzuki", id="KN-ABCDEFGH", base=2, body="鈴木の直し")["revision"] == 3


def test_a_draft_is_one_s_own_until_it_is_published(world):
    draft = {"kind": "IDENTIFY", "title": "", "body": "書きかけ", "links": []}
    made = world.desk().draft(draft)
    i = made["article"]
    assert world.desk().draft({**draft, "id": i, "title": "題名"})["draft"] == made["draft"]
    mine = world.desk().list()["mine"]
    assert [(r["article"], r["state"], r["title"]) for r in mine] == [(i, "DRAFT", "題名")]
    assert world.desk().article({"id": i})["mine"]["body"] == "書きかけ"
    # Nobody else sees it, and a text is needed to publish it.
    assert world.desk("sato").list()["mine"] == [] and i not in {a["id"] for a in world.desk("sato").list()["articles"]}
    with pytest.raises(KnowledgeError, match="記事なし"):
        world.desk("sato").article({"id": i})
    with pytest.raises(KnowledgeError, match="書いた人と管理人だけ"):
        world.desk("sato").revision({"id": made["draft"]})
    with pytest.raises(KnowledgeError, match="題名"):
        world.write(id=i, title=" ")
    world.write(id=i, title="公開")
    whole = world.desk().article({"id": i})
    assert whole["mine"] is None and len(whole["revisions"]) == 1
    world.desk().draft({**draft, "id": i, "base": 1})
    world.desk().discard({"id": i})
    assert world.desk().list()["mine"] == []


# ---- rules and their 管理人 ---------------------------------------------------------------------------


def test_a_rule_waits_for_a_manager(world):
    answer = world.write(id="KN-RULERULE", kind="CLASS_RULE", title="足し方", reviewMonths=12, note="基準の案")
    assert (answer["state"], answer["revision"]) == ("WAITING", 0)
    assert world.write(id="KN-RULERULE", kind="CLASS_RULE", title="足し方", reviewMonths=12)["state"] == "WAITING"  # (sent again)
    assert "KN-RULERULE" not in {a["id"] for a in world.desk("sato").list()["articles"]} and world.desk("sato").list()["waiting"] == []
    waiting = world.desk("boss", True).list()["waiting"]
    assert [w["article"] for w in waiting] == ["KN-RULERULE"]
    assert [(n["kind"], n["title"], n["by"], n["text"]) for n in world.desk("boss", True).notices()["items"]] == [("WAITING", "足し方", "suzuki", "承認待ち: 基準の案")]
    with pytest.raises(KnowledgeError, match="管理人"):
        world.desk("sato").decide({"id": waiting[0]["id"], "action": "approve"})
    with pytest.raises(KnowledgeError, match="理由"):
        world.desk("boss", True).decide({"id": waiting[0]["id"], "action": "return"})
    with pytest.raises(KnowledgeError, match="承認待ち"):
        world.desk().draft({"id": "KN-RULERULE", "kind": "CLASS_RULE"})
    world.desk("boss", True).decide({"id": waiting[0]["id"], "action": "return", "note": "例が要る"})
    back = world.desk().article({"id": "KN-RULERULE"})["mine"]
    assert (back["state"], back["decidedBy"], back["decidedNote"], back["body"]) == ("RETURNED", "boss", "例が要る", "## 見る所\n\n本文")
    assert [(n["kind"], n["text"]) for n in world.desk().notices()["items"]] == [("RETURNED", "差し戻し: 例が要る")]
    # Written further, its reason stays in sight; sent again and approved it is published as the writer's.
    world.desk().draft({"id": "KN-RULERULE", "kind": "CLASS_RULE", "title": "足し方", "body": "例つき"})
    assert world.desk().article({"id": "KN-RULERULE"})["mine"]["decidedNote"] == "例が要る"
    world.write(id="KN-RULERULE", kind="CLASS_RULE", title="足し方", body="例つき", reviewMonths=12)
    again = world.desk("boss", True).list()["waiting"][0]
    assert world.desk("boss", True).decide({"id": again["id"], "action": "approve"})["state"] == "PUBLISHED"
    a = world.desk().article({"id": "KN-RULERULE"})
    assert (a["article"]["by"], a["article"]["manager"], a["article"]["body"], a["revisions"][0]["decidedBy"]) == ("suzuki", "boss", "例つき", "boss")
    assert [n["kind"] for n in world.desk().notices()["items"]] == ["APPROVED"]
    # The article's own 管理人 publishes at once, without the 担当; a rule made something else waits as well.
    world.desk("boss").set_manager({"id": "KN-RULERULE", "user": "tester"})
    assert world.write("tester", id="KN-RULERULE", kind="CLASS_RULE", base=1)["state"] == "PUBLISHED"
    assert world.write("suzuki", id="KN-RULERULE", kind="IDENTIFY", base=2)["state"] == "WAITING"
    world.desk("suzuki").withdraw({"id": "KN-RULERULE"})
    assert world.desk("suzuki").article({"id": "KN-RULERULE"})["mine"]["state"] == "DRAFT"


def test_an_approval_of_what_was_written_from_an_older_version_is_told(world):
    world.write("boss", True, id="KN-RULERULE", kind="WORK_RULE")
    world.write(id="KN-RULERULE", kind="WORK_RULE", base=1, body="鈴木の案")
    world.write("boss", True, id="KN-RULERULE", kind="WORK_RULE", base=1, body="管理人の直し")
    row = world.desk("boss", True).list()["waiting"][0]
    assert world.desk("boss", True).decide({"id": row["id"], "action": "approve"})["conflict"]["revision"] == 2
    assert world.desk("boss", True).decide({"id": row["id"], "action": "approve", "over": True})["revision"] == 3


def test_reviews_come_round_and_an_article_can_be_put_away(world):
    world.write("boss", True, id="KN-RULERULE", kind="WORK_RULE", reviewMonths=3)
    assert world.desk("boss", True).notices()["items"] == []
    world.time += 100 * DAY
    assert [(n["kind"], n["article"]) for n in world.desk("boss").notices()["items"]] == [("REVIEW", "KN-RULERULE")]
    with pytest.raises(KnowledgeError, match="管理人"):
        world.desk("sato").checked({"id": "KN-RULERULE"})
    assert world.desk("boss").checked({"id": "KN-RULERULE"})["reviewAt"] > world.time + 80 * DAY
    assert world.desk("boss").notices()["items"] == []
    with pytest.raises(KnowledgeError, match="管理人だけ"):
        world.desk("sato").archive({"id": "KN-RULERULE", "archived": True})
    world.write(id="KN-ABCDEFGH")
    with pytest.raises(KnowledgeError, match="最初に書いた人"):
        world.desk("sato").archive({"id": "KN-ABCDEFGH", "archived": True})
    world.desk("suzuki").archive({"id": "KN-ABCDEFGH", "archived": True})
    assert "KN-ABCDEFGH" not in {a["id"] for a in world.desk().fitting({"kind": ["船舶 > 貨物船 > コンテナ船"]})["articles"]}
    with pytest.raises(KnowledgeError, match="しまった記事"):
        world.write(id="KN-ABCDEFGH", base=1)
    world.desk("suzuki").archive({"id": "KN-ABCDEFGH", "archived": False})
    assert world.write(id="KN-ABCDEFGH", base=1, body="もう一度")["revision"] == 2


# ---- which to read ------------------------------------------------------------------------------------


def test_the_nearest_article_comes_first_and_the_one_comparing_the_candidates_before_all(world):
    one = world.desk().fitting({"kind": ["船舶 > 支援船 > 〇〇級"]})["articles"]
    assert [(a["id"], a["why"]) for a in one] == [("KN-SAMPLE02", "CLASS"), ("KN-SAMPLE03", "ABOVE"), ("KN-SAMPLE04", "ABOVE")] and one[0]["body"]
    two = world.desk().fitting({"kind": ["船舶 > 貨物船 > コンテナ船", "船舶 > 貨物船"]})["articles"]
    assert (two[0]["id"], two[0]["why"]) == ("KN-SAMPLE01", "BOTH")
    assert world.desk().fitting({"kind": ["車両"]})["articles"] == []
    # An individual's own comes before its class's.
    member = next(m for c in world.desk().home()["classes"] for m in c["members"] if m["name"] == "△△")
    world.write(id="KN-ABCDEFGH", links=[{"kind": "MEMBER", "id": member["id"]}])
    found = world.desk().fitting({"kind": ["船舶 > 支援船 > 〇〇級"], "member": member["id"]})["articles"]
    assert (found[0]["id"], found[0]["why"], found[0]["about"]) == ("KN-ABCDEFGH", "MEMBER", "△△")
    specs = world.desk().article({"id": "KN-ABCDEFGH"})["specs"]
    assert {"name": "拠点", "text": "横須賀"} in specs[0]["specs"]
    # The same for what an article not saved yet is about to be linked to.
    asked = Inputs(world.env).handle("GET", "/knowledge/specs", {"links": [f"MEMBER:{member['id']}", "CLASS:なし", "何か"]}, None)
    assert asked == (200, {"specs": specs}) and world.desk().specs({}) == {"specs": []}


def test_an_article_left_with_a_class_or_an_individual_merged_since_is_still_found():
    taxa = [Taxon(["船舶"], id="s"), Taxon(["船舶", "貨物船"], id="c", members=["第一丸"], member_info={"第一丸": Member("第一丸", id="m1")})]
    classes = Classes(taxa, former=FormerNames([(NamePair("船舶 > 貨物", "船舶 > 貨物船", "old", "c"),), (MemberPair("m2", "m1", ("第二丸",), "船舶 > 貨物"),)]))
    links = [{"kind": "CLASS", "id": "old", "name": "船舶 > 貨物"}, {"kind": "MEMBER", "id": "m2", "name": "第二丸"}]
    articles = [{"id": f"KN-{n}", "kind": "IDENTIFY", "links": [x]} for n, x in enumerate(links)]
    assert [(x["article"], x["why"]) for x in fitting(articles, classes, ["船舶 > 貨物船"], "m1")] == [("KN-1", "MEMBER"), ("KN-0", "CLASS")]
    assert classes.link(links[1]) == {"kind": "MEMBER", "id": "m2", "name": "第一丸", "of": "船舶 > 貨物船"} and classes.class_of(links[1]) == "c"


def test_the_classes_recorded_without_an_article_are_listed(world):
    found = world.desk().uncovered()["classes"]
    paths = [" > ".join(c["path"]) for c in found]
    assert paths and "船舶 > 支援船 > 〇〇級" not in paths and "船舶" not in paths
    assert [c["count"] for c in found] == sorted((c["count"] for c in found), reverse=True)
    world.write(links=[{"kind": "CLASS", "id": found[0]["id"]}])
    assert found[0]["id"] not in {c["id"] for c in world.desk().uncovered()["classes"]}


# ---- pictures -----------------------------------------------------------------------------------------


def test_a_picture_is_kept_with_the_article_and_raises_its_level(world):
    world.config["classification"] = {"levels": ["公開", "部内限り", "取扱注意"], "default": "公開"}
    classification.use(parse_config(world.config)[0].classification)
    added = world.desk().figure_add({"article": "KN-ABCDEFGH", "id": "KF-ABCDEFGH", "name": "船尾.jpeg", "data": base64.b64encode(PNG).decode(), "level": "取扱注意"})["figure"]
    assert (added["id"], added["file"], added["level"]) == ("KF-ABCDEFGH", "船尾.png", "取扱注意")
    again = world.desk().figure_add({"article": "KN-ABCDEFGH", "id": "KF-ABCDEFGH", "name": "船尾.jpeg", "bytes": PNG})  # (its answer was lost)
    assert again["figure"]["id"] == "KF-ABCDEFGH" and again["wrote"] == []
    answer = world.write(id="KN-ABCDEFGH", body="![船尾の写真](figure:KF-ABCDEFGH)", level="公開")
    assert "取扱注意" in answer["note"] and world.desk().article({"id": "KN-ABCDEFGH"})["article"]["level"] == "取扱注意"
    assert [f["id"] for f in world.desk("sato").article({"id": "KN-ABCDEFGH"})["figures"]] == ["KF-ABCDEFGH"]
    assert base64.b64decode(world.desk("sato").figure({"id": "KF-ABCDEFGH"})["data"]) == PNG
    with pytest.raises(KnowledgeError, match="PNG"):
        world.desk().figure_add({"article": "KN-ABCDEFGH", "name": "x.png", "bytes": b"<svg/>"})
    with pytest.raises(KnowledgeError, match="写真なし"):
        world.desk().figure({"id": "KF-NONE"})


# ---- the page's addresses -----------------------------------------------------------------------------


# ---- QGIS's side -------------------------------------------------------------------------------------


def test_an_article_is_read_with_its_pictures_until_it_is_not_there(world):
    desk = world.desk()
    assert desk.read({"id": "KN-SAMPLE01"})["article"]["body"].startswith("## 見る所") and desk.read({"id": "KN-SAMPLE01"})["figures"] == []
    # One published after the articles were read is found; a draft is not told of.
    world.write("suzuki", id="KN-NEWNEW01")
    assert desk.read({"id": "KN-NEWNEW01"})["article"]["title"] == "題名"
    world.desk("suzuki").draft({"id": "KN-DRAFT001", "kind": "IDENTIFY", "title": "書きかけ", "body": "", "links": [], "base": 0})
    for missing in ("KN-DRAFT001", "KN-NOTHERE1", ""):
        with pytest.raises(KnowledgeError, match="記事なし"):
            desk.read({"id": missing})


def test_a_rule_takes_an_example_from_a_manager_only(world):
    index = {a["id"]: a for a in world.desk().index()}
    rule = next(a for a in index.values() if a["kind"] == "CLASS_RULE")
    assert world.desk().takes_example(index["KN-SAMPLE01"]) and not world.desk().takes_example(rule) and world.desk(manager=True).takes_example(rule)
    assert not world.desk(manager=True).takes_example({**rule, "archived": True})


def test_the_rules_for_a_class_then_those_about_none(world):
    world.write("boss", True, id="KN-RULEALL1", kind="CLASS_RULE", title="どの分類にも", links=[])
    world.write("boss", True, id="KN-RULECAR1", kind="CLASS_RULE", title="車両の決まり", links=[link(["車両"])])
    index, classes = world.desk().index(), world.desk().classes()
    titles = {a["id"]: a["title"] for a in index}
    told = lambda kind: [(titles[r["article"]], r["why"]) for r in rules(index, classes, kind)]  # noqa: E731
    assert told(" > ".join(CONTAINER)) == [("分類を足すときの決まり", "ABOVE"), ("どの分類にも", "")]
    assert told("車両") == [("車両の決まり", "CLASS"), ("どの分類にも", "")]
    # No class chosen: every one, those about none first.
    assert [t for t, _why in told("")][0] == "どの分類にも" and len(told("")) == 3


def test_the_sizes_of_what_is_compared_side_by_side():
    paths = (["船舶", "甲"], ["船舶", "乙"], ["船舶", "丙"])
    specs = ({"全長": "200", "総トン数": "3000"}, {"全長": "120", "幅": "20"}, {})
    classes = Classes([Taxon(p, specs=s, id=default_class_id(p)) for p, s in zip(paths, specs)], [])
    links = [classes.link(link(p)) for p in paths]
    assert classes.compared(links) == {"names": ["甲", "乙"], "rows": [("全長", ["200", "120"])]}
    assert classes.compared(links[:1]) == {"names": ["甲"], "rows": [("全長", ["200"]), ("総トン数", ["3000"])]}
    assert classes.compared(links[2:]) == {"names": [], "rows": []}


def test_an_article_named_in_a_word_is_found_again():
    said = f"向きが逆。{citation('SAR の要領', 'KN-7Q3KD9XM')} と {citation('コンテナ船', 'KN-SAMPLE01')}、もう一度 KN-7Q3KD9XM"
    assert said.startswith("向きが逆。SAR の要領（KN-7Q3KD9XM）") and cited(said) == ["KN-7Q3KD9XM", "KN-SAMPLE01"]
    assert cited("") == [] and cited("XKN-7Q3KD9XM KN-ab") == []


def test_how_wide_a_records_picture_is():
    assert [span_of(x) for x in (None, 0, 10, 200, 5000)] == [250, 250, 60, 440, 3000]


class Views:
    """The 表示の窓口 that cuts any record's picture."""

    def __init__(self):
        self.asked: list[tuple] = []

    def handle(self, method, path, query, body):
        self.asked.append((method, path, query))
        return 200, Picture(PNG)


def test_an_example_is_taken_from_a_record_through_the_window(world):
    world.env.dash_views = views = Views()
    inputs = Inputs(world.env)
    status, found = inputs.handle("GET", "/knowledge/records", {"kind": ["船舶"]}, None)
    assert status == 200 and found["records"], found
    record = found["records"][0]
    status, answer = inputs.handle("POST", "/knowledge/example", {}, {"article": "KN-SAMPLE02", "obs": record["id"], "caption": "船尾の [甲板]"})
    assert status == 200 and answer["state"] == "PUBLISHED" and answer["revision"] == 2, answer
    figure = answer["figure"]
    assert (figure["obs"], figure["image"], figure["kind"], figure["satellite"]) == (record["id"], record["image"], record["kind"], "OPT-X1") and figure["sensorType"] == "光学"
    assert views.asked[0][1] == "/obs_flow/chip" and views.asked[0][2]["image"] == [record["image"]]
    status, whole = inputs.handle("GET", "/knowledge/article", {"id": ["KN-SAMPLE02"]}, None)
    assert whole["article"]["body"].endswith(f"## 実例\n\n![船尾の \\[甲板\\]](figure:{figure['id']})") and whole["revisions"][0]["note"] == "実例を追加"
    assert ("knowledge", []) in world.env.changes
    status, two = inputs.handle("GET", "/knowledge/for", {"kind": ["船舶 > 貨物船 > コンテナ船", "船舶 > 貨物船"]}, None)
    assert two["articles"][0]["why"] == "BOTH"
    status, refused = inputs.handle("GET", "/knowledge/article", {"id": ["KN-NONE"]}, None)
    assert status == 400 and "記事なし" in refused["error"]["message"]


def test_the_roles_say_who_approves(world):
    world.env.roles = ["OBSERVER"]
    inputs = Inputs(world.env)
    assert inputs.handle("GET", "/knowledge/home", {}, None)[1]["manager"] is False
    world.env.roles = ["ADMIN"]
    assert inputs.handle("GET", "/knowledge/home", {}, None)[1]["manager"] is True
