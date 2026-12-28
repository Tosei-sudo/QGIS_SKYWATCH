"""
The random numbers of a run made steady: every UUID, token and number made with `uuid.uuid4` and `secrets` counts up and
says it is one (`c0de`), so what holds one can be written down as 「<番号1>」 whatever how many were made before.
"""
import itertools
import random
import re
import secrets
import threading
import uuid

#: A UUID as made here (its first 8 letters count up), with or without its hyphens, or its first 12 letters; a number of
#: 40 bits or more (it begins with MARK) written in the 32 letters of core/obs's thing ids (the last ones first).
MADE = re.compile(r"\{?[0-9a-f]{8}-?c0de(?:-?4000-?8000-?00000000c0de)?\}?|[0-9A-Z]{4}0CED0C\b", re.I)
MARK = int("".join(f"{'0123456789ABCDEFGHJKMNPQRSTVWXYZ'.index(c):05b}" for c in "C0DEC0"), 2)

_count = itertools.count(1)
_lock = threading.Lock()


def _next() -> int:
    with _lock:
        return next(_count)


def steady() -> None:
    """From now on in this process."""
    def token(size=None) -> str:
        n = size or 32
        return (f"{_next():08x}" + "c0de4000800000000000c0de" * (n // 12 + 1))[:2 * n] if n >= 4 else f"{_next() % 16 ** (2 * n):0{2 * n}x}"

    def bits(k: int) -> int:
        return MARK << (k - 30) | _next() if k >= 40 else _next() % 2 ** k

    secrets.randbits = bits
    uuid.uuid4 = lambda: uuid.UUID(f"{_next():08x}-c0de-4000-8000-00000000c0de")
    secrets.token_hex = token
    secrets.token_urlsafe = token
    secrets.choice = random.Random(20261221).choice
    random.seed(20261221)


def numbered(text: str) -> str:
    """The ids of `text` as 「<番号1>」, 「<番号2>」… in the order they come (the same id the same number)."""
    seen: dict = {}

    def one(match) -> str:
        key = match.group(0).strip("{}").replace("-", "").lower()[:12]
        return f"<番号{seen.setdefault(key, len(seen) + 1)}>"

    return MADE.sub(one, text)
