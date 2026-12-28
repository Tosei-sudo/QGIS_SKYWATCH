"""
「今」 in the windows of a QGIS left open (NowBoxes, ui/time_edit.py): the boxes a window starts at now (a period's
end, a day) are now's again when it is shown and when its button is pressed, unless a person set them. Before, 通報 and
引き継ぎメモ of a window opened in the morning went up to the morning only, and 撮像計画ファイル出力 worked out yesterday.
"""
import json
import time
from datetime import datetime, timedelta

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.PyQt.QtCore import QDate, QTime  # noqa: E402
from qgis.PyQt.QtWidgets import QDateEdit, QWidget  # noqa: E402

from mikage.core import time_display  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.core.obs.api import HOUR_MS  # noqa: E402
from mikage.core.request.api import jst_day  # noqa: E402
from mikage.qgis_io import settings  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402
from mikage.tests.fake_esri import FakeEsri, FakeLayer  # noqa: E402
from mikage.tests.obs_classes import offer  # noqa: E402
from mikage.tests.test_qgis_alerts import plugin  # noqa: E402,F401 (the fixture)
from mikage.tests.test_qgis_handover import _setup as with_memos  # noqa: E402
from mikage.tests.test_qgis_requests import plugin as planning  # noqa: E402,F401 (the fixture: 撮像計画 and 撮像依頼)
from mikage.ui.obs_report_dialog import ReportDialog  # noqa: E402
from mikage.ui.time_edit import NowBoxes, ZoneTimeEdit  # noqa: E402

DAY_MS = 24 * HOUR_MS


def now() -> float:
    return time.time() * 1000


def opened_before(window, ms: float) -> None:
    """The window as if it had been opened `ms` ago (its boxes not set by anyone since)."""
    for boxes in window.findChildren(NowBoxes):
        for box, at in boxes._boxes:
            boxes.put(box, box.ms() - ms if isinstance(box, ZoneTimeEdit) else box.date().addDays(-round(ms / DAY_MS)))


def test_the_boxes_are_now_again_until_a_person_sets_one():
    window = QWidget()
    start, end, day = ZoneTimeEdit(parent=window), ZoneTimeEdit(parent=window), QDateEdit(window)
    clock = {"now": 1_800_000_000_000, "day": QDate(2027, 1, 15), "held": False}
    period = NowBoxes(window, (start, lambda: clock["now"] - DAY_MS), (end, lambda: clock["now"]))
    today = NowBoxes(window, (day, lambda: clock["day"]), held=lambda: clock["held"])
    told = []
    for box in (start, end, day):
        box.dateTimeChanged.connect(lambda _v: told.append(1))
    assert (end.ms() - start.ms(), day.date()) == (DAY_MS, QDate(2027, 1, 15))
    # Shown the next day: now's again, nothing told as typed.
    clock.update(now=clock["now"] + DAY_MS, day=QDate(2027, 1, 16))
    window.show()
    assert (start.ms(), end.ms(), day.date(), told) == (clock["now"] - DAY_MS, clock["now"], QDate(2027, 1, 16), [])
    # A change of zone is not a person's.
    time_display.choose("utc")
    assert not period.set_by_hand(start) and not period.set_by_hand(end)
    time_display.choose("jst")
    # The start set by hand stays, the end goes on; the end set by hand: both stay.
    start.set_ms(clock["now"] - HOUR_MS)
    kept, clock["now"] = start.ms(), clock["now"] + HOUR_MS
    period.refresh()
    assert (start.ms(), end.ms()) == (kept, clock["now"])
    period.reset()
    end.set_ms(clock["now"] - HOUR_MS)
    was, clock["now"] = (start.ms(), end.ms()), clock["now"] + HOUR_MS
    window.hide()
    window.show()
    assert (start.ms(), end.ms()) == was
    # What the window shows is of the day in the box: not put right by showing it, by its button only.
    clock.update(day=QDate(2027, 1, 17), held=True)
    window.hide()
    window.show()
    assert day.date() == QDate(2027, 1, 16)
    today.refresh()
    assert day.date() == QDate(2027, 1, 17)


