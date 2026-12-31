"""
汎用通知のメール (core/notice_mail.py, notice_post.py, tickets/mail.py, request/approval_mail.py; tsudo 2026-12-28 「Exchangeは社内設置だね」): the setting, who is mailed what,
and what becomes of a mail the server does not take. Against the Esri stand-in and a mail server that speaks SMTP's few words.
"""
from __future__ import annotations

import json
import socketserver
import threading
import time
from email import message_from_bytes, policy

import pytest

from mikage.core.config import parse_config
from mikage.core.notice_mail import Letter, MailError, MailSettings, Postman, address_of, mail_settings_of, message_of, unique_addresses
from mikage.core.notice_table import NoticeTable
from mikage.core.notice_post import AddressBook, run as send
from mikage.core.request.api import RequestMail
from mikage.core.tickets import ticket_job
from mikage.core.tickets.mail import TicketMail
from mikage.core.tickets.rules import DAY, HOUR
from mikage.tests.test_notice_table import GROUP
from mikage.tests.test_tickets import FEEDBACK, LEVELS, levels, setting, world  # noqa: F401 (levels, world: fixtures)

FROM = "mikage@example.local"


class _Smtp(socketserver.StreamRequestHandler):
    """Exchange's 「Default Frontend」, as far as a tool needs it."""

    def say(self, text: str) -> None:
        self.wfile.write(text.encode("ascii") + b"\r\n")

    def handle(self):
        server, to = self.server, []
        self.say("220 mail.example.local Microsoft ESMTP MAIL Service ready")
        while line := self.rfile.readline():
            word = line.decode("ascii").strip()
            verb = word.split(":")[0].upper().split(" ")[0]
            address = word.partition("<")[2].partition(">")[0]
            if verb in ("EHLO", "HELO"):
                self.say("250-mail.example.local")
                self.say("250 8BITMIME")
            elif verb == "MAIL":
                to = []
                self.say(server.answers.get("MAIL", "250 2.1.0 Sender OK"))
            elif verb == "RCPT":
                answer = server.answers.get(address, "250 2.1.5 Recipient OK" if address.endswith("@example.local") else "550 5.7.54 SMTP; Unable to relay recipient")
                if answer.startswith("250"):
                    to.append(address)
                self.say(answer)
            elif verb == "DATA":
                self.say("354 Start mail input")
                data = b""
                while (part := self.rfile.readline()) != b".\r\n":
                    data += part[1:] if part.startswith(b"..") else part
                server.mails.append((to, message_from_bytes(data, policy=policy.default)))
                self.say("250 2.6.0 Queued mail for delivery")
            elif verb == "QUIT":
                self.say("221 2.0.0 Bye")
                return
            else:
                self.say("250 OK")


@pytest.fixture
def exchange():
    class Server(socketserver.ThreadingTCPServer):
        daemon_threads = allow_reuse_address = True

    server = Server(("127.0.0.1", 0), _Smtp)
    server.mails, server.answers = [], {}
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def mailed(world, exchange):  # noqa: F811
    """The world with the mail on: its people `<user name>@example.local`."""
    world.config["configItem"] = {"group": GROUP, "portal": "https://gis.example/portal"}
    at = world.config["notices"]
    world.config["notices"] = {**(at if isinstance(at, dict) else {"url": at}), "mail": {
        "server": "127.0.0.1", "port": exchange.server_address[1], "from": FROM, "address": "{user}@example.local", "groupAddress": "dev@example.local"}}
    world.exchange = exchange
    return world


def rows(world) -> list[dict]:  # noqa: F811
    config, problems = parse_config(world.config)
    assert not [p for p in problems if "notices" in p]
    return NoticeTable(world.env.client(), config.notices).rows("1=1")


def run(world, **more) -> dict:  # noqa: F811
    desk = world.desk("job", True)
    mail = desk.config.notices.mail
    book = AddressBook(desk.client, desk.config, mail)
    return send(desk.told, mail, [TicketMail(desk, mail, book), RequestMail(desk.client, desk.config, mail, book)], desk.now, **more)


