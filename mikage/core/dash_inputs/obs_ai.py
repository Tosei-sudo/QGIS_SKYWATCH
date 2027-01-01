"""
The AI results (外部 AI: `aiResultSources`, 検出結果の転記先: `detectionOutputs`) in 「観測記録の作成」 on a dashboard
(obs_new.py; tsudo 2026-12-25 「AI検出の連携はどうなつて？？」, card 「QGIS と同じ所までつなぐ」): what the AI found in the image
beside the things of the images before and after, by the same rules as 観測記録's dock (core/ai_match.py):

* `/ai`: the results of the image, each 「AI 一致」 (a thing of the images before and after), 「AI 候補」, 「AI 新規」 or a record
  of the image already; the things none is near (「AI 該当なし」). Read once for an image, again when asked (最新を取得).
* `/ai_record`: results recorded as new things, or as the continuation of the thing chosen for each. A thing matched is
  recorded by obs_new's `carry` (`found`), one looked at in the form by its `save` (`ai`).
* `/ai_reject`: results recorded as wrong (誤検出: a small area around each).
* 「点検して完了」: the things the surest results settle (`aiContinuation.checkScore`), listed first and continued with the
  person's word (`at_check`, asked by obs_work.py).

What the person set on the page (`Said`: 確信度の下限, the thing chosen for a result, the class of a class name) comes with each
request: nothing of it is kept here. The results are where the image's file shows them, moved with it by 位置ずらし (as
qgis_io/ai_shift_io.py). The person's own detection layers are QGIS's: theirs are here once sent to a table (DB へ転記).
"""
from __future__ import annotations

import time
from collections import OrderedDict
from dataclasses import dataclass, field, replace
from typing import Any, Optional, Sequence

from ..ai.api import SURE_SCORE, is_rejection, rejected_tags
from ..ai_match import (
    AiLook, Row, continued_as, earlier_rejections, in_form, look_of, match_of, matched, model_kinds, rejected_before, settles,
)
from ..ai_place import holds, moved, place_of, rejection_ring, ring_of
from ..ai_results import (
    AiResult, AiResultSource, ImportEntry, detected_kind, fetch, import_entry, kind_for, origin_for, recorded_tags, result_sources, rules_for, same_run,
)
from ..obs.api import (
    CONTINUED_AT_CHECK, AiMatch, ContinuationFound, Observation, living, origin_text, outline_of,
)
from ..roles import refusal
from . import obs_work
from .common import IMAGE_S, Ask, InputError, field_of, number, text, texts, wrote
from .obs_image import FEATURE as RECORD, Target, files_of, full_value, name_scenes, target_of, writing, wrote_records

#: What the roles (担当) are asked for.
FEATURE = "ai_results.import"
#: The most results sent to the page (the surest), and recorded or rejected at once.
MOST_RESULTS = 1000
MOST_AT_ONCE = 300
#: The most points of a result's outline sent to the page (its box beyond).
MOST_POINTS = 200
#: A table's point result is the one recorded from a detection layer this near (m).
SAME_POINT_M = 2.0


@dataclass
class Said:
    """What the person set on the page: {least, sure, picks: {tag: a thing's id | ""}, kinds: {class name: class | ""}}."""
    least: float = 0.0
    sure: float = SURE_SCORE
    picks: dict[str, str] = field(default_factory=dict)
    kinds: dict[str, str] = field(default_factory=dict)


def pairs(given: Any) -> dict[str, str]:
    """Pairs of texts the page sent ({} for anything else)."""
    return {str(k)[:500]: text(x, 500) for k, x in list(given.items())[:5000] if isinstance(x, str)} if isinstance(given, dict) else {}


def said_of(body: Any) -> Said:
    v = field_of(body, "ai")

    def score(key: str, default: float) -> float:
        n = number(field_of(v, key))
        return default if n is None else min(max(n, 0.0), 1.01)

    return Said(score("least", 0.0), score("sure", SURE_SCORE), pairs(field_of(v, "picks")), pairs(field_of(v, "kinds")))


