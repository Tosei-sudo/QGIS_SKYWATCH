"""
利用者 (tsudo 2026-12-09 「将来的な拡張も考えると、テーブルはUSER_TEAMじゃなくて、USERSでいいんじゃないかな？既存機能でも
他に管理できる項目があるかもだし？」 then 「担当以外にしよう。担当はそれぞれの行でいいでしょ」): one row per person in
the settings file's `users` (TBL_USERS), under their user name (editTracking's, USERNAME by default; compared in
capitals, as Windows user names are), with what follows them to any PC and what the others need to know of them. The
担当 are not here: each is a group on the portal (`roleGroups`, core/roles.py).

* 主たるチーム (PRIMARY_TEAM, a team of TBL_REQUEST_GROUP): which team decides their records' 二重確認, the 結合ルール
  they use, and the team a new 撮像依頼 starts in.
* 記録者名 (RECORDER_NAME): the name their observation records carry (empty: the user name).

Each is chosen in 「担当と個人設定」 (the 記録者名 also in 観測記録 and 設定…) and kept in the profile too, so that it is at
hand at once on the next start (qgis_io/users_io.py). A person's oldest row is theirs (a row added
twice by hand: the others are deleted when they next save). More may be added as columns of their own.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional, Sequence

from .esri import EsriClient, EsriError, fit_value, quote
from .setting import setting
from .sources import EsriSource, esri_source_of

#: The attributes of TBL_USERS by role.
#: `email`: where 通知 are mailed; `noticeReadAt`: up to when they read 通知 of no feature's own (TBL_NOTICE). Written by hand or
#: by the 通知, and not needed: a table without the two columns works as before.
DEFAULT_USER_FIELDS = {"user": "USER_NAME", "team": "PRIMARY_TEAM", "recorder": "RECORDER_NAME", "teamId": "PRIMARY_TEAM_ID", "email": "EMAIL",
                       "noticeReadAt": "NOTICE_READ_AT"}
#: What a person's row holds besides their name.
ITEMS = ("team", "recorder")
#: More rows than this for one person is an error (they have one).
ONE_LIMIT = 100
#: Everyone's rows read at most (二重確認 at 完了, the members offered for a team).
LIMIT = 20000
#: One save of a person's row at a time here: their items are sent at once (担当と個人設定), and two finding no row would add two.
_saving = threading.Lock()


@dataclass(frozen=True)
class UserRow:
    """A person's row (the oldest of theirs), and which items the table keeps (its columns)."""
    user: str
    team: str = ""
    recorder: str = ""
    kept: frozenset = frozenset(ITEMS)


def users_settings_of(value: Any, problems: list[str]) -> Optional[EsriSource]:
    """`users`: the table of the people (URL or `{ "url", "fields", "where" }`)."""
    return esri_source_of(value, "users", DEFAULT_USER_FIELDS, problems, editable=True)


class UserKeys:
    #: `users`: the people's table (core/users.py): each person's 主たるチーム and 記録者名 (one row a person);
    #: None: kept on this PC only.
    users: Optional[EsriSource] = setting("users", users_settings_of)


def user_where(source: EsriSource, user: str) -> str:
    """The rows of `user` (compared in capitals, as Windows user names are), within the settings file's own `where`."""
    mine = f"UPPER({source.fields['user']}) = {quote(user.strip().upper())}"
    return f"({source.where}) AND ({mine})" if source.where else mine


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _oid(value: Any) -> Optional[int]:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _info(client: EsriClient, source: EsriSource, token: Optional[str], refresh: bool, needed: Sequence[str] = ()):
    info = client.layer(source.url, token, refresh=refresh)
    missing = [source.fields.get(k) or k for k in ("user", *needed) if source.fields.get(k) not in info.field_types]
    if missing:
        raise EsriError(f"利用者の表に必要な項目なし（管理者に連絡: {'・'.join(missing)}）", code="E704")
    return info


def _kept(source: EsriSource, info) -> frozenset:
    return frozenset(k for k in ITEMS if source.fields.get(k) in info.field_types)


def _row_of(a: Mapping, source: EsriSource, kept: frozenset) -> UserRow:
    f = source.fields
    return UserRow(user=_text(a.get(f["user"])),
                   team=_text(a.get(f.get("team") or "")) if "team" in kept else "",
                   recorder=_text(a.get(f.get("recorder") or "")) if "recorder" in kept else "", kept=kept)


def _rows(client: EsriClient, source: EsriSource, user: str, token: Optional[str], needed: Sequence[str] = ()):
    """The person's rows ((OBJECTID, attributes), the oldest first) and the table's description."""
    if not user.strip():
        raise EsriError("利用者名が不明（管理者に連絡: editTracking.user）", code="E205")
    info = _info(client, source, token, True, needed)
    features = client.query_all(source.url, user_where(source, user), token, out_fields="*", geometry=False, limit=ONE_LIMIT)
    rows = [(_oid((f.get("attributes") or {}).get(info.object_id_field)), f.get("attributes") or {}) for f in features]
    rows.sort(key=lambda r: (r[0] is None, r[0] or 0))
    return rows, info


