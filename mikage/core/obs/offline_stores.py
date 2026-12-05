"""
The Esri stores of records and checked areas while their server cannot be
reached (core/offline.py): reads come from the cache of the last ones (the
transport answers them), changes are kept as 送信待ち (waiting to be sent) and
read back over what the server held, so work goes on; `upload` sends them
once the server answers again.

Not the local store 「ローカル」: what waits here belongs to its server's
store (its label) and is only on its way there — allowed even when
`localObservations` is false.
"""
from __future__ import annotations

from dataclasses import asdict, fields, replace
from typing import Any, Callable, Iterable, Optional

from ..esri import ConflictError, EsriError, UnreachableError
from ..offline import OfflineWork, Pending, UploadReport, now_ms, tried_of
from .areas import ObsArea
from .drafts import KIND as DRAFT, Draft, OutboxDrafts
from .model import NO_BUILDING, Observation
from .parts import values_json
from .scope import RecordQuery
from .stores import EsriAreaStore, EsriObservationStore, PartsError, _marked, area_in

_RECORD_FIELDS = {f.name for f in fields(Observation)}
_AREA_FIELDS = {f.name for f in fields(ObsArea)}
#: Items chosen to send ((kind, store, item id)); None: everything that is sent without being chosen.
Only = Optional[set]


def chosen(items: Iterable[Pending], only: Only) -> list[Pending]:
    """The waiting items to send now: all of them, or those chosen in the list (ui/outbox_dialog.py)."""
    return [p for p in items if only is None or (p.kind, p.store, p.item_id) in only]


def record_of(p: Pending) -> Optional[Observation]:
    try:
        return Observation(**{k: v for k, v in (p.data.get("record") or {}).items() if k in _RECORD_FIELDS})
    except TypeError:
        return None


def area_of(p: Pending) -> Optional[ObsArea]:
    try:
        return ObsArea(**{k: v for k, v in (p.data.get("area") or {}).items() if k in _AREA_FIELDS})
    except TypeError:
        return None


class _Waiting:
    """What the two stores share: what waits for this store, read over the server's."""
    kind = ""
    key = ""

    def __init__(self, inner, work: OfflineWork):
        self.inner = inner
        self.work = work
        self.label = inner.label

    def __getattr__(self, name: str) -> Any:
        if name in ("inner", "clear"):
            raise AttributeError(name)
        return getattr(self.inner, name)

    @property
    def url(self) -> str:
        return self.inner.config.url

    @property
    def offline(self) -> bool:
        return self.work.down(self.url)

    def pending_ids(self) -> set[str]:
        """The ids of what waits to be sent (to mark them on screen)."""
        return self.work.ids(self.kind, self.label)

    def _item_of(self, p: Pending):
        raise NotImplementedError

    def _overlay(self, items: list, only: Optional[set] = None, test: Optional[Callable[[Any], bool]] = None) -> list:
        """
        `items` with what waits put over them (changed ones replaced, new ones
        added, those deleted for good left out); with `only` (ids) or `test`
        (what was asked for: scope.RecordQuery.matches), a waiting item not
        among `items` is added only when it is asked for.
        """
        waiting = self.work.pending(self.kind, self.label)
        if not waiting:
            return items
        out = {x.id: x for x in items}
        for p in waiting:
            if p.op == "remove" and p.data.get("forGood"):
                out.pop(p.item_id, None)
                continue
            item = self._item_of(p)
            if item is None:
                continue
            if p.item_id not in out:
                if only is not None and p.item_id not in only:
                    continue
                if test is not None and not test(item):
                    continue
            out[item.id] = item
        return list(out.values())

    def _keep(self, items: list, op: str, for_good: bool = False) -> None:
        for x in items:
            before = self.work.item(self.kind, self.label, x.id)
            known = before.known if before is not None else x.id in self.inner.oids
            if op == "remove" and not known:
                # Made while offline and deleted again: nothing to send.
                self.work.drop(self.kind, self.label, [x.id])
                continue
            seen = getattr(self.inner, "stamps", {}).get(x.id) if known else None
            data = {self.key: asdict(x), "forGood": for_good}
            lost = getattr(self.inner, "pending", {}).get(x.id)
            if lost is not None:
                # The save that found the server down timed out: it may be there (not someone else's change when sent).
                data["tried"] = [lost]
            self.work.keep(self.kind, self.label, x.id, op, data, seen, known, self._title(x))

    def _sent(self, ids) -> None:
        """Items saved (or removed) on the server directly: what waited for them is superseded, not sent later over them."""
        ids = [i for i in ids if i]
        if ids and self.work.ids(self.kind, self.label) & set(ids):
            self.work.drop(self.kind, self.label, ids)

    def _title(self, x) -> str:
        return ""

    def load(self) -> list:
        """What the server holds (or the cache, while it cannot be reached), with what waits over it."""
        return self._overlay(self.inner.load())


