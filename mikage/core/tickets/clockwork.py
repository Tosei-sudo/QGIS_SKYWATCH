"""
What チケット管理 does by itself: 繰り返し (tickets made on their day), the 自動化 of 期限切れ・動きなし, and those that what
happens to MIKAGE's data starts (facts.py). ArcGIS has no place to run it, and every MIKAGE looking for it would load the
server with the people (tsudo 2026-12-27 「定期的な確認は利用者が多いと色々問題がありそうだから、外部ツールで」): one run of
scheduled_tickets.py every few minutes does it for all the projects (ticket_job.py), for the time since each setting last
ran (`ranAt`). Two of it at once make one ticket: its id comes from the 繰り返し and the day, and a second row of an id is
deleted again. It clears the 通知 (TBL_NOTICE) older than 30 days too.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping, Optional

from ..esri import EsriError, quote
from ..sql import timestamp
from . import facts, rules
from .rules import DAY, HOUR
from .store import finished, unique
from .templates import DONE

if TYPE_CHECKING:
    from .service import Board, TicketDesk

#: `ranAt` is written when a setting did something, else this often (the page tells from it that the tool runs).
ALIVE = HOUR


def tick(desk: "TicketDesk", cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
    """One run over all the projects: the tickets made, and those changed by the clock and by MIKAGE's data."""
    from .service import TicketError

    board, now = desk.board(), desk.now()
    made = changed = moved = 0
    by_data: list[dict] = []
    failed: list[str] = []
    for s in list(board.settings.values()):
        project, on = board.projects.get(s["project"]), s["body"].get("on")
        if not s["active"] or project is None or project["archived"]:
            continue
        if s["type"] == "RULE" and on == "DATA":
            by_data.append(s)
            continue
        if s["type"] != "REPEAT" and (s["type"] != "RULE" or on not in ("OVERDUE", "STALE")):
            continue
        if cancelled():
            failed.append("制限時間を超過したため、残りは次回に処理")
            break
        try:
            did = 0
            if s["type"] == "REPEAT":
                did = _repeat(desk, board, project, s, now)
                made += did
            elif s["ranAt"]:
                did = _overdue(desk, board, project, s, now)
                changed += did
            _ran(desk, board, [s], now, bool(did))
        except (TicketError, EsriError) as error:  # (one setting that cannot run: the others do, and it is tried again next time)
            failed.append(f"「{s['name'] or project['name']}」を実行不可: {error}")
    if by_data and not cancelled():
        try:
            moved, why = _by_data(desk, board, by_data, cancelled)
            failed += why
            _ran(desk, board, by_data, now, False)
        except EsriError as error:
            failed.append(f"データをきっかけにした自動化を実行不可: {error}")
    if desk.told is not None:
        try:
            desk.told.clear(now, cancelled)
        except EsriError as error:
            failed.append(f"古い通知を削除不可: {error}")
    return {**desk._answer(made=made, changed=changed, moved=moved), "failed": failed}


def _ran(desk: "TicketDesk", board: "Board", settings: Iterable[dict], now: int, did: bool) -> None:
    due = [s for s in settings if did or not s["ranAt"] or now - s["ranAt"] >= ALIVE]
    if due:
        desk._write("settings", updates=[(board.oids["settings"][s["id"]], {"ranAt": now}) for s in due])
        for s in due:
            s["ranAt"] = now


def _repeat(desk: "TicketDesk", board: "Board", project: dict, setting: dict, now: int) -> int:
    from .service import SETTABLE

    body, t = setting["body"], desk.tables
    first = body.get("from")
    after = setting["ranAt"] or (int(first) - 1 if isinstance(first, (int, float)) else now)
    given = {k: v for k, v in (body.get("set") or {}).items() if k in SETTABLE and k != "project"}
    children = [c for c in body.get("children") or [] if isinstance(c, dict) and str(c.get("title") or "").strip()][:50]
    count = 0
    for when in rules.occurrences(body, after, now):
        ids = [rules.repeat_id(setting["id"], when, k) for k in range(len(children) + 1)]
        have = {r["id"] for r in t.found("url", "id", ids, ("id",))}
        days = body.get("dueDays")
        due = {"due": rules.day_end(when + int(days) * DAY)} if isinstance(days, (int, float)) and not isinstance(days, bool) else {}
        for k, i in enumerate(ids):
            if i in have:
                continue
            own = {**given, **due} if k == 0 else {**{x: v for x, v in children[k - 1].items() if x in SETTABLE and x != "project"}, **due, "parent": ids[0]}
            desk._add(board, project, {**own, "title": str(own.get("title") or setting["name"] or "繰り返しのチケット")}, i, setting["owner"] or desk.user, checked=False,
                      told=k == 0)
            count += 1
            twice = t.rows("url", t.equals("url", "id", i), ("id",))
            if len(twice) > 1:
                desk._write("url", deletes=[r["oid"] for r in twice[1:]])
    return count


