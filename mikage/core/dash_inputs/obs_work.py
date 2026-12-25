"""
担当 (分担, core/obs/assignments.py) of the images recorded on from a dashboard (obs_new.py): taken with the first record,
and closed by 「点検して完了」, by the rules of 観測記録's dock (ui/obs_dock/ownership.py; tsudo 2026-12-05):

* One's 担当 of another image not closed comes first: closed, or given back when nothing of one's own is recorded there.
* 排他: the image is taken before the record, which is not made when someone else holds it. 協業: beside the others' rows;
  a 担当 that could not be taken does not stop the record (said).
* 完了: the 点検 first (core/obs/self_check.py); nothing found, 完了 at once, else what was found is shown and 完了 comes with
  the person's word. The 点検 in the audit log, one's records 確認待ち (確認の流れ), then the 担当 完了.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Sequence

from .. import audit
from ..esri import EsriError
from ..obs.api import (
    DONE, IMPOSSIBLE_MOVE, UNHANDLED, Assignment, AssignmentRepository, CheckSettings, RecordQuery, TakenError, check_image, holders_of, is_mine, open_elsewhere,
    own_row, same_person, with_status,
)
from .common import Ask, InputError

#: An image known to be one's own is not asked again for this long (s): records made one after another.
OWN_S = 60


def _source(ask: Ask) -> Any:
    """The 分担 table when recording takes the image; None without one (or `claimOnRecord: false`)."""
    source = getattr(ask.config(), "assignments", None)
    return source if source is not None and getattr(source, "claim_on_record", True) else None


def on(ask: Ask) -> bool:
    """Whether records take their image (the page shows its 担当 then)."""
    return _source(ask) is not None


def _repository(ask: Ask, source: Any) -> AssignmentRepository:
    return AssignmentRepository(ask.client(), source, None)


def _own(ask: Ask) -> dict:
    return ask.kept.setdefault("obs_work_own", {})


def _row(x: Assignment, user: str) -> dict:
    return {"image": x.image_id, "name": x.image_name or x.image_id, "time": x.image_time, "who": x.assignee, "status": x.status, "since": x.taken_at,
            "mine": same_person(x.assignee, user)}


def _value(rows: list, source: Any, image_id: str, user: str) -> dict:
    own = own_row(rows, image_id, user) if user else None
    return {"on": True, "shared": bool(source.shared), "mine": own.status if own is not None else "",
            "holders": [_row(x, user) for x in holders_of(rows, image_id)],
            "open": [_row(x, user) for x in open_elsewhere(rows, user, image_id)] if user else [], "why": ""}


def work_value(ask: Ask, image_id: str) -> dict:
    """The image's 担当 as the page shows it: one's own state on it, who holds it, one's 担当 open on other images."""
    source = _source(ask)
    if source is None:
        return {"on": False, "shared": True, "mine": "", "holders": [], "open": [], "why": ""}
    try:
        # (Every row not 完了: the table of who holds what now is a screenful.)
        rows = _repository(ask, source).load_assignments("", ask.now)
    except EsriError as error:
        return {"on": True, "shared": bool(source.shared), "mine": "", "holders": [], "open": [], "why": f"分担の表は取得不可: {error}"}
    return _value(rows, source, image_id, (ask.env.user() or "").strip())


def take_first(ask: Ask, image: Any) -> tuple[Optional[dict], str]:
    """
    The image (ObservedImage) made one's 担当 before a record of it is written: (what the page shows instead of the record:
    one's 担当 to be closed first; None: go on, what to say besides). An InputError when someone else holds it (排他).
    """
    source = _source(ask)
    if source is None:
        return None, ""
    user, own = ask.user(), _own(ask)
    if time.monotonic() - own.get((user, image.id), -OWN_S) < OWN_S:
        return None, ""
    repo = _repository(ask, source)
    try:
        rows = repo.load_assignments("", ask.now)
        if own_row(rows, image.id, user) is None:
            if open_elsewhere(rows, user, image.id):
                return _value(rows, source, image.id, user), ""
            repo.take(image.id, user, ask.now, image.name, image.time)
            ask.env.changed("work", [image.id])
    except TakenError as error:
        raise InputError(f"担当は取得不可のため記録しない: {error}") from None
    except EsriError as error:
        if not source.shared:
            raise InputError(f"担当は取得不可のため記録しない: {error}") from None
        return None, f"担当は取得不可（記録は保存）: {error}"
    own[(user, image.id)] = time.monotonic()
    return None, ""


