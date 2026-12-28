"""
チケット管理's notices for one person, made from the tables each time (nothing is sent: MIKAGE has no server of its
own): what others did to the tickets they watch, where they were named (`@`), what waits for their 承認, their tickets
near the 期限, and the new tickets of the projects they are 管理者 of; and what 汎用通知 (TBL_NOTICE, with the settings'
`notices`) has for them: a ticket made, told to 「開発者グループ」 or by a 自動化 「知らせる」, and 「知らせる」 of other moments.
Without that table, or while it cannot be read, the rest is told as ever. Read: up to when they opened the ticket or did
something to it themselves, or 「すべて既読」 (the row of TBL_TICKET_WATCH whose ticket is `*`).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

from ..dashboard_text import same_user
from ..esri import EsriError, contains, quote
from ..sql import timestamp
from . import rules
from .store import ROW_ROLES, finished, unique
from .templates import DONE

if TYPE_CHECKING:
    from .service import TicketDesk

DAYS, MOST = 30, 200
#: TBL_NOTICE's rows of tickets: ITEM_KIND; NOTICE_KIND of a ticket made, and of a 自動化 「知らせる」.
TICKET_ITEM, TICKET_CREATE, TICKET_RULE = "TICKET", "TICKET_CREATE", "TICKET_RULE"


def _change_text(c: dict, user: str) -> tuple[str, str]:
    """(kind, text) of a change's notice."""
    changes = [x for x in c["changes"] if isinstance(x, dict)]
    action = c["action"]
    if action in ("REQUEST", "APPROVE", "RETURN"):
        said = {"REQUEST": "承認を申請", "APPROVE": "承認", "RETURN": "差し戻し"}[action]
        return "APPROVAL", said + (f": {c['note']}" if c.get("note") else "")
    if any(x.get("field") == "assignee" and same_user(str(x.get("to") or ""), user) for x in changes):
        return "ASSIGN", "あなたを担当に指定"
    state = next((x for x in changes if x.get("field") == "state"), None)
    if state is not None:
        return "STATE", f"状態: {state.get('fromText') or 'なし'} → {state.get('toText') or 'なし'}"
    if action == "SAME":
        return "CHANGE", "「自分も同じ」"
    if action == "ATTACH":
        return "CHANGE", "、".join(f"添付: {x['toText']}" if x.get("toText") else f"添付を削除: {x.get('fromText') or ''}" for x in changes)
    return "CHANGE", "、".join(f"{x.get('label')}: {x.get('toText') or 'なし'}" if x.get("field") != "body" else "内容を変更" for x in changes[:4]) or (c.get("note") or "変更")


def _comments_noticed(t: Any, user: str, since: int, f: Callable, named: list, tickets: dict, watching: list,
                      add: Callable) -> None:
    """Others' comments on one's tickets, and those that name one."""
    said = {c["id"] for c in named}
    comments = [c for where in t.is_in("comments", "ticket", watching) for c in t.rows("comments", f"{where} AND {f('comments', 'at')} >= {timestamp(since)}")]
    for c in unique([*named, *comments]):
        if not same_user(c["author"], user) and c["ticket"] in tickets:
            add(c["id"], tickets[c["ticket"]], "MENTION" if c["id"] in said else "COMMENT", c["author"], c["at"] or 0, " ".join(c["body"].split()) or "添付")


def _told_noticed(desk: "TicketDesk", t: Any, board: Any, since: int, roles: tuple, own: list, tickets: dict, add: Callable):
    """What the 汎用通知 told: new tickets and what a 自動化 did; the problem of reading it."""
    told, problem = _told(desk, since)
    known = {**{r["id"]: r for r in own}, **tickets}
    known |= {r["id"]: r for r in unique(t.found("url", "id", [n["item"] for n in told if n["item"] not in known], roles))}
    for n in told:
        r = known.get(n["item"])
        if r is not None and desk._seen(board, r):
            if n["kind"] == TICKET_CREATE:  # (the same one a 管理者 has above)
                add(f"new-{r['id']}", r, "CREATE", n["by"], n["at"] or 0, "新しいチケット")
            else:
                add(n["event"], r, "RULE", n["by"], n["at"] or 0, n["body"] or "自動化")
    return problem


def _approvals_noticed(desk: "TicketDesk", t: Any, user: str, board: Any, roles: tuple, add: Callable) -> None:
    """The tickets waiting for one to approve them."""
    for r in unique(t.rows("url", t.equals("url", "approval", "WAITING"), roles)):
        project = board.projects.get(r["project"])
        if project is not None and not finished(r) and rules.approver(
                board.setting(r["project"], "APPROVAL"), user, desk.people().my_teams, any(same_user(m, user) for m in project["managers"])):
            add(f"ask-{r['id']}-{r['revision']}", r, "APPROVAL", "", r["activityAt"] or 0, "承認待ち")


