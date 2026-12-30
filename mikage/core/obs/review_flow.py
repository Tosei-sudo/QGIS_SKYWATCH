"""
確認の流れ in the book (core/obs/reviews.py; tsudo 2026-12-05, 観測記録の
品質保証): the records' states as they are saved, a 担当's 完了 put in the
queue by 地域, and the reviewer's 確認済み・差し戻し. Only the image at hand
is reviewed (tsudo 2026-12-05 「外因…は確認に回す必要ない」, then 「担当中の
画像の分は回す」): a sure record put right on an image one holds the 担当 of
is 作業中 again (reviewed at its 完了); one changed from elsewhere or later
(統合, 同定, put right without the image's 担当, deleted) stays sure.
A part of ObservationBook (its store, records, lock and messages).

Nothing here runs without the store's `reviews` (TBL_OBS_REVIEW): records
are then saved as before, without a state.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Callable, Iterable, Optional, Sequence

from .assignments import same_person
from .flows import now_ms
from .model import Observation
from .reviews import (
    DONE, RETURNED, REVIEWING, WAITING, WORKING, Review, ReviewConfig, Reviewing, joined_note, new_review, read_changed, unit_areas, virtual_areas,
)


class Submitted(list):
    """The reviews a 完了 put in the queue, and how many of the records it made sure at once (`sure`: 二重確認なし)."""

    def __init__(self, reviews: Iterable[Review] = (), sure: int = 0):
        super().__init__(reviews)
        self.sure = sure


def taken_over(o: Observation, mine: Callable[[str], bool], held: Optional[Sequence[str]]) -> bool:
    """
    Whether a record 作業中 not made by oneself is one's to finish at one's
    完了: its maker and its last changer are oneself or no longer hold the
    image (`held`: who does now; None, not known: only one changed last by
    oneself). A 担当 handed over (「ほかの人に渡す」), a record sent back and
    put right by someone else, one changed by someone else while it waited
    (tsudo 2026-12-05: none is left 作業中 with nobody to finish it).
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


def _review_area(image_id: str, image_name: str, check_notes: str, reviewed: list, existing: Sequence[Review], gone: set,
                 where: dict, now: int, out: list[Review], area_id: str) -> None:
    """
    The review of one 地域 into `out`: a new one, or joined to the one waiting there; none while someone still works there.
    """
    inside = [o for o in reviewed if where[o.id].id == area_id]
    if any(o.review_state == WORKING for o in inside):
        # Someone still works there: the 地域 waits for them.
        return
    area = where[inside[0].id]
    waiting = next((r for r in existing if r.area_id == area_id and r.state == WAITING), None)
    ids = [o.id for o in inside]
    # Sent back before (this 地域's, or one of the same records): this one follows it.
    before = [r.id for r in existing if r.state == RETURNED and r.id not in gone
              and (r.area_id == area_id or set(r.record_ids) & set(ids))]
    subjects = tuple(dict.fromkeys(o.recorded_by or "" for o in inside if o.recorded_by))
    if waiting is not None:
        r = replace(waiting, record_ids=tuple(dict.fromkeys([*waiting.record_ids, *ids])),
                    subjects=tuple(dict.fromkeys([*waiting.subjects, *subjects])),
                    check_notes=joined_note(waiting.check_notes, check_notes),
                    previous=",".join(dict.fromkeys([*(x for x in waiting.previous.split(",") if x), *before])))
    else:
        r = new_review(image_id=image_id, image_name=image_name, area_id=area.id, area_name=area.name,
                       area_ring=[list(p) for p in area.ring] if area.ring else None, subjects=subjects, submitted_at=now,
                       record_ids=tuple(ids), check_notes=check_notes.strip(), previous=",".join(before))
    out.append(r)


