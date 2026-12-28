"""
撮像依頼の承認制 in QGIS (2026-12-05): a 申請者's form (申請, own groups only, an approved request taken back to 申請中
after its conditions change, the reason of a 差し戻し shown), and a まとめ役's 「承認待ち n 件」, 「依頼の承認」 and the form's
承認・差し戻し・却下; the ledger's STATUS / APPROVED_BY and the log (TBL_REQUEST_APPROVAL).
"""
import json
import time

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsPointXY, QgsProject, QgsRectangle, QgsSettings  # noqa: E402
from qgis.PyQt.QtWidgets import QInputDialog  # noqa: E402

from mikage.core import edit_stamp  # noqa: E402
from mikage.core.esri import EsriClient, UnreachableError  # noqa: E402
from mikage.core.offline import OfflineWork  # noqa: E402
from mikage.core.request.approval import APPROVE, REJECT, RETURN  # noqa: E402
from mikage.core.request.store import DEFAULT_APPROVAL_FIELDS, DEFAULT_REQUEST_FIELDS  # noqa: E402
from mikage.features.requests import Requests  # noqa: E402
from mikage.qgis_io import settings  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.ui import request_form  # noqa: E402

LEDGER = "https://example.com/arcgis/rest/services/Req/FeatureServer/0"
GROUPS = "https://example.com/arcgis/rest/services/Req/FeatureServer/2"
LOG = "https://example.com/arcgis/rest/services/Req/FeatureServer/3"
TOKYO = [[[139.8, 35.45], [139.9, 35.45], [139.9, 35.55], [139.8, 35.55], [139.8, 35.45]]]

CONFIG = {
    "cloudForecast": False,
    "requestStores": [{"label": "撮像依頼", "url": LEDGER, "groups": GROUPS, "approvals": LOG}],
}


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    QgsSettings().remove("mikage")
    config = tmp_path / "config.json"
    config.write_text(json.dumps(CONFIG, ensure_ascii=False), encoding="utf-8")
    settings.set_config_source(str(config))
    fake = FakeEsri()
    types = {n: "esriFieldTypeString" for n in DEFAULT_REQUEST_FIELDS.values()}
    types.update({n: "esriFieldTypeDate" for n in ("START_AT", "END_AT", "CREATED_AT", "UPDATED_AT", "APPROVED_AT")})
    types.update({n: "esriFieldTypeDouble" for n in ("PRIORITY", "BOOST")})
    ledger = fake.add_layer(LEDGER, FakeLayer(types, "esriGeometryPolygon"))
    now = time.time() * 1000
    for rid, name, group, status, by, at in (
            ("R-1", "東京湾", "第1課", "有効", "kacho", now - 3600000),
            ("R-2", "大阪湾", "第1課", "申請中", None, None),
            ("R-3", "横浜", "第1課", "申請中", None, None),
            ("R-4", "呉", "総務", "有効", None, None)):
        ledger.add({"REQ_ID": rid, "REQ_NAME": name, "PRIORITY": 500, "KIND": "光学", "CATEGORY": "臨時", "ACHIEVE": "期間内1回",
                    "STATUS": status, "START_AT": now - 86400000, "END_AT": now + 5 * 86400000, "REQUEST_GROUP": group,
                    "REQUESTER": "yamada", "APPROVED_BY": by, "APPROVED_AT": at, "UPDATED_AT": now - 7200000},
                   {"rings": TOKYO, "spatialReference": {"wkid": 4326}})
    groups = fake.add_layer(GROUPS, FakeLayer({n: "esriFieldTypeString" for n in (
        "GROUP_NAME", "MEMBERS", "NOTE", "PARENT_GROUP", "PORTAL_GROUP", "COORDINATOR_GROUP", "COORDINATORS")} | {
        "SORT_ORDER": "esriFieldTypeInteger", "ACTIVE": "esriFieldTypeSmallInteger"}, "esriGeometryNone"))
    for name, members, parent, coordinators, order in (("企画部", "", "", "bucho", 1), ("第1課", "tsudo, yamada", "企画部", "kacho", 2),
                                                       ("総務", "sato", "", "", 3)):
        groups.add({"GROUP_NAME": name, "MEMBERS": members, "PARENT_GROUP": parent, "COORDINATORS": coordinators,
                    "SORT_ORDER": order, "ACTIVE": 1})
    log = fake.add_layer(LOG, FakeLayer({n: "esriFieldTypeString" for n in DEFAULT_APPROVAL_FIELDS.values()} | {
        "ACTED_AT": "esriFieldTypeDate"}, "esriGeometryNone"))
    user = {"name": "tsudo"}
    monkeypatch.setattr(edit_stamp, "user_name", lambda *a, **k: user["name"])
    iface = FakeIface()
    iface.canvas.setExtent(QgsRectangle(130, 30, 145, 40))  # (a click on a map that shows nothing is no place)
    p = small_plugin(iface, Requests)
    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(fake))
    p.initGui()
    for dock in p.docks.values():
        dock.hide()
    assert p.api.problems == [], p.api.problems
    yield p, fake, user
    p.unload()
    QgsProject.instance().removeAllMapLayers()
    QgsSettings().remove("mikage")


