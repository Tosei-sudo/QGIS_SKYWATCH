"""
チケット's notices by mail (core/notice_post.py; tsudo 2026-12-28), by チケットの定期処理 (ticket_job.py): besides the rows the
people's MIKAGE writes (a ticket made, 「知らせる」), what the tables tell each of about their own tickets: they are the new
担当, are named in a comment, get a reply, the ticket is done, waits for their 承認 or has one, or is due within a day. A mail
says the ticket's number, its project and the page's address. Who may not see the ticket gets none.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterable, Mapping, Sequence

from ..dashboard_text import same_user
from ..notice_mail import MailSettings, unique_addresses
from ..notice_post import AddressBook, Parcel, letter
from ..notice_table import GROUP, TEAM, USER, Target, targets_of
from ..sql import timestamp
from . import rules
from .notices import TICKET_ITEM, TICKET_RULE
from .people import load_members
from .rules import DAY
from .store import finished, unique
from .templates import DONE

if TYPE_CHECKING:
    from .service import TicketDesk

ASSIGN, MENTION, COMMENT, FINISHED, APPROVAL, DUE = (f"TICKET_{k}" for k in ("ASSIGN", "MENTION", "COMMENT", "DONE", "APPROVAL", "DUE"))


class TicketMail:
    """The `Source` of チケット."""
    item_kind = TICKET_ITEM

    def __init__(self, desk: "TicketDesk", mail: MailSettings, book: AddressBook):
        self.desk, self.mail, self.book = desk, mail, book

    # ---- what the tables tell ------------------------------------------------------------------------

    def found(self, since: int) -> list[tuple[Target, Mapping[str, Any]]]:
        t, board, now = self.desk.tables, self.desk.board(), self.desk.now()
        f, after = t.field, timestamp(since)
        comments = t.rows("comments", f"{f('comments', 'at')} >= {after}")
        changes = t.rows("changes", f"{f('changes', 'at')} >= {after}")
        tickets = {r["id"]: r for r in unique(t.found("url", "id", [r["ticket"] for r in (*comments, *changes)]))}
        due = [r for r in unique(t.rows("url", f"{f('url', 'stateClass')} <> '{DONE}' AND {f('url', 'due')} > {timestamp(now)} "
                                               f"AND {f('url', 'due')} <= {timestamp(now + DAY)}")) if r["assignee"] and not finished(r)]
        rows = [w for where in t.is_in("watches", "ticket", tickets) for w in t.rows("watches", where)]
        out: list[tuple[Target, Mapping[str, Any]]] = []

        def tell(ticket: Mapping[str, Any], what: str, kind: str, said: str, by: str, at: int, users: Iterable[str] = (), teams: Iterable[str] = ()) -> None:
            about = {"event": f"{TICKET_ITEM}:{ticket['id']}:{what}", "kind": kind, "title": f"{ticket['no']} {ticket['title']}", "body": said,
                     "itemKind": TICKET_ITEM, "item": ticket["id"], "level": ticket.get("level") or "", "by": by, "at": at}
            out.extend((target, about) for target in targets_of(users, teams, but=by))

        def watching(ticket: Mapping[str, Any]) -> list[str]:
            of = [w for w in rows if w["ticket"] == ticket["id"]]
            off = {w["user"].upper() for w in of if not w["watching"]}
            return [u for u in (ticket["reporter"], ticket["assignee"], *(w["user"] for w in of if w["watching"])) if u and u.upper() not in off]

        for c in comments:
            ticket = tickets.get(c["ticket"])
            if ticket is not None:
                named = c["mentions"]
                tell(ticket, f"MENTION:{c['id']}", MENTION, "コメントでの指名", c["author"], c["at"], named)
                tell(ticket, f"COMMENT:{c['id']}", COMMENT, "チケットの返信", c["author"], c["at"], [u for u in watching(ticket) if not any(same_user(u, n) for n in named)])
        for c in changes:
            ticket = tickets.get(c["ticket"])
            if ticket is None:
                continue
            to = {x.get("field"): str(x.get("to") or "") for x in c["changes"] if isinstance(x, dict)}
            # (As it is now: what was changed again meanwhile is not told.)
            if to.get("assignee") and same_user(to["assignee"], ticket["assignee"]) and not finished(ticket):
                tell(ticket, f"ASSIGN:{c['id']}", ASSIGN, "担当に指定", c["actor"], c["at"], [ticket["assignee"]])
            if to.get("state") and to["state"] == ticket["state"] and finished(ticket):
                tell(ticket, f"DONE:{c['id']}", FINISHED, "チケットの完了", c["actor"], c["at"], watching(ticket))
            if c["action"] == "REQUEST" and ticket.get("approval") == "WAITING":
                setting, project = board.setting(ticket["project"], "APPROVAL"), board.projects.get(ticket["project"])
                users, teams = (setting.get(k) if isinstance(setting.get(k), list) else [] for k in ("users", "teams"))
                tell(ticket, f"REQUEST:{c['id']}", APPROVAL, "チケットの承認待ち", c["actor"], c["at"], *(
                    (users, teams) if users or teams else (project["managers"] if project is not None else [],)))
            if to.get("approval") in ("APPROVED", "RETURNED"):
                tell(ticket, f"APPROVAL:{c['id']}", APPROVAL, "チケットの" + ("承認" if to["approval"] == "APPROVED" else "差し戻し"), c["actor"], c["at"], watching(ticket))
        for ticket in due:
            tell(ticket, f"DUE:{ticket['due']}", DUE, "チケットの期限（1 日以内）", "", now, [ticket["assignee"]])
        return out

    # ---- the letters ---------------------------------------------------------------------------------

    def _sees(self, ticket: Mapping[str, Any], user: str, teams: frozenset, watching: Iterable[str]) -> bool:
        project = self.desk.board().projects.get(ticket["project"])
        if project is None:
            return False
        access = rules.access_of(project, user, teams, feedback=self.desk.settings.feedback_project)
        return rules.sees(project, access, ticket, user, any(same_user(w, user) for w in watching))

    def _to(self, ticket: Mapping[str, Any], rows: Sequence[dict], members: Mapping[str, frozenset]) -> tuple[tuple[str, ...], list[str]]:
        """(the addresses, those who should get it and have none) of an event's rows."""
        people: dict[str, str] = {}
        for r in rows:
            for u in [r["target"]] if r["targetKind"] == USER else [u for u, t in members.items() if r["targetKind"] == TEAM and r["target"] in t]:
                if u and not same_user(u, r["by"]):
                    people.setdefault(u.upper(), u)
        project, watching = self.desk.board().projects.get(ticket["project"]), []
        if project is not None and project["viewMode"] == "MEMBERS":
            t = self.desk.tables
            watching = [w["user"] for w in t.rows("watches", t.equals("watches", "ticket", ticket["id"])) if w["watching"]]
        teams = {u.upper(): t for u, t in members.items()}
        to, without = self.book.split(u for k, u in people.items() if self._sees(ticket, u, teams.get(k, frozenset()), watching))
        if any(r["targetKind"] == GROUP for r in rows):
            # (Its people see every ticket.)
            (to if self.mail.group else without).append(self.mail.group or "開発者グループ")
        return unique_addresses(to), without

    def parcels(self, events: Sequence[list[dict[str, Any]]]) -> tuple[list[Parcel], list[str]]:
        desk = self.desk
        board, config = desk.board(), desk.config
        members, unread = load_members(desk.client, config)
        tickets = {r["id"]: r for r in desk.tables.found("url", "id", [rows[0]["item"] for rows in events])}
        notes = [f"ポータルのグループの名簿が読み込み不可のチームには送信不可: {'、'.join(unread)}"] if unread and any(
            r["targetKind"] == TEAM for rows in events for r in rows) else []
        out = []
        for rows in events:
            ticket, oids, first = tickets.get(rows[0]["item"]), tuple(r["oid"] for r in rows), rows[0]
            to, without = self._to(ticket, rows, members) if ticket is not None else ((), [])
            if without and ticket is not None:
                notes.append(f"{ticket['no']} の通知のメールの宛先なし: {'、'.join(without)}")
            if ticket is None or not to:
                out.append(Parcel(oids))
                continue
            by_rule = first["kind"] == TICKET_RULE
            out.append(Parcel(oids, letter(
                self.mail, config, to, "チケットの通知" if by_rule else first["body"], ticket["no"],
                (board.projects.get(ticket["project"]) or {}).get("name") or ticket["project"], ("題名", ticket["title"]),
                [("通知", first["body"])] if by_rule else [],
                config.classification.of_item("TBL_TICKET", ticket.get("level") or "", *(r["level"] for r in rows)),
                [f"http://127.0.0.1:{config.analysis_port}/#tickets/{ticket['no']}", "（MIKAGE を起動している PC で開けます）"])))
        return out, notes


__all__ = ["TicketMail"]
