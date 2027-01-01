"""
What an image's AI results are beside its records, decided in one place for 観測記録's dock (ui/ai_results_feed.py,
ui/obs_dock/ai.py) and for a dashboard's 「観測記録の作成」 (core/dash_inputs/obs_ai.py): a record of the image already, a
thing of the images before and after it is matched to (「AI 一致」) or may be (「AI 候補」), or a new one (「AI 新規」); which of
them 「点検して完了」 continues by itself (`aiContinuation.checkScore`).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable, Collection, Optional, Sequence

from .ai.api import DetectModelConfig, is_rejection
from .ai_place import holds
from .ai_results import AiResult, AiResultSource, ImportEntry, result_tag
from .obs.api import (
    AUTO, SAME_IMAGE_RULES, AiMatch, CarryOver, Continuation, ContinuationFound, Observation, class_by_name, continuations, find, living, path_of,
)

#: What AI_CONTINUATION says of a thing chosen by a person to be continued (not the one matched).
BY_HAND = "選択継続"
#: A result within this of the middle of an earlier run's 誤検出 is the same one (m; as SAME_IMAGE_RULES has it of a record).
SAME_PLACE_M = 5.0


def model_kinds(config: Any, model: str) -> dict[str, str]:
    """The `kinds` of the settings file's detection model of this label."""
    return next((m.kinds for m in getattr(config, "ai_models", None) or [] if isinstance(m, DetectModelConfig) and m.label == model), {})


def matched(found: Sequence[tuple[int, ContinuationFound]], image_id: str, records: Sequence[Observation], carried: Sequence[CarryOver],
            taxonomy: Sequence[Any]) -> tuple[dict[int, Observation], dict[int, Continuation]]:
    """
    Of the results not recorded yet (each with its row): the record of the image each is where already (made by hand, or from
    another source's result: that thing, not another one), and what each other one may continue of the images before and
    after, by row.
    """
    recorded: dict[int, Observation] = {}
    here = [CarryOver(o, "before") for o in living(records) if o.image_id == image_id and o.present]
    if here and found:
        for (row, _f), c in zip(found, continuations([replace(f, rules=SAME_IMAGE_RULES) for _row, f in found], here, taxonomy)):
            if c.pick is not None:
                recorded[row] = c.pick.source
    left = [(row, f) for row, f in found if row not in recorded and f.rules.on]
    of = continuations([f for _row, f in left], carried, taxonomy) if left else []
    return recorded, {row: c for (row, _f), c in zip(left, of) if c.options}


def earlier_rejections(source: AiResultSource, tags: Collection[str], areas: Sequence[Any]) -> list[Any]:
    """
    The 誤検出 (of the image's `areas`) of a source's results no longer read: those of a model's earlier runs, when only the
    latest is (`fields.jobId`). `tags`: the results read, whatever their score (one of theirs is that result's alone: of two
    found at a place, one may be right).
    """
    if "jobId" not in source.fields:
        return []
    return [a for a in areas if is_rejection(a) and a.ai.layer == source.label and len(a.ring) >= 3
            and result_tag(a.ai.layer, a.ai.result_id) not in tags]


def rejected_before(result: AiResult, lon: float, lat: float, ring: Optional[Sequence[Any]], rejections: Sequence[Any]) -> bool:
    """
    Whether a person judged what a result says wrong in an earlier run of its model (`rejections`: earlier_rejections): the
    result's place in such a 誤検出, whose middle is in the result's outline (`ring`) or within SAME_PLACE_M of its place.
    """
    for a in rejections:
        if a.ai.model != result.model or not holds({"rings": [a.ring]}, lon, lat, 0):
            continue
        xs, ys = [p[0] for p in a.ring], [p[1] for p in a.ring]
        x, y = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        if ring and holds({"rings": [ring]}, x, y, 0) or holds({"x": lon, "y": lat}, x, y, SAME_PLACE_M):
            return True
    return False


def thing_chosen(c: Optional[Continuation], pick: Optional[str]) -> Optional[Observation]:
    """
    The record of the thing a result is recorded as continuing: the one picked by hand (`pick`, its id; "" for a new thing),
    else (None) the one matched without asking; None for a new thing.
    """
    if c is None:
        return None
    wanted = pick if pick is not None else c.pick.object_id if c.pick is not None else ""
    return next((o.source for o in c.options if o.object_id == wanted), None)


def continued_as(entry: ImportEntry, c: Continuation, source: Observation) -> ImportEntry:
    """A result's entry as the continuation of the thing `source` is a record of (AI_CONTINUATION: matched, or chosen by hand)."""
    how = c.tag if c.pick is not None and c.pick.object_id == source.object_id else BY_HAND
    return replace(entry, carry=source, ai=replace(entry.ai, continuation=how))


def in_form(e: ImportEntry, lon: float, lat: float, source: Optional[Observation]) -> Optional[ImportEntry]:
    """
    The result a record of a form opened with it is made from (its AI columns kept): the new one, moved or measured again
    too; that of the thing carried over only where the AI found it (elsewhere: found by the person, None). `source`: the
    thing of another image the form goes on from.
    """
    if e.carry is not None:
        return e if source is not None and source.object_id == e.carry.object_id and (lon, lat) == (e.lon, e.lat) else None
    # (A 同一候補 chosen in the form.)
    return e if source is None else replace(e, carry=source, ai=replace(e.ai, continuation=BY_HAND))