def rows(fake, url):
    return [r["attributes"] for r in fake.layers[url].rows]


def ledger_row(fake, name):
    return next(a for a in rows(fake, LEDGER) if a["REQ_NAME"] == name)


def test_an_applicant_asks_and_sees_why_it_came_back(plugin, monkeypatch):
    p, fake, _user = plugin
    dock = p.api.requests
    dock.show()
    assert wait_for(lambda: dock._loaded and dock.task is None), dock.status.text()
    assert not dock.approvals_button.isVisibleTo(dock)  # not a まとめ役
    assert "申請中 2 件" in dock.status.text()

    # A new request: their own groups only (no グループなし), 「申請」, saved 申請中 and logged.
    dock.edit(new=True)
    form = dock.form
    assert [form.group.itemText(i) for i in range(form.group.count())] == ["企画部", "第1課"]
    assert form.group_value() == "第1課" and form.save_button.text() == "申請"
    assert "まとめ役（第1課・企画部）が承認すると有効" in form.approval_label.text()
    assert not any(b.isVisible() for b in form.decision_buttons.values())
    form.name.setText("千葉港")
    form._point_clicked(QgsPointXY(140.08, 35.58))
    form._save_clicked()
    assert wait_for(lambda: dock.task is None and any(r.name == "千葉港" and r.object_id for r in dock.requests)), dock.status.text()
    assert ledger_row(fake, "千葉港")["STATUS"] == "申請中" and "申請（まとめ役の承認待ち）" in dock.status.text()
    assert [(a["REQ_NAME"], a["ACTION"], a["ACTOR"]) for a in rows(fake, LOG)] == [("千葉港", "申請", "tsudo")]

    # An approved request: its name alone stays approved; its period asks again (after a word).
    dock.chosen = next(r for r in dock.requests if r.name == "東京湾")
    dock.edit()
    form = dock.form
    assert form.save_button.text() == "保存" and "有効（承認: kacho" in form.approval_label.text()
    form.name.setText("東京湾（北）")
    asked = []
    monkeypatch.setattr(request_form.RequestForm, "confirm_back", lambda self: asked.append(1) or True)
    form._save_clicked()
    assert wait_for(lambda: dock.task is None and ledger_row(fake, "東京湾（北）")), dock.status.text()
    assert not asked and ledger_row(fake, "東京湾（北）")["STATUS"] == "有効"
    dock.chosen = next(r for r in dock.requests if r.name == "東京湾（北）")
    dock.edit()
    form = dock.form
    form.priority.setValue(300)
    form._save_clicked()
    assert wait_for(lambda: dock.task is None and ledger_row(fake, "東京湾（北）")["STATUS"] == "申請中"), dock.status.text()
    assert asked and not ledger_row(fake, "東京湾（北）").get("APPROVED_BY")
    last = rows(fake, LOG)[-1]
    assert (last["ACTION"], last["NOTE"]) == ("申請", "承認後の変更") and "優先度" in json.loads(last["CHANGES"])

    # Sent back with a reason (as a まとめ役 would): the 申請者's form tells it, and 「申請」 asks again.
    fake.layers[LOG].add({"APPROVAL_ID": "X", "REQ_ID": "R-3", "REQ_NAME": "横浜", "ACTION": "差し戻し", "ACTOR": "kacho",
                          "ACTED_AT": time.time() * 1000, "NOTE": "範囲が広い", "CHANGES": json.dumps({"優先度": ["中（500）", "高（300）"]})})
    row = next(r for r in fake.layers[LEDGER].rows if r["attributes"]["REQ_ID"] == "R-3")
    row["attributes"]["STATUS"] = "差し戻し"
    dock.reload()
    assert wait_for(lambda: dock.task is None and any(r.status == "差し戻し" for r in dock.requests))
    dock.chosen = next(r for r in dock.requests if r.name == "横浜")
    dock.edit()
    form = dock.form
    assert wait_for(lambda: "範囲が広い" in form.approval_label.text()), form.approval_label.text()
    assert "まとめ役が直した項目: 優先度 中（500）→高（300）" in form.approval_label.text()
    assert form.save_button.text() == "申請"
    form._save_clicked()
    assert wait_for(lambda: dock.task is None and ledger_row(fake, "横浜")["STATUS"] == "申請中"), dock.status.text()
    assert rows(fake, LOG)[-1]["ACTION"] == "出し直し"


