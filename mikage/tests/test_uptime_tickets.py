"""
稼働の確認's tickets (core/uptime/ticketing.py, core/tickets/machine.py; tsudo 2026-12-30 「3 段階とも作る」): whole runs of
scheduled_watch.py against the Esri stand-in with the ticket tables, a scheduled tool that stops, and ArcGIS that does.
"""
from __future__ import annotations

import json
import os
import threading
from http.server import ThreadingHTTPServer

import pytest

from mikage.core.config import load_jsonc, parse_config
from mikage.core.esri import EsriError
from mikage.core.tickets.api import TicketDesk
from mikage.core.training import sample
from mikage.core.training import server as mock_esri
from mikage.core.uptime import board, store, ticketing, watch_job
from mikage.core.uptime.states import DAY, HOUR, MINUTE, STOP, WORK
from mikage.tests.test_notice_mail import FROM, exchange  # noqa: F401 (a fixture)
from mikage.tests.test_uptime import DEV, EARLY, leave_run

FEEDBACK = "TP-FEEDBACK"


class World:
    """The stand-in (`down`: it answers nothing), the watching PC's folders, and runs at a time."""

    def __init__(self, tmp_path, config: dict, down: set, mail):
        self.tmp, self.config, self.down, self.mails = tmp_path, config, down, mail.mails
        self.shared, self.own, self.at = tmp_path / "up", tmp_path / "watch", EARLY
        self.shared.mkdir()

    def run(self, at=None, code=0, own=None) -> list[dict]:
        self.at = self.at + 5 * MINUTE if at is None else at
        path = self.tmp / "config.json"
        path.write_text(json.dumps(self.config, ensure_ascii=False), encoding="utf-8")
        assert watch_job.main(["--config", str(path), "--folder", str(own or self.own), "--quiet"]) == code, self.log()
        return self.stops()

    def stops(self) -> list[dict]:
        return [i for i in store.read_state(str(self.shared)).incidents if i["level"] == STOP]

    def log(self) -> str:
        return "".join(p.read_text(encoding="utf-8") for p in sorted(self.own.glob("watch-*.log")))

    def desk(self) -> TicketDesk:
        return TicketDesk(self.client(), parse_config(self.config)[0], "dev", developer=True)

    def client(self):
        from mikage.core.analysis_server import PlainRowFiles, _ask_directly
        from mikage.core.dash_inputs.plain import PlainInputEnv
        return PlainInputEnv(lambda: {"config": self.config}, _ask_directly, None, row_files=PlainRowFiles()).client()

    def tickets(self) -> list[dict]:
        """The tickets of 稼働の確認, whole."""
        desk = self.desk()
        rows = [r for r in desk.list()["rows"] if ticketing.LABEL in r["labels"]]
        return [desk.ticket({"id": r["id"]}) for r in rows]

    def notices(self) -> list[str]:
        """The 通知 of its tickets (the stand-in has others)."""
        return [r["title"] for r in self.desk().told.rows("1=1") if "停止: " in (r["title"] or "")]


@pytest.fixture
def world(tmp_path, exchange, monkeypatch):  # noqa: F811
    monkeypatch.setenv("USERNAME", "svc_watch")
    kept = mock_esri.Store(str(tmp_path / "mock.sqlite"))
    down: set[str] = set()

    class Handler(mock_esri.make_handler(mock_esri.Service(kept, log=lambda *_: None), str(tmp_path), quiet=True)):
        def _handle(self, method):
            if any(p in self.path for p in down):
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(503)
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                super()._handle(method)

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    mock_esri.load_services(kept, sample.services(str(tmp_path), base))
    path = str(tmp_path / "config.mock.jsonc")
    sample.write_config(path, base, str(tmp_path))
    with open(path, encoding="utf-8") as f:
        whole = load_jsonc(f.read())
    config = {"tickets": whole["tickets"], "notices": {"url": whole["notices"], "mail": {
        "server": "127.0.0.1", "port": exchange.server_address[1], "from": FROM, "groupAddress": DEV}}, "uptime": {"folder": str(tmp_path / "up")}}
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    now = World(tmp_path, config, down, exchange)
    monkeypatch.setattr(watch_job, "_now", lambda: now.at)
    yield now
    httpd.shutdown()
    httpd.server_close()


def test_a_tool_stops_and_its_ticket_is_made_once(world):
    leave_run(world.shared, last=EARLY - HOUR)
    [stop] = world.run()
    [t] = world.tickets()
    ticket = t["ticket"]
    assert stop["ticket"] == ticket["no"] and ticket["title"] == "停止: 定期照合が動いていない" and ticket["project"] == FEEDBACK
    kinds = {o["id"]: o["name"] for o in world.desk().home()["options"]}
    assert (kinds[ticket["kind"]], ticket["priority"], ticket["reporter"], ticket["stateClass"]) == ("不具合", "HIGH", "svc_watch", "TODO")
    body = t["ticket"].get("body") or t.get("body")
    assert "始まり\n2026-12-30 06:05" in body and f"出来事の ID: {stop['id']}" in body and "#logs/uptime （ミカゲ" in body and "影響\n撮像済み" in body
    # 開発者グループ was mailed of it: no 通知 of the ticket too.
    assert len(world.mails) == 1 and not world.notices()
    world.run()
    assert len(world.tickets()) == 1 and not world.tickets()[0]["comments"]

    leave_run(world.shared, last=world.at + 4 * MINUTE)
    [stop] = world.run()
    [t] = world.tickets()
    assert stop["to"] == world.at and stop["ticketBack"] == world.at
    [said] = t["comments"]
    assert said["body"].startswith("復旧。停止していた時間: 2026-12-30 06:05 から 2026-12-30 06:15 まで（10 分）") and said["author"] == "svc_watch"
    assert t["ticket"]["stateClass"] == "TODO"  # (nobody's ticket is finished by itself)
    assert "チケット: TKT-" in world.mails[-1][1].get_content()
    world.run()
    assert len(world.tickets()[0]["comments"]) == 1
    # What wrote them is in the 監査ログ of the tool, as the other tools' edits are.
    assert list((world.own / "audit").rglob("*.jsonl"))
    # The page has its number.
    shown = board.board(parse_config(world.config)[0].uptime, world.at)["incidents"]
    assert [i["ticket"] for i in shown if i["level"] == STOP] == [stop["ticket"]]


