"""
チケットの「文章から仮入力」 (core/ticket_draft.py): the text without its greetings, what its words say (the kind, 「急ぎで」, 「12/29 までに」,
the 担当, the 部品, an error's code, a 機密区分 written), what the model is asked and what of its answer is taken, and the addresses.
"""
from __future__ import annotations

import json
from datetime import date

import pytest

from mikage.core import classification, text_assist
from mikage.core import ticket_draft as td
from mikage.core.analysis_server import AnalysisServer
from mikage.core.text_request import deadline_of
from mikage.core.tickets.api import TicketError
from mikage.tests.test_analysis_server import request
from mikage.tests.test_tickets import levels, world  # noqa: F401 (fixtures)

TODAY = date(2026, 12, 28)  # Monday
KINDS = [("K1", "不具合"), ("K2", "要望"), ("K3", "質問"), ("K4", "作業")]
PARTS = [("P1", "QGIS の画面"), ("P2", "統合データ分析"), ("P3", "撮像依頼・撮像計画"), ("P4", "観測記録"), ("P5", "設定・配布")]
PEOPLE = {"kimura": "木村 太郎", "satou": "佐藤 花子", "satou2": "佐藤 次郎", "tanaka": "田中"}
MAIL = """お疲れ様です。佐藤です。
昨日の夕方から、観測記録ドックで保存を押すと E305 が出て保存できません。再起動しても同じです。
12/29 までに急ぎでお願いします。
よろしくお願いします。"""


def test_the_text_is_kept_as_it_was_without_its_greetings():
    c = td.clean(MAIL, {"佐藤"})
    assert c.body == "昨日の夕方から、観測記録ドックで保存を押すと E305 が出て保存できません。再起動しても同じです。\n12/29 までに急ぎでお願いします。"
    assert c.dropped == ("お疲れ様です。", "佐藤です。", "よろしくお願いします。") and c.subject == ""
    # A sentence in the middle, and what only looks like a greeting, stay.
    for kept in ("地図が出ません。よろしくお願いします。と書いたのに返事なし。", "観測記録の件です。保存できません。", "不具合です。", "3 件です。直してください。",
                 "日時: 12/25 10 時ごろ\n場所: 舞鶴\n地図が消えた。", "- 1 つ目\n- 2 つ目"):
        assert td.clean(kept).body == kept and td.clean(kept).dropped == ()
    # (After a greeting too, what it is about is no name.)
    assert td.clean("お世話になっております。観測記録の件です。保存できません。").body == "観測記録の件です。保存できません。"
    assert td.clean("お世話になっております。\n第2班の佐藤と申します。\n地図が出ません。").body == "地図が出ません。"
    assert td.clean("木村様\nいつもお世話になっております。\n地図が出ません。お手数ですが、よろしくお願いいたします。").body == "地図が出ません。"
    # A name is left out only when it is known (or says 班, 申します): what is left out may never be the matter.
    for kept in ("佐藤です。地図が出ません。", "真っ白です。直してください。", "緊急です。止まりました。", "画面が真っ白です。", "全部の地図です。出ません。", "今日の第2班の予定です。直します。"):
        assert td.clean(f"お疲れ様です。\n{kept}").body == kept
    assert td.clean("お疲れ様です。\n佐藤です。地図が出ません。", {"佐藤"}).body == "地図が出ません。"
    assert td.clean("お疲れ様です。第3班の高橋です。地図が出ません。").dropped == ("お疲れ様です。", "第3班の高橋です。")
    # Nothing but greetings: as it was.
    assert td.clean("お疲れ様です。\nよろしくお願いします。").body == "お疲れ様です。\nよろしくお願いします。"


def test_a_mail_gives_its_subject_and_loses_its_headers_and_signature():
    c = td.clean("差出人: 佐藤 <satou@example.jp>\n送信日時: 2026/12/28 9:00\n宛先: 開発\n件名: Re: 地図が出ない\n\nお疲れ様です。\n今朝から地図が出ません。\n以上、よろしくお願いします。\n"
                 "-----\n第2班 佐藤\n内線 1234\n")
    assert (c.subject, c.body) == ("地図が出ない", "今朝から地図が出ません。")
    assert "差出人: 佐藤 <satou@example.jp>" in c.dropped and "第2班 佐藤 内線 1234" in c.dropped
    # A line of dashes that no closing comes before is the text's own.
    assert td.clean("地図が出ない。\n-----\n手順: 起動して開く。").body == "地図が出ない。\n-----\n手順: 起動して開く。"


