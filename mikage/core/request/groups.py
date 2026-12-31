"""
依頼グループ (request groups; shown as 「チーム」 since 2026-12-07, tsudo 「いい加減依頼グループの域を
超えるので、呼称を変えようか」, the tables and keys as before): whose a request is, so that each person can
find their own among many (tsudo, 2026-11-11: 「撮像依頼、件数が増えてくると、
どれが自分の依頼かわからなくなる」).

The groups are rows of an Esri table (`requestStores[].groups`,
TBL_REQUEST_GROUP): data that changes as people and work change, so it is
kept in Esri, not in the settings file. A request names its group in the
ledger (REQUEST_GROUP); the history keeps the group as it was when the day
was written (for the dashboards). A group's MEMBERS are the user names
(the environment variable USERNAME, as `editTracking`) of its people:
「自分のグループ」 is every group the user is a member of.

The 「撮像依頼」, 「撮像計画ファイル出力」, 「撮像予定」 and 「地点ごとの撮像予定」
docks filter by group with the choices made here: all, or any of
自分のグループ, the groups and グループなし ticked (2026-11-16: several at once).
Names are compared without case or surrounding spaces.

Since 2026-11-23 (tsudo: 「撮像依頼のグループをミカゲから追加、編集できる機能が欲しい」)
the groups are also added, changed, put in order, stopped and deleted from
the plugin (「依頼グループ…」, ui/request_group_dialog.py) by those who ask
for images or plan (`request_groups.edit`): `save_group`, `save_orders`,
`delete_groups` here. A new name reaches whatever points at the group
(core/name_links.rename: requests, children, lists, areas …; the history
keeps the name it was written with).

Since 2026-12-05 (撮像依頼の承認制, tsudo: 「依頼グループも階層にするべきかな」,
「依頼グループなんだけど、メンバーさ、ポータル側のチーム？グループ？と連接できないかな」):

- A group may have a parent group (PARENT_GROUP, by name: 部 above 課;
  any depth, never a loop). Membership goes up: the people of a 課 are
  people of its 部 too, so 「自分のグループ」 is the groups one is in and every
  group above them (`mine`), and a list shared with the 部's チーム is seen
  in its 課. Filters go down: a group chosen in a filter shows its requests
  and those of every group below it (`widen`); 自分のグループ shows one's
  groups, those above (their own requests, not their other 課) and those
  below one's groups (`shown_mine`). The lists show the groups as a tree
  (`tree`); 上へ・下へ move a group among its siblings (`move_in_tree`).
- A group may be linked to a group of the portal (PORTAL_GROUP, the portal
  group's id; core/portal_groups.py): its people are then the portal
  group's, MEMBERS is not used. Only the signed-in person's own portal
  groups are known, so `RequestGroup.has` of a linked group says whether
  the person using the plugin is in it.
- A group may have まとめ役 (coordinators, 撮像依頼の承認制): the people of
  another portal group (COORDINATOR_GROUP, tsudo 2026-12-05 「まとめ役の
  グループにしよう」) or, without one, the user names of COORDINATORS. The
  requests of a group with まとめ役, or under one (`needs_approval`), are
  申請中 until one of them approves (core/request/approval.py); those of the
  nearest group above with まとめ役 approve when the group has none, and
  those above may approve what is below (`approvers`, `coordinates`,
  `coordinated`).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping, Optional, Sequence, Union

from .. import portal_groups
from ..esri import EsriClient, EsriError, fit_value, too_long
from ..util import is_number

if TYPE_CHECKING:
    from .store import RequestStoreConfig

#: The attribute names used when the settings do not map a role.
DEFAULT_GROUP_FIELDS: dict[str, str] = {
    "name": "GROUP_NAME", "users": "MEMBERS", "order": "SORT_ORDER", "active": "ACTIVE", "note": "NOTE",
    "parent": "PARENT_GROUP", "portalGroup": "PORTAL_GROUP",
    "coordinatorGroup": "COORDINATOR_GROUP", "coordinators": "COORDINATORS",
    # 2026-12-07: 観測記録の二重確認 for the team's people (1 / 0; opt-in, core/obs/reviews.double_checked).
    "doubleCheck": "DOUBLE_CHECK",
    # 2026-12-09: the 結合ルール its people use (names, commas; core/image_join_rules.py), the teams below too.
    "joinRules": "JOIN_RULES",
    # 2026-12-25: the team's 識別符号, which the other tables point at (core/name_links.py), and its parent's.
    "id": "TEAM_ID", "parentId": "PARENT_TEAM_ID", "joinRuleIds": "JOIN_RULE_IDS",
}
#: The filter's values besides a group's name: every request (None), the user's groups, and those with no group.
ALL: Optional[str] = None
MINE = "*mine*"
NO_GROUP = "*none*"
_SEPARATORS = re.compile(r"[,、，;；\s]+")
#: The longest name, members and note (TBL_REQUEST_GROUP's lengths; a table's own shorter ones are told by `save_group`).
NAME_MAX, MEMBERS_MAX, NOTE_MAX = 255, 4000, 1000
#: The longest portal group id kept (an id is 32 characters).
PORTAL_GROUP_MAX = 64
#: The most rows read of the table (a few dozen groups in practice).
LIMIT = 10000
#: The texts of a group as said when longer than their columns (`too_long`).
TEXTS = {"name": "チーム名", "users": "メンバー", "note": "メモ", "parent": "親チーム", "portalGroup": "ポータルのグループの ID",
         "coordinatorGroup": "まとめ役のグループの ID", "coordinators": "まとめ役", "joinRules": "結合ルール"}


@dataclass(frozen=True)
class RequestGroup:
    """One row of the groups table."""
    name: str
    #: The user names of its people.
    users: tuple = ()
    #: Where it is listed (smaller first; None after those with a number).
    order: Optional[float] = None
    #: Offered for new requests (a group no longer used stays listed in the filters, for its old requests).
    active: bool = True
    note: str = ""
    #: Its rows in the table (object ids; several when a name was given twice): saved on the first, the others
    #: deleted then (their people are in it). () before it is saved.
    object_ids: tuple = ()
    #: The group above it (its name; "" for none).
    parent: str = ""
    #: The portal group whose members are its people (the portal group's id; "" for MEMBERS).
    portal_group: str = ""
    #: まとめ役 (who approve its requests): the portal group whose members they are (its id), or else the user names.
    coordinator_group: str = ""
    coordinators: tuple = ()
    #: 観測記録の二重確認 (2026-12-07, opt-in): its people's records (and those of the teams under it) go to 確認待ち at
    #: 担当の完了; without it, anywhere above too, they are 確認済み at once.
    double_check: bool = False
    #: 結合ルール (2026-12-09): the names of the rules (TBL_IMAGE_JOIN_RULE) that join its people's scenes when they open
    #: them (those of the teams under it too: join_rules_picked).
    join_rules: tuple = ()

    @property
    def linked(self) -> bool:
        return bool(self.portal_group.strip())

    def has(self, user: str) -> bool:
        """
        Whether a user (a user name) is one of its own people (not those of
        the groups below). A group linked to a portal group: whether the
        signed-in person (the user of the plugin) is in that portal group.
        """
        if self.linked:
            return portal_groups.is_member(self.portal_group)
        return bool(user.strip()) and any(same(u, user) for u in self.users)

    @property
    def coordinated(self) -> bool:
        """Whether it has まとめ役 of its own (its requests need approving)."""
        return bool(self.coordinator_group.strip()) or bool(self.coordinators)

    def coordinates(self, user: str) -> bool:
        """
        Whether a user is one of its own まとめ役: in its まとめ役 portal group
        (the signed-in person, as `has`), or else among COORDINATORS.
        """
        if self.coordinator_group.strip():
            return portal_groups.is_member(self.coordinator_group)
        return bool(user.strip()) and any(same(u, user) for u in self.coordinators)


def same(a: str, b: str) -> bool:
    """Whether two group (or user) names are the same, case and surrounding spaces aside."""
    return (a or "").strip().casefold() == (b or "").strip().casefold()


def _text(v: Any) -> str:
    return "" if v is None else str(v).strip()


def names_of(value: Any) -> tuple:
    """The names of a JOIN_RULES value: 「ALOS-2 ストリップ, 光学の分割」 (commas, 、 or lines between them; spaces kept)."""
    out: list[str] = []
    for name in re.split(r"[,、，\n]+", _text(value)):
        name = name.strip()
        if name and not any(same(name, x) for x in out):
            out.append(name)
    return tuple(out)


def users_of(value: Any) -> tuple:
    """The user names of a MEMBERS value: 「tsudo, yamada」 (commas, 、, semicolons, spaces or lines between them)."""
    out: list[str] = []
    for name in _SEPARATORS.split(_text(value)):
        if name and not any(same(name, u) for u in out):
            out.append(name)
    return tuple(out)


def _active(v: Any) -> bool:
    if v is None or v == "":
        return True
    if v is False or (is_number(v) and v == 0):
        return False
    return not re.fullmatch(r"(0|false|no|off|いいえ|無効|停止)", _text(v), re.IGNORECASE)


def _flag(v: Any) -> bool:
    """A 0 / 1 column (DOUBLE_CHECK): on for 1 (or yes, はい…); empty or 0 off."""
    if v is None or v == "" or v is False:
        return False
    if v is True or (is_number(v) and not isinstance(v, str)):
        return bool(v)
    return bool(re.fullmatch(r"(1|true|yes|on|はい|する|有効)", _text(v), re.IGNORECASE))


def group_of(a: dict, f: dict, oid: str = "") -> Optional[RequestGroup]:
    """The group of a row's attributes (by the table's names; `oid`: the object id's); None without a name."""
    name = _text(a.get(f["name"]))
    if not name:
        return None
    order = a.get(f["order"])
    if isinstance(order, str):
        try:
            order = float(order)
        except ValueError:
            order = None
    object_id = a.get(oid) if oid else None
    return RequestGroup(name=name, users=users_of(a.get(f["users"])),
                        order=float(order) if is_number(order) and math.isfinite(order) else None,
                        active=_active(a.get(f["active"])) if f["active"] in a else True, note=_text(a.get(f["note"])),
                        object_ids=(int(object_id),) if is_number(object_id) else (),
                        parent=_text(a.get(f.get("parent") or "")), portal_group=_text(a.get(f.get("portalGroup") or "")),
                        coordinator_group=_text(a.get(f.get("coordinatorGroup") or "")),
                        coordinators=users_of(a.get(f.get("coordinators") or "")),
                        double_check=_flag(a.get(f.get("doubleCheck") or "")),
                        join_rules=names_of(a.get(f.get("joinRules") or "")))


