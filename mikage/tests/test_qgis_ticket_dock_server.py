"""
「不具合・要望の連絡」 and 通知 ▸ チケット (ui/ticket_dock, ui/ticket_feed.py) with the real desk of tickets (core/tickets) and
MIKAGE's own network against the Esri stand-in: a report with its picture, the developers' answer, 「自分も同じ」; and the
settings file's `tickets` written before the tables are published (デプロイの途中).
"""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsSettings  # noqa: E402

from mikage.core.analysis_server import PlainRowFiles, _ask_directly  # noqa: E402
from mikage.core.config import load_jsonc, parse_config  # noqa: E402
from mikage.core.dash_inputs.plain import PlainInputEnv  # noqa: E402
from mikage.core.feedback import ErrorReport  # noqa: E402
from mikage.core.tickets.api import TicketDesk  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.core.training import server as mock_esri  # noqa: E402
from mikage.features.images import Images  # noqa: E402
from mikage.features.tickets import Tickets  # noqa: E402
from mikage.qgis_io import settings, tickets_io  # noqa: E402
from mikage.qgis_io.context import PluginContext  # noqa: E402
from mikage.tests.feature_harness import small_plugin  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface, wait_for  # noqa: E402
from mikage.ui import error_help  # noqa: E402
from mikage.ui.ticket_dock.dock import NAME, TITLE  # noqa: E402

#: The plugin's own client (tests/conftest.py puts one without a network in its place).
OWN_ESRI = PluginContext.esri
ERROR = ErrorReport("E305", "観測記録", "記録の保存に失敗: サーバーが保存を受け付けない")


@pytest.fixture
def config(tmp_path):
    """The practice's settings file, its tables on the stand-in."""
    store = mock_esri.Store(str(tmp_path / "mock.sqlite"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), mock_esri.make_handler(mock_esri.Service(store, log=lambda *_: None), str(tmp_path), quiet=True))
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    mock_esri.load_services(store, sample.services(str(tmp_path), base))
    path = str(tmp_path / "config.mock.jsonc")
    sample.write_config(path, base, str(tmp_path))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    with open(path, encoding="utf-8") as f:
        whole = load_jsonc(f.read())
    yield {"tickets": whole["tickets"]}
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def start(tmp_path, monkeypatch):
    """start(settings) → the plugin of 「tanaka」 with them."""
    QgsSettings().remove("mikage")
    monkeypatch.setenv("USERNAME", "tanaka")
    monkeypatch.setattr(PluginContext, "esri", OWN_ESRI)
    monkeypatch.setattr(tickets_io, "_kept", {})
    started = []

    def run(given):
        path = tmp_path / "config.json"
        path.write_text(json.dumps(given), encoding="utf-8")
        settings.set_config_source(str(path))
        p = small_plugin(FakeIface(), Images, Tickets)
        p.initGui()
        started.append(p)
        return p

    yield run
    for p in started:
        p.unload()
    settings.set_config_source("")
    QgsSettings().remove("mikage")


def as_other(config, user, work, developer=False):
    """`work(desk)` as another person at another PC."""
    env = PlainInputEnv(lambda: {"config": config}, _ask_directly, None, row_files=PlainRowFiles())
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(lambda: work(TicketDesk(env.client(), parse_config(config)[0], user, developer, PlainRowFiles(), {})))
        assert wait_for(future.done)
        return future.result()


