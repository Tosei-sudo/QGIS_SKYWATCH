"""
ポータルのグループ (tsudo 2026-12-05: 「依頼グループなんだけど、メンバーさ、
ポータル側のチーム？グループ？と連接できないかな」): the groups of the ArcGIS
Enterprise portal, for the 依頼グループ linked to one (PORTAL_GROUP,
core/request/groups.py): its people are then the portal group's, kept on the
portal (and, when the portal links the group to an AD group, by AD).

- Which groups the signed-in person is in is read from the portal's
  `community/self` (its `groups`; `community/users/<name>` when an older
  portal leaves them out). A portal tells each person their own groups
  only, so the plugin knows the signed-in person's membership, never
  anyone else's: a linked 依頼グループ "has" the person using the plugin
  when they are in its portal group.
- The groups are kept here (module state, read on any thread) per portal,
  read again when older than `MAX_AGE_S`, and by qgis_io in the plugin's
  settings (`listen`), so that they are known at once after a restart and
  while the portal cannot be reached (a failed read keeps the last ones).
- The portal is the one of the `signIn` entry (core/sign_in.py, `iwa` or
  `saml`) that the groups table's server belongs to: without one there is
  nothing to link to.
- The roles' groups (担当, core/roles.py `roleGroups`) are joined and left by
  the person themselves (`join`, `leave`), as the portal's own page does.
- The groups to choose from (「依頼グループ…」) are those of the person's
  organization the portal lets them see (`community/groups?q=orgid:…`), and
  a group's members are read from `community/groups/<id>/userList` (or the
  older `…/users`): only its members and the portal's administrators may.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Optional, Sequence
from urllib.parse import quote

from . import audit, sign_in
from .esri import EsriClient, EsriError

#: How long the person's groups are used before the portal is asked again (seconds).
MAX_AGE_S = 600
#: The most groups listed to choose from, and the most members read of one group.
SEARCH_LIMIT = 2000
USERS_LIMIT = 5000
_PAGE = 100


@dataclass(frozen=True)
class PortalGroup:
    """A group of the portal (as `community/self` or a search gives it)."""
    id: str
    title: str = ""
    #: The signed-in person's place in it: owner, admin (a manager) or member; "" when not known (a search's).
    member_type: str = ""

    @property
    def shown(self) -> str:
        return self.title or self.id


@dataclass(frozen=True)
class PortalMember:
    """A member of a portal group."""
    username: str
    full_name: str = ""
    member_type: str = ""

    @property
    def shown(self) -> str:
        return f"{self.username}（{self.full_name}）" if self.full_name else self.username


def _text(v: Any) -> str:
    return v.strip() if isinstance(v, str) else ""


def windows_name(username: str) -> str:
    """The Windows user name of a portal's (yamada@CORP, CORP\\yamada → yamada), as MIKAGE's own tables name people."""
    return username.strip().rpartition("\\")[2].partition("@")[0]


def group_of(value: Any) -> Optional[PortalGroup]:
    """A group of a portal answer (`{"id", "title", "userMembership": {"memberType"}}`); None without an id."""
    if not isinstance(value, dict) or not _text(value.get("id")):
        return None
    membership = value.get("userMembership") if isinstance(value.get("userMembership"), dict) else {}
    return PortalGroup(_text(value.get("id")), _text(value.get("title")), _text(membership.get("memberType")))


def _groups(values: Any) -> list[PortalGroup]:
    out: dict[str, PortalGroup] = {}
    for v in values if isinstance(values, list) else []:
        g = group_of(v)
        if g is not None:
            out.setdefault(g.id, g)
    return sorted(out.values(), key=lambda g: g.title.casefold() or g.id)


def portal_of(url: Optional[str]) -> Optional[str]:
    """The portal (`https://host/portal`) the `signIn` entry of a URL names (`iwa` or `saml`), or None."""
    rule = sign_in.rule_for(url) if url else None
    if rule is None or rule.method not in ("iwa", "saml") or not rule.portal:
        return None
    return rule.portal.rstrip("/")


def _rest(portal: str) -> str:
    return f"{portal.rstrip('/')}/sharing/rest"


def own_groups(client: EsriClient, portal: str) -> tuple[str, list[PortalGroup], str]:
    """The signed-in person's portal user name, their groups and their organization's id (EsriError when not asked)."""
    me = client.ask(f"{_rest(portal)}/community/self")
    name = _text(me.get("username"))
    if not name:
        raise EsriError(code="E203", detail=f"{portal}: サインインした利用者が不明")
    values = me.get("groups")
    if not isinstance(values, list):
        values = client.ask(f"{_rest(portal)}/community/users/{quote(name)}").get("groups")
    return name, _groups(values), _text(me.get("orgId"))


def search_groups(client: EsriClient, portal: str, org_id: str = "", limit: int = SEARCH_LIMIT) -> list[PortalGroup]:
    """The groups of the organization the signed-in person can see (to choose from), by title."""
    query = f"orgid:{org_id}" if org_id else "*"
    found: list[dict] = []
    start = 1
    while start > 0 and len(found) < limit:
        answer = client.ask(f"{_rest(portal)}/community/groups", {
            "q": query, "start": str(start), "num": str(_PAGE), "sortField": "title", "sortOrder": "asc"})
        results = answer.get("results")
        if not isinstance(results, list) or not results:
            break
        found.extend(results)
        nxt = answer.get("nextStart")
        start = nxt if isinstance(nxt, int) and nxt > start else -1
    return _groups(found[:limit])


def group_members(client: EsriClient, portal: str, group_id: str, limit: int = USERS_LIMIT) -> list[PortalMember]:
    """
    The members of a group (its owner and managers too), by user name. Only
    its members and the portal's administrators may read them (EsriError
    otherwise).
    """
    base = f"{_rest(portal)}/community/groups/{quote(group_id)}"
    out: dict[str, PortalMember] = {}
    try:
        start = 1
        while start > 0 and len(out) < limit:
            answer = client.ask(f"{base}/userList", {"start": str(start), "num": str(_PAGE)})
            users = answer.get("users")
            if not isinstance(users, list):
                raise EsriError(code="E105", detail="userList の応答に users なし")
            for u in users:
                if isinstance(u, dict) and _text(u.get("username")):
                    out.setdefault(_text(u["username"]).casefold(), PortalMember(
                        _text(u["username"]), _text(u.get("fullName")), _text(u.get("memberType"))))
            nxt = answer.get("nextStart")
            start = nxt if isinstance(nxt, int) and nxt > start else -1
    except EsriError:
        if out:
            raise
        # Portals before userList (10.7.1) answer the older …/users: names only.
        answer = client.ask(f"{base}/users")
        owner = _text(answer.get("owner"))
        if owner:
            out[owner.casefold()] = PortalMember(owner, member_type="owner")
        for kind, values in (("admin", answer.get("admins")), ("member", answer.get("users"))):
            for name in values if isinstance(values, list) else []:
                if _text(name):
                    out.setdefault(_text(name).casefold(), PortalMember(_text(name), member_type=kind))
    return sorted(out.values(), key=lambda m: m.username.casefold())


def group_info(client: EsriClient, portal: str, group_id: str) -> dict:
    """What the portal says of a group (its title, whether people join by themselves: `autoJoin`, `isInvitationOnly`)."""
    return client.ask(f"{_rest(portal)}/community/groups/{quote(group_id)}")


def _membership(client: EsriClient, portal: str, group_id: str, operation: str) -> None:
    url = f"{_rest(portal)}/community/groups/{quote(group_id)}/{operation}"
    try:
        if client.ask(url).get("success") is not True:
            raise EsriError(code="E104", detail=f"{url}：ポータルが受け付けず")
    except EsriError as error:
        audit.record("edit", f"group-{operation}", url, result="error", error=f"{error} {error.detail}".strip())
        if error.code == "E203":
            # (The portal's 403 to someone signed in, who read their groups just before: not theirs to join.)
            raise EsriError(code="E202", detail=error.detail) from None
        raise
    audit.record("edit", f"group-{operation}", url)


def join(client: EsriClient, portal: str, group_id: str) -> None:
    """The signed-in person into a group that lets people join by themselves (one that asks for approval: applied for)."""
    _membership(client, portal, group_id, "join")


def leave(client: EsriClient, portal: str, group_id: str) -> None:
    """The signed-in person out of a group (its owner cannot leave)."""
    _membership(client, portal, group_id, "leave")


# --- The signed-in person's groups (module state) ---------------------------------------------

_lock = threading.Lock()
#: Per portal: the person's user name there, their groups, and when they were read (time.time()).
_known: dict[str, tuple[str, tuple, float]] = {}
#: Told (portal, user, groups, at) whenever the groups are read anew (qgis_io keeps them in the settings).
_listeners: list[Callable[[str, str, tuple, float], None]] = []


def listen(listener: Callable[[str, str, tuple, float], None]) -> None:
    with _lock:
        if listener not in _listeners:
            _listeners.append(listener)


def set_known(portal: str, user: str, groups: Iterable[PortalGroup], at: float, tell: bool = True) -> None:
    """The person's groups of a portal (read now, or kept from before with the time they were read)."""
    value = (user, tuple(groups), at)
    with _lock:
        _known[portal.rstrip("/")] = value
        listeners = list(_listeners) if tell else []
    for listener in listeners:
        try:
            listener(portal.rstrip("/"), *value)
        except Exception:  # noqa: BLE001 (keeping them is a convenience)
            pass