def groups_of(rows: Iterable[dict], f: dict, oid: str = "") -> list[RequestGroup]:
    """
    The groups of the table's rows, in their order (SORT_ORDER, then name).
    A name given twice is one group: the first row's, with the people of
    both, used while either row is.
    """
    out: dict[str, RequestGroup] = {}
    for a in rows:
        g = group_of(a, f, oid)
        if g is None:
            continue
        key = g.name.casefold()
        if key in out:
            first = out[key]
            users = first.users + tuple(u for u in g.users if not any(same(u, x) for x in first.users))
            out[key] = RequestGroup(first.name, users, first.order, first.active or g.active, first.note or g.note,
                                    first.object_ids + g.object_ids, first.parent or g.parent, first.portal_group or g.portal_group,
                                    first.coordinator_group or g.coordinator_group,
                                    first.coordinators + tuple(u for u in g.coordinators if not any(same(u, x) for x in first.coordinators)),
                                    first.double_check or g.double_check,
                                    first.join_rules + tuple(n for n in g.join_rules if not any(same(n, x) for x in first.join_rules)))
        else:
            out[key] = g
    return sorted(out.values(), key=lambda g: (g.order is None, g.order or 0, g.name.casefold()))


def load_groups(client: EsriClient, url: Optional[str], fields: dict, token: Optional[str],
                cancelled=None) -> list[RequestGroup]:
    """The groups of the table at `url` ([] when there is none); EsriError when it cannot be read."""
    if not url:
        return []
    info = _table(client, url, fields, token)
    rows = client.query_all(url, "1=1", token, geometry=False, limit=LIMIT, cancelled=cancelled)
    groups = groups_of((r.get("attributes") or {} for r in rows), fields, info.object_id_field)
    if any(g.linked or g.coordinator_group for g in groups):
        portal = portal_groups.portal_of(url)
        if portal:
            # The signed-in person's portal groups, for the linked groups and まとめ役 (read again when old; kept on failure).
            portal_groups.refresh(client, portal)
    return groups