class OfflineObservationStore(_Waiting):
    """An EsriObservationStore that keeps on working while its server cannot be reached."""
    kind = "observation"
    key = "record"

    def __init__(self, inner: EsriObservationStore, work: OfflineWork):
        super().__init__(inner, work)
        self.last_saved: set[str] = set()
        self.last_conflicts: set[str] = set()
        self.last_removed: set[str] = set()
        self.last_marked: list[Observation] = []

    def _item_of(self, p: Pending):
        return record_of(p)

    def _title(self, o: Observation) -> str:
        return " ".join(t for t in (o.object_name, o.image_name) if t)

    def load_changed(self, since: float) -> Optional[list[Observation]]:
        if self.offline:
            return None  # read whole (from the cache), with what waits over it
        changed = self.inner.load_changed(since)
        return None if changed is None else self._overlay(changed, only={o.id for o in changed})

    def find(self, query: RecordQuery) -> list[Observation]:
        """The records of a query (the cache's answer while offline), with what waits that it asks for."""
        return self._overlay(self.inner.find(query), test=query.matches)

    def load_around(self, images, *args, **kwargs) -> list[Observation]:
        """What recording on some images needs (EsriObservationStore.load_around), with what waits for them."""
        found = self.inner.load_around(images, *args, **kwargs)
        ids = {i for i, _, _ in images}
        things = {o.object_id for o in found}
        boxes = [b for _, b, _ in images if b]

        def asked(o: Observation) -> bool:
            return o.image_id in ids or o.object_id in things or any(b[0] <= o.lon <= b[2] and b[1] <= o.lat <= b[3] for b in boxes)

        return self._overlay(found, test=asked)

    def load_made(self, names, since) -> Optional[list[Observation]]:
        """「自分の記録」 (EsriObservationStore.load_made); None while offline: then read whole (the cache, with what waits)."""
        if self.offline:
            return None
        made = self.inner.load_made(names, since)
        return self._overlay(made, only={o.id for o in made})

    def removes_for_good(self) -> bool:
        try:
            return self.inner.removes_for_good()
        except UnreachableError:
            return not self.inner.config.soft_delete

    def save(self, records: list[Observation]) -> None:
        self.last_saved, self.last_conflicts = set(), set()
        if not records:
            return
        if not self.offline:
            try:
                self.inner.save(records)
                self.last_saved, self.last_conflicts = set(self.inner.last_saved), set(self.inner.last_conflicts)
                self._sent(self.last_saved)
                return
            except PartsError:
                # The records saved, not their parts (said): nothing of them waits.
                self.last_saved, self.last_conflicts = set(self.inner.last_saved), set(self.inner.last_conflicts)
                self._sent(self.last_saved)
                raise
            except EsriError:
                # Cut off on the way (its checks may then have read the cache): what was not saved waits.
                if not self.offline:
                    self.last_saved, self.last_conflicts = set(self.inner.last_saved), set(self.inner.last_conflicts)
                    self._sent(self.last_saved)
                    raise
                done = set(self.inner.last_saved)
                self._sent(done)
                records = [o for o in records if o.id not in done]
                self.last_saved = done
        self._keep(records, "save")
        self.last_saved |= {o.id for o in records}

    def remove(self, records: list[Observation], now: Optional[int] = None) -> list[Observation]:
        self.last_removed, self.last_marked, self.last_conflicts = set(), [], set()
        done: set[str] = set()
        marked_done: list[Observation] = []
        if not self.offline:
            try:
                out = self.inner.remove(records, now)
                self.last_removed, self.last_marked = set(self.inner.last_removed), list(self.inner.last_marked)
                self.last_conflicts = set(self.inner.last_conflicts)
                self._sent(self.last_removed)
                return out
            except EsriError:
                if not self.offline:
                    self.last_removed, self.last_marked = set(self.inner.last_removed), list(self.inner.last_marked)
                    self.last_conflicts = set(self.inner.last_conflicts)
                    self._sent(self.last_removed)
                    raise
                done = set(self.inner.last_removed)
                self._sent(done)
                marked_done = list(self.inner.last_marked)
                records = [o for o in records if o.id not in done]
        for_good = self.removes_for_good()
        marked = _marked(records, now)
        self._keep(marked, "remove", for_good)
        self.last_removed = done | {o.id for o in records}
        if for_good:
            self.last_marked = marked_done
            return []
        self.last_marked = marked_done + marked
        return marked_done + marked

    def upload(self, report: UploadReport, keep_draft: Callable[[Draft], None], now: Callable[[], int] = now_ms,
               only: Only = None) -> None:
        """
        Sends what waits (all, or the items in `only`). A record someone else
        changed meanwhile is not saved over: it stays waiting as a draft to be
        looked at in the form (`keep_draft`) and sent from there. What cannot
        be sent (the server refused) stays waiting.
        """
        try:
            self._upload_records(report, keep_draft, now, only)
        finally:
            self._upload_reviews(report, only)

    def keep_review_work(self, me: str, states: dict, pending: list, images: dict) -> None:
        """
        A 訂正 made while the server cannot be reached (review_flow.py
        _keep_review_work): its records' 確認の状態 (`states`) and its review
        (`pending`: put_corrections's, by `me`; `images`: {record id: (image
        id, image name)}), kept to be sent after the records (_upload_reviews).
        """
        item = f"{me}:{now_ms()}:{len(self.work.pending(REVIEW, self.label))}"
        title = "・".join(dict.fromkeys(name or image_id for image_id, name in images.values())) or "訂正"
        self.work.keep(REVIEW, self.label, item, "save", {"me": me, "states": dict(states), "corrections": [list(p) for p in pending],
                                                         "images": {k: list(v) for k, v in images.items()}}, title=title)

    def _upload_reviews(self, report: UploadReport, only: Only) -> None:
        """The 訂正 kept offline sent, once none of their records waits any more: states first, then the review."""
        from .review_flow import put_corrections

        waiting = chosen(self.work.pending(REVIEW, self.label), only)
        if not waiting:
            return
        still = self.work.ids(self.kind, self.label)
        reviews = getattr(self.inner, "reviews", None)
        for p in waiting:
            states = {str(k): str(v) for k, v in (p.data.get("states") or {}).items()}
            pending = [tuple(x) for x in (p.data.get("corrections") or []) if isinstance(x, list) and len(x) == 3]
            images = {str(k): tuple(v) for k, v in (p.data.get("images") or {}).items() if isinstance(v, list) and len(v) == 2}
            if still & ({*states, *(x[0] for x in pending)}):
                continue
            try:
                if states:
                    self.inner.set_review_states(states)
                if pending and reviews is not None:
                    back = put_corrections(reviews, str(p.data.get("me") or ""), images, pending, now_ms())
                    if back:
                        self.inner.set_review_states(back)
            except EsriError as error:
                self.work.note(p, str(error))
                report.kept.append(f"{KINDS_TEXT}（{self.label}）: {error}")
                continue
            self.work.drop(REVIEW, self.label, [p.item_id])
            report.add(REVIEW, 1)

    def _upload_records(self, report: UploadReport, keep_draft: Callable[[Draft], None], now: Callable[[], int],
                        only: Only) -> None:
        waiting = chosen(self.work.pending(self.kind, self.label), only)
        if not waiting:
            return
        at = now()
        saves: list[Observation] = []
        gone: list[Observation] = []
        by_id: dict[str, Pending] = {}
        for p in waiting:
            o = record_of(p)
            if o is None:
                self.work.drop(self.kind, self.label, [p.item_id])
                continue
            # Sent now: others' 「最新を反映」 reads what changed since their last read.
            o = replace(o, updated_at=at, deleted_at=at if o.deleted_at is not None else None)
            by_id[o.id] = p
            if p.op == "remove" and p.data.get("forGood"):
                gone.append(o)
                continue
            if p.known:
                self.inner.expect(o.id, p.base, at, tried_of(p))
            saves.append(o)
        if saves:
            try:
                self.inner.save(saves)
            except ConflictError:
                pass
            except PartsError as error:
                # The records sent, not (all) their parts: said, nothing waits for them.
                report.notes.append(f"{KIND_NAME}（{self.label}）: {error}")
            except EsriError as error:
                for o in saves:
                    if o.id not in self.inner.last_saved:
                        self.work.note(by_id[o.id], str(error))
                        # This send's answer lost (a timeout): it may be on the server when sent again.
                        self.work.add_tried(self.kind, self.label, o.id, [self.inner.pending.get(o.id)])
                if not self.inner.last_saved:
                    report.kept.append(f"{KIND_NAME}（{self.label}）: {error}")
            sent = set(self.inner.last_saved)
            self.work.drop(self.kind, self.label, sent)
            report.add(self.kind, len(sent))
            for o in saves:
                if o.id in self.inner.last_conflicts:
                    p = by_id[o.id]
                    original = record_of(p) or o
                    keep_draft(Draft(original, _form_values(original), original.present, editing_id=o.id,
                                     base_updated=int(p.base) if p.base is not None else None, kept_at=at,
                                     reason="オフライン中の変更。ほかの人が先に更新したため送信せず。フォームで開いて修正",
                                     needs_check=True))
                    self.work.drop(self.kind, self.label, [o.id])
                    report.drafts += 1
        if gone:
            try:
                self.inner.know([o.id for o in gone])
                self.inner.remove(gone, at)
            except UnreachableError as error:
                report.kept.append(f"{KIND_NAME}の削除（{self.label}）: {error}")
                return
            except EsriError as error:
                report.kept.append(f"{KIND_NAME}の削除（{self.label}）: {error}")
            done = {o.id for o in gone} & set(self.inner.last_removed)
            self.work.drop(self.kind, self.label, done)
            report.add(self.kind, len(done))