def load_user(client: EsriClient, source: EsriSource, user: str, token: Optional[str] = None) -> UserRow:
    """`user`'s row as the table has it (their oldest; an empty one when they have none)."""
    rows, info = _rows(client, source, user, token)
    kept = _kept(source, info)
    return _row_of(rows[0][1], source, kept) if rows else UserRow(user.strip(), kept=kept)


def _value(v: Any) -> Optional[str]:
    return _text(v) or None


def save_user(client: EsriClient, source: EsriSource, user: str, values: Mapping[str, Any], token: Optional[str] = None) -> None:
    """
    Makes `user`'s row hold `values` ({item: value}; "" clears one), the other items as they are: their oldest row changed (any other deleted), or a row added when they have none.
    """
    with _saving:
        _save_user(client, source, user, {k: v for k, v in values.items() if k in ITEMS}, token)


def _save_user(client: EsriClient, source: EsriSource, user: str, values: Mapping[str, Any], token: Optional[str]) -> None:
    rows, info = _rows(client, source, user, token, needed=tuple(values))
    f, types, lengths = source.fields, info.field_types, info.field_lengths

    def fit(name: str, v: Optional[str]) -> Any:
        if v is not None and lengths.get(name):
            v = v[:lengths[name]]
        return fit_value(v, types.get(name))

    wanted = {k: _value(v) for k, v in values.items()}
    kept = next(((oid, a) for oid, a in rows if oid is not None), None)
    deletes = [oid for oid, _a in rows if oid is not None and (kept is None or oid != kept[0])]
    adds, updates = [], []
    if kept is None:
        adds.append({"attributes": {f["user"]: fit(f["user"], user.strip()),
                                    **{f[k]: fit(f[k], v) for k, v in wanted.items() if v is not None}}})
    else:
        old = kept[1]
        changed = {f[k]: fit(f[k], v) for k, v in wanted.items() if _value(old.get(f[k])) != v}
        if changed:
            updates.append({"attributes": {info.object_id_field: kept[0], **changed}})
    if not (adds or updates or deletes):
        return
    result = client.apply_edits(source.url, adds=adds, updates=updates, deletes=deletes, token=token)
    failures = result.failures()
    if failures:
        raise EsriError(code="E305", detail="利用者の表: " + "、".join(failures[:3]))


def load_users(client: EsriClient, source: EsriSource, token: Optional[str] = None,
               cancelled: Optional[Callable[[], bool]] = None) -> list[UserRow]:
    """Everyone's row (each person's oldest), by name."""
    info = _info(client, source, token, False)
    kept = _kept(source, info)
    names = [info.object_id_field, source.fields["user"], *(source.fields[k] for k in kept)]
    features = client.query_all(source.url, source.where or "1=1", token, out_fields=",".join(names), geometry=False,
                                limit=LIMIT, cancelled=cancelled, cut=True)
    rows = sorted(((_oid((f.get("attributes") or {}).get(info.object_id_field)), f.get("attributes") or {}) for f in features),
                  key=lambda r: (r[0] is None, r[0] or 0))
    out: dict[str, UserRow] = {}
    for _oid_, a in rows:
        row = _row_of(a, source, kept)
        if row.user:
            out.setdefault(row.user.upper(), row)
    return sorted(out.values(), key=lambda r: r.user.casefold())


def known_users(client: EsriClient, source: EsriSource, token: Optional[str] = None) -> list[str]:
    """The user names the table has, each once, by name: offered as members of a チーム."""
    return [r.user for r in load_users(client, source, token)]


def load_addresses(client: EsriClient, source: EsriSource, token: Optional[str] = None) -> dict[str, str]:
    """The mail addresses the table has: user name in capitals → EMAIL ({} without the column)."""
    info, f = _info(client, source, token, False), source.fields
    if f.get("email") not in info.field_types:
        return {}
    out: dict[str, str] = {}
    for feature in client.query_all(source.url, source.where or "1=1", token, out_fields=",".join((info.object_id_field, f["user"], f["email"])),
                                    geometry=False, limit=LIMIT, cut=True):
        a = feature.get("attributes") or {}
        user, address = _text(a.get(f["user"])).upper(), _text(a.get(f["email"]))
        if user and address:
            out.setdefault(user, address)
    return out


def primary_teams(rows: Sequence[UserRow]) -> dict[str, str]:
    """Everyone's 主たるチーム: user name in capitals → team (those without one left out)."""
    return {r.user.upper(): r.team for r in rows if r.user and r.team}


def load_primary_teams(client: EsriClient, source: EsriSource, token: Optional[str] = None,
                       cancelled: Optional[Callable[[], bool]] = None) -> dict[str, str]:
    """Everyone's 主たるチーム (primary_teams of load_users)."""
    return primary_teams(load_users(client, source, token, cancelled))
