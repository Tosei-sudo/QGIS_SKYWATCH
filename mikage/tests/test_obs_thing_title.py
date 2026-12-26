"""分類名(名前) (core/obs/thing_title.py, tsudo 2026-12-25): the one rule for a thing said by itself, and where it goes."""
import pytest

from mikage.core.obs.alerts import AlertFormat, AlertItem, Moment, alert_settings_of, build_lines
from mikage.core.obs.export import ExportContext, SOURCES as EXPORT_SOURCES, export_settings_of, items_of, render
from mikage.core.obs.candidates import KindCandidate, kind_label, names_text
from mikage.core.obs.taxonomy import Taxon, normalize
from mikage.core.obs.thing_title import OWN_NAMES, ClassNames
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
    assert OWN_NAMES.title(kind, name) == said


#: 船舶 with its 派生型 called with the class above (上の分類名も表示, 2026-12-26); 航空機 with 改修 too, one branch with
#: its own level names; 車両 without.
TAXA = normalize([
    Taxon(["船舶"], levels=["大分類", "級", "派生型"], parent_name_levels=["派生型"]), Taxon(["船舶", "あさひ級", "改良型"], members=["しらぬい"]),
    Taxon(["航空機"], levels=["大分類", "機種", "型式", "改修"], parent_name_levels=["型式", "改修"]), Taxon(["航空機", "F-15", "F-15J", "近代化"]),
    Taxon(["航空機", "無人機"], levels=["大分類", "種別", "型式"]), Taxon(["航空機", "無人機", "改良型"]),
    Taxon(["車両"], levels=["大分類", "車種", "型式"]), Taxon(["車両", "トラック", "改良型"]),
])


@pytest.mark.parametrize("kind, name, said", [
    ("船舶 > あさひ級 > 改良型", "しらぬい", "あさひ級 改良型(しらぬい)"),
    ("船舶 > あさひ級 > 改良型", "", "あさひ級 改良型"),
    ("船舶 > あさひ級 > 改良型", "改良型", "あさひ級 改良型"),
    # One of 連続記録: its class above, in front of the name that says the class.
    ("船舶 > あさひ級 > 改良型", "改良型-1", "あさひ級 改良型-1"),
    ("船舶 > あさひ級 > 改良型", "あさひ級 改良型-1", "あさひ級 改良型-1"),
    # Another level, and a class the classification does not have (yet): as its level.
    ("船舶 > あさひ級", "あさひ", "あさひ級(あさひ)"),
    ("船舶 > もがみ級 > 後期型", "ゆうべつ", "もがみ級 後期型(ゆうべつ)"),
    # The class says the one above already; the levels above in turn.
    ("航空機 > F-15 > F-15J", "", "F-15J"),
    ("航空機 > F-15 > F-15J > 近代化", "801", "F-15J 近代化(801)"),
    # The nearest class that names the level says it.
    ("航空機 > 無人機 > 改良型", "", "改良型"),
    ("車両 > トラック > 改良型", "", "改良型"),
    ("", "かが", "かが"),
])
def test_a_class_of_a_level_that_says_so_is_called_with_the_one_above(kind, name, said):
    assert ClassNames(TAXA).title(kind, name) == said


def test_the_candidates_are_called_so_too():
    a, b = KindCandidate("船舶 > あさひ級 > 改良型"), KindCandidate("船舶 > もがみ級 > 改良型")
    names = ClassNames(TAXA)
    assert names_text([a, b], names=names) == "あさひ級 改良型・もがみ級 改良型"
    assert names.candidate(KindCandidate("船舶 > あさひ級 > 改良型", member="しらぬい")) == "しらぬい"
    o = obs(kind="船舶", object_name="船舶", candidates=(a, b))
    assert kind_label(o, names) == "船舶（候補: あさひ級 改良型・もがみ級 改良型）"
    line = build_lines([AlertItem(record=o)], AlertFormat("既定"), Moment(now=day(3), names=names))[0]
    assert "|候補: あさひ級 改良型・もがみ級 改良型|" in line


def test_the_alerts_and_the_exports_call_it_so():
    names = ClassNames(TAXA)
    o = obs(kind="船舶 > あさひ級 > 改良型", object_name="しらぬい")
    assert build_lines([AlertItem(record=o)], AlertFormat("既定"), Moment(now=day(3), names=names))[0].split("|")[1] == "あさひ級 改良型(しらぬい)"
    s = export_settings_of({"formats": [{"name": "集計", "columns": ["objectTitle", "objectName", "kind"]}]}, [])
    text = render(items_of([o]), ExportContext(s.formats[0], now=day(3), names=names)).text
    assert text.strip().split("\r\n")[1:] == ["あさひ級 改良型(しらぬい),しらぬい,船舶 > あさひ級 > 改良型"]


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
    assert OWN_NAMES.thing(o) == "いずも型(かが)" and (o.object_name, o.kind) == ("かが", "船舶 > 護衛艦 > いずも型")
