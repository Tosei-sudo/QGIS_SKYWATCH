"""
候補の種別 (tsudo 2026-12-10, 「A か B か分からない」): a record read as one
of a few classes or known individuals (あさぎり型 か むらさめ型, DD-151 か
DD-154), kept on the record as what was read in its image (判読, as its
READ_KIND), never as a class of the classification (an 「A または B」 class
would split the counts, teach the AI a class that does not exist and have
no 全長 for 長さからの候補).

- The record's kind (KIND and READ_KIND) is the candidates' common class
  (護衛艦 for あさぎり型・むらさめ型): it is counted, trained and offered
  as that, once.
- 2 to CANDIDATES_MAX candidates, all under one 大分類; one that is under
  another is that other (あさぎり型 or 護衛艦 is 護衛艦); one left is no
  choice (the record is just of that kind).
- What became of them is read from the kind (candidate_state): 未決着
  while the kind is above a candidate, 決着 once it is one of them (or
  below it; an individual: named so), 候補外 when it is none of them.
  同定 (the thing's kind found out later, rewritten on all its records) and
  統合 take them off once not 未決着 (tsudo 2026-12-10: 「同定したら候補は
  消すよ」; book.rename says them in the audit log).
- Kept as JSON (`KIND_CANDIDATES`): [{"kind", "classId", "member", "memberId"}],
  the class's path and 分類 ID (an individual's name and 個体 ID too): read
  back as the class's path now when it was renamed (resolved).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Any, Callable, Iterable, Optional, Sequence

from .taxonomy import kind_of, path_of, rewrite, same_name, within
from .thing_title import OWN_NAMES, ClassNames

#: How many candidates a record may have.
CANDIDATES_MAX = 5
#: The states of a record's candidates (candidate_state).
UNSETTLED = "未決着"
SETTLED = "決着"
OUTSIDE = "候補外"
STATES = (UNSETTLED, SETTLED, OUTSIDE)
#: Between candidates' names in a text (一覧・書き出し・通報).
SEPARATOR = "・"


@dataclass(frozen=True)
class KindCandidate:
    """One class (or known individual of it) a record may be."""
    #: The class's path (`船舶 > 護衛艦 > あさぎり型`); an individual's: its class's.
    kind: str
    #: Its 分類 ID ('' when not kept).
    class_id: str = ""
    #: A known individual's name ('' for a class).
    member: str = ""
    #: Its 個体 ID ('' when not kept).
    member_id: str = ""

    @property
    def path(self) -> list[str]:
        return path_of(self.kind)

    def text(self) -> str:
        """It in full: the class's path (and the individual: 「船舶 > 護衛艦 > あさぎり型 の DD-151」)."""
        return f"{kind_of(self.path)} の {self.member}" if self.member else kind_of(self.path)

    def key(self) -> tuple[str, str]:
        return kind_of(self.path), same_name(self.member)

    def to_json(self) -> dict[str, str]:
        out = {"kind": kind_of(self.path)}
        if self.class_id:
            out["classId"] = self.class_id
        if self.member:
            out["member"] = self.member
        if self.member_id:
            out["memberId"] = self.member_id
        return out


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _one(value: Any) -> Optional[KindCandidate]:
    if isinstance(value, KindCandidate):
        return value if value.path else None
    if isinstance(value, str):
        return KindCandidate(kind_of(path_of(value))) if path_of(value) else None
    if isinstance(value, dict):
        kind = kind_of(path_of(_text(value.get("kind"))))
        if not kind:
            return None
        # As kept ({classId, memberId}) or as dataclasses.asdict writes it (a draft, the offline stores: {class_id, member_id}).
        return KindCandidate(kind, _text(value.get("classId", value.get("class_id"))), _text(value.get("member")),
                             _text(value.get("memberId", value.get("member_id"))))
    return None


def candidates_of(value: Any) -> tuple[KindCandidate, ...]:
    """
    Candidates as kept or given: JSON text, a list of objects ({kind,
    classId, member, memberId}) or kinds, or KindCandidates; () for nothing
    (or what can't be read). The same one (class, individual's name) once.
    """
    if value is None or value == "" or value == ():
        return ()
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return ()
    if not isinstance(value, (list, tuple)):
        return ()
    out: dict[tuple[str, str], KindCandidate] = {}
    for item in value:
        c = _one(item)
        if c is not None:
            out.setdefault(c.key(), c)
    return tuple(out.values())


