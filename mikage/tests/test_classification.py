"""機密区分の表示 (core/classification.py): the settings, the highest level of the tables used, and what is written with it."""
import ast
import importlib.util
import os
import re

import pytest

from mikage.core import classification as cl
from mikage.core.config import parse_config
from mikage.core.events import Event, EventLink, level_of
from mikage.core.obs.alert_mail import build_mail
from mikage.core.obs.alerts import AlertSettings, LogRow, MailSettings, Moment
from mikage.core.obs.alerts import FileOutput
from mikage.core.obs.handover import HandoverSettings, write_file
from mikage.core.obs.report import marked_page
from mikage.core.view_tables import VIEWS

SETTINGS = {
    "levels": [{"name": "機密性1"},
               {"name": "機密性2", "mark": "【機2】", "color": "#5B21B6", "note": "複製・転送は許可制"},
               {"name": "機密性3", "mark": "【機3】", "color": "#b91c1c", "note": "持出禁止"}],
    "default": "機密性2",
    "tables": {"TBL_EVENT": "機密性1", "TBL_EVENT_LINK": "機密性1", "tbl_building": "機密性3"},
}
MIKAGE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read(value):
    config, problems = parse_config({"classification": value})
    return config.classification, problems


@pytest.fixture
def levels():
    found, problems = read(SETTINGS)
    assert problems == []
    cl.use(found)
    yield found
    cl.use(None)


def test_nothing_is_marked_without_the_setting():
    config, problems = parse_config({})
    assert not config.classification and problems == [] and config.classification.screen() is None
    cl.use(config.classification)
    assert cl.of("observations-csv") is None
    assert cl.file_name("a.csv", None) == "a.csv" and cl.text("x", None) == "x" and cl.detail(None, {"a": 1}) == {"a": 1} and cl.detail(None) is None
    assert read(False) == (cl.NONE, [])


def test_the_highest_level_of_the_tables_used(levels):
    low, middle, high = map(cl.Marking, levels.levels)
    assert levels.of_table("TBL_OBSERVATION") == middle and levels.of_table("tbl_event") == low and levels.of_table("TBL_BUILDING") == high
    assert levels.of_table("TBL_BUILDING_2") == high, "the second building service in an analysis"
    assert levels.of_tables("TBL_EVENT") == low and levels.of_tables("TBL_EVENT", "TBL_OBSERVATION") == middle
    assert levels.screen() == high, "every table may be shown on the screen"
    assert not low.shown and middle.shown and middle.color == "#5b21b6" and middle.line == "機密性2（複製・転送は許可制）"


def test_a_database_view_has_the_highest_level_of_the_tables_it_is_made_of(levels):
    assert levels.of_table("VW_OBS_RECORD").name == levels.of_table("MIKAGE.vw_obs_record_2").name == "機密性2"
    found, _ = read({**SETTINGS, "default": "機密性1", "tables": {"TBL_ALERT_LOG": "機密性3", "TBL_OBSERVATION": "機密性2", "VW_NAMED_AREA_STATUS": "機密性1"}})
    assert found.of_table("VW_ALERT_LOG").rank == 2 and found.of_table("VW_OBS_THING").rank == 1
    assert found.of_table("VW_PLAN_SHOT").rank == 0 and found.of_table("VW_OTHER").rank == 0
    assert found.of_table("VW_NAMED_AREA_STATUS").rank == 0, "written in `tables`"