def subjects(world) -> list[tuple[str, str]]:  # noqa: F811
    """(what is said of which ticket, to whom) of the mails since asked last."""
    out = [(m["Subject"].replace("[MIKAGE] ", "").partition(" （")[0], "・".join(sorted(a.partition("@")[0] for a in to))) for to, m in world.exchange.mails]
    world.exchange.mails.clear()
    return out


# ---- the setting ---------------------------------------------------------------------------------------


def test_the_setting():
    problems: list[str] = []
    assert mail_settings_of({"server": "mail.example.local", "from": FROM}, problems) == MailSettings("mail.example.local", FROM) and problems == []
    whole = mail_settings_of({"server": "m", "port": 587, "startTls": True, "from": FROM, "address": "{user}@example.local", "groupAddress": "dev@example.local",
                              "titleLevel": "秘密"}, problems)
    assert whole == MailSettings("m", FROM, 587, True, "{user}@example.local", "dev@example.local", "秘密") and problems == []
    for wrong in ({}, {"server": "smtp://mail", "from": FROM}, {"server": "m"}, {"server": "m", "from": "MIKAGE"}, {"server": "m", "from": FROM, "port": "25"},
                  {"server": "m", "from": FROM, "address": "example.local"}, {"server": "m", "from": FROM, "startTls": 1},
                  {"server": "m", "from": FROM, "groupAddress": "開発"}, {"server": "m", "from": FROM, "kinds": []},
                  {"server": "m", "from": FROM, "kinds": ["CREATE"]}, "mail.example.local"):
        before = len(problems)
        assert mail_settings_of(wrong, problems) is None and len(problems) > before, wrong
    # A password has no place in a file everybody reads: an unknown key is said, the rest works.
    said: list[str] = []
    assert mail_settings_of({"server": "m", "from": FROM, "password": "x"}, said) and "notices.mail.password は使用不可のキー" in said[0]


def test_the_table_is_used_without_the_mail_when_that_is_wrong():
    url = "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/78"
    config, problems = parse_config({"notices": {"url": url, "mail": {"server": ""}}})
    assert config.notices is not None and config.notices.mail is None and any("notices.mail.server" in p for p in problems)
    good = {"server": "m", "from": FROM, "titleLevel": "秘"}
    config, problems = parse_config({"notices": {"url": url, "mail": good}, "classification": LEVELS})
    assert config.notices.mail is not None and [p for p in problems if "titleLevel" in p] == ["notices.mail.titleLevel の「秘」は classification.levels にない区分"]
    assert not [p for p in parse_config({"notices": {"url": url, "mail": {**good, "titleLevel": "秘密"}}, "classification": LEVELS})[1] if "titleLevel" in p]


def test_the_address():
    settings = MailSettings("m", FROM, address="{user}@example.local")
    assert address_of(settings, "Sato", {}) == "Sato@example.local" and address_of(settings, "CORP\\sato", {}) == "sato@example.local"
    assert address_of(settings, "sato", {"SATO": "h.sato@example.local"}) == "h.sato@example.local"
    # What SMTP cannot take is nobody's address.
    assert address_of(settings, "佐藤", {}) == address_of(settings, "a b", {}) == address_of(settings, "sato", {"SATO": "x\r\nBcc: y@z"}) == ""
    assert address_of(MailSettings("m", FROM), "sato", {}) == ""
    assert unique_addresses(["A@x", "a@X", "", "b@x"]) == ("A@x", "b@x")


