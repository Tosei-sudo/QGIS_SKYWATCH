"""
クエリの履歴 (core/query_history.py, tsudo 2026-12-24): what the 統合データ分析 page ran on its 「SQL・SPARQL」 screen, kept in
this PC's profile, listed and called back.
"""
import http.client
import json

import pytest

from ..core import query_history
from ..core.analysis_server import AnalysisServer
from ..core.query_history import HistoryError, QueryHistory

SQL = "SELECT KIND, COUNT(*) AS N FROM TBL_OBSERVATION WHERE IMAGE_TIME >= :始め GROUP BY KIND"


class Clock:
    def __init__(self):
        self.s = 1_766_000_000.0

    def __call__(self):
        self.s += 1
        return self.s


@pytest.fixture
def history(tmp_path):
    return QueryHistory(str(tmp_path / "new" / "query_history.sqlite"), Clock())


def run(text=SQL, **more):
    return {"lang": "sql", "text": text, "values": {}, "conditions": {}, "seconds": 0.5, "rows": 3, "error": "", **more}


def test_a_query_is_kept_with_what_it_takes_to_run_it_again(history):
    history.add(run(f"\n{SQL}  ", values={"始め": "2026-12-01", "空": ""}, conditions={"TBL_OBSERVATION": "KIND = '船'", "TBL_EVENT": ""}))
    # Another start of QGIS: still there.
    [kept] = QueryHistory(history.path).items()
    assert kept["text"] == SQL and kept["lang"] == "sql" and kept["values"] == {"始め": "2026-12-01"}
    assert kept["conditions"] == {"TBL_OBSERVATION": "KIND = '船'"}
    assert (kept["rows"], kept["seconds"], kept["error"], kept["times"], kept["pinned"]) == (3, 0.5, "", 1, False)


def test_the_same_query_is_one_line_with_its_last_run(history):
    history.add(run(values={"始め": "2026-12-01"}))
    history.add(run(values={"始め": "2026-12-08"}))  # other values: another line
    history.add(run(values={"始め": "2026-12-01"}, rows=None, error="列 KIND なし", seconds=0.1))
    first, second = history.items()
    assert first["values"] == {"始め": "2026-12-01"} and first["times"] == 2
    assert (first["rows"], first["error"], first["seconds"]) == (None, "列 KIND なし", 0.1)
    assert second["times"] == 1 and first["at"] > second["at"]
    # A SPARQL of the same text is not the SQL.
    history.add(run(lang="sparql", values={"始め": "2026-12-01"}))
    assert len(history.items()) == 3


def test_a_run_told_late_keeps_its_time_and_does_not_hide_a_later_one(history):
    history.add(run(rows=9))
    later = history.items()[0]["at"]
    history.add(run(rows=1, at=later - 60_000))
    history.add(run("SELECT 1", at=later - 30_000))
    history.add(run("SELECT 2", at=later + 9e9))  # a clock ahead: now
    items = {i["text"]: i for i in history.items()}
    assert (items[SQL]["rows"], items[SQL]["at"], items[SQL]["times"]) == (9, later, 2)
    assert items["SELECT 1"]["at"] == later - 30_000 and items["SELECT 2"]["at"] < later + 60_000


def test_the_newest_are_kept_and_those_pinned(history, monkeypatch):
    monkeypatch.setattr(query_history, "MAX_ITEMS", 3)
    monkeypatch.setattr(query_history, "MAX_PINNED", 1)
    history.add(run("SELECT 0"))
    history.pin(history.items()[0]["key"], True)
    for i in range(1, 6):
        history.add(run(f"SELECT {i}"))
    assert [i["text"] for i in history.items()] == ["SELECT 5", "SELECT 4", "SELECT 3", "SELECT 0"]
    with pytest.raises(HistoryError, match="1 件まで"):
        history.pin(history.items()[0]["key"], True)
    # Run again, it stays 固定.
    history.add(run("SELECT 0"))
    assert history.items()[0]["pinned"] is True
    history.delete(history.items()[1]["key"])
    assert [i["text"] for i in history.items()] == ["SELECT 0", "SELECT 4", "SELECT 3"]
    history.clear()
    assert [i["text"] for i in history.items()] == ["SELECT 0"]
    history.pin(history.items()[0]["key"], False)
    history.clear()
    assert history.items() == []


@pytest.mark.parametrize("bad", [None, [], {}, {"lang": "js", "text": "1"}, {"lang": "sql", "text": "  "}, {"lang": "sql", "text": 5}])
def test_what_is_not_a_query_is_refused(history, bad):
    with pytest.raises(HistoryError):
        history.add(bad)
    assert history.items() == []


def test_a_query_too_long_is_refused_not_cut(history, monkeypatch):
    monkeypatch.setattr(query_history, "MAX_TEXT", 100)
    with pytest.raises(HistoryError, match="上限超過"):
        history.add(run("SELECT 1", values={"AOI": "P" * 100}))
    history.add(run("SELECT 1", values={"AOI": "P" * 50}, seconds="?", rows=True, at="x", error="な" * 1000))
    [kept] = history.items()
    assert kept["seconds"] == 0 and kept["rows"] is None and len(kept["error"]) == query_history.MAX_REASON


def ask(server, method, path, body=None, **headers):
    c = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
    c.request(method, path, body=None if body is None else json.dumps(body), headers={"Sec-Fetch-Site": "same-origin", **headers})
    r = c.getresponse()
    out = r.status, json.loads(r.read())
    c.close()
    return out


def test_the_page_keeps_and_lists_them_through_the_server(history):
    s = AnalysisServer(lambda: b"", lambda: {}, lambda u, p: {}, history=history)
    try:
        assert ask(s, "GET", "/mikage/history/list") == (200, {"items": []})
        status, value = ask(s, "POST", "/mikage/history/add", run())
        assert status == 200 and [i["text"] for i in value["items"]] == [SQL]
        key = value["items"][0]["key"]
        assert ask(s, "POST", "/mikage/history/pin", {"key": key, "pinned": True})[1]["items"][0]["pinned"] is True
        assert len(ask(s, "POST", "/mikage/history/clear", {})[1]["items"]) == 1
        assert ask(s, "POST", "/mikage/history/delete", {"key": key}) == (200, {"items": []})
        status, value = ask(s, "POST", "/mikage/history/pin", {"key": key, "pinned": True})
        assert status == 400 and "この履歴はなし" in value["error"]["message"]
        assert ask(s, "POST", "/mikage/history/add", {"lang": "sql"})[0] == 400
        assert ask(s, "POST", "/mikage/history/nothing", {})[0] == 404
        # Only the page itself, as every address of MIKAGE's.
        assert ask(s, "GET", "/mikage/history/list", **{"Sec-Fetch-Site": "cross-site"})[0] == 403
        assert ask(s, "POST", "/mikage/history/clear", {}, Origin="http://example.com")[0] == 403
    finally:
        s.stop()


def test_a_mikage_without_it_says_so():
    s = AnalysisServer(lambda: b"", lambda: {}, lambda u, p: {})
    try:
        status, value = ask(s, "GET", "/mikage/history/list")
        assert status == 404 and "履歴を残さない" in value["error"]["message"]
    finally:
        s.stop()
