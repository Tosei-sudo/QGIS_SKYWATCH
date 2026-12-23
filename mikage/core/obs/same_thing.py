"""
Which 対象物 a record is of, kept to one: 観測記録の想定外データ, 優先度 高 (tsudo 2026-12-24 「想定外のデータで
一貫性が壊れる可能性があるインプットは洗い出して」).

* A name written another way (ＤＤＨ－１８３, ddh 183) is the thing's of that name (DDH-183): width, case, spaces and
  hyphens aside (same_writing), unless the person says it is another thing.
* The same name under another 大分類 is another thing (船舶の 5123, 航空機の 5123); two things of different 大分類 are
  not merged.
* A record given another 大分類 than the other records of its thing: the whole thing's (WHOLE), or this record a thing
  of its own (SPLIT) — asked, never one of the two by itself.
* A name is a thing's, not a record's: changed on one record, it is changed on all of them; a name another thing
  has already is not given without a word (who_has).
* A thing is recorded once on an image: a second record is asked about (here_already); a deleted record is not
  brought back beside the one made since (restorable).

A part of ObservationBook (its records, classification, store and messages).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Any, Iterable, Optional, Sequence

from .flows import ObjectFlow, flows, living
from .model import Observation
from .scope import RecordQuery
from .taxonomy import path_of
from .thing_removal import TOGETHER_MS

#: A record given another 大分類 than its thing's other records: every record of the thing, or a thing of its own.
WHOLE, SPLIT = "whole", "split"
#: What the form's answers are when said (FormValues.apart, .twice).
SAID = "1"

_SEPARATOR = re.compile(r"[\s\-‐‑‒–—―−]")
#: ー typed for a hyphen between a letter and a digit (DDHー183); in a word (カー) it is a letter.
_LONG_AS_HYPHEN = re.compile(r"(?<=[0-9a-z])ー(?=[0-9a-z])", re.IGNORECASE)
_LETTER_DIGIT = re.compile(r"(?<=[A-Za-z])(?=[0-9])|(?<=[0-9])(?=[A-Za-z])")
#: How many ways of writing a name a shared store is asked for at once.
SPELLINGS_MAX = 40


def _plain(name: str) -> str:
    return _LONG_AS_HYPHEN.sub("-", unicodedata.normalize("NFKC", name or "")).strip()


@lru_cache(maxsize=8192)
def _written(name: str) -> tuple[str, frozenset[int]]:
    """A name without its separators, and where they are."""
    letters: list[str] = []
    at = set()
    for c in _plain(name).casefold():
        if _SEPARATOR.match(c):
            at.add(len(letters))
        else:
            letters.append(c)
    return "".join(letters), frozenset(at)


def name_key(name: str) -> str:
    """A name with its width, case, spaces and hyphens aside (ＤＤＨ－１８３, ddh 183 → ddh183); one of nothing else, as it is."""
    return _written(name)[0] or (name or "").strip()


def same_writing(a: str, b: str) -> bool:
    """Whether two names are one written two ways. 5-123 and 51-23 are two: separated, but not at the same places."""
    if a == b:
        return True
    (one, at), (other, there) = _written(a), _written(b)
    return bool(one) and one == other and (at <= there or there <= at)


def spellings(name: str, wide: bool = True) -> tuple[str, ...]:
    """
    The ways a name may be written in a shared store (it is asked for them by name): as typed first. `wide`: full-width
    ones too (not for the names of a whole file at once).
    """
    text = _plain(name)
    parts = [p for p in _SEPARATOR.split(text) if p]
    if len(parts) == 1:
        parts = _LETTER_DIGIT.split(parts[0])
    out = [name.strip(), text]
    for join in ("-", "", " "):
        whole = join.join(parts)
        for written in (whole, whole.upper(), whole.lower()):
            out += [written, _wide(written)] if wide else [written]
    return tuple(dict.fromkeys(w for w in out if w))[:SPELLINGS_MAX]


def _wide(text: str) -> str:
    return "".join("　" if c == " " else chr(ord(c) + 0xFEE0) if "!" <= c <= "~" else c for c in text)


def root_of(kind: str) -> str:
    """A kind's 大分類 ('' none)."""
    return (path_of(kind) or [""])[0]


class NamedThings:
    """Things by their names, as a name read from a file means one (取り込み): of the same 大分類, written so, else alike."""

    def __init__(self) -> None:
        self._by: dict[tuple[str, str], list[tuple[str, str]]] = {}

    def add(self, name: str, kind: str, object_id: str) -> None:
        """A thing of a name (the first of the same name is the one meant)."""
        known = self._by.setdefault((name_key(name), root_of(kind)), [])
        if not any(n == name for n, _id in known):
            known.append((name, object_id))

    def find(self, name: str, kind: str, alike: bool = True) -> Optional[tuple[str, str]]:
        """The (object id, name) a name of a kind means; None: no thing's. `alike`: one written another way too."""
        known = self._by.get((name_key(name), root_of(kind)), [])
        said = next((x for x in known if x[0] == name), None) or next((x for x in known if alike and same_writing(x[0], name)), None)
        return (said[1], said[0]) if said is not None else None