def test_a_mail_is_one_nobody_answers():
    m = message_of(MailSettings("m", FROM), Letter(("a@example.local", "b@example.local"), "題名\r\nBcc: c@example.local", "本文\n"))
    back = message_from_bytes(m.as_bytes(), policy=policy.default)
    assert (back["Subject"], back["Bcc"], back["To"]) == ("題名 Bcc: c@example.local", None, "a@example.local, b@example.local")
    assert (back["Auto-Submitted"], back["X-Auto-Response-Suppress"], back["From"]) == ("auto-generated", "All", f"MIKAGE <{FROM}>")
    assert back.get_content().strip() == "本文" and m.as_bytes().isascii()
    long = message_of(MailSettings("m", FROM), Letter(("a@example.local",), "観測記録の保存がサーバーで断られる " * 14, "x"))
    assert message_from_bytes(long.as_bytes(), policy=policy.default)["Subject"] == " ".join(("観測記録の保存がサーバーで断られる " * 14).split())


# ---- who is mailed what ----------------------------------------------------------------------------------


def test_a_report_is_mailed_once_to_the_managers_and_the_developers(mailed):
    t = mailed.make(FEEDBACK, "sato", title="保存できない")
    assert run(mailed) == {"sent": 1, "notes": [], "failed": []}
    (to, m), = mailed.exchange.mails
    assert sorted(to) == ["dev@example.local", "tester@example.local"] and "sato" not in m["To"]
    text = m.get_content()
    name = mailed.desk().board().projects[FEEDBACK]["name"]
    assert m["Subject"] == f"[MIKAGE] 新しいチケット {t['no']} （{name}）" and f"プロジェクト: {name}" in text
    assert f"http://127.0.0.1:47632/#tickets/{t['no']}" in text and "保存できない" not in text + m["Subject"]
    assert all(r["mailedAt"] for r in rows(mailed))
    # The next run: nothing more, and the server is not even asked.
    assert run(mailed, postman=None) == {"sent": 0, "notes": [], "failed": []}
    assert len(mailed.exchange.mails) == 1


def test_the_title_up_to_a_level(mailed, levels):  # noqa: F811
    mailed.config["classification"] = LEVELS
    mailed.config["notices"]["mail"]["titleLevel"] = "秘密"
    open_, shut = mailed.make(FEEDBACK, "sato", title="保存できない"), mailed.make(FEEDBACK, "sato", title="極秘の件", level="極秘")
    assert run(mailed)["sent"] == 2
    first, second = (m for _to, m in mailed.exchange.mails)
    # (With its level's mark, as whatever is handed on.)
    assert first["Subject"] == f"【秘】[MIKAGE] 新しいチケット {open_['no']} 保存できない" and "題名: 保存できない" in first.get_content()
    assert shut["no"] in second["Subject"] and "極秘の件" not in second["Subject"] + second.get_content()


def test_a_team_and_those_who_may_not_see_it(mailed):
    teams = {t["name"]: t["id"] for t in mailed.desk().home()["teams"]}
    team = teams["第1班"]
    inside = {u for u in ("tester", "suzuki", "yamada", "sato", "tanaka") if any(t["id"] == team and t["mine"] for t in mailed.desk(u).home()["teams"])}
    everyone, members = mailed.project(), mailed.project(viewMode="MEMBERS", workAll=False, workTeams=["TEAM-NONE"], createAll=True)
    for p in (everyone, members):
        setting(mailed, p, "RULE", {"on": "CREATE", "then": [{"do": "notify", "teams": [team], "users": ["kato"]}]})
        mailed.make(p, "outsider")
    assert run(mailed)["sent"] == 2
    first, second = (set(to) for to, _m in mailed.exchange.mails)
    assert {f"{u}@example.local" for u in inside} | {"kato@example.local", "owner@example.local"} <= first
    # 「見られる人」が進める人だけ: its 管理者 alone.
    assert inside and second == {"owner@example.local"}


