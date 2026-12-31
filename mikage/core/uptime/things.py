"""
稼働の確認 of what is not a service: the image catalogs' last registration and the image folders (画像の取り込み), the scheduled
tools' 最後の実行 (定期処理), the satellites' TLE and the cloud forecast file (軌道・予報). Read only.
"""
from __future__ import annotations

import glob
import math
import ntpath
import os
import re
import shutil
import statistics
import threading
from typing import Any, Callable, Mapping, Optional, Sequence

from ..esri import EsriClient, EsriError
from ..job_runs import FOLDER as RUNS, read_json
from ..sql import timestamp
from ..time_display import text as shown_time
from ..time_text import parse_time
from ..util import is_number, time_of
from .keys import JOBS, UptimeSettings, WatchedFolder
from .servers import FAILS, place_of
from .states import DAY, HOUR, MINUTE, NONE, NOTE, OK, STOP, Item, Seen, ago, lasted, of

#: The registrations of these days are looked at for 上限の目安; of fewer days in a catalog of more than MOST_DATES.
GAP_DAYS, LEAST_GAP_DAYS = 30, 7
MOST_DATES = 20_000
#: How long a folder is waited for (s): Windows holds a call to a server that is not there for a minute or more.
FOLDER_WAIT = 25
#: A tool that has not run for this many of its intervals has stopped (never sooner than LEAST_IDLE).
MISSED = 3
LEAST_IDLE = 10 * MINUTE
#: The failures in a row 注意 is said after.
FAILED_RUNS = 3
#: A tool not run for this long is no longer registered (one whose interval is not known yet: a trial by hand).
RETIRED, TRIAL = 30 * DAY, 7 * DAY
JOB_AFFECTS = {
    "scheduled_follow": "撮像済み・未撮像の判定と、撮像依頼の完了が停止", "scheduled_tickets": "繰り返しのチケット、期限と動きなしの自動化、通知のメールが停止",
    "import_observations": "他の判読システムの観測記録が取り込まれない",
}


def clock(ms: float, now: float) -> str:
    """A time on the screen and in a mail: `08:40` of today, else `12-29 21:10`."""
    return shown_time(ms, "%H:%M" if shown_time(ms, "%Y%m%d") == shown_time(now, "%Y%m%d") else "%m-%d %H:%M")


# ---------------------------------------------------------------- 画像カタログの最後の登録

def _date_of(value: Any) -> float:
    if is_number(value):
        return float(value)
    t = time_of(value)
    return t if math.isfinite(t) else float(parse_time(value) or math.nan)


def registered_field(catalog: Any) -> str:
    """The attribute that says when an image came in (the system's own time before the one written)."""
    return catalog.fields.get("systemRegistered") or catalog.fields.get("registered") or ""


def last_registered(client: EsriClient, catalog: Any, name: str) -> float:
    """The newest registration of a catalog (ms; NaN when it has none that reads as a time)."""
    where = f"{name} IS NOT NULL" + (f" AND ({catalog.where})" if catalog.where else "")
    answer = client.ask(f"{catalog.url}/query", {"where": where, "outFields": name, "returnGeometry": "false",
                                                 "orderByFields": f"{name} DESC", "resultRecordCount": "1"})
    rows = [f.get("attributes") or {} for f in answer.get("features") or [] if isinstance(f, dict)]
    return max((t for t in (_date_of(r.get(name)) for r in rows) if math.isfinite(t)), default=math.nan)


def usual_gap(times: Sequence[float]) -> float:
    """The longest there was nothing between two registrations (ms; 0 with fewer than two)."""
    ordered = sorted(times)
    return max((b - a for a, b in zip(ordered, ordered[1:])), default=0)


def gap_of(client: EsriClient, catalog: Any, name: str, last: float, cancelled: Callable[[], bool]) -> dict[str, float]:
    """上限の目安: the longest gap of the last GAP_DAYS (hours), and a limit a little above it; {} for a time kept as text."""
    if client.layer(catalog.url).field_types.get(name) != "esriFieldTypeDate":
        return {}

    def where(days: float) -> str:
        return f"{name} >= {timestamp(last - days * DAY)}" + (f" AND ({catalog.where})" if catalog.where else "")

    count = client.count(catalog.url, where(GAP_DAYS))
    days = GAP_DAYS if count <= MOST_DATES else max(LEAST_GAP_DAYS, GAP_DAYS * MOST_DATES / count)
    rows = client.query_all(catalog.url, where(days), out_fields=name, geometry=False, limit=MOST_DATES * 5, cut=True, cancelled=cancelled)
    times = [t for t in (_date_of((r.get("attributes") or {}).get(name)) for r in rows) if math.isfinite(t)]
    gap = usual_gap(times) / HOUR
    return {"gapHours": round(gap, 1), "guideHours": math.ceil(gap * 1.2), "days": round(days)} if gap > 0 else {}


