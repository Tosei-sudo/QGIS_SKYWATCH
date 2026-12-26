"""
A thing in one word (分類名(名前), tsudo 2026-12-25: 「観測記録の名前に加えて、分類の一番細かい分類名を使いたい。つまり、〇〇(個体名)」):
its finest class with its own name in brackets, いずも型(かが). The one rule for wherever a thing is said by itself: the
通報 (`objectTitle`) and the notice as a record is saved, the labels on the map and on the report's map, the exports'
column `objectTitle`. mikage-analysis has the same rule for its maps (src/obs/title.ts): change both.

A class whose own name says nothing by itself (a 派生型 「改良型」 of 〇〇級) is said with the class above, 「〇〇級 改良型(名前)」
(tsudo 2026-12-26), at the levels the classification says so (「上の分類名も表示」, Taxon.parent_name_levels): ClassNames,
for wherever a class is said by itself (the candidates of a record too).

Only shown, never kept: OBJECT_NAME stays the name alone (it tells which thing a record is of: same_thing.py), KIND the
class alone. Where the class has a column of its own beside the name (the lists, the tables), the name stays alone.
"""
from __future__ import annotations

from typing import Any, Iterable, Sequence

from .taxonomy import Taxon, path_of

#: A thing's name when it has neither a name nor a class (book.default_name).
NAMELESS = "対象物"


class ClassNames:
    """
    How the classes of a classification are called by themselves (without one: by their own names). A level is the one
    `level_name` finds: named by the nearest class on the path that names it, and that class says whether it is called
    with the class above.
    """

    def __init__(self, taxa: Iterable[Taxon] = ()):
        #: The classes that name levels: the names, and those called with the class above.
        self._levels = {tuple(t.path): (t.levels, frozenset(t.parent_name_levels or ())) for t in taxa if t.levels}
        self._any = any(above for _, above in self._levels.values())

    def _with_above(self, path: Sequence[str], depth: int) -> bool:
        """Whether the class at a depth (0 the root) of a path is called with the one above it."""
        for d in range(depth + 1, 0, -1):
            levels, above = self._levels.get(tuple(path[:d]), ((), frozenset()))
            if depth < len(levels) and levels[depth]:
                return levels[depth] in above
        return False

    def above(self, path: Sequence[str]) -> list[str]:
        """The names of the classes above said before a class's own: those its level (and theirs, in turn) asks for."""
        out: list[str] = []
        depth = len(path) - 1
        while self._any and depth > 0 and self._with_above(path, depth):
            depth -= 1
            out.insert(0, path[depth])
        return out

    def of(self, path: Sequence[str]) -> str:
        """A class by itself: 「いずも型」, 「〇〇級 改良型」 ('' for none)."""
        return _joined(self.above(path), path[-1]) if path else ""

    def title(self, kind: str, name: str) -> str:
        """
        A thing's finest class and its name: 「いずも型(かが)」, 「〇〇級 改良型(かが)」. The class alone for one without a name of
        its own (none, or a class's of its path: given when none was typed); the name in the class's place when it says
        the class already (格納庫, 第3格納庫; 改良型, 〇〇級 改良型-1); the name alone when there is no class.
        """
        path, name = path_of(kind), (name or "").strip()
        if not path:
            return name
        if not name or name == NAMELESS or name in path:
            return self.of(path)
        return _joined(self.above(path), name) if path[-1] in name else f"{self.of(path)}({name})"

    def thing(self, o: Any) -> str:
        """A record's thing (title of its `kind`, its `object_name`)."""
        return self.title(o.kind, o.object_name)

    def candidate(self, c: Any) -> str:
        """A candidate (candidates.KindCandidate, size_match.SizeCandidate): the individual's name, else its class by itself."""
        return c.member or self.of(c.path)


def _joined(above: Sequence[str], own: str) -> str:
    """A name after those above it, without the ones it says already (F-15 > F-15J: F-15J)."""
    for name in reversed(above):
        if name not in own:
            own = f"{name} {own}"
    return own


#: Every class by its own name alone (no classification at hand).
OWN_NAMES = ClassNames()