def portal_users(client: EsriClient, url: str, group: str) -> Optional[tuple]:
    """The user names of a portal group's people (of the portal of the groups table at `url`); None when they cannot be read."""
    portal = portal_groups.portal_of(url)
    if not portal:
        return None
    try:
        return tuple(dict.fromkeys(portal_groups.windows_name(m.username) for m in portal_groups.group_members(client, portal, group)))
    except EsriError:
        return None


def with_members(client: EsriClient, url: str, groups: Sequence[RequestGroup]) -> tuple[list[RequestGroup], list[str]]:
    """
    The groups with the people of the portal's groups written out in `users` and `coordinators`, and the names of those whose
    portal group cannot be read (nobody is in them then): for a tool that asks of anyone, not of the signed-in person
    (`has` and `coordinates` of a linked group tell of that person only).
    """
    read: dict[str, Optional[tuple]] = {}
    unread: list[str] = []

    def members(group: str) -> Optional[tuple]:
        if group not in read:
            read[group] = portal_users(client, url, group)
        return read[group]

    out = []
    for g in groups:
        users = members(g.portal_group.strip()) if g.linked else g.users
        leads = members(g.coordinator_group.strip()) if g.coordinator_group.strip() else g.coordinators
        if users is None or leads is None:
            unread.append(g.name)
        out.append(replace(g, users=users or (), portal_group="", coordinators=leads or (), coordinator_group=""))
    return out, unread


def _table(client: EsriClient, url: str, fields: dict, token: Optional[str]):
    """The table's description (read again); EsriError (E704) without the name's attribute."""
    info = client.layer(url, token, refresh=True)
    if fields["name"] not in set(info.field_types):
        raise EsriError(f"チームの表に必要な項目なし（管理者に連絡: {fields['name']}）", code="E704")
    return info


def read_groups(client: EsriClient, url: Optional[str], fields: dict, token: Optional[str],
                cancelled=None) -> tuple[Optional[list], str]:
    """
    The groups ([] without a table), or (None, why) when the table cannot be
    read: the requests are then listed with the groups found on them.
    """
    try:
        return load_groups(client, url, fields, token, cancelled), ""
    except Exception as error:  # noqa: BLE001 (never stops the requests being read)
        return None, f"チームの表の取得に失敗: {error}"


# --- Choosing -------------------------------------------------------------------------------

# --- The tree (2026-12-05) --------------------------------------------------------------------

def find(groups: Sequence[RequestGroup], name: str) -> Optional[RequestGroup]:
    """The group of a name (case and surrounding spaces aside), or None."""
    return next((g for g in groups if same(g.name, name)), None) if (name or "").strip() else None


def parent_of(groups: Sequence[RequestGroup], g: RequestGroup) -> Optional[RequestGroup]:
    """The group above `g` in the table (None: none, one not in the table, or itself)."""
    p = find(groups, g.parent)
    return None if p is None or same(p.name, g.name) else p


def ancestors(groups: Sequence[RequestGroup], name: str) -> list[str]:
    """The names of the groups above a group, nearest first (stopping where a loop would start)."""
    out: list[str] = []
    g = find(groups, name)
    while g is not None:
        p = parent_of(groups, g)
        if p is None or same(p.name, name) or any(same(p.name, n) for n in out):
            break
        out.append(p.name)
        g = p
    return out


def below(groups: Sequence[RequestGroup], name: str) -> list[str]:
    """The names of every group under a group (children, their children…), in the table's order."""
    found: list[str] = []
    todo = [name]
    while todo:
        here = todo.pop(0)
        for g in groups:
            if same(g.parent, here) and not same(g.name, name) and not any(same(g.name, n) for n in found):
                found.append(g.name)
                todo.append(g.name)
    return [g.name for g in groups if any(same(g.name, n) for n in found)]


def tree(groups: Sequence[RequestGroup]) -> list[tuple[RequestGroup, int]]:
    """The groups as a tree (each followed by those under it, siblings in the table's order) with their depth."""
    out: list[tuple[RequestGroup, int]] = []
    seen: set = set()

    def walk(g: RequestGroup, depth: int) -> None:
        key = g.name.casefold()
        if key in seen:
            return
        seen.add(key)
        out.append((g, depth))
        for child in groups:
            if same(child.parent, g.name) and parent_of(groups, child) is not None:
                walk(child, depth + 1)

    for g in groups:
        if parent_of(groups, g) is None:
            walk(g, 0)
    for g in groups:  # those in a loop of parents
        walk(g, 0)
    return out


