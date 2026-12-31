"""
The help page 「使い方（ヘルプ）」 (help/index.html), made of its parts in help/src/: one file per section, joined in the
order of their names, so a change to one section touches one small file (2026-11-20, docs/architecture.md).

The page is not kept in Git: `made()` makes it where the parts are (a checkout of the repository) when it is not there
or no longer what they make. The plugin's zip carries the page itself, without the parts (scripts/build_zip.py).

The page stays one HTML file with nothing from outside: it opens as it is in a browser and in the plugin. Edit the
parts, never index.html.

The section 「エラーコード一覧」 (src/105-errors.html) has its tables made here from errors.py (CODES, KINDS) where the
part says `<!-- error-codes -->`.
"""
from __future__ import annotations

import html
import os

from . import errors

HELP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "help")
SRC = os.path.join(HELP, "src")
PAGE = os.path.join(HELP, "index.html")
#: Where the part 「エラーコード一覧」 takes its tables.
MARK = "<!-- error-codes -->"


def parts() -> list[str]:
    return sorted(f for f in os.listdir(SRC) if f.endswith(".html"))


def by_kind() -> list[tuple[str, str, list]]:
    """(anchor, title, codes) of each kind of cause that has codes, in the order of the codes."""
    out = []
    for digit, (anchor, title) in errors.KINDS.items():
        codes = [c for c in errors.CODES.values() if c.code[1] == digit]
        if codes:
            out.append((anchor, title, codes))
    return out


def code_tables() -> str:
    """The tables of 「エラーコード一覧」: a subsection (h3) per kind, a row per code (its anchor is the code)."""
    e = html.escape
    out = []
    for anchor, title, codes in by_kind():
        out.append(f'<h3 id="{anchor}">{e(title)}</h3>\n<table class="codes">\n'
                   "<tr><th>コード</th><th>画面の表示</th><th>原因</th><th>対処</th></tr>\n")
        for c in codes:
            out.append(f'<tr><td class="code"><a name="{c.code}">{c.code}</a></td><td>{e(c.text)}</td><td>{e(c.cause)}</td><td>{e(c.remedy)}</td></tr>\n')
        out.append("</table>\n")
    if errors.RETIRED:
        out.append("<p>使用されなくなったコード（他の原因には使用しません）: "
                   + "、".join(f"{e(k)}（{e(v)}）" for k, v in sorted(errors.RETIRED.items())) + "</p>\n")
    return "".join(out)


def build() -> str:
    out = []
    for name in parts():
        with open(os.path.join(SRC, name), encoding="utf-8", newline="") as f:
            text = f.read()
        if MARK in text:
            text = text.replace(MARK, MARK + "\n" + code_tables(), 1)
        out.append(text)
    return "".join(out)


def read(path: str) -> str:
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return f.read()
    except OSError:
        return ""


def made() -> str:
    """The page's file: made anew where its parts are and it is not what they make; the one that came in the zip otherwise."""
    if not os.path.isdir(SRC):
        return PAGE
    page = build()
    if read(PAGE) != page:
        part = f"{PAGE}.{os.getpid()}.part"  # (several tests, or two QGIS, at once)
        with open(part, "w", encoding="utf-8", newline="") as f:
            f.write(page)
        os.replace(part, PAGE)
    return PAGE