def candidates_json(candidates: Iterable[KindCandidate]) -> str:
    """As kept (`KIND_CANDIDATES`): a JSON list; '' for none."""
    items = [c.to_json() for c in candidates]
    return json.dumps(items, ensure_ascii=False, separators=(",", ":")) if items else ""


def _covers(a: KindCandidate, b: KindCandidate) -> bool:
    """Whether candidate `a` says at least what `b` says (b is a or under it: 護衛艦 covers あさぎり型 and its DD-151)."""
    if a.member:
        return a.key() == b.key()
    return within(b.kind, a.path)


def common_path(candidates: Sequence[KindCandidate]) -> list[str]:
    """The class all the candidates are of (or under): the deepest one common to their paths; [] when none (two 大分類)."""
    paths = [c.path for c in candidates]
    if not paths:
        return []
    out: list[str] = []
    for i, name in enumerate(paths[0]):
        if all(len(p) > i and p[i] == name for p in paths):
            out.append(name)
        else:
            break
    return out


def apart(candidates: Iterable[KindCandidate]) -> tuple[KindCandidate, ...]:
    """The candidates each once, one covered by another left out (あさぎり型 or 護衛艦 is 護衛艦)."""
    items = candidates_of(list(candidates))
    return tuple(c for i, c in enumerate(items) if not any(j != i and _covers(o, c) for j, o in enumerate(items)))


def kept_candidates(candidates: Iterable[KindCandidate]) -> tuple[KindCandidate, ...]:
    """
    The candidates as a record keeps them: one covered by another left out
    (あさぎり型 or 護衛艦 is 護衛艦), and none unless 2 or more are left
    under one 大分類 (one is no choice; two 大分類 are not candidates).
    """
    kept = apart(candidates)
    return kept if len(kept) >= 2 and common_path(kept) else ()


def toggled(candidates: Sequence[KindCandidate], c: KindCandidate) -> tuple[KindCandidate, ...]:
    """
    The candidates with `c` added, or taken off when it is one of them (the
    form's Ctrl+click). Added, it takes the place of a candidate it is under
    or above (護衛艦 then あさぎり型: あさぎり型), so a person goes down the
    levels with it; the order kept.
    """
    items = list(candidates_of(list(candidates)))
    if any(o.key() == c.key() for o in items):
        return tuple(o for o in items if o.key() != c.key())
    kept = [o for o in items if not (_covers(o, c) or _covers(c, o))]
    return (*kept, c)


def same_root(candidates: Sequence[KindCandidate], c: KindCandidate) -> bool:
    """Whether `c` is under the same 大分類 as the candidates (candidates are of one 大分類)."""
    return not candidates or common_path([*candidates, c]) != []


def common_kind(candidates: Sequence[KindCandidate]) -> str:
    """The kind a record of these candidates is saved with (their common class); '' when none."""
    return kind_of(common_path(candidates))


def _matches(c: KindCandidate, kind: str, name: str, member_id: str) -> bool:
    """Whether a record's kind (and its thing's name) is the candidate (or under it)."""
    if not within(kind, c.path):
        return False
    if not c.member:
        return True
    if c.member_id and member_id:
        return c.member_id == member_id
    return bool(name) and same_name(name) == same_name(c.member)


def _above(c: KindCandidate, kind: str) -> bool:
    """Whether a record's kind is still above the candidate (it may yet be it): its class's path is under the kind."""
    path = path_of(kind)
    if not path or not within(c.kind, path):
        return False
    return bool(c.member) or len(c.path) > len(path)


def candidate_state(o: Any) -> str:
    """
    What became of a record's candidates (any object with `candidates`, `kind`,
    `object_name`, `member_id`): '' with none; 決着 when its kind is one of
    them (or under it; an individual's: its thing named so), 未決着 while its
    kind is above one of them, else 候補外 (found out to be another).
    """
    candidates = getattr(o, "candidates", ()) or ()
    if not candidates:
        return ""
    kind = getattr(o, "kind", "") or ""
    name = getattr(o, "object_name", "") or ""
    member_id = getattr(o, "member_id", "") or ""
    if any(_matches(c, kind, name, member_id) for c in candidates):
        return SETTLED
    if any(_above(c, kind) for c in candidates):
        return UNSETTLED
    return OUTSIDE