def forget() -> None:
    with _lock:
        _known.clear()


def known(portal: Optional[str] = None) -> tuple:
    """The person's groups (of one portal, or of all)."""
    with _lock:
        values = [_known.get(portal.rstrip("/"))] if portal else list(_known.values())
    out: dict[str, PortalGroup] = {}
    for v in values:
        for g in v[1] if v else ():
            out.setdefault(g.id, g)
    return tuple(out.values())


def user_of(portal: str) -> str:
    """The person's user name on a portal ("" before it was read)."""
    with _lock:
        v = _known.get(portal.rstrip("/"))
    return v[0] if v else ""


def is_member(group_id: str) -> bool:
    """Whether the signed-in person is in a portal group (as last read)."""
    group_id = (group_id or "").strip()
    return bool(group_id) and any(g.id == group_id for g in known())


def read_at(portal: str) -> Optional[float]:
    with _lock:
        v = _known.get(portal.rstrip("/"))
    return v[2] if v else None


def refresh(client: EsriClient, portal: str, max_age_s: float = MAX_AGE_S, now: Callable[[], float] = time.time) -> str:
    """
    Reads the person's groups of `portal` again when those known are older
    than `max_age_s` (0: always). "" when they are now known, or why not (the
    groups read before are kept).
    """
    at = read_at(portal)
    if at is not None and max_age_s > 0 and now() - at < max_age_s:
        return ""
    try:
        user, groups, _org = own_groups(client, portal)
    except Exception as error:  # noqa: BLE001 (the groups read before stay)
        return f"ポータルのグループは取得不可: {error}"
    set_known(portal, user, groups, now())
    return ""


def titles(groups: Sequence[PortalGroup]) -> dict[str, str]:
    """Group id → title, of the groups given and those known."""
    out = {g.id: g.title for g in known() if g.title}
    out.update({g.id: g.title for g in groups if g.title})
    return out
