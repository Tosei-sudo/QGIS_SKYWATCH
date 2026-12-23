"""
チームでの共有 of 統合データ分析's dashboards (tsudo 2026-12-23, card 「全部作る」;
the design https://claude.ai/artifact/J469Dej9vEuZqoPGHdf8qW): with whom its
作成者 shares a dashboard, kept in TBL_DASHBOARD's SHARED_WITH.

* SHARED_WITH: JSON, `[{"team": "海上班", "role": "edit"}, {"user": "yamada",
  "role": "view"}]`. A team is one of 撮像依頼's チーム (TBL_REQUEST_GROUP) by its
  name; a 部 is its 課's people too (core/request/groups.mine). A team renamed
  in 「チーム…」 is renamed here as well (rename_team).
* 編集できる (`edit`): saves it and goes back to an older version. 見るだけ (`view`):
  finds it under 「共有された」. The 作成者 does both, and alone changes with
  whom it is shared, hands it over and deletes it.
* It is no lock: whoever has the link still opens a dashboard, and its records
  are read with the opener's own sign-in. MIKAGE keeps the rule (the page
  writes only through it), not the table's rights on the server.

Plain Python: core/dashboards.py answers the page with it.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Optional, Sequence

from .dashboard_text import DashboardError, SideTable, layout_text, same_user, text_of
from .errors import Coded
from .sources import EsriSource

#: What a dashboard's people may do: its 作成者, 編集できる, 見るだけ ("" for everyone else).
OWNER, EDIT, VIEW = "owner", "edit", "view"
#: Whom a dashboard is shared with.
KINDS = ("team", "user")
#: The longest name of a team or a person.
NAME_MAX = 255


@dataclass(frozen=True)
class Member:
    """A team or a person a dashboard is shared with."""
    kind: str
    name: str
    role: str = VIEW

    def same(self, kind: str, name: str) -> bool:
        return self.kind == kind and same_user(self.name, name)

    def value(self) -> dict[str, str]:
        """As the page reads it."""
        return {"kind": self.kind, "name": self.name, "role": self.role}


def _once(members: Iterable[Member]) -> tuple[Member, ...]:
    """Each team and person once (the first)."""
    out: list[Member] = []
    for m in members:
        if m.name and not any(m.same(x.kind, x.name) for x in out):
            out.append(m)
    return tuple(out)


def members_of(text: Any) -> tuple[Member, ...]:
    """The members of a SHARED_WITH value (what cannot be read is left out)."""
    try:
        value = json.loads(text_of(text) or "[]")
    except ValueError:
        return ()
    return _once(Member(kind, text_of(v.get(kind)), EDIT if v.get("role") == EDIT else VIEW)
                 for v in (value if isinstance(value, list) else []) if isinstance(v, dict) for kind in KINDS if v.get(kind))


def members_text(members: Sequence[Member], strict: bool = False) -> Optional[str]:
    """What SHARED_WITH keeps (None: shared with nobody); `strict` as dashboard_text.layout_text's."""
    return layout_text([{m.kind: m.name, "role": m.role} for m in members], strict) if members else None


def asked_members(value: Any, owner: str) -> tuple[Member, ...]:
    """The members the page sends ({kind, name, role}), without the 作成者; DashboardError when they are not such."""
    if not isinstance(value, list) or not all(isinstance(v, dict) and v.get("kind") in KINDS and v.get("role") in (EDIT, VIEW)
                                              and 0 < len(text_of(v.get("name"))) <= NAME_MAX for v in value):
        raise DashboardError("共有の相手の指定に誤り")
    return _once(m for m in (Member(v["kind"], text_of(v["name"]), v["role"]) for v in value) if not m.same("user", owner))


def handed_over(members: Sequence[Member], before: str, after: str) -> tuple[Member, ...]:
    """The members once `after` is the 作成者 in place of `before`, who stays as 編集できる."""
    return _once([*([Member("user", before, EDIT)] if before.strip() else []),
                  *(m for m in members if not m.same("user", after) and not m.same("user", before))])


class Viewer:
    """The person looking: what they may do with a dashboard. Their teams are asked for only when that depends on them."""

    def __init__(self, user: str, teams: Optional[Callable[[], Sequence[str]]] = None):
        self.user = user.strip()
        self._ask = teams
        self._teams: Optional[tuple[str, ...]] = None
        #: Why the teams could not be read ("" when they were, or were not needed).
        self.why = ""

    @property
    def teams(self) -> tuple[str, ...]:
        if self._teams is None:
            try:
                self._teams = tuple(self._ask()) if self._ask is not None else ()
            except Coded as error:
                self._teams, self.why = (), str(error)
        return self._teams

    def role(self, owner: str, members: Sequence[Member]) -> str:
        """OWNER, EDIT, VIEW, or "" (not shared with them); the most of what their name and their teams give."""
        if same_user(owner, self.user):
            return OWNER
        roles = {m.role for m in members if m.kind == "user" and same_user(m.name, self.user)}
        if EDIT not in roles and any(m.kind == "team" for m in members):
            roles |= {m.role for m in members if m.kind == "team" and any(same_user(m.name, t) for t in self.teams)}
        return EDIT if EDIT in roles else VIEW if VIEW in roles else ""


def rename_team(client: Any, source: Optional[EsriSource], old: str, new: str) -> int:
    """The team `old` as `new` wherever a dashboard is shared with it (「チーム…」 renamed it): how many dashboards."""
    if source is None or same_user(old, new) or not new.strip():
        return 0
    table = SideTable(client, source, (), "ダッシュボード", refresh=True)
    if not table.has("members"):
        return 0
    updates = []
    for oid, row in table.rows(f"{source.fields['members']} IS NOT NULL", ["members"]):
        members = members_of(row.get("members"))
        if any(m.same("team", old) for m in members):
            renamed = _once(Member("team", new.strip(), m.role) if m.same("team", old) else m for m in members)
            updates.append(table.attributes({"members": members_text(renamed)}, oid))
    if updates:
        table.edit(updates=updates)
    return len(updates)


__all__ = ["EDIT", "Member", "NAME_MAX", "OWNER", "VIEW", "Viewer", "asked_members", "handed_over", "members_of", "members_text", "rename_team"]
