"""
A thing in one word (分類名(名前), tsudo 2026-12-25: 「観測記録の名前に加えて、分類の一番細かい分類名を使いたい。つまり、〇〇(個体名)」):
its finest class with its own name in brackets, いずも型(かが). The one rule for wherever a thing is said by itself: the
通報 (`objectTitle`) and the notice as a record is saved, the labels on the map and on the report's map, the exports'
column `objectTitle`. mikage-analysis has the same rule for its maps (src/obs/title.ts): change both.

Only shown, never kept: OBJECT_NAME stays the name alone (it tells which thing a record is of: same_thing.py), KIND the
class alone. Where the class has a column of its own beside the name (the lists, the tables), the name stays alone.
"""
from __future__ import annotations

from typing import Any

from .taxonomy import path_of

#: A thing's name when it has neither a name nor a class (book.default_name).
NAMELESS = "対象物"


def title_of(kind: str, name: str) -> str:
    """
    A thing's finest class and its name: 「いずも型(かが)」. The class alone for one without a name of its own (none, or a
    class's of its path: given when none was typed); the name alone when it says the class already (格納庫, 第3格納庫) or
    there is no class.
    """
    path, name = path_of(kind), (name or "").strip()
    if not path:
        return name
    leaf = path[-1]
    if not name or name == NAMELESS or name in path:
        return leaf
    return name if leaf in name else f"{leaf}({name})"


def thing_title(o: Any) -> str:
    """A record's thing (title_of its `kind`, its `object_name`)."""
    return title_of(o.kind, o.object_name)
