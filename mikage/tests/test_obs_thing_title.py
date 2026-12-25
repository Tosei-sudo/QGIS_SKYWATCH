"""分類名(名前) (core/obs/thing_title.py, tsudo 2026-12-25): the one rule for a thing said by itself, and where it goes."""
import pytest

from mikage.core.obs.alerts import AlertFormat, AlertItem, Moment, alert_settings_of, build_lines
from mikage.core.obs.export import ExportContext, SOURCES as EXPORT_SOURCES, export_settings_of, items_of, render
from mikage.core.obs.thing_title import thing_title, title_of
from mikage.tests.test_obs_kind_candidates import day, obs


@pytest.mark.parametrize("kind, name, said", [
    ("船舶 > 護衛艦 > いずも型", "かが", "いずも型(かが)"),
    ("船舶>護衛艦", " かが ", "護衛艦(かが)"),
    ("船舶", "かが", "船舶(かが)"),
    # No name of its own: none, the class's (as when none was typed), a class above (before its class was narrowed), 「対象物」.
    ("船舶 > 支援船", "", "支援船"),
    ("船舶 > 支援船", "支援船", "支援船"),
    ("船舶 > 護衛艦 > いずも型", "護衛艦", "いずも型"),
    ("船舶 > 支援船", "対象物", "支援船"),
    # The name says the class already (one of 連続記録, a building).
    ("車両 > 乗用車", "乗用車-12", "乗用車-12"),
    ("建物 > 格納庫", "第3格納庫", "第3格納庫"),
    # The class says the name, not the other way round: both.
    ("船舶 > 護衛艦 > いずも型", "いずも", "いずも型(いずも)"),
    # No class (a record from before one was required).
    ("", "かが", "かが"),
    ("", "", ""),
])
def test_a_thing_is_its_finest_class_and_its_name(kind, name, said):
    assert title_of(kind, name) == said


def test_an_alert_says_the_thing_in_one_when_the_format_gives_no_fields():
    o = obs(kind="船舶 > 護衛艦 > いずも型", object_name="かが")
    line = build_lines([AlertItem(record=o)], AlertFormat("既定"), Moment(now=day(3)))[0].split("|")
    assert line[1] == "いずも型(かが)" and "かが" not in line[2:] and "船舶 > 護衛艦 > いずも型" not in line


def test_an_alert_format_can_name_it_beside_the_name_alone():
    problems = []
    fmt = alert_settings_of({"formats": [{"name": "速報", "fields": [{"source": "kind", "level": 1}, "objectTitle", "objectName",
                                                                    {"source": "objectTitle", "prefix": "【", "suffix": "】"}]}]}, problems).format()
    line = build_lines([AlertItem(record=obs(kind="船舶 > 護衛艦 > いずも型", object_name="かが"))], fmt, Moment(now=day(3)))
    assert problems == [] and line == ["船舶|いずも型(かが)|かが|【いずも型(かが)】"]


def test_an_export_can_take_it_as_a_column():
    problems = []
    s = export_settings_of({"formats": [{"name": "集計", "columns": ["objectTitle", "objectName", "kind"]}]}, problems)
    records = [obs(kind="船舶 > 護衛艦 > いずも型", object_name="かが"), obs(id="b", object_id="B", kind="船舶 > 支援船", object_name="支援船")]
    text = render(items_of(records), ExportContext(s.formats[0], now=day(3))).text
    assert "objectTitle" in EXPORT_SOURCES and problems == []
    assert text.strip().split("\r\n")[1:] == ["いずも型(かが),かが,船舶 > 護衛艦 > いずも型", "支援船,支援船,船舶 > 支援船"]


def test_what_is_kept_stays_the_name_alone():
    o = obs(kind="船舶 > 護衛艦 > いずも型", object_name="かが")
    assert thing_title(o) == "いずも型(かが)" and (o.object_name, o.kind) == ("かが", "船舶 > 護衛艦 > いずも型")
