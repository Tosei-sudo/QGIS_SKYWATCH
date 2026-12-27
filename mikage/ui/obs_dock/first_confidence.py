"""
記録フォームの確度の初期値 (settings file `defaultConfidence`, core/obs/first_confidence.py; tsudo 2026-12-25): what 「確度」 of a
new record starts with, for all images or by the kind of the image's sensor (光学・SAR・IR). It comes before the last record's
(「新規の記録は前回の値から始める」), which is for the images it says nothing about (tsudo 2026-12-25).

The kind is found as 通報's `sensorKind`: the image's 衛星名 in the satellite catalogs (with the alias table). They are read
in the background, once per settings file and only when a level is given by kind; a form opened before they came gets its
level when they do, unless 「確度」 was changed meanwhile.

A part of the dock (part.py).
"""
from __future__ import annotations

from typing import Any, Optional, Sequence

from ...core.obs.api import alert_load_satellite_rows, alert_sensor_of
from ...core.plan.api import NO_NAMES
from ...qgis_io.tasks import run_task
from .part import Part


class FirstConfidencePart(Part):
    """観測記録ドックの記録フォームの確度の初期値."""

    #: The level put in the open form by itself (None: the record's, the thing's or the AI's).
    first_put: Optional[str] = None
    #: Whether the settings say it (else it is the last record's, or 確度なし), and the last record's ('' unless carried).
    _first_given = False
    _first_last = ""
    #: The satellite catalogs' rows and the other names, of which settings file, and whether every catalog was read.
    _sensor_rows: Sequence[Any] = ()
    _sensor_names: Any = NO_NAMES
    _sensor_rows_of: Any = None
    _sensor_rows_whole = False
    #: The settings file and the image they were asked for (a catalog that failed is asked again on another image).
    _sensor_rows_asked: tuple = (None, "")

    def _first_confidence(self) -> Optional[str]:
        """The settings' level for a new record on the form's image ('' : 確度なし; None: they do not say)."""
        dock = self.dock
        book = dock.book
        if book is None:
            return None
        if not book.vocabulary.first_confidence.by_kind:
            return book.first_confidence()
        image = dock.form_part.form_image
        if image is not None and book.current is not None and book.current.id == image.id:
            image = book.current  # its 衛星名 may have been found (or typed) since the form opened
        read = self._sensor_rows_of is dock.context.config
        sensor = alert_sensor_of(image.satellite if image is not None else "", self._sensor_rows if read else (),
                                 self._sensor_names if read else NO_NAMES)
        return book.first_confidence(sensor.kind)

    def put_first_confidence(self, last: str = "") -> None:
        """A new record's 「確度」 as it starts: the settings', else the last record's (`last`, '' unless carried)."""
        self._first_last = last
        self._put_level(self._first_confidence())
        self.read_sensor_rows()

    def _put_level(self, given: Optional[str]) -> None:
        value = self._first_last if given is None else given
        self.dock.form_part.fill_confidence(value)
        self.first_put, self._first_given = value, given is not None

    def confidence_from_settings(self) -> bool:
        """Whether the form's 「確度」 is the settings' one, not looked at by the person (項目の提案 may say another)."""
        return self._first_given and (self.dock.form_part.confidence_select.currentData() or "") == self.first_put

    def first_confidence_again(self) -> None:
        """The open form's level as its image's kind says now, while it is the one put in by itself."""
        form_part = self.dock.form_part
        if form_part.pending is None or self.first_put is None or (form_part.confidence_select.currentData() or "") != self.first_put:
            return
        given = self._first_confidence()
        if (self._first_last if given is None else given) == self.first_put and (given is not None) == self._first_given:
            return
        unchanged = form_part.filled == form_part.form_values()
        self._put_level(given)
        if unchanged:
            # Not typed by the person: changing images asks nothing about it (_keep_typing).
            form_part.filled = form_part.form_values()

    def read_sensor_rows(self) -> None:
        """The satellite catalogs read in the background, when the level goes by the image's kind."""
        dock = self.dock
        book, c = dock.book, dock.context.config
        image = book.current if book is not None else None
        if image is None or not image.satellite or not c.satellite_catalogs or not book.vocabulary.first_confidence.by_kind:
            return
        if self._sensor_rows_of is c and self._sensor_rows_whole:
            return
        if self._sensor_rows_asked[0] is c and self._sensor_rows_asked[1] == image.id:
            return
        self._sensor_rows_asked = (c, image.id)
        catalogs = list(c.satellite_catalogs)

        def work(task):
            client = dock.context.esri()
            rows, problems = alert_load_satellite_rows(client, catalogs, task.isCanceled)
            return rows, dock.context.satellite_names(client, task.isCanceled), not problems

        def done(found) -> None:
            if dock.context.config is not c:
                return
            self._sensor_rows, self._sensor_names, self._sensor_rows_whole = found
            self._sensor_rows_of = c
            self.first_confidence_again()

        run_task(self.tr("衛星の種別の取得"), work, done, lambda _message: None)
