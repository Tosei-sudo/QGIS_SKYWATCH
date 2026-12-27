"""
What チケット管理 does by the clock: 繰り返し (tickets made on their day) and the 自動化 of 期限切れ・動きなし. ArcGIS has no
place to run it, so a MIKAGE that is open does (`tick`: the page when opened and every 10 minutes, QGIS every 30), of
the projects its person works in, for the time since the setting last ran (`ranAt`). Two PCs at once make one ticket:
its id comes from the 繰り返し and the day, and a second row of an id is deleted again.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..esri import EsriError, quote
from ..sql import timestamp
from . import rules
from .rules import DAY, MINUTE
from .store import finished, unique
from .templates import DONE

if TYPE_CHECKING:
    from .service import TicketDesk

#: A setting that ran this lately is left alone (another PC did it).
APART = 9 * MINUTE


def tick(desk: "TicketDesk") -> dict[str, Any]:
    from .service import TicketError

    board, now = desk.board(), desk.now()
    made = changed = 0
    for s in list(board.settings.values()):
        project = board.projects.get(s["project"])
        if not s["active"] or project is None or project["archived"] or not board.access[project["id"]].work:
            continue
        timed = s["type"] == "REPEAT" or s["type"] == "RULE" and s["body"].get("on") in ("OVERDUE", "STALE")
        if not timed or s["ranAt"] and now - s["ranAt"] < APART:
            continue
        try:
            if s["type"] == "REPEAT":
                made += _repeat(desk, board, project, s, now)
            elif s["ranAt"]:
                changed += _overdue(desk, board, project, s, now)
            desk._write("settings", updates=[(board.oids["settings"][s["id"]], {"ranAt": now})])
            s["ranAt"] = now
        except (TicketError, EsriError) as error:  # (one setting that cannot run: the others do, and it is tried again next time)
            desk.notes.append(f"「{s['name'] or project['name']}」を実行不可: {error}")
    return desk._answer(made=made, changed=changed)


def _repeat(desk: "TicketDesk", board: Any, project: dict, setting: dict, now: int) -> int:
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
            desk._add(board, project, {**own, "title": str(own.get("title") or setting["name"] or "繰り返しのチケット")}, i, setting["owner"] or desk.user, checked=False)
            count += 1
            twice = t.rows("url", t.equals("url", "id", i), ("id",))
            if len(twice) > 1:
                desk._write("url", deletes=[r["oid"] for r in twice[1:]])
    return count


def _overdue(desk: "TicketDesk", board: Any, project: dict, setting: dict, now: int) -> int:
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
    return sum(desk._run(board, r, body["on"], only=setting["id"]) for r in rows)


__all__ = ["tick"]
