"""
観測記録ドックの通報 (ui/obs_dock, docs/architecture.md 段階7): the records' alerts as they are recorded
(alertReports: watch, check, notice) and the rows already reported. A part of the dock (part.py).
"""
from __future__ import annotations

import time
from typing import Callable, Optional

from qgis.core import Qgis, QgsMessageLog
from qgis.PyQt.QtWidgets import QPushButton

from ...core.obs.api import AlertLogRepository, ObservationBook, Observation, OWN_NAMES
from ...qgis_io.tasks import run_task
from ..docks import push_message
from .common import _Saved
from .part import Part


class AlertsPart(Part):
    """観測記録ドックの通報."""

    def __init__(self, dock):
        super().__init__(dock)
        #: (settings, when read, rules, geofences) of the last check of saved records.
        self._alert_conditions = None
        #: The ids of the records in the 通報 log table (their rows and marks highlighted).
        self.reported: set[str] = set()
        self._reported_asked = 0
        self._alert_widget = None
        self._alert_items: list = []

    def alert_watch(self):
        """The alert settings when saved records are to be checked against them (`alertReports.notifyOnSave`)."""
        s = self.dock.context.config.alert_reports
        return s if s is not None and s.notify_on_save else None

    def watching(self, work: Callable, after: Optional[Callable]) -> tuple[Callable, Callable]:
        """`work` that also returns the records it added or changed, and `after` that checks them."""
        def watched(book: ObservationBook):
            before = {o.id: o.updated_at for o in book.records}
            result = work(book)
            return _Saved(result, [o for o in book.records if o.deleted_at is None and before.get(o.id) != o.updated_at])

        def then(result) -> None:
            saved = result if isinstance(result, _Saved) else _Saved(result, [])
            if after is not None:
                after(saved.result)
            if saved.changed:
                self.check_alerts(saved.changed)

        return watched, then

    def check_alerts(self, records: list[Observation]) -> None:
        """
        Checks records just saved against the conditions (the rules and
        geofences read once per settings file and kept 10 minutes, what was
        reported asked each time), in a task; those notable are said in the
        message bar with 「通報文を作成」.
        """
        dock = self.dock
        from ...core.obs.api import earlier_query, load_geofences, load_rules, name_places, reported_times, alert_select as select
        from ...core.obs.api import areas_at, points_of
        from ..alert_dialog import sensor_reader

        s = self.alert_watch()
        book = dock.book
        if s is None or book is None:
            return
        client, now = dock.context.esri(), time.monotonic()
        cached = self._alert_conditions if self._alert_conditions and self._alert_conditions[0] is s and now - self._alert_conditions[1] < 600 else None
        levels = book.confidences()
        history = list(book.records)
        sensors = sensor_reader(dock.context, s)

        def work(_task):
            if cached:
                rules, fences = cached[2], cached[3]
            else:
                rules = load_rules(client, s.rules, None, book.kind_now) if s.rules else None
                fences = load_geofences(client, s.geofences, None) if s.geofences else []
            # A record reported and changed now (訂正) is said again (the 通報 then writes the format's correctionText).
            times = reported_times(client, s, None, ids=[o.id for o in records]) if s.table else {}
            # A rule asking how a movable part was before (起立になった): the things' earlier records (a shared store
            # keeps only those read).
            wanted = earlier_query(records, rules) if book.scoped else None
            earlier = book.fetch(wanted) if wanted is not None else []
            items = select(records, s, rules, fences, levels, set(times), history=history, earlier=earlier, reported_at=times)
            if items and (s.named_areas or s.countries):
                # Only for those notable: their squares from the cache (place_cache), the server asked for the others.
                points = points_of(items)
                named = areas_at(client, s.named_areas, points, None, near_km=s.near_km) if s.named_areas else []
                countries = areas_at(client, s.countries, points, None, near_km=s.near_country_km) if s.countries else []
                name_places(items, named, countries, levels, s)
            if items and sensors is not None:
                # What took their images (センサーの種類), for the lines 「通報文を作成」 makes.
                sensors(client, items)
            return rules, fences, items

        def finished(result) -> None:
            rules, fences, items = result
            self._alert_conditions = (s, now if not cached else cached[1], rules, fences)
            if items and book is dock.book:
                self._alert_notice(items)

        def failed(message: str) -> None:
            QgsMessageLog.logMessage(self.tr("通報の条件の確認に失敗: {m}").format(m=message), self.tr("観測記録"), Qgis.MessageLevel.Warning)

        run_task(self.tr("通報の条件の確認"), work, finished, failed)

    def _alert_notice(self, items) -> None:
        """
        「注目の記録」 in the message bar, with 「通報文を作成」 (those records put
        in 「通報」). One notice at a time: while it is still shown, the records
        of the next save join it (saving one after another does not stack them).
        """
        dock = self.dock
        bar = dock.iface.messageBar()
        shown = self._alert_widget is not None and any(w is self._alert_widget for w in bar.items())
        if shown:
            ids = {i.record.id for i in items}
            items = [i for i in self._alert_items if i.record.id not in ids] + list(items)
        # What met the rules: the movable parts' change (ブーム 伏せ→起立), else the activity.
        whats = [("・".join(i.parts_met) or i.record.activity) for i in items[:3]]
        # Reported before and changed now: a 訂正 to report.
        whats = [(self.tr("訂正") + (f"・{w}" if w else "")) if i.correction else w for i, w in zip(items, whats)]
        # The thing as the 通報 says it (分類名(名前), tsudo 2026-12-25), then what: 「いずも型(かが)・停泊」.
        called = dock.book.class_names if dock.book is not None else OWN_NAMES
        names = "、".join("・".join(x for x in (called.thing(i.record), w) if x) for i, w in zip(items, whats))
        more = self.tr(" 他 {n} 件").format(n=len(items) - 3) if len(items) > 3 else ""
        widget = bar.createMessage(self.tr("注目の記録"), self.tr("通報の条件に合う記録: {r}{m}").format(r=names, m=more))
        button = QPushButton(self.tr("通報文を作成"))

        def open_() -> None:
            dock.outputs_part.open_alerts(0).add_items(items)
            bar.popWidget(widget)

        button.clicked.connect(open_)
        widget.layout().addWidget(button)
        if shown:
            bar.popWidget(self._alert_widget)
        push_message(bar, widget, Qgis.MessageLevel.Info, 0)
        self._alert_widget, self._alert_items = widget, list(items)

    def refresh_reported(self) -> None:
        """
        Reads which records are in the 通報 log table (in a task; none
        without `alertReports.table`); their rows and marks are highlighted.
        """
        dock = self.dock
        s = dock.context.config.alert_reports
        self._reported_asked += 1
        asked = self._reported_asked
        if s is None or s.table is None:
            if self.reported:
                self.reported = set()
                dock.view_part.render()
            return
        repo = AlertLogRepository(dock.context.esri(), s, None)

        def finished(ids) -> None:
            if asked != self._reported_asked:
                return  # asked again since
            if set(ids) != self.reported:
                self.reported = set(ids)
                dock.view_part.render()

        def failed(message: str) -> None:
            QgsMessageLog.logMessage(self.tr("通報済みの記録の取得に失敗: {m}").format(m=message), self.tr("観測記録"),
                                     Qgis.MessageLevel.Warning)

        run_task(self.tr("通報済みの記録の取得"), lambda _t: repo.reported_ids(), finished, failed)

    def mark_reported(self, ids) -> None:
        """Records just put in the 通報 log table: highlighted at once (without reading the table again)."""
        new = set(ids) - self.reported
        if new:
            self.reported |= new
            self.dock.view_part.render()