def _overdue(desk: "TicketDesk", board: "Board", project: dict, setting: dict, now: int) -> int:
    """期限切れ・動きなし: the tickets that became so since the 自動化 last ran."""
    body, t, before = setting["body"], desk.tables, setting["ranAt"]
    f = t.field
    if body["on"] == "OVERDUE":
        since, until, role = before, now, "due"
    else:
        days = body.get("days")
        span = int(days) * DAY if isinstance(days, (int, float)) and not isinstance(days, bool) and days > 0 else 7 * DAY
        since, until, role = before - span, now - span, "activityAt"
    where = (f"{t.equals('url', 'project', project['id'])} AND {f('url', 'stateClass')} <> {quote(DONE)} AND {f('url', role)} > {timestamp(since)} "
             f"AND {f('url', role)} <= {timestamp(until)}")
    rows = [r for r in unique(t.rows("url", where)) if not finished(r)]
    return sum(desk._run(board, r, body["on"], only=setting["id"]) is not None for r in rows)


def _by_data(desk: "TicketDesk", board: "Board", settings: list[dict], cancelled: Callable[[], bool]) -> tuple[int, list[str]]:
    """The 自動化 of what happened to the data the open tickets are linked to, each once for a thing that happened."""
    from .service import TicketError

    t, projects = desk.tables, {s["project"] for s in settings}
    open_ = f"{t.field('url', 'stateClass')} <> {quote(DONE)}"
    tickets = {r["id"]: r for where in t.is_in("url", "project", projects) for r in t.rows("url", f"{open_} AND {where}", ("id", "project", "stateClass"), 100_000)
               if not finished(r)}
    links = [r for where in t.is_in("links", "ticket", tickets) for r in t.rows("links", f"{t.equals('links', 'type', 'ITEM')} AND {where}", limit=100_000)]
    found = facts.read(desk, unique(links), {str(s["body"].get("data") or "") for s in settings}) if links else {}
    if not found:
        return 0, []
    ran = {(x.get("rule"), x.get("to")) for where in t.is_in("changes", "ticket", found) for c in t.rows("changes", f"{t.equals('changes', 'action', 'AUTO')} AND {where}", limit=100_000)
           for x in c["changes"] if isinstance(x, dict) and x.get("field") == "data"}
    count, failed = 0, []
    for i, of_ticket in found.items():
        ticket: Optional[Mapping[str, Any]] = None
        for fact in of_ticket:
            for s in settings:
                told = fact.told(s["id"])
                since = s["body"].get("since")
                if (s["project"] != tickets[i]["project"] or s["body"].get("data") != fact.what or (s["id"], told["to"]) in ran
                        or isinstance(since, (int, float)) and fact.at < since):
                    continue
                if cancelled():
                    return count, [*failed, "制限時間を超過したため、残りは次回に処理"]
                try:
                    # (Read now: someone may have changed it since the tickets were listed.)
                    ticket = ticket or desk._find(i)
                    if finished(ticket):
                        break
                    values = desk._run(board, ticket, rules.key_of(s["body"]), only=s["id"], told=[told])
                except (TicketError, EsriError) as error:  # (tried again next time, on the ticket as it is then)
                    failed.append(f"{(ticket or {}).get('no') or i} の自動化「{s['name']}」を実行不可: {error}")
                    ticket = None
                    continue
                if values is not None:
                    ran.add((s["id"], told["to"]))
                    ticket, count = {**ticket, **values}, count + 1
    return count, failed


__all__ = ["tick"]