def test_a_team_kept_on_the_portal(mailed, monkeypatch):
    """Its people are the portal group's, whoever the tool runs as; one whose list cannot be read gets nothing, and the log says so."""
    from dataclasses import replace

    from mikage.core import portal_groups
    from mikage.core.tickets import people

    team = next(t["id"] for t in mailed.desk().home()["teams"] if t["name"] == "第1班")
    own = people._groups

    def linked(client, config):
        groups, ids = own(client, config)
        return [replace(g, users=(), portal_group="g-1") if g.name == "第1班" else g for g in groups], ids

    monkeypatch.setattr(people, "_groups", linked)
    monkeypatch.setattr(portal_groups, "portal_of", lambda url: "https://gis.example/portal")
    monkeypatch.setattr(portal_groups, "is_member", lambda group: True)
    monkeypatch.setattr(portal_groups, "group_members", lambda client, portal, group: [portal_groups.PortalMember("kato@CORP")])
    p = mailed.project()
    setting(mailed, p, "RULE", {"on": "CREATE", "then": [{"do": "notify", "teams": [team]}]})
    mailed.make(p, "owner")
    assert run(mailed)["sent"] == 1 and mailed.exchange.mails[0][0] == ["kato@example.local"]
    monkeypatch.setattr(portal_groups, "portal_of", lambda url: None)
    mailed.make(p, "owner")
    done = run(mailed)
    assert done["sent"] == 0 and done["notes"] == ["ポータルのグループの名簿が読み込み不可のチームには送信不可: 第1班"]


def test_what_the_users_table_says_goes_first(mailed, monkeypatch):
    mailed.config["users"] = "https://gis.example/arcgis/rest/services/MIKAGE/FeatureServer/54"
    monkeypatch.setattr("mikage.core.tickets.people._users", lambda client, config: {})
    monkeypatch.setattr("mikage.core.notice_post.load_addresses", lambda client, source: {"KATO": "ichiro.kato@example.local"})
    p = mailed.project()
    setting(mailed, p, "RULE", {"on": "CREATE", "then": [{"do": "notify", "users": ["kato", "佐藤"]}]})
    t = mailed.make(p, "owner")
    done = run(mailed)
    assert done["sent"] == 1 and mailed.exchange.mails[0][0] == ["ichiro.kato@example.local"]
    assert done["notes"] == [f"{t['no']} の通知のメールの宛先なし: 佐藤"]


def test_nobody_to_mail_is_not_looked_at_again(mailed):
    mailed.config["notices"]["mail"].pop("address")
    mailed.config["notices"]["mail"].pop("groupAddress")
    mailed.make(FEEDBACK, "sato")
    first = run(mailed)
    assert first["sent"] == 0 and "開発者グループ" in first["notes"][0] and all(r["mailedAt"] for r in rows(mailed))
    assert run(mailed) == {"sent": 0, "notes": [], "failed": []}


def test_what_is_old_is_not_mailed(mailed):
    mailed.make(FEEDBACK, "sato")
    mailed.time += DAY + HOUR
    assert run(mailed, postman=None)["sent"] == 0 and not mailed.exchange.mails


# ---- what the tables tell ------------------------------------------------------------------------------------


