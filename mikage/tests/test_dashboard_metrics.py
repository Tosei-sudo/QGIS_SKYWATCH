"""
共通の指標 of the dashboards (tsudo 2026-12-23, card 「2 つとも作る」): TBL_DASHBOARD_METRIC beside TBL_DASHBOARD,
a row per save, written by MIKAGE for the role 「管理者」 only (core/dashboard_metrics.py).
"""
from __future__ import annotations

import pytest

from mikage.core import dashboard_metrics as metrics
from mikage.core import dashboards as dash
from mikage.core import roles
from mikage.core.config import parse_config
from mikage.core.esri import ConflictError, EsriError
from mikage.core.sources import EsriSource
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.test_dashboards import FIELDS, URL, Env, HtmlGuard

HERE = URL[:-1] + "3"
S, N, D = "esriFieldTypeString", "esriFieldTypeInteger", "esriFieldTypeDate"
COLUMNS = {"METRIC_ID": S, "REVISION": N, "ITEM_KIND": S, "METRIC_NAME": S, "SOURCE_ID": S, "DEFINITION": S, "KEY_COLUMN": S, "TIME_COLUMN": S,
           "UNIT_NAME": S, "DECIMAL_PLACES": N, "DESCRIPTION": S, "STATUS": S, "REASON": S, "SAVED_USER": S, "SAVED_AT": D}
SHOTS = {"newId": "DM-0000DATA", "kind": "data", "name": "撮像予定", "text": "SELECT * FROM TBL_IMAGING_PLAN WHERE SCENES > 0", "key": "PLAN_ID", "time": "PLANNED_AT"}
RATE = {"newId": "DM-0000RATE", "kind": "metric", "name": "撮像率", "source": "DM-0000DATA", "unit": "%", "digits": 1, "note": "撮れた割合",
        "text": "100.0 * COUNT(*) FILTER (WHERE RESULT = '撮れた') / NULLIF(COUNT(RESULT), 0)"}


class MetricEnv(Env):
    """With the table beside; `admin`: the role 「管理者」 is chosen."""

    def __init__(self, fake, name, admin=False):
        super().__init__(fake, name)
        self.admin = admin

    def metrics(self):
        return EsriSource(HERE, dict(metrics.DEFAULT_METRIC_FIELDS))

    def allows(self, feature):
        return roles.allows(feature, [roles.ADMIN] if self.admin else [])


def tables(fake):
    fake.add_layer(URL, FakeLayer(dict(FIELDS), "esriGeometryNull"))
    return fake.add_layer(HERE, FakeLayer(dict(COLUMNS), "esriGeometryNull"))


@pytest.fixture
def shared():
    fake = FakeEsri()
    layer = tables(fake)
    return fake, layer, dash.Dashboards(MetricEnv(fake, "tanaka", admin=True)), dash.Dashboards(MetricEnv(fake, "suzuki"))


def ok(answer):
    status, value = answer
    assert status == 200, value
    return value


def why(answer):
    status, value = answer
    assert status == 400
    return value["error"]["message"]


def listed(d):
    return {x["name"]: x for x in ok(d.handle("GET", "/metrics", {}, None))["items"]}


def save(d, *items):
    return {x["name"]: x for x in ok(d.handle("POST", "/metric-save", {}, {"items": list(items)}))["items"]}


def refused(d, *items):
    return why(d.handle("POST", "/metric-save", {}, {"items": list(items)}))


def changed(item, **more):
    """`item` as the page sends it back."""
    return {**{k: item[k] for k in ("id", "revision", *metrics.CONTENT)}, "reason": "理由", **more}


def history(d, metric_id):
    return ok(d.handle("GET", "/metric-history", {"id": [metric_id]}, None))["items"]


def test_the_settings_entry_and_the_button():
    config, problems = parse_config({"dashboards": URL, "dashboardMetrics": HERE})
    assert not problems and config.dashboard_metrics == EsriSource(HERE, dict(metrics.DEFAULT_METRIC_FIELDS))
    assert parse_config({"dashboards": URL})[0].dashboard_metrics is None
    fake = FakeEsri()
    tables(fake)
    alone = dash.Dashboards(Env(fake, "suzuki"))
    assert ok(alone.handle("GET", "/list", {}, None))["metrics"] is False
    assert "dashboardMetrics" in why(alone.handle("GET", "/metrics", {}, None))
    assert ok(dash.Dashboards(MetricEnv(fake, "suzuki")).handle("GET", "/list", {}, None))["metrics"] is True


def test_registered_by_the_administrator_and_read_by_everyone(shared):
    _fake, layer, admin, suzuki = shared
    # The data and its metric together.
    now = save(admin, SHOTS, RATE)
    assert now == listed(suzuki) and list(now) == ["撮像予定", "撮像率"]
    rate = now["撮像率"]
    assert (rate["id"], rate["revision"], rate["kind"], rate["source"], rate["unit"], rate["digits"]) == ("DM-0000RATE", 1, "metric", "DM-0000DATA", "%", 1)
    assert rate["text"] == RATE["text"] and rate["user"] == "tanaka" and rate["at"] and rate["changed"] is None and not rate["retired"]
    data = now["撮像予定"]
    assert data["text"] == SHOTS["text"] and (data["key"], data["time"], data["digits"]) == ("PLAN_ID", "PLANNED_AT", None)
    assert not set("<>&") & set(layer.rows[0]["attributes"]["DEFINITION"]) and layer.rows[0]["attributes"]["ITEM_KIND"] == "データ"
    assert ok(admin.handle("GET", "/metrics", {}, None))["canEdit"] and not ok(suzuki.handle("GET", "/metrics", {}, None))["canEdit"]
    # Sent again after a lost answer: once.
    assert save(admin, SHOTS, RATE) == now and len(layer.rows) == 2


