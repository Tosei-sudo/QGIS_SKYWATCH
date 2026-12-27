"""What a report of 「不具合・要望の連絡」 is made of (core/feedback.py): the error's key and title, the last operations, the context."""
import json

from mikage.core import feedback
from mikage.core.audit import AuditLog
from mikage.core.feedback import ErrorReport, context_of, error_key, error_of_message, error_of_traceback, last_operations, operation_text

TRACEBACK = """Traceback (most recent call last):
  File "/usr/share/qgis/python/qgis/utils.py", line 10, in run
    f()
  File "{root}/mikage/ui/request_dock.py", line {line}, in _render
    self.table.item(r, 0).text()
AttributeError: 'NoneType' object has no attribute 'text'


Python version: 3.12.3
QGIS version: 3.34.4
"""


def test_the_same_error_met_by_two_people_has_the_same_key():
    a = error_of_message("「横須賀 3」の保存に失敗: サーバーが保存を受け付けない（12 件、\\\\server\\share\\a.tif）［E305］", "観測記録")
    b = error_of_message("「呉」の保存に失敗: サーバーが保存を受け付けない（3 件、D:\\work\\b.tif）［E305］", "観測記録")
    assert a.code == "E305" and "［" not in a.text and a.shown.endswith("［E305］")
    assert a.key == b.key and len(a.key) == 16
    # Another code, another dock or other words: another error.
    assert len({a.key, ErrorReport("E301", a.where, a.text).key, ErrorReport("E305", "撮像依頼", a.text).key,
                ErrorReport("E305", a.where, "削除に失敗").key}) == 4
    assert error_of_message("保存した") is None and error_key("", " ") == ""


def test_a_traceback_is_known_by_its_place_and_kind():
    a = error_of_traceback("x\n" + TRACEBACK.format(root="C:/Users/a/python/plugins", line=120))
    b = error_of_traceback(TRACEBACK.format(root="D:/qgis", line=131))
    assert a.text == "AttributeError: 'NoneType' object has no attribute 'text'" and a.code == ""
    assert a.detail.startswith("Traceback") and "Python version" not in a.detail
    assert a.key == b.key and a.key != error_of_traceback(TRACEBACK.format(root="C:", line=1).replace("_render", "_draw")).key
    assert error_of_traceback("warning") is None
    long = error_of_traceback(TRACEBACK.format(root="C:", line=1).replace("    f()\n", "    f()\n" * 2000))
    assert len(long.detail) <= feedback.DETAIL_CHARS and long.detail.endswith("'text'") and long.key


def test_the_title_is_one_short_line():
    assert ErrorReport("E101", "観測記録", "記録の取得に失敗:\n サーバーに接続不可").title == "観測記録: 記録の取得に失敗: サーバーに接続不可"
    assert ErrorReport("E101", "観測記録", "観測記録の取得に失敗").title == "観測記録の取得に失敗"
    assert len(ErrorReport("", "", "あ" * 300).title) == feedback.TITLE_CHARS


def test_the_last_operations_are_short_and_name_nobody(tmp_path):
    log = AuditLog(str(tmp_path), user="tsudo", computer="PC-01")
    log.put("edit", "", {"url": "https://gis.example.co.jp/arcgis/rest/services/Obs/FeatureServer/0/applyEdits", "layer": "観測記録",
                         "params": {"adds": json.dumps([{"attributes": {"NOTE": "秘密の備考", "OBS_ID": "x"}}])},
                         "answer": {"addResults": [{"success": True, "objectId": 7}]}})
    log.put("export", "catalog", {"target": "https://gis.example.co.jp/arcgis/rest/services/Cat/MapServer/3?token=abc", "count": 12})
    log.put("error", "message", {"target": "観測記録", "result": "error", "error": "保存に失敗 token=abcdef ［E305］"})
    log.write_queued()
    found = last_operations(str(tmp_path))
    assert len(found) == 3
    assert found[0].split(" ", 1)[1] == "edit add 観測記録 ok 1 件" and "Cat/MapServer/3" in found[1] and "12 件" in found[1]
    assert "E305" in found[2]
    assert not any(word in line for line in found for word in ("tsudo", "PC-01", "秘密", "abc"))
    assert last_operations(str(tmp_path), 1) == found[-1:]
    # This QGIS's own only, when its session is given; no folder, no lines.
    assert last_operations(str(tmp_path), session="other") == [] and last_operations(str(tmp_path / "none")) == []
    assert len(last_operations(str(tmp_path), session=log.session)) == 3
    assert len(operation_text({"kind": "error", "error": "あ" * 999})) == feedback.OPERATION_CHARS


def test_the_context_keeps_within_its_size():
    whole = context_of("1.2", "3.34.4", "Windows 10", ErrorReport("E101", "", "接続不可", ""), ("S1A_1", "横須賀"), ["a", "b"])
    assert whole == {"version": "1.2", "qgis": "3.34.4", "os": "Windows 10", "error": "接続不可［E101］", "image": {"id": "S1A_1", "name": "横須賀"},
                     "log": ["a", "b"]}
    assert context_of() == {}
    lines = [f"{i:03d} " + "x" * 600 for i in range(20)]
    cut = context_of("1.2", error=ErrorReport("", "", "e", "d" * 4000), log=lines)
    assert len(json.dumps(cut, ensure_ascii=False)) <= feedback.CONTEXT_CHARS + 200 and cut["log"][-1] == lines[-1] and len(cut["log"]) < 20
    assert feedback.new_ticket_id().startswith("TK-") and len(feedback.new_comment_id()) == 11
