"""
年間撮像上限のチームの配分 (tsudo, 2026-12-19: 案 7 「年間上限の調整: チームごとの残りを
見ながら配分を移す」に「3と7いいかも」、確認カード「この方針で作る」): the teams'
shares of a quota's year, and the log of the shares set and moved.

* A share is a row of the shares table (`requestStores[].quotaShares`,
  TBL_QUOTA_SHARE): a quota (its sensor and mode, as the quotas table names
  them), the first day of one of its years, a team (a name of the teams
  table) and its scenes for that year. A quota-year without rows has no
  shares: its limit is the teams' together, as before.
* What no team has a share of is 未配分: the limit, less what was used before
  MIKAGE counted (INITIAL_USED), less the shares. A team without a share uses
  its nearest team above with one (チームの木), else 未配分; a request of no team 未配分.
* The day's calculation (daily.allocate, QuotaBook) gives a team no more
  scenes than its share has left (quota.TeamUse), besides the quota itself;
  a shot put together (まとめ) counts to the team of its first request.
* Shares are set (設定: the teams' scenes for a year at once) and moved (移す:
  scenes of what a team, or 未配分, has left to another) from the 統合データ分析
  dashboards' part 「年間撮像上限」 (core/dash_inputs/quota.py), each action
  a row of the log (`requestStores[].quotaShareLog`, TBL_QUOTA_SHARE_LOG).

The rules (how much may be moved, whether shares fit the limit) are in
quota.py (plan_move, plan_set), on a quota's Usage; this module reads and
writes the two tables only.
"""
from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Callable, Iterable, Optional, Sequence

from ..esri import EsriClient, EsriError, quote
from ..plan.api import plain
from ..util import is_number
from .model import JST
from .store import RequestStoreConfig, _layer, _only

#: The log's actions: shares set for a year at once, and scenes moved from one team (or 未配分) to another. Stored: not words of the screen.
SET, MOVE = "設定", "移す"
#: The name of what no team has a share of.
UNSHARED_WORD = "未配分"
#: A reason or note kept this long at most.
REASON_MAX = 1000
#: The log rows read at most.
LOG_MOST = 500


class ShareError(ValueError):
    """A share cannot be set or moved as asked: why, as said on the screen."""


def team_key(name: Any) -> str:
    """A team's name compared: case and surrounding spaces aside (as groups.same)."""
    return ("" if name is None else str(name)).strip().casefold()