def notices(desk: "TicketDesk") -> dict[str, Any]:
    now, t, user, board = desk.now(), desk.tables, desk.user, desk.board()
    since = now - DAYS * rules.DAY
    f, me, roles = t.field, quote(user.upper()), ("oid", *ROW_ROLES)
    lately = f"{f('url', 'activityAt')} >= {timestamp(since)}"
    watch = desk._watch_rows()
    own = t.rows("url", f"(UPPER({f('url', 'reporter')}) = {me} OR UPPER({f('url', 'assignee')}) = {me}) AND ({lately} OR {f('url', 'stateClass')} <> {quote(DONE)})", roles)
    named = [c for c in t.rows("comments", f"{f('comments', 'at')} >= {timestamp(since)} AND {contains(f('comments', 'mentions'), user, any_case=True)}")
             if any(same_user(m, user) for m in c["mentions"])]
    others = [i for i, w in watch.items() if w["watching"]] + [c["ticket"] for c in named]
    known = {r["id"] for r in own}
    tickets = {r["id"]: r for r in unique([*own, *t.found("url", "id", [i for i in others if i not in known], roles)]) if desk._seen(board, r)}
    watching = [i for i, r in tickets.items() if desk._watching(r) and (r["activityAt"] or 0) >= since]
    all_read, acted = (watch.get("*") or {}).get("readAt") or 0, desk._own()
    items: list[dict[str, Any]] = []

    def add(i: str, ticket: dict, kind: str, by: str, at: int, text: str) -> None:
        read = max(all_read, *((watch.get(i) or {}).get("readAt") or 0 for i in (ticket["id"], "*" + ticket["id"])), acted.get(ticket["id"], 0))
        items.append({"id": i, "ticket": ticket["id"], "no": ticket["no"], "title": ticket["title"], "project": ticket["project"], "kind": kind, "by": by, "at": at,
                      "text": text[:300], "unread": at > read})

    for where in t.is_in("changes", "ticket", watching):
        for c in t.rows("changes", f"{where} AND {f('changes', 'at')} >= {timestamp(since)}"):
            if not same_user(c["actor"], user) and c["ticket"] in tickets and (c["action"] != "CREATE" or c["changes"]):
                add(c["id"], tickets[c["ticket"]], *_notice(c, user))
    _comments_noticed(t, user, since, f, named, tickets, watching, add)
    managed = [p["id"] for p in board.projects.values() if any(same_user(m, user) for m in p["managers"]) and not p["archived"]]
    for where in t.is_in("url", "project", managed):
        for r in unique(t.rows("url", f"{where} AND {f('url', 'reportedAt')} >= {timestamp(since)}", roles)):
            if not same_user(r["reporter"], user):
                add(f"new-{r['id']}", r, "CREATE", r["reporter"], r["reportedAt"] or 0, "新しいチケット")
    problem = _told_noticed(desk, t, board, since, roles, own, tickets, add)
    _approvals_noticed(desk, t, user, board, roles, add)
    for r in own:
        if same_user(r["assignee"], user) and not finished(r) and r["due"] and r["due"] < now + rules.DAY:
            add(f"due-{r['id']}-{r['due']}", r, "DUE", "", min(now, r["due"] - rules.DAY), "期限切れ" if r["due"] < now else f"期限: {rules.date_text(r['due'])}")
    items = sorted(unique(items), key=lambda n: -n["at"])[:MOST]
    return {"items": items, "unread": sum(n["unread"] for n in items), "at": now, **({"problem": problem} if problem else {})}


def _told(desk: "TicketDesk", since: int) -> tuple[list[dict[str, Any]], str]:
    """What 汎用通知 has for the person of tickets (of other kinds the tables tell already), and why it could not be read ("": it was, or there is none)."""
    if desk.told is None:
        return [], ""
    try:
        return desk.told.told(desk.user, desk.people().my_teams, [desk.group] if desk.developer else [], since, TICKET_ITEM, (TICKET_CREATE, TICKET_RULE)), ""
    except EsriError as error:
        return [], f"通知の表の読み込みに失敗: {error}"


def _notice(c: dict, user: str) -> tuple[str, str, int, str]:
    kind, text = _change_text(c, user)
    return kind, c["actor"], c["at"] or 0, text


__all__ = ["DAYS", "notices"]
