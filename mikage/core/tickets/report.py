"""
チケット管理's figures and texts made from the tables: レポート (件数の推移, 完了までの時間, 目標の時間を守った割合…),
バーンダウン, 修正の依頼文 and リリースノート. A day is Japan's. What a ticket's state was on a day is read from the
変更の記録 (each change of state has its own row).
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from typing import TYPE_CHECKING, Any, Mapping, Optional, Sequence

from .. import classification
from ..esri import quote
from ..sql import timestamp
from . import rules
from .rules import DAY, HOUR, JST
from .store import ROW_ROLES, finished, unique
from .templates import DOING, DONE, KIND, TODO

if TYPE_CHECKING:
    from .service import TicketDesk

#: The days a report covers without `from`, and at most.
SPAN, MOST_DAYS = 30, 400


def _midnight(ms: float) -> int:
    return int(datetime.fromtimestamp(ms / 1000, JST).replace(hour=0, minute=0, second=0, microsecond=0).timestamp() * 1000)


def _histories(desk: "TicketDesk", board: Any, where: str) -> dict[str, list[tuple[int, str]]]:
    """Each ticket's (time, state class) from its first, as the 変更の記録 of `where` has them."""
    classes = {i: o.get("stateClass") for i, o in board.options.items()}
    out: dict[str, list[tuple[int, str]]] = defaultdict(list)
    condition = f"({where}) AND {desk.tables.field('changes', 'toState')} IS NOT NULL"
    for c in desk.tables.rows("changes", condition, ("ticket", "at", "toState"), 200_000):
        if classes.get(c["toState"]) and c["at"]:
            out[c["ticket"]].append((c["at"], classes[c["toState"]]))
    return {i: sorted(h) for i, h in out.items()}


def _class_at(ticket: Mapping[str, Any], history: Sequence[tuple[int, str]], when: int) -> str:
    """A ticket's class at a time ("": not reported yet)."""
    if (ticket["reportedAt"] or 0) > when:
        return ""
    if finished(ticket) and ticket.get("closedAt") and ticket["closedAt"] <= when:
        return DONE
    said = [k for at, k in history if at <= when]
    if said:
        return said[-1]
    return TODO if not history or history[0][0] > when else ticket["stateClass"]


def _middle(values: Sequence[float], share: float) -> Optional[float]:
    values = sorted(values)
    if not values:
        return None
    at = (len(values) - 1) * share
    low = int(at)
    high = min(low + 1, len(values) - 1)
    return round(values[low] + (values[high] - values[low]) * (at - low), 1)


