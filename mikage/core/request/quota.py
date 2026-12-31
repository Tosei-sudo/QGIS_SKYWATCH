"""
年間撮像上限 (yearly quotas of scenes, per sensor and mode; tsudo,
2026-11-11: 「センサー、モードごとに、年間撮像枚数の上限があるので、それを
管理したい」「年の途中から運用しているので、当初年は現在の消費枚数を設定
したい」「9月から1年とかあるので、ウィンドウは変えられるように」「全部ある
わけではない」).

The quotas are rows of an Esri table (`requestStores[].quotas`,
TBL_IMAGING_QUOTA): a sensor (its name as the sensor modes table writes it,
or a satellite's name), one of its modes or all of them (an empty mode),
the scenes a year (none: not limited, only counted), the month its year
starts in (1 when empty), and for the year the plugin started being used
in, the scenes already used before a day (INITIAL_USED, COUNT_FROM).
A sensor or mode without a row has no limit.

What a year has used is counted per shot (TBL_REQUEST_SHOT: one row of a
system's file, the requests put together in it riding on it; tsudo: 「個の
画像に関して管理する情報はショットのほうがいい」), never per request:

- taken (撮像済み: any request of the shot found taken): its scenes, less
  those the system does not count (UNCOUNTED_SCENES: noise, jamming …,
  set here since the image catalogs cannot be written to: 「こちらで完結
  できることが必須」);
- handed out and not settled yet (見込み): its scenes, kept off what is
  left so that the days planned meanwhile do not go past the limit;
- missed (未撮像) or turned down by the system (不採用): nothing.

The year of the first use counts INITIAL_USED and only the shots from
COUNT_FROM on. The day's calculation (daily.allocate) gives a mode no more
scenes than its quotas have left (年間上限), but for requests taken by
hand (warned); the shots of the day planned are worked out again, so they
are not 見込み for it.

ペース配分 (改修案 6, tsudo 2026-11-12): a quota that has used more of its
limit than PACE_AHEAD times the share of its year gone is ahead of its pace
(Usage.pace; the 「ペース」 column of the quotas dialog). A request of a low
priority (output priority above PACE_FROM: 低・最低) then tries the modes on
their pace first, after the clouds (said in its note); it is never held
back for the pace, only for the limit itself.

チームの配分 (tsudo 2026-12-19, 確認カード「この方針で作る」; shares.py reads
and writes the tables): a quota's year may be shared out among the teams.
Each shot counts to the team of the request whose row it is (ShotRow.team;
まとめ counts to its first request's team), through its pool (TeamUse): the
team's own share, else the nearest team above with one, else 未配分 (the
limit less INITIAL_USED less the shares; a request of no team too). The
day's calculation gives a team no more than its pool has left besides the
quota itself (held back: TEAM_QUOTA), but for requests taken by hand
(warned). plan_move and plan_set say what moving or setting shares makes of
them, or why it cannot be done.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, ClassVar, Iterable, Optional, Sequence

from ..esri import EsriClient, EsriError, quote
from ..plan.api import plain
from ..util import is_number
from .model import JST
from .shares import UNSHARED_WORD, ShareError, load_shares, team_key
from .store import (
    HistoryRow, RequestStoreConfig, ShotRow, load_history, load_requests, load_shots_where, shot_days_where,
)

#: Why a request is held back: every mode that could take it has used its year's scenes.
QUOTA = "年間上限（残りの枚数なし）"
#: Why a request is held back: its team's share (or 未配分) of every mode that could take it is used (チームの配分).
TEAM_QUOTA = "年間上限（チームの配分の残りなし）"
#: The start of the warning of a request taken by hand past a quota (or its team's share).
QUOTA_OVER = "年間上限を超える（"
#: What became of a shot, for the quotas (NO_ROWS: no history row names it any more, e.g. its rows were written again).
USED, PENDING, MISSED, REJECTED, NO_ROWS = "撮像済み", "見込み", "未撮像", "不採用", "履歴なし"
#: Reasons offered for scenes the system does not count (any text may be written).
UNCOUNTED_REASONS = ("ノイズ", "ジャミング", "システム側の不具合", "その他")
#: What is left under this share of the limit is told as running low.
LOW_SHARE = 0.1
#: ペース配分 (改修案 6, tsudo 2026-11-12): a quota whose year has used more than this many times the share of the
#: year gone (見込み counted) is ahead of its pace, and a request of a low priority tries its other modes first.
PACE_AHEAD = 1.1
#: The share of the year counted as gone at least (the first month), so that its first days tell no pace.
PACE_FLOOR = 1 / 12
#: Requests whose output priority is above this (低・最低) go to the modes on their pace first.
PACE_FROM = 600


def _text(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _whole(v: Any) -> Optional[int]:
    """A whole number ≥ 0 of an attribute (a number, or text of one); None when empty or not one."""
    if isinstance(v, str):
        v = v.strip()
        if not v:
            return None
        try:
            v = float(v)
        except ValueError:
            return None
    if not is_number(v) or isinstance(v, bool) or not math.isfinite(v) or v < 0:
        return None
    return int(math.floor(v + 0.5))


def _day(v: Any) -> Optional[date]:
    """A day of a date attribute (ms, as the JST day) or of text 「2026-11-12」; None when not one."""
    if is_number(v) and not isinstance(v, bool) and math.isfinite(v):
        return datetime.fromtimestamp(v / 1000, tz=timezone.utc).astimezone(JST).date()
    text = _text(v)[:10].replace("/", "-")
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


# --- Years -----------------------------------------------------------------------------------

@dataclass(frozen=True)
class Window:
    """One quota year: from its first day to the day before `end`."""
    first: date
    end: date

    @property
    def last(self) -> date:
        return self.end - timedelta(days=1)

    def has(self, day: Any) -> bool:
        """Whether a day (a date, or text 「2026-11-12」) falls in it."""
        text = day.isoformat() if isinstance(day, date) else _text(day)[:10]
        return bool(text) and self.first.isoformat() <= text < self.end.isoformat()

    @property
    def text(self) -> str:
        """「2026/9/1〜2027/8/31」."""
        a, b = self.first, self.last
        return f"{a.year}/{a.month}/{a.day}〜{b.year}/{b.month}/{b.day}"

    def before(self) -> "Window":
        """The year before."""
        return Window(_shift(self.first, -1), self.first)


def _shift(d: date, years: int) -> date:
    return date(d.year + years, d.month, 1)


def window_of(day: date, start_month: int = 1) -> Window:
    """The quota year a day falls in, the year starting on the 1st of `start_month`."""
    m = start_month if 1 <= start_month <= 12 else 1
    # Not past the last year there is: 9999-12-31 (「no end」 in some systems) has a year after it nowhere.
    year = min(day.year if day.month >= m else day.year - 1, date.max.year - 1)
    first = date(year, m, 1)
    return Window(first, _shift(first, 1))


# --- Quotas ----------------------------------------------------------------------------------

@dataclass
class Quota:
    """One row of the quotas table."""
    sensor: str
    #: The mode; "" for every mode of the sensor together.
    mode: str = ""
    #: Scenes a year; None: not limited (only counted).
    limit: Optional[int] = None
    #: The month the year starts in (1 … 12).
    start_month: int = 1
    #: Scenes used before `count_from`, in the year it falls in (the plugin started being used in it).
    initial_used: int = 0
    count_from: Optional[date] = None
    note: str = ""
    object_id: Optional[int] = None

    @property
    def label(self) -> str:
        """「WV110（パンシャープン）」, 「WV110（全モード）」."""
        return f"{self.sensor}（{self.mode or '全モード'}）"

    def window(self, day: date) -> Window:
        return window_of(day, self.start_month)

    def matches(self, sensor: Any, mode: Any, *names: Any) -> bool:
        """
        Whether scenes of a sensor's mode count against it: its sensor is the
        sensor (or one of `names`, the satellite's), and its mode the mode
        (any mode when it names none). Names compare as plain letters and digits.
        """
        keys = {plain(x) for x in (sensor, *names)} - {""}
        if plain(self.sensor) not in keys:
            return False
        return not self.mode or plain(self.mode) == plain(mode)

    def matches_satellite(self, sat) -> bool:
        """Whether a satellite (one mode of it, plan.satellites.SatelliteSpec) counts against it."""
        return self.matches(sat.sensor, sat.mode, sat.name, sat.id)

    def matches_shot(self, shot: ShotRow) -> bool:
        return self.matches(shot.sensor, shot.mode, shot.satellite)


def quota_of(a: dict, f: dict, oid: str = "OBJECTID") -> Optional[Quota]:
    """The quota of a row's attributes (by the table's names); None without a sensor."""
    sensor = _text(a.get(f["sensor"]))
    if not sensor:
        return None
    month = _whole(a.get(f["startMonth"]))
    return Quota(sensor=sensor, mode=_text(a.get(f["mode"])), limit=_whole(a.get(f["limit"])),
                 start_month=month if month is not None and 1 <= month <= 12 else 1,
                 initial_used=_whole(a.get(f["initialUsed"])) or 0, count_from=_day(a.get(f["countFrom"])),
                 note=_text(a.get(f["note"])), object_id=int(a[oid]) if is_number(a.get(oid)) else None)


def quotas_of(rows: Iterable[dict], f: dict, problems: Optional[list] = None, oid: str = "OBJECTID") -> list[Quota]:
    """The quotas of the table's rows (by sensor, then mode); what cannot be used goes to `problems`."""
    problems = problems if problems is not None else []
    out: list[Quota] = []
    seen: dict = {}
    for a in rows:
        q = quota_of(a, f, oid)
        if q is None:
            continue
        month = a.get(f["startMonth"])
        if _text(month) and q.start_month != _whole(month):
            problems.append(f"年間撮像上限「{q.label}」の年の開始月は 1〜12 で指定（1 月として集計）")
        if q.initial_used and q.count_from is None:
            problems.append(f"年間撮像上限「{q.label}」の当初の消費枚数には集計の開始日が必要（当初の消費枚数は集計対象外）")
            q.initial_used = 0
        key = (plain(q.sensor), plain(q.mode))
        if key in seen:
            problems.append(f"年間撮像上限「{q.label}」の行が 2 つ以上（両方の上限を適用）")
        seen[key] = q
        out.append(q)
    return sorted(out, key=lambda q: (q.sensor.casefold(), q.mode != "", q.mode.casefold()))