# ---- reading ------------------------------------------------------------------------------------------


@dataclass
class Read:
    """A result as read, where the map shows it."""
    source: AiResultSource
    result: AiResult
    #: (lon, lat, length, width) as it is recorded, and its outline (None: a point or a line); None without a place.
    place: Optional[tuple]
    ring: Optional[list]
    #: Where the image's file puts it (before 位置ずらし), its pixel is found from.
    filed: Optional[tuple]


@dataclass
class Results:
    """An image's results of every source, and those that could not be read."""
    rows: list[Read]
    problems: list[str]


def _read(ask: Ask, target: Target) -> tuple[list, list[str]]:
    """Every source asked for the image's results (a 結合画像: each scene's): (source, results), and what could not be read."""
    found, problems = [], []
    client = ask.client()
    for source in result_sources(ask.config()):
        try:
            found.append((source, [r for scene in target.files for r in fetch(client, source, scene)]))
        except Exception as error:  # noqa: BLE001 (said per source; the others are shown)
            problems.append(f"{source.label}: {error}")
    return found, problems


def results(ask: Ask, target: Target, again: bool = False) -> Results:
    """The image's results, read once (`again`: now), where the map shows the image now."""
    from ..dash_views.places import mover

    kept: OrderedDict = ask.kept.setdefault("obs_ai", OrderedDict())
    old = kept.get(target.image.id)
    if again or old is None or old[1] != target.files or time.monotonic() - old[0] >= IMAGE_S:
        old = kept[target.image.id] = [time.monotonic(), target.files, *_read(ask, target), {}]
        kept.move_to_end(target.image.id)
        while len(kept) > 20:
            kept.popitem(last=False)
    _when, _files, found, problems, placed = old
    # (Only an image open in QGIS is moved.)
    files = files_of(ask, target)[0] if target.image.file and any(rows for _s, rows in found) else []
    key = tuple(x.shift for x in files)
    if key not in placed:
        move = mover(files)
        rows = []
        for source, there in found:
            for r in there:
                filed = place_of(r.geometry)
                if move is not None:
                    r = replace(r, geometry=moved(r.geometry, move))
                rows.append(Read(source, r, place_of(r.geometry) if move is not None else filed, ring_of(r.geometry), filed))
        placed.clear()
        placed[key] = rows
    return Results(placed[key], problems)


# ---- beside the records ---------------------------------------------------------------------------------


@dataclass
class Found:
    """The results of an image at or over the 確信度の下限 beside its records: `rows[i]` is what `read[i]` was found to be."""
    read: list[Read]
    rows: list[Row]
    look: AiLook
    carried: list
    #: The class name of each as the AI (or its source's `kinds`) says it, before the person's choice for it.
    names: list[str]
    #: How many results there are in all, and which are recorded and recorded as wrong (tags).
    total: int
    recorded: set[str]
    rejected: set[str]

    def row_of(self, tag: str) -> Optional[int]:
        return next((i for i, row in enumerate(self.rows) if row.tag == tag), None)


def _done(book: Any, image_id: str, rows: Sequence[Read], tables: set[str]) -> tuple[set[str], set[str]]:
    """
    The results recorded on the image and recorded as wrong there, by tag. One recorded from a detection layer before it was
    sent to a table is known by its run and its place, one recorded as wrong in an earlier run of its model by its place (as
    ui/ai_results_feed.py `_expand_states`).
    """
    here = [o for o in living(book.records) if o.image_id == image_id]
    areas = [a for a in book.areas if a.deleted_at is None and a.image_id == image_id and is_rejection(a)]
    recorded, rejected = recorded_tags(here), rejected_tags(areas)
    marks = [o for o in here if o.ai is not None and not o.ai.from_reading and o.ai.layer not in tables]
    wrong = [a for a in areas if a.ai.layer not in tables and len(a.ring) >= 3]
    for x in rows if marks or wrong else ():
        r = x.result
        if not x.source.detections or x.place is None or r.tag in recorded or r.tag in rejected:
            continue
        if any(same_run(r.detected_at, o.ai.detected_at) and holds(r.geometry, o.lon, o.lat, SAME_POINT_M) for o in marks):
            recorded.add(r.tag)
        elif any(same_run(r.detected_at, a.ai.detected_at) and holds({"rings": [a.ring]}, x.place[0], x.place[1], 0) for a in wrong):
            rejected.add(r.tag)
    return recorded, rejected | (_wrong_before(rows, areas) - recorded)


