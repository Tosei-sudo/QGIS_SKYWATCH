"""
ダッシュボードの入力 (core/dash_inputs, tsudo 2026-12-19): what a dashboard's 入力
parts ask MIKAGE to write, against the Esri stand-in (mock_esri) with the
settings file it writes, as `python3 -m mikage.core.analysis_server` serves
them (PlainInputEnv), and their addresses on the page's server.
"""
from __future__ import annotations

import http.client
import json
import threading
from http.server import ThreadingHTTPServer

import pytest

from mikage.core import classification
from mikage.core.analysis_server import AnalysisServer, _ask_directly
from mikage.core.config import load_jsonc
from mikage.core.dash_inputs import PARTS, Inputs, handover
from mikage.core.dash_inputs.plain import PlainInputEnv
from mikage.core.obs.handover import level_of
from mikage.core.training import sample
from mikage.core.training import server as mock_esri


@pytest.fixture
def mock(tmp_path, monkeypatch):
    """The mock with its sample data on a free port: (base URL, the settings file's value)."""
    monkeypatch.setenv("USERNAME", "tester")
    store = mock_esri.Store(str(tmp_path / "mock.sqlite"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), mock_esri.make_handler(mock_esri.Service(store, log=lambda *_: None), str(tmp_path),
                                                                          quiet=True))
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    mock_esri.load_services(store, sample.services(str(tmp_path), base))
    path = str(tmp_path / "config.mock.jsonc")
    sample.write_config(path, base, str(tmp_path))
    with open(path, encoding="utf-8") as f:
        config = load_jsonc(f.read())
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield base, config
    httpd.shutdown()
    httpd.server_close()


def inputs_of(config, roles=None):
    env = PlainInputEnv(lambda: {"config": config}, _ask_directly, roles)
    return Inputs(env), env


def call(inputs, path, body=None):
    status, value = inputs.handle("GET" if body is None else "POST", path, {}, body)
    return status, value


def first_image(env) -> str:
    c = env.config().image_catalogs[0]
    rows = env.client().query_all(c.url, "1=1", None, geometry=False, limit=1, cut=True)
    return str(rows[0]["attributes"][c.fields["id"]])


def test_the_page_learns_the_parts_and_who_writes(mock):
    _base, config = mock
    inputs, _env = inputs_of(config)
    status, value = call(inputs, "/state")
    assert status == 200 and value["problem"] == "" and value["user"] == "tester"
    assert list(value["parts"]) == list(PARTS) and all(p["ok"] for p in value["parts"].values())
    review = value["parts"]["review"]
    assert review["label"] == "画像の評価" and review["ratings"] == ["可", "一部", "不可"] and review["steps"][0] == 100 and review["canSave"]
    assert value["parts"]["check"]["which"][0] == ["open", "確認待ち・確認中"]
    # A part not set up in the settings file: not offered, why told; an address of none: 404
    status, value = call(inputs_of({**config, "imageReviews": None})[0], "/state")
    assert not value["parts"]["review"]["ok"] and "imageReviews" in value["parts"]["review"]["why"]
    assert call(inputs, "/nothing/form", {})[0] == 404 and call(inputs, "/review/nothing", {})[0] == 404