KIND_NAME = "観測記録"
#: The outbox kind of 訂正 kept offline (core/offline.py KINDS), and what it is called.
REVIEW = "review"
KINDS_TEXT = "観測記録の訂正の確認"


def _form_values(o: Observation) -> dict[str, str]:
    def text(v) -> str:
        return "" if v is None else str(v)
    return {"object": o.object_name, "kind": o.kind, "activity": o.activity, "note": o.note, "confidence": o.confidence,
            "length": text(o.length), "heading": text(o.heading), "width": text(o.width), "quantity": text(o.quantity),
            # As changed offline: its building, or taken off (not the server's).
            "building": o.building_id or NO_BUILDING, "parts": values_json(o.parts)}


class OfflineAreaStore(_Waiting):
    """An EsriAreaStore that keeps on working while its server cannot be reached."""
    kind = "area"
    key = "area"

    def __init__(self, inner: EsriAreaStore, work: OfflineWork):
        super().__init__(inner, work)

    def _item_of(self, p: Pending):
        return area_of(p)

    def find(self, image_ids=(), start: Optional[float] = None, end: Optional[float] = None) -> list[ObsArea]:
        """The areas of some images or a period (the cache's answer while offline), with what waits for them."""
        return self._overlay(self.inner.find(image_ids, start, end), test=lambda a: area_in(a, image_ids, start, end))

    def _title(self, a: ObsArea) -> str:
        return a.image_name

    def _for_good(self) -> bool:
        try:
            return self.inner.removes_for_good()
        except UnreachableError:
            return not self.inner.config.soft_delete

    def save(self, areas: list[ObsArea]) -> None:
        if not areas:
            return
        if not self.offline:
            try:
                self.inner.save(areas)
                self._sent([a.id for a in areas])
                return
            except EsriError:
                if not self.offline:
                    raise
        self._keep(areas, "save")

    def remove(self, areas: list[ObsArea], now: Optional[int] = None) -> list[ObsArea]:
        if not self.offline:
            try:
                out = self.inner.remove(areas, now)
                self._sent([a.id for a in areas])
                return out
            except EsriError:
                if not self.offline:
                    raise
        for_good = self._for_good()
        marked = _marked(areas, now)
        self._keep(marked, "remove", for_good)
        return [] if for_good else marked

    def upload(self, report: UploadReport, now: Callable[[], int] = now_ms, only: Only = None) -> None:
        waiting = chosen(self.work.pending(self.kind, self.label), only)
        if not waiting:
            return
        at = now()
        saves, gone = [], []
        for p in waiting:
            a = area_of(p)
            if a is None:
                self.work.drop(self.kind, self.label, [p.item_id])
                continue
            a = replace(a, updated_at=at, deleted_at=at if a.deleted_at is not None else None)
            (gone if p.op == "remove" and p.data.get("forGood") else saves).append(a)
        try:
            if saves:
                self.inner.save(saves)
                self.work.drop(self.kind, self.label, [a.id for a in saves])
                report.add(self.kind, len(saves))
            if gone:
                self.inner.know([a.id for a in gone])
                self.inner.remove(gone, at)
                self.work.drop(self.kind, self.label, [a.id for a in gone])
                report.add(self.kind, len(gone))
        except EsriError as error:
            report.kept.append(f"不可範囲・誤検出（{self.label}）: {error}")


