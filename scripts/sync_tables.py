"""
Everything made from the table definitions (tools/arcgis/mikage_schema.py), written again after a table or a column is
added or changed there:

    python3 scripts/sync_tables.py            # writes the files that differ, and tells which
    python3 scripts/sync_tables.py --check    # writes nothing; the exit code is 1 when a file differs

- docs/admin/esri-tables.md: each table's rows (属性名・エイリアス・型・役割), its line in 「テーブルの一覧」 and in 「推奨の
  インデックス」. What a column holds (「中身」) is written there by hand and kept; a new row, or a new table's section,
  comes with TO_WRITE in its place.
- mikage/core/training/table_columns.py: the columns of the services of the 練習モード (core/training/sample.py).
- tools/config_builder.html: the constants (the plugin's own default names by role, which test_arcgis_tools.py compares
  with the definitions).

mikage/tests/test_sync_tables.py fails while one of them is behind.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tools", "arcgis")]

import mikage_schema as schema  # noqa: E402

DOCUMENT = os.path.join("docs", "admin", "esri-tables.md")
COLUMNS = os.path.join("mikage", "core", "training", "table_columns.py")
BUILDER = os.path.join("tools", "config_builder.html")
#: What stands in the document until someone writes it.
TO_WRITE = "（ここに書く）"

SHAPES = {None: "なし", "POLYGON": "ポリゴン", "POINT": "ポイント", "POLYLINE": "ライン", "MULTIPATCH": "マルチパッチ"}
TYPES = {"DATE": "Date", "DOUBLE": "Double", "LONG": "Integer", "SHORT": "SmallInteger"}
HEADER = "| 属性名 | エイリアス | 型 | 中身 | 役割 |\n| --- | --- | --- | --- | --- |\n"


# ---------------------------------------------------------------- the document

def slug(heading: str) -> str:
    """GitHub's anchor of a heading."""
    text = heading.strip().lower().replace("`", "")
    return "".join(c for c in text if c in "-_ " or unicodedata.category(c)[0] in "LMN").replace(" ", "-")


def _cells(line: str) -> list[str]:
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]


def _rows(part: str, start: str) -> tuple[int, int, list[list[str]]]:
    """The rows of a table in the text, from the first to the last that begins with `start`: where they are, and the cells of each."""
    lines = list(re.finditer(r"^\| .*\|\n", part, re.MULTILINE))
    named = [k for k, m in enumerate(lines) if m[0].startswith(start)]
    if not named:
        return -1, -1, []
    lines = lines[named[0]:named[-1] + 1]
    return lines[0].start(), lines[-1].end(), [_cells(m[0]) for m in lines]


def _line(*cells: str) -> str:
    return "| " + " | ".join(cells) + " |\n"


def _columns_of(table: schema.Table, part: str) -> str:
    """A table's section with its rows as defined: what each column holds is kept, and a row of no column (「（`TLE`）」: another way) after its own."""
    start, end, rows = _rows(part, "| `")
    written, after, name = {}, {}, ""
    for cells in rows:
        if cells[0].startswith("`"):
            name = cells[0]
            written[name] = cells
        else:
            after[name] = after.get(name, "") + _line(*cells)
    lines = ""
    for f in table.fields:
        name = f"`{f.name}`"
        kind = f"String({f.length})" if f.type == "TEXT" else TYPES[f.type]
        was = written.get(name, ["", "", "", TO_WRITE, ""])
        lines += _line(name, f.alias, f"`{kind}`", was[3], _role(table, f, was[4])) + after.get(name, "")
    if start < 0:
        return part.rstrip("\n") + "\n\n" + HEADER + lines + "\n"
    return part[:start] + lines + part[end:]


def _role(table: schema.Table, f: schema.F, written: str) -> str:
    """「役割」: the definition's (地名検索's last cell is about the settings, written by hand)."""
    if table.name == "TBL_PLACE_NAME":
        return written or TO_WRITE
    return f"`{f.role}`" if f.role else ""


def _overview(part: str) -> str:
    start, end, rows = _rows(part, "| [`TBL_")
    kept = {re.search(r"TBL_\w+", cells[0])[0]: cells for cells in rows}
    lines = ""
    for t in schema.TABLES:
        shape, access = SHAPES[t.geometry], "書き込み" if t.writable else "読み"
        _name, was_shape, was_access, holds, setting = kept.get(t.name, ("", shape, access, TO_WRITE, f"`{t.setting}`"))
        lines += _line(f"[`{t.name}`](#{slug(f'`{t.name}`（{t.title}）')})", was_shape if was_shape.startswith(shape) else shape,
                       was_access if was_access.startswith(access) else access, holds, setting)
    return part[:start] + lines + part[end:]


