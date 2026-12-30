"""
The text of an article (BODY): the part of Markdown ナレッジ keeps (docs/features/knowledge.md 「本文の書き方」 has it whole), read into
blocks, and those as HTML for QGIS's windows (Qt's rich text: tables with attributes, no style sheets of a page). The page reads
the same text by the same rules (mikage-analysis src/knowledge/markdown.ts); both are tested by the same cases
(mikage/tests/knowledge_markdown.json).

A block is a dict:
* {type: "heading", level: 2 | 3, text}, {type: "paragraph", text}, {type: "rule"}
* {type: "list", ordered, items: [{text, items?: [{text}], ordered?}]}: one list inside another at most
* {type: "table", head: [text], rows: [[text]]}
* {type: "note", tone: "note" | "warning", blocks}: 注意の枠
* {type: "figures", items: [{id, caption}]}: pictures on lines one after the other stand side by side

`text` is a list of runs {text, bold?: true, href?}; a line break is a "\\n" in a run. `<` and `>` never stand in it (they are kept
full width: ArcGIS takes them for HTML), so a quote is no `>`.
"""
from __future__ import annotations

import html
import re
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

#: An article's and a picture's address in a link: `[題名](knowledge:KN-7Q3KD9XM)`, `![説明](figure:KF-2M8XQ4RT)`.
ARTICLE, FIGURE = "knowledge:", "figure:"
#: The heading the pictures of 記録から実例に追加 go under.
EXAMPLES = "実例"
TONES = ("note", "warning")

_HEADING = re.compile(r"(#{1,6})\s+(.*?)\s*#*\s*$")
_ITEM = re.compile(r"(\s*)(?:([-*+])|(\d{1,3})[.)])\s+(.*)$")
_RULE = re.compile(r"\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_FIGURE = re.compile(r"\s*!\[((?:\\.|[^\]\\])*)\]\(figure:(KF-[0-9A-Za-z_-]{1,60})\)\s*$")
_NOTE = re.compile(r"\s*:::\s*(note|warning)\s*$")
_NOTE_END = re.compile(r"\s*:::\s*$")
_DIVIDER = re.compile(r"\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)*\|?\s*$")
_INLINE = re.compile(r"\\(?P<escaped>[\\`*_{}\[\]()#+\-.!|:~])|(?P<bold>\*\*)|\[(?P<words>(?:\\.|[^\]\\])*)\]\((?P<href>(?:https?://|knowledge:)[^\s()]+)\)")
_ESCAPED = re.compile(r"\\([\\`*_{}\[\]()#+\-.!|:~])")


def _unescaped(text: str) -> str:
    return _ESCAPED.sub(r"\1", text)


def escaped(text: str) -> str:
    """A plain text as it stands inside a line (a picture's 説明, a title in a link)."""
    return re.sub(r"([\\*\[\]|])", r"\\\1", " ".join(text.split()))