def test_only_the_role_administrator_writes(shared):
    _fake, layer, admin, suzuki = shared
    assert "担当「管理者」" in refused(suzuki, SHOTS) and not layer.rows
    rate = save(admin, SHOTS, RATE)["撮像率"]
    assert "担当「管理者」" in refused(suzuki, changed(rate, retired=True)) and len(layer.rows) == 2


def test_a_change_adds_a_row_and_keeps_the_one_before(shared):
    _fake, layer, admin, suzuki = shared
    rate = save(admin, SHOTS, RATE)["撮像率"]
    text = RATE["text"].replace("COUNT(RESULT)", "COUNT(*)")
    assert refused(admin, changed(rate, text=text, reason=" ")) == "変更の理由を入力"
    assert "変更なし" in refused(admin, changed(rate))
    rate = save(admin, changed(rate, text=text, reason="結果待ちも含める"))["撮像率"]
    assert (rate["revision"], rate["text"], len(layer.rows)) == (2, text, 3)
    told = listed(suzuki)["撮像率"]["changed"]
    assert (told["revision"], told["user"], told["reason"]) == (2, "tanaka", "結果待ちも含める") and told["at"]
    assert told["before"] == {"revision": 1, "source": "DM-0000DATA", "text": RATE["text"], "time": "", "unit": "%"}
    # The words around it are no change of what it means: the last one of those is still told.
    rate = save(admin, changed(rate, note="撮れた割合（結果待ちも）", digits=0, reason="説明を直す"))["撮像率"]
    assert rate["revision"] == 3 and rate["changed"]["revision"] == 2
    assert [(v["revision"], v["reason"]) for v in history(suzuki, "DM-0000RATE")] == [(3, "説明を直す"), (2, "結果待ちも含める"), (1, "")]
    # Back to the first one: a new version of the same words.
    first = history(suzuki, "DM-0000RATE")[-1]
    assert save(admin, changed({**first, "revision": 3}, reason="版 1 に戻す"))["撮像率"]["revision"] == 4
    assert "ID の誤り" in why(suzuki.handle("GET", "/metric-history", {"id": ["DM-ZZZZZZZZ"]}, None))


def test_retired_and_back(shared):
    _fake, _layer, admin, suzuki = shared
    now = save(admin, SHOTS, RATE)
    assert "撮像率" in refused(admin, changed(now["撮像予定"], retired=True))
    now = save(admin, changed(now["撮像率"], retired=True), changed(now["撮像予定"], retired=True))
    assert all(x["retired"] for x in listed(suzuki).values()) and now["撮像率"]["changed"] is None
    # Its name stays taken.
    assert "登録済み" in refused(admin, {**RATE, "newId": "DM-0000NEXT"})
    assert not save(admin, changed(now["撮像率"], retired=False))["撮像率"]["retired"]


def test_what_a_definition_is_refused_for(shared):
    _fake, layer, admin, _suzuki = shared
    assert refused(admin, {**SHOTS, "name": " "}) == "名前を入力"
    assert "SQLを入力" in refused(admin, {**SHOTS, "text": ""})
    assert "式が長すぎ" in refused(admin, {**RATE, "text": "x" * (metrics.TEXT_MAX["metric"] + 1)})
    assert "元のデータを選択" in refused(admin, {**RATE, "source": ""})
    assert "元のデータなし" in refused(admin, RATE)
    assert "種類" in refused(admin, {**SHOTS, "kind": "x"})
    assert "items" in why(admin.handle("POST", "/metric-save", {}, {"items": []})) and "items" in why(admin.handle("POST", "/metric-save", {}, []))
    # All of them, or none.
    assert "名前を入力" in refused(admin, SHOTS, {**RATE, "name": ""}) and not layer.rows
    now = save(admin, SHOTS, RATE)
    assert "変更不可" in refused(admin, changed(now["撮像率"], name="撮像の率"))
    assert "登録済み" in refused(admin, {**SHOTS, "newId": "DM-0000TWIN"})
    with pytest.raises(EsriError, match="E302"):
        save(admin, changed({**now["撮像率"], "id": "DM-ZZZZZZZZ"}))


def test_two_administrators_at_once(shared):
    fake, layer, admin, _suzuki = shared
    sato = dash.Dashboards(MetricEnv(fake, "sato", admin=True))
    rate = save(admin, SHOTS, RATE)["撮像率"]
    save(sato, changed(rate, text="COUNT(*)"))
    # From the version before: told, nothing written.
    with pytest.raises(ConflictError):
        save(admin, changed(rate, text="SUM(SCENES)"))
    assert len(layer.rows) == 3
    # Somebody else's row of the same version came in between: it stays, and mine is taken back.
    rate, was = listed(admin)["撮像率"], fake._apply

    def beaten(target, form):
        if target is layer and "SUM(SCENES)" in str(form):
            fake._apply = was
            save(sato, changed(rate, text="MAX(SCENES)"))
        return was(target, form)

    fake._apply = beaten
    with pytest.raises(ConflictError):
        save(admin, changed(rate, text="SUM(SCENES)"))
    assert listed(admin)["撮像率"]["text"] == "MAX(SCENES)" and len(layer.rows) == 4


def test_a_definition_with_signs_of_html_is_kept():
    fake = HtmlGuard(r"[<>&]|javascript:|=\s*[\"\\]")
    tables(fake)
    admin = dash.Dashboards(MetricEnv(fake, "tanaka", admin=True))
    text = 'SELECT "a" AS "x", b FROM t WHERE c <> "d" AND e="f" AND g < 3'
    data = save(admin, {**SHOTS, "text": text, "note": '<b>a="1"</b>'})["撮像予定"]
    assert data["text"] == text and "<" not in data["note"]