def _indexes(part: str) -> str:
    start, end, rows = _rows(part, "| `TBL_")
    uses = {(cells[0], cells[1]): cells[2] for cells in rows}
    wanted = [(f"`{t.name}`", f"`{f}`") for t in schema.TABLES for f in t.indexes]
    kept = [pair for pair in uses if pair in wanted]
    for i, pair in enumerate(wanted):
        if pair not in kept:  # after the one before it in the definitions
            kept.insert(kept.index(wanted[i - 1]) + 1 if i else 0, pair)
    return part[:start] + "".join(_line(*pair, uses.get(pair, TO_WRITE)) for pair in kept) + part[end:]


def document(text: str) -> str:
    """docs/admin/esri-tables.md as the definitions have it."""
    parts = re.split(r"(?=^### )", text, flags=re.MULTILINE)
    named = {m[1]: i for i, part in enumerate(parts) if (m := re.match(r"### `(TBL_\w+)`", part))}
    gone = sorted(set(named) - set(schema.BY_NAME))
    if gone:
        raise SystemExit(f"{DOCUMENT} の {'・'.join(gone)} は定義にない表。節を消す")
    sections = {}
    for t in schema.TABLES:
        heading = f"### `{t.name}`（{t.title}）\n"
        part = parts[named[t.name]] if t.name in named else f"{heading}\n{TO_WRITE}\n\n"
        sections[t.name] = _columns_of(t, heading + part.split("\n", 1)[1])
    out = []
    first, last = min(named.values()), max(named.values())
    for i, part in enumerate(parts):
        if first <= i <= last:
            if i == first:
                out.extend(sections.values())
            continue
        out.append(_overview(part) if part.startswith("### テーブルの一覧\n") else _indexes(part) if part.startswith("### 推奨のインデックス\n") else part)
    return "".join(out)


# ---------------------------------------------------------------- the columns of the practice's services

KINDS = {"TEXT": "S", "DATE": "T", "DOUBLE": "D", "LONG": "I", "SHORT": "F"}


def _wrapped(items: list[str], indent: str, width: int = 140) -> str:
    lines = [indent]
    for item in items:
        if len(lines[-1]) + len(item) > width and lines[-1] != indent:
            lines[-1] = lines[-1].rstrip()
            lines.append(indent)
        lines[-1] += item + " "
    return "\n".join(line.rstrip() for line in lines)


def columns() -> str:
    """mikage/core/training/table_columns.py."""
    out = ['"""\nThe columns of MIKAGE\'s Esri tables, for the services of the 練習モード (sample.py): the type of each, a text with its length.\n\n'
           'Made by scripts/sync_tables.py from tools/arcgis/mikage_schema.py: a column is added there, not here.\n"""\n'
           "from __future__ import annotations\n\nfrom typing import Any\n\n"
           'S, I, D, T, F = "string", "integer", "double", "date", "smallinteger"\n\n\n'
           "def _s(length: int) -> dict[str, Any]:\n"
           '    return {"type": S, "length": length}\n\n\n'
           "COLUMNS: dict[str, dict[str, Any]] = {\n"]
    for t in schema.TABLES:
        items = [f'"{f.name}": {f"_s({f.length})" if f.type == "TEXT" else KINDS[f.type]},' for f in t.fields]
        out.append(f"    # {t.title}\n    \"{t.name}\": {{\n{_wrapped(items, ' ' * 8)}\n    }},\n")
    return "".join(out) + "}\n"


# ---------------------------------------------------------------- all of them

def builder(text: str) -> str:
    """tools/config_builder.html with the plugin's constants."""
    from mikage.tests.test_config_builder import with_constants
    return with_constants(text)


def made() -> dict[str, str]:
    """Each file as it is to be, by its path."""
    out = {COLUMNS: columns()}
    for path, make in ((DOCUMENT, document), (BUILDER, builder)):
        with open(os.path.join(ROOT, path), encoding="utf-8", newline="") as f:
            out[path] = make(f.read())
    return out


def behind() -> dict[str, str]:
    """The files that are not as they are to be."""
    out = {}
    for path, text in made().items():
        full = os.path.join(ROOT, path)
        if not os.path.exists(full):
            out[path] = text
            continue
        with open(full, encoding="utf-8", newline="") as f:
            if f.read() != text:
                out[path] = text
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="書かずに、違うファイルだけを知らせる")
    check = parser.parse_args().check
    files = behind()
    for path, text in files.items():
        if not check:
            with open(os.path.join(ROOT, path), "w", encoding="utf-8", newline="") as f:
                f.write(text)
        print(("違う: " if check else "書いた: ") + path)
        if TO_WRITE in text:
            print(f"  「{TO_WRITE}」の所に、中身を書く")
    if not files:
        print("どれも表の定義のとおり")
    return 1 if check and files else 0


if __name__ == "__main__":
    sys.exit(main())
