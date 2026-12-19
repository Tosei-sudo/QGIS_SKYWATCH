"""
What 引き継ぎメモ is made of, read for a period (core/obs/handover.py writes the
memo of it): the records made or changed in the period (asked of a shared
store; the book's own otherwise), the 通報 sent, the requests still open, the
assignments (those 完了 since the period's start) with their images' records,
and which records are 不在 rather than 消失. What could not be read goes in
`problems`, the rest still in the memo.

Read by 「分担と引き継ぎ」 (ui/handover_dialog.py, in a task) and by the
統合データ分析 page's 「引き継ぎメモ」 (core/dash_inputs.py).
"""
from __future__ import annotations

from typing import Any, Callable, Optional

from .obs.api import AlertLogRepository, AssignmentRepository, HandoverData, RecordQuery, merged, open_requests
from .request.api import RequestRepository


def gather(data: HandoverData, book: Any, config: Any, client: Any, cancelled: Optional[Callable[[], bool]] = None,
           describe: Callable[[BaseException], str] = str) -> HandoverData:
    """
    Fills `data` (its period, `now`, and the book's records and images set
    by the caller) with the parts read; `describe` says a failure as the
    screen does. `book`: the observation book (None without a store).
    """
    start, end, now = data.start, data.end, data.now
    scoped = book is not None and bool(getattr(book, "scoped", False))
    stores = [RequestRepository(client, s, None) for s in config.request_stores]
    alerts = config.alert_reports if config.alert_reports and config.alert_reports.table else None
    source = config.assignments
    problems: list[str] = []
    if scoped:
        # A shared store: the records made or changed (or deleted) in the period, asked of it.
        try:
            found = book.fetch(RecordQuery(basis="created", start=start, end=end))
            data.records = merged(found, book.fetch(RecordQuery(basis="updated", start=start, end=end)))
        except Exception as error:  # noqa: BLE001 (the other parts still go in)
            problems.append(f"観測記録: {describe(error)}")
    if alerts:
        try:
            data.alerts = AlertLogRepository(client, alerts, None).load_log(start, end)
        except Exception as error:  # noqa: BLE001 (the other parts still go in)
            problems.append(f"通報記録: {describe(error)}")
    if stores:
        data.requests = []
        for repo in stores:
            try:
                data.requests += open_requests(repo.load_requests(cancelled), now, repo.store.label)
            except Exception as error:  # noqa: BLE001
                problems.append(f"撮像依頼（{repo.store.label}）: {describe(error)}")
    if source:
        try:
            data.assignments = AssignmentRepository(client, source, None).load_assignments(done_since=start)
            if scoped and data.assignments:
                # Their images' records too (how far each has gone).
                ids = tuple(dict.fromkeys(x.image_id for x in data.assignments if x.image_id))
                data.records = merged(data.records, book.fetch(RecordQuery(image_ids=ids))) if ids else data.records
        except Exception as error:  # noqa: BLE001
            problems.append(f"分担: {describe(error)}")
    if book is not None:
        # 消失・不在 (2026-12-18) of the records made in the period, by their things' whole records.
        try:
            data.away = book.away_of(o for o in data.records if start <= o.created_at <= end)
        except Exception as error:  # noqa: BLE001 (the memo goes on, the records' own order used)
            problems.append(f"観測記録（消失・不在）: {describe(error)}")
    data.problems = problems
    return data


__all__ = ["gather"]