def load_quotas(client: EsriClient, store: RequestStoreConfig, token: Optional[str],
                cancelled: Optional[Callable[[], bool]] = None, problems: Optional[list] = None) -> list[Quota]:
    """The quotas of a store's table ([] without one); EsriError when it cannot be read."""
    if not store.quotas:
        return []
    f = store.quota_fields
    info = client.layer(store.quotas, token, refresh=True)
    if f["sensor"] not in set(info.field_types):
        raise EsriError(f"年間撮像上限の表に必要な項目なし（管理者に連絡: {f['sensor']}）", code="E704")
    rows = client.query_all(store.quotas, "1=1", token, geometry=False, limit=10000, cancelled=cancelled)
    return quotas_of((r.get("attributes") or {} for r in rows), f, problems, info.object_id_field)


# --- What a year has used ------------------------------------------------------------------------

def shot_state(shot: ShotRow, rows: Sequence[HistoryRow] = (), looked: bool = True) -> str:
    """
    What became of a shot (USED, PENDING, MISSED, REJECTED), from the history
    rows of the requests in it (`rows`, those naming its SHOT_ID), else from
    the shot's own CAPTURED. A shot not settled that no row names although
    they were looked for (`looked`) is NO_ROWS: counted nowhere.
    """
    taken = [r for r in rows if r.result == "採用"]
    if not taken:
        settled = {"撮像済み": USED, "未撮像": MISSED}.get(shot.captured)
        return settled or (NO_ROWS if looked and not rows else REJECTED if rows else PENDING)
    if any(r.captured == "撮像済み" for r in taken):
        return USED
    if all(r.captured == "未撮像" or r.adoption == "不採用" for r in taken):
        return MISSED if any(r.captured == "未撮像" for r in taken) else REJECTED
    return PENDING