@dataclass(frozen=True)
class Across:
    """A thing some records of which are given another 大分類: which it is of, and how many records are left with it."""
    object_id: str
    name: str
    was: str
    rest: int


class SameThingPart:
    """ObservationBook's: which thing a name means, and what would make one thing two, or two one."""

    # ---- the thing a name means ----------------------------------------------------------------

    def flow_by_name(self, name: str, kind: str = "", ask: bool = False, skip: Iterable[str] = ()) -> Optional[ObjectFlow]:
        """
        The thing a typed name means: one whose id it is, or an individual of that name, else of that name written
        another way (of `kind`'s 大分類 when given: the same name under another is another thing). `ask`: looked for in
        the store too when not among the records read (a shared store; in a task). `skip`: records left out (those being
        sent, which the name is looked for).
        """
        if not name:
            return None
        skip = set(skip)
        top = root_of(kind)

        def pick(records: Iterable[Observation]) -> Optional[ObjectFlow]:
            everything = flows([o for o in records if o.id not in skip] if skip else records)
            by_id = next((f for f in everything if f.object_id == name), None)
            if by_id is not None:
                return by_id
            alike = [f for f in everything if same_writing(f.name, name) and self.names_a_thing(f.name, f.kind)
                     and (not top or root_of(f.kind) == top)]
            exact = next((f for f in alike if f.name == name), None)
            return exact or max(alike, key=lambda f: len(f.observations), default=None)

        found = pick(self.records)
        if found is None and ask and self.scoped and (name.startswith("OBJ-") or self.names_a_thing(name, kind)):
            try:
                rows = self.fetch(RecordQuery(names=spellings(name), object_ids=(name,), living=True))
                if rows:
                    found = pick(self.fetch_things({o.object_id for o in rows}))
            except Exception:  # noqa: BLE001 (not found then: a new thing)
                found = None
        return found

    def who_has(self, object_id: str, name: str, kind: Optional[str] = None) -> Optional[ObjectFlow]:
        """Another thing that has a name already (the store asked), when `object_id` would be given it: to be merged, or
        kept apart knowingly (名前の変更). `kind`: the one it would be given too."""
        name = name.strip()
        mine = [o for o in living(self.records) if o.object_id == object_id]
        kind = self.settled_kind(kind) if kind else (mine[-1].kind if mine else "")
        if not name or not self.names_a_thing(name, kind):
            return None
        other = self.flow_by_name(name, kind, ask=True, skip={o.id for o in self.records if o.object_id == object_id})
        return other if other is not None and other.object_id != object_id else None

    # ---- one 大分類 a thing ----------------------------------------------------------------------

    def across(self, changes: dict[str, str]) -> list[Across]:
        """The things whose records, given these kinds ({record id: kind}), would be of another 大分類 than their other ones."""
        with self.lock:
            records = living(self.records)
        by_thing: dict[str, list[Observation]] = {}
        for o in records:
            by_thing.setdefault(o.object_id, []).append(o)
        out = []
        for object_id in dict.fromkeys(o.object_id for o in records if o.id in changes and root_of(o.kind) != root_of(changes[o.id])):
            rows = by_thing[object_id]
            tops = {root_of(changes[o.id]) for o in rows if o.id in changes}
            rest = [o for o in rows if o.id not in changes and root_of(o.kind) and root_of(o.kind) not in tops]
            if rest:
                out.append(Across(object_id, rest[-1].object_name, root_of(rest[-1].kind), len(rest)))
        return out

    def carried_across(self, source: Observation, kind: str) -> Optional[Across]:
        """The thing a record is carried over from, when it would be of another 大分類 there."""
        if not kind or not root_of(source.kind) or root_of(kind) == root_of(source.kind):
            return None
        with self.lock:
            rest = [o for o in living(self.records) if o.object_id == source.object_id and root_of(o.kind) != root_of(kind)]
        return Across(source.object_id, source.object_name, root_of(source.kind), max(1, len(rest)))

    def across_text(self, things: Sequence[Across], kind: str) -> str:
        """Why nothing is changed: the things that would be of two 大分類."""
        first = things[0]
        many = f"ほか {len(things) - 1} の対象物も。" if len(things) > 1 else ""
        return (f"「{first.name}」のほかの記録 {first.rest} 件は「{first.was}」。{many}対象物のすべての記録を「{root_of(kind)}」にするか、"
                "別の対象物に分けるかを選択")

    def form_across(self, values: Any, editing: Optional[Observation], source: Optional[Observation]) -> Optional[Across]:
        """What the form's 種別 would make of its thing (None: nothing, or its name says another thing)."""
        kind = self.said_kind(values, editing)
        if editing is not None:
            if self._names_another(values, editing, kind):
                return None
            return next(iter(self.across({editing.id: kind})), None)
        if source is not None and self._carries_on(values, source, kind):
            return self.carried_across(source, kind)
        return None

    def _names_another(self, values: Any, editing: Observation, kind: str) -> bool:
        """Whether the form, open on a record, says a name (or id) another thing has: the record goes to that one."""
        name = values.object.strip()
        if not name or name == editing.object_name or values.apart:
            return False
        other = self.flow_by_name(name, kind)
        return other is not None and other.object_id != editing.object_id

    def _carries_on(self, values: Any, source: Observation, kind: str) -> bool:
        """Whether the form, open on a thing carried over, is still of that thing (its name kept, or one that names no other)."""
        name = values.object.strip()
        return not name or same_writing(name, source.object_name) or not self.names_a_thing(name, kind)

    def touches_rest(self, values: Any, editing: Optional[Observation], source: Optional[Observation]) -> bool:
        """
        Whether saving the form changes the thing's other records too (its name, its 大分類: WHOLE): done in a task with
        all of them read, not held as one record is.
        """
        known = editing or source
        if known is None or values.across == SPLIT:
            return False
        if values.across == WHOLE:
            return True
        name, kind = values.object.strip(), self.said_kind(values, editing)
        if not name or name == known.object_name:
            return False
        return not self._names_another(values, editing, kind) if editing is not None else self._carries_on(values, known, kind)

    def rest_as(self, record: Observation, whole: bool) -> list[Observation]:
        """The thing's other records as one of it says now: its name, and (`whole`) its kind, what each was read as kept."""
        with self.lock:
            rest = [o for o in self.records if o.object_id == record.object_id and o.id != record.id]
        out = []
        for o in rest:
            changes: dict[str, Any] = {}
            if o.object_name != record.object_name:
                changes["object_name"] = record.object_name
            if whole and root_of(o.kind) != root_of(record.kind):
                changes.update(kind=record.kind, read_kind=o.read_kind or o.kind)
            if changes:
                out.append(replace(o, **changes, updated_at=record.updated_at))
        return self._settled(out)

    def _change_rest(self, record: Observation, was: Observation, whole: bool) -> str:
        """
        After a record of a thing is saved: its new name (and 大分類, `whole`) on the thing's other records, read whole
        first. What to add to what is said ('' nothing changed). Not reviewed again (確認の流れ): as 名前の変更.
        """
        if record.object_id != was.object_id or not (whole or record.object_name != was.object_name):
            return ""
        if not self.read_whole([record.object_id]):
            return "ほかの記録は変更できず（取得に失敗）"
        rows = self.rest_as(record, whole)
        if not rows:
            return ""
        what = "種別と名前" if whole and record.object_name != was.object_name else "種別" if whole else "名前"
        if self._save_records(rows, "") is None:
            return f"対象物のほかの記録 {len(rows)} 件の{what}は変更できず"
        return f"対象物のほかの記録 {len(rows)} 件の{what}も変更"

    # ---- once an image ---------------------------------------------------------------------------

    def here_already(self, object_id: str, image_id: str, but: str = "") -> Optional[Observation]:
        """The record of a thing on an image (`but`: another than this one)."""
        with self.lock:
            return next((o for o in living(self.records) if o.object_id == object_id and o.image_id == image_id and o.id != but), None)

    def form_twice(self, image_id: str, values: Any, editing: Optional[Observation], source: Optional[Observation]) -> Optional[Observation]:
        """The record the image has already of the thing the form says (None: none; a record changed that stays its thing's)."""
        name, kind = values.object.strip(), self.said_kind(values, editing)
        if editing is not None:
            if not self._names_another(values, editing, kind):
                return None
            flow = self.flow_by_name(name, kind)
            return self.here_already(flow.object_id, editing.image_id, editing.id)
        if values.across == SPLIT:
            return None
        if source is not None and self._carries_on(values, source, kind):
            return self.here_already(source.object_id, image_id)
        flow = self.flow_by_name(name, kind) if name and not values.apart else None
        return self.here_already(flow.object_id, image_id) if flow is not None else None

    def restorable(self, rows: Sequence[Observation]) -> list[Observation]:
        """
        Of deleted records, those brought back: not one whose thing has a record on the image now (made since), nor the
        older of two deleted one after the other (one deleted, made again, deleted).
        """
        with self.lock:
            here = {(o.object_id, o.image_id): None for o in living(self.records) if o.image_id}
        out = []
        for o in sorted(rows, key=lambda o: -(o.deleted_at or 0)):
            key = (o.object_id, o.image_id)
            if o.image_id and key in here and (here[key] is None or abs(here[key] - (o.deleted_at or 0)) > TOGETHER_MS):
                continue
            here.setdefault(key, o.deleted_at)
            out.append(o)
        ids = {o.id for o in out}
        return [o for o in rows if o.id in ids]