def depths(groups: Sequence[RequestGroup]) -> dict[str, int]:
    """Each group's depth in the tree (by its name in lower case)."""
    return {g.name.casefold(): d for g, d in tree(groups)}


def direct(groups: Sequence[RequestGroup], user: str) -> list[str]:
    """The names of the groups the user is one of the own people of (not counting those below)."""
    return [g.name for g in groups if g.has(user)]


def mine(groups: Sequence[RequestGroup], user: str) -> list[str]:
    """
    The names of the user's groups: those they are in and every group above
    those (the people of a 課 are people of its 部), in the table's order.
    """
    names = direct(groups, user)
    for n in list(names):
        names += [a for a in ancestors(groups, n) if not any(same(a, x) for x in names)]
    return [g.name for g in groups if any(same(g.name, n) for n in names)]


def user_teams(client: EsriClient, request_stores: Sequence[Any], user: str,
               cancelled: Optional[Callable[[], bool]] = None) -> tuple[bool, list[str]]:
    """
    Whether there are teams (a request store with 依頼グループ), and `user`'s: the active 依頼グループ they are a member
    of and those above them (`mine`; 管理番号リスト's チーム, 2026-12-05).
    """
    store = next((s for s in request_stores if s.groups), None)
    if store is None:
        return False, []
    groups = load_groups(client, store.groups, store.group_fields, None, cancelled)
    return True, [n for n in mine(groups, user) if find(groups, n).active]


def shown_mine(groups: Sequence[RequestGroup], user: str) -> list[str]:
    """
    The groups whose requests 「自分のグループ」 shows: the user's groups
    (`mine`) and every group below those they are in (a 部's people see its
    課), in the table's order.
    """
    names = mine(groups, user)
    for n in direct(groups, user):
        names += [b for b in below(groups, n) if not any(same(b, x) for x in names)]
    return [g.name for g in groups if any(same(g.name, n) for n in names)]


def double_checks(groups: Sequence[RequestGroup], name: str) -> str:
    """
    The team that makes the people of team `name` double-checked (観測記録の
    二重確認, 2026-12-07): itself when 二重確認 is on there, else the
    nearest above with it on; "" when none is.
    """
    g = find(groups, name)
    if g is None:
        return ""
    if g.double_check:
        return g.name
    for above in ancestors(groups, g.name):
        a = find(groups, above)
        if a is not None and a.double_check:
            return a.name
    return ""


def _in(g: RequestGroup, user: str, is_me: Callable[[str], bool], portal_known: bool) -> bool:
    """
    Whether `user` is one of team `g`'s own people as far as is known: a team
    linked to a portal group knows only the signed-in person (`is_me`, their
    portal groups read: `portal_known`); anyone else there counts as in it.
    """
    if g.linked:
        return not (is_me(user) and portal_known) or g.has(user)
    return g.has(user)


def primary_team(groups: Sequence[RequestGroup], user: str, primary: str, is_me: Callable[[str], bool] = lambda _u: False,
                 portal_known: bool = True) -> str:
    """
    The 主たるチーム (core/users.py) that decides for `user`, as the
    teams table names it: `primary` when it is a team of the table that the
    user is in (one of its own people, or of a team below it); "" else (none
    chosen, the team gone, or no longer theirs: their teams decide as before).
    """
    g = find(groups, primary) if (primary or "").strip() else None
    if g is None:
        return ""
    for n in [g.name, *below(groups, g.name)]:
        t = find(groups, n)
        if t is not None and _in(t, user, is_me, portal_known):
            return g.name
    return ""


def join_rules_picked(groups: Sequence[RequestGroup], user: str, primary: str) -> list[str]:
    """
    The names of the 結合ルール a person's teams pick (JOIN_RULES, core/image_join_rules.py): those of their 主たるチーム
    and the teams above it when they have one (`primary_team`), else those of every team of theirs and above them.
    """
    team = primary_team(groups, user, primary, lambda _u: True)
    teams = [team, *ancestors(groups, team)] if team else mine(groups, user)
    out: list[str] = []
    for t in teams:
        g = find(groups, t)
        for n in g.join_rules if g is not None else ():
            if not any(same(n, x) for x in out):
                out.append(n)
    return out


def double_checked_by(groups: Sequence[RequestGroup], user: str, is_me: Callable[[str], bool] = lambda _u: False,
                      portal_known: bool = True, primary: str = "") -> str:
    """
    Why a user's records are double-checked (tsudo 2026-12-07 「所属する依頼
    グループが2重確認を設定している場合は確認フェーズで、無い場合は確認済み
    まで一気に」): the team with 二重確認 on that makes them so (one of
    theirs, or above one of theirs); "" when none does. A team linked to a
    portal group knows only the signed-in person (`is_me`, their portal
    groups read: `portal_known`): for anyone else there, or before the portal
    is read, it counts as theirs (the safe side: reviewed).

    With a 主たるチーム (`primary`, tsudo 2026-12-09 「2重確認のチェックも原則
    主たるチーム次第で判定しよう」) that is theirs (`primary_team`), only it
    and the teams above it decide.
    """
    team = primary_team(groups, user, primary, is_me, portal_known)
    if team:
        return double_checks(groups, team)
    for g in groups:
        by = double_checks(groups, g.name)
        if not by:
            continue
        if _in(g, user, is_me, portal_known):
            return by
    return ""


