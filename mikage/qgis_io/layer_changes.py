"""
Layers added and removed together (2026-12-15, tsudo 「最近カクカクするのが増えた」): opening an image
with 「前の画像を閉じる」 adds its layers and then removes those of the image before, and 観測記録 worked
its list and the map's marks out again at each change: twice an image, the first time for a state
nobody saw (about 70 ms each with 300 records around, the screen stopped meanwhile).

Inside `together()`, a listener of the project's layers that asks `later(key, work)` has its work done
once, when the outermost block ends (the last work given for a key); outside it, `later` says no and
the listener works at once, as before.
"""
from __future__ import annotations

import sys
from contextlib import contextmanager
from typing import Any, Callable, Hashable, Iterator

_depth = 0
_pending: dict[Hashable, Callable[[], Any]] = {}


@contextmanager
def together() -> Iterator[None]:
    """The layers' listeners that ask `later` told once at the end (nested blocks: at the end of the outermost)."""
    global _depth
    _depth += 1
    try:
        yield
    finally:
        _depth -= 1
        if _depth == 0:
            _flush()


def later(key: Hashable, work: Callable[[], Any]) -> bool:
    """Inside `together()`: `work` kept to be done at its end, once for `key` (True); else False (to be done now)."""
    if _depth == 0:
        return False
    _pending[key] = work
    return True


def held() -> bool:
    return _depth > 0


def _flush() -> None:
    while _pending:
        key = next(iter(_pending))
        work = _pending.pop(key)
        try:
            work()
        except Exception:  # noqa: BLE001 (as a slot's error: told, the rest still done)
            sys.excepthook(*sys.exc_info())