@dataclass
class ShotUse:
    """One shot of a quota's year, and what it counts."""
    shot: ShotRow
    state: str
    rows: list = field(default_factory=list)
    #: A shot of a day planned again (not counted as 見込み for it).
    replanned: bool = False
    #: The team it counts to (its own, else its request's in the ledger; "" for none) and the pool that is (チームの配分).
    team: str = ""
    pool: str = ""

    @property
    def scenes(self) -> int:
        return max(0, self.shot.scenes or 0)

    @property
    def uncounted(self) -> int:
        """The scenes the system does not count (never more than it has)."""
        return min(self.scenes, self.shot.uncounted or 0)

    @property
    def counted(self) -> int:
        return self.scenes - self.uncounted


def pool_team(team: str, shared: dict, parents: dict) -> str:
    """
    The team whose share a team's scenes count to: itself when it has one,
    else the nearest team above it with one (`parents`: team key → the name
    above); "" (未配分) for none, and for no team. `shared`: team key → name.
    """
    key, seen = team_key(team), set()
    while key and key not in seen:
        if key in shared:
            return shared[key]
        seen.add(key)
        key = team_key(parents.get(key, ""))
    return ""


@dataclass
class TeamUse:
    """What one team's share of a quota's year (or 未配分, team "") has used, and what is left of it (チームの配分)."""
    team: str
    #: Its scenes for the year; for 未配分 what no team has a share of (the limit less INITIAL_USED less the shares; below 0 when over).
    share: int
    #: The quota's label (for the warnings).
    quota_label: str = ""
    used: int = 0
    pending: int = 0
    uncounted: int = 0
    shots: list = field(default_factory=list, repr=False)
    #: The reason a request is held back when it has no room.
    reason: ClassVar[str] = TEAM_QUOTA

    @property
    def word(self) -> str:
        """「第1班の配分」, 「未配分」."""
        return f"{self.team}の配分" if self.team else UNSHARED_WORD

    @property
    def remaining(self) -> int:
        """What is left (the 見込み taken off). Below 0 when gone past."""
        return self.share - self.used - self.pending