def settled_by(o: Any) -> Optional[KindCandidate]:
    """The candidate a record's kind settled on (決着), None otherwise."""
    kind = getattr(o, "kind", "") or ""
    for c in getattr(o, "candidates", ()) or ():
        if _matches(c, kind, getattr(o, "object_name", "") or "", getattr(o, "member_id", "") or ""):
            return c
    return None


def open_candidates(o: Any) -> tuple[KindCandidate, ...]:
    """A record's candidates while not settled (継続 carries them on; one settled or found out to be another, none)."""
    return tuple(getattr(o, "candidates", ()) or ()) if candidate_state(o) == UNSETTLED else ()


def names_text(candidates: Iterable[KindCandidate], sep: str = SEPARATOR, names: ClassNames = OWN_NAMES) -> str:
    """
    The candidates' names (あさぎり型・むらさめ型; the classes as `names` calls them by themselves); the full path of one
    whose name two share.
    """
    items = list(candidates)
    said = [names.candidate(c) for c in items]
    return sep.join(c.text() if said.count(name) > 1 else name for c, name in zip(items, said))


def full_text(candidates: Iterable[KindCandidate], sep: str = SEPARATOR) -> str:
    """The candidates in full (paths, individuals with their classes)."""
    return sep.join(c.text() for c in candidates)


def kind_label(o: Any, names: ClassNames = OWN_NAMES) -> str:
    """
    A record's kind as the lists show it: with its candidates while they are
    not settled (「船舶 > 護衛艦（候補: あさぎり型・むらさめ型）」) or when it
    was found out to be none of them (「（候補外: …）」); as it is otherwise.
    """
    kind = getattr(o, "kind", "") or ""
    state = candidate_state(o)
    if state == UNSETTLED:
        return f"{kind}（候補: {names_text(o.candidates, names=names)}）"
    if state == OUTSIDE:
        return f"{kind}（候補外: {names_text(o.candidates, names=names)}）"
    return kind


def moved(candidates: Sequence[KindCandidate], src: Sequence[str], dst: Sequence[str]) -> tuple[KindCandidate, ...]:
    """The candidates after a class (and its branch) was renamed or moved from `src` to `dst`."""
    src, dst = list(src), list(dst)
    out = tuple(replace(c, kind=rewrite(c.kind, src, dst)) if within(c.kind, src) else c for c in candidates)
    return out if out != tuple(candidates) else tuple(candidates)


def removed(candidates: Sequence[KindCandidate], path: Sequence[str]) -> tuple[KindCandidate, ...]:
    """
    The candidates after a class (and its branch) was removed: those under it
    become the class above (with its id unknown here: ''), then kept as a
    record keeps them (none when fewer than 2 are left apart).
    """
    path = list(path)
    if not any(within(c.kind, path) for c in candidates):
        return tuple(candidates)
    up = path[:-1]
    return kept_candidates(KindCandidate(kind_of(up)) if within(c.kind, path) else c for c in candidates if up or not within(c.kind, path))


def resolved(candidates: Sequence[KindCandidate], kind_of_id: Callable[[str, str], str]) -> tuple[KindCandidate, ...]:
    """The candidates with the path of their class now (`kind_of_id(kind, class_id)`: ClassIndex.kind)."""
    out = tuple(replace(c, kind=kind_of_id(c.kind, c.class_id)) for c in candidates)
    return out if out != tuple(candidates) else tuple(candidates)


def with_ids(candidates: Sequence[KindCandidate], class_id: Callable[[str], str],
             member_id: Callable[[KindCandidate], str]) -> tuple[KindCandidate, ...]:
    """The candidates with the 分類 ID of their classes and the 個体 ID of their individuals (as saved)."""
    out = tuple(replace(c, class_id=class_id(c.kind) or c.class_id, member_id=(member_id(c) or c.member_id) if c.member else "")
                for c in candidates)
    return out if out != tuple(candidates) else tuple(candidates)
