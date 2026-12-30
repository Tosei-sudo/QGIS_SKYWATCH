"""
A ticket MIKAGE makes by itself of a thing that happened (停止 found by 稼働の確認, core/uptime/ticketing.py; tsudo 2026-12-30),
and what it says in it later. What is asked of a person (the project's 必須) is not asked of it, as of those 繰り返し makes.
The ids come from the thing's own (`key`): asked for again, after an answer was lost or from another PC, it is the same one.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Mapping

from . import rules
from .templates import KIND

if TYPE_CHECKING:
    from .service import TicketDesk


def put_ticket(desk: "TicketDesk", project: str, key: str, given: Mapping[str, Any], kind: str, told: bool) -> dict[str, Any]:
    """The ticket of `key`, made when there is none (`kind`: the name of its 種類, else the project's first; `told`: with 通知)."""
    from .service import TicketError, _writing

    with _writing:
        board, t = desk.board(), desk.tables
        into = board.projects.get(project)
        if into is None:
            raise TicketError(f"送り先のプロジェクトなし（設定ファイルの tickets.feedbackProject: {project}）")
        if into["archived"]:
            raise TicketError(f"送り先のプロジェクト「{into['name']}」は終了ずみ")
        i = rules.own_id("TK-", key)
        old = next(iter(t.rows("url", t.equals("url", "id", i))), None)
        if old is not None and desk._made(old):
            return desk._numbered(i)
        kinds = {o["name"]: o["id"] for o in board.of(project, KIND)}
        return desk._add(board, into, {**given, **({"kind": kinds[kind]} if kind in kinds else {})}, i, desk.user, checked=False, told=told, over=old)


def say_in_ticket(desk: "TicketDesk", project: str, key: str, about: str, text: str) -> bool:
    """A comment in the ticket of `key` (`about`: what of it, once each); False when somebody deleted the ticket. No 自動化 runs by it."""
    from .service import _writing

    with _writing:
        t, i = desk.tables, rules.own_id("TK-", key)
        ticket = next(iter(t.rows("url", t.equals("url", "id", i), ("oid", "id", "project"))), None)
        if ticket is None:
            return False
        c, now = rules.own_id("TC-", f"{key}|{about}"), desk.now()
        if not t.rows("comments", t.equals("comments", "id", c), ("id",)):
            desk._write("comments", adds=[{"id": c, "ticket": i, "project": ticket["project"] or project, "body": text, "author": desk.user, "at": now,
                                           "mentions": [], "files": []}])
            desk._write("url", updates=[(ticket["oid"], {"activityAt": now})])
        return True


__all__ = ["put_ticket", "say_in_ticket"]
