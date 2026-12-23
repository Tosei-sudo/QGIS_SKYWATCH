"""
承認してから公開 of the dashboards (tsudo 2026-12-23, cards 「全部作る」「編集できる人（申請者以外）」): a 確認用 beside its dashboard,
申請・承認・差し戻し, and what is published (core/dashboard_review.py, core/dashboards.py).
"""
from __future__ import annotations

import pytest

from mikage.core import dashboard_comments as talk
from mikage.core import dashboards as dash
from mikage.core.dashboard_review import NO_DRAFT, ROLES, draft_id, original_id
from mikage.core.dashboard_sharing import EDIT
from mikage.core.esri import ConflictError, EsriError
from mikage.core.request.groups import DEFAULT_GROUP_FIELDS
from mikage.core.sources import EsriSource
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.test_dashboard_sharing import SEA, SHARED, TEAMS, YAMADA, ShareEnv, share
from mikage.tests.test_dashboard_talk import ROOT, comment, history, ok, tables, why
from mikage.tests.test_dashboards import LAYOUT, HtmlGuard

S, D = "esriFieldTypeString", "esriFieldTypeDate"
REVIEWED = {**SHARED, "PUBLISH_MODE": S, "ASKED_BY": S, "ASKED_AT": D, "RETURNED_BY": S, "RETURNED_AT": D, "REVIEW_NOTE": S}


def layout(title):
    return {**LAYOUT, "panels": [{**LAYOUT["panels"][0], "title": title}]}


class ReviewEnv(ShareEnv):
    def comments(self):
        return EsriSource(ROOT + "1", dict(talk.DEFAULT_COMMENT_FIELDS))


def post(d, path, item, **body):
    return d.handle("POST", path, {}, {"id": item["id"], **body})


def one(d, dashboard_id):
    return ok(d.handle("GET", "/one", {"id": [dashboard_id]}, None))["item"]


def gone(call):
    """Refused with E302 (the page then shows what is published), for want of the 確認用."""
    with pytest.raises(EsriError) as error:
        call()
    return (error.value.code, error.value.detail) == ("E302", NO_DRAFT)


def listed(d):
    return {x["title"]: x for x in ok(d.handle("GET", "/list", {}, None))["items"]}


def people_of(fake):
    """suzuki's 「港の週のまとめ」, 編集できる: 海上部 (tanaka, sato), 見るだけ: yamada; its saves go to a 確認用."""
    layer, _comments, _revisions = tables(fake, REVIEWED)
    teams = fake.add_layer(TEAMS, FakeLayer({n: S for n in DEFAULT_GROUP_FIELDS.values()}, "esriGeometryNull"))
    teams.add({"GROUP_NAME": "海上部", DEFAULT_GROUP_FIELDS["users"]: "tanaka, sato", "ACTIVE": 1})
    people = [dash.Dashboards(ReviewEnv(fake, n)) for n in ("suzuki", "tanaka", "sato", "yamada")]
    item = ok(people[0].handle("POST", "/save", {}, {"title": "港の週のまとめ", "shared": False, "layout": LAYOUT, "changes": "新しく作成"}))["item"]
    share(people[0], item, [SEA, YAMADA])
    item = ok(post(people[0], "/mode", item, publishing="review"))["item"]
    return layer, item, people


def drafted(d, item, title="直した", revision=0, **body):
    """A save of the 確認用, as the page does it."""
    return ok(d.handle("POST", "/save", {}, {"id": draft_id(item["id"]), "revision": revision, "title": item["title"], "layout": layout(title), **body}))["item"]


@pytest.fixture
def board():
    return people_of(FakeEsri())


def test_the_ids():
    assert draft_id("DB-0123ABCD") == "DR-0123ABCD" and original_id("DR-0123ABCD") == "DB-0123ABCD"
    assert draft_id("mine") == original_id("DB-0123ABCD") == original_id("") == ""


