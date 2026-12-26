"""
長さからの候補 (tsudo 2026-12-02): the classes (型) and known individuals a new
record may be of, by the length measured (2–4 points, or typed) against the
classification's 全長, the nearest first. Not the same thing seen before
(同一候補, flows.match_candidates): what kind of thing it is.

A class is offered by its own 全長 (one that only inherits its parent's is
the parent's); a known individual by its own 全長 when it differs from its
class's (several individuals of one class with the same length and no class
length: the class, once). Within `tolerance` percent of the length; a width
measured too (3–4 points) against 全幅 orders them, never leaves one out.
`keep(path, member)` leaves out those the person has filtered away (所属組織:
the observation dock's `org_keeps`; member "" for a class).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

from .taxonomy import kind_of, specs_at, Taxon
from .thing_title import OWN_NAMES, ClassNames

#: The specification fields of a thing's size (the classification's 諸元; also the columns LENGTH_M of the tables).
LENGTH_SPEC = "全長"
WIDTH_SPEC = "全幅"
#: How far (percent of 全長) a measured length may be from a class's and still offer it.
DEFAULT_LENGTH_TOLERANCE = 10.0
#: How many are offered.
MOST = 3
#: A width measured counts for half as much as the length (it is measured less well).
WIDTH_WEIGHT = 0.5

_NUMBER = re.compile(r"\d+(?:\.\d+)?")


def spec_number(value: Optional[str]) -> Optional[float]:
    """The number a specification says (「248」「約 248 m」「２４８」「1,200」), None when none or not above 0."""
    text = unicodedata.normalize("NFKC", value or "")
    m = _NUMBER.search(re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", text))
    if not m:
        return None
    n = float(m.group())
    return n if n > 0 else None


@dataclass
class SizeCandidate:
    """A class (`member` "") or a known individual a record may be of, by its length."""
    path: list[str]
    member: str
    #: Its 全長 (m), and its 全幅 (m) when known (its own, else its class's or above).
    length: float
    width: Optional[float]
    #: (measured − 全長) / 全長.
    gap: float
    #: Lower is likelier.
    score: float
    #: Individuals of the class with this same length, when it is offered for them (no length of its own).
    members: list[str] = field(default_factory=list)

    @property
    def kind(self) -> str:
        return kind_of(self.path)


def size_candidates(taxa: Iterable[Taxon], length: Optional[float], width: Optional[float] = None, root: str = "",
                    tolerance: float = DEFAULT_LENGTH_TOLERANCE, limit: int = MOST,
                    keep: Optional[Callable[[list[str], str], bool]] = None) -> list[SizeCandidate]:
    """
    The classes and known individuals whose 全長 is within `tolerance` percent
    of `length` (under the 大分類 `root` when given), likeliest first, at most
    `limit`. None when no length.
    """
    if length is None or length <= 0:
        return []
    items = list(taxa)
    tol = max(0.0, tolerance) / 100
    out: dict[tuple[str, str], SizeCandidate] = {}

    def consider(path: list[str], member: str, full: float, wide: Optional[float], members: Optional[list[str]] = None) -> None:
        gap = (length - full) / full
        if abs(gap) > tol + 1e-9 or keep is not None and not keep(list(path), member):
            return
        score = abs(gap)
        if width is not None and width > 0 and wide:
            score += WIDTH_WEIGHT * abs(width - wide) / wide
        key = (kind_of(path), member)
        if key not in out or score < out[key].score:
            out[key] = SizeCandidate(list(path), member, full, wide, gap, score, list(members or []))

    for t in items:
        if not t.path or root and t.path[0] != root:
            continue
        specs = specs_at(items, t.path)
        own = spec_number((t.specs or {}).get(LENGTH_SPEC))
        class_length = spec_number(specs[LENGTH_SPEC][0]) if LENGTH_SPEC in specs else None
        class_width = spec_number(specs[WIDTH_SPEC][0]) if WIDTH_SPEC in specs else None
        if own is not None:
            consider(t.path, "", own, class_width)
        # Individuals with a length of their own (not the class's): by length, those the filter keeps.
        alike: dict[float, list[tuple[str, Optional[float]]]] = {}
        for m in t.members or []:
            mine = t.member(m).specs or {}
            full = spec_number(mine.get(LENGTH_SPEC))
            if full is None or class_length is not None and abs(full - class_length) < 0.05:
                continue
            if keep is not None and not keep(list(t.path), m):
                continue
            alike.setdefault(round(full, 1), []).append((m, spec_number(mine.get(WIDTH_SPEC)) or class_width))
        for full, named in alike.items():
            if len(named) >= 2 and class_length is None:
                # Sister individuals of the same length (the class says none): the class, once.
                consider(t.path, "", full, class_width, [m for m, _ in named])
            else:
                for m, wide in named:
                    consider(t.path, m, full, wide)
    ranked = sorted(out.values(), key=lambda c: (c.score, -len(c.path), c.kind, c.member))
    return ranked[:max(0, limit)]


def candidate_text(c: SizeCandidate, names: ClassNames = OWN_NAMES) -> str:
    """A candidate's button: its name, 全長 and how far the measured length is from it (「いずも型 248 m（−1%）」)."""
    pct = round(c.gap * 100)
    sign = "±" if pct == 0 else "+" if pct > 0 else "−"
    return f"{names.candidate(c)} {c.length:g} m（{sign}{abs(pct)}%）"
