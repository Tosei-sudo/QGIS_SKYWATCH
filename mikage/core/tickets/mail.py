"""
通知のメール of チケット管理 (core/notice_mail.py; tsudo 2026-12-28): the rows of TBL_NOTICE not mailed yet, sent by チケットの定期処理
(ticket_job.py) to those they are for, one mail an event. A mail says the ticket's number, its project and the page's
address; its 題名 only up to `notices.mail.titleLevel`. Who may not see the ticket gets none.

A row is marked (MAILED_AT) before its mail is handed to the server, and the mark is taken back when the server takes
nothing: a table that cannot be written then costs a mail, never the same mail every five minutes.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping, Optional

from ..classification import Marking, text as marked
from ..dashboard_text import same_user
from ..notice_mail import Letter, MailError, MailSettings, Postman, address_of, unique_addresses
from ..notice_table import GROUP, TEAM, USER
from ..users import load_addresses
from . import rules
from .notices import TICKET_CREATE, TICKET_ITEM
from .people import load_members
from .rules import HOUR

if TYPE_CHECKING:
    from .service import Board, TicketDesk

#: What is older is not mailed any more: neither when `notices.mail` is first written, nor after the tool stood still.
MAILED_FOR = 24 * HOUR
#: The most mails of one run (the rest next time).
MOST = 200
TEST = "これは MIKAGE の通知メールの確認です。届いていれば、設定ファイルの notices.mail で送信できます。"


def test_letter(to: str) -> Letter:
    return Letter((to,), "[MIKAGE] 通知メールの確認", TEST + "\n")


class _Readers:
    """Who the rows are for, and their addresses: read once a run."""

    def __init__(self, desk: "TicketDesk", board: "Board", mail: MailSettings):
        self.desk, self.board, self.mail = desk, board, mail
        self.teams, unread = load_members(desk.client, desk.config)
        self.unread = f"ポータルのグループの名簿を読めないチームには送信不可: {'、'.join(unread)}" if unread else ""
        users = getattr(desk.config, "users", None)
        self.addresses = load_addresses(desk.client, users) if users is not None else {}

    def sees(self, ticket: Mapping[str, Any], user: str, watching: Iterable[str]) -> bool:
        project = self.board.projects.get(ticket["project"])
        if project is None:
            return False
        mine = next((t for u, t in self.teams.items() if same_user(u, user)), frozenset())
        access = rules.access_of(project, user, mine, feedback=self.desk.settings.feedback_project)
        return rules.sees(project, access, ticket, user, any(same_user(w, user) for w in watching))

    def of(self, ticket: Mapping[str, Any], rows: list[dict]) -> tuple[tuple[str, ...], list[str]]:
        """(the addresses, those who should get it and have none) of an event's rows."""
        people: dict[str, str] = {}
        for r in rows:
            named = [r["target"]] if r["targetKind"] == USER else [u for u, t in self.teams.items() if r["targetKind"] == TEAM and r["target"] in t]
            for u in named:
                if u and not same_user(u, r["by"]):
                    people.setdefault(u.upper(), u)
        project = self.board.projects.get(ticket["project"])
        watching: list[str] = []
        if project is not None and project["viewMode"] == "MEMBERS":
            t = self.desk.tables
            watching = [w["user"] for w in t.rows("watches", t.equals("watches", "ticket", ticket["id"])) if w["watching"]]
        to, without = [], []
        for u in people.values():
            if self.sees(ticket, u, watching):
                address = address_of(self.mail, u, self.addresses)
                (to if address else without).append(address or u)
        if any(r["targetKind"] == GROUP for r in rows):
            # (Its people see every ticket.)
            (to if self.mail.group else without).append(self.mail.group or "開発者グループ")
        return unique_addresses(to), without