def test_a_draft_is_asked_approved_and_published(board):
    layer, item, (suzuki, tanaka, sato, yamada) = board
    assert item["publishing"] == "review" and item["revision"] == 1 and "draft" not in item
    draft = drafted(tanaka, item)
    assert (draft["id"], draft["draftOf"], draft["owner"], draft["role"], draft["mine"]) == (draft_id(item["id"]), item["id"], "suzuki", EDIT, False)
    assert draft["revision"] == 1 and draft["published"] == 1 and draft["asked"] is None and draft["layout"] == layout("直した")
    # What everyone sees is as it was; the 確認用 is told to those who may edit, and is in nobody's list.
    assert one(yamada, item["id"])["layout"] == LAYOUT and "draft" not in one(yamada, item["id"])
    assert one(sato, item["id"])["draft"]["revision"] == 1 and list(listed(tanaka)) == list(listed(suzuki)) == ["港の週のまとめ"]
    assert listed(suzuki)["港の週のまとめ"]["draft"]["asked"] is None and "draft" not in listed(yamada)["港の週のまとめ"]
    # 申請: not one's own to approve, nor 見るだけ's; what is approved is what was looked at.
    asked = ok(post(tanaka, "/ask", draft, revision=1, note="<b>9 月分</b>"))["item"]
    assert asked["asked"]["state"] == "asked" and asked["asked"]["by"] == "tanaka" and asked["asked"]["at"] and asked["revision"] == 1
    assert listed(sato)["港の週のまとめ"]["draft"]["asked"]["note"] == asked["asked"]["note"] == "＜b＞9 月分＜/b＞"
    seen = {"revision": 1, "published": 1, "changes": "パネルの題を変更"}
    assert "自分の申請" in why(post(tanaka, "/publish", item, **seen)) and "編集できる" in why(post(yamada, "/publish", item, **seen))
    with pytest.raises(ConflictError):
        post(sato, "/publish", item, **{**seen, "revision": 2})
    with pytest.raises(ConflictError):
        post(sato, "/publish", item, **{**seen, "published": 0})
    out = ok(post(sato, "/publish", item, **seen))
    assert "note" not in out and out["item"]["layout"] == layout("直した") and out["item"]["revision"] == 2 and "draft" not in out["item"]
    now = one(yamada, item["id"])
    assert now["layout"] == layout("直した") and now["publishing"] == "review" and now["members"] == [SEA, YAMADA] and now["shared"] is False
    assert len(layer.rows) == 1 and [(v["revision"], v["user"], v["approved"], v["changes"]) for v in history(suzuki, item)] == [
        (2, "tanaka", "sato", "パネルの題を変更"), (1, "suzuki", "", "新しく作成")]
    assert gone(lambda: tanaka.handle("GET", "/one", {"id": [draft["id"]]}, None))
    assert gone(lambda: post(sato, "/publish", item, **seen))
    # A page still editing the 確認用 that is gone is told so (it does not come back by a save).
    assert gone(lambda: tanaka.handle("POST", "/save", {}, {"id": draft["id"], "revision": 1, "title": "x", "layout": LAYOUT}))


def test_a_window_showing_it_hears_of_the_asking(board):
    _layer, item, (_suzuki, tanaka, sato, _yamada) = board
    draft = drafted(tanaka, item)

    def told(d, dashboard_id):
        return ok(d.handle("GET", "/version", {"id": [dashboard_id]}, None))

    assert told(tanaka, draft["id"])["revision"] == 1 and told(tanaka, draft["id"])["asked"] is None and "asked" not in told(tanaka, item["id"])
    ok(post(tanaka, "/ask", draft, revision=1))
    assert told(sato, draft["id"])["asked"]["by"] == "tanaka" and told(sato, draft["id"])["revision"] == 1
    ok(post(sato, "/publish", item, revision=1, published=1))
    assert told(tanaka, draft["id"]) == {"revision": 0} and told(tanaka, "DR-00000000") == {"gone": True} and told(tanaka, item["id"])["revision"] == 2