def settles(book: Any, entry: Optional[ImportEntry], c: Optional[Continuation], score: Optional[float], least: Optional[float],
            source: Observation) -> bool:
    """
    Whether 「点検して完了」 has the thing of a record (`source`, of an image before or after) 継続 by this result: matched to
    it without asking, as sure as the settings file says (`least`), and no known individual (who it is, is for a person to
    say) nor one without a class that the AI does not say either (分類の必須化: the form asks for one).
    """
    if entry is None or book.unclassed(source) and book.kind_problem(entry.kind):
        return False
    return (least is not None and score is not None and score >= least and not source.member_id and c is not None
            and c.pick is not None and c.pick.object_id == source.object_id)


@dataclass
class Row:
    """A result as it is looked at: what it would be recorded as, and what it was found to be."""
    tag: str
    #: As it would be recorded (its class settled); None without a place.
    entry: Optional[ImportEntry]
    score: Optional[float] = None
    #: Recorded, or recorded as wrong.
    done: bool = False
    #: The record of the image it is where already.
    here: Optional[Observation] = None
    continued: Optional[Continuation] = None
    #: The thing picked for it by hand ("" none of them: a new one), None nothing picked.
    pick: Optional[str] = None
    #: How sure its source's results must be to be 継続 in 「点検して完了」 (None: never).
    check: Optional[float] = None

    @property
    def carry(self) -> Optional[Observation]:
        return thing_chosen(self.continued, self.pick)


@dataclass
class AiLook:
    """An image's AI results as they are shown with its records (by row)."""
    #: Whether the results are the image's recorded on.
    on: bool = False
    #: Whether they can be recorded here (the roles in use, the layer's AI columns).
    records: bool = False
    #: The things of the images before and after a result is matched to (surely, or chosen by hand): object id → row.
    matched: dict[str, int] = field(default_factory=dict)
    #: Those of them to stand out: matched without asking, by a result as sure as 「確認不要の確信度」 (where the settings
    #: file has them 継続 in 「点検して完了」: those, `settled`).
    sure: set[str] = field(default_factory=set)
    #: Those 「点検して完了」 has 継続 by itself (`aiContinuation.checkScore`).
    settled: set[str] = field(default_factory=set)
    #: The things a result may be, not surely: object id → row.
    maybe: dict[str, int] = field(default_factory=dict)
    #: The results that are none of the things known, the surest first.
    new: list[int] = field(default_factory=list)
    #: The records of the image a result (not recorded) is where: record id → row.
    seen: dict[str, int] = field(default_factory=dict)
    #: The things no result is near (「AI 該当なし」): only those of a 大分類 there are results of.
    none: set[str] = field(default_factory=set)


def _roots(taxa: Sequence[Any]) -> Callable[[str], str]:
    """The 大分類 of a kind ("" none), a class's other name told apart."""
    known: dict[str, str] = {}

    def root_of(kind: str) -> str:
        if kind not in known:
            path = path_of(kind)
            if len(path) == 1 and taxa and not find(taxa, path):
                path = list(class_by_name(taxa, path[0]) or path)
            known[kind] = (path or [""])[0]
        return known[kind]

    return root_of


def look_of(book: Any, rows: Sequence[Row], carried: Sequence[Observation], taxa: Sequence[Any], records: bool, sure: float) -> AiLook:
    """The results beside the things of the images before and after (`carried`). `records`, `sure`: see AiLook."""
    look = AiLook(on=True, records=records)
    there = {o.object_id for o in carried}
    root_of = _roots(taxa)
    found: set[str] = set()
    for i, row in enumerate(rows):
        if row.entry is None:
            continue
        found.add(root_of(row.entry.kind))
        if row.done:
            continue
        if row.here is not None:
            look.seen.setdefault(row.here.id, i)
            continue
        source = row.carry
        if source is None or source.object_id not in there or source.object_id in look.matched:
            look.new.append(i)
            continue
        thing = source.object_id
        look.matched[thing] = i
        auto = row.continued.pick
        if auto is None or auto.object_id != thing or row.score is None:
            continue
        if records and row.check is not None:
            if settles(book, row.entry, row.continued, row.score, row.check, source):
                look.settled.add(thing)
                look.sure.add(thing)
        elif row.score >= sure:
            look.sure.add(thing)
    look.new.sort(key=lambda i: -(rows[i].score if rows[i].score is not None else -1.0))
    near: dict[str, float] = {}
    for i in look.new:
        row = rows[i]
        if row.continued is None or row.pick == "":
            continue  # said to be none of them
        for o in row.continued.options:
            if o.object_id in there and o.object_id not in look.matched and o.distance < near.get(o.object_id, float("inf")):
                near[o.object_id] = o.distance
                look.maybe[o.object_id] = i
    look.none = {o.object_id for o in carried
                 if o.object_id not in look.matched and o.object_id not in look.maybe and root_of(o.kind) in found - {""}}
    return look


def match_of(row: Row, source: Observation) -> AiMatch:
    """A thing 「点検して完了」 continues by this result (settles), as its list shows it."""
    e = row.entry
    distance = next(o.distance for o in row.continued.options if o.object_id == source.object_id)
    return AiMatch(source.object_id, source.id, row.tag, source.object_name, source.kind, row.score, distance, e.lon, e.lat)


__all__ = ["AUTO", "BY_HAND", "AiLook", "Row", "continued_as", "in_form", "look_of", "match_of", "matched", "model_kinds", "settles", "thing_chosen"]