def _title_level(desk: "TicketDesk", mail: MailSettings, ticket: Mapping[str, Any], rows: list[dict]) -> tuple[bool, Optional[Marking]]:
    """Whether a mail may have the ticket's 題名, and its 機密区分 (one that cannot be told: no)."""
    levels = desk.config.classification
    limit, own = levels.find(mail.title_level), levels.of_item("TBL_TICKET", ticket.get("level") or "", *(r["level"] for r in rows))
    return limit is not None and own is not None and own.rank <= limit.rank, own


def letter_of(desk: "TicketDesk", mail: MailSettings, project: str, ticket: Mapping[str, Any], rows: list[dict], to: tuple[str, ...]) -> Letter:
    first = rows[0]
    said = "新しいチケット" if first["kind"] == TICKET_CREATE else "チケットの知らせ"
    titled, level = _title_level(desk, mail, ticket, rows)
    lines = [f"{said}: {ticket['no']}", f"プロジェクト: {project}"]
    if titled:
        lines += [f"題名: {ticket['title']}", *([f"知らせ: {first['body']}"] if first["kind"] != TICKET_CREATE and first["body"] else [])]
    lines += ["", f"http://127.0.0.1:{desk.config.analysis_port}/#tickets/{ticket['no']}", "（ミカゲを起動している PC で開けます）", "",
              "このメールは MIKAGE が自動で送っています。返信は届きません。"]
    subject = f"[MIKAGE] {said} {ticket['no']} {ticket['title'] if titled else f'（{project}）'}"
    text = "\n".join(lines) + "\n"
    return Letter(to, *((marked(subject, level), marked(text, level)) if titled else (subject, text)))


def send(desk: "TicketDesk", postman: Callable[[MailSettings], Postman] = Postman, cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """One run: {sent: the mails, notes: who has no address, failed: why some were not sent}. EsriError when a table cannot be read."""
    out: dict[str, Any] = {"sent": 0, "notes": [], "failed": []}
    mail = getattr(getattr(desk.config, "notices", None), "mail", None)
    if desk.told is None or mail is None:
        return out
    now = desk.now()
    events: dict[str, list[dict]] = {}
    for r in desk.told.unsent(TICKET_ITEM, now - MAILED_FOR):
        events.setdefault(r["event"] or r["id"], []).append(r)
    if not events:
        return out
    board = desk.board()
    tickets = {r["id"]: r for r in desk.tables.found("url", "id", [rows[0]["item"] for rows in events.values()])}
    readers = _Readers(desk, board, mail)
    letters: list[tuple[list[int], Letter]] = []
    nobody: list[int] = []
    for rows in events.values():
        ticket, oids = tickets.get(rows[0]["item"]), [r["oid"] for r in rows]
        to, without = readers.of(ticket, rows) if ticket is not None else ((), [])
        if without and ticket is not None:
            out["notes"].append(f"{ticket['no']} の通知のメールの宛先なし: {'、'.join(without)}")
        if ticket is None or not to:
            nobody += oids
            continue
        project = (board.projects.get(ticket["project"]) or {}).get("name") or ticket["project"]
        letters.append((oids, letter_of(desk, mail, project, ticket, rows, to)))
    if readers.unread and any(r["targetKind"] == TEAM for rows in events.values() for r in rows):
        out["notes"].append(readers.unread)
    desk.told.mailed(nobody, now)
    if not letters:
        return out
    try:
        with postman(mail) as post:
            for k, (oids, letter) in enumerate(letters):
                if k >= MOST or cancelled():
                    out["failed"].append(f"通知のメール {len(letters) - k} 件は次の回")
                    break
                desk.told.mailed(oids, desk.now())
                try:
                    refused = post.send(letter)
                except MailError:
                    desk.told.mailed(oids, None)
                    raise
                if len(refused) < len(letter.to):
                    out["sent"] += 1
                elif any(code < 500 for code, _why in refused.values()):  # (busy: the same one again next time)
                    desk.told.mailed(oids, None)
                for address, (code, why) in refused.items():
                    out["failed"].append(f"{address} あてのメールをサーバーが断った: {code} {why}")
    except MailError as error:
        out["failed"].append(str(error))
    return out


__all__ = ["letter_of", "send", "test_letter"]
