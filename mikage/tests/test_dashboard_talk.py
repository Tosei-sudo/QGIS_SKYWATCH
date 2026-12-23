"""
コメント and 変更履歴 of the dashboards (tsudo 2026-12-23, card 「4つとも作る」): TBL_DASHBOARD_COMMENT and
TBL_DASHBOARD_REVISION beside TBL_DASHBOARD, written by MIKAGE (core/dashboard_comments.py, core/dashboard_revisions.py).
"""
from __future__ import annotations

import json

import pytest

from mikage.core import dashboard_comments as talk
from mikage.core import dashboard_revisions as past
from mikage.core import dashboards as dash
from mikage.core.config import parse_config
from mikage.core.sources import EsriSource
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.test_dashboards import FIELDS, LAYOUT, MARKED, URL, Env, HtmlGuard

ROOT = URL[:-1]
S, N, D = "esriFieldTypeString", "esriFieldTypeInteger", "esriFieldTypeDate"
COMMENTS = {"COMMENT_ID": S, "DASHBOARD_ID": S, "PANEL_ID": S, "PANEL_TITLE": S, "PARENT_ID": S, "BODY": S, "VIEW_STATE": S,
            "AUTHOR_USER": S, "COMMENTED_AT": D, "RESOLVED_USER": S, "RESOLVED_AT": D}
REVISIONS = {"DASHBOARD_ID": S, "REVISION": N, "TITLE": S, "DESCRIPTION": S, "LAYOUT": S, "CHANGES": S, "SAVED_USER": S, "SAVED_AT": D,
             "APPROVED_BY": S}
STATE = {"since": "2026-12-01", "until": "2026-12-23", "params": {"港": "千葉港"}, "sql": "a < b"}


class TalkEnv(Env):
    """With the two tables beside."""

    def comments(self):
        return EsriSource(ROOT + "1", dict(talk.DEFAULT_COMMENT_FIELDS))

    def revisions(self):
        return EsriSource(ROOT + "2", dict(past.DEFAULT_REVISION_FIELDS))


def tables(fake, fields=FIELDS):
    return [fake.add_layer(ROOT + str(i), FakeLayer(dict(f), "esriGeometryNull")) for i, f in enumerate((fields, COMMENTS, REVISIONS))]


@pytest.fixture
def three():
    fake = FakeEsri()
    return fake, *tables(fake)


def people(fake, *names):
    return [dash.Dashboards(TalkEnv(fake, name)) for name in names]


def ok(answer):
    status, value = answer
    assert status == 200, value
    return value


def why(answer):
    status, value = answer
    assert status == 400
    return value["error"]["message"]


def save(d, **body):
    return ok(d.handle("POST", "/save", {}, {"title": "観測の様子", "layout": LAYOUT, **body}))["item"]


def comment(d, item, body="確認", **more):
    return ok(d.handle("POST", "/comment", {}, {"dashboard": item["id"], "body": body, **more}))["items"]


def history(d, item):
    return ok(d.handle("GET", "/revisions", {"id": [item["id"]]}, None))["items"]


def test_the_settings_entries():
    config, problems = parse_config({"dashboards": URL, "dashboardComments": ROOT + "1", "dashboardRevisions": {"url": ROOT + "2"}})
    assert not problems and config.dashboard_comments == EsriSource(ROOT + "1", dict(talk.DEFAULT_COMMENT_FIELDS))
    assert config.dashboard_revisions.url == ROOT + "2"
    config, _problems = parse_config({"dashboards": URL})
    assert config.dashboard_comments is None and config.dashboard_revisions is None


def test_without_the_tables_the_page_has_no_buttons():
    fake = FakeEsri()
    dashboards, _c, _r = tables(fake)
    alone, both = dash.Dashboards(Env(fake, "suzuki")), dash.Dashboards(TalkEnv(fake, "suzuki"))
    listed = ok(alone.handle("GET", "/list", {}, None))
    assert (listed["comments"], listed["revisions"]) == (False, False)
    listed = ok(both.handle("GET", "/list", {}, None))
    assert (listed["comments"], listed["revisions"]) == (True, True)
    item = save(alone)
    assert "dashboardComments" in why(alone.handle("GET", "/comments", {"id": [item["id"]]}, None))
    assert "dashboardRevisions" in why(alone.handle("GET", "/revisions", {"id": [item["id"]]}, None))
    assert ok(alone.handle("POST", "/delete", {}, {"id": item["id"]})) == {"deleted": item["id"]} and not dashboards.rows


# ---- コメント ------------------------------------------------------------------------------------------