@dataclass
class Usage:
    """What one quota's year has used, and what is left of it."""
    quota: Quota
    window: Window
    #: INITIAL_USED, when the year is the one COUNT_FROM falls in.
    initial: int = 0
    #: Scenes of the shots taken, less those not counted.
    used: int = 0
    #: Scenes of the shots handed out and not settled yet.
    pending: int = 0
    #: Scenes of the shots taken that the system does not count.
    uncounted: int = 0
    shots: list = field(default_factory=list)
    #: The teams' shares of the year (team name → scenes; チームの配分); {} when none: the quota is the teams' together.
    shares: dict = field(default_factory=dict)
    #: The pools (TeamUse: the teams with a share, in the teams' order, then 未配分); [] without shares (or a limit).
    teams: list = field(default_factory=list, repr=False)
    #: The teams' tree (team key → the name above), for pool_of.
    parents: dict = field(default_factory=dict, repr=False)
    #: The reason a request is held back when it has no room.
    reason: ClassVar[str] = QUOTA

    def pool_name(self, team: str) -> str:
        """The team whose share a team's scenes count to ("" for 未配分; pool_team)."""
        return pool_team(team, {team_key(t): t for t in self.shares}, self.parents)

    def pool_of(self, team: Optional[str]) -> Optional[TeamUse]:
        """The pool a team's scenes count to (None without shares)."""
        if not self.teams or team is None:
            return None
        key = team_key(self.pool_name(team))
        return next((p for p in self.teams if team_key(p.team) == key), self.teams[-1])

    @property
    def consumed(self) -> int:
        return self.initial + self.used

    @property
    def remaining(self) -> Optional[int]:
        """What is left (the 見込み taken off); None when not limited. Below 0 when gone past."""
        if self.quota.limit is None:
            return None
        return self.quota.limit - self.consumed - self.pending

    def elapsed(self, day: date) -> float:
        """The share of its year gone by the end of `day` (0 … 1)."""
        days = (self.window.end - self.window.first).days
        gone = (day - self.window.first).days + 1
        return min(1.0, max(0.0, gone / days)) if days > 0 else 1.0

    def pace(self, day: date, spent: int = 0) -> Optional[float]:
        """
        How fast the year is being used (ペース): the share of the limit used
        (見込み and `spent` too) over the share of the year gone (at least
        PACE_FLOOR); 1.0 is on pace. None when not limited.
        """
        if not self.quota.limit:
            return None
        used = (self.consumed + self.pending + spent) / self.quota.limit
        return used / max(self.elapsed(day), PACE_FLOOR)

    def ahead(self, day: date, spent: int = 0) -> bool:
        """Whether it is ahead of its pace (PACE_AHEAD)."""
        pace = self.pace(day, spent)
        return pace is not None and pace > PACE_AHEAD

    def runs_out(self, day: date, spent: int = 0) -> Optional[date]:
        """At the pace so far (from the start of its year to `day`), the day its limit is reached; None when not inside its year."""
        if not self.quota.limit:
            return None
        used = self.consumed + self.pending + spent
        gone = max(1, (day - self.window.first).days + 1)
        if used <= 0:
            return None
        at = self.window.first + timedelta(days=math.ceil(self.quota.limit / (used / gone)) - 1)
        return at if at < self.window.end else None

    def pace_text(self, day: date, spent: int = 0) -> str:
        """「年の 40% が過ぎて上限の 52% を使用（見込み込み）・このままだと 2027/6/12 ごろ上限」 ("" when not limited)."""
        if not self.quota.limit:
            return ""
        used = (self.consumed + self.pending + spent) / self.quota.limit
        text = f"年の {round(self.elapsed(day) * 100)}% が過ぎて上限の {round(used * 100)}% を使用（見込み込み）"
        out = self.runs_out(day, spent)
        if out is not None and used < 1:
            text += f"・現在のペースでは {out.year}/{out.month}/{out.day} 頃に上限へ到達"
        return text

    def low(self, spent: int = 0) -> bool:
        """Whether what is left after `spent` more is under LOW_SHARE of the limit."""
        left = self.remaining
        return left is not None and left - spent <= self.quota.limit * LOW_SHARE

    def text(self, spent: int = 0) -> str:
        """
        「WV110（パン）: 年間 500 枚のうち 消費 380（当初 300）・見込み 20・今回 15・
        残り 85（2026/9/1〜2027/8/31）」.
        """
        parts = [f"消費 {self.consumed}" + (f"（当初 {self.initial}）" if self.initial else "")]
        if self.pending:
            parts.append(f"見込み {self.pending}")
        if spent:
            parts.append(f"今回 {spent}")
        if self.uncounted:
            parts.append(f"除外 {self.uncounted}")
        if self.quota.limit is None:
            return f"{self.quota.label}: 上限なし・" + "・".join(parts) + f"（{self.window.text}）"
        left = self.remaining - spent
        parts.append(f"残り {left}" if left >= 0 else f"{-left} 枚超過")
        return f"{self.quota.label}: 年間 {self.quota.limit} 枚のうち " + "・".join(parts) + f"（{self.window.text}）"