def test_the_first_sentence_is_a_title_of_its_own():
    assert td.first_sentence("地図が出ません。再起動しても同じです。") == "地図が出ません"
    assert td.first_sentence("高橋です。地図が出ません。") == "地図が出ません" and td.first_sentence("高橋です。") == "高橋です"
    assert td.first_sentence("\n・地図が出ない\n・遅い") == "・地図が出ない"
    long = "観測記録ドックの一覧で並べ替えを 3 回ほど続けて押したあとに別の画像を開くと、選んでいた記録が外れて、フォームの中身も空になってしまう。"
    assert td.first_sentence(long) == "観測記録ドックの一覧で並べ替えを 3 回ほど続けて押したあとに別の画像を開くと、選んでいた記録が外れて"
    assert len(td.first_sentence("あ" * 100)) == td.SENTENCE_MAX


@pytest.mark.parametrize("text, due, words", [
    ("12/29 までに急ぎでお願いします", (2026, 12, 29), "12/29 までに"), ("期限: 1/6", (2027, 1, 6), "1/6"), ("1月8日が期限です", (2027, 1, 8), "1月8日が期限"),
    ("12/29(火) 17時までに", (2026, 12, 29), "12/29(火) 17時までに"), ("今週金曜まで。担当は木村さん", (2027, 1, 1), "今週金曜まで"),
    ("金曜までに直してほしい", (2027, 1, 1), "金曜までに"), ("25日までに終わらせる", (2027, 1, 25), "25日までに"), ("30日(水)までに", (2026, 12, 30), "30日(水)までに"),
    ("年内に直したい", (2026, 12, 31), "年内に"), ("今週中にお願いします", (2027, 1, 3), "今週中に"), ("3日以内に返事がほしい", (2026, 12, 31), "3日以内"),
    ("来週月曜までに案、1/15 までに完成", (2027, 1, 15), "1/15 までに"),
])
def test_a_day_something_is_asked_for_by(text, due, words):
    assert deadline_of(text, TODAY) == (date(*due), words)


@pytest.mark.parametrize("text", ["12/20 まで動いていた", "今日まで使えていました。今は落ちる", "12/29 に起きた", "昨日の夕方から出ない", "毎月 25 日に出す", "3 件とも出た", "10 日前まで出ていた", "1/2 の大きさ"])
def test_a_day_that_is_no_deadline(text):
    assert deadline_of(text, TODAY) is None


def test_how_soon_it_is_asked_for():
    for text, value in [("急ぎでお願いします", "HIGH"), ("お急ぎの件です", "HIGH"), ("大至急", "URGENT"), ("至急直してください", "URGENT"), ("なるべく早く", "HIGH"), ("急ぎではないです", "LOW"),
                        ("急ぎません", "LOW"), ("手が空いたら", "LOW"), ("至急ではない", "LOW"), ("緊急の撮像依頼が出せない", None),
                        ("優先度の最優先と高はどう違うか", None), ("優先度は高でお願いします", "HIGH")]:
        got = td.priority_in(text)
        assert (got and got[0]) == value, text


def test_who_and_which_part_and_the_errors_code():
    assert td.assignee_in("担当は木村さん。", PEOPLE) == ("kimura", "担当は木村さん", "")
    assert td.assignee_in("木村さんに対応をお願いします", PEOPLE)[0] == "kimura" and td.assignee_in("田中が担当", PEOPLE)[0] == "tanaka"
    assert td.assignee_in("@satou 見てください", PEOPLE)[0] == "satou" and td.assignee_in("担当: 佐藤 花子", PEOPLE)[0] == "satou"
    # Two of the name: nobody is chosen, and it is said.
    assert td.assignee_in("担当は佐藤さん", PEOPLE) == ("", "", "担当の「佐藤」は 2 人いるため未選択")
    # Named, but not to do it.
    for text in ("木村さんから聞いた", "田中です", "木村さんの PC で出る", "中田中が担当"):
        assert td.assignee_in(text, PEOPLE) == ("", "", ""), text
    assert td.part_in("観測記録ドックで保存できない", PARTS) == ("P4", "観測記録")
    assert td.part_in("撮像計画の一覧", PARTS) == ("P3", "撮像計画") and td.part_in("ＱＧＩＳの画面が白い", PARTS) == ("P1", "qgisの画面")
    # (Two parts, or none: not chosen.)
    assert td.part_in("統合データ分析から観測記録を開く", PARTS) is None and td.part_in("落ちる", PARTS) is None
    assert [td.error_code_in(t) for t in ("Ｅ３０５ が出る", "E999 とは", "ora-01438 で失敗", "SE305X")] == ["E305", "", "ORA-01438", ""]


def test_the_kind_the_words_hint_at():
    for text, kind in [("保存できません", "K1"), ("一覧に色分けがほしい", "K2"), ("使い方を教えてください", "K3"), ("設定ファイルを直す。", "K4"), ("【要望】地図が落ちる件", "K2"), ("種類: 質問\n地図が出ない", "K3")]:
        assert td.kind_in(text, KINDS)[0] == kind, text
    assert td.kind_in("舞鶴の画像", KINDS) is None
    # Kinds of one's own: only by their names (the model tells the others).
    ai = [("A1", "モデルの学習"), ("A2", "誤検出の改善"), ("A3", "評価")]
    assert td.kind_in("誤検出の改善をお願いします。", ai) == ("A2", "誤検出の改善") and td.kind_in("モデルを作り直す。", ai) is None


