"""
What the tab 「データ管理」 asks (docs/features/data-management.md 「窓口」): the classes, the individuals and the 活動 with their records counted, what a
merge (plans.py) would write before it is made, the merge begun, how far it is, carried on with, taken back, and the list of the changes made.

A merge is done by a thread of this QGIS (`Job`); the page asks how far it is. QGIS closed half way leaves the change 「途中」: anyone with
the role goes on with it (続きから), or takes it back (元に戻す), and no other merge is begun until then.
"""
from __future__ import annotations

import hashlib
import json
import threading
import time
from typing import Any, Callable, Mapping, Optional, Sequence

from .. import audit, errors
from ..dashboard_text import text_of
from ..esri import EsriClient, EsriError
from ..obs.api import (
    CHANGE_DONE, CHANGE_RUNNING, CHANGE_UNDOING, CHANGE_UNDONE, CLASS_MERGE, DATA_FIX, DATA_NUMBER, ClassIndex, FormerNames, Shift, Taxon,
)
from . import job, lists
from .check_desk import CheckError
from .deleted import DeletedDesk
from .news import NewsDesk
from .plans import KINDS, Here, PlanError
from .records import Managed
from .references import Reference, references
from .relabel_desk import RELABELS, RelabelDesk

LABEL = "データ管理"
#: A change whose last sign of life is older than this is left half way (ms).
ALIVE_MS = 180_000
#: The letters of a reason, the changes listed.
REASON, CHANGES = 500, 500
#: The states of a change being made, or left half way.
_OPEN = (CHANGE_RUNNING, CHANGE_UNDOING)


class DataManageError(CheckError):
    """What the page asked cannot be done: why (guidance, no failure)."""


class Job:
    """A merge, or its undo, being done by a thread of this QGIS."""

    def __init__(self, work: job.Work, do: Callable[[job.Work], None], ended: Callable[[str], None]):
        self.work, self.change_id, self.problem = work, work.change["id"], ""
        self._stop = threading.Event()
        self._do, self._ended = do, ended
        work.stopped = self._stop.is_set
        self.thread = threading.Thread(target=self._run, name="MIKAGE data manage", daemon=True)

    @property
    def alive(self) -> bool:
        return self.thread.is_alive()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        try:
            self._do(self.work)
        except job.Stopped:
            self.problem = "QGIS の終了で中断"
        except ValueError as error:
            self.problem = str(error)
        except Exception as error:  # noqa: BLE001 (told on the page; 続きから goes on from there)
            self.problem = errors.detailed(error)
        self._ended(self.problem)


