"""手元用ダッシュボードの入力部品「通報」 (core/dash_inputs/alert.py): the chosen records' lines, put out and logged, and the mail."""
from __future__ import annotations

from dataclasses import replace
from urllib.parse import unquote

import pytest

from mikage.core import classification
from mikage.core.config import parse_config
from mikage.core.dash_inputs import alert as part
from mikage.core.esri import EsriClient
from mikage.core.gpkg import open_local
from mikage.core.obs.alerts import alert_settings_of, reported_ids
from mikage.core.obs.book import ObservationBook, ObservedImage, Prefs
from mikage.core.obs.model import ObservationVocabulary, observation_store_of
from mikage.core.obs.stores import EsriObservationStore, LocalAreaStore, LocalTaxonomyStore
from mikage.tests.test_alerts import esri, settings
from mikage.tests.test_obs import ALL, DATES, URL, day, obs
from mikage.tests.fake_esri import FakeLayer
from mikage.tests.fake_input_env import FakeInputEnv
from mikage.core.dash_inputs.common import InputError

T = 1_795_000_020_000.0


def env_of(book, client, s, **kw) -> FakeInputEnv:
    config = parse_config({})[0]
    config.alert_reports = s
    return FakeInputEnv(config, client, book, user="tsudo", features={part.FEATURE}, **kw)


@pytest.fixture
def setup(tmp_path):
    fake, _rules, _fences, log = esri()
    fake.add_layer(URL, FakeLayer({n: DATES.get(n, "esriFieldTypeString") for n in ALL + ["CONFIDENCE", "UPDATED_BY", "SECURITY_LEVEL"]}))
    client = EsriClient(fake)
    store = EsriObservationStore(observation_store_of({"url": URL}, [], 0), client)
    # One inside the geofence 舞鶴 (135, 35), one outside; both picked by hand.
    store.save([obs(id="a", lon=135.0, lat=35.0, object_name="あ"), obs(id="b", lon=139.7, lat=35.6, object_name="い")])
    db = open_local(str(tmp_path / "o.gpkg"))
    book = ObservationBook(store, LocalAreaStore(db, "x"), LocalTaxonomyStore(db, "x"), ObservationVocabulary(), observer=lambda: "田中",
                           prefs=Prefs(), say=lambda _t: None)
    book.set_open_images([ObservedImage("other", "other.tif", day(1), None, "L1")], "L1")
    s = settings({"mail": {"to": ["desk@example.test"], "subject": "通報 {count} 件"}})
    yield env_of(book, client, s), log, s, book
    db.close()


def test_state_and_lines(setup):
    env, _log, _s, _book = setup
    ask = env.ask(T)
    st = part.state(ask)
    assert st["default"] == "速報" and [f["name"] for f in st["formats"]] == ["詳細", "速報"] and st["mail"] and st["log"]
    got = part.ROUTES[("POST", "/lines")](ask, {"ids": ["b", "a", "zz"]})
    assert [i["id"] for i in got["items"]] == ["b", "a"] and got["missing"] == 1 and got["format"] == "速報"
    # Manual: met by hand whatever the rules; the geofence still named.
    assert "舞鶴" in got["items"][1]["line"] and "舞鶴" not in got["items"][0]["line"]
    assert got["text"].startswith("【注目】") and not any(i["reported"] for i in got["items"])
    assert part.ROUTES[("POST", "/lines")](ask, {"ids": ["a"], "format": "詳細"})["format"] == "詳細"
    with pytest.raises(part.AlertInputError, match="観測記録にない"):
        part.ROUTES[("POST", "/lines")](ask, {"ids": ["zz"]})


def test_a_near_place_is_said_beside_its_line(setup):
    """近傍 (`nearKm`, 2026-12-25): the line says only the area's name; the page is told it is near, not holding the record."""
    env, _log, _s, _book = setup
    ask = env.ask(T)
    url = "https://x/arcgis/rest/services/Alerts/FeatureServer/3"
    layer = ask.client().transport.add_layer(url, FakeLayer({"NAME": "esriFieldTypeString"}, "esriGeometryPolygon"))
    # 「い」 is 1.8 km east of it, 「あ」 in none.
    layer.add({"NAME": "川崎港"}, {"rings": [[[139.6, 35.5], [139.6, 35.7], [139.68, 35.7], [139.68, 35.5], [139.6, 35.5]]]})
    env.config().alert_reports = settings({"namedAreas": url, "formats": [
        {"name": "近く", "fields": ["objectName", {"source": "place", "nearKm": 5}]}, {"name": "中だけ", "fields": ["objectName", "place"]}],
        "default": "近く"})
    got = part.ROUTES[("POST", "/lines")](ask, {"ids": ["a", "b"]})
    assert [(i["line"], i["near"]) for i in got["items"]] == [("あ|", []), ("い|川崎港", ["川崎港の東 1.8 km"])]
    got = part.ROUTES[("POST", "/lines")](ask, {"ids": ["a", "b"], "format": "中だけ"})
    assert [(i["line"], i["near"]) for i in got["items"]] == [("あ|", []), ("い|", [])]
    # A near country is told apart (said without the colour).
    env.config().alert_reports = settings({"countries": {"url": url, "fields": {"name": "NAME"}}, "formats": [
        {"name": "国", "fields": ["objectName", {"source": "countryName", "nearKm": 5}]}], "default": "国"})
    got = part.ROUTES[("POST", "/lines")](ask, {"ids": ["a", "b"]})
    assert [(i["line"], i["near"], i["nearCountry"]) for i in got["items"]] == [("あ|", [], []), ("い|川崎港", [], ["川崎港の東 1.8 km"])]