def usage_of(quota: Quota, window: Window, shots: Sequence[ShotRow], rows: Optional[dict] = None,
             replanned: Optional[tuple] = None, extra: int = 0, looked: bool = True, shares: Optional[dict] = None,
             parents: Optional[dict] = None, order: Optional[dict] = None, teams_of: Optional[dict] = None,
             team_extra: Optional[dict] = None) -> Usage:
    """
    What a quota's year has used: `shots` (any; those of the year and of the
    quota's sensor and mode count), `rows` the history rows by SHOT_ID of
    the shots not yet settled on the shot layer (`looked`: they were read),
    `replanned` (first, last day: text) the days planned again (their open
    shots are not 見込み), `extra` scenes handed out besides (a simulation's
    earlier days).

    With `shares` (team → scenes of the year; a quota with a limit), what
    each team's pool has used too (TeamUse; `parents` the teams' tree by
    key, `order` their places by key, `teams_of` request id → team for the
    shots that do not name one, `team_extra` team key → scenes handed out besides).
    """
    rows = rows or {}
    u = Usage(quota, window, pending=extra)
    start = quota.count_from if quota.count_from is not None and window.has(quota.count_from) else None
    if start is not None:
        u.initial = quota.initial_used
    if shares and quota.limit is not None:
        u.shares, u.parents = dict(shares), dict(parents or {})
        places = order or {}
        pools = sorted((TeamUse(t, n, quota.label) for t, n in shares.items()),
                       key=lambda p: (places.get(team_key(p.team), math.inf), p.team.casefold()))
        u.teams = pools + [TeamUse("", quota.limit - u.initial - sum(shares.values()), quota.label)]
        for p in u.teams:
            p.pending = (team_extra or {}).get(team_key(p.team), 0)
    for shot in shots:
        if not window.has(shot.day) or not quota.matches_shot(shot):
            continue
        if start is not None and shot.day[:10] < start.isoformat():
            # Before the plugin counted: in INITIAL_USED.
            continue
        mine = rows.get(shot.shot_id, [])
        use = ShotUse(shot, shot_state(shot, mine, looked), list(mine))
        use.team = shot.team or (teams_of or {}).get(shot.request_id, "")
        pool = u.pool_of(use.team)
        use.pool = pool.team if pool is not None else ""
        u.shots.append(use)
        if pool is not None:
            pool.shots.append(use)
        if use.state == USED:
            u.used += use.counted
            u.uncounted += use.uncounted
            if pool is not None:
                pool.used += use.counted
                pool.uncounted += use.uncounted
        elif use.state == PENDING:
            if replanned and replanned[0] <= shot.day[:10] <= replanned[1]:
                use.replanned = True
                continue
            u.pending += use.counted
            if pool is not None:
                pool.pending += use.counted
    u.shots.sort(key=lambda s: (s.shot.day, s.shot.pass_time or 0, s.shot.shot_id))
    return u