def test_a_level_is_read_only_where_it_is_written_as_one(levels):  # noqa: F811
    c = levels

    def said(text):
        marking, words = td.level_in(text, c)
        return (marking.level.name, words) if marking is not None else None

    assert said("【秘】地図が出ない") == ("秘密", "【秘】") and said("区分は極秘です。") == ("極秘", "区分は極秘") and said("機密区分: 秘密\n地図が出ない") == ("秘密", "機密区分: 秘密")
    assert said("秘密\n地図が出ない") == ("秘密", "秘密") and said("区分は秘密。添付は【極秘】") == ("極秘", "【極秘】")
    assert said("秘密の設定が公開されない") is None and said("区分を 2 つ選べない") is None and said("極秘") == ("極秘", "極秘")
    # By the names in a bracket too (the settings' mark is 【極】), but a heading of any notice is not one.
    assert said("【極秘・営業】この文書の扱い") == ("極秘", "【極秘・営業】") and said("［秘密］扱い") == ("秘密", "［秘密］")
    assert said("【秘密・未定】扱い") is None and said("【注意】必ず保存する") is None and said("「極秘」と書いた画像") is None


def test_the_fields_of_a_text():
    d = td.draft(MAIL, TODAY, KINDS, PARTS, PEOPLE)
    assert d.set == {"title": "昨日の夕方から、観測記録ドックで保存を押すと E305 が出て保存できません", "body": td.clean(MAIL, {"佐藤"}).body, "kind": "K1", "part": "P4", "priority": "HIGH",
                     "due": "2026-12-29", "errorCode": "E305"}
    assert {r["field"]: r["words"] for r in d.read} == {"title": "最初の文", "body": "", "kind": "E305", "part": "観測記録", "priority": "急ぎで", "due": "12/29 までに", "errorCode": "E305"}
    with pytest.raises(td.DraftError, match="文章が空"):
        td.draft(" \n", TODAY, KINDS, PARTS, PEOPLE)


# ---- the model's part --------------------------------------------------------------------------------------------

def test_the_request_is_checked_and_what_the_model_is_asked():
    ask = td.ask_of({"text": " 地図が出ない ", "kinds": ["不具合", "評価", "不具合"]})
    assert ask == td.Ask("地図が出ない", ("不具合", "評価")) and td.ask_of({"kinds": [], "prime": True}).prime
    assert len(td.ask_of({"text": "あ" * 5000, "kinds": []}).text) == td.MODEL_MAX
    for body, why in [([], "JSON"), ({"text": "", "kinds": []}, "文章が空"), ({"text": 3, "kinds": []}, "text"), ({"text": "a", "kinds": ["", "b"]}, "kinds"), ({"text": "a", "kinds": "b"}, "kinds")]:
        with pytest.raises(td.DraftError, match=why):
            td.ask_of(body)
    told = td.kind_messages(ask)
    assert told[0]["content"].endswith("候補: 不具合、評価") and [m["content"] for m in told[1:]] == [
        "文章: 画面が固まって操作できない。", "不具合", "文章: 新しいモデルの精度を前のものと比べる。", "評価", "文章: 地図が出ない"]
    # What is read ahead begins every ask.
    assert td.kind_messages(td.ask_of({"kinds": ["不具合", "評価"], "prime": True})) == told[:-1]
    asked = []
    assert td.pick_kind(ask, lambda *a: asked.append(a) or "評価") == "評価" and asked[0][1:] == ((), ("不具合", "評価"), "")
    assert td.pick_kind(td.Ask("a", ("作業",)), None) == ""


def test_a_title_is_taken_only_when_its_facts_are_the_texts():
    text = "QGIS が 1 日に 3 回落ちます。"
    for raw, title in [("QGIS が 1 日に 3 回落ちる", "QGIS が 1 日に 3 回落ちる"), ("題名: 「QGIS が落ちる」\n（説明）", "QGIS が落ちる"), ("QGIS が 5 回落ちる", ""), ("QGIS crash", ""), ("", ""),
                       ("あ" * 100, ""), ("QGIS の異常終了。", "QGIS の異常終了"),
                       ("QGIS の異常終了について（よく落ちる）", "QGIS の異常終了について"), ("QGIS（よく落ちる）", "QGIS（よく落ちる）"),
                       ("（題名は判断できないため、そのまま「QGIS」とします）", ""), ("文章の内容は QGIS の異常終了", "")]:
        assert td.title_of(raw, text) == title, raw


