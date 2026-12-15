"""
What the 画像カタログドック's parts share (ui/catalog_parts).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from qgis.PyQt.QtWidgets import QLineEdit

from ...core.catalog.api import CatalogConfig, CatalogEntry, CatalogSearch, RecordMerger
from ...core.util import read_clock, read_day_time, read_number
from ...core import time_display

TITLE = "画像カタログ"


def _number(edit: QLineEdit) -> Optional[float]:
    """The number typed (full-width digits and a ° too); None when empty or unreadable (`input_problem` tells which)."""
    try:
        return read_number(edit.text())
    except ValueError:
        return None

@dataclass
class _CatalogRead:
    """One catalog of the search listed: what was read of it."""
    catalog: CatalogConfig
    #: Its images read so far, in the service's order (newest first).
    read: list = field(default_factory=list)
    total: Optional[int] = None
    #: Where its next images start (the service's offset); None when there are no more.
    next_offset: Optional[int] = None
    #: Why it is not searched or its search failed ("" when it was read, or is being read).
    problem: str = ""
    #: Whether it is being read now.
    reading: bool = False


@dataclass
class _Listed:
    """
    The search the list shows (or is being read), to read on from with 「続きを読む」: the entry searched (a catalog,
    a group's versions or 「すべてのカタログ」: core/catalog/cross.py), one part per catalog of it.
    """
    entry: CatalogEntry
    search: CatalogSearch
    box: Any
    #: 「類似画像の検索」: the images read → those listed (the most alike first) and their overlaps; None for the usual search.
    rank: Optional[Callable[[list], tuple[list, dict]]] = None
    parts: list = field(default_factory=list)
    #: Whether the list shows it yet (its first catalog answered).
    shown: bool = False
    #: A search over a 管理番号リスト: its areas as read (qgis_io/area_lists_io.ListAreas; the list by area), its name.
    areas: Any = None
    list_name: str = ""

    def __post_init__(self) -> None:
        if not self.parts:
            self.parts = [_CatalogRead(c) for c in self.entry.catalogs]
        #: The images read, each once (a group's versions of one image as one record).
        self.merger = RecordMerger(self.entry.catalogs)

    @property
    def catalog(self) -> CatalogConfig:
        return self.entry.first

    @property
    def read(self) -> list:
        """Every image read so far (each once), in the order read."""
        return self.merger.records

    @property
    def total(self) -> Optional[int]:
        """How many match in the catalogs searched (None when one does not say)."""
        totals = [p.total for p in self.parts if not p.problem]
        return None if not totals or any(t is None for t in totals) else sum(totals)

    @property
    def next_offset(self) -> Optional[int]:
        """Where the next images start (a catalog alone; several: of the first with more); None when none has more."""
        return next((p.next_offset for p in self.parts if p.next_offset is not None), None)

    def forget_more(self) -> None:
        """No 「続き」 any more (a catalog gone from the settings file)."""
        for p in self.parts:
            p.next_offset = None


def _when(edit: QLineEdit, day: str = "") -> str:
    """
    The day, or day and time, typed as `yyyy-mm-dd` or `yyyy-mm-dd hh:mm`
    (2026/11/9 10:30, 20261109, full-width digits too; a time alone on
    `day`, the start's day); '' when empty or unreadable (`input_problem`
    tells which).
    """
    try:
        return read_day_time(without_zone(edit.text()), day)
    except ValueError:
        return ""


def without_zone(text: str) -> str:
    """A time as the list shows it, its 「UTC」 dropped (a time copied from the list reads as typed: the zone is the person's)."""
    t = (text or "").strip()
    return t[:-3].rstrip() if t[-3:].upper() == "UTC" else t


def local_now() -> str:
    """Now as the saved areas keep it (2026-11-19 12:43, in the person's zone: core/time_display.py)."""
    return time_display.now_text()


def _is_clock(text: str) -> bool:
    """Whether `text` is a time of day alone (12:00)."""
    try:
        return bool(read_clock(text))
    except ValueError:
        return False


def _period(start: QLineEdit, end: QLineEdit) -> tuple[str, str]:
    """A period typed (`_when`): the end may be a time alone (〜 12:00), on the start's day."""
    a = _when(start)
    return a, _when(end, a[:10])

#: The hint of the period boxes.
PERIOD_TIP = ("日付だけなら、その日の 0 時から（〜の左）・その日の終わりまで（〜の右）。"
              "時刻をつけると分（秒も書けば秒）の単位で絞る（例 2026-11-09 10:30。10時30分・1030 も可）。"
              "右に時刻だけ（12:00）なら左と同じ日。日時は個人設定の「時刻の表示」（日本時間・UTC）で、一覧の日時と同じ")