def test_send_logs_copies_and_mails(setup):
    env, log, s, _book = setup
    ask = env.ask(T)
    out = part.ROUTES[("POST", "/send")](ask, {"ids": ["a", "b"], "mail": True, "lines": ["一行目", "二行目\n続き"]})
    assert out["said"].startswith("2 件を通報: 通報の表に 2 件・クリップボードへコピー")
    assert env.copied == [out["text"]] and "二行目 続き" in out["text"] and out["wrote"] == [s.table.url]
    assert reported_ids(ask.client(), s) == {"a", "b"} and env.changes == [("alert", ["a", "b"])]
    assert out["mail"]["opened"] and "通報 2 件" in unquote(env.mails[0]) and env.mails[0].startswith("mailto:desk@example.test")
    assert [r for r, read in env.runs] == ["通報する記録の取得"] and env.runs[0][1] is True
    # Reported before: said so the next time (not left out: chosen by hand).
    again = part.ROUTES[("POST", "/lines")](ask, {"ids": ["a"]})
    assert again["items"][0]["reported"] is True
    # 記録せずにコピー: the log is left alone.
    rows = len(log.rows)
    copied = part.ROUTES[("POST", "/send")](ask, {"ids": ["a"], "record": False})
    assert copied["said"] == "1 件をクリップボードへコピー（通報の表には記録せず）" and len(log.rows) == rows


def test_practice_mode_opens_no_mail(setup):
    env, _log, _s, _book = setup
    env.practising = True
    out = part.ROUTES[("POST", "/send")](env.ask(T), {"ids": ["a"], "mail": True})
    assert out["mail"]["practice"] and env.mails == [] and out["mail"]["to"] == ["desk@example.test"]


def test_the_mail_program_not_opened(setup):
    env, _log, _s, _book = setup
    env.opens = False
    out = part.ROUTES[("POST", "/send")](env.ask(T), {"ids": ["a"], "mail": True, "record": True})
    # The whole text on the clipboard instead (and the lines' own copy before it).
    assert out["mail"]["opened"] is False and "クリップボードへコピー" in out["mail"]["said"] and len(env.copied) == 2


def test_without_settings_or_role(setup):
    env, _log, _s, book = setup
    env.config().alert_reports = None
    with pytest.raises(InputError, match="alertReports"):
        part.state(env.ask(T))
    env.config().alert_reports = alert_settings_of({"formats": [{"name": "a"}]}, [])
    env.features = set()
    with pytest.raises(InputError, match="通報は担当「観測記録の担当」"):
        part.state(env.ask(T))
    with pytest.raises(InputError, match="通報は担当"):
        part.ROUTES[("POST", "/send")](env.ask(T), {"ids": ["a"]})


def test_each_is_reported_at_its_own_level(setup, monkeypatch):
    """1 件ごとの機密区分 (2026-12-23): the log's column, the audit log and the mail's subject."""
    env, log, _s, book = setup
    log.types["SECURITY_LEVEL"] = "esriFieldTypeString"
    kept = []
    monkeypatch.setattr(part.audit, "record", lambda *a, **k: kept.append((a[:2], k.get("detail") or {})))
    classification.use(parse_config({"classification": {
        "levels": [{"name": "低", "mark": "【低】"}, {"name": "高", "mark": "【高】"}], "default": "低"}})[0].classification)
    try:
        book.store.save([replace(o, level="高") for o in book.store.load() if o.id == "a"])
        part.ROUTES[("POST", "/send")](env.ask(T), {"ids": ["b"], "mail": True})
        part.ROUTES[("POST", "/send")](env.ask(T), {"ids": ["a", "b"], "mail": True})
    finally:
        classification.use(None)
    assert sorted((r["attributes"]["OBS_ID"], r["attributes"]["SECURITY_LEVEL"]) for r in log.rows)[0] == ("a", "高")
    assert [unquote(m).split("subject=")[1][:3] for m in env.mails] == ["【低】", "【高】"]
    assert {d["level"] for what, d in kept if what == ("copy", "alert-text")} == {"低", "高"}
