"""
ダッシュボードの「言葉で作る」 in QGIS (qgis_io/dashboard_words_io.py) with
「ミカゲと話す」's test model and tables (tests/test_qgis_chat.py): the panel's
SQL written by the model (told it is a panel), the records deleted left out
and the place joined, an SQL refused asked again once, the model's 「NG」
said, asked from the server's thread, and the audit log's line.
"""
import threading

import pytest

pytest.importorskip("qgis.core")

from mikage.core import dashboard_words as dw  # noqa: E402
from mikage.qgis_io.dashboard_words_io import DashboardWords  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.test_qgis_chat import _model, plugin, records  # noqa: E402, F401 (the fixtures)


def _from_the_server(words, body):
    """`words(body)` in a thread of its own (as the server asks), QGIS's events run meanwhile: (value, error)."""
    out = []

    def ask():
        try:
            out.append((words(body), ""))
        except dw.WordsError as error:
            out.append((None, str(error)))

    thread = threading.Thread(target=ask)
    thread.start()
    assert wait_for(lambda: out, 20000)
    thread.join(5)
    return out[0]


def test_a_panel_asked_in_words_is_written_by_the_chats_model(plugin, records):
    p, _iface, _fake, _tmp = plugin
    loaded = _model(p, ["SELECT PLACE_NAME, COUNT(*) FROM TBL_OBSERVATION GROUP BY PLACE_NAME"])
    words = DashboardWords(p.context)
    assert words.offered
    value, error = _from_the_server(words, {"question": "地名ごとの記録の数を地図に"})
    assert error == "" and value["title"] == "地名ごとの記録の数"
    assert value["written"] == "SELECT PLACE_NAME, COUNT(*) FROM TBL_OBSERVATION GROUP BY PLACE_NAME"
    assert "TBL_OBSERVATION.DELETED_AT IS NULL" in value["sql"] and "JOIN TBL_NAMED_AREA _place" in value["sql"]
    # 「ミカゲと話す」's instructions (the tables and their values), the words, then what a panel needs.
    conversation = loaded[0].asked[0][0]
    assert "PLACE_NAME 記録の地名（呉・舞鶴）" in conversation[0]["content"]
    assert conversation[-1] == {"role": "user", "content": "地名ごとの記録の数を地図に\n" + dw.PANEL_NOTE}
    (kind, action, target, kw), = records
    assert (kind, action, target) == ("chat", "dashboard", "地名ごとの記録の数を地図に")
    assert kw["result"] == "ok" and kw["detail"]["sql"] == value["sql"] and kw["detail"]["model"] == "pc"


def test_an_sql_refused_is_asked_again_once_and_a_no_is_said(plugin, records):
    p, _iface, _fake, _tmp = plugin
    loaded = _model(p, ["SELECT * FROM TBL_SATELLITE_OUTAGE", "SELECT COUNT(*) FROM TBL_OBSERVATION"])
    words = DashboardWords(p.context)
    value, error = _from_the_server(words, {"question": "記録の数"})
    assert error == "" and value["sql"] == "SELECT COUNT(*) FROM TBL_OBSERVATION WHERE (TBL_OBSERVATION.DELETED_AT IS NULL)"
    retry = loaded[0].asked[1][0]
    assert retry[-2]["content"] == "SELECT * FROM TBL_SATELLITE_OUTAGE" and "TBL_SATELLITE_OUTAGE" in retry[-1]["content"]
    # The page's own error (SQLite's) given back: the model is told it.
    loaded = _model(p, ["SELECT COUNT(*) FROM TBL_OBSERVATION"])
    value, error = _from_the_server(words, {"question": "記録の数", "written": "SELECT NOPE FROM TBL_OBSERVATION",
                                            "error": "no such column: NOPE"})
    assert error == "" and loaded[0].asked[0][0][-1]["content"].startswith("この SQL はエラーになった: no such column: NOPE")
    _model(p, ["NG: 天気のデータはつながっていません"])
    value, error = _from_the_server(words, {"question": "来週の天気"})
    assert value is None and error == "この問いには表からの回答不可（生成 AI: 天気のデータはつながっていません）"
    assert [kw["result"] for *_k, kw in records] == ["ok", "ok", "error"]
    assert records[-1][3]["detail"]["refused"] == error