def upload_drafts(store: Any, work: OfflineWork, report: UploadReport, now: Callable[[], int] = now_ms,
                  only: Only = None) -> None:
    """
    Sends the records of a store whose save did not go through (drafts,
    core/obs/drafts.py), as they were made, the same way as the work kept
    offline: a new record with the id of its first try (one the server took
    after all is updated, not added twice, #73), a change checked against the
    更新日時 it was made from (someone else's change meanwhile is not saved
    over, #74: the draft waits for the person). Drafts that need the person
    go only when chosen (`only`). `store`: the store itself (an Esri store,
    past its offline wrapper, or the local one).
    """
    shelf = OutboxDrafts(work)
    label = store.label
    drafts = [d for d in shelf.all(label)
              if ((DRAFT, label, d.id) in only if only is not None else not d.needs_check)]
    if not drafts:
        return
    inner = getattr(store, "inner", store)
    at = now()

    def wait(d: Draft, reason: str, check: bool = False) -> None:
        shelf.keep(label, replace(d, reason=reason, needs_check=check or d.needs_check))

    gone: set[str] = set()
    editing = [d for d in drafts if d.editing]
    if editing and hasattr(inner, "know"):
        try:
            inner.know([d.editing_id for d in editing])
        except Exception as error:  # noqa: BLE001 (any store: all kept with why)
            for d in drafts:
                wait(d, str(error))
            report.kept.append(f"保存できなかった観測記録（{label}）: {error}")
            return
        gone = {d.editing_id for d in editing if d.editing_id not in inner.oids}
    saves: list[Observation] = []
    by_id: dict[str, Draft] = {}
    for d in drafts:
        if d.editing_id in gone:
            wait(d, f"{d.record.object_name}: 元の記録が見つからず（削除されたか）", check=True)
            report.drafts += 1
            continue
        if d.editing and hasattr(inner, "expect"):
            # Checked against what it was when the form opened; the first try (its answer lost) is no conflict.
            inner.expect(d.editing_id, d.base_updated, at, [d.record.updated_at])
        o = replace(d.record, updated_at=at)
        by_id[o.id] = d
        saves.append(o)
    if not saves:
        return
    error_text = ""
    try:
        inner.save(saves)
        failed = False
    except ConflictError:
        failed = False
    except Exception as error:  # noqa: BLE001 (any store: kept with why)
        failed, error_text = True, str(error)
    saved = set(inner.last_saved) if hasattr(inner, "last_saved") else (set() if failed else set(by_id))
    conflicts = set(getattr(inner, "last_conflicts", None) or ())
    shelf.drop(label, sorted(saved))
    report.add("observation", len(saved))
    for record_id, d in by_id.items():
        if record_id in saved:
            continue
        if record_id in conflicts:
            wait(d, f"{d.record.object_name}: あとでほかの人が変更したので未送信（フォームで開いて修正）", check=True)
            report.drafts += 1
        else:
            wait(d, error_text or "送信に失敗")
    if failed:
        report.kept.append(f"保存できなかった観測記録（{label}）: {error_text}")