def test_rating_an_image_by_named_area_as_the_window_does(mock):
    _base, config = mock
    inputs, env = inputs_of(config)
    image = first_image(env)
    status, form = call(inputs, "/review/form", {"image": {"id": image}})
    assert status == 200 and form["image"]["found"] and form["image"]["footprint"]
    rows = form["rows"]
    assert rows[0]["name"] == "画像全体" and rows[0]["whole"] and len(rows) > 1 and not any(r["saved"] for r in rows)
    named = rows[1]
    sent = [{"key": "", "rating": "一部", "visible": 60, "reasons": ["雲"], "note": "北側に雲"},
            {"key": named["key"], "rating": "不可", "visible": 0, "reasons": ["霞", "霞"], "note": ""},
            {"key": "どこにもない", "rating": "可"}]
    status, saved = call(inputs, "/review/save", {"image": {"id": image}, "rows": sent})
    assert status == 200 and saved["ok"] and saved["added"] == 2 and saved["wrote"] == [config["imageReviews"]]
    by_key = {r["key"]: r for r in saved["rows"]}
    assert by_key[""]["rating"] == "一部" and by_key[""]["visible"] == 60 and by_key[""]["by"] == "tester" and by_key[""]["saved"]
    assert by_key[named["key"]]["rating"] == "不可" and by_key[named["key"]]["reasons"] == ["霞"]
    assert ("review", [image]) in env.changes
    # Put back to empty: its row deleted; the same key again: written over
    status, saved = call(inputs, "/review/save", {"image": {"id": image}, "rows": [
        {"key": "", "rating": "可", "visible": 100}, {"key": named["key"], "rating": ""}]})
    assert status == 200 and (saved["updated"], saved["deleted"]) == (1, 1) and saved["summary"] == "評価: 画像全体 可（可視率 100%）"
    # Nothing to change, an image of no catalog (画像全体 only), and someone without the role
    assert call(inputs, "/review/save", {"image": {"id": image}, "rows": [{"key": "x", "rating": "可"}]})[0] == 400
    status, form = call(inputs, "/review/form", {"image": {"id": "NO-SUCH", "time": 1797000000000}})
    assert status == 200 and not form["image"]["found"] and [r["name"] for r in form["rows"]] == ["画像全体"]
    inputs_ai, _ = inputs_of(config, roles=["TRAINER"])
    status, refused = call(inputs_ai, "/review/save", {"image": {"id": image}, "rows": [{"key": "", "rating": "可"}]})
    assert status == 400 and "担当" in refused["error"]["message"]


def test_rating_only_the_named_areas_of_the_rule(mock):
    """画像の評価に出す地域の基準 (imageReviews.areas): the same rows as the window, the others when the page asks."""
    _base, config = mock
    every, env = inputs_of(config)
    image = first_image(env)
    rows = call(every, "/review/form", {"image": {"id": image}})[1]["rows"]
    assert len(rows) > 2 and not any(r["outside"] for r in rows)
    inputs, _env = inputs_of({**config, "imageReviews": {"url": config["imageReviews"], "areas": {"kinds": ["港"]}}})
    form = call(inputs, "/review/form", {"image": {"id": image}})[1]
    assert [r["name"] for r in form["rows"]] == ["画像全体", "横須賀港"] and form["rule"] == "種類 港"
    assert form["notes"][0] == "地名 1 件（基準: 種類 港）"
    # 「基準外も表示」: the others after them, one of them rated (known only when asked for).
    asked = call(inputs, "/review/form", {"image": {"id": image}, "outside": True})[1]["rows"]
    others = [r["key"] for r in asked if r["outside"]]
    assert others and {r["key"] for r in asked} == {r["key"] for r in rows}
    one = [{"key": others[0], "rating": "可", "visible": 100}]
    assert call(inputs, "/review/save", {"image": {"id": image}, "rows": one})[0] == 400
    saved = call(inputs, "/review/save", {"image": {"id": image}, "rows": one, "outside": True})[1]
    assert saved["ok"] and saved["added"] == 1 and saved["rule"] == form["rule"]
    # Rated: listed from now on without asking, and cleared so.
    again = call(inputs, "/review/form", {"image": {"id": image}})[1]["rows"]
    assert [r["key"] for r in again if r["saved"]] == [others[0]] and not again[-1]["outside"]
    cleared = call(inputs, "/review/save", {"image": {"id": image}, "rows": [{"key": others[0], "rating": ""}]})[1]
    assert cleared["ok"] and cleared["deleted"] == 1