def open_first(first: dict) -> dict:
    """What a write answers instead of writing (take_first)."""
    return {"ok": False, "ask": "open", "text": "ほかの画像の担当が未完了（先に点検して完了するか、手放す）", "work": first}


def _mine(ask: Ask, image_id: str) -> tuple[Any, AssignmentRepository, Assignment]:
    source = _source(ask)
    if source is None:
        raise InputError("分担の表が未設定（管理者に連絡: assignments）［E703］")
    repo, user = _repository(ask, source), ask.user()
    x = own_row(repo.assignments_of_images([image_id]).get(image_id, []), image_id, user)
    if x is None:
        raise InputError("この画像に自分の担当なし（最新を取得）")
    return source, repo, x


@dataclass
class AiAtCheck:
    """What the AI's results settle in a 点検 (obs_ai.py)."""
    #: The things of the images before and after they settle, and what could not be looked at ('' nothing).
    matches: Callable[[], tuple[list, str]]
    #: Those left in the list recorded as 継続; InputError when they are not saved.
    carry: Callable[[Sequence[Any]], None]
    #: Those the person left in the list: {thing's id: the result's tag}.
    keep: dict[str, str] = field(default_factory=dict)


def check(ask: Ask, x: Assignment, image: Any, source: Any, ai: Optional[AiAtCheck] = None) -> Any:
    """
    点検 of one's work on a 担当's image (its records read again, those of its individuals before and after it too): a
    CheckResult. `image`: the ObservedImage with its gap read (obs_new.py), None when not found (what may still be there is
    not looked for, as in QGIS for an image not open). `ai`: what the AI's results settle of it, listed (`matches`).
    """
    settings = getattr(source, "checks", None) or CheckSettings()
    names = ask.env.names()
    matches, not_looked = ai.matches() if ai is not None else ([], "")

    def work(book) -> Any:
        if image is not None:
            book.read_elsewhere(image, again=False)
        book.fetch(RecordQuery(image_ids=(x.image_id,)))
        book.fetch_areas([x.image_id])
        unread = ""
        if settings.on(IMPOSSIBLE_MOVE):
            try:
                book.fetch_individuals(x.image_id)
            except Exception:  # noqa: BLE001 (said as not checked)
                unread = "ありえない移動（個体の前後の記録が未取得）"
        with book.lock:
            records = list(book.records)
        result = check_image(x.image_id, x.image_name or x.image_id, records, lambda n: is_mine(n, names),
                             carried=book.carried_for(x.image_id) if image is not None else None, taxonomy=book.kept_taxonomy(), settings=settings, shared=bool(source.shared), spec_fields=book.spec_fields,
                             matches=[m for m in matches if ask.shows("TBL_OBSERVATION", next((o.level for o in records if o.id == m.record_id), ""))])
        if not_looked and any(f.check == UNHANDLED for f in result.findings):
            result.skipped.append(not_looked)
        if unread:
            result.skipped.append(unread)
        return result

    return ask.env.run("点検する記録の取得", work, read=True)


def check_value(ask: Ask, book: Any, result: Any) -> dict:
    """The 点検 as the page shows it (nothing of a record over the 表示の上限 but that there is something)."""
    levels = {o.id: o.level for o in list(book.records)}

    def finding(f: Any) -> dict:
        shown = all(ask.shows("TBL_OBSERVATION", levels.get(i, "")) for i in f.record_ids)
        return {"check": f.check, "label": f.label, "text": f.text if shown else "表示の上限を超える記録（QGIS で確認）",
                "records": list(f.record_ids) if shown else [], "lon": f.lon if shown else None, "lat": f.lat if shown else None}

    # (`matches`: only those that may be shown; the least sure first.)
    return {"findings": [finding(f) for f in result.findings], "skipped": list(result.skipped), "own": result.own_records, "summary": result.summary(),
            "matches": [{"object": m.object_id, "record": m.record_id, "tag": m.result, "name": m.name, "kind": m.kind, "score": m.score,
                         "distance": m.distance, "lon": m.lon, "lat": m.lat, "text": m.text} for m in result.matches]}


