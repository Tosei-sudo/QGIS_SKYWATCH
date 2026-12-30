"""稼働の確認 as the rest of MIKAGE uses it (docs/features/uptime.md); read when asked (core/door.py)."""
from __future__ import annotations

from typing import TYPE_CHECKING

from ..door import lazy

if TYPE_CHECKING:  # the door: read by type checkers, the architecture test and lazy()
    from .board import BoardError, board, mute, unmute
    from .keys import UptimeSettings
    from .watch_job import main

__getattr__, __dir__ = lazy(__name__)

__all__ = ["BoardError", "UptimeSettings", "board", "main", "mute", "unmute"]