def approvers(groups: Sequence[RequestGroup], name: str) -> list[str]:
    """
    The groups whose まとめ役 approve a request of group `name`: itself when
    it has まとめ役, and every group above with まとめ役 (nearest first). []:
    its requests need no approving.
    """
    if find(groups, name) is None:
        return []
    out = []
    for n in [name, *ancestors(groups, name)]:
        g = find(groups, n)
        if g is not None and g.coordinated:
            out.append(g.name)
    return out


def needs_approval(groups: Sequence[RequestGroup], name: str) -> bool:
    """Whether a request of group `name` is 申請中 until a まとめ役 approves it."""
    return bool(approvers(groups, name))


def coordinates(groups: Sequence[RequestGroup], name: str, user: str) -> bool:
    """Whether a user is a まとめ役 for the requests of group `name` (its own, or of a group above)."""
    return any(find(groups, n).coordinates(user) for n in approvers(groups, name))


def coordinated(groups: Sequence[RequestGroup], user: str) -> list[str]:
    """The groups whose requests a user approves (those they are まとめ役 of, and every group below), in the table's order."""
    names: list[str] = []
    for g in groups:
        if g.coordinates(user):
            names += [n for n in [g.name, *below(groups, g.name)] if not any(same(n, x) for x in names)]
    return [g.name for g in groups if any(same(g.name, n) for n in names)]


def own_choices(groups: Sequence[RequestGroup], user: str) -> Optional[list[str]]:
    """
    The groups a user may put a request in, when any of their groups needs
    approving (tsudo 2026-12-05: 自分のグループで出す; グループなし・ほかの
    グループは選べない): their own groups (`mine`) and those they are まとめ役
    of, in use. None: any group (and none).
    """
    own = mine(groups, user)
    if not any(needs_approval(groups, n) for n in own):
        return None
    names = own + [n for n in coordinated(groups, user) if not any(same(n, x) for x in own)]
    return [g.name for g in groups if g.active and any(same(g.name, n) for n in names)]


def widen(groups: Sequence[RequestGroup], chosen: Union[None, str, Iterable[str]]) -> Union[None, str, tuple]:
    """A filter's choice with each group's name followed by those of the groups under it (MINE, NO_GROUP as they are)."""
    if chosen is ALL or chosen == "":
        return chosen
    values = [chosen] if isinstance(chosen, str) else [c for c in chosen if c]
    out: list[str] = []
    for v in values:
        more = [v] if v in (MINE, NO_GROUP) else [v, *below(groups, v)]
        out += [m for m in more if m not in out]
    return out[0] if isinstance(chosen, str) and len(out) == 1 else tuple(out)


def matches(group: str, chosen: Union[None, str, Iterable[str]], my_groups: Iterable[str] = ()) -> bool:
    """
    Whether a request of `group` passes the filter `chosen`: ALL, MINE,
    NO_GROUP or a group's name, or several of them (any; none: all).
    """
    if chosen is ALL or chosen == "":
        return True
    if not isinstance(chosen, str):
        chosen = [c for c in chosen if c]
        my_groups = tuple(my_groups)
        return not chosen or any(matches(group, c, my_groups) for c in chosen)
    if chosen == MINE:
        return bool(group.strip()) and any(same(group, g) for g in my_groups)
    if chosen == NO_GROUP:
        return not group.strip()
    return same(group, chosen)


def listed(groups: Sequence[RequestGroup], seen: Iterable[str] = ()) -> list[str]:
    """
    The groups a filter lists: those of the table as a tree (`tree`), then names
    found on requests but not in the table (a group taken off it, or typed
    while there was none), by name.
    """
    names = [g.name for g, _depth in tree(groups)]
    extra: dict[str, str] = {}
    for s in seen:
        s = (s or "").strip()
        if s and not any(same(s, n) for n in names):
            extra.setdefault(s.casefold(), s)
    return names + sorted(extra.values(), key=str.casefold)


def offered(groups: Sequence[RequestGroup], current: str = "") -> list[str]:
    """The groups a request can be put in (those in use), and the one it has (even one no longer used)."""
    names = [g.name for g in groups if g.active]
    current = (current or "").strip()
    if current and not any(same(current, n) for n in names):
        names.append(current)
    return names


def first_group(groups: Sequence[RequestGroup], user: str, last: str = "", table: bool = True, primary: str = "") -> str:
    """
    The group a new request starts in: the user's 主たるチーム while it is in
    use (core/users.py, 2026-12-09), else the one last saved while it is
    still in use (any, without a table), else the first group in use that
    the user is one of the people of, else none.
    """
    primary = (primary or "").strip()
    if primary and table:
        g = find(groups, primary)
        if g is not None and g.active:
            return g.name
    last = (last or "").strip()
    if last and (not table or any(g.active and same(g.name, last) for g in groups)):
        return next((g.name for g in groups if same(g.name, last)), last)
    return next((g.name for g in groups if g.active and g.has(user)), "")


def filter_text(chosen: Union[None, str, Iterable[str]]) -> str:
    """The filter as words (for a status line; several: 「第1班・グループなし」)."""
    if chosen is not ALL and not isinstance(chosen, str):
        chosen = [c for c in chosen if c]
        return "・".join(filter_text(c) for c in chosen) if chosen else filter_text(ALL)
    if chosen is ALL or chosen == "":
        return "すべてのチーム"
    if chosen == MINE:
        return "自分のチーム"
    if chosen == NO_GROUP:
        return "チームなし"
    return chosen


# --- Adding and changing (「依頼グループ…」, 2026-11-23) ------------------------------------------

def members_text(users: Iterable[str]) -> str:
    """The MEMBERS value of user names: 「tsudo, yamada」."""
    return ", ".join(u for u in users if u)