def _kept(ask: Ask, image: Any, result: Any, keep: dict[str, str]) -> Any:
    """The 点検 as the person left its list (`keep`), None when what it said no longer holds: the results or the records changed."""
    now = {m.object_id: m.result for m in result.matches}
    # (One recorded meanwhile, by oneself or someone else: nothing left to do for it.)
    left = {c.source.object_id for c in ask.book().carried_for(image.id)} if image is not None and keep else set()
    if any(thing in left and now.get(thing) != tag for thing, tag in keep.items()):
        return None
    return result.settle({thing for thing in keep if thing in now})


def finish(ask: Ask, image: Any, image_id: str, why: str, sure: bool, ai: Optional[AiAtCheck] = None) -> dict:
    """
    「点検して完了」 of one's 担当 of an image: {ok: True, said} once 完了, or {ok: False, check} with what was found (`sure`:
    the person's word to go on, `why`: their reason). What the AI settles (`ai`) and the person left in the list is recorded
    first. What fails on the way leaves the 担当 作業中, done again when pressed again.
    """
    source, repo, x = _mine(ask, image_id)
    result = check(ask, x, image, source, ai)
    if not sure and not (result.clean and not result.skipped):
        return {"ok": False, "check": check_value(ask, ask.book(), result)}
    if result.matches or ai is not None and ai.keep:
        settled = _kept(ask, image, result, ai.keep)
        if settled is None:
            return {"ok": False, "check": check_value(ask, ask.book(), result), "text": "AI の結果か記録が変わったため、点検をやり直し"}
        result = settled
        ai.carry(result.matches)
    note = result.summary() + (f"。理由: {why}" if why else "")
    audit.record("assignment", "obs-check", x.label, result="warning" if result.findings else "ok", count=len(result.findings),
                 detail={"image": image_id, "findings": [f"{f.label}: {f.text}" for f in result.findings], "note": note, "from": "dashboard",
                         **({"continued": [f"{m.object_id}: {m.text}" for m in result.matches]} if result.matches else {})})
    said = [f"AI の一致で {len(result.matches)} の対象物を継続"] if result.matches else []
    said.append(f"{x.label}: {'注意なしで' if result.clean else ''}担当を完了")
    book = ask.book()
    if book.reviews is not None:
        names = ask.env.names()
        areas_for, double_check = ask.env.finishing()

        def holders() -> list[str]:
            return [h.assignee for h in holders_of(repo.assignments_of_images([image_id]).get(image_id, []), image_id)]

        sent = ask.env.run("確認待ちにする", lambda b: b.submit_work(image_id, x.image_name or image_id, lambda n: is_mine(n, names), note,
                                                             areas_for, holders, double_check() if double_check is not None else None))
        if sent:
            said.append(f"確認待ちに {len(sent)} 件（{'・'.join(r.area_name or r.area_id for r in sent)}）")
        if getattr(sent, "sure", 0):
            said.append(f"確認済み {sent.sure} 件（二重確認なし）")
    repo.update(with_status(x, DONE, ask.now), x)
    _own(ask).pop((ask.user(), image_id), None)
    ask.env.changed("work", [image_id])
    return {"ok": True, "said": "。".join(said)}


def release(ask: Ask, image_id: str) -> str:
    """「手放す」: one's 担当 of an image given back, when nothing of one's own is recorded there (else it is to be 完了)."""
    _source_, repo, x = _mine(ask, image_id)
    names = ask.env.names()
    own = ask.env.run("担当の画像の記録の取得", lambda b: [o for o in b.fetch(RecordQuery(image_ids=(image_id,)))
                                                 if o.image_id == image_id and o.deleted_at is None and is_mine(o.recorded_by, names)], read=True)
    if own:
        raise InputError(f"自分の記録 {len(own)} 件があるため手放せない（点検して完了）")
    repo.release(x)
    _own(ask).pop((ask.user(), image_id), None)
    ask.env.changed("work", [image_id])
    return f"{x.label}: 担当を手放した"