def test_a_coordinator_approves_sends_back_and_turns_down(plugin, monkeypatch):
    p, fake, user = plugin
    user["name"] = "kacho"
    dock = p.api.requests
    dock.show()
    assert wait_for(lambda: dock._loaded and dock.task is None), dock.status.text()
    assert dock.approvals_button.isVisibleTo(dock) and dock.approvals_button.text() == "承認待ち 2 件"

    # 「依頼の承認」: the two waiting, the overlap of each with the others of the same days.
    dialog = p.open_request_approvals()
    assert wait_for(lambda: dock.task is None and len(dialog.rows) == 2), dialog.status.text()
    assert [r.name for r in dialog.rows] == ["大阪湾", "横浜"]
    assert dialog.model.item(0, 8).text() == "3"  # 東京湾, 横浜, 呉 (another group's too)
    dialog.table.selectRow(0)
    assert len(dialog.overlaps) == 3 and "重なる依頼: 3 件" in dialog.overlap_label.text()
    assert dialog.decide(APPROVE)
    assert wait_for(lambda: dock.task is None and ledger_row(fake, "大阪湾")["STATUS"] == "有効"), dialog.status.text()
    assert ledger_row(fake, "大阪湾")["APPROVED_BY"] == "kacho"
    assert wait_for(lambda: len(dialog.rows) == 1) and dock.approvals_button.text() == "承認待ち 1 件"
    dialog.table.selectRow(0)
    monkeypatch.setattr(type(dialog), "ask_reason", lambda self, d, n: "期間を短く")
    assert dialog.decide(RETURN)
    assert wait_for(lambda: dock.task is None and ledger_row(fake, "横浜")["STATUS"] == "差し戻し"), dialog.status.text()
    assert [(a["REQ_NAME"], a["ACTION"], a.get("NOTE")) for a in rows(fake, LOG)] == [
        ("大阪湾", "承認", None), ("横浜", "差し戻し", "期間を短く")]
    assert wait_for(lambda: dialog.rows == [])
    dialog.returned.setChecked(True)
    assert [r.name for r in dialog.rows] == ["横浜"]

    # The form of a request waiting: 承認・差し戻し…・却下…; what they changed goes with it (調整).
    dock.chosen = next(r for r in dock.requests if r.name == "横浜")
    dock.edit()
    form = dock.form
    assert all(b.isVisible() for b in form.decision_buttons.values())
    assert "あなたはこのチームのまとめ役" in form.approval_label.text()
    monkeypatch.setattr(request_form.RequestForm, "ask_reason", lambda self, d: "重複")
    form.decide(REJECT)
    assert wait_for(lambda: dock.task is None and ledger_row(fake, "横浜")["STATUS"] == "却下"), dock.status.text()
    assert rows(fake, LOG)[-1]["ACTION"] == "却下"

    # Their own request goes at once, logged as such.
    dock.edit(new=True)
    form = dock.form
    assert form.save_button.text() == "保存" and "保存するとそのまま有効" in form.approval_label.text()
    form.name.setText("館山")
    form._point_clicked(QgsPointXY(139.85, 34.99))
    form._save_clicked()
    assert wait_for(lambda: dock.task is None and any(r.name == "館山" and r.object_id for r in dock.requests)), dock.status.text()
    assert ledger_row(fake, "館山")["STATUS"] == "有効" and ledger_row(fake, "館山")["APPROVED_BY"] == "kacho"
    assert rows(fake, LOG)[-1]["ACTION"] == "まとめ役の依頼"
    dialog.close()


