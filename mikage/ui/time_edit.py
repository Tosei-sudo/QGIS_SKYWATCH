"""
Time boxes in the person's zone (時刻の表示, core/time_display.py; tsudo 2026-12-15, 「画面と入力欄すべて」): a
QDateTimeEdit shows the zone's clock (日本時間 or UTC, not the PC's) and is read in it; in UTC its format ends 「UTC」.
The boxes made here (`ZoneTimeEdit`) follow a change of zone at once: the same instant, shown in the other zone.

`qdatetime_of` / `ms_of` turn an instant into a box's date and time and back for the boxes made elsewhere;
`qdate_today` and `day_ms` the same for the boxes of days. `NowBoxes` keeps a window's 「今」 boxes at now until a
person sets one (QGIS stays open for days, and its windows are kept).
"""
from __future__ import annotations

import weakref
from typing import Any, Callable, Optional

from qgis.PyQt.QtCore import QDate, QDateTime, QEvent, QObject, QTime
from qgis.PyQt.QtWidgets import QDateTimeEdit, QWidget

from ..core import time_display

#: A box's format (Qt's) as the screens wrote it.
MINUTES = "yyyy-MM-dd HH:mm"


def qdatetime_of(ms: Optional[float]) -> QDateTime:
    """The zone's date and time at `ms` (now when None), for a box (no zone of its own: the box shows its fields)."""
    d = time_display.wall_clock(ms) if ms is not None else time_display.now().replace(tzinfo=None)
    if d is None:
        return QDateTime()
    return QDateTime(QDate(d.year, d.month, d.day), QTime(d.hour, d.minute, d.second, d.microsecond // 1000))


def ms_of(value: QDateTime) -> Optional[int]:
    """The instant a box's date and time are in the zone (None when not valid)."""
    if not value.isValid():
        return None
    d, t = value.date(), value.time()
    return time_display.ms_at(d.year(), d.month(), d.day(), t.hour(), t.minute(), t.second(), t.msec())


def qdate_today() -> QDate:
    """Today in the zone, for a box of days."""
    d = time_display.today()
    return QDate(d.year, d.month, d.day)


def day_ms(day: QDate) -> Optional[int]:
    """The start of a box's day in the zone."""
    return time_display.ms_at(day.year(), day.month(), day.day()) if day.isValid() else None


def zone_format(fmt: str) -> str:
    """A box's format with 「UTC」 after it in UTC."""
    return fmt + " 'UTC'" if time_display.is_utc() else fmt


class ZoneTimeEdit(QDateTimeEdit):
    """A date-and-time box in the person's zone: `ms()` / `set_ms()` the instant, the zone followed when changed."""

    def __init__(self, ms: Optional[float] = None, fmt: str = MINUTES, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._fmt = fmt
        self._instant: Optional[int] = None
        self.setDisplayFormat(zone_format(fmt))
        self.dateTimeChanged.connect(self._note)
        self.set_ms(ms)
        _ALIVE.add(self)

    def set_ms(self, ms: Optional[float]) -> None:
        """Shows the instant (now when None)."""
        self.setDateTime(qdatetime_of(ms))
        self._note()

    def ms(self) -> int:
        """The instant shown."""
        t = ms_of(self.dateTime())
        return int(t) if t is not None else int(time_display.now().timestamp() * 1000)

    def setDisplayFormat(self, fmt: str) -> None:  # noqa: N802 (Qt's name)
        # A format set later (a screen's own) is kept as the box's, 「UTC」 added in UTC.
        if not fmt.endswith(" 'UTC'"):
            self._fmt = fmt
        super().setDisplayFormat(zone_format(self._fmt))

    def _note(self, *_args) -> None:
        self._instant = ms_of(self.dateTime())

    def zone_changed(self) -> None:
        """The same instant in the zone chosen now (no change of value is told)."""
        instant = self._instant
        self.blockSignals(True)
        try:
            super().setDisplayFormat(zone_format(self._fmt))
            if instant is not None:
                self.setDateTime(qdatetime_of(instant))
        finally:
            self.blockSignals(False)
        self._instant = instant


_ALIVE: "weakref.WeakSet[ZoneTimeEdit]" = weakref.WeakSet()


def _zone_changed() -> None:
    for box in list(_ALIVE):
        try:
            box.zone_changed()
        except RuntimeError:  # the box's window closed
            _ALIVE.discard(box)


time_display.on_change(_zone_changed)


class NowBoxes(QObject):
    """
    A window's boxes that start at 「今」 (now, today, a day back): `boxes` are (box, its value now), a period's
    start before its end. A window is kept as long as QGIS is open, for days: made once, its 「今」 would stay the
    moment it was first opened (a 通報 or 引き継ぎメモ up to then, without what was recorded since). So they are
    now's again each time the window is shown, and when its button is pressed (`refresh`), until a person sets one:
    that box stays, and those before it (the start of a period whose end was set). No change of value is told.
    `held`: true while the window shows a result of the boxes as they are (not put right when shown then).
    """

    def __init__(self, window: QWidget, *boxes: tuple[QDateTimeEdit, Callable[[], Any]], held: Optional[Callable[[], bool]] = None):
        super().__init__(window)
        self._boxes, self._held = boxes, held
        self._given: dict[int, Any] = {}
        self.reset()
        window.installEventFilter(self)

    def reset(self) -> None:
        """All of them now's, those a person set too."""
        for box, now in self._boxes:
            self.put(box, now())

    def refresh(self) -> None:
        """Those no person set now's again."""
        for box, now in reversed(self._boxes):
            if self.set_by_hand(box):
                return
            self.put(box, now())

    def set_by_hand(self, box: QDateTimeEdit) -> bool:
        return self._value(box) != self._given.get(id(box))

    def put(self, box: QDateTimeEdit, value: Any) -> None:
        """Gives a box a value that is not a person's (an instant in ms, or a day for a box of days)."""
        blocked = box.blockSignals(True)
        try:
            if isinstance(box, ZoneTimeEdit):
                box.set_ms(value)
            else:
                box.setDate(value)
        finally:
            box.blockSignals(blocked)
        self._given[id(box)] = self._value(box)

    @staticmethod
    def _value(box: QDateTimeEdit) -> Any:
        return box.ms() if isinstance(box, ZoneTimeEdit) else box.date()

    def eventFilter(self, _obj, event) -> bool:  # noqa: N802 (Qt's name)
        if event.type() == QEvent.Type.Show and not event.spontaneous() and not (self._held is not None and self._held()):
            self.refresh()
        return False


__all__ = ["day_ms", "MINUTES", "ms_of", "qdate_today", "qdatetime_of", "ZoneTimeEdit", "zone_format"]
