"""
Other people's text in a tooltip goes through ui/docks.plain_tip (#546): Qt
reads a tooltip as HTML when its first line looks like it (a tag, `&lt;`),
so a name or a note written as `Fleet <b>X</b>` showed bold with the tag
gone and the lines run together, and `<img src=…>` read a file.

Read from the source: a tooltip whose text uses a value that is usually
written by people (a name, a note, a title, a classification's kind…) and
does not go through plain_tip is named here. The words are a guess: a value
under another name is not found, and one that is the program's own may be
let through below with its reason.
"""
import ast
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent

#: Attributes that usually hold text people write (the tables of organizations, areas, taxonomy, requests, satellites…).
PERSON_ATTRIBUTES = {
    "note", "notes", "name", "name_en", "kana", "aliases", "description", "summary", "title", "label", "reference", "place", "memo",
    "comment", "reason", "area_name", "problems", "member", "members", "updated_by", "recorded_by", "owner",
}
#: Plain names of the same.
PERSON_NAMES = {"name", "names", "title", "note", "label"}
#: Functions whose answer carries such text.
PERSON_FUNCTIONS = {"kind_of", "level_name", "squint_title", "origin_text", "source_text", "where_tip", "_image_tip", "facts_of", "label_of"}
#: The program's own words under those names: (file, what was found) → why it may be as it is.
ALLOWED = {
    ("features/rendering.py", ".label"): "描画の設定の名前（プログラムの決まった言葉）",
    ("ui/coordinate_box.py", "label"): "座標の表し方の名前（プログラムの決まった言葉）",
}


def _found(node: ast.AST) -> set:
    """The people's values a tooltip's text uses, outside plain_tip(…) (an `a if b else c` by a and c only)."""
    out = set()

    def walk(n: ast.AST) -> None:
        if isinstance(n, ast.Call):
            f = n.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            if name in ("plain_tip", "toolTip"):
                return
            if name in PERSON_FUNCTIONS:
                out.add(name + "()")
        if isinstance(n, ast.IfExp):
            walk(n.body)
            walk(n.orelse)
            return
        if isinstance(n, ast.Attribute) and n.attr in PERSON_ATTRIBUTES:
            out.add("." + n.attr)
        if isinstance(n, ast.Name) and n.id in PERSON_NAMES:
            out.add(n.id)
        for child in ast.iter_child_nodes(n):
            walk(child)

    walk(node)
    return out


def tooltips_without_plain_tip(root: pathlib.Path = ROOT) -> list:
    """(file, line, what was found, the text's source) of each such tooltip in the plugin's screens."""
    out = []
    for path in sorted((root / "ui").rglob("*.py")) + sorted((root / "features").rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        where = path.relative_to(root).as_posix()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "setToolTip" and node.args:
                found = {f for f in _found(node.args[-1]) if (where, f) not in ALLOWED}
                if found:
                    out.append((where, node.lineno, sorted(found), ast.get_source_segment(source, node.args[-1])))
    return out


def test_other_people_s_text_in_a_tooltip_goes_through_plain_tip():
    found = tooltips_without_plain_tip()
    assert found == [], "\n".join(f"{w}:{n} {f}: {s[:120]}" for w, n, f, s in found)


@pytest.mark.parametrize("text, caught", [
    ('item.setToolTip(0, "\\n".join(t for t in (o.name_en, o.kana, o.note) if t))', [".kana", ".name_en", ".note"]),
    ('item.setToolTip(self.tr("「{n}」に").format(n=hit.name))', [".name"]),
    ('box.setToolTip(f"分類「{kind_of(at)}」の値")', ["kind_of()"]),
    ('item.setToolTip(plain_tip(o.note))', []),
    ('item.setToolTip(self.tr("決まった文"))', []),
    ('b.setToolTip(plain_tip(name) if short != name else "")', []),
    ('b.setToolTip(other.toolTip())', []),
])
def test_the_check_finds_what_it_is_meant_to(tmp_path, text, caught):
    (tmp_path / "ui").mkdir()
    (tmp_path / "features").mkdir()
    (tmp_path / "ui" / "a.py").write_text(text + "\n", encoding="utf-8")
    assert [f for _w, _n, f, _s in tooltips_without_plain_tip(tmp_path)] == ([caught] if caught else [])


def test_plain_tip_shows_the_text_as_written():
    pytest.importorskip("qgis.core")
    from qgis.testing import start_app

    start_app()
    from qgis.PyQt.QtCore import Qt
    from qgis.PyQt.QtGui import QTextDocument

    from mikage.ui.docks import plain_tip

    for text in ("Fleet <b>X</b>\nだいいちしえんぐん", "<img src='//server/share/a.png'>", "A &lt; B", "a & b < c"):
        tip = plain_tip(text)
        doc = QTextDocument()
        doc.setHtml(tip) if Qt.mightBeRichText(tip) else doc.setPlainText(tip)
        assert doc.toPlainText().replace("\u2028", "\n") == text
    assert plain_tip("第1支援群\nメモ") == "第1支援群\nメモ"
