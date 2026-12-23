"""
ダッシュボードの「どう見せたい？」 (core/dashboard_propose.py): the page's
request read, what the model is told (the same for every ask, so it is read
once), the parts picked (the best three, none for 該当なし), the settings
asked one at a time only when they mean something, the canned answers of the
browser tests, and the server's address.
"""
import json

import pytest

from mikage.core import dashboard_propose as dp
from mikage.core import text_assist
from mikage.core.analysis_server import AnalysisServer
from mikage.tests.test_analysis_server import request

PARTS = [{"name": "棒グラフ", "about": "項目ごとの数の比較"}, {"name": "地図", "about": "記録の位置"}, {"name": "表", "about": ""}, {"name": "衛星の位置"}]
DATA = [{"name": "観測記録", "about": "1つが1行", "columns": [
    {"name": "撮像日時", "kind": "date"}, {"name": "種別", "kind": "text"}, {"name": "活動", "kind": "text"}, {"name": "長さ", "kind": "number"}]},
    {"name": "通報", "about": "1件が1行", "columns": [{"name": "通報の種類", "kind": "text"}]}]
BAR = [{"id": "group"}, {"id": "bin"}, {"id": "measure"}, {"id": "of"}, {"id": "split"}]


def _body(**more):
    return {"question": "種別ごとの数", "parts": PARTS, "data": DATA, **more}


class Picks:
    """A model of the test's own: its answers in turn, and what it was asked."""

    def __init__(self, *answers):
        self.answers, self.asked = list(answers), []

    def __call__(self, messages, begun, options, after):
        self.asked.append((list(messages), "".join(begun), list(options), after))
        return self.answers.pop(0)


def test_the_request_is_checked():
    ask = dp.ask_of(_body(question=" 種別ごとの\n数 ", part="棒グラフ", among=["観測記録"], fields=[{"id": "split", "required": True}, {"id": "split2"}][:1]))
    assert ask.question == "種別ごとの 数" and ask.parts[3] == ("衛星の位置", "") and ask.data[0].columns[0] == dp.Column("撮像日時", "date")
    assert ask.fields == (dp.Field("split", required=True),)
    # (色分け may be left out unless the page says it cannot, the others the other way.)
    assert [f.required for f in dp.ask_of(_body(fields=[{"id": "split"}, {"id": "group"}, {"id": "x", "required": False}])).fields] == [False, True, False]
    assert dp.ask_of({"parts": PARTS, "prime": True}).prime
    for body, why in [([], "JSON"), (_body(question=""), "頼みが空"), (_body(question="あ" * 201), "200 文字"), (_body(parts=[]), "parts が空"),
                      (_body(parts=[*PARTS, PARTS[0]]), "重複"), (_body(part="円グラフ"), "parts になし"), (_body(among=["画像"]), "data になし"),
                      (_body(fields=[{"id": "color"}]), "fields の id"), (_body(parts=[{"name": "あ"}] * 200), "個まで"), (_body(data=[3]), "columns")]:
        with pytest.raises(dp.ProposeError, match=why):
            dp.ask_of(body)


