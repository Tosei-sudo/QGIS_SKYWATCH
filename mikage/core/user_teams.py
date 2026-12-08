"""
主たるチーム (a person's primary team; tsudo 2026-12-09, with the 結合ルール: 「このタイミングで自分の主たるチームは
どれかという情報を管理したほうがいいかも」; card 「主たるチームはどこに残す?」 → 共有の表に残す): the one team
(チーム, TBL_REQUEST_GROUP) a person works in first, chosen in 「担当と個人設定」 among their own teams.

It decides, for its person:

* 観測記録の二重確認 (tsudo 2026-12-09 「2重確認のチェックも原則主たるチーム次第で判定しよう」): whether the team or
  one above it double-checks (core/request/groups.double_checked_by). Without one (none chosen, the team gone
  from the table, or no longer theirs): any of their teams, as before.
* The team a new 撮像依頼 starts in, and the team a 管理番号リスト is shown to when チーム is chosen.

Kept in the settings file's `userTeams` (TBL_USER_TEAM: USER_NAME, TEAM_NAME; one row per person, the user
name compared in capitals as in `userRoles`), and in the profile (qgis_io/user_teams_io.py) so that it is
at hand at once on the next start.
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from .esri import EsriClient, EsriError, fit_value
from .roles import user_where
from .sources import EsriSource, esri_source_of

#: The attributes of TBL_USER_TEAM by role.
DEFAULT_USER_TEAM_FIELDS = {"user": "USER_NAME", "team": "TEAM_NAME"}
#: More rows than this for one person is an error (they have one).
ONE_LIMIT = 100
#: Everyone's rows read at most (二重確認 at 完了).
LIMIT = 20000


def user_teams_settings_of(value: Any, problems: list[str]) -> Optional[EsriSource]:
    """`userTeams`: the table of each person's 主たるチーム (URL or `{ "url", "fields", "where" }`)."""
    return esri_source_of(value, "userTeams", DEFAULT_USER_TEAM_FIELDS, problems, editable=True)


def _info(client: EsriClient, source: EsriSource, token: Optional[str], refresh: bool):
    info = client.layer(source.url, token, refresh=refresh)
    missing = [source.fields[k] for k in ("user", "team") if source.fields[k] not in info.field_types]
    if missing:
        raise EsriError(f"主たるチームの表に必要な項目がない（管理者に連絡: {'・'.join(missing)}）", code="E704")
    return info


def _oid(value: Any) -> Optional[int]:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _rows(client: EsriClient, source: EsriSource, user: str, token: Optional[str]) -> tuple[list[tuple[Optional[int], str]], Any]:
    """The person's rows (OBJECTID, team), the oldest first."""
    if not user.strip():
        raise EsriError("利用者名が分からない（管理者に連絡: editTracking.user）", code="E205")
    info = _info(client, source, token, True)
    oid_field, team = info.object_id_field, source.fields["team"]
    features = client.query_all(source.url, user_where(source, user), token, out_fields=f"{oid_field},{team}",
                                geometry=False, limit=ONE_LIMIT)
    rows = [(_oid((f.get("attributes") or {}).get(oid_field)), str((f.get("attributes") or {}).get(team) or "").strip())
            for f in features]
    rows.sort(key=lambda r: (r[0] is None, r[0] or 0))
    return rows, info


def load_primary_team(client: EsriClient, source: EsriSource, user: str, token: Optional[str] = None) -> str:
    """`user`'s 主たるチーム as the table has it ("" none): the oldest row's."""
    rows, _info_ = _rows(client, source, user, token)
    return next((t for _o, t in rows if t), "")


def save_primary_team(client: EsriClient, source: EsriSource, user: str, team: str, token: Optional[str] = None) -> str:
    """
    Makes the table hold `team` as `user`'s 主たるチーム in one row (the oldest
    row changed, any other deleted; none added); "" deletes their rows.
    """
    team = (team or "").strip()
    rows, info = _rows(client, source, user, token)
    f, types, lengths = source.fields, info.field_types, info.field_lengths

    def value(name: str, v: str) -> Any:
        if lengths.get(name):
            v = v[:lengths[name]]
        return fit_value(v, types.get(name))

    kept = next(((oid, t) for oid, t in rows if oid is not None), None) if team else None
    deletes = [oid for oid, _t in rows if oid is not None and (kept is None or oid != kept[0])]
    adds, updates = [], []
    if team and kept is None:
        adds.append({"attributes": {f["user"]: value(f["user"], user.strip()), f["team"]: value(f["team"], team)}})
    elif kept is not None and kept[1] != team:
        updates.append({"attributes": {info.object_id_field: kept[0], f["team"]: value(f["team"], team)}})
    if not (adds or updates or deletes):
        return team
    result = client.apply_edits(source.url, adds=adds, updates=updates, deletes=deletes, token=token)
    failures = result.failures()
    if failures:
        raise EsriError(code="E305", detail="主たるチームの表: " + "、".join(failures[:3]))
    return team


def load_primary_teams(client: EsriClient, source: EsriSource, token: Optional[str] = None,
                       cancelled: Optional[Callable[[], bool]] = None) -> dict[str, str]:
    """Everyone's 主たるチーム: user name in capitals → team (each person's oldest row; empty rows left out)."""
    info = _info(client, source, token, False)
    oid_field, user, team = info.object_id_field, source.fields["user"], source.fields["team"]
    features = client.query_all(source.url, source.where or "1=1", token, out_fields=f"{oid_field},{user},{team}",
                                geometry=False, limit=LIMIT, cancelled=cancelled, cut=True)
    rows = []
    for feature in features:
        a = feature.get("attributes") or {}
        rows.append((_oid(a.get(oid_field)), str(a.get(user) or "").strip().upper(), str(a.get(team) or "").strip()))
    rows.sort(key=lambda r: (r[0] is None, r[0] or 0))
    out: dict[str, str] = {}
    for _oid_, name, t in rows:
        if name and t:
            out.setdefault(name, t)
    return out