RULES = "https://x/arcgis/rest/services/Alerts/FeatureServer/0"
LOG = "https://x/arcgis/rest/services/Alerts/FeatureServer/2"
TEXT, DATE = "esriFieldTypeString", "esriFieldTypeDate"


def test_alerts_of_a_window_opened_hours_ago_have_what_was_recorded_since(plugin):  # noqa: F811
    p, _iface, dock, tmp_path = plugin
    fake = FakeEsri()
    fake.add_layer(RULES, FakeLayer({n: TEXT for n in ("KIND", "ACTIVITIES", "MIN_CONFIDENCE", "GEOFENCE_NAME", "NOTE")}, "")).add({"KIND": "船舶"})
    log = fake.add_layer(LOG, FakeLayer({"OBS_ID": TEXT, "REPORT_NAME": TEXT, "TEXT": TEXT, "REPORTED_AT": DATE, "REPORTED_BY": TEXT}, ""))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"alertReports": {"rules": RULES, "table": LOG, "formats": [{"name": "速報", "fields": ["objectName"]}]}}), encoding="utf-8")
    settings.set_config_source(str(config))
    p.context.esri = lambda: EsriClient(fake)
    p.context.reload()
    dialog = dock.open_alerts(0)
    opened_before(dialog, 9 * DAY_MS)
    offer(dock.book, "船舶")
    dock.book.add(139.7, 35.6, object="船A", kind="船舶")
    # Left open (not shown again), 「抽出」 pressed.
    dialog.pick()
    assert wait_for(lambda: [i.record.object_name for i in dialog.items] == ["船A"]), dialog.status.text()
    log.add({"OBS_ID": "x", "REPORT_NAME": "速報", "TEXT": "船X", "REPORTED_AT": int(now())})
    dialog.read_log()
    assert wait_for(lambda: len(dialog.log_rows) == 1), dialog.status.text()
    # A period set by hand is the period.
    dialog.end_edit.set_ms(now() - 2 * HOUR_MS)
    dialog.pick()
    assert wait_for(lambda: dialog.pick_button.isEnabled() and dialog.items == []), dialog.status.text()


def test_a_handover_memo_goes_from_the_last_one_to_now(plugin):  # noqa: F811
    p, _iface, dock, tmp_path = plugin
    _fake, _work, memo = with_memos(p, tmp_path)
    dialog = dock.open_handover(1)
    assert wait_for(lambda: "なし（30 日以内）" in dialog.last_label.text())
    # Opened in the morning, closed; the shift before saves its memo, records are made; opened again.
    opened_before(dialog, 9 * HOUR_MS)
    dialog.close()
    ended = int(now() - 8 * HOUR_MS)
    memo.add({"TEXT": "夜間の分", "MEMO": "", "PERIOD_START": ended - 12 * HOUR_MS, "PERIOD_END": ended, "WRITTEN_AT": ended, "WRITTEN_BY": "鈴木"})
    dock.book.add(139.7, 35.6, object="船A", kind="船舶", activity="航行")
    assert dock.open_handover(1) is dialog
    assert wait_for(lambda: "前回の引き継ぎメモ（鈴木" in dialog.last_label.text()) and dialog.last_text.toPlainText() == "夜間の分"
    assert dialog.start_edit.ms() == ended and now() - dialog.end_edit.ms() < 60_000
    # Left open while more is recorded: 「作成」 goes up to now.
    dock.book.add(139.71, 35.6, object="船B", kind="船舶", activity="航行")
    dialog.make()
    assert wait_for(lambda: dialog.text_edit.toPlainText().startswith("引き継ぎメモ"))
    assert "■ 観測記録: 新規 2 件" in dialog.text_edit.toPlainText()
    # Saved: the next one starts where it ended, up to now again.
    dialog.save()
    assert wait_for(lambda: len(memo.rows) == 2 and "前回の引き継ぎメモ（田中" in dialog.last_label.text())
    assert dialog.start_edit.ms() == memo.rows[1]["attributes"]["PERIOD_END"] <= dialog.end_edit.ms()
    # A start set by hand is not moved by the last memo read again.
    dialog.start_edit.set_ms(ended - HOUR_MS)
    dialog.close()
    dock.open_handover(1)
    assert wait_for(lambda: "前回の引き継ぎメモ（田中" in dialog.last_label.text())
    assert dialog.start_edit.ms() == ended - HOUR_MS