def test_what_the_model_is_told_first_is_the_same_for_every_ask():
    one, two = (dp.messages_of("指示", dp.ask_of(b)) for b in (_body(), _body(question="地図に", part="地図", among=["観測記録"])))
    assert one == two
    assert one[0]["content"].startswith("指示\n\n部品の一覧:\n- 棒グラフ: 項目ごとの数の比較\n- 地図: 記録の位置\n- 表\n- 衛星の位置\n- 該当なし: ")
    assert "\n- 観測記録: 1つが1行。列は 撮像日時・種別・活動・長さ\n- 通報: 1件が1行。列は 通報の種類\n" in one[0]["content"]
    # The examples: a person's turn, the model's, …, ended by the model's.
    assert [m["role"] for m in one[1:]] == ["user", "assistant"] * (len(one) // 2)


def test_the_best_three_parts_and_none_for_what_is_not_the_dashboards_work():
    pick = Picks("地図", "衛星の位置", "表")
    assert dp.answer(dp.ask_of(_body()), "指示", pick) == {"picks": ["地図", "衛星の位置", "表"]}
    assert pick.asked[0][2] == ["棒グラフ", "地図", "表", "衛星の位置", "該当なし"] and pick.asked[0][0][-1]["content"] == "種別ごとの数"
    # (該当なし is asked only first; what was taken is not offered again.)
    assert [a[2] for a in pick.asked[1:]] == [["棒グラフ", "表", "衛星の位置"], ["棒グラフ", "表"]]
    assert dp.answer(dp.ask_of(_body()), "指示", Picks("該当なし")) == {"picks": []}
    with pytest.raises(dp.ProposeError, match="一覧になし"):
        dp.answer(dp.ask_of(_body()), "指示", Picks("ない部品"))


def test_the_settings_are_asked_one_at_a_time_when_they_mean_something():
    pick = Picks("観測記録", "撮像日時", "月ごと", "平均", "種別")
    ask = dp.ask_of(_body(part="棒グラフ", among=["観測記録", "通報"], fields=BAR))
    # 値の列: the only number of the data, not asked.
    assert dp.answer(ask, "指示", pick) == {"settings": {"data": "観測記録", "group": "撮像日時", "bin": "月ごと", "measure": "平均", "of": "長さ", "split": "種別"}}
    messages, begun, options, after = pick.asked[-1]
    assert messages[-4:] == [{"role": "assistant", "content": "棒グラフ"}, {"role": "user", "content": "データは？"}, {"role": "assistant", "content": "観測記録"},
                             {"role": "user", "content": "列: 撮像日時（日時）・種別・活動・長さ（数）\n設定は？"}]
    assert begun == '{"項目": "撮像日時", "まとめ方": "月ごと", "値": "平均", "値の列": "長さ", "色分け": "' and after == '"' and options == ["なし", "種別", "活動"]
    # A column of words: no まとめ方; 件数: no 値の列; なし: left out.
    pick = Picks("観測記録", "種別", "件数", "なし")
    assert dp.fill(ask, "指示", pick) == {"data": "観測記録", "group": "種別", "measure": "件数"}
    # One data, one column: nothing to ask but the value (no numbers: counts only) …
    pick = Picks("種類の数")
    assert dp.fill(dp.ask_of(_body(part="棒グラフ", among=["通報"], fields=BAR)), "指示", pick) == {"data": "通報", "group": "通報の種類", "measure": "種類の数"}
    assert pick.asked[0][2] == ["件数", "種類の数"]


def test_a_choice_a_kind_of_column_and_what_cannot_be_left_out():
    pick = Picks("地図")
    ask = dp.ask_of(_body(part="衛星の位置", fields=[{"id": "choice", "options": ["表", "地図"]}]))
    assert dp.fill(ask, "指示", pick) == {"choice": "地図"} and pick.asked[0][0][-1]["content"] == "設定は？"
    pick = Picks("種別", "活動")
    ask = dp.ask_of(_body(part="棒グラフ", among=["観測記録"], fields=[{"id": "group", "kinds": ["text"]}, {"id": "split", "required": True}]))
    assert dp.fill(ask, "指示", pick) == {"data": "観測記録", "group": "種別", "split": "活動"}
    assert pick.asked[0][2] == ["種別", "活動"] and len(pick.asked) == 1 or pick.asked[1][2] == ["活動"]
    pick = Picks("なし", "件数")
    ask = dp.ask_of(_body(part="表", among=["観測記録"], fields=[{"id": "group", "required": False}, {"id": "bin"}, {"id": "measure"}]))
    assert dp.fill(ask, "指示", pick) == {"data": "観測記録", "measure": "件数"} and pick.asked[0][2][0] == "なし"


def test_the_task_is_offered_when_a_model_is_given():
    assert "dashboardPart" in text_assist.TASKS and text_assist.TASK_LABELS["dashboardPart"] == "部品の提案"
    problems = []
    s = text_assist.text_assist_settings_of({"models": {"pc": "models/gemma-4-e4b"}, "tasks": {"dashboardPart": "pc"}}, problems)
    assert problems == []
    assert s.task("dashboardPart").prompt == dp.PROMPT and s.model_for("dashboardPart").name == "pc" and s.model_for("chat") is None


def test_the_audit_log_keeps_what_was_chosen():
    ask = dp.ask_of(_body())
    assert dp.audit_detail({"picks": ["表"]}, ask, "pc", 1.26) == {"model": "pc", "seconds": 1.3, "picks": ["表"]}
    filled = dp.ask_of(_body(part="表"))
    assert dp.audit_detail(None, filled, "pc", 0, "取消") == {"model": "pc", "seconds": 0, "part": "表", "refused": "取消"}


def test_canned_answers_for_the_browser_tests():
    propose = dp.canned({"種別ごとの数": {"picks": ["棒グラフ", "ない部品", "表"], "settings": {"棒グラフ": {"data": "観測記録", "group": "種別"}}}})
    assert propose(_body()) == {"picks": ["棒グラフ", "表"]}
    assert propose(_body(part="棒グラフ")) == {"settings": {"data": "観測記録", "group": "種別"}} and propose(_body(part="表")) == {"settings": {}}
    assert propose(_body(question="天気")) == {"picks": []} and propose(_body(prime=True)) == {"ready": True}


def test_the_servers_address():
    page = (lambda: b"<!doctype html>", lambda: {"name": "", "config": {}, "problem": ""}, lambda u, p: {})
    s = AnalysisServer(*page, propose=dp.canned({"q": {"picks": ["表"]}}))
    try:
        path = "/mikage/propose"
        status, _h, body = request(s, "POST", path, _body(question="q"), headers={"Origin": f"http://127.0.0.1:{s.port}"})
        assert status == 200 and json.loads(body) == {"picks": ["表"]}
        status, _h, body = request(s, "POST", path, _body(question=""))
        assert status == 200 and json.loads(body)["error"]["message"] == "頼みが空（どう見せたいかを言葉で書く）"
        assert request(s, "POST", path, _body(), headers={"Origin": "https://evil.example"})[0] == 403
        assert request(s, "POST", path, _body(), headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
        assert request(s, "GET", path)[0] == 404 and request(s, "POST", path, b"{nope")[0] == 400
    finally:
        s.stop()
    s = AnalysisServer(*page)
    try:
        status, _h, body = request(s, "POST", "/mikage/propose", _body())
        assert status == 404 and "部品を提案しない" in body.decode()
    finally:
        s.stop()


def test_the_data_are_told_with_their_columns():
    # (2026-12-23: without them 「平均のオフナディア角」 was looked for in 観測記録, 18 of 24 asks right.)
    many = [{"name": f"列{i}", "kind": "text"} for i in range(dp.LISTED_COLUMNS + 3)]
    ask = dp.ask_of({"parts": PARTS, "prime": True, "data": [*DATA, {"name": "広い表", "columns": many}, {"name": "列なし", "about": "1件が1行"}]})
    told = dp.messages_of(dp.PROMPT, ask)[0]["content"].splitlines()
    assert "- 通報: 1件が1行。列は 通報の種類" in told
    assert "- 列なし: 1件が1行" in told
    wide = next(line for line in told if line.startswith("- 広い表"))
    assert wide.endswith(f"・列{dp.LISTED_COLUMNS - 1}・…")