def _wrong_before(rows: Sequence[Read], areas: Sequence[Any]) -> set[str]:
    """The results where a person judged one of an earlier run of their model wrong (`fields.jobId`), by tag."""
    tags = {x.result.tag for x in rows}
    before = {s.label: earlier_rejections(s, tags, areas) for s in {x.source.label: x.source for x in rows}.values()}
    return {x.result.tag for x in rows if x.place is not None and rejected_before(x.result, x.place[0], x.place[1], x.ring, before[x.source.label])}


def can_record(ask: Ask, book: Any) -> str:
    """Why the results cannot be recorded here ('' they can): the roles in use, the layer's AI columns."""
    if not ask.env.allows(FEATURE):
        return refusal(FEATURE) or "担当の機能外"
    missing = book.ai_missing(ask=True)
    return f"{book.store.label} には AI の結果は記録不可（管理者に連絡: 列 {'・'.join(missing)} を追加）［E704］" if missing else ""


def beside(ask: Ask, book: Any, image: Any, found: Results, said: Said, records: bool) -> Found:
    """The results beside the records of the image and what may still be there (in the book's order: InputEnv.run)."""
    config = ask.config()
    with book.lock:
        observations, taxonomy = list(book.records), book.kept_taxonomy()
    recorded, rejected = _done(book, image.id, found.rows, {s.label for s in result_sources(config)})
    levels = {c.label for c in book.confidences()}
    read = [x for x in found.rows if x.result.score is None or x.result.score >= said.least]
    rules = {id(s): rules_for(s, config) for s in {id(x.source): x.source for x in read}.values()}
    kinds: dict[str, dict] = {}
    rows, open_ones, names = [], [], []
    for i, x in enumerate(read):
        source, r, entry, name = x.source, x.result, None, ""
        if x.place is not None:
            if source.detections and not r.kind:
                # The class as the plugin's own detection records it (the model's kinds, else the classification).
                if r.model not in kinds:
                    kinds[r.model] = model_kinds(config, r.model)
                r = replace(r, kind=detected_kind(r.cls, kinds[r.model], taxonomy))
            entry = import_entry(r, source, *x.place)
            name = kind_for(r, source)
            entry.kind = book.settled_kind(said.kinds.get(name) or name)
            entry.confidence = entry.confidence if entry.confidence in levels else ""
        names.append(name)
        done = r.tag in recorded or r.tag in rejected
        rows.append(Row(r.tag, entry, r.score, done, pick=said.picks.get(r.tag), check=rules[id(source)].check_score))
        if entry is not None and not done:
            ring = x.ring or outline_of(entry.lon, entry.lat, entry.length, entry.width, entry.heading)
            open_ones.append((i, ContinuationFound(entry.lon, entry.lat, entry.kind, entry.length, entry.heading, score=r.score, ring=ring,
                                                   rules=rules[id(source)])))
    carried = book.carried_for(image.id)
    here, continued = matched(open_ones, image.id, observations, carried, taxonomy)
    for i, o in here.items():
        rows[i].here = o
    for i, c in continued.items():
        rows[i].continued = c
    look = look_of(book, rows, [c.source for c in carried], taxonomy, records, said.sure)
    return Found(read, rows, look, carried, names, len(found.rows), recorded, rejected)


# ---- what the page shows ----------------------------------------------------------------------------------


def _outline(x: Read, e: ImportEntry) -> Optional[list]:
    """The outline drawn: the AI's polygon (its box when it has too many points), else the thing's as measured."""
    if x.ring is None:
        return outline_of(e.lon, e.lat, e.length, e.width, e.heading)
    return x.ring if len(x.ring) <= MOST_POINTS else ring_of({"rings": [x.ring]}, MOST_POINTS)