def test_what_happens_to_ones_tickets(mailed):
    p = mailed.project()
    states = {o["name"]: o["id"] for o in mailed.desk().home()["options"] if o["project"] == p and o["type"] == "STATE"}
    done = next(o["id"] for o in mailed.desk().home()["options"] if o["project"] == p and o["type"] == "STATE" and o["stateClass"] == "DONE")
    t = mailed.make(p, "sato")
    no = t["no"]
    run(mailed)
    assert subjects(mailed) == [(f"新しいチケット {no}", "owner")]
    mailed.desk("owner").save({"id": t["id"], "set": {"assignee": "suzuki"}})
    run(mailed)
    assert subjects(mailed) == [(f"担当に指定 {no}", "suzuki")]
    mailed.desk("suzuki").comment({"ticket": t["id"], "body": "@owner 見てください"})
    run(mailed)
    # The one named by name; the 報告者 as a reply; not who wrote it.
    assert sorted(subjects(mailed)) == [(f"コメントでの指名 {no}", "owner"), (f"チケットの返信 {no}", "sato")]
    # A change of nobody's concern is not mailed; done is, to those who watch it (not to one who stopped).
    mailed.desk("yamada").watch({"ticket": t["id"], "on": True})
    mailed.desk("suzuki").save({"id": t["id"], "set": {"priority": "HIGH"}})
    mailed.desk("suzuki").save({"id": t["id"], "set": {"state": states["対応中"]}})
    assert run(mailed)["sent"] == 0
    mailed.desk("suzuki").save({"id": t["id"], "set": {"state": done}})
    run(mailed)
    assert subjects(mailed) == [(f"チケットの完了 {no}", "sato・yamada")]
    mailed.desk("sato").watch({"ticket": t["id"], "on": False})
    mailed.desk("suzuki").comment({"ticket": t["id"], "body": "閉じました"})
    run(mailed)
    assert subjects(mailed) == [(f"チケットの返信 {no}", "yamada")]
    # Each once, and the screens show what they did before: no row of the mail's is another notice there.
    assert run(mailed) == {"sent": 0, "notes": [], "failed": []}
    heard = [n["kind"] for n in mailed.desk("sato").notices()["items"]]
    assert "RULE" not in heard and heard.count("COMMENT") <= 2 and all(r["mailedAt"] for r in rows(mailed))


def test_what_was_changed_again_is_not_told(mailed):
    p = mailed.project()
    t = mailed.make(p, "owner")
    for user in ("suzuki", "sato"):
        mailed.desk("owner").save({"id": t["id"], "set": {"assignee": user}})
    run(mailed)
    assert subjects(mailed) == [(f"担当に指定 {t['no']}", "sato")]


def test_the_due_day_and_the_approval(mailed):
    p = mailed.project()
    states = {o["name"]: o["id"] for o in mailed.desk().home()["options"] if o["project"] == p and o["type"] == "STATE"}
    t = mailed.make(p, "owner", assignee="suzuki", due=mailed.time + 20 * HOUR)
    run(mailed)
    assert sorted(subjects(mailed)) == [(f"チケットの期限（1 日以内） {t['no']}", "suzuki"), (f"担当に指定 {t['no']}", "suzuki")]
    mailed.time += HOUR
    assert run(mailed)["sent"] == 0  # (once for a 期限)
    setting(mailed, p, "APPROVAL", {"states": [states["確認待ち"]], "users": ["kacho"], "count": 1})
    a = mailed.make(p, "sato")
    run(mailed)
    subjects(mailed)
    mailed.desk("sato").approval({"ticket": a["id"], "action": "request"})
    run(mailed)
    assert subjects(mailed) == [(f"チケットの承認待ち {a['no']}", "kacho")]
    mailed.desk("kacho").approval({"ticket": a["id"], "action": "return", "note": "範囲を狭く"})
    run(mailed)
    assert subjects(mailed) == [(f"チケットの差し戻し {a['no']}", "sato")]


def test_only_the_kinds_chosen(mailed):
    mailed.config["notices"]["mail"]["kinds"] = ["TICKET_ASSIGN"]
    p = mailed.project()
    t = mailed.make(p, "sato")
    mailed.desk("owner").save({"id": t["id"], "set": {"assignee": "suzuki"}})
    mailed.desk("suzuki").comment({"ticket": t["id"], "body": "見ます"})
    run(mailed)
    assert subjects(mailed) == [(f"担当に指定 {t['no']}", "suzuki")] and {r["kind"] for r in rows(mailed)} == {"TICKET_CREATE", "TICKET_ASSIGN"}