def test_each_kind_of_the_templates_has_an_example():
    from mikage.core.tickets.templates import KIND, TEMPLATES

    assert {o.name for t in TEMPLATES for o in t.choices if o.type == KIND} == {kind for _text, kind in td.KIND_EXAMPLES}


def test_the_task_is_offered_when_a_model_is_given():
    problems = []
    s = text_assist.text_assist_settings_of({"models": {"pc": "models/sarashina-3b-int4"}, "tasks": {"ticketDraft": "pc"}}, problems)
    assert problems == [] and s.has("ticketDraft") and s.task("ticketDraft").prompt == td.TICKET_PROMPT and s.task("ticketDraft").label == "チケットの下書き"
    assert td.TASK in text_assist.TASKS and td.TASK in text_assist.LARGE_TASKS


def test_the_audit_log_has_no_text():
    assert td.audit_detail({"kind": "不具合", "title": "題名"}, "pc", 1.26) == {"model": "pc", "seconds": 1.3, "kind": "不具合"}
    assert td.audit_detail(None, "pc", 0, "取消") == {"model": "pc", "seconds": 0, "refused": "取消"}


def test_the_models_address():
    page = (lambda: b"<!doctype html>", lambda: {"name": "", "config": {}, "problem": ""}, lambda u, p: {})
    s = AnalysisServer(*page, ticket_draft=td.canned({"地図": {"kind": "不具合", "title": "地図が出ない"}, "だめ": {"error": "モデルが壊れている"}}))
    path, ask = "/mikage/ticket-draft", {"text": "地図が出ません", "kinds": ["不具合", "要望"]}
    try:
        status, _h, body = request(s, "POST", path, ask, headers={"Origin": f"http://127.0.0.1:{s.port}"})
        assert status == 200 and json.loads(body) == {"kind": "不具合", "title": "地図が出ない"}
        assert json.loads(request(s, "POST", path, {**ask, "title": False})[2]) == {"kind": "不具合", "title": ""}
        assert json.loads(request(s, "POST", path, {**ask, "text": "だめ"})[2])["error"]["message"] == "モデルが壊れている"
        assert json.loads(request(s, "POST", path, {**ask, "prime": True})[2]) == {"ready": True}
        assert request(s, "POST", path, ask, headers={"Origin": "https://evil.example"})[0] == 403 and request(s, "GET", path)[0] == 404
    finally:
        s.stop()
    s = AnalysisServer(*page)
    try:
        status, _h, body = request(s, "POST", path, ask)
        assert status == 404 and "文章の読み取りに非対応" in body.decode()
    finally:
        s.stop()


# ---- the project's (mikage/input/tickets/draft) ------------------------------------------------------------------

def test_the_desk_reads_a_text_with_the_projects_choices_and_writes_nothing(world):  # noqa: F811
    p = world.project()
    options = {o["name"]: o["id"] for o in world.desk().home()["options"] if o["project"] == p}
    desk = world.desk()
    got = desk.draft({"project": p, "text": MAIL})
    assert got["set"]["kind"] == options["不具合"] and got["set"]["part"] == options["観測記録"] and got["set"]["due"] == "2026-12-29"
    assert got["dropped"] == ["お疲れ様です。", "よろしくお願いします。"] and got["notes"] == [] and desk.written == []
    assert world.desk().list({})["rows"] == []
    # (No `classification`: a mark is words like any other.)
    assert "level" not in world.desk().draft({"project": p, "text": "【極秘】地図が出ない"})["set"]
    for body, why in [({"project": "TP-NONE", "text": "a"}, "プロジェクトなし"), ({"project": p, "text": " "}, "文章が空"), ({"project": p}, "文章が空")]:
        with pytest.raises(TicketError, match=why):
            world.desk().draft(body)
    closed = world.project(createAll=False, createTeams=["TEAM-1"])
    with pytest.raises(TicketError, match="プロジェクトなし"):
        world.desk("someone").draft({"project": closed, "text": "a"})


def test_a_level_written_is_taken_up_to_the_projects_most(world, levels):  # noqa: F811
    p = world.project()
    got = world.desk().draft({"project": p, "text": "【極秘・営業】地図が出ない"})
    assert classification.split(got["set"]["level"]) == ("3", "B") and got["read"][-1] == {"field": "level", "words": "【極秘・営業】"}
    assert got["set"]["body"] == "【極秘・営業】地図が出ない"
    # (秘密 is what every ticket has by its table: nothing to fill in.)
    assert "level" not in world.desk().draft({"project": p, "text": "【秘】地図が出ない"})["set"]
    p = world.project(maxLevel="2")
    got = world.desk().draft({"project": p, "text": "【極秘】地図が出ない"})
    assert "level" not in got["set"] and len(got["notes"]) == 1 and "「秘密」まで" in got["notes"][0]