def test_everyone_comments_replies_and_marks_it_done(three):
    fake, _dashboards, rows, _r = three
    suzuki, tanaka = people(fake, "suzuki", "TANAKA")
    item = save(suzuki)
    asked = {"newId": "DC-0123ABCD", "panel": "p1", "panelTitle": "件数", "state": STATE}
    (first,) = comment(tanaka, item, "この <30% は?", **asked)
    assert (first["id"], first["panel"], first["panelTitle"], first["parent"], first["author"]) == ("DC-0123ABCD", "p1", "件数", "", "TANAKA")
    assert first["body"] == "この ＜30% は?" and first["state"] == STATE and first["mine"] and first["canDelete"] and first["doneAt"] is None and first["at"]
    assert "<" not in rows.rows[0]["attributes"]["VIEW_STATE"]
    # Sent again after a lost answer: once.
    assert len(comment(tanaka, item, "この <30% は?", **asked)) == 1
    # A reply to a reply is the thread's, on its panel.
    reply = comment(suzuki, item, "直した", parent=first["id"])[-1]
    again = comment(tanaka, item, "了解", parent=reply["id"], panel="p9")[-1]
    assert [(c["parent"], c["panel"]) for c in (reply, again)] == [(first["id"], "p1")] * 2
    # On the whole screen.
    assert comment(suzuki, item, "全体に")[-1]["panel"] == ""
    seen = ok(suzuki.handle("GET", "/comments", {"id": [item["id"]]}, None))["items"]
    assert [(c["author"], c["mine"], c["canDelete"]) for c in seen] == [("TANAKA", False, True), ("suzuki", True, True), ("TANAKA", False, True), ("suzuki", True, True)]
    # 対応済み, and back.
    done = {"dashboard": item["id"], "id": first["id"]}
    items = ok(suzuki.handle("POST", "/comment-done", {}, {**done, "done": True}))["items"]
    assert items[0]["doneBy"] == "suzuki" and items[0]["doneAt"]
    items = ok(tanaka.handle("POST", "/comment-done", {}, {**done, "done": False}))["items"]
    assert items[0]["doneBy"] == "" and items[0]["doneAt"] is None
    assert "最初のコメント" in why(tanaka.handle("POST", "/comment-done", {}, {**done, "id": reply["id"]}))


def test_deleted_by_its_writer_or_the_owner(three):
    fake, _dashboards, rows, _r = three
    suzuki, tanaka, sato = people(fake, "suzuki", "tanaka", "sato")
    item = save(suzuki)
    first = comment(tanaka, item, "一")[0]
    reply = comment(sato, item, "二", parent=first["id"])[-1]
    body = {"dashboard": item["id"], "id": first["id"]}
    assert "書いた人（tanaka）" in why(sato.handle("POST", "/comment-delete", {}, body))
    # Somebody else's words would go with it.
    assert "ほかの人の返信" in why(tanaka.handle("POST", "/comment-delete", {}, body))
    assert [c["id"] for c in ok(sato.handle("POST", "/comment-delete", {}, {**body, "id": reply["id"]}))["items"]] == [first["id"]]
    comment(sato, item, "三", parent=first["id"])
    assert ok(suzuki.handle("POST", "/comment-delete", {}, body)) == {"items": []} and not rows.rows
    # Gone already.
    assert ok(suzuki.handle("POST", "/comment-delete", {}, body)) == {"items": []}


def test_what_a_comment_is_refused_for(three):
    fake, _dashboards, rows, _r = three
    (suzuki,) = people(fake, "suzuki")
    item = save(suzuki)
    ask = {"dashboard": item["id"]}
    assert why(suzuki.handle("POST", "/comment", {}, {**ask, "body": "  "})) == "コメントを入力"
    assert "長すぎ" in why(suzuki.handle("POST", "/comment", {}, {**ask, "body": "あ" * (talk.BODY_MAX + 1)}))
    assert "コメントなし" in why(suzuki.handle("POST", "/comment", {}, {**ask, "body": "x", "parent": "DC-ZZZZZZZZ"}))
    assert "DB-ABCDEFGH" in why(suzuki.handle("POST", "/comment", {}, {"dashboard": "DB-ABCDEFGH", "body": "x"}))
    assert why(suzuki.handle("GET", "/comments", {"id": ["' OR 1=1"]}, None)) == "ダッシュボードの ID が不正"
    assert "JSON" in why(suzuki.handle("POST", "/comment", {}, []))
    # What was looked at is more than the table takes: the comment alone.
    assert comment(suzuki, item, state={"x": "y" * talk.STATE_MAX})[0]["state"] is None and len(rows.rows) == 1


def test_a_comment_with_signs_of_html_is_kept():
    fake = HtmlGuard(r"[<>&]|javascript:|=\s*[\"\\]")
    tables(fake)
    (suzuki,) = people(fake, "suzuki")
    item = save(suzuki)
    state = {"sql": 'a="b" <c', "x": "javascript:"}
    (kept,) = comment(suzuki, item, '<b>A & B</b> x="1"', state=state)
    assert kept["body"] == "＜b＞A ＆ B＜/b＞ x=＂1＂" and kept["state"] == state


# ---- 変更履歴 ------------------------------------------------------------------------------------------