def _option_value(o: Any) -> dict:
    s = o.source
    return {"object": o.object_id, "name": s.object_name, "kind": s.kind, "distance": o.distance, "text": o.text, "reasons": list(o.reasons),
            "rule": o.rule.text if o.rule is not None and not o.rule.default else ""}


def _result_value(book: Any, found: Found, i: int) -> dict:
    x, row = found.read[i], found.rows[i]
    e, r = row.entry, x.result
    return {"tag": row.tag, "source": x.source.label, "cls": r.cls, "called": found.names[i], "kind": e.kind, "problem": book.kind_problem(e.kind),
            "name": e.object, "activity": e.activity, "confidence": e.confidence, "note": e.note, "score": r.score, "model": r.model,
            "detectedAt": r.detected_at, "lon": e.lon, "lat": e.lat, "length": e.length, "width": e.width, "heading": e.heading, "ring": _outline(x, e),
            "origin": origin_text(e.ai)}


def look(ask: Ask, body: Any) -> dict:
    """
    What the AI found in the image ({image, ai: Said, again}): {on, why (it cannot be recorded), problems, checks (点検で継続 is
    set), total, below, recorded, rejected, results: those not recorded yet, `state` 「matched」(`object`, `sure`, `settled`),
    「new」(`options`: the things it may be) or 「here」(`record`)…, maybe: {thing: tag}, none: [things], more, over}.
    """
    ask.need(RECORD, "観測記録の作成")
    target = target_of(ask, field_of(body, "image"))
    sources = result_sources(ask.config())
    # (A table over the 表示の上限 is left out as the page's own panels leave it out.)
    if not sources or not all(ask.shows("TBL_DETECTION" if s.detections else "TBL_AI_RESULT") for s in sources):
        return {"on": False}
    said, book = said_of(body), ask.book()
    image = ask.env.run("この画像と周辺の記録の取得", lambda b: b.read_elsewhere(target.image, again=False), read=True)
    read = results(ask, target, field_of(body, "again") is True)
    why = can_record(ask, book)

    def work(book: Any) -> dict:
        book.know_classes()
        found = beside(ask, book, image, read, said, not why)
        there = {c.source.object_id: c.source for c in found.carried}
        look, out, over = found.look, [], 0

        def shown(o: Observation) -> bool:
            return ask.shows("TBL_OBSERVATION", o.level)

        def options(row: Row) -> list[dict]:
            return [_option_value(o) for o in (row.continued.options if row.continued is not None else ())
                    if o.object_id in there and o.object_id not in look.matched and shown(o.source)]

        for thing, i in look.matched.items():
            if not shown(there[thing]):
                over += 1  # (A thing over the 表示の上限: neither offered nor taken for a new one.)
                continue
            option = next(o for o in found.rows[i].continued.options if o.object_id == thing)
            out.append({**_result_value(book, found, i), **_option_value(option), "name": found.rows[i].entry.object,
                        "kind": found.rows[i].entry.kind, "state": "matched", "sure": thing in look.sure, "settled": thing in look.settled,
                        "picked": found.rows[i].pick is not None})
        for record, i in look.seen.items():
            if shown(found.rows[i].here):
                out.append({**_result_value(book, found, i), "state": "here", "record": record})
            else:
                over += 1
        out += [{**_result_value(book, found, i), "state": "new", "options": options(found.rows[i])} for i in look.new[:MOST_RESULTS]]
        config = ask.config()
        return {"on": True, "why": why, "problems": read.problems, "checks": any(rules_for(s, config).check_score is not None for s in sources),
                "total": found.total, "below": found.total - len(found.read), "recorded": sum(1 for x in found.read if x.result.tag in found.recorded),
                "rejected": sum(1 for x in found.read if x.result.tag in found.rejected and x.result.tag not in found.recorded),
                "unplaced": sum(1 for row in found.rows if row.entry is None), "results": out,
                "maybe": {thing: found.rows[i].tag for thing, i in look.maybe.items() if shown(there[thing])},
                "none": [thing for thing in look.none if shown(there[thing])], "more": max(0, len(look.new) - MOST_RESULTS), "over": over}

    out = ask.env.run("AI の結果と記録の照合", work, read=True)
    name_scenes(ask, target, out["results"])
    return out


