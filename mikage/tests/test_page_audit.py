"""What 「統合データ分析（ブラウザ）」 saved and copied, in MIKAGE's audit log (core/page_audit.py, `mikage/audit`)."""
import http.client
import json
import os
from datetime import datetime

import pytest

from mikage.core import audit
from mikage.core.analysis_server import AnalysisServer
from mikage.core.esri import EsriError
from mikage.core.page_audit import MAX_EVENTS, broke, refused, take

HASH = "a" * 64


@pytest.fixture
def log(tmp_path):
    found = audit.AuditLog(str(tmp_path), audit.AuditSettings(), session="s", computer="PC", user="tsudo")
    audit.set_log(found)

    def lines():
        found.write_queued()
        return [json.loads(line) for name in sorted(os.listdir(tmp_path)) if name.endswith(".jsonl") for line in open(tmp_path / name, encoding="utf-8")]

    yield lines
    audit.set_log(None)


def test_a_file_saved_is_a_line_as_mikage_writes_its_own(log):
    assert take({"events": [{"kind": "export", "action": "web-sql-csv", "name": "【機2】結果_20261223_2200.csv", "bytes": 1234, "sha256": HASH,
                             "count": 12, "level": "機密性2", "tables": ["TBL_OBSERVATION", "TBL_REFERENCE_INFO"]}]}) == {"taken": 1}
    line, = log()
    assert (line["kind"], line["action"], line["target"], line["count"], line["user"], line["computer"]) == (
        "export", "web-sql-csv", "【機2】結果_20261223_2200.csv", 12, "tsudo", "PC")
    assert line["detail"] == {"page": "統合データ分析", "bytes": 1234, "sha256": HASH, "level": "機密性2",
                              "tables": ["TBL_OBSERVATION", "TBL_REFERENCE_INFO"]}


def test_a_copy_and_one_told_later(log):
    assert take({"events": [{"kind": "copy", "action": "web-sql-copy", "chars": 40, "sha256": HASH, "count": 3},
                            {"kind": "export", "action": "web-map-png", "name": "地図.png", "late": 600}]}) == {"taken": 2}
    copied, late = log()
    assert copied["kind"] == "copy" and "target" not in copied and copied["detail"] == {"page": "統合データ分析", "chars": 40, "sha256": HASH}
    assert late["detail"]["at"] < late["time"], "when it was saved: MIKAGE was closed then"


def test_only_what_the_page_saves_and_copies_is_taken(log):
    bad = [None, 1, {}, {"kind": "edit", "action": "web-x"}, {"kind": "error", "action": "web-x"}, {"kind": "open", "action": "image"},
           {"kind": "session", "action": "web-x"}, {"kind": ["error"], "action": "web-read"}, {"kind": "export", "action": "observations-csv"}, {"kind": "export", "action": "web-X"},
           {"kind": "export", "action": 3}, {"kind": "export", "action": "web-" + "a" * 100}]
    assert take({"events": bad}) == {"taken": 0}
    odd = {"kind": "export", "action": "web-x", "name": "a\n" + "b" * 1000, "bytes": -1, "sha256": "x", "count": True, "level": 3, "tables": "T"}
    assert take({"events": [odd]}) == {"taken": 1}
    line, = log()
    assert line["target"].startswith("a b") and len(line["target"]) == 260 and "count" not in line and line["detail"] == {"page": "統合データ分析"}
    assert take({"events": [{"kind": "copy", "action": "web-x"}] * (MAX_EVENTS + 5)}) == {"taken": MAX_EVENTS}
    for body in (None, [], {}, {"events": {}}):
        with pytest.raises(ValueError):
            take(body)


def test_the_window_answers_the_page_only(log):
    server = AnalysisServer(lambda: b"", lambda: {"config": {}}, lambda url, params: {})
    try:
        def post(body, **headers):
            c = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
            c.request("POST", "/mikage/audit", json.dumps(body).encode(), {"Sec-Fetch-Site": "same-origin", **headers})
            r = c.getresponse()
            out = r.status, json.loads(r.read())
            c.close()
            return out

        assert post({"events": [{"kind": "export", "action": "web-x", "name": "a"}]}) == (200, {"taken": 1})
        assert post({"events": 1})[0] == 400
        assert post({"events": []}, **{"Sec-Fetch-Site": "cross-site"})[0] == 403
        assert post({"events": []}, Origin="http://127.0.0.1:1")[0] == 403
        assert len(log()) == 1
    finally:
        server.stop()


# ---- errors and operations (2026-12-24) -----------------------------------------------------------------

LAYER = "https://gis.example/arcgis/rest/services/Observations/FeatureServer/0/query"