def test_a_decision_whose_answer_is_lost_keeps_its_reason(plugin, monkeypatch):
    """差し戻し reached the ledger but not its answer (2026-12-28): logged with its reason; one refused: the reason typed is offered again."""
    p, fake, user = plugin
    user["name"] = "kacho"
    lose = {"n": 1}

    def line(url, form):
        body = fake(url, form)
        if lose["n"] and url.endswith("/applyEdits"):
            lose["n"] -= 1
            raise UnreachableError(detail="答えが届かない")
        return body

    monkeypatch.setattr(PluginContext, "esri", lambda self: EsriClient(line))
    dock = p.api.requests
    dock.show()
    dialog = p.open_request_approvals()
    assert wait_for(lambda: dock.task is None and len(dialog.rows) == 2), dialog.status.text()
    given = []
    monkeypatch.setattr(QInputDialog, "getMultiLineText", staticmethod(lambda _w, _t, _l, text="": (given.append(text), (text or "期間を短く", True))[1]))
    dialog.table.selectRow(0)
    assert dialog.decide(RETURN)
    assert wait_for(lambda: dock.task is None and len(dialog.rows) == 1), dialog.status.text()
    assert ledger_row(fake, "大阪湾")["STATUS"] == "差し戻し" and dialog.status.text().startswith("差し戻し: 1 件。")
    assert [(a["REQ_NAME"], a["ACTION"], a["NOTE"]) for a in rows(fake, LOG)] == [("大阪湾", "差し戻し", "期間を短く")]

    # Someone changed the other meanwhile: refused, and the reason typed is there when 差し戻し… is pressed again.
    ledger_row(fake, "横浜")["UPDATED_AT"] += 60000
    dialog.table.selectRow(0)
    assert dialog.decide(RETURN)
    assert wait_for(lambda: dock.task is None and "できなかったもの 1 件" in dialog.status.text()), dialog.status.text()
    assert dialog.table.selectionModel().hasSelection() and dialog.decide(RETURN)
    assert wait_for(lambda: dock.task is None and dialog.rows == []), dialog.status.text()
    assert given == ["", "", "期間を短く"] and rows(fake, LOG)[-1]["NOTE"] == "期間を短く"
    dialog.close()