def test_the_observation_windows_days_go_on(plugin):  # noqa: F811
    _p, _iface, dock, _tmp = plugin
    today = time_display.today()
    export = dock.open_export()
    export.close()
    opened_before(export, DAY_MS)
    dock.open_export()
    # From the open image's day (its records are those just made) to today.
    taken = time_display.wall_clock(dock.book.current.time).date()
    assert taken < today
    assert export.start_edit.date() == QDate(taken.year, taken.month, taken.day) and export.start_edit.time() == QTime(0, 0)
    assert export.end_edit.date() == QDate(today.year, today.month, today.day)
    mine = dock.open_my_records()
    mine.close()
    opened_before(mine, 3 * DAY_MS)
    dock.open_my_records()
    assert mine.until_edit.date() == QDate.currentDate() and mine.since_edit.date() < mine.until_edit.date()


def test_the_periods_of_the_outputs_start_at_the_open_images_day(plugin):  # noqa: F811
    """書き出し・報告書 of a shared store started today: yesterday's image had 0 records (ありえない操作の検証 2026-12-28)."""
    _p, _iface, dock, _tmp = plugin
    today = time_display.today()
    first = dock.outputs_part.first_day
    image = dock.book.current
    taken = time_display.wall_clock(image.time).date()
    assert first() == taken < today
    report = ReportDialog(dock, dock.book, dock.canvas, dock)
    assert report.start_date.date() == QDate(taken.year, taken.month, taken.day)
    assert report.end_date.date() == QDate(today.year, today.month, today.day)
    report.start_check.setChecked(True)
    assert report.options().start == time_display.ms_at(taken.year, taken.month, taken.day) <= image.time
    # A period typed stays when the window is opened again, for another image too.
    export = dock.open_export()
    export.close()
    typed = QDate(today.year, today.month, today.day).addDays(-1)
    export.start_edit.setDate(typed)
    dock.open_export()
    assert export.start_edit.date() == typed
    # An image of a time to come (a wrong time), of no time, and no image: today.
    at = image.time
    image.time = now() + 3 * DAY_MS
    assert first() == today
    image.time = None
    assert first() == today
    image.time = at
    dock.book.current = None
    assert first() == today


def test_the_planning_docks_start_now(planning):  # noqa: F811
    p, _iface, _fake, _tmp = planning
    plan, passes, sight, files = (p.docks[n] for n in ("SatObsImagingPlan", "SatObsSatellitePass", "SatObsSight", "SatObsPlanFiles"))
    day = jst_day(now())
    today = QDate(day.year, day.month, day.day)
    for dock in (plan, passes, sight, files):
        opened_before(dock, 2 * DAY_MS)
        dock.show()
    assert all(abs(box.ms() - at) < 60_000 for box, at in ((plan.start, now()), (passes.at, now()), (passes.start, now()), (passes.end, now() + DAY_MS)))
    assert sight.start.date() == QDate.currentDate() and files.day.date() == today
    # Left open since yesterday, the button pressed.
    opened_before(files, DAY_MS)
    assert files.chosen_day() == day - timedelta(days=1)
    files.run()
    assert wait_for(lambda: files.plan is not None and files.task is None), files.status.text()
    assert files.plan.day == day == files.chosen_day()
    # The list worked out is of its day: shown again the next day, the box says so until 「計算」.
    opened_before(files, DAY_MS)
    files.hide()
    files.show()
    assert files.chosen_day() == day - timedelta(days=1)
    results = files.show_results()
    assert wait_for(lambda: results.task is None)
    results.close()
    opened_before(results, 5 * DAY_MS)
    files.show_results()
    assert results.span() == (day - timedelta(days=14), day)
