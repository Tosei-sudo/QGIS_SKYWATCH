"""
「分類なしの記録」 (分類の必須化, tsudo 2026-12-24): the records kept before a class was required, whose 種別 is empty or
is no class of the classification, thing by thing over every image, with the class (or the 対象物 to merge them into)
that what is known of them points to. Nothing is rewritten by itself: a person sets the class of a thing (on all its
records) or takes the candidate.

The candidate of a thing, the first there is:

1. its own other records' class (some of its records have one);
2. the class its 種別 can only mean (「護衛艦」 → 船舶 > 護衛艦), or its name is (「トラック」 → 車両 > トラック);
3. the one other thing of its name (an individual's: its class tells them apart by name), when the two share no image:
   merged into it;
4. the known individual of its name: that one's class.

A part of ObservationBook (its records, classification and messages).
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Callable, Iterable, Mapping, Optional, Sequence

from .flows import ObjectFlow, flows, living, now_ms, time_key
from .model import Observation
from .scope import RecordQuery
from .taxonomy import MemberHit, find, kind_of, member_finder, path_of

#: Things looked up at a time (their other records, those of their names).
CHUNK = 500


@dataclass
class UnclassedThing:
    """A thing with records without a class: which, and what they may be."""
    object_id: str
    name: str
    #: The 種別 as its records without a class have it ('' none).
    kinds: tuple[str, ...]
    #: Its records without a class, and the images they are on.
    records: int
    images: int
    #: Its latest record without a class (to open it), and when.
    latest: Observation
    last: int
    #: The candidate: a class, or the thing to merge it into (its id and name; `kind` its class); why.
    kind: str = ""
    into: str = ""
    into_name: str = ""
    why: str = ""

    @property
    def candidate(self) -> str:
        """「船舶 > 護衛艦（既知の個体）」, 「「いずも」（船舶 > 護衛艦）に統合」 ('' none)."""
        if self.into:
            return f"「{self.into_name}」{f'（{self.kind}）' if self.kind else ''}に統合"
        return f"{self.kind}（{self.why}）" if self.kind else ""


class UnclassedPart:
    """ObservationBook's 「分類なしの記録」."""

    def odd_kind(self, kind: str) -> bool:
        """Whether a 種別 as written is no class of the classification (none, one typed short or freely)."""
        path = path_of(kind)
        return not path or (self.classes_read and find(self.kept_taxonomy(), path) is None)

    def unclassed_things(self) -> list[UnclassedThing]:
        """
        Every thing with records without a class, the most records first. A shared store is asked which 種別 there are,
        then only for the records of those that are no class, and for the others of their things and names. Raises what
        the store raises.
        """
        if self.scoped:
            self.know_classes()
            odd = tuple(k for k in self.store.written_kinds() if self.odd_kind(k))
            found = [o for o in self.fetch(RecordQuery(written=odd, living=True)) if self.odd_kind(o.kind)] if odd else []
            ids = list(dict.fromkeys(o.object_id for o in found if o.object_id))
            names = list(dict.fromkeys(o.object_name for o in found if o.object_name))
            for i in range(0, max(len(ids), len(names)), CHUNK):
                self.fetch(RecordQuery(object_ids=tuple(ids[i:i + CHUNK]), names=tuple(names[i:i + CHUNK]), living=True))
        elif not self.loaded:
            self.reload()
        with self.lock:
            records = living(self.records)
        odd_ids = {o.object_id for o in records if self.odd_kind(o.kind)}
        odd_names = {o.object_name for o in records if o.object_id in odd_ids}
        everything = flows([o for o in records if o.object_id in odd_ids or o.object_name in odd_names])
        known = member_finder(self.kept_taxonomy(), self.known_fields())
        by_name: dict[str, list[ObjectFlow]] = {}
        for f in everything:
            by_name.setdefault(f.name, []).append(f)
        out = []
        for f in everything:
            if f.object_id not in odd_ids:
                continue
            rows = [o for o in f.observations if self.odd_kind(o.kind)]
            latest = max(rows, key=time_key)
            thing = UnclassedThing(f.object_id, f.name, tuple(dict.fromkeys(o.kind for o in rows)), len(rows),
                                   len({o.image_id for o in rows}), latest, time_key(latest))
            self._propose(thing, f, by_name.get(f.name, []), known)
            out.append(thing)
        return sorted(out, key=lambda t: (-t.records, t.name, t.object_id))

    def _propose(self, thing: UnclassedThing, flow: ObjectFlow, named: Sequence[ObjectFlow],
                 known: Callable[[str], Optional[MemberHit]]) -> None:
        """The candidate of a thing (the module's text says which goes first)."""
        said = [o.kind for o in flow.observations if not self.odd_kind(o.kind)]
        if said:
            thing.kind, thing.why = said[-1], "この対象物のほかの記録"
            return
        for text, why in ((thing.kinds[-1], "種別の書き方"), (thing.name, "名前と同じ分類")):
            meant = self.settled_kind(text)
            if not self.odd_kind(meant):
                thing.kind, thing.why = meant, why
                return
        images = {o.image_id for o in flow.observations}
        same = [f for f in named if f.object_id != flow.object_id and self.names_a_thing(f.name, f.kind)]
        if len(same) == 1 and not images & {o.image_id for o in same[0].observations}:
            thing.into, thing.into_name, thing.kind, thing.why = same[0].object_id, same[0].name, same[0].kind, "同じ名前の対象物"
            return
        hit = known(thing.name) if thing.name else None
        if hit is not None:
            thing.kind, thing.why = kind_of(hit.path), "既知の個体"
        elif same and len({f.kind for f in same}) == 1:
            thing.kind, thing.why = same[0].kind, "同じ名前の対象物"

    def class_things(self, kinds: Mapping[str, str]) -> Optional[int]:
        """
        Sets the class of things (by their ids) on every record of each, in one save; how many records changed, None when
        refused or not saved (said). What each was read as stays its 判読の種別, as with 同定.
        """
        settled = {i: self.settled_kind(k) for i, k in kinds.items()}
        problem = next((p for p in map(self.kind_problem, settled.values()) if p), "")
        if problem:
            self._say(problem)
            return None
        if not settled or not self.read_whole(settled):
            return None
        now = now_ms()
        with self.lock:
            mine = [o for o in self.records if o.object_id in settled and o.kind != settled[o.object_id]]
        rows = self._settled([replace(o, kind=settled[o.object_id], read_kind=o.read_kind or o.kind, updated_at=now) for o in mine])
        if self._save_records(rows, f"{len(settled)} の対象物の分類を設定（記録 {len(rows)} 件）") is None:
            return None
        from .. import audit

        audit.record("edit", "identify", "分類なしの記録", count=len(rows), detail={"things": len(settled)})
        return len(rows)

    def take_candidates(self, things: Iterable[UnclassedThing]) -> tuple[int, int]:
        """The candidates of these things taken: how many got a class, how many were merged into another."""
        things = list(things)
        kinds = {t.object_id: t.kind for t in things if t.kind and not t.into}
        classed = len(kinds) if kinds and self.class_things(kinds) is not None else 0
        merged = sum(1 for t in things if t.into and self.merge(t.object_id, t.into))
        if merged:
            self._say(f"{classed} の対象物の分類を設定、{merged} の対象物を統合" if classed else f"{merged} の対象物を統合")
        return classed, merged