@dataclass
class QuotaData:
    """The quotas of a store and the shots of their years, read once (read_quota_data)."""
    quotas: list = field(default_factory=list)
    shots: list = field(default_factory=list)
    #: History rows by SHOT_ID, of the shots not settled on the shot layer.
    rows: dict = field(default_factory=dict)
    #: Whether the history was read for those shots (there is a history table).
    looked: bool = True
    problems: list = field(default_factory=list)
    #: The teams' shares (shares.TeamShare; チームの配分), the teams' tree (team key → the name above), their places
    #: (team key → place in the tree), and the teams of the requests of the shots written before shots named them.
    shares: list = field(default_factory=list)
    parents: dict = field(default_factory=dict)
    order: dict = field(default_factory=dict)
    request_teams: dict = field(default_factory=dict)

    def shares_of(self, quota: Quota, window: Window) -> dict:
        """The teams' shares of a quota's year (team → scenes, in the teams' order)."""
        found = [s for s in self.shares if s.of(quota.sensor, quota.mode, window.first)]
        found.sort(key=lambda s: (self.order.get(team_key(s.team), math.inf), s.team.casefold()))
        return {s.team: s.share for s in found}

    def usages(self, day: date, replanned: Optional[tuple] = None, extra: Optional[dict] = None,
               limited: bool = False) -> list[Usage]:
        """
        Each quota's year of `day` (only those with a limit when `limited`); `extra`: (quota index, year's first day) →
        scenes, and (quota index, year's first day, team key) → scenes of a team's pool.
        """
        out = []
        extra = extra or {}
        for i, q in enumerate(self.quotas):
            if limited and q.limit is None:
                continue
            w = q.window(day)
            teams = {k[2]: v for k, v in extra.items() if len(k) == 3 and k[0] == i and k[1] == w.first}
            out.append(usage_of(q, w, self.shots, self.rows, replanned, extra.get((i, w.first), 0), self.looked,
                                self.shares_of(q, w), self.parents, self.order, self.request_teams, teams))
        return out

    def book(self, day: date, replanned: Optional[tuple] = None, extra: Optional[dict] = None) -> "QuotaBook":
        """What the limited quotas have left on `day`, for the fitting (the day itself planned again unless said)."""
        days = replanned or (day.isoformat(), day.isoformat())
        return QuotaBook(self.usages(day, days, extra, limited=True), indices=[
            i for i, q in enumerate(self.quotas) if q.limit is not None], day=day)


def read_quota_data(client: EsriClient, store: RequestStoreConfig, token: Optional[str], days: Sequence[date],
                    cancelled: Optional[Callable[[], bool]] = None) -> QuotaData:
    """
    The quotas and the shots of their years for `days` (the years each day
    falls in, and the year before for the window list), with the history rows
    of the shots the shot layer does not tell settled. EsriError when the
    quotas table cannot be read.
    """
    out = QuotaData()
    out.quotas = load_quotas(client, store, token, cancelled, out.problems)
    if not out.quotas or not days:
        return out
    read_teams(client, store, token, out, cancelled)
    if not store.shots:
        out.problems.append("撮像の範囲の表がないため、年間撮像上限は当初の消費枚数のみで集計（管理者に連絡: requestStores[].shots）")
        return out
    windows = [q.window(d) for q in out.quotas for d in days]
    first, last = min(w.first for w in windows), max(w.last for w in windows)
    out.shots = load_shots_where(client, store, token, shot_days_where(store, first.isoformat(), last.isoformat()),
                                 cancelled=cancelled)
    open_shots = [s for s in out.shots if s.captured not in ("撮像済み", "未撮像")]
    out.looked = bool(store.history)
    if open_shots and store.history:
        hf = store.history_fields
        a, b = min(s.day for s in open_shots), max(s.day for s in open_shots)
        where = (f"{hf['day']} >= {quote(a)} AND {hf['day']} <= {quote(b)} AND {hf['shotId']} IS NOT NULL"
                 f" AND {hf['shotId']} <> ''")
        wanted = {s.shot_id for s in open_shots}
        for r in load_history(client, store, token, where, cancelled=cancelled):
            if r.shot_id in wanted:
                out.rows.setdefault(r.shot_id, []).append(r)
    if out.shares:
        read_request_teams(client, store, token, out, cancelled)
    return out


#: Request ids asked for at once (the teams of the shots that do not name one).
IDS_PER_QUERY = 500


