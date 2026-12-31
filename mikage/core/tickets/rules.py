"""
チケット管理's rules, without Esri: who may do what in a project, the states a ticket can go to, the items it needs
there, 目標の時間 in working hours, 承認, 自動化 and 繰り返し. The settings (`DEFINITION`, docs/features/tickets.md 「設定の中身」)
are read here leniently: a part that cannot be read is as if it were not written.
"""
from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping, Optional, Sequence

from .. import classification
from ..dashboard_text import ID_LETTERS, same_user
from .people import People
from .templates import DONE

#: Working hours, 繰り返し and the days of a report are Japan's.
JST = timezone(timedelta(hours=9))
MINUTE, HOUR, DAY = 60_000, 3_600_000, 86_400_000

#: The table whose 機密区分 a ticket without one of its own has (core/classification).
TICKET = "TBL_TICKET"
PRIORITIES = ("URGENT", "HIGH", "MIDDLE", "LOW")
PRIORITY_NAMES = {"URGENT": "緊急", "HIGH": "高", "MIDDLE": "中", "LOW": "低"}
IMPACT_NAMES = {"STOP": "仕事が止まる", "HARD": "不便", "MINOR": "気になる程度"}
APPROVAL_NAMES = {"": "", "NEEDED": "申請前", "WAITING": "承認待ち", "APPROVED": "承認済み", "RETURNED": "差し戻し"}
FIELD_NAMES = {
    "title": "題名", "body": "内容", "kind": "種類", "state": "状態", "priority": "優先度", "impact": "影響", "assignee": "担当", "part": "部品",
    "labels": "ラベル", "start": "開始", "due": "期限", "foundVersion": "発生バージョン", "fixedVersion": "修正バージョン", "parent": "親のチケット",
    "sprint": "スプリント", "release": "リリース", "estimate": "見積もり", "spent": "作業時間", "rank": "並び順", "project": "プロジェクト", "approval": "承認",
    "level": "機密区分", "custom": "独自の項目", "file": "添付", "link": "つながり",
}


# ---- who may do what ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Access:
    """What the person may do in a project."""
    create: bool = False
    work: bool = False
    manage: bool = False

    def value(self) -> dict[str, bool]:
        return {"create": self.create, "work": self.work, "manage": self.manage}


def access_of(project: Mapping[str, Any], user: str, teams: Iterable[str], developer: bool = False, feedback: str = "") -> Access:
    """
    `project` as the page has it (createAll, createTeams…); `teams`: the TEAM_IDs the person is in (those above too);
    `feedback`: the project of 「不具合・要望の連絡」, where everyone may make a ticket.
    """
    teams = set(teams)
    manage = developer or any(same_user(m, user) for m in project["managers"])
    if project["archived"]:
        return Access(manage=manage)
    work = manage or project["workAll"] or bool(teams & set(project["workTeams"]))
    return Access(manage or project["createAll"] or bool(teams & set(project["createTeams"])) or project["id"] == feedback, work, manage)


def sees(project: Mapping[str, Any], access: Access, ticket: Mapping[str, Any], user: str, watching: bool = False) -> bool:
    """Whether a ticket is shown to the person (「見られる人」: hidden on the screens only)."""
    if project["viewMode"] != "MEMBERS" or access.work or access.manage:
        return True
    return watching or same_user(ticket.get("reporter") or "", user) or same_user(ticket.get("assignee") or "", user)


# ---- 進める順番・項目 ------------------------------------------------------------------------------------