def _is(a: RequestGroup, b: RequestGroup) -> bool:
    """Whether two groups are the same rows of the table (a group not saved yet is no other)."""
    return bool(a.object_ids) and bool(set(a.object_ids) & set(b.object_ids))


def check_group(g: RequestGroup, groups: Sequence[RequestGroup]) -> list[str]:
    """What keeps a group from being saved among `groups` (the table's): no name, too long, a name another group has."""
    problems = []
    name = g.name.strip()
    if not name:
        problems.append("チーム名を入力")
    elif len(name) > NAME_MAX:
        problems.append(f"チーム名は {NAME_MAX} 文字まで")
    else:
        other = next((o for o in groups if same(o.name, name) and not _is(o, g)), None)
        if other is not None:
            problems.append(f"同じ名前のチーム「{other.name}」がある（大文字・小文字と前後の空白は区別しない）")
    if len(members_text(g.users)) > MEMBERS_MAX:
        problems.append(f"メンバーの長さが上限超過（カンマ区切りで {MEMBERS_MAX} 文字まで）")
    if len(g.note) > NOTE_MAX:
        problems.append(f"メモは {NOTE_MAX} 文字まで")
    if len(g.portal_group.strip()) > PORTAL_GROUP_MAX or len(g.coordinator_group.strip()) > PORTAL_GROUP_MAX:
        problems.append(f"ポータルのグループの ID は {PORTAL_GROUP_MAX} 文字まで")
    if len(members_text(g.coordinators)) > MEMBERS_MAX:
        problems.append(f"まとめ役の長さが上限超過（カンマ区切りで {MEMBERS_MAX} 文字まで）")
    parent = g.parent.strip()
    if parent:
        # The group as it is in the table (its old name: the groups under it are found by that).
        before = next((o for o in groups if _is(o, g)), None)
        others = [o for o in groups if not _is(o, g)]
        under = below(groups, before.name) if before is not None else []
        if same(parent, name) or (before is not None and same(parent, before.name)):
            problems.append("自分自身は親チームに設定不可")
        elif any(same(parent, u) for u in under):
            problems.append(f"配下のチーム「{parent}」は親チームに設定不可（輪になる）")
        elif find(others, parent) is None:
            problems.append(f"親チーム「{parent}」が一覧になし")
    return problems


def children_of(groups: Sequence[RequestGroup], name: str) -> list[str]:
    """The names of the groups right under a group."""
    return [g.name for g in groups if same(g.parent, name) and not same(g.name, name)]


def group_attributes(g: RequestGroup, fields: dict, types: dict, lengths: dict) -> dict:
    """The row of a group as the table takes it (only the attributes it has; 有効 as 1 / 0, or 「1」「0」 in text)."""
    values = {"name": g.name.strip(), "users": members_text(g.users) or None, "order": g.order,
              "active": g.active, "note": g.note.strip() or None, "parent": g.parent.strip() or None,
              "portalGroup": g.portal_group.strip() or None, "coordinatorGroup": g.coordinator_group.strip() or None,
              "coordinators": members_text(g.coordinators) or None, "doubleCheck": g.double_check,
              "joinRules": ", ".join(g.join_rules) or None}
    out = {}
    for role, v in values.items():
        name = fields.get(role)
        if not name or name not in types:
            continue
        t = types[name]
        if role in ("active", "doubleCheck"):
            v = ("1" if v else "0") if t == "esriFieldTypeString" else (1 if v else 0)
        elif role == "order" and v is not None and "Integer" in (t or ""):
            v = int(round(v))
        if isinstance(v, str) and lengths.get(name):
            v = v[:lengths[name]]
        out[name] = fit_value(v, t)
    return out


def _answer(results: list, what: str) -> dict:
    r = (results or [{}])[0]
    if not r.get("success"):
        raise EsriError(code="E305", detail=f"{what}: " + ((r.get("error") or {}).get("description") or ""))
    return r


def _names_merged(mine: tuple, was: tuple, now: tuple) -> tuple:
    """The names as they are now, with those added in the form added and those taken off in it taken off."""
    gone = [n for n in was if not any(same(n, x) for x in mine)]
    kept = tuple(n for n in now if not any(same(n, x) for x in gone))
    return kept + tuple(n for n in mine if not any(same(n, x) for x in (*was, *kept)))


def merged(g: RequestGroup, was: RequestGroup, now: RequestGroup) -> RequestGroup:
    """
    A group edited from `was` (as the form was filled) put on the group as it is `now` in the table: what was not
    changed in the form is as someone else left it since, the people one by one (ありえない操作の検証, 2026-12-28: two
    まとめ役 each adding a person at the same time lost the first one's).
    """
    out = {}
    for name in ("name", "users", "order", "active", "note", "parent", "portal_group", "coordinator_group", "coordinators",
                 "double_check", "join_rules"):
        mine, before, there = getattr(g, name), getattr(was, name), getattr(now, name)
        if mine == before:
            out[name] = there
        elif name in ("users", "coordinators"):
            out[name] = _names_merged(mine, before, there)
        else:
            out[name] = mine
    if out["coordinator_group"]:
        # A portal's group instead of the people.
        out["coordinators"] = ()
    return replace(g, **out)