def test_a_decision_made_offline_keeps_its_reason(plugin, monkeypatch, tmp_path):
    """The same with the offline work on: the request waits (送信待ち) and its reason with it, not told as lost."""
    p, fake, user = plugin
    user["name"] = "kacho"
    work, cut = OfflineWork(str(tmp_path / "waiting.sqlite")), {"on": False}

    def line(url, form):
        body = fake(url, form)
        if cut["on"]:
            raise UnreachableError(detail="答えが届かない")
        return body

    def client(_context):
        c = EsriClient(work.transport(line))
        c.offline = work
        return c

    monkeypatch.setattr(PluginContext, "esri", client)
    dock = p.api.requests
    dock.show()
    dialog = p.open_request_approvals()
    assert wait_for(lambda: dock.task is None and len(dialog.rows) == 2), dialog.status.text()
    monkeypatch.setattr(type(dialog), "ask_reason", lambda self, d, n: "期間を短く")
    cut["on"] = True
    dialog.table.selectRow(0)
    assert dialog.decide(RETURN)
    assert wait_for(lambda: dock.task is None and len(dialog.rows) == 1), dialog.status.text()
    assert dialog.status.text().startswith("差し戻し: 1 件。") and "保存不可" not in dialog.status.text()
    waiting = work.pending("request")
    assert [r["note"] for r in waiting[0].data["records"]] == ["期間を短く"] and rows(fake, LOG) == []
    dialog.close()


def test_the_notices_of_the_approving(plugin):
    """通知 ▸ 依頼: a 申請者 told of 承認・差し戻し (bold until looked at, kept across starts), a まとめ役 of 申請."""
    from mikage.ui.request_feed import RequestFeed

    p, fake, user = plugin
    dock = p.api.requests
    now = time.time() * 1000
    log = fake.layers[LOG]
    for rid, name, action, actor, at, note in (
            ("R-2", "大阪湾", "申請", "tsudo", now - 50000, ""),
            ("R-3", "横浜", "申請", "yamada", now - 40000, ""),
            ("R-2", "大阪湾", "差し戻し", "kacho", now - 30000, "範囲が広い"),
            ("R-9", "古い", "承認", "kacho", now - 20 * 86400000, "")):
        log.add({"APPROVAL_ID": f"{rid}-{action}", "REQ_ID": rid, "REQ_NAME": name, "REQUEST_GROUP": "第1課", "ACTION": action,
                 "ACTOR": actor, "ACTED_AT": at, "NOTE": note})
    told = []
    feed = RequestFeed(p.context)
    feed.requests_dock = lambda: dock
    feed.message_bar = lambda: type("B", (), {"pushInfo": lambda _s, title, text: told.append(text)})()
    feed.watched = lambda: False
    assert feed.store() is not None
    feed.set_active(True)
    assert wait_for(lambda: not feed._polling and feed.rows), feed.status.text()
    assert [(n.record.name, n.record.action, n.now) for n in feed.rows] == [("大阪湾", "差し戻し", "差し戻し中")]
    assert feed.table.item(0, 5).text() == "範囲が広い" and feed.table.item(0, 1).font().bold()
    assert told == ["承認の知らせ 1 件（通知 ▸ 依頼）"] and not feed.approvals_button.isVisibleTo(feed)
    # Looked at: no longer new, and not new again at the next start.
    feed.seen()
    assert not feed.unseen and not feed.table.item(0, 1).font().bold()
    feed.close_down()

    # The まとめ役 of 第1課: the 申請 of both (their own 差し戻し not told); 「依頼の承認…」 there.
    user["name"] = "kacho"
    feed = RequestFeed(p.context)
    feed.requests_dock = lambda: dock
    feed.set_active(True)
    assert wait_for(lambda: not feed._polling and feed.rows), feed.status.text()
    assert [(n.record.name, n.record.action) for n in feed.rows] == [("横浜", "申請"), ("大阪湾", "申請")]
    assert feed.approvals_button.isVisibleTo(feed)
    assert not feed.unseen  # older than the time last looked at (kept per user profile)
    # 「依頼を開く」: the ledger read again and the request opened in the form.
    assert feed.go(0)
    assert wait_for(lambda: dock.task is None and dock.form is not None and dock.form.name.text() == "横浜"), dock.status.text()
    feed.close_down()