def read_teams(client: EsriClient, store: RequestStoreConfig, token: Optional[str], data: QuotaData,
               cancelled: Optional[Callable[[], bool]] = None) -> None:
    """The teams' shares and the teams' tree into `data` (what cannot be read said in its problems: the quotas still hold)."""
    if not store.quota_shares:
        return
    try:
        data.shares = load_shares(client, store, token, cancelled, data.problems)
    except EsriError as error:
        data.problems.append(f"チームの配分の取得に失敗（チームごとの上限は使用しない）: {error}")
        return
    if not data.shares or not store.groups:
        return
    from .groups import read_groups, tree

    groups, note = read_groups(client, store.groups, store.group_fields, token, cancelled)
    if note:
        data.problems.append(note)
    for n, (g, _depth) in enumerate(tree(groups or [])):
        data.order[team_key(g.name)] = n
        if g.parent:
            data.parents[team_key(g.name)] = g.parent


def read_request_teams(client: EsriClient, store: RequestStoreConfig, token: Optional[str], data: QuotaData,
                       cancelled: Optional[Callable[[], bool]] = None) -> None:
    """The ledger's teams of the requests of the shots that do not name a team (written before shots kept it)."""
    ids = sorted({s.request_id for s in data.shots if not s.team and s.request_id})
    f = store.fields
    try:
        for i in range(0, len(ids), IDS_PER_QUERY):
            part = ids[i:i + IDS_PER_QUERY]
            where = f"{f['id']} IN ({','.join(quote(x) for x in part)})"
            for r in load_requests(client, store, token, cancelled, where=where):
                data.request_teams[r.id] = r.group
    except EsriError as error:
        data.problems.append(f"過去の撮像のチームの取得に失敗（未配分として集計）: {error}")


# --- The day's fitting ---------------------------------------------------------------------------

@dataclass
class QuotaBook:
    """What the quotas have left on the day planned, and what the fitting gives each (daily.allocate)."""
    usages: list = field(default_factory=list)
    #: The index in QuotaData.quotas of each usage (a simulation adds a day's scenes to it).
    indices: list = field(default_factory=list)
    #: id(usage) → scenes given by the fitting (reset by each fitting).
    spent: dict = field(default_factory=dict)
    #: The day planned (for the pace; None: no pace).
    day: Optional[date] = None

    def reset(self) -> None:
        self.spent = {}

    def of(self, sat) -> list[Usage]:
        """The limited quotas a satellite (a mode of it) counts against."""
        return [u for u in self.usages if u.quota.limit is not None and u.quota.matches_satellite(sat)]

    def left(self, u) -> int:
        """What a quota (Usage) or a team's pool of it (TeamUse) has left after what the fitting gave."""
        return (u.remaining or 0) - self.spent.get(id(u), 0)

    def over(self, sat, scenes: int, team: Optional[str] = None):
        """
        The first quota that `scenes` more of a satellite would go past, or
        the pool of `team` in it (TeamUse: its share, or 未配分; "" for no
        team, None not to look at the teams); None when all have room.
        """
        if sat is None or scenes <= 0:
            return None
        for u in self.of(sat):
            if scenes > self.left(u):
                return u
            pool = u.pool_of(team)
            if pool is not None and scenes > self.left(pool):
                return pool
        return None

    def ahead(self, sat) -> Optional[Usage]:
        """The first quota a satellite counts against that is ahead of its pace (what the fitting gave counted); None otherwise."""
        if sat is None or self.day is None:
            return None
        return next((u for u in self.of(sat) if u.ahead(self.day, self.spent.get(id(u), 0))), None)

    def take(self, sat, scenes: int, team: Optional[str] = None) -> None:
        """`scenes` of a satellite given (to `team`'s pool too: "" for no team, None not to count them to a team)."""
        if sat is None or scenes <= 0:
            return
        for u in self.of(sat):
            self.spent[id(u)] = self.spent.get(id(u), 0) + scenes
            pool = u.pool_of(team)
            if pool is not None:
                self.spent[id(pool)] = self.spent.get(id(pool), 0) + scenes

    def over_text(self, u) -> str:
        """
        The warning of a request taken by hand past a quota: 「年間上限を超える（WV110（パン）残り 0 枚・手動で採用）」,
        or past its team's share: 「年間上限を超える（WV110（パン）第1班の配分 残り 0 枚・手動で採用）」.
        """
        if isinstance(u, TeamUse):
            return f"{QUOTA_OVER}{u.quota_label} {u.word} 残り {max(0, self.left(u))} 枚・手動で採用）"
        return f"{QUOTA_OVER}{u.quota.label} 残り {max(0, self.left(u))} 枚・手動で採用）"

    def hand_out(self, handed: dict) -> None:
        """Adds what the fitting gave to `handed` (a simulation's earlier days: QuotaData.book's `extra`)."""
        for index, u in zip(self.indices, self.usages):
            key = (index, u.window.first)
            handed[key] = handed.get(key, 0) + self.spent.get(id(u), 0)
            for p in u.teams:
                k = (index, u.window.first, team_key(p.team))
                handed[k] = handed.get(k, 0) + self.spent.get(id(p), 0)

    def relevant(self, sats: Iterable) -> list[Usage]:
        """The usages some of `sats` count against, in the table's order."""
        sats = list(sats)
        return [u for u in self.usages if any(u.quota.matches_satellite(s) for s in sats)]

    def team_text(self, u: Usage) -> str:
        """「チームの配分の残り: 第1班 5・第2班 24・未配分 0」 after what the fitting gave ("" without shares)."""
        if not u.teams:
            return ""
        return "チームの配分の残り: " + "・".join(f"{p.team or UNSHARED_WORD} {self.left(p)}" for p in u.teams)

    def texts(self, sats: Optional[Iterable] = None) -> list[tuple[str, bool]]:
        """
        (Usage.text with what the fitting gave, and the teams' pools left; running low or past) of the quotas `sats`
        count against (all when None).
        """
        usages = self.usages if sats is None else self.relevant(sats)
        out = []
        for u in usages:
            text, team = u.text(self.spent.get(id(u), 0)), self.team_text(u)
            out.append((f"{text}。{team}" if team else text, u.low(self.spent.get(id(u), 0))))
        return out


