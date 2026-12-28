"""
チケット管理's addresses (`mikage/input/tickets/…`: docs/features/tickets.md 「窓口」), for 統合データ分析's tab 「チケット」:
each hands its body or its query to core/tickets' TicketDesk as the person using MIKAGE, and says what was written.
"""
from __future__ import annotations

from typing import Any, Callable

from ..esri import EsriError
from ..tickets.api import TicketDesk, TicketError
from .common import Ask, InputError

LABEL = "チケット"


def desk_of(ask: Ask) -> TicketDesk:
    files = getattr(ask.env, "files_of_rows", None)
    try:
        return TicketDesk(ask.client(), ask.config(), ask.user(), ask.env.allows("tickets.all"), files() if files is not None else None,
                          ask.kept.setdefault("tickets", {}), lambda: ask.now)
    except TicketError as error:
        raise InputError(str(error)) from None


def _asked(name: str, body: bool) -> Callable[[Ask, Any], Any]:
    def route(ask: Ask, given: Any) -> Any:
        desk = desk_of(ask)
        # (A query's values come as lists.)
        value = (given if isinstance(given, dict) else {}) if body else {k: v[0] if isinstance(v, (list, tuple)) and v else v for k, v in ask.query.items()}
        try:
            answer = getattr(desk, name)(value)
        except (TicketError, EsriError) as error:
            if desk.written:
                ask.env.changed("tickets", [])
            raise InputError(str(error)) from None
        if desk.written:
            ask.env.changed("tickets", [])
        return answer

    return route


READS = ("home", "list", "ticket", "file", "notices", "similar", "search", "report", "burndown", "brief", "release_notes")
WRITES = ("save", "bulk", "comment", "comment_edit", "comment_delete", "attach", "detach", "link", "unlink", "watch", "read", "same", "work", "work_delete",
          "approval", "project_save", "plan_save", "plan_delete", "plan_finish", "setting_save", "setting_delete", "notices_read")
#: Asked with a body, writing nothing.
ASKS = ("draft",)
ROUTES = {**{("GET", f"/{n}"): _asked(n, False) for n in READS}, **{("POST", f"/{n}"): _asked(n, True) for n in (*WRITES, *ASKS)}}

__all__ = ["ASKS", "LABEL", "READS", "ROUTES", "WRITES", "desk_of"]
