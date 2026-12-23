"""
ダッシュボードの「言葉で作る」 (core/dashboard_words.py): the request read,
the conversation (「ミカゲと話す」's, told it is a panel, no earlier
questions, the page's error given back), the SQL checked and given back with
the records deleted left out and the place joined (the same rows as
「ミカゲと話す」 counts), the title, the canned answers of the browser tests,
and the server's address.
"""
import json

import pytest

from mikage.core import dashboard_words as dw
from mikage.core import data_chat as dc
from mikage.core.analysis_server import AnalysisServer
from mikage.core.text_assist import task_of
from mikage.tests.test_analysis_server import request
from mikage.tests.test_data_chat import NOW, _db, _schema


def test_the_request_is_checked():
    assert dw.ask_of({"question": "  月ごとの 記録の数\n"}) == dw.WordsAsk("月ごとの 記録の数")
    ask = dw.ask_of({"question": "q", "written": " SELECT 1 ", "error": "no such column:\n X"})
    assert ask == dw.WordsAsk("q", "SELECT 1", "no such column: X")
    for body, why in [([], "JSON"), ({"question": 3}, "文字列"), ({"question": " "}, "空"), ({"question": "あ" * 201}, "200 文字"),
                      ({"question": "q", "written": "SELECT 1"}, "2 つそろえて"), ({"question": "q", "written": "x" * 8001, "error": "e"}, "SQL が長すぎる")]:
        with pytest.raises(dw.WordsError, match=why):
            dw.ask_of(body)


def test_the_conversation_is_the_chats_told_it_is_a_panel():
    task = task_of("chat", "pc")
    schema = _schema()
    m = dw.messages_of(task, schema, dc.Periods(NOW), dw.WordsAsk("月ごとの記録の数を棒グラフで"))
    chat = dc.sql_messages(task, schema, dc.Periods(NOW), "月ごとの記録の数を棒グラフで")
    # The same instructions and examples (kept read for both), no earlier questions; the words then what a panel needs.
    assert m[:-1] == chat[:-1] and m[-1]["content"] == "月ごとの記録の数を棒グラフで\n" + dw.PANEL_NOTE
    again = dw.messages_of(task, schema, dc.Periods(NOW), dw.WordsAsk("q", "SELECT NOPE FROM TBL_OBSERVATION", "no such column: NOPE"))
    assert again[-2] == {"role": "assistant", "content": "SELECT NOPE FROM TBL_OBSERVATION"} and "no such column: NOPE" in again[-1]["content"]


def test_the_sql_given_back_leaves_the_deleted_records_out_and_joins_the_place():
    schema = _schema()
    ask = dw.WordsAsk("地名ごとの記録の数を地図に")
    value = dw.panel_of("```sql\nSELECT PLACE_NAME, COUNT(*) AS n FROM TBL_OBSERVATION GROUP BY PLACE_NAME ORDER BY n DESC;\n```", schema, ask)
    assert value["written"] == "SELECT PLACE_NAME, COUNT(*) AS n FROM TBL_OBSERVATION GROUP BY PLACE_NAME ORDER BY n DESC"
    assert value["title"] == "地名ごとの記録の数"
    assert "TBL_OBSERVATION.DELETED_AT IS NULL" in value["sql"] and "JOIN TBL_NAMED_AREA _place" in value["sql"]
    # Run as the page runs it (its tables as the server has them, deleted records too): 「ミカゲと話す」's rows.
    assert set(_db().execute(value["sql"]).fetchall()) == {(None, 1), ("呉", 2), ("舞鶴", 2)}
    with pytest.raises(dw.WordsError, match="天気のデータなし"):
        dw.panel_of("NG: 天気のデータなし", schema, ask)
    with pytest.raises(dc.ChatError, match="TBL_SATELLITE_OUTAGE"):
        dw.panel_of("SELECT * FROM TBL_SATELLITE_OUTAGE", schema, ask)