# --- Setting and moving the teams' shares (チームの配分; written by shares.save_shares) -------------------

def _scenes(value: Any) -> Optional[int]:
    return _whole(value) if not isinstance(value, float) or value == int(value) else None


def _known(u: Usage, name: str, teams: Sequence[str]) -> str:
    """A team's name as the shares (or the teams table) write it; ShareError for one not known."""
    for t in list(u.shares) + list(teams):
        if team_key(t) == team_key(name):
            return t
    raise ShareError(f"チーム「{name}」なし（チームの表にない名前）")


def plan_move(u: Usage, source: str, target: str, scenes: Any, teams: Sequence[str] = ()) -> dict:
    """
    What moving `scenes` of what `source` has left to `target` makes of the
    shares (team → its new scenes): "" is 未配分 for either. `teams`: the
    names of the teams table (a team without a share may get one). Only what
    a pool has left may be moved (its 見込み counted). ShareError with why.
    """
    if u.quota.limit is None:
        raise ShareError(f"{u.quota.label} は上限なしのため配分なし")
    n = _scenes(scenes)
    if n is None or n < 1:
        raise ShareError("移動する枚数は 1 以上の整数")
    src = _known(u, source, teams) if source else ""
    dst = _known(u, target, teams) if target else ""
    if team_key(src) == team_key(dst):
        raise ShareError("移動先は別のチームを指定")
    if src and src not in u.shares:
        raise ShareError(f"「{src}」に配分なし（{u.pool_name(src) or UNSHARED_WORD}から使用）")
    pool = u.pool_of(src) if u.teams else None
    left = pool.remaining if pool is not None else (u.remaining or 0)
    if n > max(0, left):
        raise ShareError(f"移動できるのは「{src or UNSHARED_WORD}」の残り {max(0, left)} 枚まで")
    out: dict = {}
    if src:
        out[src] = u.shares[src] - n
    if dst:
        out[dst] = u.shares.get(dst, 0) + n
    return out


def plan_set(u: Usage, wanted: dict, teams: Sequence[str] = ()) -> dict:
    """
    What setting the teams' shares of a year makes of them (team → scenes,
    None for no share), only those that change. The shares together may not
    go past the limit less what was used before MIKAGE counted. ShareError with why.
    """
    if u.quota.limit is None:
        raise ShareError(f"{u.quota.label} は上限なしのため配分なし")
    after = dict(u.shares)
    out: dict = {}
    for name, value in wanted.items():
        team = _known(u, name, teams)
        n = None if value is None or value == "" else _scenes(value)
        if value not in (None, "") and n is None:
            raise ShareError(f"「{team}」の配分は 0 以上の整数（空でなし）")
        old = after.get(team)
        if n is None:
            after.pop(team, None)
        else:
            after[team] = n
        if old != n:
            out[team] = n
    cap = u.quota.limit - u.initial
    total = sum(after.values())
    if total > cap:
        before = f"・当初 {u.initial} 枚" if u.initial else ""
        raise ShareError(f"配分の合計 {total} 枚が配分できる {cap} 枚（上限 {u.quota.limit} 枚{before}）を超える")
    return out
