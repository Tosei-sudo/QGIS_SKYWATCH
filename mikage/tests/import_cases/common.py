"""What the import cases share: choices made from a seed, an answer written out, and its mark."""
from __future__ import annotations

import dataclasses
import hashlib
import itertools
import json
import math
import random
import re
import secrets
import time
import uuid
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Callable, Iterable, Iterator, Optional, Sequence
from unittest import mock

from mikage.core import audit, edit_stamp, name_links

#: Ids made while importing (a record's, a thing's, an info's): another each time.
_MADE = re.compile(r"OBJ-[0-9A-HJKMNP-TV-Z]{10}|REF-\d{8}-\d{6}-[0-9a-f]{4}|"
                   r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")


class Draw:
    """Choices made from a seed. Of `random` only `random()` is used: the one kept the same in every version of Python."""

    def __init__(self, name: str, seed: int):
        self._random = random.Random(int.from_bytes(hashlib.sha256(f"{name}:{seed}".encode()).digest()[:8], "big"))

    def number(self, low: int, high: int) -> int:
        """A whole number, `low` and `high` too."""
        return low + int(self._random.random() * (high - low + 1))

    def chance(self, share: float) -> bool:
        return self._random.random() < share

    def one(self, items: Sequence[Any]) -> Any:
        return items[self.number(0, len(items) - 1)]

    def maybe(self, share: float, items: Sequence[Any], other: Any = "") -> Any:
        """One of the items in `share` of the cases, else `other`."""
        return self.one(items) if self.chance(share) else other

    def some(self, items: Iterable[Any], share: float) -> list[Any]:
        """Each item in `share` of the cases, in their order."""
        return [x for x in items if self.chance(share)]

    def mixed(self, items: Iterable[Any]) -> list[Any]:
        """The items in another order."""
        rest, out = list(items), []
        while rest:
            out.append(rest.pop(self.number(0, len(rest) - 1)))
        return out


def plain(value: Any) -> Any:
    """
    A value as JSON holds it. A dataclass by its attributes' names, those at their defaults left out: one added
    later changes no answer until it says something. Numbers to 10 digits (a circle's corners differ in the last
    ones from one PC to another).
    """
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        out = {}
        for f in sorted(dataclasses.fields(value), key=lambda f: f.name):
            v = getattr(value, f.name)
            default = f.default_factory() if f.default_factory is not dataclasses.MISSING else f.default
            if default is dataclasses.MISSING or type(v) is not type(default) or v != default:
                out[f.name] = plain(v)
        return out
    if isinstance(value, dict):
        return {k if isinstance(k, str) else json.dumps(plain(k), ensure_ascii=False): plain(v) for k, v in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted((plain(v) for v in value), key=lambda v: json.dumps(v, ensure_ascii=False))
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, float):
        return float(f"{value:.10g}") if math.isfinite(value) else str(value)
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"{type(value).__name__} in an answer")


def _timed(value: Any, start: int, end: int) -> Any:
    """The times written while the answer was worked out as 「now」."""
    if isinstance(value, dict):
        return {k: _timed(v, start, end) for k, v in value.items()}
    if isinstance(value, list):
        return [_timed(v, start, end) for v in value]
    return "now" if isinstance(value, int) and not isinstance(value, bool) and start <= value <= end else value


@contextmanager
def _counted() -> Iterator[None]:
    """New ids counted up, not drawn: two of 「REF-…-1a2b」 are the same by chance once in a few hundred runs of the cases."""
    n = itertools.count(1)
    with mock.patch.object(secrets, "token_hex", lambda size: f"{next(n):0{2 * size}x}"), \
            mock.patch.object(secrets, "randbits", lambda _bits: next(n)), \
            mock.patch.object(uuid, "uuid4", lambda: uuid.UUID(int=next(n), version=4)):
        yield


@contextmanager
def _alone() -> Iterator[list[dict[str, Any]]]:
    """
    The settings of 編集者の記録 and of the names' IDs at their defaults: another test may have left its own. Gives the
    lines for 操作の記録, kept here instead of written.
    """
    lines: list[dict[str, Any]] = []
    tracking = edit_stamp.tracking()
    edit_stamp.set_tracking(None)
    try:
        with mock.patch.object(name_links, "links_at", lambda _url: ()), \
                mock.patch.object(audit, "record", lambda *said, **more: lines.append({"said": said, **more})):
            yield lines
    finally:
        edit_stamp.set_tracking(tracking)


def answer_of(work: Callable[[], Any], given: Any, known: Iterable[str] = ()) -> dict[str, Any]:
    """
    What `work` gives, as `plain`: the ids made meanwhile numbered in the order they come (not those `given`, nor
    `known`), the times 「now」. What it was given is looked at again after: an import that changes it says so.
    """
    before = json.dumps(plain(given), ensure_ascii=False)
    start = int(time.time() * 1000) - 1
    with _counted(), _alone() as lines:
        found = plain(work())
    if lines:
        found["audit"] = plain(lines)
    text = json.dumps(_timed(found, start, int(time.time() * 1000) + 1), ensure_ascii=False)
    known, made = {*known, *_MADE.findall(before)}, {}

    def named(m: re.Match) -> str:
        return m[0] if m[0] in known else made.setdefault(m[0], f"<made {len(made) + 1}>")

    answer = json.loads(_MADE.sub(named, text))
    if json.dumps(plain(given), ensure_ascii=False) != before:
        answer["given"] = "changed"
    return answer


def mark(answer: Any) -> str:
    """12 letters that differ when the answers do."""
    return hashlib.sha256(json.dumps(answer, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]


def tally(words: Iterable[str], order: Optional[Sequence[str]] = None) -> str:
    """How many of each word: 「new 3 error 1」."""
    n = Counter(words)
    return " ".join(f"{w} {n[w]}" for w in (order or sorted(n)) if n[w])
