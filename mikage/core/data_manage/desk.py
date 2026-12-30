"""
What the tab 「データ管理」 asks (docs/features/data-management.md 「窓口」): the classes with their records counted, what a merge would write
before it is made, the merge begun, how far it is, carried on with, taken back, and the list of the changes made.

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
from ..dashboard_text import layout_text, text_of
from ..esri import EsriClient, EsriError
from ..obs.api import (
    ALIAS_FIELD, CHANGE_DONE, CHANGE_RUNNING, CHANGE_UNDOING, CHANGE_UNDONE, CLASS_MERGE, VALUES_MAX, ClassIndex, FormerNames, MergePlan, RecordShift,
    Taxon, kind_of, plan_merge, rows_of, shifted, split_list, store_vocabulary, taxa_of,
)
from . import job
from .records import Managed
from .references import references

LABEL = "データ管理"
#: A change whose last sign of life is older than this is left half way (ms).
ALIVE_MS = 180_000
#: The most classes merged at once, the letters of a reason, the changes listed.
MOST, REASON, CHANGES = 50, 500, 500
#: The states of a change being made, or left half way.
_OPEN = (CHANGE_RUNNING, CHANGE_UNDOING)


class DataManageError(ValueError):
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


def _ids(value: Any) -> list[str]:
    return list(dict.fromkeys(text_of(v)[:64] for v in value if text_of(v)))[:MOST + 1] if isinstance(value, (list, tuple)) else []


class DataManageDesk:
    """One request of the page, by the person using MIKAGE (`kept`: what this window keeps between requests: the job)."""

    def __init__(self, client: EsriClient, config: Any, user: str, kept: Optional[dict] = None, now: Callable[[], int] = lambda: int(time.time() * 1000),
                 changed: Callable[[], None] = lambda: None):
        self.client, self.config, self.user, self.now, self.changed = client, config, user, now, changed
        self.kept: dict = {} if kept is None else kept
        managed = Managed.of(config, client)
        if managed is None:
            raise DataManageError("「データ管理」は使用不可（設定ファイルに dataChanges と、観測記録の保存先の taxonomyTable が必要。管理者に連絡）")
        self.managed = managed

    # ---- the classes ----------------------------------------------------------------------------------

    def _taxa(self) -> list[Taxon]:
        return self.managed.taxonomy.load() or []

    def home(self, _ask: Mapping[str, Any]) -> dict[str, Any]:
        """The classes in their order with their records (`rows`: its own, `below`: with those below), the changes, and the one half way."""
        taxa = self._taxa()
        changes = self.managed.changes.changes()
        index = ClassIndex(taxa, FormerNames(c["names"] for c in changes if c["state"] in (CHANGE_DONE, CHANGE_RUNNING)))
        counts: dict[str, list[int]] = {}
        why = ""
        try:
            for records in self.managed.records:
                for i, (n, last) in records.counts(index).items():
                    had = counts.setdefault(i, [0, 0])
                    counts[i] = [had[0] + n, max(had[1], last)]
        except EsriError as error:
            why = f"記録の件数の取得に失敗: {errors.detailed(error)}"
        sums: dict[tuple[str, ...], list[int]] = {}
        for t in taxa:
            n, last = counts.get(t.id or "", (0, 0))
            for d in range(1, len(t.path) + 1):
                had = sums.setdefault(tuple(t.path[:d]), [0, 0])
                sums[tuple(t.path[:d])] = [had[0] + n, max(had[1], last)]
        classes = []
        for t in taxa:
            n, last = sums[tuple(t.path)]
            classes.append({"id": t.id, "path": list(t.path), "aliases": split_list((t.specs or {}).get(ALIAS_FIELD, "")), "members": len(t.members or []),
                            "rows": counts.get(t.id or "", (0, 0))[0], "below": n, "last": last or None})
        return {"user": self.user, "classes": classes, "why": why, **self._listed(changes)}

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
                "can": {"resume": half and not running, "undo": c["kind"] == CLASS_MERGE and free and not running and c["state"] in (CHANGE_DONE, CHANGE_RUNNING)}}

    def changes(self, _ask: Mapping[str, Any]) -> dict[str, Any]:
        return self._listed(self.managed.changes.changes())

    def change(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{id}: a change with what it wrote (`counts` by table), what could not be, and what was left when it was taken back."""
        c = self._change(ask)
        detail = c["detail"]
        return {"change": {**self._value(c, self._open()), "counts": detail.get("counts", []), "failed": detail.get("failed", []),
                           "stay": detail.get("stay", []), "left": detail.get("left", []), "leftCount": detail.get("leftCount", 0),
                           "below": detail.get("below"), "individuals": detail.get("individuals")}}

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

    def _plan(self, ask: Mapping[str, Any], taxa: Sequence[Taxon]) -> tuple[list[str], str, MergePlan]:
        sources, target = _ids(ask.get("sources")), text_of(ask.get("target"))[:64]
        if len(sources) > MOST:
            raise DataManageError(f"一度に統合する分類は {MOST} 個以下で指定")
        chosen = {str(k): str(v) for k, v in ask["choices"].items()} if isinstance(ask.get("choices"), dict) else {}
        vocabulary = store_vocabulary(self.managed.records[0].config, self.config.observation_vocabulary)
        fields = self.managed.taxonomy.load_fields() or vocabulary.spec_fields
        try:
            plan = plan_merge(taxa, sources, target, chosen, ask.get("keepNames") is not False, fields)
            # (Whether the classification of before and after can be written: a name twice.)
            shifted(rows_of(taxa), plan.items)
        except ValueError as error:
            raise DataManageError(str(error)) from None
        if len(layout_text([p.to_json() for p in plan.pairs])) + len(layout_text(plan.members)) > VALUES_MAX:
            raise DataManageError("一度に統合する分類・個体が多すぎる（分けて統合）")
        return sources, target, plan

    def _previewed(self, ask: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
        """What the page shows before a merge, and the change's row."""
        taxa = self._taxa()
        sources, target, plan = self._plan(ask, taxa)
        by_id = {t.id: t for t in taxa}
        former = self.managed.changes.former()
        after = ClassIndex(taxa_of(shifted(rows_of(taxa), plan.items).rows), former)
        shift = RecordShift(ClassIndex(taxa, former), after, plan.pairs, plan.members)
        together = ask.get("together") is True
        counts, rows, deleted, others = [], 0, 0, []
        for records in self.managed.records:
            found = records.find(shift)
            rows += len(found.changes) + (len(found.others) if together else 0)
            deleted += sum(1 for i in found.changes if found.marks[i].deleted)
            others += [found.marks[i] for i in found.others]
        counts.append({"key": "records", "label": "観測記録", "rows": rows, "writable": True, "why": ""})
        for reference in references(self.config):
            try:
                table = reference.open(self.client)
                n = len(reference.changes(table, shift))
                writable = reference.writable(table)
                counts.append({"key": reference.key, "label": reference.label, "rows": n, "writable": writable,
                               "why": "" if writable else "編集不可の表（書き換えずに、前の名前のまま今の分類として読む）"})
            except EsriError as error:
                counts.append({"key": reference.key, "label": reference.label, "rows": 0, "writable": False, "why": errors.detailed(error)})
        total = sum(c["rows"] for c in counts if c["writable"])
        names = [kind_of(by_id[i].path) for i in sources]
        preview = {
            "sources": sources, "target": target, "before": names, "after": kind_of(by_id[target].path), "counts": counts, "total": total, "deleted": deleted,
            "below": {"joined": plan.below[0], "moved": plan.below[1]}, "individuals": {"joined": plan.individuals[0], "moved": plan.individuals[1]},
            "choices": [{"key": c.key, "kind": c.kind, "label": c.label, "both": c.both, "chosen": c.chosen,
                         "options": [{"id": o.id, "kinds": list(o.kinds), "text": o.text} for o in c.options]} for c in plan.choices],
            "others": {"rows": len(others), "names": sorted({m.object_name or m.kind for m in others})[:20]} if others else None,
        }
        # What the merge would write, in short: the page sends it back, and a merge that would write something else now is shown again first.
        said = [preview[k] for k in ("sources", "target", "counts", "below", "individuals", "others")] + [[c["key"], [o["text"] for o in c["options"]]] for c in preview["choices"]]
        preview["expect"] = hashlib.sha256(json.dumps(said, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
        detail = {"sources": sources, "target": target, "members": plan.members, "gone": list(plan.gone), "together": together, "counts": counts,
                  "below": preview["below"], "individuals": preview["individuals"], "ask": {k: ask.get(k) for k in ("choices", "keepNames")}}
        change = {"kind": CLASS_MERGE, "state": CHANGE_RUNNING, "before": "\n".join(names), "after": preview["after"], "names": list(plan.pairs),
                  "detail": detail, "reason": text_of(ask.get("reason")), "rows": 0, "total": total, "by": self.user, "at": self.now(), "beat": self.now()}
        return preview, {**change, "items": plan.items}

    def preview(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{sources, target, choices?, keepNames?, together?}: what the merge would write."""
        return {"preview": self._previewed(ask)[0]}

    # ---- made, carried on with, taken back -----------------------------------------------------------------

    def _free(self) -> None:
        opened = self._open()
        if opened is not None:
            raise DataManageError(f"途中の変更あり（{opened['before'].replace(chr(10), '・')} → {opened['after']}、{opened['by']}）。先に「続きから」か「元に戻す」")

    def merge(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{…preview's, reason, expect}: begun ({change}); when it would write something else than was shown, that is answered ({preview, changed})."""
        if len(text_of(ask.get("reason"))) > REASON:
            raise DataManageError(f"理由は {REASON} 文字以内で入力")
        self._free()
        preview, change = self._previewed(ask)
        if text_of(ask.get("expect")) != preview["expect"]:
            return {"preview": preview, "changed": True}
        items = change.pop("items")
        changes = self.managed.changes
        change_id = changes.add(change)
        opened = self._open()
        made = changes.change(change_id)
        if made is None:
            raise DataManageError("変更の記録を書けない（管理者に連絡）")
        if opened is not None and opened["id"] != change_id:
            changes.drop(made["oid"])
            self._free()
        changes.add_items(change_id, 1, job.CLASSES, items)
        made["detail"]["prepared"] = True
        changes.update(made["oid"], {"detail": made["detail"]})
        return self._begun(made, job.merge, "class-merge")

    def resume(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{id}: a change left half way gone on with."""
        change = self._change(ask)
        self._idle(change)
        if change["state"] == CHANGE_UNDOING:
            return self._begun(change, job.undo, "class-merge-undo")
        if change["state"] != CHANGE_RUNNING:
            raise DataManageError("その変更は完了済み")
        if not change["detail"].get("prepared"):
            self._again(change)
        return self._begun(change, job.merge, "class-merge")

    def _again(self, change: dict[str, Any]) -> None:
        """A merge whose rows were not all kept (nothing else was written): worked out again."""
        detail = change["detail"]
        _preview, new = self._previewed({**detail.get("ask", {}), **{k: detail.get(k) for k in ("sources", "target", "together")}, "reason": change["reason"]})
        self.managed.changes.clear_items(change["id"])
        self.managed.changes.add_items(change["id"], 1, job.CLASSES, new["items"])
        change.update(names=new["names"], total=new["total"], detail={**new["detail"], "prepared": True})
        self.managed.changes.update(change["oid"], {k: change[k] for k in ("names", "total", "detail")})

    def undo(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{id}: a merge taken back."""
        change = self._change(ask)
        if change["kind"] != CLASS_MERGE:
            raise DataManageError("元に戻せるのは分類の統合だけ（名前の変更は「分類体系の編集」でもう一度変更）")
        if change["state"] == CHANGE_UNDONE:
            raise DataManageError("元に戻し済み")
        self._idle(change)
        work = self._work(change)
        try:
            job.back_rows(work, work.items().get(job.CLASSES, {}))
        except ValueError as error:
            raise DataManageError(f"元に戻すのは不可: {error}") from None
        change["state"] = CHANGE_UNDOING
        self.managed.changes.update(change["oid"], {"state": CHANGE_UNDOING, "beat": self.now()})
        return self._begun(change, job.undo, "class-merge-undo")

    def _idle(self, change: Mapping[str, Any]) -> None:
        opened = self._open()
        if opened is not None and opened["id"] != change["id"]:
            self._free()
        if self._value(change, opened)["running"]:
            raise DataManageError(f"実行中（{change['by']}）")

    def _work(self, change: dict[str, Any]) -> job.Work:
        return job.Work(self.client, self.managed, references(self.config), change, self.now, self.user)

    def _begun(self, change: dict[str, Any], do: Callable[[job.Work], None], action: str) -> dict[str, Any]:
        work = self._work(change)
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
    """QGIS is closing: a merge being made stops at its next step (it is gone on with later)."""
    mine = kept.get("job")
    if mine is not None and mine.alive:
        mine.stop()
        mine.thread.join(seconds)


__all__ = ["DataManageDesk", "DataManageError", "Job", "LABEL", "stop"]