def report(desk: "TicketDesk", project: str = "", since: Optional[int] = None, until: Optional[int] = None) -> dict[str, Any]:
    """The figures of a project (or of all the person sees) from `since` to `until`."""
    t, now, board = desk.tables, desk.now(), desk.board()
    until = min(until or now, now)
    since = max(since if since is not None else until - SPAN * DAY, until - MOST_DAYS * DAY)
    f = t.field
    inside = t.equals("url", "project", project) if project else "1=1"
    rows = unique(t.rows("url", f"({inside}) AND {f('url', 'reportedAt')} <= {timestamp(until)} AND ({f('url', 'stateClass')} <> {quote(DONE)} "
                                f"OR {f('url', 'closedAt')} >= {timestamp(since)})", ("oid", *ROW_ROLES), 100_000))
    rows = [r for r in rows if desk._seen(board, r)]
    within = t.equals("changes", "project", project) if project else "1=1"
    histories = _histories(desk, board, within)

    def in_span(ms: Optional[int]) -> bool:
        return ms is not None and since <= ms <= until

    closed = [r for r in rows if finished(r) and in_span(r.get("closedAt"))]
    days = []
    day = _midnight(since)
    while day <= until:
        end = min(day + DAY - 1, until)
        count = Counter(_class_at(r, histories.get(r["id"], ()), end) for r in rows)
        days.append({"at": day, "created": sum(max(day, since) <= (r["reportedAt"] or 0) <= end for r in rows),
                     "closed": sum(max(day, since) <= r["closedAt"] <= end for r in closed), "todo": count[TODO], "doing": count[DOING], "done": count[DONE]})
        day += DAY
    reopened = 0
    for r in rows:
        h = histories.get(r["id"], [])
        reopened += sum(a[1] == DONE and b[1] != DONE and in_span(b[0]) for a, b in zip(h, h[1:]))

    def kept(due: str, done: str) -> dict[str, int]:
        with_goal = [r for r in rows if r.get(due) and (in_span(r["reportedAt"]) or in_span(r.get(done)))]
        met = sum(bool(r.get(done)) and r[done] <= r[due] for r in with_goal)
        return {"met": met, "missed": sum((r.get(done) or now) > r[due] for r in with_goal)}

    leads = [(r["closedAt"] - r["reportedAt"]) / HOUR for r in closed if r["reportedAt"]]
    people = desk.people()
    words = desk._words(board)

    def by(axis: str) -> list[dict[str, Any]]:
        open_, done_ = Counter(), Counter()
        for r in rows:
            for key in (r["labels"] if axis == "label" else [r.get(axis) or ""]):
                if not finished(r):
                    open_[key] += 1
                elif r in closed_ids:
                    done_[key] += 1
        out = [{"key": k, "name": (k if axis == "label" else words.said(axis, k)) or "なし", "open": open_[k], "closed": done_[k]} for k in {*open_, *done_}]
        order = {o: n for n, o in enumerate(board.options)} if axis in ("kind", "part", "state") else {p: n for n, p in enumerate(rules.PRIORITIES)} if axis == "priority" else {}
        return sorted(out, key=lambda x: (order.get(x["key"], len(order)), -x["open"] - x["closed"], x["name"]))

    closed_ids = _Same(closed)
    works = t.rows("works", f"({t.equals('works', 'project', project) if project else '1=1'}) AND {f('works', 'at')} >= {timestamp(since)} AND {f('works', 'at')} <= {timestamp(until)}",
                   ("id", "user", "hours", "project"), 100_000)
    hours: Counter = Counter()
    for w in unique(works):
        if project or w["project"] in board.projects:
            hours[people.user(w["user"]) or w["user"]] += w["hours"] or 0
    errors: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for r in rows:
        if r.get("errorCode") and (in_span(r["reportedAt"]) or not finished(r)):
            errors[r["errorCode"]][0] += 1
            errors[r["errorCode"]][1] += max(1, r.get("sameCount") or 1)
    return {
        "days": days, "open": sum(not finished(r) for r in rows), "created": sum(in_span(r["reportedAt"]) for r in rows), "closed": len(closed),
        "overdue": sum(not finished(r) and bool(r["due"]) and r["due"] < now for r in rows), "reopened": reopened,
        "leadHours": {"median": _middle(leads, 0.5), "p90": _middle(leads, 0.9)},
        "sla": {"response": kept("responseDue", "respondedAt"), "resolve": kept("resolveDue", "closedAt")},
        "by": {axis: by(axis) for axis in ("kind", "part", "priority", "assignee", "state", "label", "project")},
        "hours": [{"user": u, "hours": round(h, 2)} for u, h in hours.most_common()],
        "velocity": _velocity(desk, board, project),
        "errors": [{"code": c, "tickets": n, "same": same} for c, (n, same) in sorted(errors.items(), key=lambda x: (-x[1][1], x[0]))],
    }


class _Same:
    """Whether a row is one of some (by its id)."""

    def __init__(self, rows: Sequence[Mapping[str, Any]]):
        self.ids = {r["id"] for r in rows}

    def __contains__(self, r: Mapping[str, Any]) -> bool:
        return r["id"] in self.ids


def _velocity(desk: "TicketDesk", board: Any, project: str) -> list[dict[str, Any]]:
    """What each of a project's last sprints finished (件数, 見積もりの時間)."""
    plans = [p for p in board.plans.values() if p["project"] == project and p["type"] == "SPRINT" and p["status"] != "PLANNED"] if project else []
    plans = sorted(plans, key=lambda p: (p["start"] or 0, p["order"]))[-10:]
    rows = unique(desk.tables.found("url", "sprint", [p["id"] for p in plans], ("id", "sprint", "stateClass", "estimate"), 20_000))
    return [{"plan": p["id"], "name": p["name"], "done": sum(r["sprint"] == p["id"] and finished(r) for r in rows),
             "hours": round(sum(r["estimate"] or 0 for r in rows if r["sprint"] == p["id"] and finished(r)), 2)} for p in plans]


def _plan(desk: "TicketDesk", board: Any, i: str) -> dict[str, Any]:
    from .service import TicketError

    plan = board.plans.get(i)
    if plan is None:
        raise TicketError("スプリント・リリースなし（削除済み）")
    return plan


