"""
The settings file's `uptime` (稼働の確認): the shared folder the results are kept in, and from what on something is told.

    "uptime": { "folder": "\\\\\\\\fileserver\\\\gis\\\\mikage\\\\uptime" }

Only `folder` is needed. The watching itself is scheduled_watch.py's, on one PC (core/uptime/watch_job.py); the page only
reads the folder.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Sequence

from ..notice_mail import is_address
from ..setting import setting
from ..util import clock_minutes, is_number, is_record

#: The tools whose 最後の実行 is looked at, by their names on the screen (`jobMinutes` names them).
JOBS = {"scheduled_follow": "定期照合", "scheduled_tickets": "チケットの定期処理", "import_observations": "観測記録の取り込み"}
#: The numbers: (key, attribute, the least).
NUMBERS = (
    ("keepDays", "keep_days", 7), ("slowSeconds", "slow_seconds", 1), ("certificateDays", "certificate_days", 1),
    ("freePercent", "free_percent", 0), ("tleDays", "tle_days", 1), ("cloudHours", "cloud_hours", 1),
)
KEYS = ("folder", "summaryAt", *(k for k, _a, _least in NUMBERS), "imageHours", "imageFolders", "jobMinutes", "mailTo")


@dataclass(frozen=True)
class WatchedFolder:
    """An entry of `imageFolders`."""
    path: str
    label: str


@dataclass(frozen=True)
class UptimeSettings:
    """`uptime`."""
    #: The shared folder of the results (written by the watching PC and the scheduled tools, read by the page).
    folder: str
    #: `summaryAt`: 朝のまとめ's time of day (minutes, 日本時間), on weekdays.
    summary_at: int = 8 * 60
    #: How long the results are kept (days).
    keep_days: float = 90
    #: An answer slower than this (s) is 注意.
    slow_seconds: float = 10
    #: 注意 when a server's certificate ends within this (days).
    certificate_days: float = 30
    #: 注意 when a folder has less than this free (%).
    free_percent: float = 10
    #: 注意 when a satellite's TLE (days), or the cloud forecast (hours), is older.
    tle_days: float = 14
    cloud_hours: float = 24
    #: `imageHours`: an image catalog (`label`) → 注意 when nothing was registered for this long (hours).
    image_hours: Mapping[str, float] = field(default_factory=dict)
    #: `imageFolders`; none: the network folders of `pathMappings`.
    folders: tuple[WatchedFolder, ...] = ()
    #: `jobMinutes`: a tool (JOBS) → how often it is registered to run (minutes; 0: not looked at); left out: as it has run.
    job_minutes: Mapping[str, float] = field(default_factory=dict)
    #: `mailTo`: who is told; none: `notices.mail.groupAddress` (開発者グループ).
    mail_to: tuple[str, ...] = ()


def _positive(value: Any, least: float = 0) -> bool:
    return is_number(value) and value >= least


def _numbers_by_name(value: Any, at: str, what: str, problems: list[str], least: float = 0) -> dict[str, float]:
    """`{ "<name>": <number> }`; what is not one left out (said)."""
    if value is None:
        return {}
    if not is_record(value):
        problems.append(f"{at} は {{ {what} }} の形で指定")
        return {}
    out = {}
    for name, number in value.items():
        if _positive(number, least):
            out[str(name)] = float(number)
        else:
            problems.append(f"{at}.{name} は {least:g} 以上の数で指定")
    return out


def _folders(value: Any, problems: list[str]) -> tuple[WatchedFolder, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        problems.append("uptime.imageFolders はフォルダの配列で指定")
        return ()
    out = []
    for i, entry in enumerate(value):
        path = entry if isinstance(entry, str) else entry.get("path") if is_record(entry) else None
        if not isinstance(path, str) or not path.strip():
            problems.append(f'uptime.imageFolders[{i}] はフォルダのパスか {{ "path", "label" }} で指定')
            continue
        label = entry.get("label") if is_record(entry) else None
        out.append(WatchedFolder(path.strip(), label.strip() if isinstance(label, str) and label.strip() else path.strip()))
    return tuple(out)


def _mail_to(value: Any, problems: list[str]) -> tuple[str, ...]:
    if value is None:
        return ()
    given = [value] if isinstance(value, str) else value
    if not isinstance(given, list) or not given or not all(isinstance(a, str) and is_address(a.strip()) for a in given):
        problems.append("uptime.mailTo はメールアドレス（1 つか配列）で指定")
        return ()
    return tuple(dict.fromkeys(a.strip() for a in given))


def _summary_at(value: Any, problems: list[str]) -> int:
    if value is None:
        return UptimeSettings.summary_at
    at = clock_minutes(value) if isinstance(value, str) else None
    if at is None or at >= 24 * 60:
        problems.append('uptime.summaryAt は時刻（"08:00"、日本時間）で指定')
        return UptimeSettings.summary_at
    return at


def uptime_settings_of(value: Any, problems: list[str]) -> Optional[UptimeSettings]:
    """`uptime`: the shared folder, or `{ "folder", … }`; None when there is no folder (said in `problems`)."""
    entry = {"folder": value} if isinstance(value, str) else value
    if not is_record(entry):
        problems.append('uptime は結果を保存する共有フォルダのパスか { "folder", … } で指定')
        return None
    for k in entry:
        if k not in KEYS:
            problems.append(f"uptime.{k} は使用不可のキー（{'・'.join(KEYS)}）")
    folder = entry.get("folder")
    if not isinstance(folder, str) or not folder.strip() or re.match(r"^[a-z][a-z0-9+.-]+://", folder.strip(), re.IGNORECASE):
        problems.append("uptime.folder に結果を保存する共有フォルダのパスを指定")
        return None
    numbers = {}
    for key, attr, least in NUMBERS:
        given = entry.get(key)
        if given is None:
            continue
        if _positive(given, least):
            numbers[attr] = float(given)
        else:
            problems.append(f"uptime.{key} は {least} 以上の数で指定")
    jobs = _numbers_by_name(entry.get("jobMinutes"), "uptime.jobMinutes", '"ツールの名前": 分', problems)
    for name in [n for n in jobs if n not in JOBS]:
        problems.append(f"uptime.jobMinutes.{name} は不明なツール（{'・'.join(JOBS)}）")
        del jobs[name]
    return UptimeSettings(
        folder.strip(), _summary_at(entry.get("summaryAt"), problems), **numbers,
        image_hours=_numbers_by_name(entry.get("imageHours"), "uptime.imageHours", '"画像カタログの label": 時間', problems, 1),
        folders=_folders(entry.get("imageFolders"), problems), job_minutes=jobs, mail_to=_mail_to(entry.get("mailTo"), problems))


class UptimeKeys:
    #: `uptime`: 稼働の確認's shared folder and limits (core/uptime/keys.py); None: no record of the runs, no 「稼働状況」.
    uptime: Optional[UptimeSettings] = setting("uptime", uptime_settings_of)


def uptime_problems(settings: Optional[UptimeSettings], catalogs: Sequence[Any]) -> list[str]:
    """`uptime.imageHours` of a catalog there is none of: its limit would never be looked at."""
    labels = {c.label for c in catalogs}
    return [f"uptime.imageHours の「{name}」は imageCatalogs にない label" for name in (settings.image_hours if settings else ()) if name not in labels]


__all__ = ["JOBS", "UptimeKeys", "UptimeSettings", "WatchedFolder", "uptime_problems", "uptime_settings_of"]