def test_the_approval_of_requests(mailed, monkeypatch):
    from mikage.core.request import approval, approval_mail
    from mikage.core.request.approval import APPLY, APPROVE, RETURN, ApprovalRecord
    from mikage.core.request.groups import RequestGroup

    client = mailed.env.client()
    store = parse_config(mailed.config)[0].request_stores[0]
    groups = [RequestGroup("第1課", users=("ta",), coordinators=("kacho",)), RequestGroup("第2課", users=("tb",), coordinator_group="g-leads")]
    monkeypatch.setattr(approval_mail, "load_groups", lambda *_a: groups)
    monkeypatch.setattr(approval_mail, "portal_users", lambda _c, _u, group: ("bucho", "tb") if group == "g-leads" else None)

    def log(request: str, action: str, actor: str, group: str = "第1課", ago: int = 0, name: str = "大阪湾") -> None:
        approval.add_records(client, store, None, [ApprovalRecord(request, action, name, group, actor, mailed.now() - ago)])

    log("R-1", APPLY, "ta")
    log("R-2", APPLY, "tb", "第2課")
    run(mailed)
    assert subjects(mailed) == [("撮像依頼の申請（第1課） R-1", "kacho"), ("撮像依頼の申請（第2課） R-2", "bucho")]
    # The answer goes to who asked, also one asked for days ago; an 申請 answered already is not told.
    log("R-1", RETURN, "kacho")
    log("R-3", APPLY, "ta", ago=5 * DAY)
    log("R-3", APPROVE, "kacho")
    log("R-4", APPLY, "ta")
    log("R-4", APPROVE, "kacho")
    run(mailed)
    assert sorted(subjects(mailed)) == [("撮像依頼の差し戻し（第1課） R-1", "ta"), ("撮像依頼の承認（第1課） R-3", "ta"), ("撮像依頼の承認（第1課） R-4", "ta")]
    assert run(mailed)["sent"] == 0 and {r["kind"] for r in rows(mailed)} == {"REQUEST_APPROVAL"}
    # まとめ役 whose list cannot be read: said once.
    monkeypatch.setattr(approval_mail, "portal_users", lambda *_a: None)
    log("R-5", APPLY, "tb", "第2課")
    assert run(mailed)["notes"] == ["撮像依頼 R-5 の通知のメールの宛先なし: まとめ役のポータルのグループ（名簿は読み込み不可）"] and run(mailed)["notes"] == []


def test_one_feature_that_cannot_be_read_does_not_stop_the_other(mailed, monkeypatch):
    from mikage.core.esri import EsriError
    from mikage.core.request import approval_mail

    def no(*_a, **_k):
        raise EsriError("読めない")

    monkeypatch.setattr(approval_mail, "load_records", no)
    mailed.make(FEEDBACK, "sato")
    done = run(mailed)
    assert done["sent"] == 1 and done["failed"] == ["通知のメールの確認: 読めない"]


# ---- a server that does not take it -------------------------------------------------------------------------


def test_a_server_that_is_down_gets_it_the_next_time(mailed):
    port = mailed.config["notices"]["mail"]["port"]
    mailed.make(FEEDBACK, "sato")
    mailed.config["notices"]["mail"]["port"] = 1
    done = run(mailed)
    assert done["sent"] == 0 and "127.0.0.1:1 に接続不可" in done["failed"][0] and not any(r["mailedAt"] for r in rows(mailed))
    mailed.config["notices"]["mail"]["port"] = port
    mailed.exchange.answers["MAIL"] = "530 5.7.57 Client not authenticated to send mail"
    done = run(mailed)
    assert done["sent"] == 0 and "530 5.7.57" in done["failed"][0] and not any(r["mailedAt"] for r in rows(mailed))
    mailed.exchange.answers.clear()
    assert run(mailed)["sent"] == 1


def test_an_address_the_server_refuses(mailed):
    mailed.config["notices"]["mail"]["groupAddress"] = "dev@elsewhere.example"
    mailed.make(FEEDBACK, "sato")
    done = run(mailed)
    # The others have it; it is not tried for ever.
    assert done["sent"] == 1 and mailed.exchange.mails[0][0] == ["tester@example.local"]
    assert "dev@elsewhere.example あてのメールをサーバーが拒否: 550 5.7.54" in done["failed"][0] and all(r["mailedAt"] for r in rows(mailed))
    # Busy for all of them: the next time.
    mailed.config["notices"]["mail"].pop("groupAddress")
    mailed.exchange.answers["tester@example.local"] = "451 4.7.0 Temporary server error"
    mailed.make(FEEDBACK, "sato")
    assert run(mailed)["sent"] == 0 and [r["mailedAt"] is None for r in rows(mailed)] == [False, False, True, True]
    mailed.exchange.answers.clear()
    assert run(mailed)["sent"] == 1