def _map(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def moves(flow: Any, states: Sequence[str], now: str) -> list[str]:
    """The states a ticket in `now` can go to (`states`: the project's in use, in their order), itself left out."""
    allowed = _map(_map(flow).get("moves")).get(now)
    return [s for s in states if s != now and (not isinstance(allowed, list) or s in allowed)]


def fields_of(setting: Any) -> list[dict]:
    """The project's own items ({id, name, type…}), those with an id and a name."""
    return [f for f in _list(_map(setting).get("fields")) if isinstance(f, dict) and f.get("id") and f.get("name")]


def _given(value: Any) -> bool:
    return value not in (None, "", [], {}) and value is not False


def missing(setting: Any, state: str, ticket: Mapping[str, Any], new: bool = False) -> list[str]:
    """The names of the items `ticket` needs in `state` (and those of every new ticket when `new`) but does not have."""
    required = _map(_map(setting).get("required"))
    keys = [*(_list(required.get("*")) if new else []), *_list(required.get(state))]
    own = {f"custom:{f['id']}": f for f in fields_of(setting)}
    custom = _map(ticket.get("custom"))
    out = []
    for key in dict.fromkeys(k for k in keys if isinstance(k, str)):
        if key.startswith("custom:"):
            f = own.get(key)
            if f is None or (_list(f.get("kinds")) and ticket.get("kind") not in f["kinds"]):
                continue
            if not _given(custom.get(str(f["id"]))):
                out.append(str(f["name"]))
        elif key in FIELD_NAMES and not _given(ticket.get(key)):
            out.append(FIELD_NAMES[key])
    return out


# ---- 目標の時間 ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Hours:
    """Working hours: minutes of the day (Japan's), the days (1 = Monday … 7), the days off ('2026-12-29')."""
    start: int = 0
    end: int = 24 * 60
    days: frozenset = frozenset(range(1, 8))
    holidays: frozenset = frozenset()

    def of_day(self, day: datetime) -> Optional[tuple[int, int]]:
        """(start, end) in ms of a day (its 00:00 in Japan); None on a day off."""
        if day.isoweekday() not in self.days or day.strftime("%Y-%m-%d") in self.holidays:
            return None
        zero = int(day.timestamp() * 1000)
        return zero + self.start * MINUTE, zero + self.end * MINUTE


def _clock(value: Any, default: int) -> int:
    try:
        h, m = str(value).split(":")
        minutes = int(h) * 60 + int(m)
    except ValueError:
        return default
    return minutes if 0 <= minutes <= 24 * 60 else default


def hours_of(setting: Any) -> Hours:
    h = _map(_map(setting).get("hours"))
    start, end = _clock(h.get("from"), 0), _clock(h.get("to"), 24 * 60)
    if end <= start:
        start, end = 0, 24 * 60
    days = frozenset(d for d in _list(h.get("days")) if d in range(1, 8)) or frozenset(range(1, 8))
    return Hours(start, end, days, frozenset(d for d in _list(h.get("holidays")) if isinstance(d, str)))


def _midnight(ms: float) -> datetime:
    return datetime.fromtimestamp(ms / 1000, JST).replace(hour=0, minute=0, second=0, microsecond=0)


def day_end(ms: float) -> int:
    """23:59:59 of a time's day in Japan (a 期限 is the end of its day)."""
    return int(_midnight(ms).timestamp() * 1000) + DAY - 1000


def add_minutes(start: int, minutes: float, hours: Hours) -> int:
    """The time `minutes` of working hours after `start` (after ten years of days off: `start` plus the minutes)."""
    left, day = max(0.0, minutes) * MINUTE, _midnight(start)
    for _ in range(3660):
        span = hours.of_day(day)
        if span is not None:
            begin = max(span[0], start)
            if begin < span[1]:
                if left <= span[1] - begin:
                    return int(begin + left)
                left -= span[1] - begin
        day += timedelta(days=1)
    return int(start + minutes * MINUTE)


def minutes_between(start: int, end: int, hours: Hours) -> float:
    """The working minutes from `start` to `end`."""
    total, day = 0, _midnight(start)
    for _ in range(3660):
        if day.timestamp() * 1000 >= end:
            break
        span = hours.of_day(day)
        if span is not None:
            total += max(0, min(span[1], end) - max(span[0], start))
        day += timedelta(days=1)
    return total / MINUTE


def target(setting: Any, priority: str, what: str) -> Optional[float]:
    """The minutes of a priority's goal (`what`: response・resolve); None without one."""
    value = _map(_map(_map(setting).get("targets")).get(priority)).get(what)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 and math.isfinite(value) else None


def dues(setting: Any, priority: str, reported: int, paused: float = 0.0) -> tuple[Optional[int], Optional[int]]:
    """初動 and 解決's goals of a ticket (ms, None without one); `paused`: the working minutes the clock stood still."""
    hours = hours_of(setting)
    response, resolve = target(setting, priority, "response"), target(setting, priority, "resolve")
    return (add_minutes(reported, response, hours) if response else None, add_minutes(reported, resolve + paused, hours) if resolve else None)


# ---- 承認 --------------------------------------------------------------------------------------------


def needs_approval(setting: Any, kind: str) -> bool:
    """Whether a ticket of `kind` needs approving before it enters the states of the setting."""
    s = _map(setting)
    return bool(_list(s.get("states"))) and (not _list(s.get("kinds")) or kind in s["kinds"])


def approver(setting: Any, user: str, teams: Iterable[str], manager: bool) -> bool:
    """Whether the person approves (without anyone named: the 管理者)."""
    s = _map(setting)
    users, named = _list(s.get("users")), _list(s.get("teams"))
    if not users and not named:
        return manager
    return any(same_user(str(u), user) for u in users) or bool(set(teams) & {str(t) for t in named})


def approvals_needed(setting: Any) -> int:
    count = _map(setting).get("count")
    return max(1, min(20, count)) if isinstance(count, int) and not isinstance(count, bool) else 1


# ---- 機密区分 ----------------------------------------------------------------------------------------


def raised(own: str, *others: str) -> str:
    """A ticket's 機密区分 (`own`, "": the table's) with `others` laid on it; `own` as it is when they add nothing."""
    return classification.raised(TICKET, own, *others)


def over_level(project: Mapping[str, Any], level: str) -> str:
    """
    Why a ticket (or a file) of this 機密区分 is too high for the project (its 上限 `maxLevel`; tsudo 2026-12-27 「プロジェクト
    ごとに最大の機密区分を入れましょう」), "" when it is not. Its kinds of information are free.
    """
    most, s = project.get("maxLevel") or "", classification.current()
    if not most or not s:
        return ""
    top, own, least = s.find(most), s.of_item(TICKET, level), s.of_table(TICKET)
    if top is None:
        return f"「{project['name']}」の機密区分の上限「{most}」が設定ファイルの一覧になし（プロジェクトの設定で再選択）"
    # (What every ticket has by its table is never too high: the settings file may say so after the project did.)
    if own is None or own.rank <= max(top.rank, least.rank if least is not None else 0):
        return ""
    return f"「{project['name']}」で扱える機密区分は「{top.name}」まで"


# ---- 自動化 ------------------------------------------------------------------------------------------


def _matches(test: Any, ticket: Mapping[str, Any]) -> bool:
    t = _map(test)
    field, op, wanted = str(t.get("field") or ""), t.get("op"), t.get("value")
    value = _map(ticket.get("custom")).get(field[7:]) if field.startswith("custom:") else ticket.get(field)
    if op == "empty":
        return not _given(value)
    if op == "filled":
        return _given(value)
    if op == "in":
        return value in _list(wanted)
    if op == "has":
        word = str(wanted or "").casefold()
        return word in ({str(v).casefold() for v in value} if isinstance(value, list) else str(value or "").casefold())
    same = str(value if value is not None else "").casefold() == str(wanted if wanted is not None else "").casefold()
    return same if op == "is" else not same if op == "not" else False


def fires(rule: Any, on: str, ticket: Mapping[str, Any]) -> bool:
    """
    Whether a 自動化 (`RULE`'s body) runs for what happened (`on`: its key, `DATA:SHOT` for what happened to MIKAGE's
    data) to `ticket` (as it is after it).
    """
    r = _map(rule)
    if key_of(r) != on or (on == "STATE" and r.get("state") and r["state"] != ticket.get("state")):
        return False
    return all(_matches(t, ticket) for t in _list(r.get("if")))


def key_of(rule: Any) -> str:
    """What starts a 自動化: `on`, with `data` for one that MIKAGE's data starts."""
    r = _map(rule)
    return f"DATA:{r.get('data') or ''}" if r.get("on") == "DATA" else str(r.get("on") or "")


@dataclass(frozen=True)
class Gate:
    """What decides whether a ticket of a project may enter a state: 進める順番, the items needed there, 承認."""
    states: Mapping[str, Mapping[str, Any]]  # (all of the project's, by id)
    flow: Any = None
    fields: Any = None
    approval: Any = None
    #: A ticket being made begins in any state.
    new: bool = False

    def name(self, state: str) -> str:
        return str((self.states.get(state) or {}).get("name") or state or "なし")

    def order(self, now: str, to: str) -> str:
        """Why a ticket cannot go from `now` to `to` ("": it can)."""
        if to in moves(self.flow, [i for i, s in self.states.items() if s.get("active", True)], now):
            return ""
        return f"「{self.name(now)}」から「{self.name(to)}」への変更は不可（プロジェクトの「進める順番」）"

    def entry(self, to: str, ticket: Mapping[str, Any]) -> str:
        """Why `ticket` (as it would be) cannot be in `to` ("": it can)."""
        lacking = missing(self.fields, to, ticket)
        if lacking:
            return f"「{self.name(to)}」に進むには入力が必要: {'・'.join(lacking)}"
        if needs_approval(self.approval, ticket.get("kind") or "") and to in self.approval["states"] and ticket.get("approval") != "APPROVED":
            return f"「{self.name(to)}」に進むには承認が必要（チケットの「承認を申請」）"
        return ""

    def why(self, to: str, ticket: Mapping[str, Any]) -> str:
        """Why a 自動化 may not put `ticket` (as the ones before left it) in `to`."""
        if not (self.states.get(to) or {}).get("active", True) or to not in self.states:
            return f"状態「{self.name(to)}」は使用中でない"
        return ("" if self.new else self.order(ticket.get("state") or "", to)) or self.entry(to, ticket)


@dataclass
class Effects:
    """What the 自動化 that ran add to a write."""
    set: dict = field(default_factory=dict)
    comments: list = field(default_factory=list)
    watchers: list = field(default_factory=list)
    #: 「知らせる」 (TBL_NOTICE): (the 自動化's name, {users, teams, developers}) each.
    told: list = field(default_factory=list)
    names: list = field(default_factory=list)
    #: Why a state was not entered, by the 自動化 that would have (told in the 変更の記録: nothing is refused for it).
    refused: list = field(default_factory=list)

    def note(self) -> str:
        """What the 変更の記録 says of them ("": none ran)."""
        return "。".join([*([f"自動化: {'・'.join(self.names)}"] if self.names else []), *self.refused])


def effects(rules: Sequence[tuple[str, Any]], events: Sequence[str], ticket: Mapping[str, Any], gate: Optional[Gate] = None) -> Effects:
    """
    The 自動化 (name, body) of a project run in their order for `events`: each sees the ticket as the ones before left
    it. One round only: what they set does not start others (no loops). A state `gate` does not let the ticket into is
    left as it was, the rest of that 自動化 done.
    """
    now = {**ticket, "custom": dict(_map(ticket.get("custom"))), "labels": list(ticket.get("labels") or [])}
    out = Effects()
    for name, body in rules:
        if not any(fires(body, on, now) for on in events):
            continue
        out.names.append(name)
        # (Its state last: the items it fills in are there when the state asks for them.)
        for t in sorted((_map(t) for t in _list(_map(body).get("then"))), key=lambda t: t.get("do") == "set" and t.get("field") == "state"):
            do, value = t.get("do"), t.get("value")
            if do == "set" and isinstance(t.get("field"), str):
                field = t["field"]
                if field == "state":
                    if value == now.get("state"):
                        continue
                    why = gate.why(str(value or ""), now) if gate is not None else ""
                    if why:
                        out.refused.append(f"「{name}」の状態の変更は中止: {why}")
                        continue
                    now["state"] = out.set["state"] = value
                    if gate is not None:
                        now["stateClass"] = gate.states[value].get("stateClass") or ""
                elif field.startswith("custom:"):
                    now["custom"][field[7:]] = value
                    out.set.setdefault("custom", {})[field[7:]] = value
                elif field in FIELD_NAMES and field not in ("rank", "spent", "approval", "project", "level", "file", "link", "custom"):
                    now[field] = out.set[field] = value
            elif do == "label" and str(value or "").strip():
                label = str(value).strip()
                if label not in now["labels"]:
                    now["labels"].append(label)
                out.set["labels"] = list(now["labels"])
            elif do == "comment" and str(t.get("text") or "").strip():
                out.comments.append(str(t["text"]).strip())
            elif do == "watch":
                out.watchers += [str(u) for u in _list(t.get("users")) if str(u).strip()]
            elif do == "notify":
                whom = {"users": [str(u) for u in _list(t.get("users"))], "teams": [str(i) for i in _list(t.get("teams"))], "developers": t.get("developers") is True}
                if any(whom.values()):
                    out.told.append((str(name or ""), whom))
    return out


# ---- 繰り返し ----------------------------------------------------------------------------------------


def occurrences(body: Any, after: int, until: int, most: int = 5) -> list[int]:
    """The times (ms) a 繰り返し falls on in (`after`, `until`], the latest `most` of them."""
    b = _map(body)
    every, n = b.get("every"), b.get("n")
    n = n if isinstance(n, int) and not isinstance(n, bool) and 1 <= n <= 366 else 1
    first = b.get("from")
    if every not in ("DAY", "WEEK", "MONTH") or not isinstance(first, (int, float)) or isinstance(first, bool):
        return []
    at, end = _clock(b.get("at"), 9 * 60), b.get("until")
    last = min(until, end) if isinstance(end, (int, float)) and not isinstance(end, bool) else until
    origin = _midnight(first)
    days = {d for d in _list(b.get("days")) if d in range(1, 8)} or {origin.isoweekday()}
    wanted = b.get("day") if isinstance(b.get("day"), int) else origin.day
    out: list[int] = []
    day = max(origin, _midnight(max(after, last - 400 * DAY)))
    while day.timestamp() * 1000 <= last:
        if every == "DAY":
            falls = (day - origin).days % n == 0
        elif every == "WEEK":
            weeks = ((day - timedelta(days=day.isoweekday() - 1)) - (origin - timedelta(days=origin.isoweekday() - 1))).days // 7
            falls = day.isoweekday() in days and weeks % n == 0
        else:
            end_of_month = (day.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
            on = end_of_month.day if wanted < 1 else min(wanted, end_of_month.day)
            falls = day.day == on and ((day.year - origin.year) * 12 + day.month - origin.month) % n == 0
        when = int(day.timestamp() * 1000) + at * MINUTE
        if falls and after < when <= last and when >= first:
            out.append(when)
        day += timedelta(days=1)
    return out[-most:]


def repeat_id(setting: str, when: int, k: int = 0) -> str:
    """The id of the ticket a 繰り返し makes at a time: the same on every PC, so that it is made once."""
    return own_id("TK-", f"{setting}|{when}|{k}")


def own_id(head: str, key: str) -> str:
    """The id of a row MIKAGE makes by itself of `key`: always the same (`head`: `TK-`・`TC-`)."""
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return head + "".join(ID_LETTERS[b % 32] for b in digest[:8])


# ---- what a value says -----------------------------------------------------------------------------


def date_text(ms: Any) -> str:
    return datetime.fromtimestamp(ms / 1000, JST).strftime("%Y-%m-%d") if isinstance(ms, (int, float)) and not isinstance(ms, bool) else ""


@dataclass(frozen=True)
class Words:
    """The names a ticket's values are said with (the project's, the plans', the people, the tickets' numbers)."""
    options: Mapping[str, str]
    plans: Mapping[str, str]
    projects: Mapping[str, str]
    people: People
    tickets: Mapping[str, str]

    def said(self, field: str, value: Any) -> str:
        if field == "level":  # (none of its own: the table's)
            return classification.own(TICKET, value or "")
        if value in (None, "", []):
            return ""
        if field in ("kind", "state", "part"):
            return self.options.get(value, str(value))
        if field in ("sprint", "release"):
            return self.plans.get(value, str(value))
        if field == "project":
            return self.projects.get(value, str(value))
        if field == "parent":
            return self.tickets.get(value, str(value))
        if field == "assignee":
            return self.people.name(str(value))
        if field == "priority":
            return PRIORITY_NAMES.get(value, str(value))
        if field == "impact":
            return IMPACT_NAMES.get(value, str(value))
        if field == "approval":
            return APPROVAL_NAMES.get(value, str(value))
        if field in ("start", "due"):
            return date_text(value)
        if field in ("estimate", "spent"):
            return f"{value:g} 時間" if isinstance(value, (int, float)) else str(value)
        if field == "labels":
            return "、".join(str(v) for v in value) if isinstance(value, list) else str(value)
        if field == "body":
            return "（内容）"
        return str(value)


def said_custom(field: Mapping[str, Any], value: Any, people: People) -> str:
    """A value of the project's own item."""
    if value in (None, "", []):
        return ""
    kind = field.get("type")
    if kind == "date":
        return date_text(value)
    if kind == "check":
        return "はい" if value else "いいえ"
    if kind == "person":
        return people.name(str(value))
    return "、".join(str(v) for v in value) if isinstance(value, list) else str(value)


__all__ = ["APPROVAL_NAMES", "Access", "DAY", "Effects", "FIELD_NAMES", "Gate", "HOUR", "Hours", "IMPACT_NAMES", "JST", "MINUTE", "PRIORITIES", "PRIORITY_NAMES",
           "Words", "access_of", "add_minutes", "approvals_needed", "approver", "date_text", "day_end", "dues", "effects", "fields_of", "fires", "hours_of", "key_of",
           "minutes_between", "missing", "moves", "needs_approval", "occurrences", "own_id", "repeat_id", "said_custom", "sees", "target", "DONE"]