def test_a_save_takes_the_asking_back_and_a_return_says_why(board):
    _layer, item, (suzuki, tanaka, sato, yamada) = board
    draft = drafted(tanaka, item)
    ok(post(tanaka, "/ask", draft, revision=1))
    again = drafted(sato, item, "もう一度", revision=1)
    assert again["revision"] == 2 and again["asked"] is None and "申請なし" in why(post(sato, "/publish", item, revision=2, published=1))
    # The 差し戻し's reason is needed, and stays while it is put right.
    ok(post(tanaka, "/ask", draft, revision=2))
    assert "理由" in why(post(sato, "/return", item, revision=2)) and "自分の申請" in why(post(tanaka, "/return", item, revision=2, note="x"))
    back = ok(post(sato, "/return", item, revision=2, note="期間が違う"))["item"]["asked"]
    assert (back["state"], back["by"], back["returnedBy"], back["note"]) == ("returned", "tanaka", "sato", "期間が違う") and back["returnedAt"]
    assert "申請なし" in why(post(sato, "/publish", item, revision=2, published=1))
    fixed = drafted(tanaka, item, "期間を直した", revision=2)
    assert fixed["asked"]["state"] == "returned" and fixed["asked"]["note"] == "期間が違う"
    assert ok(post(tanaka, "/ask", item, revision=3))["item"]["asked"]["state"] == "asked"
    assert ok(post(suzuki, "/unask", item))["item"]["asked"] is None
    assert "編集できる" in why(post(yamada, "/ask", item, revision=3))


def test_the_owner_alone_publishes_without_it(board):
    layer, item, (suzuki, tanaka, _sato, _yamada) = board
    drafted(suzuki, item)
    assert "作成者（suzuki）のみ" in why(post(tanaka, "/publish", item, revision=1, published=1, alone=True))
    assert ok(post(suzuki, "/publish", item, revision=1, published=1, alone=True, changes="題を変更"))["item"]["revision"] == 2
    top = history(suzuki, item)[0]
    assert (top["user"], top["approved"], top["changes"]) == ("suzuki", "", "承認なしで公開。題を変更") and len(layer.rows) == 1


def test_a_published_version_comes_back_at_once(board):
    _layer, item, (suzuki, tanaka, _sato, yamada) = board
    drafted(suzuki, item)
    ok(post(suzuki, "/publish", item, revision=1, published=1, alone=True))
    draft = drafted(tanaka, item, "次の案")
    assert "編集できる" in why(post(yamada, "/restore", item, revision=2, version=1))
    with pytest.raises(ConflictError):
        post(tanaka, "/restore", item, revision=1, version=1)
    now = ok(post(tanaka, "/restore", item, revision=2, version=1))["item"]
    assert now["layout"] == LAYOUT and now["revision"] == 3 and now["draft"]["revision"] == draft["revision"]
    assert [v["changes"] for v in history(suzuki, item)] == ["版 1 に戻す", "承認なしで公開", "新しく作成"]


