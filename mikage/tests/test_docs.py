"""
The explanations (README.md, docs/, models/README.md): every link to a file
of the repository finds it, and every `#anchor` finds a heading there
(GitHub's anchors). README.md was split into docs/features/ and docs/admin/
on 2026-11-20 (docs/architecture.md); the settings file maker links into
them through its DOC_FILES.
"""
import glob
import os
import re
import unicodedata

from mikage.core import help_page

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
#: Anchors the settings file maker linked to before the split that name no heading (left as they were).
KNOWN_BROKEN = {"サーバー障害時のオフライン作業", "先読み"}


def slug(heading: str) -> str:
    text = heading.strip().lower().replace("`", "")
    return "".join(c for c in text if c in "-_ " or unicodedata.category(c)[0] in "LMN").replace(" ", "-")


def anchors(path: str) -> set:
    out, fence = set(), False
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.startswith("```"):
                fence = not fence
            elif not fence:
                m = re.match(r"^#+ (.+)$", line.rstrip("\n"))
                if m:
                    out.add(slug(m.group(1)))
    return out


def documents() -> list:
    found = [os.path.join(REPO, "README.md"), os.path.join(REPO, "models", "README.md")]
    found += glob.glob(os.path.join(REPO, "docs", "**", "*.md"), recursive=True)
    return sorted(found)


def test_every_link_finds_its_file_and_heading():
    problems = []
    for doc in documents():
        with open(doc, encoding="utf-8") as f:
            text = f.read()
        # (What stands in `…` is an example of writing, not a link.)
        for url in re.findall(r"\]\(([^)\s]+)\)", re.sub(r"`[^`\n]*`", "", text)):
            if re.match(r"^(https?:|mailto:)", url):
                continue
            path, _, frag = url.partition("#")
            target = os.path.normpath(os.path.join(os.path.dirname(doc), path)) if path else doc
            if not os.path.exists(target):
                problems.append(f"{os.path.relpath(doc, REPO)}: {url}（ファイルなし）")
                continue
            if frag and target.endswith(".md") and frag not in anchors(target):
                problems.append(f"{os.path.relpath(doc, REPO)}: {url}（見出しなし）")
    assert problems == []


def test_the_readme_lists_every_split_file():
    with open(os.path.join(REPO, "README.md"), encoding="utf-8") as f:
        readme = f.read()
    for path in glob.glob(os.path.join(REPO, "docs", "features", "*.md")) + glob.glob(os.path.join(REPO, "docs", "admin", "*.md")):
        assert f"]({os.path.relpath(path, REPO)})" in readme, path


def test_the_settings_file_maker_links_into_the_split_files():
    with open(os.path.join(REPO, "tools", "config_builder.html"), encoding="utf-8") as f:
        html = f.read()
    files = dict(re.findall(r'^  "([^"]+)": "([^"]+)",?$', html.split("const DOC_FILES = {", 1)[1].split("};", 1)[0], re.MULTILINE))
    docs = set(re.findall(r'doc: "([^"]+)"', html))
    assert docs <= set(files)
    for anchor in docs:
        path = os.path.join(REPO, files[anchor])
        assert os.path.exists(path), files[anchor]
        assert anchor in anchors(path) or anchor in KNOWN_BROKEN, f"{anchor} が {files[anchor]} になし"


def test_the_help_page_is_made_of_its_parts():
    """mikage/help/index.html = mikage/help/src/*.html joined (core/help_page.py; edit the parts)."""
    with open(help_page.made(), encoding="utf-8", newline="") as f:
        page = f.read()
    assert page == help_page.build() and page.rstrip().endswith("</html>")
    # One part per section (h2), in the page's order.
    names = help_page.parts()
    assert names[0] == "000-head.html" and names[-1] == "999-tail.html"
    for name in names[1:-1]:
        with open(os.path.join(help_page.SRC, name), encoding="utf-8") as f:
            assert f.read().startswith(f'<h2 id="{name.split("-", 1)[1][:-5]}"'), name


def test_the_help_page_is_made_anew_when_a_part_changed(tmp_path, monkeypatch):
    source = tmp_path / "src"
    source.mkdir()
    (source / "000-head.html").write_text("<body>\n", encoding="utf-8")
    monkeypatch.setattr(help_page, "SRC", str(source))
    monkeypatch.setattr(help_page, "PAGE", str(tmp_path / "index.html"))
    assert help_page.made() == str(tmp_path / "index.html")
    first = os.stat(tmp_path / "index.html").st_mtime_ns
    help_page.made()
    assert os.stat(tmp_path / "index.html").st_mtime_ns == first  # (left alone while it is what the parts make)
    (source / "010-start.html").write_text("<h2>はじめに</h2>\n", encoding="utf-8")
    help_page.made()
    assert (tmp_path / "index.html").read_text(encoding="utf-8") == "<body>\n<h2>はじめに</h2>\n"
    # In the plugin's zip: the page as it came, no parts.
    monkeypatch.setattr(help_page, "SRC", str(tmp_path / "none"))
    (tmp_path / "index.html").write_text("zip", encoding="utf-8")
    help_page.made()
    assert (tmp_path / "index.html").read_text(encoding="utf-8") == "zip"