def save_group(client: EsriClient, url: str, fields: dict, g: RequestGroup, token: Optional[str] = None,
               original: Optional[RequestGroup] = None) -> RequestGroup:
    """
    Adds the group (no rows yet) or saves it over its first row, the other
    rows of its name deleted (their people are in it). The table is read
    first, so that a name someone else has just given (or a group deleted
    on another PC) is told, not saved twice. With `original` (the group as
    the form was filled) what someone else changed since stays (`merged`).
    The group as saved.
    """
    info = _table(client, url, fields, token)
    oid = info.object_id_field
    rows = client.query_all(url, "1=1", token, geometry=False, limit=LIMIT)
    now = groups_of((r.get("attributes") or {} for r in rows), fields, oid)
    there = {i for x in now for i in x.object_ids}
    if g.object_ids and not set(g.object_ids) & there:
        raise EsriError(code="E302", detail=f"チーム「{g.name}」")
    there_now = next((x for x in now if _is(x, g)), None)
    if original is not None and there_now is not None:
        g = merged(g, original, there_now)
    g = replace(g, name=g.name.strip(), note=g.note.strip(), parent=g.parent.strip(), portal_group=g.portal_group.strip(),
                coordinator_group=g.coordinator_group.strip())
    missing = [fields.get(role) or role for role, value in (("parent", g.parent), ("portalGroup", g.portal_group),
                                                            ("coordinatorGroup", g.coordinator_group), ("coordinators", g.coordinators),
                                                            ("doubleCheck", g.double_check))
               if value and fields.get(role) not in info.field_types]
    if missing:
        raise ValueError(f"チームの表に項目なし（管理者に連絡: {', '.join(missing)}。create_tables.py を再度実行）")
    problems = check_group(g, now)
    if problems:
        raise ValueError("、".join(problems))
    # As typed: a name, a member or a portal group's ID cut by the table's length was saved as another one, without a word.
    typed = group_attributes(g, fields, info.field_types, {})
    long = too_long({fields[r]: (label, typed.get(fields[r])) for r, label in TEXTS.items() if fields.get(r) in typed}, info.field_lengths)
    if long:
        raise ValueError(long)
    attributes = group_attributes(g, fields, info.field_types, info.field_lengths)
    if not g.object_ids:
        result = client.apply_edits(url, adds=[{"attributes": attributes}], token=token)
        r = _answer(result.add_results, "追加")
        return replace(g, object_ids=(int(r["objectId"]),) if is_number(r.get("objectId")) else ())
    first, *rest = [i for i in g.object_ids if i in there]
    result = client.apply_edits(url, updates=[{"attributes": {**attributes, oid: first}}], deletes=rest, token=token)
    _answer(result.update_results, "更新")
    return replace(g, object_ids=(first,))


def move_in_tree(groups: Sequence[RequestGroup], name: str, step: int) -> list[RequestGroup]:
    """
    The groups whose 表示順 changes when a group moves `step` places (-1 up,
    +1 down) among the groups beside it (the same parent): all are numbered
    1, 2, 3… in the tree's new order. [] when it cannot move that way.
    """
    g = find(groups, name)
    if g is None or step == 0:
        return []
    parent = parent_of(groups, g)
    siblings = [x for x in groups if (parent_of(groups, x) is None) == (parent is None)
                and (parent is None or same(x.parent, parent.name))]
    at = next((i for i, x in enumerate(siblings) if same(x.name, name)), -1)
    to = at + step
    if at < 0 or not 0 <= to < len(siblings):
        return []
    other = siblings[to]
    # The table's order with the two swapped, then numbered along the tree.
    swapped = [other if x is g else g if x is other else x for x in groups]
    changes = []
    for k, (x, _depth) in enumerate(tree(swapped)):
        if x.order != k + 1:
            changes.append(replace(x, order=float(k + 1)))
    return changes


def order_changes(groups: Sequence[RequestGroup], index: int, step: int) -> list[RequestGroup]:
    """
    The groups whose 表示順 changes when groups[index] moves `step` places
    (-1 up, +1 down): all are numbered 1, 2, 3… in the new order, so that
    groups with no number (or the same one) come in order too.
    """
    to = index + step
    if not 0 <= index < len(groups) or not 0 <= to < len(groups) or step == 0:
        return []
    moved = list(groups)
    moved.insert(to, moved.pop(index))
    return [replace(g, order=float(k + 1)) for k, g in enumerate(moved) if g.order != k + 1]


def save_orders(client: EsriClient, url: str, fields: dict, groups: Sequence[RequestGroup],
                token: Optional[str] = None) -> tuple[int, list[str]]:
    """Saves the 表示順 of the groups (one request); how many were saved and why the others were not."""
    info = _table(client, url, fields, token)
    name = fields.get("order")
    if not name or name not in info.field_types:
        return 0, [f"表示順の項目なし（管理者に連絡: {name}）"]
    todo = [g for g in groups if g.object_ids]
    problems = [f"{g.name}: 未保存" for g in groups if not g.object_ids]
    if not todo:
        return 0, problems
    t = info.field_types[name]
    updates = [{"attributes": {info.object_id_field: g.object_ids[0],
                               name: int(round(g.order)) if g.order is not None and "Integer" in t else g.order}} for g in todo]
    results = client.apply_edits(url, updates=updates, token=token).update_results
    saved = 0
    for g, r in zip(todo, results):
        if r.get("success"):
            saved += 1
        else:
            problems.append(f"{g.name}: " + ((r.get("error") or {}).get("description") or "保存失敗"))
    return saved, problems


