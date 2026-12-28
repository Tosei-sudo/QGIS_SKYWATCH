"""
scripts/compare_versions (two versions of MIKAGE used by the same steps): what is told of two runs, and what is not a
difference. The runs themselves need minutes and `unshare`: they are made by hand, before a refactoring is merged.
"""
import importlib.util
import os
import sys

import pytest

pytest.importorskip("numpy")
if sys.platform == "win32":
    pytest.skip("Linux だけの道具", allow_module_level=True)

TOOL = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "scripts", "compare_versions")


def load(name):
    spec = importlib.util.spec_from_file_location(f"compare_versions_{name}", os.path.join(TOOL, f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, TOOL)
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(TOOL)
    return module


@pytest.fixture(scope="module")
def compare():
    return load("compare")


RUN = """==== 1 プラグインを始める
[ドック A]
  QLabel 件数 3
[絵 ドック A] 1111
[絵 地図] aaaa
==== 2 ボタン「保存」
[要求]
  書き込み POST X/applyEdits adds=[1]
==== 3 ボタン「閉じる」
[ドック A] 閉じた
==== おわり 3 手順
"""


def compared(compare, tmp_path, new, alike=lambda a, b: False):
    paths = []
    for name, text in (("old", RUN), ("new", new)):
        paths.append(tmp_path / f"{name}.txt")
        paths[-1].write_text(text, encoding="utf-8")
    return compare.differences(*(compare.steps_of(str(p)) for p in paths), alike)


def test_the_same_run_has_no_difference(compare, tmp_path):
    assert compared(compare, tmp_path, RUN) == []
    # (A step more before: the numbers of the steps are not compared.)
    assert compared(compare, tmp_path, RUN.replace("==== 3 ", "==== 4 ")) == []


def test_a_word_a_request_and_a_step_are_told_with_their_step(compare, tmp_path):
    word, = compared(compare, tmp_path, RUN.replace("件数 3", "件数 4"))
    assert word.splitlines() == ["==== プラグインを始める", "    -  QLabel 件数 3", "    +  QLabel 件数 4"]
    request, = compared(compare, tmp_path, RUN.replace("[要求]\n  書き込み POST X/applyEdits adds=[1]\n", ""))
    assert request.startswith("==== ボタン「保存」\n    -[要求]")
    assert compared(compare, tmp_path, RUN.replace("==== 2 ボタン「保存」", "==== 2 問い「保存」 ▸ はい")) == [
        "- 前だけの手順 ==== ボタン「保存」", "+ 後だけの手順 ==== 問い「保存」 ▸ はい"]


def test_a_picture_that_differs_is_told_once_where_it_begins(compare, tmp_path):
    other = RUN.replace("[絵 地図] aaaa", "[絵 地図] bbbb")
    told, = compared(compare, tmp_path, other)
    assert told.startswith("==== プラグインを始める\n    絵がちがう: 地図") and "aaaa.png" in told and "bbbb.png" in told
    assert compared(compare, tmp_path, other, alike=lambda a, b: {a, b} == {"aaaa", "bbbb"}) == []


def test_a_hair_of_another_shade_is_not_seen_but_a_letter_is(compare, tmp_path):
    pytest.importorskip("qgis.PyQt.QtGui")
    from qgis.PyQt.QtGui import QColor, QImage

    def picture(name, spots=(), size=(100, 100)):
        image = QImage(*size, QImage.Format.Format_ARGB32)
        image.fill(QColor(200, 200, 200))
        for x, y, shade in spots:
            image.setPixelColor(x, y, QColor(shade, shade, shade))
        path = str(tmp_path / f"{name}.png")
        assert image.save(path)
        return path

    plain = picture("plain")
    assert compare.looks_the_same(plain, picture("hair", [(x, 5, 180) for x in range(20)]))
    assert compare.looks_the_same(plain, picture("speck", [(5, 5, 0)]))
    assert not compare.looks_the_same(plain, picture("spot", [(x, 5, 0) for x in range(4)]))
    assert not compare.looks_the_same(plain, picture("shade", [(x, y, 190) for x in range(100) for y in range(5)]))
    assert not compare.looks_the_same(plain, picture("larger", size=(100, 101)))
    assert not compare.looks_the_same(plain, str(tmp_path / "none.png"))


def test_ids_made_in_a_run_are_written_as_numbers():
    import random
    import secrets
    import uuid

    kept = uuid.uuid4, secrets.token_hex, secrets.token_urlsafe, secrets.choice, secrets.randbits
    from mikage.core.obs.model import new_object_id

    ids = load("ids")
    try:
        ids.steady()
        one, other, thing = str(uuid.uuid4()), uuid.uuid4().hex, new_object_id()
        said = ids.numbered(f"{one}、{other}、{thing}、{one}")
    finally:
        uuid.uuid4, secrets.token_hex, secrets.token_urlsafe, secrets.choice, secrets.randbits = kept
        random.seed()
    assert said == "<番号1>、<番号2>、OBJ-<番号3>、<番号1>"