def test_the_views_are_those_of_the_sql():
    """core/view_tables.py against tools/arcgis/dashboard_views_oracle.sql (the plugin's zip has no tools)."""
    tools = os.path.join(os.path.dirname(MIKAGE), "tools", "arcgis")
    if not os.path.isdir(tools):
        pytest.skip("the repository only")
    spec = importlib.util.spec_from_file_location("export_schema", os.path.join(tools, "export_schema.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    views = module.views()

    def tables(name):
        return {t for v in views[name] for t in (tables(v) if v in views else {v})}

    assert {v: set(t) for v, t in VIEWS.items()} == {v: tables(v) for v in views}


def test_a_name_is_compared_whatever_its_width_and_an_unknown_one_is_the_highest(levels):
    low, middle, high = map(cl.Marking, levels.levels)
    assert levels.named("機密性２ ") == middle and levels.named("極秘") == high and levels.named("") is None and levels.named(None) is None
    assert cl.NONE.named("極秘") is None


def test_marks_go_before_a_file_name_and_a_text_once(levels):
    low, middle, _ = map(cl.Marking, levels.levels)
    assert cl.file_name("観測記録.csv", middle) == "【機2】観測記録.csv" == cl.file_name("【機2】観測記録.csv", middle)
    assert cl.file_name(os.path.join("d", "x.pdf"), middle) == os.path.join("d", "【機2】x.pdf")
    assert cl.text("1 行目\n2 行目", middle) == "【機2】1 行目\n2 行目" and cl.text("", middle) == ""
    assert cl.file_name("a.csv", low) == "a.csv" and cl.text("a", low) == "a", "a level without a mark"
    assert cl.detail(low, {"id": 1}) == {"id": 1, "level": "機密性1"}, "the audit log has it all the same"


def test_the_text_is_read_on_the_level_colour():
    assert [cl.Marking(cl.Level("a", color=c)).ink for c in ("#5b21b6", "#fde047")] == ["#ffffff", "#111111"]


def test_what_cannot_be_read_is_the_highest_and_is_told():
    found, problems = read({"levels": ["低", {"name": "高", "mark": "高"}], "tables": {"TBL_EVENT": "中", "a b": "低"}})
    assert found.default.name == "高" and found.of_table("TBL_EVENT").name == "高"
    assert len(problems) == 3 and "classification.default" in problems[0] and "TBL_EVENT" in problems[1] and "「a b」" in problems[2]
    found, problems = read({"levels": [{"name": "低", "mark": "a/b:", "color": "red"}, {"name": "低"}, 3], "default": "低", "tables": []})
    assert [v.name for v in found.levels] == ["低"] and found.levels[0].mark == "ab" and found.levels[0].color == cl.COLOR
    assert len(problems) == 5
    for bad in ("機密性2", {"levels": []}, {"levels": "機密性2"}, [1]):
        found, problems = read(bad)
        assert not found and len(problems) == 1


def test_a_level_is_known_by_its_code_too():
    """tsudo 2026-12-24 「区分の登録、符号だけにして、表示のとき読み替え」: `levels` is the 対照表."""
    found, problems = read({"levels": [{"code": 1, "name": "機密性1", "en": "Open"}, {"code": "C2", "name": "機密性2", "en": "Confidential 2"}],
                            "default": "c2", "tables": {"TBL_EVENT": "機密性1", "TBL_SATELLITE": "１"}})
    low, high = found.levels
    assert problems == [] and found.default == cl.Marking(high) and found.of_table("TBL_SATELLITE") == found.of_table("TBL_EVENT") == cl.Marking(low)
    assert [found.find(x) for x in ("１", "ｃ２ ", "機密性１", "C9", "", None)] == [low, high, low, None, None, None]
    assert found.named("C9").level is high and found.unknown("C2") == "" and "「C9」" in found.unknown("C9")
    assert (high.value, high.said(), high.said("en"), high.said("code")) == ("C2", "機密性2", "Confidential 2", "C2")
    plain = cl.Level("機密性2")
    assert plain.value == plain.said("en") == plain.said("code") == "機密性2", "never nothing: its name"


def test_the_english_is_only_written_out_so_levels_may_share_it():
    """tsudo 2026-12-24 「ENはあくまで変換だから重複してOKにしたい」."""
    found, problems = read({"levels": [{"code": "1", "name": "低", "en": "Restricted"}, {"code": "2", "name": "中", "en": "restricted"}, {"code": "3", "name": "高", "en": "低"}],
                            "default": "低"})
    assert problems == [] and [v.said("en") for v in found.levels] == ["Restricted", "restricted", "低"], "another level's name too"
    assert found.find("Restricted") is None and found.named("Restricted").name == "高", "not one of the levels when read in"
    assert found.find("低").name == "低"
    only, problems = read({"levels": [{"name": "低", "en": "Low"}, {"name": "高", "en": "Low"}], "default": "低"})
    assert problems == [] and cl.row_says({"securityLevel": "SECURITY_LEVEL"}, settings=only) is None, "nothing to read otherwise without codes"


def test_a_cap_lets_through_what_is_up_to_it(levels):
    """表示の上限 of a dashboard of 統合データ分析 (tsudo 2026-12-25): `level`, or `level//` with the kinds of information allowed alone."""
    low, middle, high = map(cl.Marking, levels.levels)
    assert cl.cap_of(None) is None and cl.cap_of(" ") is None
    cap = cl.cap_of("機密性２")
    assert [cap.allows(m) for m in (low, middle, high, None)] == [True, True, False, False]
    assert not any(cl.cap_of("極秘").allows(m) for m in (low, middle, high)), "a level the settings do not list: nothing"
    found, _ = read({**SETTINGS, "categories": ["営業情報", {"name": "技術情報", "code": "T"}]})
    cl.use(found)
    both, sales, plain = (found.named(f"機密性1{kinds}") for kinds in ("//営業情報,T", "//営業情報", ""))
    for said, want in (("機密性3", [True, True, True]), ("機密性3//営業情報", [False, True, True]), ("機密性3//T,営業情報", [True, True, True]),
                       ("機密性3//", [False, False, True])):
        assert [cl.cap_of(said).allows(m) for m in (both, sales, plain)] == want, said


def test_what_is_wrong_with_the_codes_is_told():
    found, problems = read({"levels": [{"code": "C1", "name": "低", "en": "Low"}, {"code": "c1", "name": "中"}, {"name": "高", "code": ["C3"]}], "default": "低"})
    assert [v.value for v in found.levels] == ["C1", "中", "高"], "a code that says two levels is used by neither but the first"
    assert len(problems) == 4 and "code" in problems[0] and "「C1」" in problems[0].upper() and "code は文字列" in problems[1]
    assert "「中」「高」" in problems[2].replace("・", "") and "名前のまま登録" in problems[2] and "en（英語）なし" in problems[3]
    found, problems = read({"levels": [{"code": "高", "name": "低"}, {"code": "3", "name": "高"}, {"code": "2", "name": "中"}], "default": "中"})
    assert [v.name for v in found.levels] == ["低", "中"] and "「低」の符号と重複" in problems[0]


def test_an_event_has_the_level_of_what_is_linked_to_it(levels):
    e = Event(id="EVT-1", name="x")
    assert level_of(e, []).name == "機密性1"
    assert level_of(e, [EventLink("EVT-1", "observation", "o")]).name == "機密性2"
    assert level_of(e, [EventLink("EVT-1", "building", "b"), EventLink("EVT-2", "observation", "o")]).name == "機密性3"
    assert level_of(e, [EventLink("EVT-2", "building", "b")]).name == "機密性1"


def test_a_mail_has_the_mark_before_its_subject(levels):
    rows = [LogRow(obs_id="1", format="既定", text="行", reported_at=0, reported_by="a", batch="b")]
    s = AlertSettings(mail=MailSettings(to=["a@example.com"], subject="通報 {count} 件"))
    draft = build_mail(s, rows, Moment(now=0, user="a"))
    assert draft.subject == "【機2】通報 1 件" and draft.text.startswith("行"), "the 通報 text itself is as its format says"
    s.mail.subject = ""
    assert build_mail(s, rows, Moment(now=0, user="a")).subject == "【機2】"


def test_a_handover_memo_file_is_marked_by_name_and_first_line(levels, tmp_path):
    s = HandoverSettings(file=FileOutput(path=str(tmp_path / "memo.txt"), encoding="utf-8", append=True))
    path, _ = write_file("夜間\n", s, 0)
    write_file("昼間\n", s, 0)
    assert os.path.basename(path) == "【機2】memo.txt"
    with open(path, encoding="utf-8") as f:
        assert f.read() == "【機2】夜間\n【機2】昼間\n"


def test_a_report_page_is_marked_and_repeats_when_printed(levels):
    page = "<!doctype html>\n<html><head><style>\np{}\n</style></head><body>\n<h1>報告</h1>\n</body></html>\n"
    marked = marked_page(page, cl.Marking(levels.levels[1]))
    assert '<b style="background:#5b21b6;color:#ffffff">機密性2</b> 複製・転送は許可制' in marked and "<thead>" in marked
    assert marked.index("機密性2") < marked.index("<h1>報告</h1>") < marked.index("</tbody></table>") < marked.index("</body></html>")
    assert marked_page(page, cl.Marking(levels.levels[0])) == page and marked_page(page, None) == page


def _actions():
    """Every `audit.record("export" | "copy" | "mail", action, …)` and `save_text(…, what=action)` of the plugin, and where."""
    for folder, dirs, files in os.walk(MIKAGE):
        dirs[:] = [d for d in dirs if d not in ("tests", "ext", "web", "help", "__pycache__")]
        for name in files:
            if not name.endswith(".py"):
                continue
            path = os.path.join(folder, name)
            with open(path, encoding="utf-8") as f:
                text = f.read()
            for call in (n for n in ast.walk(ast.parse(text)) if isinstance(n, ast.Call)):
                called = getattr(call.func, "attr", getattr(call.func, "id", ""))
                texts = [a.value if isinstance(a, ast.Constant) else None for a in call.args]
                if name == "docks.py" and called == "record":
                    continue  # save_text itself: its callers say what they save
                if name == "page_audit.py":
                    continue  # 統合データ分析's: the page says its tables and level (tests/test_page_audit.py)
                if called == "record" and texts[:1] and texts[0] in ("export", "copy", "mail"):
                    yield texts[1], os.path.relpath(path, MIKAGE), ast.get_source_segment(text, call)
                elif called == "save_text":
                    what = next((k.value.value for k in call.keywords if k.arg == "what" and isinstance(k.value, ast.Constant)), None)
                    yield what, os.path.relpath(path, MIKAGE), ast.get_source_segment(text, call)


def test_whatever_is_handed_on_says_which_tables_it_is_made_of():
    """A new export, copy or mail: its action in classification.USED (or NOT_MARKED), and its level in the audit log."""
    found = list(_actions())
    assert len(found) > 25
    for action, where, call in found:
        assert action in cl.USED or action in cl.NOT_MARKED, f"{where}: {action} is not in core/classification.USED"
        if action in cl.USED:
            assert re.search(r"classification\.detail\(|level=level", call), f"{where}: {action}'s audit record has no level"
    assert set(cl.USED) <= {a for a, _, _ in found}, "an action no longer written"
