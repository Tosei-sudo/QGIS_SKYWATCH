"""What 「統合データ分析（ブラウザ）」 saved and copied, in MIKAGE's audit log (core/page_audit.py, `mikage/audit`)."""
import http.client
import json
import os

import pytest

from mikage.core import audit
from mikage.core.analysis_server import AnalysisServer
from mikage.core.page_audit import MAX_EVENTS, take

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
    bad = [None, 1, {}, {"kind": "edit", "action": "web-x"}, {"kind": "export", "action": "observations-csv"}, {"kind": "export", "action": "web-X"},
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
