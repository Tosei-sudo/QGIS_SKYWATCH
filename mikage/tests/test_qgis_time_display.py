"""時刻の表示（日本時間・UTC）on the screens: the time boxes (ui/time_edit.py), the docks drawn again, the setting kept."""
from datetime import datetime, timezone

import pytest

qgis_core = pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.PyQt.QtCore import QStringListModel  # noqa: E402
from qgis.PyQt.QtWidgets import QListView  # noqa: E402

from mikage.core import time_display  # noqa: E402
from mikage.qgis_io import qsettings, settings  # noqa: E402
from mikage.ui.docks import PluginDock  # noqa: E402
from mikage.ui.time_edit import ZoneTimeEdit, day_ms, qdate_today, qdatetime_of  # noqa: E402

#: 2026-12-15 01:23 UTC = 10:23 日本時間.
T = int(datetime(2026, 12, 15, 1, 23, tzinfo=timezone.utc).timestamp() * 1000)


def test_a_time_box_shows_and_reads_the_zone():
    box = ZoneTimeEdit(T)
    assert box.text() == "2026-12-15 10:23"
    assert box.ms() == T
    time_display.choose("utc")
    # The same instant in the other zone, marked; nothing told as typed.
    assert box.text() == "2026-12-15 01:23 UTC"
    assert box.ms() == T
    box.setDateTime(qdatetime_of(T + 3600000))
    assert box.text() == "2026-12-15 02:23 UTC" and box.ms() == T + 3600000
    time_display.choose("jst")
    assert box.text() == "2026-12-15 11:23" and box.ms() == T + 3600000


def test_a_time_box_keeps_its_own_format():
    box = ZoneTimeEdit(T)
    box.setDisplayFormat("yyyy-MM-dd HH:mm:ss")
    time_display.choose("utc")
    assert box.text() == "2026-12-15 01:23:00 UTC"
    time_display.choose("jst")
    assert box.displayFormat() == "yyyy-MM-dd HH:mm:ss"


def test_a_time_box_changed_tells_once_per_change():
    box = ZoneTimeEdit(T)
    told = []
    box.dateTimeChanged.connect(lambda _: told.append(1))
    time_display.choose("utc")
    assert told == []
    box.set_ms(T + 60000)
    assert told == [1]


def test_days_in_the_zone():
    time_display.choose("utc")
    today = datetime.now(timezone.utc).date()
    assert qdate_today().toPyDate() == today
    assert day_ms(qdate_today()) == int(datetime(today.year, today.month, today.day, tzinfo=timezone.utc).timestamp() * 1000)


class Listed(PluginDock):
    """A dock with a list it fills once (render) and one drawn from its model."""

    def __init__(self):
        super().__init__("TestTimes", "日時", context=None, open_settings=lambda: None)
        self.drawn = []
        self.view = QListView()
        self.view.setModel(QStringListModel([time_display.text(T)]))
        self.body.addWidget(self.view)

    def zone_changed(self) -> None:
        super().zone_changed()
        self.drawn.append(time_display.text(T))


def test_the_docks_are_drawn_again_when_the_zone_changes():
    dock = Listed()
    time_display.choose("utc")
    assert dock.drawn == ["2026-12-15 01:23 UTC"]
    time_display.choose("utc")
    assert len(dock.drawn) == 1
    dock.deleteLater()


def test_the_choice_is_kept_per_person():
    try:
        assert settings.time_zone_choice() == "jst"
        settings.set_time_zone_choice("utc")
        assert qsettings.pref("timeDisplay") == "utc" and time_display.is_utc()
        time_display.choose("jst")
        # As the plugin starts again.
        settings.use_time_zone_choice()
        assert time_display.is_utc()
        with pytest.raises(ValueError):
            settings.set_time_zone_choice("pc")
    finally:
        settings.set_time_zone_choice("jst")
    assert not time_display.is_utc()
