"""
Records made on an image that is not open in QGIS nor in its list: 観測記録の作成 on a dashboard of the 統合データ分析 page
(tsudo 2026-12-25 「Webダッシュボード側から、観測記録作れるといいな」, card 「画像で新規＋継続の一覧」; core/dash_inputs/obs_new.py).

* The image is told to the book as the image catalog has it (`visit`) and is known to it as an open one is: the records
  around it are read, what may still be there is carried into it, its 衛星名 and 機密区分 go to its records. QGIS's own
  images, the one recorded on and the last values of the form stay as they are.
* A record not saved is not kept as a draft (送信待ち): the page keeps its form and says why. It is saved under the id
  MIKAGE gave the form when it was opened (`new_record_id`): pressed again after a break, it is the same record, not two.

A part of ObservationBook (its records, images, store and messages).
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from .ai_origin import found_by, looked_at
from .flows import CarryOver, absent_word_of, carried_into, now_ms
from .model import Observation, new_observation_id, unseen_label
from .same_thing import WHOLE
from .scope import RecordQuery

#: How many images are remembered (the one visited longest ago goes), and how many ids given to forms not saved yet.
MOST_VISITED = 50
MOST_GIVEN = 500
#: A place in an image's file as its record keeps it: (file, pixel x, pixel y).
Pixel = tuple


@dataclass(frozen=True)
class Asked:
    """What is asked before a record is made (same_thing.py): `what` "across" or "twice", the words, the record there is."""
    what: str
    text: str
    record: Optional[Observation] = None


class ElsewherePart:
    """ObservationBook's: records on images looked at somewhere else than in QGIS."""

    # ---- the images ----------------------------------------------------------------------------

    def _known_image(self, image_id: str) -> Any:
        """An image by its id: open or listed, else visited; None."""
        return next((e for e in self.images if e.id == image_id), None) or self.visitors.get(image_id)

    def visit(self, image: Any) -> Any:
        """An image (ObservedImage) made known without opening it; the one open or listed in QGIS of that id when there is one."""
        with self.lock:
            here = next((e for e in self.images if e.id == image.id), None)
            if here is not None:
                return here
            self.visitors.pop(image.id, None)
            self.visitors[image.id] = known = self._with_manual(image)
            while len(self.visitors) > MOST_VISITED:
                self.visitors.pop(next(iter(self.visitors)))
            return known

    def read_elsewhere(self, image: Any, again: bool = True) -> Any:
        """
        An image visited, with the records around it and its 不可範囲 as the store has them now (`again` False: those read
        before are enough); the image as the book knows it. Raises what the store raises.
        """
        known = self.visit(image)
        if not self.scoped:
            if not self.loaded:
                self.reload()
        elif again or self._around.get(known.id) != self._around_key(known):
            self.know_classes()
            self._load_around(known)
        return known

    # ---- a new record --------------------------------------------------------------------------

    def new_record_id(self) -> str:
        """The id of a record about to be made (given to a form as it opens)."""
        with self.lock:
            given = new_observation_id()
            self._given[given] = None
            while len(self._given) > MOST_GIVEN:
                self._given.pop(next(iter(self._given)))
            return given

    def _sent_before(self, record_id: str) -> Optional[Observation]:
        """The record of an id given to a form, when it was saved already, deleted since too (the store is asked unless the id was never used)."""
        with self.lock:
            fresh = record_id in self._given
            self._given.pop(record_id, None)
        if fresh:
            return None
        return next((o for o in self.fetch(RecordQuery(ids=(record_id,))) if o.id == record_id), None)

    def asks_elsewhere(self, image: Any, values: Any, source: Optional[Observation] = None, record_id: str = "",
                       editing: Optional[Observation] = None) -> Optional[Asked]:
        """What has to be answered before `record_elsewhere`, `revise_elsewhere` (`editing`) (values.across, values.twice); None: nothing."""
        if not values.across:
            across = self.form_across(values, editing, source)
            if across is not None:
                return Asked("across", self.across_text([across], self.said_kind(values, editing)))
        if not values.twice:
            twin = self.form_twice(image.id, values, editing, source)
            if twin is not None and twin.id != record_id:
                return Asked("twice", f"「{twin.object_name}」はこの画像に記録済み", twin)
        return None

    def record_elsewhere(self, image: Any, lon: float, lat: float, values: Any, record_id: str = "", source: Optional[Observation] = None,
                         present: bool = True, unseen: str = "", pixel: Optional[Pixel] = None, found: Optional[Any] = None) -> Optional[Observation]:
        """
        A new record on `image` (visited: `visit`) as the form says, saved under `record_id`; `source`: the thing of
        another image it is (継続・同一候補). `pixel`: where it was put in the image's file. `found`: the AI result the form was
        opened with (core/ai_results.ImportEntry), its columns kept. None: not saved, `status` says why.
        """
        image = self.visit(image)
        problem = self.kind_problem(self.said_kind(values)) or (self._ai_refused() if found is not None else "")
        asked = None if problem else self.asks_elsewhere(image, values, source, record_id)
        if problem or asked is not None:
            self._say(problem or asked.text)
            return None
        before = self._sent_before(record_id) if record_id else None
        touches = self.touches_rest(values, None, source)
        record = self.record_from(image, lon, lat, None, source, values, present, unseen)
        if pixel is not None:
            record = replace(record, image_file=pixel[0], pixel_x=pixel[1], pixel_y=pixel[2])
        record = found_by(record, found)
        if record_id:
            record = self._as_given(record, record_id, before)
        what = f"（{record.activity}）" if record.present and record.activity else "" if record.present else f"（{self._said_absent(record)}）"
        saved = self._save_records([record], f"{record.object_name}{what}を記録", by_hand=before is not None)
        if not saved:
            return None
        said = self._change_rest(saved[0], source, values.across == WHOLE) if touches and source is not None else ""
        if said:
            self._say(f"{self.status}。{said}")
        return saved[0]

    def _ai_refused(self) -> str:
        """Why no AI result is recorded in the store ('' when it is)."""
        missing = self.ai_missing(ask=True)
        return f"{self.store.label} には AI の結果は記録不可（管理者に連絡: 列 {'・'.join(missing)} を追加）［E704］" if missing else ""

    def _as_given(self, record: Observation, record_id: str, before: Optional[Observation]) -> Observation:
        """A record just made, under the id its form was given; `before`: as it was saved already (the answer did not come)."""
        with self.lock:
            self._made.discard(record.id)
            if before is None:
                self._made.add(record_id)
        if before is None:
            return replace(record, id=record_id)
        same_thing = {} if self.flow(record.object_id) is not None else {"object_id": before.object_id}
        return replace(record, id=record_id, created_at=before.created_at, recorded_by=before.recorded_by, review_state=before.review_state,
                       **same_thing)

    def change_elsewhere(self, twin: Observation, values: Any, present: bool = True, unseen: str = "") -> Optional[Observation]:
        """「既存の記録を更新」: the form saved on the record its thing has on the image already (typed_over); None: not saved."""
        now = self.record(twin.id)
        if now is None or now.deleted_at is not None:
            self._say("記録済みの記録が見つからない（最新を取得）")
            return None
        return self.revise_elsewhere(now, self.typed_over(now, values), present, unseen)

    def revise_elsewhere(self, now: Observation, values: Any, present: bool = True, unseen: str = "",
                         place: Optional[tuple] = None) -> Optional[Observation]:
        """
        A record of an image as its form says now. `place`: moved to (longitude, latitude, its Pixel or None), as measured
        again. None: not saved, `status` says why.
        """
        image = self._known_image(now.image_id)
        problem = self.kind_problem(self.said_kind(values, now)) if image is not None else "画像が不明（最新を取得）"
        if problem:
            self._say(problem)
            return None
        touches = self.touches_rest(values, now, None)
        lon, lat, pixel = place or (now.lon, now.lat, None)
        record = self.record_from(image, lon, lat, now, None, values, present, unseen)
        if pixel is not None:
            record = replace(record, image_file=pixel[0], pixel_x=pixel[1], pixel_y=pixel[2])
        saved = self._save_records([record], f"{record.object_name} の記録を更新", by_hand=True)
        if not saved:
            return None
        said = self._change_rest(saved[0], now, values.across == WHOLE) if touches else ""
        if said:
            self._say(f"{self.status}。{said}")
        return saved[0]

    # ---- the outline of a record -------------------------------------------------------------------

    def outline_elsewhere(self, was: Observation, shape: Mapping[str, Any], done: str) -> Optional[Observation]:
        """
        A record measured again (「外形の入力」: core/dash_inputs/outline.py): `shape` its length, width and heading, its place (lon,
        lat) and its pixel (image_file, pixel_x, pixel_y), those that change. What was seen is not read again, so its 確認の状態
        stays, and the 担当 of the image is not asked for. None: not saved, `status` says why.
        """
        bad = set(shape) - {"lon", "lat", "length", "width", "heading", "image_file", "pixel_x", "pixel_y"}
        if bad:
            raise ValueError(f"変更不可の項目: {', '.join(sorted(bad))}")
        saved = self._save_records([replace(was, **shape, updated_at=now_ms(), ai=looked_at(was.ai))], done)
        return saved[0] if saved else None

    # ---- the things of the images before and after ------------------------------------------------

    def carry_elsewhere(self, image: Any, object_ids: Iterable[str], present: bool = True, unseen: str = "",
                        pixel: Callable[[Observation], Optional[Pixel]] = lambda _o: None,
                        found: Optional[Mapping[str, Any]] = None) -> tuple[list[Observation], int]:
        """
        Things of the images before and after recorded on `image`, saved at once: still there, gone (消失・不在) or 不可
        (`unseen`: why). Several at once leave out those in a 不可範囲 (as 「すべて継続」), one alone does not. `pixel`:
        where a thing's place is in the image's file. `found`: the AI results that are some of them (add_many's entries, by
        object id), those still there recorded where and as large as those say, with their AI columns. (The records saved, how many of the things asked for were not among
        those that may be there: recorded meanwhile, or in the image's gap.)
        """
        image = self.visit(image)
        wanted = list(dict.fromkeys(object_ids))
        by_thing = {c.source.object_id: c for c in self.carried_for(image.id)}
        asked = [by_thing[i] for i in wanted if i in by_thing]
        gone = len(wanted) - len(asked)
        unseen = unseen.strip()
        hidden = self.unseen_carried(asked, image.id) if len(asked) > 1 and not unseen else []
        still = present and not unseen
        by_ai = dict(found or {}) if still else {}
        refused = self._ai_refused() if by_ai else ""
        if refused:
            self._say(refused)
            return [], gone
        rows, without = self._carried_apart([c for c in asked if c not in hidden], by_ai)
        if not rows:
            self._say(f"継続・消失は分類なしの {without} 件のみ。「観測記録の直し」か QGIS で分類を選択" if without
                      else f"不可範囲内の {len(hidden)} 件のみ。1 件ずつ記録するか、不可に変更" if hidden else "この画像に記録済み（最新を取得）")
            return [], gone
        changes: dict[str, Any] = {} if still else {"present": False, "activity": "", "unseen": unseen}
        now = now_ms()

        def carried(source: Observation) -> Observation:
            e = by_ai.get(source.object_id)
            if e is not None:
                return found_by(self._continued_as(image, source, e), e)
            return self._pixeled(carried_into(source, image.ref, now, **changes), pixel)

        made = self._made_now(carried(c.source) for c in rows)
        count = sum(1 for c in rows if c.source.object_id in by_ai)
        said = "（AI の位置で）" if count == len(rows) == 1 else f"（うち AI の一致 {count} 件）" if count else ""
        saved = self._save_records(made, f"{self._carried_words(made, rows, unseen, present)}{said}{self._left_out(len(hidden), without)}")
        return saved or [], gone

    @staticmethod
    def _pixeled(record: Observation, pixel: Callable[[Observation], Optional[Pixel]]) -> Observation:
        found = pixel(record)
        return record if found is None else replace(record, image_file=found[0], pixel_x=found[1], pixel_y=found[2])

    @staticmethod
    def _carried_words(made: Sequence[Observation], rows: Sequence[CarryOver], unseen: str, present: bool) -> str:
        """「DDH-183 を継続として記録」, 「3 の対象物を消失として記録」."""
        what = unseen_label(unseen) if unseen else "継続" if present else absent_word_of(rows)
        return f"{made[0].object_name} を{what}として記録" if len(made) == 1 else f"{len(made)} の対象物を{what}として記録"


__all__ = ["Asked", "ElsewherePart", "MOST_VISITED", "Pixel"]