class ReviewFlowPart:
    """ObservationBook's 確認の流れ."""

    @property
    def reviews(self):
        """The store's 確認の記録 (EsriReviewStore), None when its records are not reviewed."""
        return getattr(self.store, "reviews", None)

    # ---- states as records are saved ----------------------------------------------------------

    #: Whether one holds an image's 担当 now (作業中・保留, as last read; the dock's 分担): a sure record put right
    #: there is reviewed again. Without 分担: never.
    holds_image: Callable[[str], bool] = staticmethod(lambda _image_id: False)

    def _reviewed(self, rows: list[Observation], by_hand: bool,
                  holds: Optional[Callable[[str], bool]] = None) -> list[Observation]:
        """Records about to be saved, with their 確認の状態 (_review_states, against the records listed now)."""
        if self.reviews is None:
            return rows
        with self.lock:
            before = {o.id: o for o in self.records}
        return self._review_states(rows, by_hand, before, holds)

    def _review_states(self, rows: list[Observation], by_hand: bool, before: dict[str, Observation],
                       holds: Optional[Callable[[str], bool]] = None) -> list[Observation]:
        """
        Records with their 確認の状態 against `before` (each one's record as it
        was, by id; missing: a new one): a new one 作業中; one whose 判読 a
        person changed (`by_hand`: the form, 一括編集, moved, restored) 作業中
        again when it waited (確認待ち) or was sure on an image one holds the
        担当 of (`holds`, else holds_image: tsudo 2026-12-05 「担当中の画像の分
        は回す」), and one sent back a person touched; 確認待ち again at the
        next 完了 (taken_over). Otherwise a sure one stays sure: what is
        changed from elsewhere or after (統合, 同定, put right without the
        image's 担当) is not reviewed; nor is what a program changes on any
        record (撮像日時, 分類 kept in step). Also for records sent behind the
        screen (送信中, book._hold), whose record before is the one listed
        before they were held.
        """
        held = holds or self.holds_image
        out: list[Observation] = []
        for o in rows:
            was = before.get(o.id)
            if was is None:
                out.append(o if o.review_state else replace(o, review_state=WORKING))
                continue
            state = was.review_state
            if by_hand and (state == RETURNED or (state in (WAITING, DONE, "") and read_changed(was, o)
                                                  and (state == WAITING or held(o.image_id)))):
                state = WORKING
            out.append(replace(o, review_state=state) if state != o.review_state else o)
        return out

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

    def _review_config(self, config: ReviewConfig) -> ReviewConfig:
        """二重確認's settings, their `skipKinds` as the classes are called now (a 大分類 renamed or merged since is still left out)."""
        return replace(config, skip_kinds=tuple(self.kind_now(k) for k in config.skip_kinds))

    def submit_work(self, image_id: str, image_name: str, mine: Callable[[str], bool], check_notes: str = "",
                    areas_for: Optional[Callable[[list], list]] = None,
                    holders: Optional[Callable[[], Iterable[str]]] = None,
                    double_check: Optional[Reviewing] = None) -> Optional[Submitted]:
        """
        A 担当's 完了 (点検 passed): one's records on the image 作業中 (or sent
        back) 確認待ち (確認済み those left out of reviewing: `skipKinds`, and
        those whose recorder no team double-checks, `double_check`; None:
        everyone is), then, for each 地域 they are in, a review in the queue
        once nobody's records there wait to be reviewed while 作業中 (joined to
        one waiting there). `areas_for(points)`: the named areas of
        `areaWhere` around them. The reviews written, with how many records
        were made sure at once (Submitted.sure); None when the records are not
        reviewed. Raises when a write fails (the 担当 is then not 完了: done
        again, nothing is put twice).

        Records 確認待ち that no review waiting or being looked at holds (their
        地域 waited for someone, whose own records then were not reviewed) go
        in the queue too.

        One's records are also the 作業中 ones nobody else works on any more
        (taken_over): changed last by oneself, or of a 担当 handed to one
        (「ほかの人に渡す」). `holders()`: who holds the image now (read as
        the 完了 is made); without it, only those one changed last.
        """
        store = self.reviews
        if store is None:
            return None
        config = self._review_config(store.config)
        with self.lock:
            here = [o for o in self.records if o.image_id == image_id and o.deleted_at is None]
        held = list(holders()) if holders is not None else None
        own = [o for o in here if (o.review_state in (WORKING, RETURNED) and mine(o.recorded_by)) or taken_over(o, mine, held)]
        people: dict[str, bool] = {}

        def double_checked(o: Observation) -> bool:
            """Whether the recorder's records are reviewed (asked once a name)."""
            name = (o.recorded_by or "").strip()
            if double_check is None:
                return True
            if name not in people:
                people[name] = double_check.reviews(name)
            return people[name]

        states = {o.id: DONE if config.skips(o) or not double_checked(o) else WAITING for o in own}
        self._set_states(states)
        here = [replace(o, review_state=states.get(o.id, o.review_state)) for o in here]
        # The records to be reviewed: waiting, or 作業中 and to wait at their 完了 (a 地域 waits for them).
        reviewed = [o for o in here if not config.skips(o) and (o.review_state == WAITING or
                                                                 (o.review_state == WORKING and double_checked(o)))]
        sent = {o.id for o in own if states[o.id] == WAITING}
        sure = sum(1 for o in own if states[o.id] == DONE)
        if not sent and not any(o.review_state == WAITING for o in reviewed):
            return Submitted(sure=sure)
        existing = store.of_image(image_id)
        gone = superseded(existing)
        held_by_reviews = {i for r in existing if r.state in (WAITING, REVIEWING) for i in r.record_ids}
        sent |= {o.id for o in reviewed if o.review_state == WAITING and o.id not in held_by_reviews}
        if not sent:
            return Submitted(sure=sure)
        # Records of a 地域 being looked at are left to its review.
        taken = {i for r in existing if r.state == REVIEWING for i in r.record_ids}
        reviewed = [o for o in reviewed if o.id not in taken]
        named = areas_for([(o.lon, o.lat) for o in reviewed]) if areas_for is not None and reviewed else []
        where = unit_areas(reviewed, named, virtual_areas(existing), config.cluster_m, config.buffer_m)
        now = now_ms()
        out: list[Review] = []
        for area_id in dict.fromkeys(where[i].id for i in sent if i in where):
            _review_area(image_id, image_name, check_notes, reviewed, existing, gone, where, now, out, area_id)
        if out:
            store.save(out)
        return Submitted(out, sure=sure)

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
        """確認済み: the review and its records sure (those still 確認待ち)."""
        self._set_states({i: DONE for i in self._still_waiting(review.record_ids)})
        r = replace(review, state=DONE, reviewer=review.reviewer or self.observer(), done_at=now_ms(), findings=dict(findings or {}),
                    note=joined_note(review.note, note))
        self.reviews.save([r])
        return r

    def return_review(self, review: Review, note: str, findings: Optional[dict] = None) -> Review:
        """差し戻し (why: `note`, required): the review and its records back to those reviewed."""
        if not note.strip():
            raise ValueError("差し戻しの理由を入力")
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


__all__ = ["ReviewFlowPart", "superseded", "taken_over"]