def test_a_report_becomes_a_ticket_and_its_answer_comes_back(config, start):
    p = start(config)
    dock, feed = p.docks[NAME], p.docks["SatObsNotices"].tickets
    p.feature(Tickets).report_error(ERROR)
    assert wait_for(lambda: dock.home and not dock._reading), dock.status.text()
    assert dock.form.kinds.buttons and dock.status.text().startswith("報告なし")
    dock.form.body.setPlainText("毎回同じ画像で失敗する")
    dock.form.impact.set_value("STOP")
    dock.form.send()
    assert wait_for(lambda: len(dock.rows) == 1), dock.form.status.text()
    row = dock.rows[0]
    assert row["no"].startswith("TKT-") and row["errorCode"] == "E305" and row["impact"] == "STOP"
    assert row["no"] in dock.form.status.text() and "失敗" not in dock.form.status.text() and not row["unread"]
    assert dock.option(row["kind"])["name"] == "不具合" and dock.table.item(0, 2).text() == dock.option(row["state"])["name"]

    # A developer answers and moves it on.
    def answer(desk):
        whole = desk.ticket({"id": row["no"]})
        assert whole["ticket"]["body"] == "毎回同じ画像で失敗する" and whole["ticket"]["context"]["version"] and "E305" in str(whole["ticket"]["context"])
        picture, = whole["files"]
        assert picture["name"].startswith("画面_") and picture["size"] > 100
        doing = next(o["id"] for o in desk.home()["options"] if o["project"] == row["project"] and o.get("stateClass") == "DOING")
        desk.save({"id": row["id"], "revision": whole["ticket"]["revision"], "set": {"state": doing, "assignee": "suzuki"}})
        desk.comment({"ticket": row["id"], "body": "桁数を広げる手順を付けました"})

    as_other(config, "suzuki", answer, developer=True)
    tickets_io._kept.clear()
    feed.look(tick=True)
    assert wait_for(lambda: feed.unread == 2), feed.rows
    assert {n["kind"] for n in feed.rows} == {"STATE", "COMMENT"} and p.notices_action.text() == "通知（2）"
    feed.table.cellDoubleClicked.emit(0, 0)
    assert wait_for(lambda: dock.view.whole is not None)
    assert [c["body"] for c in dock.view.whole["comments"]] == ["桁数を広げる手順を付けました"] and "担当 suzuki" in dock.view.facts.text()
    assert p.notices_action.text() == "通知"
    dock.view.answer.setPlainText("直りました")
    dock.view.answer_button.click()
    assert wait_for(lambda: len(dock.view.whole["comments"]) == 2), dock.view.status.text()
    assert dock.view.whole["comments"][1]["mine"]


def test_the_same_error_of_another_is_joined(config, start):
    made = as_other(config, "suzuki", lambda desk: desk.save({"project": config["tickets"]["feedbackProject"], "set": {
        "title": "保存が断られる", "errorCode": ERROR.code, "errorKey": ERROR.key}}))["ticket"]
    p = start(config)
    dock = p.docks[NAME]
    p.feature(Tickets).report_error(ERROR)
    assert wait_for(lambda: not dock.form.alike.isHidden())
    dock.form.same.emit(made["id"])
    assert wait_for(lambda: len(dock.rows) == 1), dock.form.status.text()
    assert dock.rows[0]["no"] == made["no"] and dock.rows[0]["sameCount"] == 2 and made["no"] in dock.form.status.text()


def test_the_tables_not_published_yet_are_told_in_the_dock_only(config, start):
    tickets = config["tickets"]
    late = {**config, "tickets": {**{k: v.replace("/Tickets/", "/TicketsLater/") for k, v in tickets.items() if k != "feedbackProject"},
                                  "feedbackProject": tickets["feedbackProject"]}}
    p = start(late)
    dock, feed = p.docks[NAME], p.docks["SatObsNotices"].tickets
    assert p.allows(TITLE) and error_help.can_report()
    dock.show()
    assert wait_for(lambda: "失敗" in dock.status.text())
    assert "表の公開" in dock.status.text()
    feed.look(tick=True)
    assert wait_for(lambda: not feed._polling) and not feed.rows
    assert not p.iface.messageBar().items()  # (nothing over the map)
    dock.form.title.setText("保存できない")
    dock.form.send()
    assert wait_for(lambda: "送信に失敗" in dock.form.status.text()) and dock.form.title.text() == "保存できない"

    # A project チケット管理 has not (a wrong ID).
    p.unload()
    q = start({**config, "tickets": {**tickets, "feedbackProject": "TP-NOTTHERE"}})
    dock = q.docks[NAME]
    dock.show()
    assert wait_for(lambda: "送り先のプロジェクトなし" in dock.status.text())
