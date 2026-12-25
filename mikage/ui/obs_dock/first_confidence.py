"""
記録フォームの確度の初期値 (settings file `defaultConfidence`, core/obs/first_confidence.py; tsudo 2026-12-25): what 「確度」 of a
new record starts with, for all images or by the kind of the image's sensor (光学・SAR・IR).

The kind is found as 通報's `sensorKind`: the image's 衛星名 in the satellite catalogs (with the alias table). They are read
in the background, once per settings file and only when a level is given by kind; a form opened before they came gets its
level when they do, unless 「確度」 was changed meanwhile.

A part of ObservationDock (ui/observation_dock.py), as the other parts of ui/obs_dock.
"""
from __future__ import annotations

from typing import Any, Optional, Sequence

from ...core.obs.api import alert_load_satellite_rows, alert_sensor_of
from ...core.plan.api import NO_NAMES
from ...qgis_io.tasks import run_task


class FirstConfidencePart:
    """観測記録ドックの記録フォームの確度の初期値."""

    #: The level put in the open form by itself (None: the record's, the thing's, the AI's, or the last record's).
    _first_put: Optional[str] = None
    #: The satellite catalogs' rows and the other names, of which settings file, and whether every catalog was read.
    _sensor_rows: Sequence[Any] = ()
    _sensor_names: Any = NO_NAMES
    _sensor_rows_of: Any = None
    _sensor_rows_whole = False
    #: The settings file and the image they were asked for (a catalog that failed is asked again on another image).
    _sensor_rows_asked: tuple = (None, "")

    def _first_confidence(self) -> str:
        """The level a new record on the form's image starts with ('' : 確度なし)."""
        book = self.book
        if book is None:
            return ""
        if not book.vocabulary.first_confidence.by_kind:
            return book.first_confidence()
        image = self._form_image
        if image is not None and book.current is not None and book.current.id == image.id:
            image = book.current  # its 衛星名 may have been found (or typed) since the form opened
        read = self._sensor_rows_of is self.context.config
        sensor = alert_sensor_of(image.satellite if image is not None else "", self._sensor_rows if read else (),
                                 self._sensor_names if read else NO_NAMES)
        return book.first_confidence(sensor.kind)

    def _put_first_confidence(self) -> None:
        """A new record's 「確度」 as it starts."""
        value = self._first_confidence()
        self._fill_confidence(value)
        self._first_put = value
        self._read_sensor_rows()

    def _first_confidence_again(self) -> None:
        """The open form's level as its image's kind says now, while it is the one put in by itself."""
        if self.pending is None or self._first_put is None or (self.confidence_select.currentData() or "") != self._first_put:
            return
        value = self._first_confidence()
        if value == self._first_put:
            return
        unchanged = self._filled == self.form_values()
        self._fill_confidence(value)
        self._first_put = value
        if unchanged:
            # Not typed by the person: changing images asks nothing about it (_keep_typing).
            self._filled = self.form_values()

    def _read_sensor_rows(self) -> None:
        """The satellite catalogs read in the background, when the level goes by the image's kind."""
        book, c = self.book, self.context.config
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
            client = self.context.esri()
            rows, problems = alert_load_satellite_rows(client, catalogs, task.isCanceled)
            return rows, self.context.satellite_names(client, task.isCanceled), not problems

        def done(found) -> None:
            if self.context.config is not c:
                return
            self._sensor_rows, self._sensor_names, self._sensor_rows_whole = found
            self._sensor_rows_of = c
            self._first_confidence_again()

        run_task(self.tr("衛星の種別の取得"), work, done, lambda _message: None)
