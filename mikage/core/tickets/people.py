"""
Who チケット管理 knows: the people (TBL_USERS' 記録者名, the teams' members, the 管理者 named) and the teams of 撮像依頼
(TBL_REQUEST_GROUP) by their TEAM_ID, with which of them the person using MIKAGE is in. A person of a 課 is one of its
部 too (core/request/groups.mine), so a project whose 「作れる人」 is the 部 takes the 課's people.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from ..esri import EsriClient, EsriError
from ..request.api import groups_of, mine as teams_of, with_members

LIMIT = 20000


@dataclass(frozen=True)
class Team:
    id: str
    name: str
    #: The TEAM_ID of the team above ("": none).
    parent: str = ""
    #: The person is in it (in a team below it too).
    mine: bool = False


@dataclass(frozen=True)
class People:
    """The people (user name → the name shown) and the teams."""
    names: dict = field(default_factory=dict)
    teams: tuple = ()
    #: Why the teams or the people could not be read ("": they were).
    problem: str = ""

    @property
    def my_teams(self) -> frozenset:
        return frozenset(t.id for t in self.teams if t.mine)

    def name(self, user: str) -> str:
        """The name shown of a user name (as written when not known)."""
        user = (user or "").strip()
        return self.names.get(user) or next((n for u, n in self.names.items() if u.upper() == user.upper()), user)

    def user(self, text: str) -> str:
        """The user name written as `text` (a user name or a shown name, any case), "" when nobody's."""
        text = (text or "").strip().upper()
        return next((u for u in self.names if u.upper() == text), "") or next((u for u, n in self.names.items() if n.upper() == text), "") if text else ""

    def with_users(self, users: Iterable[str]) -> "People":
        """With the people named elsewhere (a project's 管理者, a ticket's 担当) added."""
        known = {u.upper() for u in self.names}
        more = {u: u for u in dict.fromkeys(u.strip() for u in users if u and u.strip()) if u.upper() not in known}
        return People({**self.names, **more}, self.teams, self.problem) if more else self


def _groups(client: EsriClient, config: Any) -> tuple[list, dict[str, str]]:
    """The teams in their order (request/groups.RequestGroup), and their TEAM_IDs by their name (casefold)."""
    store = next((s for s in getattr(config, "request_stores", None) or [] if s.groups), None)
    if store is None:
        return [], {}
    f = store.group_fields
    info = client.layer(store.groups)
    if f.get("id") not in info.field_types:
        raise EsriError(f"チームの表に識別符号の列なし（管理者に連絡: {f.get('id')}）", code="E704")
    rows = [r.get("attributes") or {} for r in client.query_all(store.groups, out_fields="*", geometry=False, limit=LIMIT)]
    groups = groups_of(rows, f, info.object_id_field)
    ids: dict[str, str] = {}
    for a in rows:
        name, team = str(a.get(f["name"]) or "").strip().casefold(), str(a.get(f["id"]) or "").strip()
        if name and team:
            ids.setdefault(name, team)
    return groups, ids


def _teams(client: EsriClient, config: Any, user: str) -> tuple[list[Team], list[str]]:
    """The active teams in their order, and their members' user names."""
    groups, ids = _groups(client, config)
    mine = {n.casefold() for n in teams_of(groups, user)}
    out = [Team(ids[g.name.casefold()], g.name, ids.get(g.parent.casefold(), ""), g.name.casefold() in mine)
           for g in groups if g.active and g.name.casefold() in ids]
    return out, [u for g in groups if g.active for u in g.users]


def load_members(client: EsriClient, config: Any) -> tuple[dict[str, frozenset], list[str]]:
    """
    Everyone in the active teams: user name → the TEAM_IDs they are in, those above too (as `Team.mine` is told of the person
    using MIKAGE); and the teams whose portal group the account cannot read.
    """
    groups, ids = _groups(client, config)
    if not groups:
        return {}, []
    groups, unread = with_members(client, next(s.groups for s in config.request_stores if s.groups), groups)
    known: dict[str, str] = {}
    for g in groups:
        for u in g.users if g.active else ():
            known.setdefault(u.upper(), u)
    active = {g.name.casefold() for g in groups if g.active}
    return {u: frozenset(ids[n] for n in (t.casefold() for t in teams_of(groups, u)) if n in ids and n in active) for u in known.values()}, unread


def _users(client: EsriClient, config: Any) -> dict[str, str]:
    """User name → 記録者名 (or the user name) of TBL_USERS ({} without the table)."""
    source = getattr(config, "users", None)
    if source is None:
        return {}
    f = source.fields
    has = client.layer(source.url).field_types
    names = [f[r] for r in ("user", "recorder") if f.get(r) in has]
    out: dict[str, str] = {}
    for r in client.query_all(source.url, source.where or "1=1", out_fields=",".join(names), geometry=False, limit=LIMIT, cut=True):
        a = r.get("attributes") or {}
        user = str(a.get(f["user"]) or "").strip()
        if user and user not in out:
            out[user] = str(a.get(f.get("recorder") or "") or "").strip() or user
    return out


def load_people(client: EsriClient, config: Any, user: str) -> People:
    """The people and the teams; what cannot be read is left out and told (`problem`): a ticket is still written."""
    names: dict[str, str] = {}
    teams: list[Team] = []
    problem: Optional[str] = None
    try:
        names = _users(client, config)
    except EsriError as error:
        problem = f"利用者の表の取得に失敗: {error}"
    members: list[str] = []
    try:
        teams, members = _teams(client, config, user)
    except EsriError as error:
        problem = f"チームの表の取得に失敗: {error}"
    return People(names, tuple(teams), problem or "").with_users([*members, user])


__all__ = ["People", "Team", "load_members", "load_people"]
