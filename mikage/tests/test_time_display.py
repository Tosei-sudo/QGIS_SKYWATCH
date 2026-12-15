"""
時刻の表示（日本時間・UTC, core/time_display.py; tsudo 2026-12-15 「画面と入力欄すべて」): the shared text and
reading of times, and no screen writing a time by itself (the rule that keeps every screen in the person's zone).
"""
import os
import re
from datetime import date, datetime, timezone

import pytest

from mikage.core import time_display
from mikage.core.catalog.query import local_day, local_time, time_text

#: 2026-12-15 01:23:45.678 UTC = 10:23:45 日本時間.
T = int(datetime(2026, 12, 15, 1, 23, 45, 678000, tzinfo=timezone.utc).timestamp() * 1000)


@pytest.fixture
def utc():
    time_display.choose("utc")
    yield
    time_display.choose("jst")


def test_japan_time_is_the_default_and_has_no_mark():
    assert time_display.choice() == "jst"
    assert time_display.text(T) == "2026-12-15 10:23"
    assert time_display.text(T, time_display.SECONDS) == "2026-12-15 10:23:45"
    assert time_display.day_text(T) == "2026-12-15"
    assert time_display.mark() == ""
    assert time_display.zone_note() == "（日本時間）"


def test_japan_time_is_not_the_pcs_clock(monkeypatch):
    """日本時間 whatever the PC's zone (the container's is UTC; a PC abroad too)."""
    monkeypatch.setenv("TZ", "America/New_York")
    import time

    time.tzset()
    try:
        assert time_display.text(T) == "2026-12-15 10:23"
    finally:
        monkeypatch.undo()
        time.tzset()


def test_utc_times_end_with_utc(utc):
    assert time_display.text(T) == "2026-12-15 01:23 UTC"
    assert time_display.text(T, time_display.SECONDS) == "2026-12-15 01:23:45 UTC"
    assert time_display.text(T, "%H:%M") == "01:23 UTC"
    # A day alone has no mark (it is not a time).
    assert time_display.day_text(T) == "2026-12-15"
    assert time_display.zone_note() == ""


def test_the_day_changes_with_the_zone(utc):
    t = int(datetime(2026, 12, 14, 20, 0, tzinfo=timezone.utc).timestamp() * 1000)
    assert time_display.text(t) == "2026-12-14 20:00 UTC"
    time_display.choose("jst")
    assert time_display.text(t) == "2026-12-15 05:00"


def test_text_takes_ms_datetimes_and_iso_text():
    assert time_display.text(None) == ""
    assert time_display.text("") == ""
    assert time_display.text(float(T)) == "2026-12-15 10:23"
    assert time_display.text(datetime(2026, 12, 15, 1, 23, tzinfo=timezone.utc)) == "2026-12-15 10:23"
    assert time_display.text("2026-12-15T01:23:45Z") == "2026-12-15 10:23"
    # Not a time: as it is.
    assert time_display.text("不明") == "不明"


def test_typed_times_are_read_in_the_zone(utc):
    assert time_display.ms_at(2026, 12, 15, 1, 23, 45, 678) == T
    time_display.choose("jst")
    assert time_display.ms_at(2026, 12, 15, 10, 23, 45, 678) == T
    assert time_display.ms_at(2026, 2, 30) is None
    assert time_display.ms_at(2026, 12, 15, 24) == time_display.ms_at(2026, 12, 16)
    assert time_display.day_ms(date(2026, 12, 15)) == time_display.ms_at(2026, 12, 15)
    assert time_display.day_ms("2026-12-15") == time_display.ms_at(2026, 12, 15)
    assert time_display.day_ms("きのう") is None


def test_the_screens_are_told_once_when_the_choice_changes():
    told = []

    def heard():
        told.append(time_display.choice())

    time_display.on_change(heard)
    try:
        time_display.choose("jst")  # no change
        time_display.choose("utc")
        time_display.choose("utc")
        time_display.choose("jst")
    finally:
        time_display.forget(heard)
    assert told == ["utc", "jst"]


def test_a_failing_screen_does_not_stop_the_others():
    told = []

    def broken():
        raise RuntimeError("gone")

    time_display.on_change(broken)
    time_display.on_change(lambda: told.append(1))
    listener = time_display._listeners[-1]
    try:
        time_display.choose("utc")
    finally:
        time_display.forget(broken)
        time_display.forget(listener)
    assert told == [1]


def test_the_image_catalog_shows_and_reads_in_the_zone(utc):
    assert time_text(T) == "2026-12-15 01:23:45 UTC"
    assert time_text(T, seconds=False) == "2026-12-15 01:23 UTC"
    # The period's boxes: a day from its 0:00, a time typed to the minute up to its end, in UTC.
    assert local_day("2026-12-15") == int(datetime(2026, 12, 15, tzinfo=timezone.utc).timestamp() * 1000)
    assert local_time("2026-12-15 01:23", end=False) == int(datetime(2026, 12, 15, 1, 23, tzinfo=timezone.utc).timestamp() * 1000)
    time_display.choose("jst")
    assert time_text(T) == "2026-12-15 10:23:45"
    assert local_day("2026-12-15") == int(datetime(2026, 12, 14, 15, tzinfo=timezone.utc).timestamp() * 1000)


# ---- no screen writes a time by itself ------------------------------------------------------------------------

ROOT = os.path.join(os.path.dirname(os.path.dirname(__file__)), "ui")
#: A time written straight from a number or the PC's clock (rather than by core/time_display.py or ui/time_edit.py).
DIRECT = re.compile(r"strftime\(|fromtimestamp\(|time\.localtime\(|toLocalTime\(\)|toString\([\"'](?:yyyy|HH|MM|dd)|QDateTimeEdit\(\)")
#: The screens that may: each with why.
ALLOWED = {
    "shadow_dock.py": "影の計算: UTC と書いてある画面（変えない）",
    "cloud_dock.py": "雲量の予報: UTC と書いてある画面（日本時間の添え書きは time_display）",
    "plan_dock/outputs.py": "ファイル名の日付",
    "request_form.py": "撮像依頼の時間帯（日本時間の決まり、時刻だけ）",
    "buildings_dock.py": "建物の状態の日（日だけ）",
    "my_records_dialog.py": "期間の日（日だけ）",
    "org_widgets.py": "組織の紐付けの開始・終了の日（日だけ）",
    "training_mode.py": "練習データを作った日（日だけ）",
}


def test_no_screen_writes_a_time_by_itself():
    found = []
    for folder, _dirs, files in os.walk(ROOT):
        for name in files:
            if not name.endswith(".py"):
                continue
            path = os.path.join(folder, name)
            rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
            if rel in ALLOWED:
                continue
            with open(path, encoding="utf-8") as f:
                for n, line in enumerate(f, 1):
                    if DIRECT.search(line):
                        found.append(f"ui/{rel}:{n}: {line.strip()}")
    assert not found, ("日時は core/time_display.py（text・ms_at）か ui/time_edit.py（ZoneTimeEdit）で書く・読む"
                       "（時刻の表示: 日本時間・UTC）:\n" + "\n".join(found))


def test_the_allowed_screens_still_need_it():
    """A screen that no longer writes a time by itself leaves the list."""
    for rel in ALLOWED:
        with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
            assert DIRECT.search(f.read()), f"ui/{rel} は時刻を自分で書かなくなった: ALLOWED から外す"
