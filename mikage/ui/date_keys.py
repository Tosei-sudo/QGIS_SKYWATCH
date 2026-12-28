"""
A date typed or pasted whole into a date box is the date written (2026-12-28, ありえない操作の検証).

Qt takes the keys of a date box section by section and quietly drops what
does not fit the section the cursor is in, so in a box at 2026-12-29:

* 「2027-01-10」 typed after Ctrl+A or a click gave 2026-01-10 (the year is
  full already: its digits were dropped, the month's and day's taken),
* the same typed after Tab gave 2027-12-01 (the year's last digit goes on to
  the month by itself, so 「-」 went on again, to the day),
* 「2027/01/10」 pasted gave nothing, without a word.

Each left a date the person did not write in a request, a record or a period.
`guard_dates(widget)` has the date boxes in `widget` take them as written:
digits typed on a full section write it anew, a separator typed right after
Qt went on by itself stays there, any usual separator (- / . : and a space)
goes on to the next section, and a date pasted is read (core/time_text.py)
and set. Every dock (PluginDock.showEvent) and every dialog (fit.fit_text)
does it when shown. Everything else is left to Qt.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Optional

from qgis.PyQt.QtCore import QDateTime, QEvent, QObject, Qt
from qgis.PyQt.QtGui import QGuiApplication, QKeySequence
from qgis.PyQt.QtWidgets import QDateTimeEdit, QWidget

from ..core.time_text import parse_time

#: What people type between the parts of a date or time.
SEPARATORS = "-/.: "
_Section = QDateTimeEdit.Section
#: The digits of a section when full (the others are not typed as digits).
FULL = {_Section.YearSection: 4, _Section.MonthSection: 2, _Section.DaySection: 2, _Section.HourSection: 2,
        _Section.MinuteSection: 2, _Section.SecondSection: 2}
_HELD = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.MetaModifier


def pasted(text: str, now: QDateTime, shows_time: bool) -> Optional[QDateTime]:
    """
    The date and time a pasted text writes, for a box at `now` (its time kept when only a day is written); None
    when it is not one, or says a time zone (the box is in the person's: 「…Z」 read as it stands would be hours off).
    """
    plain = unicodedata.normalize("NFKC", text or "").strip()
    if not re.match(r"\d{4}\D?\d{1,2}\D?\d{1,2}", plain) or re.search(r"[\d ][Zz]$|\d[:T ]\d.*[+-]\d{2}:?\d{2}$", plain):
        return None
    ms = parse_time(plain)
    if ms is None:
        return None
    # The clock as written: the text says no zone, and the PC's, which it was read in, is only taken off again.
    written = QDateTime.fromMSecsSinceEpoch(ms)
    # Digits after the day: a time is written too.
    timed = shows_time and len(re.findall(r"\d", re.sub(r"^\d{4}\D?\d{1,2}\D?\d{1,2}", "", plain, count=1))) > 0
    return QDateTime(written.date(), written.time() if timed else now.time())


class DateKeys(QObject):
    """Event filter of date boxes: the keys of a date typed whole, and a date pasted, taken as written."""

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        #: The box and the place in it where the last digit was typed (whether Qt went on by itself is seen from it).
        self._typed: Optional[tuple[int, int]] = None

    def eventFilter(self, obj, event) -> bool:  # noqa: N802 (Qt's name)
        kind = event.type()
        if kind in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            self._typed = None
        elif kind == QEvent.Type.KeyPress and isinstance(obj, QDateTimeEdit) and not obj.isReadOnly():
            return self._key(obj, event)
        return False

    def _key(self, box: QDateTimeEdit, event) -> bool:
        typed, self._typed = self._typed, None
        if event.matches(QKeySequence.StandardKey.Paste):
            return self._paste(box)
        text = event.text()
        if len(text) != 1 or event.modifiers() & _HELD or (box.specialValueText() and box.text() == box.specialValueText()):
            return False
        line, at = box.lineEdit(), box.currentSectionIndex()
        whole = bool(line.selectedText()) and line.selectedText() == line.text()
        if text.isascii() and text.isdigit():
            if whole:
                box.setSelectedSection(box.sectionAt(0))
            elif not line.hasSelectedText() and typed != (id(box), at):
                section = box.currentSection()
                if len(box.sectionText(section).strip()) >= FULL.get(section, 99):
                    box.setSelectedSection(section)
            self._typed = (id(box), box.currentSectionIndex())
            return False
        if text in SEPARATORS and not whole:
            if typed is not None and typed[0] == id(box) and typed[1] != at:
                # Qt went on by itself at the last digit of the section before: this is the separator after it.
                return True
            if typed is not None and at + 1 < box.sectionCount():
                box.setSelectedSection(box.sectionAt(at + 1))
                return True
        return False

    @staticmethod
    def _paste(box: QDateTimeEdit) -> bool:
        clipboard = QGuiApplication.clipboard()
        shows_time = bool(box.displayedSections() & (_Section.HourSection | _Section.MinuteSection))
        value = pasted(clipboard.text() if clipboard is not None else "", box.dateTime(), shows_time)
        if value is None or not box.minimumDateTime() <= value <= box.maximumDateTime():
            return False
        box.setDateTime(value)
        return True


def guard_dates(widget: QWidget, keys: Optional[DateKeys] = None) -> DateKeys:
    """
    The date boxes in `widget` take a date typed or pasted whole as written.
    Call again with the filter returned after more of them are made.
    """
    keys = keys or DateKeys(widget)
    for box in widget.findChildren(QDateTimeEdit):
        # Installed once (a second install would only move it to the front).
        box.removeEventFilter(keys)
        box.installEventFilter(keys)
    return keys