def test_arcgis_stops_and_its_ticket_is_made_after_it_is_back(world):
    world.run()
    world.down.add("/arcgis/")
    world.run()
    [stop] = world.run()
    assert not stop["ticket"] and "チケットは、チケットの表が使えるようになった回に書く" in world.log() and "失敗: 停止のチケット" not in world.log()
    world.run()
    world.down.clear()
    [stop] = world.run()  # (the first answer: still 停止 for the states, and its table takes the ticket)
    assert stop["to"] is None and stop["ticket"] and not world.tickets()[0]["comments"]
    [stop] = world.run()
    [t] = world.tickets()
    assert stop["to"] and len(t["comments"]) == 1 and "止まった対象\n- " in (t["ticket"].get("body") or t.get("body"))


def test_an_answer_lost_makes_no_second_ticket(world, monkeypatch):
    leave_run(world.shared, last=EARLY - HOUR)
    real = TicketDesk._record

    def lost(self, rows):
        monkeypatch.setattr(TicketDesk, "_record", real)
        raise EsriError("応答なし")
    monkeypatch.setattr(TicketDesk, "_record", lost)
    [stop] = world.run(code=1)
    assert not stop["ticket"] and "停止のチケットは書き込み不可（次の回に書く）: 応答なし" in world.log()
    [stop] = world.run()
    assert [t["ticket"]["no"] for t in world.tickets()] == [stop["ticket"]]
    # Another PC that lost the number too finds the same one.
    kept = store.read_state(str(world.shared))
    for i in kept.incidents:
        i["ticket"] = ""
    ticketing.file_tickets(kept.incidents, world.client(), parse_config(world.config)[0], world.at, False, "GIS-PC09", "", lambda: None)
    assert len(world.tickets()) == 1 and [i["ticket"] for i in kept.incidents if i["level"] == STOP] == [stop["ticket"]]


def test_without_a_mail_the_ticket_makes_a_notice(world):
    world.config["notices"] = world.config["notices"]["url"]
    world.desk().project_save({"id": FEEDBACK, "set": {"managers": ["dev"]}})
    leave_run(world.shared, last=EARLY - HOUR)
    [stop] = world.run()
    assert world.notices() == [f"{stop['ticket']} 停止: 定期照合が動いていない"]


def test_a_ticket_somebody_deleted_is_let_go(world):
    leave_run(world.shared, last=EARLY - HOUR)
    world.run()
    desk = world.desk()
    desk._write("url", deletes=[r["oid"] for r in desk.tables.rows("url", desk.tables.equals("url", "title", "停止: 定期照合が動いていない"))])
    leave_run(world.shared, last=world.at + 4 * MINUTE)
    [stop] = world.run()
    assert stop["ticketBack"] and not world.tickets()


def test_what_gets_a_ticket():
    def one(level=STOP, to=None, **more):
        return {"id": "INC", "level": level, "from": EARLY, "to": to, "ticket": "", "quiet": False, **more}
    now = EARLY + 3 * DAY

    def kinds(i, muted=False):
        return [what for what, _i in ticketing.due([i], now, muted)]
    assert kinds(one()) == ["new"] and kinds(one(), muted=True) == []
    assert kinds(one(to=now - HOUR)) == ["new"] and kinds(one(to=now - 2 * DAY)) == [] and kinds(one(to=now - HOUR, quiet=True)) == []
    assert kinds(one(level="note")) == [] and kinds(one(level=WORK)) == []
    # In a ticket there is, the end is told whatever 「知らせを止める」 says.
    assert kinds(one(to=now - 2 * DAY, ticket="TKT-000001", quiet=True), muted=True) == ["back"]
    assert kinds(one(to=now, ticket="TKT-000001", ticketBack=now)) == [] and kinds(one(ticket="TKT-000001")) == []
    assert "確認の対象から外れた" in ticketing.back_of(one(to=now, gone=True))


def test_no_project_no_ticket(world):
    world.config["tickets"] = {k: v for k, v in world.config["tickets"].items() if k != "feedbackProject"}
    leave_run(world.shared, last=EARLY - HOUR)
    [stop] = world.run()
    assert not stop["ticket"] and "チケットの送り先（tickets.feedbackProject）なし" in world.log()
    assert not os.path.exists(world.own / "audit")