def delete_groups(client: EsriClient, url: str, groups: Sequence[RequestGroup],
                  token: Optional[str] = None) -> tuple[list[str], list[str]]:
    """Deletes the groups (each of their rows); the names deleted and why the others were not."""
    mine = [g for g in groups if g.object_ids]
    failed = [f"{g.name}: 未保存" for g in groups if not g.object_ids]
    if not mine:
        return [], failed
    try:
        results = client.delete_features(url, [i for g in mine for i in g.object_ids], token)
    except EsriError as error:
        return [], failed + [f"{g.name}: {error}" for g in mine]
    by_oid = {r.get("objectId"): r for r in results if isinstance(r, dict)}
    done = []
    for g in mine:
        answers = [by_oid.get(i) or {"success": all(x.get("success") for x in results if isinstance(x, dict))} for i in g.object_ids]
        bad = next((a for a in answers if not a.get("success")), None)
        if bad is None:
            done.append(g.name)
        else:
            failed.append(f"{g.name}: " + ((bad.get("error") or {}).get("description") or "削除失敗"))
    return done, failed


def group_counts(client: EsriClient, store: RequestStoreConfig, token: Optional[str],
                 cancelled: Optional[Callable[[], bool]] = None) -> dict[str, int]:
    """How many requests of the ledger are in each group (by the name in lower case; "" for none). Only the group is read."""
    from .store import _layer

    name = store.fields.get("group")
    names, oid = _layer(client, store.url, token, store.label, (store.fields["id"],))
    if not name or name not in names:
        return {}
    rows = client.query_all(store.url, "1=1", token, out_fields=f"{oid},{name}", geometry=False, limit=50000, cancelled=cancelled)
    out: dict[str, int] = {}
    for r in rows:
        key = _text((r.get("attributes") or {}).get(name)).casefold()
        out[key] = out.get(key, 0) + 1
    return out


@dataclass(frozen=True)
class DoubleCheck:
    """
    Whose records are reviewed at their 完了 (観測記録の二重確認, tsudo
    2026-12-07): the people of a team with 二重確認 on, or under one
    (double_checked_by); for a person with a 主たるチーム, that team and those
    above it (2026-12-09). `teams` None: everyone (no teams
    table, no DOUBLE_CHECK column, or it could not be read: as before).
    `is_me`: whether a user name is the signed-in person's (whose portal
    groups are known when `portal_known`).
    """
    teams: Optional[tuple] = None
    is_me: Callable[[str], bool] = field(default=lambda _u: False, compare=False)
    portal_known: bool = True
    #: Why everyone is (no table, no column, not read), or why the 主たるチーム are not known; "" when the teams decide.
    note: str = ""
    #: Everyone's 主たるチーム (core/users.load_primary_teams): user name in capitals → team.
    primaries: Mapping = field(default_factory=dict, compare=False)
    #: The signed-in person's user name: their records are judged by it whatever name they record under.
    me: str = ""
    #: Their 主たるチーム as chosen on this PC (None: as the table has it).
    own: Optional[str] = None

    def _who(self, recorder: str) -> tuple[str, str]:
        """The user name a recorder is judged as, and their 主たるチーム ("" none)."""
        recorder = (recorder or "").strip()
        if self.me and recorder and self.is_me(recorder):
            primary = self.own if self.own is not None else self.primaries.get(self.me.strip().upper(), "")
            return self.me, primary
        return recorder, self.primaries.get(recorder.upper(), "")

    def primary_of(self, recorder: str) -> str:
        """The recorder's 主たるチーム that decides ("" none: any of their teams decides)."""
        if self.teams is None:
            return ""
        user, primary = self._who(recorder)
        return primary_team(self.teams, user, primary, self.is_me, self.portal_known)

    def by(self, recorder: str) -> str:
        """The team that makes `recorder` reviewed ("" none; 「すべて」 when everyone is)."""
        if self.teams is None:
            return "すべて"
        user, primary = self._who(recorder)
        return double_checked_by(self.teams, user, self.is_me, self.portal_known, primary)

    def reviews(self, recorder: str) -> bool:
        return bool(self.by(recorder))


def double_check_of(client: Any, request_stores: Sequence[Any], is_me: Callable[[str], bool] = lambda _u: False,
                    cancelled=None, users: Any = None, me: str = "", own: Optional[str] = None) -> DoubleCheck:
    """
    The teams' 二重確認 as the table has it now (read: run in a task): the
    teams table of the first 撮像依頼 store with one. Everyone reviewed when
    there is none, it has no DOUBLE_CHECK, or it cannot be read. With
    `users` (the settings file's `users`, TBL_USERS), everyone's 主たるチーム
    too; when that cannot be read, any of a person's teams decides (as
    without one). `me`, `own`: the signed-in person and the 主たるチーム
    chosen on this PC (newer than the table's until sent).
    """
    store = next((s for s in request_stores if getattr(s, "groups", None)), None)
    if store is None:
        return DoubleCheck(note="チームの表なし（全員を確認の対象に設定）")
    name = store.group_fields.get("doubleCheck") or ""
    try:
        have = set(client.layer(store.groups, None, refresh=True).field_types)
        if not name or name not in have:
            return DoubleCheck(note=f"チームの表に {name or 'DOUBLE_CHECK'} なし（全員を確認の対象に設定）")
        teams = load_groups(client, store.groups, store.group_fields, None, cancelled)
    except Exception as error:  # noqa: BLE001 (the safe side: reviewed)
        return DoubleCheck(note=f"チームの表は読み込み不可（全員を確認の対象に設定）: {error}")
    primaries: dict = {}
    note = ""
    if users is not None:
        from ..users import load_primary_teams

        try:
            primaries = load_primary_teams(client, users, None, cancelled)
        except Exception as error:  # noqa: BLE001 (any of their teams: as without a 主たるチーム)
            note = f"利用者の表は読み込み不可（所属するチームのどれかで判定）: {error}"
    portal = portal_groups.portal_of(store.groups)
    return DoubleCheck(teams=tuple(teams), is_me=is_me, portal_known=portal is None or portal_groups.read_at(portal) is not None,
                       note=note, primaries=primaries, me=me, own=own)
