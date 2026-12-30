"""
The text of an article (core/knowledge/markdown.py): the cases of knowledge_markdown.json, which the page's reader is tested by too
(mikage-analysis tests/unit/knowledge-markdown.test.ts), and its HTML for QGIS's windows.
"""
from __future__ import annotations

import json
import os

import pytest

from mikage.core.knowledge.markdown import blocks_of, escaped, figures_of, html_of, plain, with_example

with open(os.path.join(os.path.dirname(__file__), "knowledge_markdown.json"), encoding="utf-8") as f:
    CASES = json.load(f)


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_a_text_is_read_as_the_cases_say(case):
    assert blocks_of(case["text"]) == case["blocks"] and plain(case["text"]) == case["plain"]


def test_what_is_typed_is_never_html():
    text = '## <b>x</b>\n\n[a&b](https://example.jp/?a="1"&b=2)\n\n![<i>](figure:KF-1)\n\n| <td> |\n| --- |\n| 1 |'
    out = html_of(text, lambda i: f'mikage-figure:{i}"')
    assert "<h3>&lt;b&gt;x&lt;/b&gt;</h3>" in out and "&lt;i&gt;" in out and "&lt;td&gt;" in out
    assert 'href="https://example.jp/?a=&quot;1&quot;&amp;b=2"' in out and 'src="mikage-figure:KF-1&quot;"' in out


def test_pictures_stand_two_a_row_and_one_not_read_yet_is_its_words():
    out = html_of("\n".join(f"![図{i}](figure:KF-{i})" for i in range(3)), {"KF-0": "a.png", "KF-1": "b.png"}.get)
    assert out.count("<tr>") == 2 and out.count("<img") == 2 and "図2" in out


def test_an_example_goes_last_under_its_heading():
    line = "![船尾 \\[SAR\\]](figure:KF-1)"
    assert escaped("船尾 [SAR]") == "船尾 \\[SAR\\]"
    assert with_example("", "KF-1", "船尾 [SAR]") == f"## 実例\n\n{line}"
    assert with_example("## 実例\n\n説明\n\n## 迷ったとき\n\nなし", "KF-1", "船尾 [SAR]") == f"## 実例\n\n説明\n\n{line}\n\n## 迷ったとき\n\nなし"
    two = with_example(f"## 実例\n{line}\n\n## 次", "KF-2", "二枚目")
    assert two == f"## 実例\n{line}\n![二枚目](figure:KF-2)\n\n## 次" and figures_of(two) == ["KF-1", "KF-2"]
    assert with_example(two, "KF-1", "同じ写真") == two