def _runs(text: str) -> list[dict[str, Any]]:
    """A line's text as runs: **bold**, links, the escaped marks."""
    out: list[dict[str, Any]] = []
    # (A mark without its other half is itself.)
    marks = [m.start() for m in _INLINE.finditer(text) if m["bold"]]
    paired = set(marks[:len(marks) // 2 * 2])
    bold, at = False, 0

    def put(words: str, href: str = "") -> None:
        if not words:
            return
        run: dict[str, Any] = {"text": words, **({"bold": True} if bold else {}), **({"href": href} if href else {})}
        if out and {k: v for k, v in out[-1].items() if k != "text"} == {k: v for k, v in run.items() if k != "text"}:
            out[-1]["text"] += words
        else:
            out.append(run)

    for m in _INLINE.finditer(text):
        put(text[at:m.start()])
        at = m.end()
        if m["escaped"]:
            put(m["escaped"])
        elif m["bold"]:
            if m.start() in paired:
                bold = not bold
            else:
                put("**")
        else:
            put(_unescaped(m["words"]).replace("**", "") or m["href"], m["href"])
    put(text[at:])
    return out


def _cells(line: str) -> list[str]:
    text = line.strip()
    text = text[1:] if text.startswith("|") else text
    text = text[:-1] if text.endswith("|") and not text.endswith("\\|") else text
    return [c.strip() for c in re.split(r"(?<!\\)\|", text)]


def _table_at(lines: Sequence[str], i: int) -> bool:
    return "|" in lines[i] and i + 1 < len(lines) and "-" in lines[i + 1] and bool(_DIVIDER.match(lines[i + 1])) and (
        len(_cells(lines[i])) == len(_cells(lines[i + 1])))


def _starts(lines: Sequence[str], i: int) -> bool:
    """Whether a block other than a paragraph begins at a line."""
    line = lines[i]
    return bool(not line.strip() or _HEADING.match(line) or _FIGURE.match(line) or _NOTE.match(line) or _NOTE_END.match(line) or _RULE.match(line)
                or _ITEM.match(line) or _table_at(lines, i))


def _list(lines: Sequence[str], i: int) -> tuple[dict[str, Any], int]:
    """The list that begins at a line, and the line after it: an item further in than the first one's marks is of a list inside."""
    first = _ITEM.match(lines[i])
    assert first is not None
    margin, ordered = len(first[1]), first[3] is not None
    items: list[dict[str, Any]] = []
    while i < len(lines):
        m = _ITEM.match(lines[i])
        if m is not None and not _RULE.match(lines[i]):
            inside = len(m[1]) >= margin + 2 and bool(items)
            if not inside and (m[3] is not None) != ordered:
                break
            if inside:
                items[-1].setdefault("items", []).append({"text": m[4]})
                items[-1].setdefault("ordered", m[3] is not None)
            else:
                items.append({"text": m[4]})
        elif lines[i].strip() and lines[i][:1] in " \t　":
            # A line further in goes on with the item before it.
            last = (items[-1].get("items") or items)[-1]
            last["text"] += "\n" + lines[i].strip()
        else:
            break
        i += 1
    for item in items:
        item["text"] = _runs(item["text"])
        for inner in item.get("items", ()):
            inner["text"] = _runs(inner["text"])
    return {"type": "list", "ordered": ordered, "items": items}, i


def _blocks(lines: Sequence[str], in_note: bool = False) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip() or _NOTE_END.match(line):
            i += 1
        elif (m := _HEADING.match(line)) is not None:
            out.append({"type": "heading", "level": 2 if len(m[1]) <= 2 else 3, "text": _runs(m[2])})
            i += 1
        elif _FIGURE.match(line):
            items = []
            while i < len(lines) and (m := _FIGURE.match(lines[i])) is not None:
                items.append({"id": m[2], "caption": _unescaped(m[1])})
                i += 1
            out.append({"type": "figures", "items": items})
        elif (m := _NOTE.match(line)) is not None and not in_note:
            end = next((k for k in range(i + 1, len(lines)) if _NOTE_END.match(lines[k])), len(lines))
            out.append({"type": "note", "tone": m[1], "blocks": _blocks(lines[i + 1:end], True)})
            i = end + 1
        elif _RULE.match(line):
            out.append({"type": "rule"})
            i += 1
        elif _ITEM.match(line):
            block, i = _list(lines, i)
            out.append(block)
        elif _table_at(lines, i):
            head = _cells(line)
            rows, i = [], i + 2
            while i < len(lines) and lines[i].strip() and "|" in lines[i]:
                rows.append((_cells(lines[i]) + [""] * len(head))[:len(head)])
                i += 1
            out.append({"type": "table", "head": [_runs(c) for c in head], "rows": [[_runs(c) for c in r] for r in rows]})
        else:
            words = [line.strip()]
            i += 1
            while i < len(lines) and not _starts(lines, i):
                words.append(lines[i].strip())
                i += 1
            out.append({"type": "paragraph", "text": _runs("\n".join(words))})
    return out


def blocks_of(text: str) -> list[dict[str, Any]]:
    """An article's text as blocks (see the module's text)."""
    return _blocks((text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ").split("\n"))


def figures_of(text: str) -> list[str]:
    """The ids of the pictures in a text, in their order, each once."""
    return list(dict.fromkeys(m[2] for line in (text or "").splitlines() if (m := _FIGURE.match(line)) is not None))


def _words(runs: Iterable[Mapping[str, Any]]) -> str:
    return "".join(r["text"] for r in runs)


def plain(text: str) -> str:
    """The words of a text alone, a line a block, item or row (search, a list's second line)."""
    out: list[str] = []

    def put(blocks: Iterable[Mapping[str, Any]]) -> None:
        for b in blocks:
            if b["type"] == "note":
                put(b["blocks"])
            elif b["type"] == "figures":
                out.extend(f["caption"] for f in b["items"] if f["caption"])
            elif b["type"] == "table":
                out.extend(" ".join(_words(c) for c in row) for row in [b["head"], *b["rows"]])
            elif b["type"] == "list":
                for item in b["items"]:
                    out.append(_words(item["text"]))
                    out.extend(_words(inner["text"]) for inner in item.get("items", ()))
            elif b["type"] != "rule":
                out.append(_words(b["text"]))

    put(blocks_of(text))
    return "\n".join(line for line in out if line.strip())


def with_example(text: str, figure: str, caption: str) -> str:
    """A text with a picture put last among those under 「実例」 (the heading made at the end when there is none)."""
    line = f"![{escaped(caption)}]({FIGURE}{figure})"
    lines = (text or "").rstrip().split("\n") if (text or "").strip() else []
    if figure in figures_of(text):
        return text
    start = next((i for i, x in enumerate(lines) if (m := _HEADING.match(x)) is not None and m[2].strip() == EXAMPLES), None)
    if start is None:
        return "\n".join([*lines, *([""] if lines else []), f"## {EXAMPLES}", "", line])
    end = next((i for i in range(start + 1, len(lines)) if _HEADING.match(lines[i])), len(lines))
    pictures = [i for i in range(start + 1, end) if _FIGURE.match(lines[i])]
    if pictures:
        return "\n".join([*lines[:pictures[-1] + 1], line, *lines[pictures[-1] + 1:]])
    while end > start + 1 and not lines[end - 1].strip():
        end -= 1
    rest = lines[end:]
    return "\n".join([*lines[:end], "", line, *([""] if rest and rest[0].strip() else []), *rest])


# ---- for QGIS's windows ------------------------------------------------------------------------------------


def _html_runs(runs: Iterable[Mapping[str, Any]]) -> str:
    out = []
    for r in runs:
        words = html.escape(r["text"], quote=False).replace("\n", "<br>")
        words = f"<b>{words}</b>" if r.get("bold") else words
        out.append(f'<a href="{html.escape(r["href"])}">{words}</a>' if r.get("href") else words)
    return "".join(out)


def _html_list(block: Mapping[str, Any]) -> str:
    def items(of: Mapping[str, Any]) -> str:
        tag = "ol" if of.get("ordered") else "ul"
        return f"<{tag}>" + "".join(f"<li>{_html_runs(x['text'])}{items(x) if x.get('items') else ''}</li>" for x in of["items"]) + f"</{tag}>"

    return items(block)


def html_of(text: str, picture: Callable[[str], Optional[str]] = lambda _id: None, width: int = 240, line: str = "#c5cbd3", head: str = "#eef1f5",
            tones: Optional[Mapping[str, str]] = None) -> str:
    """
    An article's text for a QTextBrowser. `picture(id)`: the address its picture is asked by (None: not read yet, or none; its
    説明 stands alone), drawn `width` px wide, two a row; `line`, `head`, `tones`: the colours of a table's lines, its head and
    the 注意の枠.
    """
    tones = tones or {"note": "#eef4ff", "warning": "#fff6e5"}

    def figure(item: Mapping[str, str]) -> str:
        source = picture(item["id"])
        shown = f'<a href="{FIGURE}{item["id"]}"><img src="{html.escape(source)}" width="{width}"></a><br>' if source else ""
        return f'<td valign="top" width="{width + 12}">{shown}{html.escape(item["caption"], quote=False)}</td>'

    def of(block: Mapping[str, Any]) -> str:
        kind = block["type"]
        if kind == "heading":
            return f"<h{block['level'] + 1}>{_html_runs(block['text'])}</h{block['level'] + 1}>"
        if kind == "paragraph":
            return f"<p>{_html_runs(block['text'])}</p>"
        if kind == "rule":
            return "<hr>"
        if kind == "list":
            return _html_list(block)
        if kind == "note":
            return (f'<table width="100%" cellpadding="8" cellspacing="0" bgcolor="{tones[block["tone"]]}"><tr><td>'
                    + "".join(of(b) for b in block["blocks"]) + "</td></tr></table>")
        if kind == "figures":
            items = block["items"]
            return "<table cellspacing=\"0\" cellpadding=\"4\">" + "".join(
                "<tr>" + "".join(figure(f) for f in items[i:i + 2]) + "</tr>" for i in range(0, len(items), 2)) + "</table>"
        heads = "".join(f'<th align="left" bgcolor="{head}">{_html_runs(c)}</th>' for c in block["head"])
        rows = "".join("<tr>" + "".join(f"<td>{_html_runs(c)}</td>" for c in r) + "</tr>" for r in block["rows"])
        return (f'<table border="1" cellspacing="0" cellpadding="5" style="border-collapse: collapse; border-color: {line};" width="100%">'
                f"<tr>{heads}</tr>{rows}</table>")

    return "".join(of(b) for b in blocks_of(text))


__all__ = ["ARTICLE", "EXAMPLES", "FIGURE", "TONES", "blocks_of", "escaped", "figures_of", "html_of", "plain", "with_example"]