def test_each_save_leaves_its_version(three):
    fake, _dashboards, _c, rows = three
    suzuki, tanaka = people(fake, "suzuki", "tanaka")
    item = save(suzuki, changes="新規作成")
    second = save(suzuki, id=item["id"], revision=1, title="観測", description="毎朝", layout=MARKED, changes="題名を「観測の様子」から「観測」に")
    assert second["revision"] == 2
    listed = history(tanaka, item)
    assert [(v["revision"], v["title"], v["changes"], v["user"]) for v in listed] == [
        (2, "観測", "題名を「観測の様子」から「観測」に", "suzuki"), (1, "観測の様子", "新規作成", "suzuki")]
    assert all(v["at"] and "layout" not in v for v in listed)
    one = ok(tanaka.handle("GET", "/revision", {"id": [item["id"]], "revision": ["2"]}, None))["item"]
    assert one["layout"] == MARKED and one["description"] == "毎朝"
    assert "版 9 なし" in why(tanaka.handle("GET", "/revision", {"id": [item["id"]], "revision": ["9"]}, None))
    # The newest 25 stay; another dashboard's are its own.
    other = save(tanaka)
    for n in range(2, 30):
        save(suzuki, id=item["id"], revision=n, changes=f"{n + 1}")
    listed = history(suzuki, item)
    assert [v["revision"] for v in listed] == list(range(30, 30 - past.KEEP, -1)) and len(rows.rows) == past.KEEP + 1
    assert [v["revision"] for v in history(suzuki, other)] == [1]


def test_the_version_before_the_history_began_is_kept_too():
    """The first save after the table came can be taken back."""
    fake = FakeEsri()
    dashboards, _c, rows = tables(fake)
    before, now = dash.Dashboards(Env(fake, "suzuki")), dash.Dashboards(TalkEnv(fake, "suzuki"))
    item = save(before, layout=MARKED)
    save(before, id=item["id"], revision=1, layout=MARKED)
    save(now, id=item["id"], revision=2, changes="パネルを削除")
    listed = history(now, item)
    assert [(v["revision"], v["changes"]) for v in listed] == [(3, "パネルを削除"), (2, past.BEFORE)]
    assert ok(now.handle("GET", "/revision", {"id": [item["id"]], "revision": ["2"]}, None))["item"]["layout"] == MARKED
    # A version its own save could not keep: put in by the next one.
    save(before, id=item["id"], revision=3)
    save(now, id=item["id"], revision=4)
    assert [(v["revision"], v["changes"]) for v in history(now, item)][:2] == [(5, ""), (4, past.MISSED)] and len(rows.rows) == 4


def test_the_history_never_stops_a_save(three):
    fake, dashboards, _c, rows = three
    (suzuki,) = people(fake, "suzuki")
    item = save(suzuki)
    info = rows.info
    rows.info = lambda: {**info(), "fields": [{**f, "length": 50} if f["name"] == "LAYOUT" else f for f in info()["fields"]]}
    answer = ok(suzuki.handle("POST", "/save", {}, {"id": item["id"], "revision": 1, "title": "x", "layout": LAYOUT}))
    assert answer["item"]["revision"] == 2 and answer["note"].startswith("変更履歴に残せず: 構成が変更履歴の表の上限（50 文字）")
    del rows.types["LAYOUT"]
    rows.info = info
    answer = ok(suzuki.handle("POST", "/save", {}, {"id": item["id"], "revision": 2, "title": "y", "layout": LAYOUT}))
    assert answer["item"]["title"] == "y" and "LAYOUT" in answer["note"] and "E704" in answer["note"]


def test_a_table_without_revision_numbers_its_versions_by_the_history():
    fake = FakeEsri()
    tables(fake, {k: v for k, v in FIELDS.items() if k != "REVISION"})
    before, now = dash.Dashboards(Env(fake, "suzuki")), dash.Dashboards(TalkEnv(fake, "suzuki"))
    item = save(before)
    for title in ("二", "三"):
        save(now, id=item["id"], title=title)
    assert [(v["revision"], v["title"]) for v in history(now, item)] == [(3, "三"), (2, "二"), (1, "観測の様子")]


def test_both_go_with_the_dashboard(three):
    fake, dashboards, comments, revisions = three
    suzuki, tanaka = people(fake, "suzuki", "tanaka")
    item, other = save(suzuki), save(tanaka)
    comment(tanaka, item)
    comment(tanaka, other)
    assert ok(suzuki.handle("POST", "/delete", {}, {"id": item["id"], "revision": 1})) == {"deleted": item["id"]}
    left = [[row["attributes"]["DASHBOARD_ID"] for row in layer.rows] for layer in (dashboards, comments, revisions)]
    assert left == [[other["id"]]] * 3
    # What could not be deleted is only said.
    fake_apply = fake._apply
    fake._apply = lambda layer, form: {"error": {"code": 500, "message": "だめ"}} if layer is comments else fake_apply(layer, form)
    answer = ok(tanaka.handle("POST", "/delete", {}, {"id": other["id"]}))
    assert answer["deleted"] == other["id"] and answer["note"].startswith("コメントは削除できず") and not revisions.rows


def test_the_words_kept_are_json_as_the_page_wrote_them(three):
    fake, _dashboards, _c, rows = three
    (suzuki,) = people(fake, "suzuki")
    save(suzuki, layout=MARKED)
    text = rows.rows[0]["attributes"]["LAYOUT"]
    assert not set("<>&") & set(text) and json.loads(text) == MARKED
