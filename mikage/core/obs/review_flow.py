"""
確認の流れ in the book (core/obs/reviews.py; tsudo 2026-12-05, 観測記録の
品質保証): the records' states as they are saved, a 担当's 完了 put in the
queue by 地域, 訂正 and 同定 queued, and the reviewer's 確認済み・差し戻し.
A part of ObservationBook (its store, records, lock and messages).

Nothing here runs without the store's `reviews` (TBL_OBS_REVIEW): records
are then saved as before, without a state.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Callable, Iterable, Optional, Sequence

from ..esri import UnreachableError
from .assignments import same_person
from .flows import now_ms
from .model import Observation
from .reviews import (
    ASSIGNMENT, CORRECTION, DONE, IDENTIFY, OPEN_STATES, RETURNED, REVIEWING, WAITING, WORKING, Review, changed_fields,
    is_correction, joined_note, new_review, restored, unit_areas, virtual_areas,
)


def _error_text(error: Exception) -> str:
    return getattr(error, "message", "") or str(error)


def put_corrections(store: Any, me: str, images: dict, pending: Sequence[tuple], now: int) -> dict[str, str]:
    """
    訂正 put in the queue (`store`: the reviews' EsriReviewStore): one review
    per image × the person who changed them (`me`), joined while nobody has
    taken it; each record's values before kept from its first change (the
    last sure ones). `images`: {record id: (image id, image name)};
    `pending`: (record id, {field: value before}, sure) of records saved.
    A record 確認待ち changed by a person, not in a 訂正 of their own waiting,
    is back in work: {record id: 作業中} to be written (its 担当 taken by the
    change; 確認待ち again at its 完了, and a review of it meanwhile leaves it:
    finish_review takes only those still 確認待ち). Raises what the store raises.
    """
    by_image: dict[str, list] = {}
    for p in pending:
        if p[0] in images:
            by_image.setdefault(images[p[0]][0], []).append(p)
    back: dict[str, str] = {}
    for image_id, items in by_image.items():
        rows = store.of_image(image_id)
        mine = next((r for r in rows if r.kind == CORRECTION and r.state == WAITING and r.subjects == (me,)), None)
        gone = superseded(rows)
        returned = [r for r in rows if r.kind == CORRECTION and r.state == RETURNED and r.id not in gone]
        definite = [p for p in items if p[2] or (mine is not None and p[0] in mine.record_ids)]
        joined = {p[0] for p in definite}
        back.update({p[0]: WORKING for p in items if p[0] not in joined})
        if not definite:
            continue
        r = mine or new_review(CORRECTION, image_id=image_id, image_name=images[definite[0][0]][1], subjects=(me,), submitted_at=now)
        values = {k: dict(v) for k, v in r.before.items()}
        ids = list(r.record_ids)
        earlier: list[str] = [x for x in (r.previous or "").split(",") if x]
        for rid, changed, _sure in definite:
            # Sent back before: its values before are those of then (the last sure ones).
            back_of = next((x for x in returned if rid in x.before), None)
            if back_of is not None:
                changed = {**changed, **back_of.before[rid]}
                if back_of.id not in earlier:
                    earlier.append(back_of.id)
            kept = values.setdefault(rid, {})
            for k, v in changed.items():
                kept.setdefault(k, v)
            if rid not in ids:
                ids.append(rid)
        store.save([replace(r, before=values, record_ids=tuple(ids), previous=",".join(earlier))])
    return back


def taken_over(o: Observation, mine: Callable[[str], bool], held: Optional[Sequence[str]]) -> bool:
    """
    Whether a record 作業中 not made by oneself is one's to finish at one's
    完了: its maker and its last changer are oneself or no longer hold the
    image (`held`: who does now; None, not known: only one changed last by
    oneself). A 担当 handed over (「ほかの人に渡す」), a record sent back and
    put right by someone else, one changed after it was 確認待ち (tsudo
    2026-12-05: none is left 作業中 with nobody to finish it).
    """
    if o.review_state != WORKING or mine(o.recorded_by):
        return False
    if held is None:
        return bool(o.updated_by) and mine(o.updated_by)
    others = [p for p in (o.recorded_by, o.updated_by) if p and not mine(p)]
    return not any(same_person(p, h) for p in others for h in held)


def superseded(reviews: Iterable[Review]) -> set[str]:
    """The ids of reviews a later one followed (sent again, put back): PREVIOUS_ID of any (several by commas)."""
    return {p.strip() for r in reviews for p in (r.previous or "").split(",") if p.strip()}


class ReviewFlowPart:
    """ObservationBook's 確認の流れ."""

    @property
    def reviews(self):
        """The store's 確認の記録 (EsriReviewStore), None when its records are not reviewed."""
        return getattr(self.store, "reviews", None)

    # ---- states as records are saved ----------------------------------------------------------

    def _reviewed(self, rows: list[Observation], corrects: bool) -> list[Observation]:
        """
        Records about to be saved, with their 確認の状態: a new one 作業中; a
        sure one changed by a person (`corrects`: the form, 一括編集, moved) a
        訂正 (確認待ち, its values before kept for the queue: _corrections);
        one sent back and changed, 作業中 again (its 担当). Others keep theirs.
        """
        if self.reviews is None:
            return rows
        with self.lock:
            before = {o.id: o for o in self.records}
        out, pending = self._review_states(rows, corrects, before)
        if getattr(self, "_corrections", None) is None:
            self._corrections = []
        self._corrections.extend(pending)
        return out

    def _review_states(self, rows: list[Observation], corrects: bool,
                       before: dict[str, Observation]) -> tuple[list[Observation], list[tuple]]:
        """
        _reviewed's work on records against `before` (each one's record as
        it was, by id; missing: a new one): the records with their state,
        and the 訂正 to queue once they are saved ((id, values before, sure)).
        Also for records sent behind the screen (送信中, book._hold), whose
        record before is the one listed before they were held.
        """
        out: list[Observation] = []
        pending: list[tuple] = []
        for o in rows:
            was = before.get(o.id)
            if was is None:
                out.append(o if o.review_state else replace(o, review_state=WORKING))
                continue
            state = was.review_state
            if corrects and is_correction(was):
                changed = changed_fields(was, o)
                if changed:
                    pending.append((o.id, changed, True))
                    state = WAITING
            elif corrects and state == WAITING:
                # Maybe a 訂正 not looked at yet: joined to it when it is one's own (_queue_corrections).
                changed = changed_fields(was, o)
                if changed:
                    pending.append((o.id, changed, False))
            elif corrects and state == RETURNED:
                state = WORKING
            out.append(replace(o, review_state=state) if state != o.review_state else o)
        return out, pending

    def _queue_corrections(self, saved: Sequence[Observation], pending: Optional[Sequence[tuple]] = None) -> None:
        """
        The 訂正 of records just saved put in the queue (put_corrections).
        `pending`: those of records sent behind the screen (send_held); else
        those _reviewed kept for this save. The server not reached (offline):
        kept to be sent after the records (送信待ち).
        """
        if pending is None:
            pending = getattr(self, "_corrections", None) or []
            self._corrections = []
        store = self.reviews
        done = {o.id: o for o in saved}
        pending = [tuple(p) for p in pending if p[0] in done]
        if store is None or not pending:
            return
        me = self.observer()
        images = {o.id: (o.image_id, o.image_name) for o in done.values()}
        try:
            back = put_corrections(store, me, images, pending, now_ms())
            self._set_states(back)
        except Exception as error:  # noqa: BLE001 (said: the records are saved)
            if self._keep_review_work(error, me, {}, pending, images):
                return
            self._say(f"訂正を確認の記録に入れられない（記録は保存）: {_error_text(error)}")

    def _keep_review_work(self, error: Exception, me: str, states: dict, pending: Sequence[tuple], images: dict) -> bool:
        """
        A 訂正 (its records' states, its review) the server did not take
        because it cannot be reached: kept on this computer and sent after the
        records (OfflineObservationStore.keep_review_work); False when it
        is not kept (another failure, a store without 送信待ち).
        """
        keep = getattr(self.store, "keep_review_work", None)
        if not callable(keep) or not (isinstance(error, UnreachableError) or getattr(self.store, "offline", False)):
            return False
        try:
            keep(me, states, list(pending), images)
        except Exception:  # noqa: BLE001 (not kept: said as a failure)
            return False
        self._say("訂正はサーバーにつながったら確認に回す（送信待ち）")
        return True

    def _removed_reviewed(self, removed: Sequence[Observation], kept: Sequence[Observation]) -> None:
        """Sure records deleted by a person (kept, marked): a 訂正 too (確認待ち; 「変更前に戻す」 brings them back)."""
        if self.reviews is None:
            return
        sure = {o.id for o in removed if is_correction(o)}
        marked = [o for o in kept if o.id in sure]
        if not marked:
            return
        pending = [(o.id, {"deleted_at": None}, True) for o in marked]
        states = {o.id: WAITING for o in marked}
        try:
            self._set_states(states)
        except Exception as error:  # noqa: BLE001
            if self._keep_review_work(error, self.observer(), states, pending, {o.id: (o.image_id, o.image_name) for o in marked}):
                with self.lock:
                    self.records = [replace(o, review_state=WAITING) if o.id in states else o for o in self.records]
                return
            self._say(f"削除した記録の確認の状態を書けない: {_error_text(error)}")
        self._queue_corrections(marked, pending)

    def _set_states(self, states: dict[str, str]) -> None:
        """Records' 確認の状態 written (that column only) and kept here; raises what the store raises."""
        if not states:
            return
        write = getattr(self.store, "set_review_states", None)
        if callable(write):
            write(states)
        with self.lock:
            self.records = [replace(o, review_state=states[o.id]) if o.id in states else o for o in self.records]

    # ---- 完了 ----------------------------------------------------------------------------------------

    def submit_work(self, image_id: str, image_name: str, mine: Callable[[str], bool], check_notes: str = "",
                    areas_for: Optional[Callable[[list], list]] = None,
                    holders: Optional[Callable[[], Iterable[str]]] = None) -> Optional[list[Review]]:
        """
        A 担当's 完了 (点検 passed): one's records on the image 作業中 (or sent
        back) 確認待ち (確認済み those left out of reviewing), then, for each
        地域 they are in, a review in the queue once nobody's records there are
        作業中 (joined to one waiting there). `areas_for(points)`: the named
        areas of `areaWhere` around them. The reviews written; None when the
        records are not reviewed. Raises when a write fails (the 担当 is then
        not 完了: done again, nothing is put twice).

        One's records are also the 作業中 ones nobody else works on any more
        (taken_over): changed last by oneself, or of a 担当 handed to one
        (「ほかの人に渡す」). `holders()`: who holds the image now (read as
        the 完了 is made); without it, only those one changed last.
        """
        store = self.reviews
        if store is None:
            return None
        config = store.config
        with self.lock:
            here = [o for o in self.records if o.image_id == image_id and o.deleted_at is None]
        held = list(holders()) if holders is not None else None
        own = [o for o in here if (o.review_state in (WORKING, RETURNED) and mine(o.recorded_by)) or taken_over(o, mine, held)]
        states = {o.id: DONE if config.skips(o) else WAITING for o in own}
        self._set_states(states)
        here = [replace(o, review_state=states.get(o.id, o.review_state)) for o in here]
        reviewed = [o for o in here if not config.skips(o) and o.review_state in (WORKING, WAITING)]
        sent = {o.id for o in own if states[o.id] == WAITING}
        if not sent:
            return []
        existing = store.of_image(image_id)
        gone = superseded(existing)
        # Records some other open review is about (a 訂正, a 地域 being looked at) are left to it.
        taken = {i for r in existing if r.state in OPEN_STATES and (r.kind == CORRECTION or (r.kind == ASSIGNMENT and r.state == REVIEWING))
                 for i in r.record_ids}
        reviewed = [o for o in reviewed if o.id not in taken]
        named = areas_for([(o.lon, o.lat) for o in reviewed]) if areas_for is not None and reviewed else []
        where = unit_areas(reviewed, named, virtual_areas(existing), config.cluster_m, config.buffer_m)
        now = now_ms()
        out: list[Review] = []
        for area_id in dict.fromkeys(where[i].id for i in sent if i in where):
            inside = [o for o in reviewed if where[o.id].id == area_id]
            if any(o.review_state == WORKING for o in inside):
                # Someone still works there: the 地域 waits for them.
                continue
            area = where[inside[0].id]
            waiting = next((r for r in existing if r.kind == ASSIGNMENT and r.area_id == area_id and r.state == WAITING), None)
            ids = [o.id for o in inside]
            # Sent back before (this 地域's, or a 訂正 of the same records): this one follows it.
            before = [r.id for r in existing if r.state == RETURNED and r.id not in gone and r.kind != IDENTIFY
                      and (r.area_id == area_id or set(r.record_ids) & set(ids))]
            subjects = tuple(dict.fromkeys(o.recorded_by or "" for o in inside if o.recorded_by))
            if waiting is not None:
                r = replace(waiting, record_ids=tuple(dict.fromkeys([*waiting.record_ids, *ids])),
                            subjects=tuple(dict.fromkeys([*waiting.subjects, *subjects])),
                            check_notes=joined_note(waiting.check_notes, check_notes),
                            previous=",".join(dict.fromkeys([*(x for x in waiting.previous.split(",") if x), *before])))
            else:
                r = new_review(ASSIGNMENT, image_id=image_id, image_name=image_name, area_id=area.id, area_name=area.name,
                               area_ring=[list(p) for p in area.ring] if area.ring else None, subjects=subjects, submitted_at=now,
                               record_ids=tuple(ids), check_notes=check_notes.strip(), previous=",".join(before))
            out.append(r)
        if out:
            store.save(out)
        return out

    # ---- 同定 -----------------------------------------------------------------------------------------

    def _queue_identify(self, object_id: str, records: Sequence[Observation], before: str, kind: str, basis: str,
                        confidence: str, name_before: Optional[str] = None) -> None:
        """
        A thing's 同定 put in the queue (one review; one sent back before is
        followed): its kind before, and its name before when that changed too
        (「変更前に戻す」 puts both back).
        """
        store = self.reviews
        if store is None:
            return
        try:
            rows = store.find(f"{store.config.fields['objectId']} = '{object_id.replace(chr(39), chr(39) * 2)}'")
            gone = superseded(rows)
            back = [r.id for r in rows if r.kind == IDENTIFY and r.state == RETURNED and r.id not in gone]
            latest = max(records, key=lambda o: (o.image_time or o.created_at or 0), default=None)
            store.save([new_review(IDENTIFY, object_id=object_id, image_id=latest.image_id if latest else "",
                                   image_name=latest.image_name if latest else "", subjects=(self.observer(),),
                                   submitted_at=now_ms(), record_ids=tuple(o.id for o in records),
                                   before={object_id: {"kind": before, **({"name": name_before} if name_before is not None else {})}},
                                   basis=basis, confidence=confidence, previous=",".join(back))])
        except Exception as error:  # noqa: BLE001 (said: the records are saved)
            self._say(f"同定を確認の記録に入れられない（記録は保存）: {_error_text(error)}")

    # ---- the reviewer ---------------------------------------------------------------------------------

    def take_review(self, review: Review, self_review: bool = False) -> Review:
        """A review taken (確認中); raises ReviewTaken when someone else has it."""
        return self.reviews.take(review.id, self.observer(), now_ms(), self_review)

    def _still_waiting(self, ids: Sequence[str]) -> list[str]:
        """
        Of a review's records, those still 確認待ち as the store has them now
        (read again): one changed meanwhile (作業中 again) is left to its next
        完了, not made sure (or sent back) unseen. One not found: as before.
        """
        ids = list(ids)
        if ids and getattr(self, "scoped", False):
            from .scope import RecordQuery

            self.fetch(RecordQuery(ids=tuple(ids)))
        now = {i: self.record(i) for i in ids}
        return [i for i in ids if now[i] is None or now[i].review_state == WAITING]

    def finish_review(self, review: Review, findings: Optional[dict] = None, note: str = "") -> Review:
        """確認済み: the review and its records (a 担当's, a 訂正's) sure (those still 確認待ち)."""
        if review.kind != IDENTIFY:
            self._set_states({i: DONE for i in self._still_waiting(review.record_ids)})
        r = replace(review, state=DONE, reviewer=review.reviewer or self.observer(), done_at=now_ms(), findings=dict(findings or {}),
                    note=joined_note(review.note, note))
        self.reviews.save([r])
        return r

    def return_review(self, review: Review, note: str, findings: Optional[dict] = None) -> Review:
        """差し戻し (why: `note`, required): the review and its records back to those reviewed."""
        if not note.strip():
            raise ValueError("差し戻しの理由を入力")
        if review.kind != IDENTIFY:
            self._set_states({i: RETURNED for i in self._still_waiting(review.record_ids)})
        r = replace(review, state=RETURNED, reviewer=review.reviewer or self.observer(), done_at=now_ms(), findings=dict(findings or {}),
                    note=joined_note(review.note, note))
        self.reviews.save([r])
        return r

    def release_review(self, review: Review) -> Review:
        """確認をやめる: back in the queue (確認待ち, nobody's)."""
        r = replace(review, state=WAITING, reviewer="", taken_at=None, self_review=False)
        self.reviews.save([r])
        return r

    def undo_review(self, review: Review) -> bool:
        """
        変更前に戻す (one sent back): a 訂正's records back to their values
        before (確認済み again), a 同定's thing back to its kind before. A new
        review, 確認済み, follows the one sent back.
        """
        if review.kind == IDENTIFY:
            was = review.before.get(review.object_id) or {}
            kind = was.get("kind")
            flow = self.flow(review.object_id) if hasattr(self, "flow") else None
            if kind is None or flow is None or not self.rename(review.object_id, was.get("name") or flow.name, kind, queue=False):
                return False
        else:
            self.read_ids([i for i in review.before])
            rows = [restored(o, review.before[o.id]) for o in (self.record(i) for i in review.before) if o is not None]
            if rows and self._save_records(rows, f"{len(rows)} 件の記録を変更前に戻した") is None:
                return False
            self._set_states({o.id: DONE for o in rows})
        self.reviews.save([new_review(review.kind, state=DONE, image_id=review.image_id, image_name=review.image_name,
                                      area_id=review.area_id, area_name=review.area_name, object_id=review.object_id,
                                      subjects=(self.observer(),), submitted_at=now_ms(), done_at=now_ms(),
                                      record_ids=review.record_ids, note="変更前に戻した", previous=review.id)])
        return True

    def read_ids(self, ids: Sequence[str]) -> list[Observation]:
        """Records by their ids (read from a shared store when not here); those found."""
        missing = [i for i in ids if self.record(i) is None]
        if missing and getattr(self, "scoped", False):
            from .scope import RecordQuery

            self.fetch(RecordQuery(ids=tuple(missing)))
        return [o for o in (self.record(i) for i in ids) if o is not None]

    def returned_to(self, reviews: Iterable[Review], me: Iterable[str]) -> list[Review]:
        """Reviews sent back to oneself and not followed yet."""
        rows = list(reviews)
        gone = superseded(rows)
        names = list(me)
        return [r for r in rows if r.state == RETURNED and r.id not in gone and r.reviewed_by_self(names)]


__all__ = ["ReviewFlowPart", "put_corrections", "superseded", "taken_over"]