def test_an_error_the_page_tells(log):
    assert take({"events": [{"kind": "error", "action": "web-read", "name": LAYER + "?token=abc", "message": "Unable to perform query. token=abc",
                             "screen": "ダッシュボード「朝の確認」", "panels": ["件数", 3, "推移"], "version": "2026-12-24", "ms": 1234.6, "late": 2.5}]}) == {"taken": 1}
    line, = log()
    assert (line["kind"], line["action"], line["target"], line["result"], line["user"]) == ("error", "web-read", LAYER, "error", "tsudo")
    assert line["error"] == "Unable to perform query. token=…"
    at = line["detail"].pop("at")
    assert line["detail"] == {"page": "統合データ分析", "screen": "ダッシュボード「朝の確認」", "panels": ["件数", "推移"], "version": "2026-12-24", "ms": 1234}
    seconds = datetime.fromisoformat(line["time"]).timestamp() - datetime.fromisoformat(at).timestamp()
    assert 2.4 < seconds < 2.7, "to the millisecond: ログ分析 looks for the server's lines of that moment"


def test_an_error_again_is_counted_and_one_counted_by_the_page_is_written_as_it_is(log):
    one = {"kind": "error", "action": "web-script", "message": "x is undefined", "trace": "TypeError: x is undefined\n at f (1:2)"}
    assert take({"events": [one, one, {**one, "repeated": 7}]}) == {"taken": 3}
    first, counted = log()
    assert first["detail"] == {"page": "統合データ分析", "traceback": one["trace"]}
    assert counted["detail"]["repeated"] == 7 and counted["error"] == "x is undefined"


def test_the_operations_the_page_tells(log):
    tool = "https://gis.example/arcgis/rest/services/Etl/GPServer"
    assert take({"events": [{"kind": "open", "action": "web-dashboard", "name": "朝の確認", "id": "D1"},
                            {"kind": "edit", "action": "web-publish", "name": tool, "result": "ok", "ms": 9000},
                            {"kind": "edit", "action": "web-daily", "name": tool, "result": "error", "message": "計算が失敗"}]}) == {"taken": 3}
    opened, published, daily = log()
    assert (opened["kind"], opened["target"], opened["detail"]) == ("open", "朝の確認", {"page": "統合データ分析", "id": "D1"})
    assert (published["kind"], published["target"], published["result"], published["detail"]["ms"]) == ("edit", tool, "ok", 9000)
    assert (daily["result"], daily["error"]) == ("error", "計算が失敗")


def test_what_mikage_does_for_the_page_says_so(log):
    params = {"adds": json.dumps([{"attributes": {"A": 1}}])}
    with audit.from_page():
        audit.esri_request(LAYER.replace("/query", "/applyEdits"), params, {"addResults": [{"objectId": 5, "success": True}]})
        audit.error("task", "", "x")
        audit.error("task", "", "x")
    audit.esri_request(LAYER.replace("/query", "/applyEdits"), params, {"addResults": [{"objectId": 6, "success": True}]})
    web, error, own = log()
    assert web["ids"] == [5] and web["detail"]["page"] == "統合データ分析"
    assert error["detail"]["page"] == "統合データ分析"
    assert own["ids"] == [6] and "detail" not in own
    audit.current().write([], final=True)
    assert log()[-1]["detail"] == {"page": "統合データ分析", "repeated": 1}


def test_what_mikage_could_not_do_for_the_page(log):
    class Parts:
        def handle(self, method, path, query, body):
            if path == "/server":
                raise EsriError("サーバーが受け付けない", detail="ORA-01438")
            raise KeyError("ID")

    server = AnalysisServer(lambda: b"", lambda: {"config": {}}, lambda url, params: {}, inputs=Parts())
    try:
        for path in ("server", "own?x=1"):
            c = http.client.HTTPConnection("127.0.0.1", server.port, timeout=10)
            c.request("GET", f"/mikage/input/{path}", headers={"Sec-Fetch-Site": "same-origin"})
            r = c.getresponse()
            assert r.status == 500 and json.loads(r.read())["error"]["message"]
            c.close()
    finally:
        server.stop()
    refusal, own = log()
    assert (refusal["action"], refusal["target"]) == ("web-window", "/mikage/input/server") and "ORA-01438" in refusal["error"]
    assert refusal["detail"]["page"] == "統合データ分析" and refusal["detail"]["ms"] >= 0 and "traceback" not in refusal["detail"]
    assert own["target"] == "/mikage/input/own" and "KeyError" in own["detail"]["traceback"]


def test_only_a_refusal_with_a_failure_behind_it_is_recorded(log):
    def said(behind=None):
        try:
            try:
                if behind is not None:
                    raise behind
            except Exception as error:
                raise ValueError(f"保存に失敗: {error}") from None
            raise ValueError("理由を入力")
        except ValueError as error:
            return error

    refused("/mikage/input/x", said())
    refused("/mikage/input/x", said(ValueError("日付でない")))
    broke("/mikage/feed/thumb", EsriError("なし"))
    assert log() == []
    refused("/mikage/input/x", said(EsriError("つながらない")))
    refused("/mikage/input/x", said(PermissionError(13, "書けない")))
    assert [line["error"] for line in log()] == ["保存に失敗: つながらない", "保存に失敗: [Errno 13] 書けない"]