def test_a_table_that_cannot_be_written_never_mails_twice(mailed, monkeypatch):
    from mikage.core.esri import EsriError

    def no(self, oids, at):
        if list(oids):
            raise EsriError("書き込み不可")

    mailed.make(FEEDBACK, "sato")
    monkeypatch.setattr(NoticeTable, "mailed", no)
    for _ in range(2):
        with pytest.raises(EsriError):
            run(mailed)
    assert mailed.exchange.mails == []


def test_many_wait_for_the_next_run(mailed, monkeypatch):
    monkeypatch.setattr("mikage.core.notice_post.MOST", 1)
    for _ in range(2):
        mailed.make(FEEDBACK, "sato")
    done = run(mailed)
    assert done["sent"] == 1 and done["failed"] == ["通知のメール 1 件は次の回"]
    assert run(mailed)["sent"] == 1 and run(mailed)["sent"] == 0


def test_a_connection_that_cannot_be_had():
    with pytest.raises(MailError, match="接続不可"):
        with Postman(MailSettings("127.0.0.1", FROM, 1), timeout=2):
            pass


# ---- the tool ----------------------------------------------------------------------------------------------


def test_the_tool_mails_and_tries_the_mail(mailed, tmp_path):
    mailed.time = int(time.time() * 1000)
    mailed.make(FEEDBACK, "sato", title="保存できない")
    path, folder = tmp_path / "config.json", tmp_path / "log"
    path.write_text(json.dumps(mailed.config, ensure_ascii=False), encoding="utf-8")
    base = ["--config", str(path), "--folder", str(folder), "--quiet"]
    assert ticket_job.main([*base, "--mail-test", "admin@example.local"]) == 0
    (to, m), = mailed.exchange.mails
    assert to == ["admin@example.local"] and m["Subject"] == "[MIKAGE] 通知メールの確認" and not any(r["mailedAt"] for r in rows(mailed))
    assert ticket_job.main(base) == 0 and len(mailed.exchange.mails) == 2
    text = "".join(f.read_text(encoding="utf-8") for f in folder.glob("tickets-*.log"))
    assert "確認のメールを送信" in text and "、通知のメール 1 件" in text
    assert ticket_job.main([*base, "--mail-test", "admin@elsewhere.example"]) == 1 and ticket_job.main([*base, "--mail-test", "admin"]) == 2
    del mailed.config["notices"]["mail"]
    path.write_text(json.dumps(mailed.config, ensure_ascii=False), encoding="utf-8")
    assert ticket_job.main([*base, "--mail-test", "admin@example.local"]) == 2
    # Without the setting: nothing is mailed, and nothing written for it.
    mailed.exchange.mails.clear()
    before = len(rows(mailed))
    mailed.desk("suzuki").comment({"ticket": mailed.make(mailed.project(), "owner")["id"], "body": "見ます"})
    assert ticket_job.main(base) == 0 and not mailed.exchange.mails and len(rows(mailed)) == before


def test_a_long_subject_keeps_its_spaces():
    """Python drops a space where it folds an encoded subject."""
    settings = MailSettings("mail", FROM)
    for said in ("[MIKAGE] 稼働状況 12/30（水）: 停止 1・注意 1", "[MIKAGE] 停止"):
        back = message_from_bytes(message_of(settings, Letter(("a@example.local",), said, "x")).as_bytes(), policy=policy.default)["Subject"]
        assert back.replace("\u00a0", " ") == said
