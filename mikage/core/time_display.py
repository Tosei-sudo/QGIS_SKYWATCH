"""
時刻の表示（tsudo 2026-12-15「時間表示を、日本時間とUTCで個人で切り替えられるようにしたいな」、範囲は「画面と入力欄
すべて」）: the zone every screen shows a time in, and reads a time typed in a box in — 日本時間 (Asia/Tokyo, the
default; no longer the PC's own clock) or UTC, chosen by the person in 「担当と個人設定…」 (qgis_io/settings.py
`time_zone_choice`). In UTC a time ends 「 UTC」 (`2026-12-15 01:23:45 UTC`) so that a picture of a screen or a copied
text says which it is; 日本時間 has no mark (as before). A day alone (`2026-12-15`) has none either.

Not by this: what is written to files and servers (Esri's dates, CSV, 撮像計画ファイル, 通報の書式, logs), the rules
that are 日本時間 (撮像依頼の時間帯, the day of a daily plan or an order file), the screens that say UTC (影, 雲量の
予報), and QGIS's own tables. The image catalog shows seconds, the other screens minutes (`SECONDS`, `MINUTES`).

Screens get their text from `text` (an instant: ms since the epoch, a datetime or ISO text) and read typed parts with
`ms_at`; `on_change` tells them the choice changed (ui/time_edit.py redraws the time boxes).
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Any, Callable, Optional, Union

from .util import time_of

#: 日本時間 (no summer time: a fixed offset).
JST = timezone(timedelta(hours=9), "JST")
#: The choices (setting value, name on the screen); the first is the default.
CHOICES = (("jst", "日本時間"), ("utc", "UTC"))
#: A date and time to the minute (every screen) and to the second (the image catalog).
MINUTES = "%Y-%m-%d %H:%M"
SECONDS = "%Y-%m-%d %H:%M:%S"
DAY = "%Y-%m-%d"
#: The years a typed time may be in (as core/time_text.py).
MIN_YEAR, MAX_YEAR = 1900, 2200

_utc = False
_listeners: list[Callable[[], None]] = []


def choose(name: str) -> None:
    """Shows and reads times in `name` (`jst` or `utc`; anything else is 日本時間), telling the screens when it changes."""
    global _utc
    utc = name == "utc"
    if utc == _utc:
        return
    _utc = utc
    for listener in list(_listeners):
        try:
            listener()
        except Exception:  # noqa: BLE001 (a screen gone or failing: the others still told)
            pass


def choice() -> str:
    return "utc" if _utc else "jst"


def is_utc() -> bool:
    return _utc


def zone() -> tzinfo:
    """The zone times are shown and read in."""
    return timezone.utc if _utc else JST


def zone_name() -> str:
    """「日本時間」 or 「UTC」 (as the choices say)."""
    return "UTC" if _utc else "日本時間"


def mark() -> str:
    """What follows a time on the screen: 「 UTC」 in UTC, nothing in 日本時間."""
    return " UTC" if _utc else ""


def zone_note() -> str:
    """After a time that used to say so: 「（日本時間）」 in 日本時間 (UTC has its mark already)."""
    return "" if _utc else "（日本時間）"


def on_change(listener: Callable[[], None]) -> None:
    """`listener()` after the person chose another zone."""
    if listener not in _listeners:
        _listeners.append(listener)


def forget(listener: Callable[[], None]) -> None:
    if listener in _listeners:
        _listeners.remove(listener)


def at(value: Any) -> Optional[datetime]:
    """
    An instant in the zone (an aware datetime): `value` ms since the epoch, a datetime (one without a zone is the PC's
    clock, as `datetime.fromtimestamp` makes it), or ISO text (core.util.time_of: without a zone, UTC). None when it is
    not one.
    """
    if value is None or value == "" or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        d = value if value.tzinfo is not None else value.astimezone()
        return d.astimezone(zone())
    t = time_of(value)
    if not math.isfinite(t):
        return None
    try:
        return datetime.fromtimestamp(t / 1000, timezone.utc).astimezone(zone())
    except (OverflowError, OSError, ValueError):
        return None


def text(value: Any, fmt: str = MINUTES) -> str:
    """
    An instant on the screen: `fmt` in the zone, 「 UTC」 after it in UTC when it has a time of day. '' for none; text
    that is not a time as it is.
    """
    if value is None or value == "":
        return ""
    d = at(value)
    if d is None:
        return str(value) if isinstance(value, str) else ""
    out = d.strftime(fmt)
    return out + mark() if "%H" in fmt or "%M" in fmt else out


def value_text(value: Any) -> Optional[str]:
    """
    An instant as a value to compare, not to read (データ分析's SQL: `2026-12-15 10:23:45`, the zone's clock without
    its mark, so that `ACQ >= '2026-12-15'` works); None when it is not one.
    """
    d = at(value)
    return d.strftime(SECONDS) if d is not None else None


def seconds(value: Any) -> str:
    """To the second (the image catalog)."""
    return text(value, SECONDS)


def day_text(value: Any) -> str:
    """The day of an instant in the zone (`2026-12-15`, no mark)."""
    return text(value, DAY)


def now() -> datetime:
    """Now in the zone."""
    return datetime.now(zone())


def today() -> date:
    """Today in the zone (the first day of a period typed or offered)."""
    return now().date()


def now_text(fmt: str = MINUTES) -> str:
    return text(datetime.now(timezone.utc), fmt)


def ms_at(y: int, mo: int = 1, d: int = 1, h: int = 0, mi: int = 0, s: int = 0, ms: int = 0) -> Optional[int]:
    """ms since the epoch of a time typed in the zone (24:00 is the next day's 0:00); None when it is not a time."""
    if y < MIN_YEAR or y > MAX_YEAR or not 1 <= mo <= 12 or not 1 <= d <= 31 or not 0 <= h <= 24 or not 0 <= mi <= 59 \
            or not 0 <= s <= 60:
        return None
    try:
        base = datetime(y, mo, d, tzinfo=zone())
    except ValueError:
        # 2024-02-31 is not a day.
        return None
    t = base + timedelta(hours=h, minutes=mi, seconds=s, milliseconds=ms)
    return int(round(t.timestamp() * 1000))


def day_ms(day: Union[date, str]) -> Optional[int]:
    """The start of a day (a date or `yyyy-mm-dd`) in the zone; None when it is not one."""
    if isinstance(day, str):
        try:
            day = date.fromisoformat(day.strip()[:10])
        except ValueError:
            return None
    return ms_at(day.year, day.month, day.day)


def wall_clock(ms: float) -> Optional[datetime]:
    """The zone's clock at `ms` without its zone (the fields a time box shows), None when not a time."""
    d = at(ms)
    return d.replace(tzinfo=None) if d is not None else None


__all__ = ["at", "choice", "CHOICES", "choose", "DAY", "day_ms", "day_text", "forget", "is_utc", "JST", "mark",
    "MINUTES", "ms_at", "now", "now_text", "on_change", "SECONDS", "seconds", "text", "today", "value_text",
    "wall_clock", "zone", "zone_name", "zone_note"]