def burndown(desk: "TicketDesk", plan: str) -> dict[str, Any]:
    """What was left of a plan at the end of each day (None: to come), beside the straight line to its end."""
    board, now, t = desk.board(), desk.now(), desk.tables
    p = _plan(desk, board, plan)
    rows = unique(t.rows("url", t.equals("url", p["type"].lower(), plan), ("oid", *ROW_ROLES), 20_000))
    histories: dict[str, list] = {}
    for where in t.is_in("changes", "ticket", [r["id"] for r in rows]):
        histories |= _histories(desk, board, where)
    start = _midnight(p["start"] or min((r["reportedAt"] or now for r in rows), default=now))
    end = _midnight(max(p["end"] or now, start))
    count = min(MOST_DAYS, (end - start) // DAY + 1)
    days = []
    for k in range(count):
        at = start + k * DAY
        left = None if at > now else [r for r in rows if _class_at({**r, "reportedAt": 0}, histories.get(r["id"], ()), min(at + DAY - 1, now)) != DONE]
        days.append({"at": at, "open": None if left is None else len(left), "ideal": round(len(rows) * (1 - (k + 1) / count), 2),
                     "hours": None if left is None else round(sum(max(0, (r["estimate"] or 0) - (r["spent"] or 0)) for r in left), 2)})
    return {"days": days, "total": len(rows), "done": sum(finished(r) for r in rows)}


def _file(name: str) -> str:
    return "".join("_" if c in '\\/:*?"<>|\r\n' else c for c in name)[:80]


def brief(desk: "TicketDesk", whole: Mapping[str, Any]) -> dict[str, str]:
    """修正の依頼文 (Markdown): what is known of a ticket, to hand to whoever puts it right."""
    r, board, people = whole["ticket"], desk.board(), desk.people()
    words, context = desk._words(board), whole["ticket"].get("context") or {}
    lines = [f"# {r['no']} {r['title']}", ""]
    for label, value in (("プロジェクト", words.said("project", r["project"])), ("種類", words.said("kind", r["kind"])), ("優先度", words.said("priority", r["priority"])),
                         ("影響", words.said("impact", r["impact"])), ("部品", words.said("part", r["part"])), ("期限", words.said("due", r["due"])),
                         ("発生バージョン", r["foundVersion"] or context.get("version") or ""), ("QGIS", context.get("qgis") or ""), ("OS", context.get("os") or ""),
                         ("エラー", r["errorCode"]), ("機密区分", classification.own("TBL_TICKET", r["level"])), ("同じ連絡の件数", str(r["sameCount"]) if (r["sameCount"] or 0) > 1 else ""),
                         ("報告", f"{people.name(r['reporter'])}（{rules.date_text(r['reportedAt'])}）")):
        if value:
            lines.append(f"- {label}: {value}")
    for i, value in (r.get("custom") or {}).items():
        f = desk._field(board, r["project"], i)
        if f:
            lines.append(f"- {f['name']}: {rules.said_custom(f, value, people)}")
    lines += ["", "## 内容", "", r.get("body") or "（なし）", ""]
    if context.get("error") or context.get("detail"):
        lines += ["## エラー", "", "```", *(str(x) for x in (context.get("error"), context.get("detail")) if x), "```", ""]
    if context.get("log"):
        lines += ["## 直前の操作（監査ログ）", "", "```", *(str(x) for x in context["log"] if x), "```", ""]
    if whole["comments"]:
        lines += ["## コメント", ""]
        for c in whole["comments"]:
            when = datetime.fromtimestamp((c["at"] or 0) / 1000, JST).strftime("%Y-%m-%d %H:%M")
            lines += [f"### {people.name(c['author'])}（{when}）", "", c["body"] or "（添付）", ""]
    near = [x for x in whole["links"] if x["ticket"] is not None]
    if near or whole["children"]:
        lines += ["## つながり", ""]
        from .service import LINK_NAMES

        lines += [f"- {'このあとに進める' if x['type'] == 'BLOCKS' and x['direction'] == 'out' else LINK_NAMES.get(x['type'], '')}: {x['ticket']['no']} {x['ticket']['title']}" for x in near]
        lines += [f"- 子: {c['no']} {c['title']}" for c in whole["children"]] + [""]
    if whole["files"]:
        lines += ["## 添付", "", *(f"- {x['name']}" for x in whole["files"]), ""]
    others = [x["ticket"]["level"] for x in near] + [c["level"] for c in whole["children"]]
    return {"name": _file(f"{r['no']}_{r['title']}.md"), "text": "\n".join(lines).rstrip() + "\n", "level": classification.highest_value([r["level"], *others])}


def release_notes(desk: "TicketDesk", plan: str) -> dict[str, str]:
    """リリースノート (Markdown): a release's finished tickets by kind; what was kept in the plan (`notes`) at its top."""
    board, t = desk.board(), desk.tables
    p = _plan(desk, board, plan)
    rows = [r for r in unique(t.rows("url", t.equals("url", p["type"].lower(), plan), ("oid", *ROW_ROLES), 20_000)) if finished(r) and desk._seen(board, r)]
    lines = [f"# {p['name']}", ""]
    if p["end"]:
        lines += [rules.date_text(p["end"]), ""]
    if p["goal"]:
        lines += [p["goal"], ""]
    if p["notes"]:
        lines += [p["notes"], ""]
    kinds = [(o["id"], o["name"]) for o in board.of(p["project"], KIND, active=False)] + [("", "そのほか")]
    for i, name in kinds:
        own = [r for r in rows if (r["kind"] or "") == i]
        if own:
            lines += [f"## {name}", "", *(f"- {r['title']}（{r['no']}）" for r in sorted(own, key=lambda r: r["no"])), ""]
    if not rows:
        lines += ["完了したチケットなし", ""]
    return {"name": _file(f"{p['name']}.md"), "text": "\n".join(lines).rstrip() + "\n", "level": classification.highest_value(r["level"] for r in rows)}


__all__ = ["brief", "burndown", "release_notes", "report"]