def test_marking_done_and_taking_an_image(mock):
    _base, config = mock
    inputs, env = inputs_of(config)
    image = first_image(env)
    status, value = call(inputs, "/work/status", {"images": [image, image, ""]})
    assert status == 200 and list(value["items"]) == [image] and value["items"][image]["marked"] is False
    status, value = call(inputs, "/work/done", {"images": [{"id": image, "catalog": "モック画像カタログ"}], "done": True})
    assert status == 200 and value["items"][image]["marked"] and value["items"][image]["done"] > 0
    assert value["wrote"] == [config["imageDone"]]
    status, value = call(inputs, "/work/take", {"image": {"id": image}})
    assert status == 200 and value["items"][image]["mine"] == "作業中" and value["items"][image]["holders"][0]["who"] == "tester"
    status, value = call(inputs, "/work/hold", {"image": {"id": image}, "hold": True})
    assert value["items"][image]["mine"] == "保留"
    status, value = call(inputs, "/work/release", {"image": {"id": image}})
    assert status == 200 and value["items"][image]["holders"] == []
    assert call(inputs, "/work/release", {"image": {"id": image}})[0] == 400
    status, value = call(inputs, "/work/done", {"images": [image], "done": False})
    assert value["items"][image]["marked"] is False
    # 画像ごとに 1 人 (exclusive): someone else's image refused, who holds it said
    exclusive = {**config, "assignments": {"url": config["assignments"], "mode": "exclusive"}}
    other, _ = inputs_of(exclusive)
    env.client().apply_edits(config["assignments"], adds=[{"attributes": {"IMAGE_ID": image, "ASSIGNEE": "sato", "STATUS": "作業中"}}])
    status, refused = call(other, "/work/take", {"image": {"id": image}})
    assert status == 400 and "sato" in refused["error"]["message"]


def test_reviewing_records_through_the_book(mock):
    from mikage.core.obs.api import reviews as rv

    _base, config = mock
    inputs, env = inputs_of(config)
    book = env.book()
    store = config["observationStores"][0]["url"]
    records = env.client().query_all(store, "1=1", None, geometry=False, limit=2, cut=True)
    ids = tuple(str(r["attributes"]["OBS_ID"]) for r in records)
    mine = rv.new_review(state=rv.WAITING, image_id="IMG-1", image_name="画像 1", area_name="横須賀本港", subjects=("tester",), record_ids=ids,
                         check_notes="点検: 向きなし 1 件")
    theirs = rv.new_review(state=rv.WAITING, image_id="IMG-2", image_name="画像 2", subjects=("sato",), record_ids=ids[:1])
    book.reviews.save([mine, theirs])
    status, listed = call(inputs, "/check/list", {"which": "open"})
    assert status == 200 and {r["id"] for r in listed["items"]} == {mine.id, theirs.id}
    status, value = call(inputs, "/check/records", {"id": mine.id})
    assert status == 200 and [r["id"] for r in value["records"]] == list(ids) and value["detail"][0] == "点検: 向きなし 1 件"
    # One's own work: asked first, then taken as reviewed by oneself
    status, value = call(inputs, "/check/act", {"id": mine.id, "act": "take"})
    assert status == 200 and value["ok"] is False and "自分の記録" in value["confirm"]
    status, value = call(inputs, "/check/act", {"id": mine.id, "act": "take", "self": True})
    assert status == 200 and value["review"]["state"] == rv.REVIEWING and value["review"]["self"] and value["review"]["holding"]
    # 差し戻し needs why; 確認済み with a word on a record
    assert call(inputs, "/check/act", {"id": mine.id, "act": "return"})[1]["error"]["message"] == "差し戻しの理由を入力"
    status, value = call(inputs, "/check/act", {"id": mine.id, "act": "done", "findings": {ids[0]: "向きを確認", "ほか": "x"}})
    assert status == 200 and value["review"]["state"] == rv.DONE and store in value["wrote"]
    assert book.reviews.get(mine.id).findings == {ids[0]: "向きを確認"}
    # Someone else's taken by someone: not one's to decide
    status, value = call(inputs, "/check/act", {"id": theirs.id, "act": "done"})
    assert status == 400 and "確認中" in value["error"]["message"]
    status, value = call(inputs, "/check/open", {"id": theirs.id, "record": ids[0]})
    assert status == 200 and env.commands[-1] == ("review", {"imageId": "IMG-2", "imageName": "画像 2", "recordId": ids[0]})
    status, value = call(inputs, "/check/list", {"which": "done"})
    assert [r["id"] for r in value["items"]] == [mine.id]