# ---- recording --------------------------------------------------------------------------------------------


class AskClasses(Exception):
    """Results to be recorded have class names the classification does not have: asked of the person first ([(name, how many)])."""

    def __init__(self, names: list[tuple[str, int]]):
        super().__init__("分類が未選択")
        self.names = names

    def value(self) -> dict:
        return {"ok": False, "ask": "classes", "text": "AI のクラス名が分類体系にないため、記録する分類を選択",
                "names": [{"name": name, "count": n} for name, n in self.names]}


def _with_places(ask: Ask, target: Target, made: Sequence[tuple[Read, ImportEntry]]) -> list[ImportEntry]:
    """The entries with their pixel in the image's file (where the file puts them) and the building each is in."""
    from .. import buildings as bl
    from ..dash_views.places import own_pixel_at

    files = files_of(ask, target)[0]
    s = getattr(ask.config(), "buildings", None)
    holding: list = [None] * len(made)
    if s is not None and made and ask.book().keeps_building():
        try:
            holding = bl.buildings_holding(ask.client(), s, [(e.lon, e.lat) for _x, e in made])
        except Exception:  # noqa: BLE001 (recorded without it, as the dock does)
            pass
    return [replace(e, pixel=own_pixel_at(files, x.filed[0], x.filed[1]) if x.filed else None, building=b.id if b is not None else "")
            for (x, e), b in zip(made, holding)]


def _allowed(ask: Ask, book: Any) -> None:
    ask.need(FEATURE, "AI の結果の記録")
    why = can_record(ask, book)
    if why:
        raise InputError(why)


def _changed() -> InputError:
    return InputError("AI の結果か記録が変わったため未記録（最新を取得）")


def entries(ask: Ask, target: Target, image: Any, said: Said, tags: Sequence[str]) -> list[ImportEntry]:
    """
    These results as they are recorded (new things, or the continuation of the thing matched or chosen: `picks`), those
    recorded meanwhile left out. AskClasses when a class has to be chosen first; one said to be left out (`kinds`: "") is.
    """
    read = results(ask, target)

    def work(book: Any) -> tuple:
        book.know_classes()
        found = beside(ask, book, image, read, said, True)
        by_tag = {row.tag: i for i, row in enumerate(found.rows)}
        out, asked = [], {}
        for tag in tags:
            i = by_tag.get(tag)
            if i is None and tag not in found.recorded and tag not in found.rejected:
                raise _changed()
            if i is None or found.rows[i].done or found.rows[i].entry is None:
                continue
            row, x = found.rows[i], found.read[i]
            e, source = row.entry, row.carry
            if row.pick and (source is None or source.object_id != row.pick):
                raise _changed()
            if source is not None:
                e = continued_as(e, row.continued, source)
            if book.kind_problem(e.kind) and (source is None or book.unclassed(source)):
                if said.kinds.get(found.names[i]) != "":
                    asked[found.names[i]] = asked.get(found.names[i], 0) + 1
                continue
            out.append((x, e))
        return out, asked

    made, asked = ask.env.run("AI の結果の確認", work, read=True)
    if asked:
        raise AskClasses(list(asked.items()))
    return _with_places(ask, target, made)


def carried_entries(ask: Ask, target: Target, image: Any, said: Said, found: dict[str, str]) -> dict[str, ImportEntry]:
    """For obs_new's `carry`: the results ({thing's id: tag}) the page shows as matched, by thing; an InputError when one no longer is."""
    if not found:
        return {}
    _allowed(ask, ask.book())
    made = entries(ask, target, image, said, list(found.values()))
    out = {e.carry.object_id: e for e in made if e.carry is not None}
    if any(thing not in out or out[thing].tag != tag for thing, tag in found.items()):
        raise _changed()
    return out


