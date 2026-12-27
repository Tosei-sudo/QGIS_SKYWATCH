"""
What happened to MIKAGE's data that tickets are linked to (つながり 「データ」), for the 自動化 it starts (`on: "DATA"`; tsudo
2026-12-27 「様々な操作から状態を自動で遷移させられたら」): a 撮像依頼 taken, an image gone through (判読済み), records and detections
of it, a record corrected or reported (通報).

Read by the tool of the Task Scheduler (scheduled_tickets.py) for all the tickets together, never where the data are
saved: a save asks nothing of the tickets (tsudo 「定期的な確認は利用者が多いと色々問題がありそうだから、外部ツールで」). A fact has a key,
the same at every run, so that a 自動化 runs once for it (clockwork.py keeps which in the 変更の記録).
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any, Callable, Iterable, Mapping, Optional

from .. import edit_stamp
from ..dashboard_text import text_of, time_of
from ..esri import EsriError, quote
from ..request.api import day_bounds, jst_day
from .rules import DAY

if TYPE_CHECKING:
    from .service import TicketDesk

#: What can happen to linked data (`data` of a RULE): the kind of つながり it is about, what the 変更の記録 calls it.
KINDS = {
    "SHOT": ("REQUEST", "撮像済み"), "MISSED": ("REQUEST", "未撮像"), "READ": ("IMAGE", "判読済み"), "OBSERVED": ("IMAGE", "観測記録の登録"),
    "DETECTED": ("IMAGE", "AI の検出結果の転記"), "EDITED": ("OBSERVATION", "観測記録の修正"), "REPORTED": ("OBSERVATION", "通報"),
}
#: 「AI 学習（物体検出）」 done, told by the MIKAGE that trained (TicketDesk.trained): nothing on the server says so.
TRAINED = "TRAINED"
NAMES = {**{k: name for k, (_, name) in KINDS.items()}, TRAINED: "AI の学習の終了"}
IMAGES = frozenset(k for k, (kind, _) in KINDS.items() if kind == "IMAGE")
#: Ids in one question, the rows of its answer, and how long before a link the days of its request are looked at (an image comes days late).
CHUNK, ROWS, LATE = 20, 2000, 30 * DAY


@dataclass(frozen=True)
class Fact:
    what: str
    key: str
    at: int
    name: str

    def told(self, rule: str) -> dict[str, Any]:
        """The item of the 変更の記録 that says a 自動化 (`rule`: its id) ran for this."""
        return {"field": "data", "label": NAMES[self.what], "to": f"{self.what}:{self.key}", "toText": self.name, "rule": rule}


def _latest(desk: "TicketDesk", url: str, fields: Mapping[str, Optional[str]], ids: Iterable[str], where: str = "", stamp: str = "") -> dict[str, int]:
    """
    When each of `ids` was last named in a table: id → ms (`fields`: the `id` and the time `at`; without it the time the
    row was added or changed, `stamp`). {} when the table has no such times.
    """
    types = desk.client.layer(url).field_types
    tracked = {role: name for role, (name, _) in edit_stamp.tracked_fields(types).items()}
    name, at = fields.get("id") or "", next((f for f in (fields.get("at"), tracked.get(stamp)) if f in types), None)
    if name not in types or at is None:
        return {}
    ids = list(dict.fromkeys(i for i in ids if i))

    def ask(part: list[str], limit: int) -> list[tuple[str, int]]:
        whole = " AND ".join(f"({p})" for p in (where, f"{name} IN ({', '.join(quote(i) for i in part)})", f"{at} IS NOT NULL") if p)
        rows = desk.client.query_all(url, whole, out_fields=f"{name},{at}", geometry=False, limit=limit, cut=True, extra={"orderByFields": f"{at} DESC"})
        found = []
        for r in rows:
            a = {str(k).upper(): v for k, v in (r.get("attributes") or {}).items()}
            found.append((text_of(a.get(name.upper())).strip(), time_of(a.get(at.upper()))))
        return [(i, t) for i, t in found if i and t]

    out: dict[str, int] = {}
    for part in (ids[n:n + CHUNK] for n in range(0, len(ids), CHUNK)):
        rows = ask(part, ROWS)
        if len(rows) >= ROWS:  # (many records of a few images: the others' are behind them)
            rows += [r for i in part if i not in {x for x, _ in rows} for r in ask([i], 1)]
        for i, t in rows:
            out[i] = max(out.get(i, 0), t)
    return out


@dataclass(frozen=True)
class _Day:
    """A day of a 撮像依頼 followed up."""
    request: str
    day: str
    what: str
    at: int
    images: tuple


def _days(desk: "TicketDesk", ids: Iterable[str], since: int) -> list[_Day]:
    """The days of the requests settled 撮像済み (one of its rows is) or 未撮像 (all are), of target days from a while before `since`."""
    out = []
    ids = sorted(set(ids))
    first = jst_day(since - LATE).isoformat()
    for store in desk.config.request_stores:
        if not store.history:
            continue
        f, types = store.history_fields, desk.client.layer(store.history).field_types
        changed = edit_stamp.tracked_fields(types).get("updatedAt", ("", ""))[0]
        names = [n for n in (f["requestId"], f["day"], f["captured"], f["imageId"], changed) if n in types]
        rows: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for part in (ids[n:n + CHUNK] for n in range(0, len(ids), CHUNK)):
            where = f"{f['requestId']} IN ({', '.join(quote(i) for i in part)}) AND {f['day']} >= {quote(first)} AND {f['result']} = '採用'"
            for r in desk.client.query_all(store.history, where, out_fields=",".join(names), geometry=False):
                a = {str(k).upper(): v for k, v in (r.get("attributes") or {}).items()}
                rows[text_of(a.get(f["requestId"].upper())).strip(), text_of(a.get(f["day"].upper())).strip()].append({
                    "captured": text_of(a.get(f["captured"].upper())), "image": text_of(a.get(f["imageId"].upper())).strip(), "at": time_of(a.get(changed.upper()))})
        for (request, day), of_day in rows.items():
            taken = [r for r in of_day if r["captured"] == "撮像済み"]
            if not taken and any(r["captured"] != "未撮像" for r in of_day):
                continue
            try:
                end = int(day_bounds(date.fromisoformat(day))[1])
            except ValueError:
                continue
            # (When it was settled: the row's time of change; a table without one, the end of the day.)
            times = [r["at"] or end for r in taken or of_day]
            out.append(_Day(request, day, "SHOT" if taken else "MISSED", min(times) if taken else max(times), tuple(dict.fromkeys(r["image"] for r in taken if r["image"]))))
    return out


def read(desk: "TicketDesk", links: Iterable[Mapping[str, Any]], whats: Iterable[str]) -> dict[str, list[Fact]]:
    """
    What happened (`whats`: of KINDS) to the data of tickets' つながり (`links`: rows of TBL_TICKET_LINK, ITEM) since each
    was linked, by ticket, in the order it happened. The images a linked 撮像依頼 was taken in count as linked too. A table
    that cannot be read is told (`desk.notes`), the others go on.
    """
    whats = set(whats)
    linked: dict[str, dict[str, list[tuple[str, int, str]]]] = defaultdict(lambda: defaultdict(list))
    for r in links:
        if r.get("itemKind") and r.get("itemId"):
            linked[r["itemKind"]][r["itemId"]].append((r["ticket"], r.get("at") or 0, r.get("itemName") or r["itemId"]))
    out: dict[str, list[Fact]] = defaultdict(list)

    def tried(what: str, work: Callable[[], None]) -> None:
        try:
            work()
        except EsriError as error:
            desk._note(f"「{NAMES[what]}」の確認に失敗: {error}")

    def add(what: str, times: Mapping[str, int], key: Callable[[str, int], str]) -> None:
        for i, at in times.items():
            for ticket, since, name in linked[KINDS[what][0]].get(i, ()):
                if at >= since:
                    out[ticket].append(Fact(what, key(i, at), at, name))

    def shots() -> None:
        requests = linked["REQUEST"]
        for d in _days(desk, requests, min(since for held in requests.values() for _, since, _ in held)):
            for ticket, since, name in requests.get(d.request, ()):
                if d.at < since:
                    continue
                if d.what in whats:
                    out[ticket].append(Fact(d.what, f"{d.request}:{d.day}", d.at, f"{name}（{d.day}）"))
                for image in d.images:
                    linked["IMAGE"][image].append((ticket, since, image))

    if linked["REQUEST"] and whats & ({"SHOT", "MISSED"} | IMAGES):
        tried("SHOT", shots)
    images, records, config = linked["IMAGE"], linked["OBSERVATION"], desk.config
    if images and "READ" in whats and config.image_done is not None:
        s = config.image_done
        tried("READ", lambda: add("READ", _latest(desk, s.url, {"id": s.fields["imageId"], "at": s.fields["at"]}, images, s.where or ""), lambda i, at: i))

    def in_store(store: Any, what: str, role: str, at: str, stamp: str, ids: Iterable[str], key: Callable[[str, int], str]) -> None:
        f = store.fields
        there = f["deleted"] in desk.client.layer(store.url).field_types
        kept = " AND ".join(f"({p})" for p in (store.where, f"{f['deleted']} IS NULL" if there else "") if p)
        add(what, _latest(desk, store.url, {"id": f[role], "at": f[at]}, ids, kept, stamp), key)

    for store in config.observation_stores:
        if images and "OBSERVED" in whats:
            tried("OBSERVED", lambda s=store: in_store(s, "OBSERVED", "imageId", "created", "createdAt", images, lambda i, at: i))
        if records and "EDITED" in whats:
            tried("EDITED", lambda s=store: in_store(s, "EDITED", "id", "updated", "updatedAt", records, lambda i, at: f"{i}:{at}"))
    if images and "DETECTED" in whats:
        for output in config.detection_outputs:
            f = output.fields
            tried("DETECTED", lambda f=f, url=output.url: add("DETECTED", _latest(
                desk, url, {"id": f.get("imageId"), "at": f.get("sentAt") or f.get("detectedAt")}, images, "", "createdAt"), lambda i, at: i))
    log = config.alert_reports.table if config.alert_reports is not None else None
    if records and "REPORTED" in whats and log is not None:
        tried("REPORTED", lambda: add("REPORTED", _latest(
            desk, log.url, {"id": log.fields["obsId"], "at": log.fields["reportedAt"]}, records, log.where or ""), lambda i, at: f"{i}:{at}"))
    return {ticket: sorted(facts, key=lambda x: (x.at, x.key)) for ticket, facts in out.items()}


__all__ = ["Fact", "IMAGES", "KINDS", "NAMES", "TRAINED", "read"]
