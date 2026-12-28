"""
What one row of an import comes to (a class, a record, an info, an area), in one shape for the five importers
(core/obs/taxonomy_import.py, record_import.py, external_import.py, core/reference_import.py, area_import.py): each
judges a file's rows one after another, keeps its own words for what they come to (`action`: its dialog, its file of
results and its API say them), and gives here

- `comes_to`: NEW, UPDATE, REMOVE, SAME (there already as it is), LEFT (left out though nothing is wrong with it: a
  duplicate, one a person changed) or ERROR (left out for what is wrong with it); `written`, whether it is saved
- `reason`: why it is left out, in a line; `warnings`: what is told and stops nothing

`Said` is a row while it is read: what is wrong with it, what is told.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, ClassVar, Iterable, Mapping, Sequence

NEW, UPDATE, REMOVE, SAME, LEFT, ERROR = "new", "update", "remove", "same", "left", "error"


class ImportRow:
    """The base of an importer's rows (dataclasses with `action`, `reason` and `warnings`, or properties of these names)."""

    #: What each of the importer's own words comes to.
    COMES_TO: ClassVar[Mapping[str, str]] = {}
    action: Any

    @property
    def comes_to(self) -> str:
        return self.COMES_TO[self.action]

    @property
    def written(self) -> bool:
        """Whether the import saves it."""
        return self.comes_to in (NEW, UPDATE, REMOVE)


@dataclass
class Said:
    """A row while it is read: `problems` keep it out, `warnings` are told beside it."""
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def reason(self) -> str:
        return "、".join(self.problems)


def counted(rows: Iterable[ImportRow], words: Iterable[str]) -> dict[str, int]:
    """How many rows came to each of the importer's words (in the words' order, 0 too)."""
    out = {w: 0 for w in words}
    for r in rows:
        out[r.action] += 1
    return out


def joined(counts: Mapping[str, int], labels: Mapping[str, str], mark: str = "・", unit: str = "") -> str:
    """The counts that are not 0, in a line: 「新規 3・更新 1」."""
    return mark.join(f"{labels[w]} {n}{unit}" for w, n in counts.items() if n)


__all__: Sequence[str] = ["ERROR", "ImportRow", "LEFT", "NEW", "REMOVE", "SAME", "Said", "UPDATE", "counted", "joined"]