def test_the_handover_memo_made_kept_and_read_back(mock):
    _base, config = mock
    inputs, _env = inputs_of(config)
    status, last = call(inputs, "/handover/last", {})
    assert status == 200 and last["last"] is None and last["end"] - last["start"] == 12 * 3_600_000
    status, made = call(inputs, "/handover/make", {"start": last["start"], "end": last["end"], "memo": "次は浦賀を優先"})
    assert status == 200 and made["text"].startswith("引き継ぎメモ") and "次は浦賀を優先" in made["text"] and made["problems"] == []
    assert call(inputs, "/handover/make", {"start": last["end"], "end": last["start"]})[1]["error"]["message"] == "期間の終わりが始まりより前"
    status, kept = call(inputs, "/handover/save", {"start": last["start"], "end": last["end"], "memo": "次は浦賀を優先", "text": made["text"]})
    assert status == 200 and kept["ok"] and kept["wrote"] == [config["handover"]["table"]]
    status, again = call(inputs, "/handover/last", {})
    assert again["last"]["by"] == "tester" and again["last"]["memo"] == "次は浦賀を優先" and again["start"] == last["end"]


def request(s, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", s.port, timeout=30)
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None,
              headers={"Host": f"127.0.0.1:{s.port}", "Sec-Fetch-Site": "same-origin", **(headers or {})})
    r = c.getresponse()
    out = r.status, json.loads(r.read() or b"null")
    c.close()
    return out


def test_the_input_addresses_on_the_server(mock):
    _base, config = mock
    inputs, env = inputs_of(config)
    s = AnalysisServer(lambda: b"<!doctype html>", lambda: {"name": "c", "config": config, "problem": ""}, _ask_directly, inputs=inputs)
    try:
        status, value = request(s, "GET", "/mikage/input/state")
        assert status == 200 and value["parts"]["work"]["ok"]
        image = first_image(env)
        origin = {"Origin": f"http://127.0.0.1:{s.port}"}
        # Another page cannot have MIKAGE write; nor a request that is not the page's
        assert request(s, "POST", "/mikage/input/work/done", {"images": [image]}, {"Origin": "http://evil.example"})[0] == 403
        assert request(s, "POST", "/mikage/input/work/done", {"images": [image]}, {**origin, "Sec-Fetch-Site": "none"})[0] == 403
        status, value = request(s, "POST", "/mikage/input/work/done", {"images": [image]}, origin)
        assert status == 200 and value["items"][image]["marked"]
        status, value = request(s, "POST", "/mikage/input/work/take", {"image": {}}, origin)
        assert status == 400 and "画像 ID" in value["error"]["message"]
        # mikage/esri stays read-only whatever the parts do
        status, value = request(s, "POST", "/mikage/esri", {"url": config["imageDone"] + "/applyEdits", "params": {}}, origin)
        assert status == 403
    finally:
        s.stop()
    plain = AnalysisServer(lambda: b"<!doctype html>", lambda: {"name": "c", "config": {}, "problem": ""}, lambda u, p: {})
    try:
        status, value = request(plain, "GET", "/mikage/input/state")
        assert status == 404 and "書き込まない" in value["error"]["message"]
    finally:
        plain.stop()


def test_the_memo_kept_has_the_level_it_was_made_at(mock, monkeypatch):
    """1 件ごとの機密区分 (2026-12-23): 「作成」 says it, 「保存」 keeps it, never below the tables' whatever the page says."""
    _base, config = mock
    config = {**config, "classification": {"levels": ["低", "中", "高"], "default": "中"}}
    inputs, env = inputs_of(config)
    classification.use(env.config().classification)
    kept = []
    monkeypatch.setattr(handover, "keep_memo", lambda _c, _t, _x, data, *_a: kept.append(level_of(data).name) or [])
    try:
        last = call(inputs, "/handover/last", {})[1]
        body = {"start": last["start"], "end": last["end"], "memo": "m"}
        made = call(inputs, "/handover/make", body)[1]
        assert made["level"] == "中"
        for level in (made["level"], "高", "低", ""):
            assert call(inputs, "/handover/save", {**body, "text": made["text"], "level": level})[0] == 200
    finally:
        classification.use(None)
    assert kept == ["中", "高", "中", "中"]