@pytest.mark.parametrize("sql, expected", [
    ("SELECT COUNT(*) FROM TBL_OBSERVATION", 5),
    ("SELECT COUNT(*) FROM TBL_OBSERVATION o WHERE KIND LIKE '船舶%' OR KIND = '車両'", 4),
    ("SELECT COUNT(*) FROM (SELECT KIND FROM TBL_OBSERVATION GROUP BY KIND)", 4),
    ("SELECT COUNT(*) FROM TBL_OBSERVATION a, TBL_OBSERVATION b WHERE a.OBS_ID = b.OBS_ID", 5),
    ("SELECT COUNT(*) FROM TBL_NAMED_AREA", 2),
])
def test_the_read_conditions_go_in_every_select_that_reads_the_table(sql, expected):
    schema = _schema()
    assert _db().execute(dc.with_conditions(sql, schema)).fetchone()[0] == expected


@pytest.mark.parametrize("words, title", [
    ("月ごとの観測記録の数を折れ線グラフで見せて", "月ごとの観測記録の数"), ("種別ごとの件数を棒グラフにしてください", "種別ごとの件数"),
    ("今月の記録は何件？", "今月の記録は何件"), ("依頼の一覧を表で", "依頼の一覧"), ("新着の判読率の推移", "新着の判読率の推移"),
    ("あ" * 60, "あ" * 39 + "…"),
])
def test_the_title_leaves_out_how_it_asks(words, title):
    assert dw.title_of(words) == title


def test_canned_answers_for_the_browser_tests():
    words = dw.canned({"記録の数": "SELECT COUNT(*) FROM TBL_OBSERVATION", "直す": ["SELECT NOPE", "SELECT 1"]})
    assert words({"question": "記録の数"}) == {"sql": "SELECT COUNT(*) FROM TBL_OBSERVATION", "written": "SELECT COUNT(*) FROM TBL_OBSERVATION",
                                               "title": "記録の数"}
    assert words({"question": "直す"})["sql"] == "SELECT NOPE"
    assert words({"question": "直す", "written": "SELECT NOPE", "error": "no such column"})["sql"] == "SELECT 1"
    with pytest.raises(dw.WordsError, match="回答不可"):
        words({"question": "天気"})


def test_the_servers_address():
    asked = []

    def words(body):
        asked.append(body)
        if body.get("question") == "boom":
            raise dw.WordsError("この問いには表からの回答不可（生成 AI: 天気なし）")
        return {"sql": "SELECT 1", "written": "SELECT 1", "title": "t"}

    s = AnalysisServer(lambda: b"<!doctype html>", lambda: {"name": "", "config": {}, "problem": ""}, lambda u, p: {}, words=words)
    try:
        path = "/mikage/words"
        status, _h, body = request(s, "POST", path, {"question": "q"}, headers={"Origin": f"http://127.0.0.1:{s.port}"})
        assert status == 200 and json.loads(body) == {"sql": "SELECT 1", "written": "SELECT 1", "title": "t"}
        status, _h, body = request(s, "POST", path, {"question": "boom"})
        assert status == 200 and json.loads(body)["error"]["message"] == "この問いには表からの回答不可（生成 AI: 天気なし）"
        # Another site's page (by its Origin, by what the browser says), a GET: refused before the model is asked.
        assert request(s, "POST", path, {"question": "q"}, headers={"Origin": "https://evil.example"})[0] == 403
        assert request(s, "GET", path)[0] == 404
        assert request(s, "POST", "/mikage/words", {"question": "q"}, headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
        assert request(s, "POST", path, b"{nope")[0] == 400
        assert asked == [{"question": "q"}, {"question": "boom"}]
    finally:
        s.stop()
    s = AnalysisServer(lambda: b"<!doctype html>", lambda: {"name": "", "config": {}, "problem": ""}, lambda u, p: {})
    try:
        status, _h, body = request(s, "POST", "/mikage/words", {"question": "q"})
        assert status == 404 and "言葉でパネルを作らない" in body.decode()
    finally:
        s.stop()
