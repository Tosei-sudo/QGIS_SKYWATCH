"""
How far each server's clock is from this computer's (ログ分析, tsudo 2026-12-24: 「アークサーバーのログも時間的整合と
引っ張る感じで」): the lines of the 監査ログ (core/audit.py) carry this computer's time, those of ArcGIS Server's logs the
server's; put side by side they must be told in the same time.

Nothing is asked for it: every answer of a server says when it was made (HTTP's `Date` header, whole seconds). An
answer dated D, asked at `sent` and received at `got` (this computer's clock), was made between the two, so

    D − got ≤ server − here < D + 1 − sent

and each answer narrows the range: after a few requests it is well under a second wide. A range the next answer
does not meet means that a clock was set meanwhile: it starts again from that answer.

The `Date` is the clock of the machine that answers (the Web Adaptor's web server, a proxy's): the same as ArcGIS
Server's where both follow the domain's time, as machines of an Active Directory do.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any, Optional
from urllib.parse import urlsplit

#: An answer that took longer than this (s) says too little.
MAX_WAIT = 30.0


@dataclass(frozen=True)
class Offset:
    """The server's clock less this computer's (s): within ±`within` of `seconds`; from `answers` answers."""
    seconds: float
    within: float
    answers: int


_ranges: dict[str, tuple[float, float, int]] = {}
_lock = threading.Lock()


def host_of(url: str) -> str:
    try:
        return (urlsplit(str(url or "")).hostname or "").lower()
    except ValueError:
        return ""


def note(url: str, date: Any, sent: float, got: float) -> None:
    """An answer of `url`'s server: its `Date` header, when it was asked and received (time.time())."""
    host = host_of(url)
    if not host or not date or not 0 <= got - sent <= MAX_WAIT:
        return
    try:
        made = parsedate_to_datetime(date.decode("latin-1") if isinstance(date, (bytes, bytearray)) else str(date)).timestamp()
    except (TypeError, ValueError, IndexError, OverflowError):
        return
    low, high = made - got, made + 1.0 - sent
    with _lock:
        kept = _ranges.get(host)
        if kept is not None and max(low, kept[0]) < min(high, kept[1]):
            _ranges[host] = (max(low, kept[0]), min(high, kept[1]), kept[2] + 1)
        else:
            _ranges[host] = (low, high, 1)


def offset(url_or_host: str) -> Optional[Offset]:
    """The offset of a server's clock (its URL or host name); None when it has not answered yet."""
    host = host_of(url_or_host) or str(url_or_host or "").lower()
    with _lock:
        kept = _ranges.get(host)
    if kept is None:
        return None
    low, high, answers = kept
    return Offset((low + high) / 2, (high - low) / 2, answers)


def offsets() -> dict[str, Offset]:
    """Every server's, by host name."""
    with _lock:
        hosts = list(_ranges)
    return {h: o for h in hosts if (o := offset(h)) is not None}


def forget() -> None:
    with _lock:
        _ranges.clear()