def form_entry(ask: Ask, target: Target, image: Any, said: Said, tag: str, lon: float, lat: float, source: Optional[Observation],
               record_id: str = "") -> Optional[ImportEntry]:
    """
    For obs_new's `save`: the result the form was opened with (its class is the form's), as the record it is made into keeps
    it (core/ai_match.in_form); None when the record is the person's own. `record_id`: the form's record, saved already when
    its answer did not come and 保存 is pressed again: made from the result as it was.
    """
    _allowed(ask, ask.book())
    read = results(ask, target)

    def work(book: Any) -> Any:
        found = beside(ask, book, image, read, said, True)
        i, own = found.row_of(tag), book.record(record_id) if record_id else None
        if i is not None and found.rows[i].entry is not None and own is not None:
            stays = tag in recorded_tags([own]) and (not own.ai.continuation or (lon, lat) == (own.lon, own.lat))
            return found.read[i], replace(found.rows[i].entry, ai=own.ai) if stays else None
        if i is None or found.rows[i].done or found.rows[i].entry is None:
            raise InputError("この AI の結果は記録済みか、一覧になし（最新を取得）")
        row, e = found.rows[i], found.rows[i].entry
        if row.carry is not None and source is not None and source.object_id == row.carry.object_id:
            e = continued_as(e, row.continued, row.carry)
        return found.read[i], in_form(e, lon, lat, source)

    x, e = ask.env.run("AI の結果の確認", work, read=True)
    return _with_places(ask, target, [(x, e)])[0] if e is not None else None


def record(ask: Ask, body: Any) -> dict:
    """
    Results recorded ({image, tags, ai: Said}), each as a new thing or as the continuation of the thing chosen for it, in one
    save: {ok: True, said, records, wrote}, or {ok: False, ask: "classes" (AskClasses) or "open" (one's 担当 of another image)}.
    """
    tags = texts(field_of(body, "tags"), MOST_AT_ONCE, 500)
    if not tags:
        raise InputError("AI の結果を選択")
    ask.need(FEATURE, "AI の結果の記録")
    target, image, said = *writing(ask, body), said_of(body)
    _allowed(ask, ask.book())
    try:
        made = entries(ask, target, image, said, tags)
    except AskClasses as asked:
        return asked.value()
    if not made:
        raise InputError("記録する AI の結果なし（記録済み・誤検出か、分類なし）")
    first, warn = obs_work.take_first(ask, image)
    if first is not None:
        return obs_work.open_first(first)

    def work(book: Any) -> tuple:
        saved = book.add_many(made, image=image.id)
        if not saved:
            raise InputError(book.status or "保存できず")
        return saved, book.status

    saved, words = ask.env.run("AI の結果の記録（ダッシュボード）", work)
    ask.env.changed("obs_new", [image.id])
    left = f"{len(tags) - len(made)} 件は記録済み・誤検出か、分類なしのため除外" if len(made) < len(tags) else ""
    return {"ok": True, "said": "。".join(x for x in (words, left, warn) if x), "records": [full_value(o, ask.env.names()) for o in saved],
            "wrote": wrote_records(ask)}


def reject(ask: Ask, body: Any) -> dict:
    """Results recorded as wrong ({image, tags, ai: Said}: 誤検出, a small area around each): {ok, said, wrote}."""
    tags = set(texts(field_of(body, "tags"), MOST_AT_ONCE, 500))
    if not tags:
        raise InputError("AI の結果を選択")
    ask.need(FEATURE, "AI の誤検出の記録")
    target, image, said = *writing(ask, body), said_of(body)
    missing = ask.book().ai_missing(areas=True, ask=True)
    if missing:
        raise InputError(f"{ask.book().area_store.label} には AI の誤検出は記録不可（管理者に連絡: 不可範囲・誤検出のレイヤーに列 {'・'.join(missing)} を追加）［E704］")
    read = results(ask, target)

    def look(book: Any) -> list:
        found = beside(ask, book, image, read, said, True)
        return [(ring, origin_for(x.result, x.source, rejected=True)) for x, row in zip(found.read, found.rows) if row.tag in tags and not row.done
                for ring in [rejection_ring(x.result.geometry, x.result.length)] if ring is not None]

    specs = ask.env.run("AI の結果の確認", look, read=True)
    if not specs:
        raise InputError("誤検出にする結果なし（記録済み・誤検出済みか、位置なし）")
    first, warn = obs_work.take_first(ask, image)
    if first is not None:
        return obs_work.open_first(first)

    def work(book: Any) -> str:
        if not book.add_rejections(specs, image=image.id):
            raise InputError(book.status or "保存できず")
        return book.status

    words = ask.env.run("AI の誤検出の記録（ダッシュボード）", work)
    ask.env.changed("obs_new", [image.id])
    area = getattr(getattr(ask.book().area_store, "config", None), "url", None)
    return {"ok": True, "said": "。".join(x for x in (words, warn) if x), "wrote": wrote(area, getattr(ask.config(), "assignments", None))}


