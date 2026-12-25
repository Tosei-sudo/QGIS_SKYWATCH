"""
チームでの共有 of 統合データ分析's dashboards (tsudo 2026-12-23, card 「全部作る」;
the design https://claude.ai/artifact/J469Dej9vEuZqoPGHdf8qW): with whom its
作成者 shares a dashboard, kept in TBL_DASHBOARD's SHARED_WITH.

* SHARED_WITH: JSON, `[{"team": "海上班", "teamId": "TEAM-000003", "role":
  "edit"}, {"user": "yamada", "role": "view"}]`. A team is one of 撮像依頼's
  チーム (TBL_REQUEST_GROUP) by its ID, or by its name where there is none
  (core/name_links.py); a 部 is its 課's people too (core/request/groups.mine).
  A team renamed in 「チーム…」 is renamed here as well (rename_team).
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

from . import name_links
from .dashboard_text import DashboardError, SideTable, layout_text, same_user, text_of
from .errors import Coded
from .sources import EsriSource

#: What a dashboard's people may do: its 作成者, 編集できる, 見るだけ ("" for everyone else).
OWNER, EDIT, VIEW = "owner", "edit", "view"
#: Whom a dashboard is shared with.
KINDS = ("team", "user")
#: Beside a team's name: its TEAM_ID.
TEAM_ID = "teamId"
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


def teams_of(client: Any, source: EsriSource) -> Optional[name_links.Rows]:
    """The teams the dashboards' table points at (None: not known, they are told by name)."""
    link = next((x for x in name_links.links_at(source.url) if x.inside), None)
    return name_links.rows_of(client, link.to) if link is not None else None


def members_of(text: Any, teams: Optional[name_links.Rows] = None) -> tuple[Member, ...]:
    """The members of a SHARED_WITH value (what cannot be read is left out), a team by the name its ID has in `teams`."""
    try:
        value = json.loads(text_of(text) or "[]")
    except ValueError:
        return ()

    def name(v: dict, kind: str) -> str:
        now = teams.names.get(text_of(v.get(TEAM_ID)).upper()) if teams is not None and kind == "team" else None
        return now[0] if now else text_of(v.get(kind))

    return _once(Member(kind, name(v, kind), EDIT if v.get("role") == EDIT else VIEW)
                 for v in (value if isinstance(value, list) else []) if isinstance(v, dict) for kind in KINDS if v.get(kind))


def members_text(members: Sequence[Member], strict: bool = False, teams: Optional[name_links.Rows] = None) -> Optional[str]:
    """What SHARED_WITH keeps (None: shared with nobody), a team's ID in `teams` too; `strict` as dashboard_text.layout_text's."""
    def value(m: Member) -> dict[str, str]:
        team_id = teams.id_of((m.name,)) if teams is not None and m.kind == "team" else None
        return {m.kind: m.name, **({TEAM_ID: team_id} if team_id else {}), "role": m.role}

    return layout_text([value(m) for m in members], strict) if members else None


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
    teams = teams_of(client, source)
    for oid, row in table.rows(f"{source.fields['members']} IS NOT NULL", ["members"]):
        members = _once(Member("team", new.strip(), m.role) if m.same("team", old) else m for m in members_of(row.get("members"), teams))
        # (Told by its ID, the team has its new name here already: the name written beside it is still the old one.)
        if any(m.same("team", new) for m in members) and members != members_of(row.get("members")):
            updates.append(table.attributes({"members": members_text(members, teams=teams)}, oid))
    if updates:
        table.edit(updates=updates)
    return len(updates)


__all__ = ["EDIT", "Member", "NAME_MAX", "OWNER", "VIEW", "Viewer", "asked_members", "handed_over", "members_of", "members_text", "rename_team", "teams_of"]