def check_catalogs(client: EsriClient, config: Any, settings: UptimeSettings, now: int, before: Mapping[str, Item], daily: bool,
                   down: Callable[[str], bool], cancelled: Callable[[], bool] = lambda: False) -> tuple[list[Seen], set[str]]:
    """The catalogs' last registration, and the 対象 kept as they were (their server does not answer: that is said once)."""
    out, kept = [], set()
    for catalog in config.image_catalogs:
        name = registered_field(catalog)
        if not name:
            continue
        key = f"catalog:{catalog.label}"
        if down(catalog.url) or cancelled():
            kept.add(key)
            continue
        extra = dict((before.get(key) or {}).get("extra") or {})
        try:
            last = last_registered(client, catalog, name)
            if daily and math.isfinite(last):
                extra = gap_of(client, catalog, name, last, cancelled) or extra
        except EsriError:
            kept.add(key)
            continue
        out.append(_catalog_seen(key, catalog, settings, last, extra, now))
    return out, kept


def _catalog_seen(key: str, catalog: Any, settings: UptimeSettings, last: float, extra: dict[str, Any], now: int) -> Seen:
    limit = settings.image_hours.get(catalog.label)
    what: dict[str, Any] = {"id": key, "group": "images", "name": catalog.label, "place": place_of(catalog.url), "extra": extra}
    if not math.isfinite(last):
        return Seen(level=NONE, value="登録日時のある画像なし", **what)
    age = max(0.0, now - last)
    guide = f"上限 {limit:g} 時間" if limit else f"上限の目安 {extra['guideHours']} 時間" if extra.get("guideHours") else "上限は未設定"
    value = f"最後の登録 {clock(last, now)}（{ago(age)}・{guide}）"
    if not limit or age <= limit * HOUR:
        return Seen(level=OK if limit else NONE, value=value, **what)
    return Seen(level=NOTE, value=value, title=f"{of(catalog.label)}登録が上限を超過", why=f"最後の登録は {clock(last, now)}。{limit:g} 時間を超えて新しい登録がない",
                affects="新しい画像が画像カタログと新着画像に表示されない", hints="画像を登録する処理が動作しているか。その時間に撮像がなかっただけの場合は、設定の uptime.imageHours を延ばす",
                **what)


# ---------------------------------------------------------------- 画像フォルダ

def folders_of(config: Any, settings: UptimeSettings) -> list[WatchedFolder]:
    """`imageFolders`, else the shares (`\\\\\\\\server\\\\share`) `pathMappings` leads to."""
    if settings.folders:
        return list(settings.folders)
    out: dict[str, WatchedFolder] = {}
    for m in config.path_mappings:
        path = re.split(r"\$", getattr(m, "to", None) or getattr(m, "prefix", ""), maxsplit=1)[0].replace("/", "\\")
        share = ntpath.splitdrive(path)[0]
        if share.startswith("\\\\") and share.count("\\") >= 3:
            out.setdefault(share.lower(), WatchedFolder(share, share))
    return list(out.values())


def in_time(ask: Callable[[], Any], seconds: float = FOLDER_WAIT) -> Any:
    """What `ask` answers; TimeoutError when it takes longer (it is left to end by itself)."""
    answer: list[Any] = []
    failed: list[BaseException] = []

    def run() -> None:
        try:
            answer.append(ask())
        except BaseException as error:  # noqa: BLE001 (raised again below)
            failed.append(error)

    thread = threading.Thread(target=run, name="MIKAGE folder", daemon=True)
    thread.start()
    thread.join(seconds)
    if failed:
        raise failed[0]
    if not answer:
        raise TimeoutError(f"{seconds:g} 秒待っても応答なし")
    return answer[0]


def _look_into(path: str) -> tuple[int, int]:
    with os.scandir(path) as entries:
        next(iter(entries), None)
    usage = shutil.disk_usage(path)
    return usage.free, usage.total


