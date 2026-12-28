"""
汎用通知の表 (tsudo 2026-12-28: 「チケット切られたら通知とかほしい」「SDEに汎用通知テーブル用意する？」; the design
https://claude.ai/artifact/DWhtiNSyAhwkQkkdDHp128): the settings file's `notices` (TBL_NOTICE), one row for each one an
event is told to. It is written by whoever does the thing, and read by those it is for when their MIKAGE next looks.

* A row is for a person (`USER`), a チーム (`TEAM`, its TEAM_ID) or a group of the portal (`GROUP`, its ID). A team or a group
  stays one row: who is in it is for the reader to know (a reporter may not read the members of 「開発者グループ」).
* The rows of one event have one EVENT_KEY, so that a person it reaches twice (as a 管理者 and in the group) is told once.
* Written after the thing itself, whose saving never fails for it. Rows older than KEPT_DAYS are deleted by the tool
  チケットの定期処理 (core/tickets/clockwork.py).

Without the setting or the table everything is as it was before: what a feature finds out by itself is told all the same.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from . import classification
from .dashboard_text import SideTable, new_id, plain_text, same_user, text_of, time_of, write_twice
from .esri import EsriClient, EsriError, quote
from .notice_mail import MailSettings, mail_settings_of
from .setting import setting
from .sources import EsriSource, esri_source_of
from .sql import timestamp
from .util import is_record

#: The attributes of TBL_NOTICE by role.
DEFAULT_NOTICE_FIELDS = {
    "id": "NOTICE_ID", "event": "EVENT_KEY", "kind": "NOTICE_KIND", "targetKind": "TARGET_KIND", "target": "TARGET_ID", "title": "TITLE",
    "body": "BODY", "itemKind": "ITEM_KIND", "item": "ITEM_ID", "securityLevel": "SECURITY_LEVEL", "securityCategory": "SECURITY_CATEGORY",
    "by": "ACTOR_USER", "at": "NOTICED_AT", "mailedAt": "MAILED_AT",
}
NEEDED = ("id", "event", "kind", "targetKind", "target", "at")
HEAD = "NT-"
#: Whom a row is for (TARGET_KIND), and what TARGET_ID is then: a user name, a TEAM_ID, a portal group's ID.
USER, TEAM, GROUP = "USER", "TEAM", "GROUP"
#: How long a row is kept (days), and the most rows read or deleted at once.
KEPT_DAYS, MOST = 30, 2000
#: The most rounds of MOST rows one `clear` deletes (the rest next time).
ROUNDS = 20
_DAY = 86_400_000


@dataclass(frozen=True)
class NoticeSettings:
    """`notices`: the table, and how it is mailed (None: it is not)."""
    table: EsriSource
    mail: Optional[MailSettings] = None


def notices_settings_of(value: Any, problems: list[str]) -> Optional[NoticeSettings]:
    """`notices`: the table (URL or `{ "url", "fields", "where" }`), and `mail` beside its `url` (core/notice_mail.py)."""
    mail = None
    if is_record(value):
        for k in value:
            if k not in ("url", "fields", "where", "token", "mail"):
                problems.append(f"notices.{k} は使用不可のキー（url・fields・where・mail）")
        mail = mail_settings_of(value["mail"], problems) if value.get("mail") is not None else None
        value = {k: v for k, v in value.items() if k != "mail"}
    table = esri_source_of(value, "notices", DEFAULT_NOTICE_FIELDS, problems, editable=True)
    return NoticeSettings(table, mail) if table is not None else None


class NoticeKeys:
    #: `notices`: the table of 通知 (TBL_NOTICE) and their mail (core/notice_table.py); None: no notices.
    notices: Optional[NoticeSettings] = setting("notices", notices_settings_of)


def mail_level_problems(settings: Optional[NoticeSettings], levels: classification.Classification) -> list[str]:
    """`notices.mail.titleLevel` that is no level of `classification`: no 題名 would ever be mailed."""
    name = settings.mail.title_level if settings is not None and settings.mail is not None else ""
    return [f"notices.mail.titleLevel の「{name}」は classification.levels にない区分"] if name and levels.find(name) is None else []


@dataclass(frozen=True)
class Target:
    """One an event is told to."""
    kind: str
    id: str


def targets_of(users: Iterable[str] = (), teams: Iterable[str] = (), groups: Iterable[str] = (), but: str = "") -> list[Target]:
    """Those told, each once; `but`: the person who did it is not told of it by name."""
    people: dict[str, str] = {}
    for u in (text_of(u) for u in users):
        if u and not same_user(u, but):
            people.setdefault(u.upper(), u)
    others = [Target(kind, i) for kind, ids in ((TEAM, teams), (GROUP, groups)) for i in dict.fromkeys(text_of(i) for i in ids) if i]
    return [*(Target(USER, u) for u in people.values()), *others]


class NoticeTable:
    """TBL_NOTICE, opened when first asked. Off the main thread (it waits for the server)."""

    def __init__(self, client: EsriClient, settings: NoticeSettings):
        self.client, self.source = client, settings.table
        self._table: Optional[SideTable] = None

    @property
    def table(self) -> SideTable:
        if self._table is None:
            self._table = SideTable(self.client, self.source, NEEDED, "通知")
        return self._table

    def post(self, told: Sequence[tuple[Target, Mapping[str, Any]]]) -> None:
        """
        Rows added together: (whom, {event, kind, title, body, itemKind, item, level, by, at}) each. `level`: the
        機密区分 of what it tells of (core/classification.join: one text).
        """
        if not told:
            return
        rows = []
        for target, given in told:
            level, category = classification.split(given.get("level") or "")
            rows.append({**{k: v for k, v in given.items() if k != "level"}, "id": new_id(HEAD), "targetKind": target.kind, "target": target.id,
                         "securityLevel": level, "securityCategory": category})
        table = self.table

        def written(strict: bool) -> None:
            table.edit(adds=[table.attributes({k: (plain_text(v, strict) or None) if isinstance(v, str) else v for k, v in r.items()}) for r in rows])

        write_twice(written)

    def post_new(self, told: Sequence[tuple[Target, Mapping[str, Any]]], item_kind: str, since: int) -> None:
        """`post` of the events that have no row since a time (ms) yet."""
        if told:
            f = self.source.fields
            have = {text_of(r["event"]) for _oid, r in self.table.rows(f"{f['itemKind']} = {quote(item_kind)} AND {f['at']} >= {timestamp(since)}", ("event",), 100_000)}
            self.post([(t, v) for t, v in told if v["event"] not in have])

    def rows(self, where: str, limit: int = MOST) -> list[dict[str, Any]]:
        """The rows of `where` by role (`oid`: the object id, `level`: the 機密区分)."""
        out = []
        for oid, r in self.table.rows(where, limit=limit):
            row: dict[str, Any] = {k: time_of(v) if k in ("at", "mailedAt") else text_of(v) for k, v in r.items()}
            out.append({**row, "oid": oid, "level": classification.join(row.pop("securityLevel", ""), row.pop("securityCategory", ""))})
        return out

    def told(self, user: str, teams: Iterable[str], groups: Iterable[str], since: int, item_kind: str = "",
             kinds: Sequence[str] = ()) -> list[dict[str, Any]]:
        """What `user` was told since a time (ms), by name or in their `teams` and `groups`: one row an event (of `kinds`; none: any), not what they did themselves."""
        f = self.source.fields
        whom = [f"({f['targetKind']} = {quote(USER)} AND UPPER({f['target']}) = {quote(user.strip().upper())})"]
        for kind, ids in ((TEAM, teams), (GROUP, groups)):
            listed = ", ".join(quote(i) for i in sorted({text_of(i) for i in ids} - {""}))
            if listed:
                whom.append(f"({f['targetKind']} = {quote(kind)} AND {f['target']} IN ({listed}))")
        where = f"{f['at']} >= {timestamp(since)} AND ({' OR '.join(whom)})"
        if item_kind:
            where += f" AND {f['itemKind']} = {quote(item_kind)}"
        if kinds:
            where += f" AND {f['kind']} IN ({', '.join(quote(k) for k in kinds)})"
        out: dict[str, dict[str, Any]] = {}
        for r in self.rows(where):
            if not same_user(r.get("by") or "", user):
                out.setdefault(r["event"] or r["id"], r)
        return list(out.values())

    def unsent(self, item_kind: str, since: int) -> list[dict[str, Any]]:
        """The rows since a time (ms) not mailed yet, in the order written."""
        f = self.source.fields
        if not self.table.has("mailedAt"):  # (without it each row would be mailed again and again)
            raise EsriError(f"通知の表に必要な項目なし（管理者に連絡: {f['mailedAt']}）", code="E704")
        return self.rows(f"{f['mailedAt']} IS NULL AND {f['itemKind']} = {quote(item_kind)} AND {f['at']} >= {timestamp(since)}")

    def mailed(self, oids: Iterable[int], at: Optional[int]) -> None:
        """MAILED_AT of rows (None: not mailed after all)."""
        rows = [self.table.attributes({"mailedAt": at}, oid) for oid in oids]
        if rows:
            self.table.edit(updates=rows)

    def clear(self, now: int, cancelled: Callable[[], bool] = lambda: False) -> int:
        """Deletes the rows older than KEPT_DAYS; how many."""
        count, where = 0, f"{self.source.fields['at']} < {timestamp(now - KEPT_DAYS * _DAY)}"
        for _ in range(ROUNDS):
            if cancelled():
                break
            old = [oid for oid, _r in self.table.rows(where, ("id",), limit=MOST)]
            if old:
                self.table.edit(deletes=old)
            count += len(old)
            if len(old) < MOST:
                break
        return count


__all__ = ["DEFAULT_NOTICE_FIELDS", "GROUP", "KEPT_DAYS", "NoticeSettings", "NoticeTable", "TEAM", "Target", "USER", "mail_level_problems", "notices_settings_of", "targets_of"]