def test_what_is_refused(board):
    layer, item, (suzuki, tanaka, sato, _yamada) = board
    assert "直接の保存は不可" in why(suzuki.handle("POST", "/save", {}, {"id": item["id"], "revision": 1, "title": "x", "layout": LAYOUT}))
    assert gone(lambda: post(tanaka, "/ask", item))
    drafted(tanaka, item)
    # Two who begin at once: the second is told, not a second 確認用; a lost answer's press again is no second one either.
    with pytest.raises(ConflictError):
        drafted(sato, item, "同時に")
    assert drafted(tanaka, item, "押し直し")["revision"] == 2 and len(layer.rows) == 2
    with pytest.raises(ConflictError):
        drafted(tanaka, item, "前の画面")
    # 公開の仕方: the 作成者's; not while there is a 確認用; not with nobody to approve.
    assert "作成者（suzuki）のみ" in why(post(tanaka, "/mode", item, publishing=""))
    assert "確認用がある" in why(post(suzuki, "/mode", item, publishing="")) and "指定に誤り" in why(post(suzuki, "/mode", item, publishing="x"))
    ok(tanaka.handle("POST", "/delete", {}, {"id": draft_id(item["id"]), "revision": 2}))
    assert ok(post(suzuki, "/mode", item, publishing=""))["item"]["publishing"] == ""
    assert "確認用は作成不可" in why(tanaka.handle("POST", "/save", {}, {"id": draft_id(item["id"]), "title": "x", "layout": LAYOUT}))
    alone = ok(suzuki.handle("POST", "/save", {}, {"title": "一人", "layout": LAYOUT}))["item"]
    assert "承認できる人なし" in why(post(suzuki, "/mode", alone, publishing="review"))


def test_deleted_with_its_dashboard_and_commented_as_it(board):
    layer, item, (suzuki, tanaka, sato, yamada) = board
    draft = drafted(tanaka, item)
    said = comment(sato, draft, "この案でよい")
    assert comment(yamada, item, "同じ所に出る")[0]["body"] in ("この案でよい", "同じ所に出る") and len(said) == 1
    assert "編集できる" in why(yamada.handle("POST", "/delete", {}, {"id": draft["id"]}))
    ok(tanaka.handle("POST", "/delete", {}, {"id": draft["id"], "revision": 1}))
    assert len(layer.rows) == 1 and len(ok(yamada.handle("GET", "/comments", {"id": [item["id"]]}, None))["items"]) == 2
    drafted(tanaka, item)
    ok(suzuki.handle("POST", "/delete", {}, {"id": item["id"], "revision": 1}))
    assert layer.rows == [] and suzuki.env.fake.layers[ROOT + "2"].rows == []


def test_the_layouts_and_people_with_a_draft(board):
    _layer, item, (suzuki, tanaka, _sato, _yamada) = board
    draft = drafted(tanaka, item)
    got = {x["id"]: x for x in ok(tanaka.handle("GET", "/layouts", {}, None))["items"]}
    assert got[draft["id"]]["title"] == "港の週のまとめ（確認用）" and got[draft["id"]]["layout"] == layout("直した")
    # Its people are the dashboard's: a change of them reaches the 確認用 (asked for by either id).
    share(suzuki, draft, [YAMADA])
    assert one(suzuki, draft["id"])["members"] == [YAMADA] and "変更不可" in why(
        tanaka.handle("POST", "/save", {}, {"id": draft["id"], "revision": 1, "title": "x", "layout": LAYOUT}))


def test_a_table_without_the_columns():
    fake = FakeEsri()
    tables(fake, SHARED)
    suzuki = dash.Dashboards(ShareEnv(fake, "suzuki"))
    item = ok(suzuki.handle("POST", "/save", {}, {"title": "観測の様子", "layout": LAYOUT}))["item"]
    answer = ok(suzuki.handle("GET", "/list", {}, None))
    assert answer["reviews"] is False and item["publishing"] == "" and "PUBLISH_MODE" in why(post(suzuki, "/mode", item, publishing="review"))
    assert set(dash.DEFAULT_DASHBOARD_FIELDS) >= set(ROLES)


def test_words_the_server_takes_for_html():
    layer, item, (suzuki, tanaka, sato, _yamada) = people_of(HtmlGuard(r"[<>&]|=\s*[\"\\]|javascript:"))
    drafted(tanaka, item, 'javascript: <a href="x">')
    assert ok(post(tanaka, "/ask", item, revision=1, note="a & b"))["item"]["asked"]["note"] == "a ＆ b"
    assert ok(post(sato, "/publish", item, revision=1, published=1))["item"]["layout"] == layout('javascript: <a href="x">')
    assert len(layer.rows) == 1 and history(suzuki, item)[0]["approved"] == "sato"