def _bytes_text(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.0f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def _host_of_path(path: str) -> str:
    m = re.match(r"^[\\/]{2}([^\\/]+)", path)
    return m.group(1).lower() if m else ""


def check_folders(folders: Sequence[WatchedFolder], settings: UptimeSettings) -> list[Seen]:
    out = []
    for f in folders:
        name = "画像フォルダ" if len(folders) == 1 and f.label == f.path else f"画像フォルダ（{f.label}）"
        out.append(_folder_seen(f"folder:{f.path.lower()}", "images", name, f.path, settings.free_percent,
                                "この場所の画像の読み込みに失敗", "ファイルサーバーが動作しているか。このタスクのアカウントで開けるか"))
    return out


def check_results_folder(settings: UptimeSettings) -> Seen:
    return _folder_seen("results", "jobs", "結果の共有フォルダ", settings.folder, 0, "「稼働状況」が更新されず、定期処理の最後の実行も不明",
                        "ファイルサーバーが動作しているか。このタスクのアカウントに書き込みの権限があるか")


def _folder_seen(key: str, group: str, name: str, path: str, least_free: float, affects: str, hints: str) -> Seen:
    what: dict[str, Any] = {"id": key, "group": group, "name": name, "place": _host_of_path(path)}
    try:
        free, total = in_time(lambda: _look_into(path))
    except (OSError, TimeoutError) as error:
        why = getattr(error, "strerror", None) or str(error) or type(error).__name__
        return Seen(level=STOP, value="接続不可", needs=FAILS, title=f"{name}に接続不可", why=f"{path}: {why}", affects=affects, hints=f"{path}。{hints}", **what)
    percent = free / total * 100 if total else 100.0
    value = f"接続可・空き {percent:.0f}%（{_bytes_text(free)}）"
    if percent >= least_free:
        return Seen(level=OK, value=value, **what)
    return Seen(level=NOTE, value=value, title=f"{name}の空きが少ない", why=f"空き {percent:.1f}%（{least_free:g}% 未満で通知）", affects="空き容量がなくなると画像の取り込みが停止",
                hints=f"{path} の不要なファイルを整理するか、容量を増やす", **what)


# ---------------------------------------------------------------- 定期処理の最後の実行

def interval_of(starts: Sequence[float]) -> float:
    """How often a tool runs (ms), from its last starts; 0 while there are too few to tell."""
    gaps = [b - a for a, b in zip(starts, starts[1:]) if b > a]
    return float(statistics.median(gaps)) if len(gaps) >= 3 else 0.0


def check_jobs(folder: str, settings: UptimeSettings, now: int) -> Optional[list[Seen]]:
    """The scheduled tools by their files; None when the shared folder cannot be read (they are kept as they were)."""
    try:
        paths = in_time(lambda: [*glob.glob(os.path.join(glob.escape(folder), RUNS, "*.json"))] if os.path.isdir(folder) else None)
    except (OSError, TimeoutError):
        return None
    if paths is None:
        return None
    runs = [r for r in (read_json(p) for p in sorted(paths)) if r is not None and r.get("tool") in JOBS and is_number(r.get("startedAt"))]
    runs = [r for r in runs if settings.job_minutes.get(r["tool"]) != 0]
    out = []
    for tool, name in JOBS.items():
        mine = [r for r in runs if r["tool"] == tool]
        seen = [s for s in (_job_seen(r, name if len(mine) == 1 else f"{name}（{r.get('pc')}）", settings, now) for r in mine) if s is not None]
        out += seen
        if not seen and settings.job_minutes.get(tool):
            out.append(Seen(f"job:{tool}", "jobs", name, NOTE, "実行の記録なし", title=f"{name}の実行の記録なし", affects=JOB_AFFECTS[tool],
                            why="設定に間隔（uptime.jobMinutes）があるが、実行の記録が届いていない", hints="タスクを登録した PC の MIKAGE が新しいか。タスクのアカウントが結果の共有フォルダに書き込めるか"))
    return out


def _job_seen(run: Mapping[str, Any], name: str, settings: UptimeSettings, now: int) -> Optional[Seen]:
    tool, pc = run["tool"], str(run.get("pc") or "?")
    started, ended = float(run["startedAt"]), float(run.get("endedAt") or 0)
    every = settings.job_minutes.get(tool, 0) * MINUTE or interval_of([t for t in run.get("starts") or [] if is_number(t)])
    running = bool(run.get("running"))
    # (While it runs it may take as long as its --time-limit.)
    last = started + float(run.get("limitMinutes") or 0) * MINUTE if running else max(started, ended)
    idle = now - last
    if idle > (RETIRED if every else TRIAL):
        return None
    said = "・実行中" if running else ""
    what: dict[str, Any] = {"id": f"job:{tool}:{pc}", "group": "jobs", "name": name, "place": f"PC {pc}", "log": str(run.get("last") or ""),
                            "affects": JOB_AFFECTS.get(tool, "")}
    often = f"{lasted(every)}おき" if every else "間隔は 4 回目の実行から算出"
    value = f"最後の実行 {clock(started, now)}（{often}{said}）"
    where = f"登録した PC（{pc}）が動作しているか。タスク スケジューラの「前回の実行結果」と、ログ {run.get('log') or ''}"
    if every and idle > max(MISSED * every, LEAST_IDLE):
        return Seen(level=STOP, value=value, title=f"{name}が停止中", why=f"最後の実行は {clock(started, now)}。{lasted(every)}おきの登録なのに、"
                    f"{lasted(max(MISSED * every, LEAST_IDLE))}を過ぎても次の実行なし", hints=where, **what)
    failures = int(run.get("failures") or 0)
    if failures >= FAILED_RUNS:
        return Seen(level=NOTE, value=f"{value}・失敗が {failures} 回連続", title=f"{name}の失敗が継続",
                    why=f"直近 {failures} 回の実行が連続して失敗（終了コード {run.get('code')}）", hints=where, **{**what, "log": str(run.get("failed") or run.get("last") or "")})
    return Seen(level=OK if every else NONE, value=value, **what)


# ---------------------------------------------------------------- 軌道・予報

def check_satellites(client: EsriClient, config: Any, settings: UptimeSettings, now: int, down: Callable[[str], bool]) -> tuple[list[Seen], set[str]]:
    from ..plan.api import SAMPLE_SOURCE, load_satellites, tle_age_days

    out, kept = [], set()
    catalogs = config.satellite_catalogs
    for catalog in catalogs:
        key = f"tle:{catalog.label}"
        try:
            if down(catalog.url):
                raise EsriError("サーバーの応答なし")
            satellites, _problems = load_satellites(client, catalog)
        except EsriError:
            kept.add(key)
            continue
        ages = {s.name: abs(tle_age_days(s, now)) for s in satellites if s.source != SAMPLE_SOURCE}
        old = sorted((n for n, a in ages.items() if a == a and a >= settings.tle_days), key=lambda n: -ages[n])
        name = "衛星の TLE" if len(catalogs) == 1 else f"衛星の TLE（{catalog.label}）"
        what: dict[str, Any] = {"id": key, "group": "orbit", "name": name, "place": place_of(catalog.url), "daily": True}
        if not old:
            out.append(Seen(level=OK if ages else NONE, value=f"{len(ages)} 機とも {settings.tle_days:g} 日未満" if ages else "TLE のある衛星なし", **what))
            continue
        out.append(Seen(level=NOTE, value=f"{settings.tle_days:g} 日以上前の衛星 {len(old)} 機（全 {len(ages)} 機）", title=f"TLE が古い衛星 {len(old)} 機",
                        why="、".join(f"{n}（{ages[n]:.0f} 日前）" for n in old[:8]) + (" ほか" if len(old) > 8 else ""),
                        affects="撮像の時刻と範囲の予測に誤差が発生", hints="衛星カタログの TLE を更新する", **what))
    return out, kept


def check_forecast(config: Any, settings: UptimeSettings, now: int) -> Optional[Seen]:
    """The cloud forecast file's initial time; None when the clouds are asked of a service."""
    cloud = config.cloud_forecast
    if cloud is None or not cloud.local:
        return None
    from ..plan.api import forecast_file

    what: dict[str, Any] = {"id": "forecast", "group": "orbit", "name": "雲量予報ファイル", "daily": True, "affects": "撮像計画と雲量の表示が古い予報になる",
                            "hints": f"{cloud.file or cloud.folder} に新しい予報（gfs_tcdc_….tif）を保存する処理が動作しているか"}
    try:
        path = in_time(lambda: forecast_file(cloud))
        issued = in_time(lambda: _issued(path))
    except Exception as error:  # noqa: BLE001 (the file cannot be read: what is said of it)
        return Seen(level=NOTE, value="読み込み不可", title="雲量予報ファイルは読み込み不可", why=str(error), **what)
    old = now - issued >= settings.cloud_hours * HOUR
    return Seen(level=NOTE if old else OK, value=f"初期時刻 {clock(issued, now)}（{ago(max(0, now - issued))}）", title="雲量予報が古い" if old else "",
                why=f"初期時刻から {lasted(now - issued)}（{settings.cloud_hours:g} 時間以上で通知）" if old else "", **what)


def _issued(path: str) -> float:
    """A forecast file's initial time (ms): as it says, by its name, else when it was written."""
    from ..plan.api import read_grid

    try:
        issued = read_grid(path).issued
    except ImportError:  # (a Python without GDAL)
        m = re.search(r"(\d{4})(\d{2})(\d{2})(\d{2})\.tiff?$", path, re.IGNORECASE)
        issued = time_of(f"{m[1]}-{m[2]}-{m[3]}T{m[4]}:00:00Z") if m else math.nan
    return issued if math.isfinite(issued) else os.path.getmtime(path) * 1000


__all__ = ["check_catalogs", "check_folders", "check_forecast", "check_jobs", "check_results_folder", "check_satellites", "clock", "folders_of",
           "gap_of", "in_time", "interval_of", "usual_gap"]