class DataManageDesk(RelabelDesk, NewsDesk, DeletedDesk):
    """One request of the page, by the person using MIKAGE (`kept`: what this window keeps between requests: the job)."""

    def __init__(self, client: EsriClient, config: Any, user: str, kept: Optional[dict] = None, now: Callable[[], int] = lambda: int(time.time() * 1000),
                 changed: Callable[[], None] = lambda: None, name: Callable[[], str] = lambda: ""):
        #: `name`: the 記録者 name of the user, as the records say who changed them.
        self.client, self.config, self.user, self.now, self.changed, self.name = client, config, user, now, changed, name
        self.kept: dict = {} if kept is None else kept
        managed = Managed.of(config, client)
        if managed is None:
            raise DataManageError("「データ管理」は使用不可（設定ファイルに dataChanges と、観測記録の保存先の taxonomyTable が必要。管理者に連絡）")
        self.managed = managed

    # ---- the classes ----------------------------------------------------------------------------------

    def _taxa(self) -> list[Taxon]:
        return self.managed.taxonomy.load() or []

    def home(self, _ask: Mapping[str, Any]) -> dict[str, Any]:
        """The classes in their order with their records, the changes, and the one half way; `people`: who the user names are."""
        taxa = self._taxa()
        changes = self._changes()
        former = FormerNames(c["names"] for c in changes if c["state"] in (CHANGE_DONE, CHANGE_RUNNING))
        classes, why = lists.classes(self.managed, taxa, ClassIndex(taxa, former))
        return {"user": self.user, "people": lists.people(self.client, self.config), "classes": classes, "why": why, **self._listed(changes)}

    def _here(self) -> Here:
        return Here(self.managed, self.config, self._taxa(), self.managed.changes.former())

    def individuals(self, _ask: Mapping[str, Any]) -> dict[str, Any]:
        """The known individuals with their records, and those written alike (「個体の統合」)."""
        return lists.individuals(self._here())

    def activities(self, _ask: Mapping[str, Any]) -> dict[str, Any]:
        """The 活動 of each 大分類, those the classes name and those the records say (「活動の統合」)."""
        return lists.activities(self._here())

    # ---- the changes ----------------------------------------------------------------------------------

    def _listed(self, changes: Sequence[dict[str, Any]]) -> dict[str, Any]:
        newest = sorted(changes, key=lambda c: (c["at"] or 0, c["oid"]), reverse=True)
        opened = next((c for c in newest if c["state"] in _OPEN), None)
        return {"changes": [self._value(c, opened) for c in newest[:CHANGES]], "open": opened["id"] if opened else None}

    def _value(self, c: Mapping[str, Any], opened: Optional[Mapping[str, Any]]) -> dict[str, Any]:
        mine: Optional[Job] = self.kept.get("job")
        here = mine is not None and mine.change_id == c["id"]
        half = c["state"] in _OPEN
        running = half and (mine.alive if here else self.now() - (c["beat"] or 0) < ALIVE_MS and c["by"].upper() != self.user.upper())
        free = opened is None or opened["id"] == c["id"]
        return {"id": c["id"], "kind": c["kind"], "state": c["state"], "before": [x for x in c["before"].split("\n") if x], "after": c["after"], "reason": c["reason"], "rows": c["rows"], "total": c["total"], "by": c["by"],
                "at": c["at"], "doneAt": c["doneAt"], "undoneBy": c["undoneBy"], "undoneAt": c["undoneAt"], "running": running,
                "back": mine.work.back if here and running and c["state"] == CHANGE_UNDOING else None, "problem": mine.problem if here and half and not running else "",
                "can": {"resume": half and not running, "undo": c["kind"] in (*KINDS, *RELABELS, DATA_FIX) and free and not running and c["state"] in (CHANGE_DONE, CHANGE_RUNNING)}}

    def _changes(self) -> list[dict[str, Any]]:
        return self.managed.changes.changes(self.managed.changes.of_data)

    def changes(self, _ask: Mapping[str, Any]) -> dict[str, Any]:
        return self._listed(self._changes())

    def change(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{id}: a change with what it wrote (`counts` by table), what could not be, and what was left when it was taken back."""
        c = self._change(ask)
        detail = c["detail"]
        return {"change": {**self._value(c, self._open()), "counts": detail.get("counts", []), "failed": detail.get("failed", []),
                           "stay": detail.get("stay", []), "left": detail.get("left", []), "leftCount": detail.get("leftCount", 0),
                           **detail.get("said", {})}}

    def progress(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{id}: how far a change is (asked every second or two)."""
        return {"change": self._value(self._change(ask), self._open())}

    def _change(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        found = self.managed.changes.change(text_of(ask.get("id"))[:64]) if text_of(ask.get("id")) else None
        if found is None:
            raise DataManageError("その変更の記録なし")
        return found

    def _open(self) -> Optional[dict[str, Any]]:
        state = self.managed.changes.settings.tables["url"].fields["state"]
        return next(iter(self.managed.changes.changes(f"{state} IN ('{CHANGE_RUNNING}', '{CHANGE_UNDOING}')")), None)

    # ---- before it is made ----------------------------------------------------------------------------

    def _previewed(self, ask: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        """What the page shows before a merge, and the change's row (with the classification's `items`)."""
        kind = KINDS.get(text_of(ask.get("kind")) or CLASS_MERGE)
        if kind is None:
            raise DataManageError("その種類の統合は使用不可")
        try:
            plan = kind.plan(self._here(), ask)
        except (PlanError, ValueError) as error:
            raise DataManageError(str(error)) from None
        together = plan.ask.get("together", False)
        rows, deleted, others = 0, 0, []
        for records in self.managed.records:
            found = records.find(plan.shift)
            rows += len(found.changes) + (len(found.others) if together else 0)
            deleted += sum(1 for i in found.changes if found.marks[i].deleted)
            others += [found.marks[i] for i in found.others]
        counts = [{"key": "records", "label": "観測記録", "rows": rows, "writable": True, "why": ""}, *(self._counted(r, plan.shift) for r in references(self.config))]
        total = sum(c["rows"] for c in counts if c["writable"])
        preview = {
            "kind": kind.key, "sources": plan.ask["sources"], "target": plan.ask["target"], "before": plan.before, "after": plan.after, "counts": counts, "total": total,
            "deleted": deleted, **plan.said,
            "choices": [{"key": c.key, "kind": c.kind, "label": c.label, "both": c.both, "chosen": c.chosen,
                         "options": [{"id": o.id, "kinds": list(o.kinds), "text": o.text} for o in c.options]} for c in plan.choices],
            "others": {"rows": len(others), "names": sorted({m.object_name or m.kind for m in others})[:20]} if others else None,
        }
        # What the merge would write, in short: the page sends it back, and a merge that would write something else now is shown again first.
        said = [preview[k] for k in ("kind", "sources", "target", "counts", *sorted(plan.said), "others")]
        said.append([[c["key"], [o["text"] for o in c["options"]]] for c in preview["choices"]])
        preview["expect"] = hashlib.sha256(json.dumps(said, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
        detail = {**plan.detail, "ask": plan.ask, "together": together, "counts": counts, "said": plan.said}
        return preview, {"kind": kind.key, "state": CHANGE_RUNNING, "before": "\n".join(plan.before), "after": plan.after, "names": plan.names, "detail": detail,
                         "reason": text_of(ask.get("reason")), "rows": 0, "total": total, "by": self.user, "at": self.now(), "beat": self.now(), "items": plan.items}

    def _counted(self, reference: Reference, shift: Shift) -> dict[str, Any]:
        """How many rows of one of the other tables a merge changes, and whether MIKAGE may write them."""
        said = {"key": reference.key, "label": reference.label}
        try:
            table = reference.open(self.client)
            rows, writable = len(reference.changes(table, shift)), reference.writable(table)
        except EsriError as error:
            return {**said, "rows": 0, "writable": False, "why": errors.detailed(error)}
        return {**said, "rows": rows, "writable": writable, "why": "" if writable else "編集不可の表（書き換えずに、前の名前のまま今の名前として読む）"}

    def preview(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{kind?, sources, target, …} (plans.py): what the merge would write."""
        return {"preview": self._previewed(ask)[0]}

    # ---- made, carried on with, taken back -----------------------------------------------------------------

    def _free(self) -> None:
        opened = self._open()
        if opened is not None:
            raise DataManageError(f"途中の変更あり（{opened['before'].replace(chr(10), '・')} → {opened['after']}、{opened['by']}）。先に「続きから」か「元に戻す」")

    def merge(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{…preview's, reason, expect}: begun ({change}); when it would write something else than was shown, that is answered ({preview, changed})."""
        self._reason(ask)
        self._free()
        preview, change = self._previewed(ask)
        if text_of(ask.get("expect")) != preview["expect"]:
            return {"preview": preview, "changed": True}
        items, changes = change.pop("items"), self.managed.changes
        made = self._made(change)
        changes.add_items(made["id"], 1, job.CLASSES, items)
        made["detail"]["prepared"] = True
        changes.update(made["oid"], {"detail": made["detail"]})
        return self._begun(made, job.merge)

    @staticmethod
    def _reason(ask: Mapping[str, Any]) -> str:
        if len(text_of(ask.get("reason"))) > REASON:
            raise DataManageError(f"理由は {REASON} 文字以内で入力")
        return text_of(ask.get("reason"))

    def _made(self, change: dict[str, Any]) -> dict[str, Any]:
        """A change's row added, unless another was begun at the same time."""
        changes = self.managed.changes
        change_id = changes.add(change)
        opened = self._open()
        made = changes.change(change_id)
        if made is None:
            raise DataManageError("変更の記録を書けない（管理者に連絡）")
        if opened is not None and opened["id"] != change_id:
            changes.drop(made["oid"])
            self._free()
        return made

    def resume(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{id}: a change left half way gone on with."""
        change = self._change(ask)
        self._idle(change)
        if change["state"] not in _OPEN:
            raise DataManageError("その変更は完了済み")
        if change["kind"] in (DATA_FIX, DATA_NUMBER):
            return self.fix_again(change)
        if change["kind"] in RELABELS:
            return self.relabel_again(change)
        if change["state"] == CHANGE_UNDOING:
            return self._begun(change, job.undo)
        if not change["detail"].get("prepared"):
            self._again(change)
        return self._begun(change, job.merge)

    def _again(self, change: dict[str, Any]) -> None:
        """A merge whose rows were not all kept (nothing else was written): worked out again."""
        _preview, new = self._previewed({**change["detail"].get("ask", {}), "kind": change["kind"], "reason": change["reason"]})
        self.managed.changes.clear_items(change["id"])
        self.managed.changes.add_items(change["id"], 1, job.CLASSES, new["items"])
        change.update(names=new["names"], total=new["total"], detail={**new["detail"], "prepared": True})
        self.managed.changes.update(change["oid"], {k: change[k] for k in ("names", "total", "detail")})

    def undo(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{id}: a merge taken back."""
        change = self._change(ask)
        if change["kind"] == DATA_NUMBER:
            raise DataManageError("振った ID はそのまま使う（ほかの表が指しているかもしれないため、元に戻さない）")
        if change["kind"] not in (*KINDS, *RELABELS, DATA_FIX):
            raise DataManageError("元に戻せるのは統合と記録の付け直しと、点検で直したものだけ（名前の変更は「分類体系の編集」でもう一度変更）")
        if change["state"] == CHANGE_UNDONE:
            raise DataManageError("元に戻し済み")
        self._idle(change)
        if change["kind"] == DATA_FIX:
            return self.fix_back(change)
        if change["kind"] in RELABELS:
            return self.relabel_back(change)
        work = self._work(change)
        try:
            job.back_rows(work, work.items().get(job.CLASSES, {}))
        except ValueError as error:
            raise DataManageError(f"元に戻すのは不可: {error}") from None
        change["state"] = CHANGE_UNDOING
        self.managed.changes.update(change["oid"], {"state": CHANGE_UNDOING, "beat": self.now()})
        return self._begun(change, job.undo)

    def _idle(self, change: Mapping[str, Any]) -> None:
        opened = self._open()
        if opened is not None and opened["id"] != change["id"]:
            self._free()
        if self._value(change, opened)["running"]:
            raise DataManageError(f"実行中（{change['by']}）")

    def _work(self, change: dict[str, Any]) -> job.Work:
        return job.Work(self.client, self.config, self.managed, references(self.config), change, self.now, self.user, self.name())

    def _begun(self, change: dict[str, Any], do: Callable[[job.Work], None], action: str = "") -> dict[str, Any]:
        """`do` begun in a thread (`action`: its name in the 監査ログ, a merge's its kind's)."""
        work = self._work(change)
        action = action or work.kind.action + ("-undo" if do is job.undo else "")
        self.managed.changes.update(change["oid"], {"beat": self.now()})
        change["beat"] = self.now()

        def ended(problem: str) -> None:
            audit.record("edit", action, change["after"], result="error" if problem else "ok", count=change["rows"], error=problem,
                         detail={"change": change["id"], "before": change["before"].split("\n"), "state": change["state"]})
            self.changed()

        mine = Job(work, do, ended)
        self.kept["job"] = mine
        mine.thread.start()
        return {"change": self._value(change, change)}


def stop(kept: Mapping[str, Any], seconds: float = 5) -> None:
    """QGIS is closing: a merge being made stops at its next step (it is gone on with later), and a check of the data ends."""
    for mine in (kept.get("job"), kept.get("check")):
        if mine is not None and mine.alive:
            mine.stop()
            mine.thread.join(seconds)


__all__ = ["DataManageDesk", "DataManageError", "Job", "LABEL", "stop"]