def _text(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _whole(v: Any) -> Optional[int]:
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


def year_of(v: Any) -> Optional[date]:
    """The first day of a year (YEAR_START: text 「2026-04-01」, or a date in ms as the JST day); None when not one."""
    if is_number(v) and not isinstance(v, bool) and math.isfinite(v):
        return datetime.fromtimestamp(v / 1000, tz=timezone.utc).astimezone(JST).date()
    try:
        return date.fromisoformat(_text(v)[:10].replace("/", "-"))
    except ValueError:
        return None


@dataclass
class TeamShare:
    """One row of the shares table: a team's scenes of a quota's year."""
    sensor: str
    mode: str
    #: The first day of the quota's year (Window.first).
    year: date
    team: str
    share: int
    note: str = ""
    object_id: Optional[int] = None

    def of(self, sensor: str, mode: str, year: date) -> bool:
        """Whether it is a share of a quota (its sensor and mode, compared as plain letters and digits) and year."""
        return plain(self.sensor) == plain(sensor) and plain(self.mode) == plain(mode) and self.year == year


def share_of(a: dict, f: dict, oid: str = "OBJECTID") -> Optional[TeamShare]:
    """The share of a row's attributes (by the table's names); None without a sensor, a year or a team."""
    sensor, team, year = _text(a.get(f["sensor"])), _text(a.get(f["team"])), year_of(a.get(f["yearStart"]))
    if not sensor or not team or year is None:
        return None
    return TeamShare(sensor=sensor, mode=_text(a.get(f["mode"])), year=year, team=team, share=_whole(a.get(f["share"])) or 0,
                     note=_text(a.get(f["note"])), object_id=int(a[oid]) if is_number(a.get(oid)) else None)


def shares_of(rows: Iterable[dict], f: dict, problems: Optional[list] = None, oid: str = "OBJECTID") -> list[TeamShare]:
    """The shares of the table's rows; a team's second row of a quota-year is left out (said in `problems`)."""
    problems = problems if problems is not None else []
    out: list[TeamShare] = []
    seen: set = set()
    found = [s for s in (share_of(a, f, oid) for a in rows) if s is not None]
    for s in sorted(found, key=lambda s: s.object_id if s.object_id is not None else math.inf):
        key = (plain(s.sensor), plain(s.mode), s.year, team_key(s.team))
        if key in seen:
            problems.append(f"チームの配分「{s.sensor}（{s.mode or '全モード'}）{s.team}」の行が 2 つ以上（先の行を使用）")
            continue
        seen.add(key)
        out.append(s)
    return out


def load_shares(client: EsriClient, store: RequestStoreConfig, token: Optional[str], cancelled: Optional[Callable[[], bool]] = None,
                problems: Optional[list] = None, where: str = "1=1") -> list[TeamShare]:
    """The shares of a store's table ([] without one); EsriError when it cannot be read."""
    if not store.quota_shares:
        return []
    f = store.quota_share_fields
    _names, oid = _layer(client, store.quota_shares, token, "チームの配分の表", (f["sensor"], f["team"], f["yearStart"]))
    rows = client.query_all(store.quota_shares, where, token, geometry=False, limit=20000, cancelled=cancelled)
    return shares_of((r.get("attributes") or {} for r in rows), f, problems, oid)


def shares_text(shares: dict) -> str:
    """「第1班 130・第2班 170・第3班 60」 (the teams in the order given; 「配分なし」 for none)."""
    return "・".join(f"{t} {n}" for t, n in shares.items()) or "配分なし"


def save_shares(client: EsriClient, store: RequestStoreConfig, token: Optional[str], sensor: str, mode: str, year: date,
                changes: dict) -> int:
    """
    Writes a quota-year's shares: `changes` team → scenes (None: no share,
    its row deleted). The table is read again first: a team's row is
    updated (a second one deleted), else added. How many rows were changed;
    EsriError when some could not be saved.
    """
    if not store.quota_shares:
        raise ShareError("チームの配分の表なし（管理者に連絡: requestStores[].quotaShares）")
    if not changes:
        return 0
    f = store.quota_share_fields
    names, oid = _layer(client, store.quota_shares, token, "チームの配分の表", (f["sensor"], f["team"], f["yearStart"], f["share"]))
    where = f"{f['yearStart']} = {quote(year.isoformat())}"
    rows = client.query_all(store.quota_shares, where, token, geometry=False, limit=20000)
    mine: dict = {}
    for r in rows:
        a = r.get("attributes") or {}
        s = share_of(a, f, oid)
        if s is not None and s.of(sensor, mode, year) and s.object_id is not None:
            mine.setdefault(team_key(s.team), []).append(s)
    adds, updates, deletes = [], [], []
    for team, scenes in changes.items():
        old = sorted(mine.get(team_key(team), []), key=lambda s: s.object_id)
        if scenes is None:
            deletes += [s.object_id for s in old]
            continue
        if old:
            updates.append({"attributes": _only({oid: old[0].object_id, f["share"]: int(scenes), f["team"]: team[:255]}, names | {oid})})
            deletes += [s.object_id for s in old[1:]]
        else:
            adds.append({"attributes": _only({f["sensor"]: sensor[:255], f["mode"]: mode[:255] or None, f["yearStart"]: year.isoformat(),
                                              f["team"]: team[:255], f["share"]: int(scenes)}, names)})
    if not (adds or updates or deletes):
        return 0
    result = client.apply_edits(store.quota_shares, adds=adds, updates=updates, deletes=deletes, token=token)
    done = (sum(1 for r in result.add_results if r.get("success")) + sum(1 for r in result.update_results if r.get("success"))
            + sum(1 for r in result.delete_results if r.get("success")))
    wanted = len(adds) + len(updates) + len(deletes)
    if done < wanted:
        raise EsriError(f"チームの配分 {wanted - done} 件は保存不可", code="E305")
    return done


# --- The log ---------------------------------------------------------------------------------

@dataclass
class ShareLog:
    """One row of the log: shares set (SET, `shares` the teams' scenes) or moved (MOVE, `scenes` from one team to another)."""
    action: str
    sensor: str
    mode: str = ""
    year: Optional[date] = None
    from_team: str = ""
    to_team: str = ""
    scenes: Optional[int] = None
    shares: str = ""
    reason: str = ""
    actor: str = ""
    at: Optional[float] = None
    log_id: str = ""
    object_id: Optional[int] = None

    def of(self, sensor: str, mode: str, year: Optional[date]) -> bool:
        return plain(self.sensor) == plain(sensor) and plain(self.mode) == plain(mode) and (year is None or self.year == year)

    def text(self) -> str:
        """「第2班 → 第1班 20 枚（ASNARO-2 スポットライト）理由: 臨時の増加」, 「年の配分を設定（…）」."""
        label = f"{self.sensor}" + (f" {self.mode}" if self.mode else "")
        why = f"理由: {self.reason}" if self.reason else ""
        if self.action == SET:
            return f"年の配分を設定（{label} {self.shares or '配分なし'}）{why}"
        return f"{self.from_team or UNSHARED_WORD} → {self.to_team or UNSHARED_WORD} {self.scenes or 0} 枚（{label}）{why}"


def add_log(client: EsriClient, store: RequestStoreConfig, token: Optional[str], entries: Sequence[ShareLog]) -> int:
    """The actions added to the log (none without it); how many went in. EsriError when some could not be saved."""
    entries = [e for e in entries if e is not None]
    if not store.quota_log or not entries:
        return 0
    f = store.quota_log_fields
    names, _oid = _layer(client, store.quota_log, token, "配分の記録の表", (f["action"],))
    adds = [{"attributes": _only({
        f["id"]: e.log_id or str(uuid.uuid4()).upper(), f["sensor"]: e.sensor[:255] or None, f["mode"]: e.mode[:255] or None,
        f["yearStart"]: e.year.isoformat() if e.year else None, f["action"]: e.action, f["fromTeam"]: e.from_team[:255] or None,
        f["toTeam"]: e.to_team[:255] or None, f["scenes"]: e.scenes, f["shares"]: e.shares[:4000] or None,
        f["reason"]: e.reason[:REASON_MAX] or None, f["actor"]: e.actor[:255] or None, f["at"]: e.at}, names)} for e in entries]
    result = client.apply_edits(store.quota_log, adds=adds, token=token, key=f["id"])
    done = sum(1 for r in result.add_results if r.get("success"))
    if done < len(adds):
        raise EsriError(f"配分の記録 {len(adds) - done} 件は保存不可", code="E305")
    return done


def load_log(client: EsriClient, store: RequestStoreConfig, token: Optional[str], year: Optional[date] = None,
             cancelled: Optional[Callable[[], bool]] = None, most: int = LOG_MOST) -> list[ShareLog]:
    """The log (of one year's first day when given), the newest first ([] without a log)."""
    if not store.quota_log:
        return []
    f = store.quota_log_fields
    _layer(client, store.quota_log, token, "配分の記録の表", (f["action"],))
    where = f"{f['yearStart']} = {quote(year.isoformat())}" if year is not None else "1=1"
    rows = client.query_all(store.quota_log, where, token, geometry=False, limit=20000, cancelled=cancelled)
    out = []
    for row in rows:
        a = row.get("attributes") or {}
        at = a.get(f["at"])
        oid = a.get("OBJECTID")
        out.append(ShareLog(action=_text(a.get(f["action"])), sensor=_text(a.get(f["sensor"])), mode=_text(a.get(f["mode"])),
                            year=year_of(a.get(f["yearStart"])), from_team=_text(a.get(f["fromTeam"])), to_team=_text(a.get(f["toTeam"])),
                            scenes=_whole(a.get(f["scenes"])), shares=_text(a.get(f["shares"])), reason=_text(a.get(f["reason"])),
                            actor=_text(a.get(f["actor"])), at=float(at) if is_number(at) and not isinstance(at, bool) else None,
                            log_id=_text(a.get(f["id"])), object_id=int(oid) if is_number(oid) else None))
    # Newest first; rows of the same moment by the order they were added.
    order = sorted(range(len(out)), key=lambda i: (out[i].at or 0, out[i].object_id or 0, i), reverse=True)
    return [out[i] for i in order][:most]