# ---- 「点検して完了」 -----------------------------------------------------------------------------------------


def _settled(book: Any, found: Found, image_id: str) -> list[AiMatch]:
    """The things the surest results settle (not in a 不可範囲), as the 点検's list shows them."""
    left = {c.source.object_id for c in found.carried} - {c.source.object_id for c in book.unseen_carried(found.carried, image_id)}
    out: dict[str, AiMatch] = {}
    for row in found.rows:
        source = row.carry if not row.done and row.here is None else None
        if source is not None and source.object_id in left and source.object_id not in out and settles(
                book, row.entry, row.continued, row.score, row.check, source):
            out[source.object_id] = match_of(row, source)
    return list(out.values())


def at_check(ask: Ask, target: Target, body: Any) -> obs_work.AiAtCheck:
    """What the 点検 of the image asks (obs_work.finish): {ai: Said, keep: {thing: tag}}."""
    said = said_of(body)
    return obs_work.AiAtCheck(lambda: _settles(ask, target, said), lambda left: _carry_settled(ask, target, said, left), pairs(field_of(body, "keep")))


def _settles(ask: Ask, target: Target, said: Said) -> tuple[list[AiMatch], str]:
    """What the image's results settle in its 点検 (none where `checkScore` is not set), and what the 点検 could not look at ('' nothing)."""
    config = ask.config()
    if not any(rules_for(s, config).check_score is not None for s in result_sources(config)) or can_record(ask, ask.book()):
        return [], ""
    read = results(ask, target)
    unread = f"AI の一致による継続（{'・'.join(read.problems)}）" if read.problems else ""

    def work(book: Any) -> list[AiMatch]:
        image = book.read_elsewhere(target.image, again=False)
        return _settled(book, beside(ask, book, image, read, said, True), image.id)

    return ask.env.run("AI の結果の確認", work, read=True), unread


def _carry_settled(ask: Ask, target: Target, said: Said, matches: Sequence[AiMatch]) -> None:
    """The things left in the 点検's list recorded as 継続 (点検で自動継続: nobody looked at each); InputError when not saved."""
    wanted = {m.object_id: m.result for m in matches}
    if not wanted:
        return
    _allowed(ask, ask.book())
    image = ask.env.run("記録の確認", lambda b: b.read_elsewhere(target.image, again=False), read=True)
    made = [replace(e, ai=replace(e.ai, continuation=CONTINUED_AT_CHECK)) for e in entries(ask, target, image, said, list(wanted.values()))
            if e.carry is not None and wanted.get(e.carry.object_id) == e.tag]
    if not made:
        return

    def work(book: Any) -> None:
        if not book.add_many(made, image=image.id, done=f"AI の一致で {len(made)} の対象物を継続"):
            raise InputError(f"AI の一致の継続を保存できず（担当は作業中のまま）: {book.status}")

    ask.env.run("AI の一致を継続（ダッシュボード）", work)
    ask.env.changed("obs_new", [image.id])


ROUTES = {
    ("POST", "/ai"): look,
    ("POST", "/ai_record"): record,
    ("POST", "/ai_reject"): reject,
}
