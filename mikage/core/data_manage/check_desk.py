"""
What the page 「データの点検」 asks (docs/features/data-management.md 「窓口」): the tables looked over by a thread of this QGIS (`CheckRun`: minutes with
many records), what was found, a line's rows pointed at another, and lines put right (a change like a merge: kept, gone on with, taken back).
What was found stays in this window until it is looked over again; nothing of it is written anywhere.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any, Callable, Mapping, Optional, Sequence

from .. import errors
from ..dashboard_text import text_of
from ..esri import EsriClient, EsriError
from ..name_links import as_written
from ..obs.api import CHANGE_RUNNING, CHANGE_UNDOING, CHANGE_UNDONE, DATA_FIX, DATA_NUMBER
from . import fix
from .checks import GROUPS, Check, Data, Found, Target, Values, checks_of, chosen_from
from .job import Stopped, Work
from .records import Managed
from .references import Reference
from .registry import ALIGN, CLASSES, CLEAR, NUMBER, POINT, REMOVE, Place, Registry, registry_of

#: The lines sent at a time, the rows offered to choose from, the lines chosen one by one at most.
LINES, OFFERED, CHOSEN = 100, 50, 200
#: What the page's buttons say.
SAID = {ALIGN: "そろえる", POINT: "付け替える", CLEAR: "空にする", REMOVE: "紐付けを消す", NUMBER: "ID を振る"}


class CheckError(ValueError):
    """What was asked cannot be done: why (the desk's DataManageError says it)."""


@dataclass
class Result:
    """What a check found; `why` it could not look, `locked` why its lines cannot be put right here."""
    found: list[Found] = field(default_factory=list)
    why: str = ""
    locked: str = ""
    fixes: tuple[str, ...] = ()
    #: What its rows may be pointed at instead, by ID.
    targets: dict[str, Target] = field(default_factory=dict)


class CheckRun:
    """The tables looked over once, by a thread of this QGIS."""

    def __init__(self, client: EsriClient, config: Any, managed: Managed, now: Callable[[], int]):
        self.client, self.config, self.managed, self.now = client, config, managed, now
        self.registry: Registry = registry_of(config, managed)
        self.checks: list[Check] = checks_of(self.registry)
        self.results: dict[str, Result] = {}
        self.at, self.ended, self.step, self.problem = now(), 0, "", ""
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._run, name="MIKAGE data check", daemon=True)

    @property
    def alive(self) -> bool:
        return self.thread.is_alive()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        try:
            with as_written():
                self.look()
            self.ended = self.now()
        except Stopped:
            self.problem = "QGIS の終了で中断"
        except Exception as error:  # noqa: BLE001 (told on the page)
            self.problem = errors.detailed(error)

    def look(self) -> None:
        data = Data(self.client, self.registry, self.managed, self.config)
        for check in self.checks:
            if self._stop.is_set():
                raise Stopped()
            self.step = f"{check.table}: {check.label}"
            self.results[check.key] = self._result(data, check)

    def _result(self, data: Data, check: Check) -> Result:
        try:
            found = check.find(data)
            out = Result(found, fixes=check.fixes)
            if found and check.fixes:
                table = data.table(check.place)
                if not Reference.writable(table):
                    out.locked, out.fixes = "編集不可の表（ArcGIS Pro で直す）", ()
                if REMOVE in out.fixes and not fix.removable(table):
                    out.fixes = tuple(f for f in out.fixes if f != REMOVE)
                if POINT in out.fixes:
                    out.targets = chosen_from(data, check, self.link(check))
            return out
        except EsriError as error:
            return Result(why=errors.detailed(error))

    def link(self, check: Check) -> Any:
        return next((link for place, link in self.registry.links if check.key == f"gone:{place}:{link.id}"), None)

    # ---- as the page has it ----

    def value(self) -> dict[str, Any]:
        groups = []
        for key, label, note in GROUPS:
            checks = [self._value(c) for c in self.checks if c.group == key and c.key in self.results]
            groups.append({"id": key, "label": label, "note": note, "checks": checks})
        return {"running": self.alive, "done": len(self.results), "total": len(self.checks), "step": self.step if self.alive else "", "at": self.at,
                "endedAt": self.ended or None, "problem": "" if self.alive else self.problem, "groups": groups}

    def _value(self, check: Check) -> dict[str, Any]:
        r = self.results[check.key]
        return {"key": check.key, "table": check.table, "label": check.label, "note": check.note, "lines": len(r.found), "rows": sum(len(f.rows) or 1 for f in r.found),
                "why": r.why, "locked": r.locked, "fixes": [{"how": h, "label": SAID[h], "pick": self._pick(check, h), "undo": h != NUMBER} for h in r.fixes]}

    @staticmethod
    def _pick(check: Check, how: str) -> str:
        """What the page asks before: a class (`class`), one of the line's own (`line`), one of /choices (`item`), nothing."""
        return "" if how != POINT else "class" if check.to == CLASSES else "item" if check.to else "line"

    def check(self, key: str) -> tuple[Check, Result]:
        check = next((c for c in self.checks if c.key == key), None)
        if check is None or key not in self.results:
            raise CheckError("その点検の結果なし（もう一度点検）")
        return check, self.results[key]

    def fixed(self, key: str, ids: Sequence[str], left: Sequence[str]) -> None:
        """Lines were put right: taken off what was found, but the rows that could not be."""
        result, stay = self.results[key], {int(i) for i in left}
        found = []
        for f in result.found:
            if f.id in ids:
                f = replace(f, rows={o: v for o, v in f.rows.items() if o in stay}, to={o: v for o, v in f.to.items() if o in stay})
                if not f.rows:
                    continue
            found.append(f)
        result.found = found


def _target(target: Target) -> dict[str, str]:
    return {"id": target.id or target.name, "name": target.name or target.id, "note": target.note}


class CheckDesk:
    """データの点検's part of the desk (DataManageDesk)."""

    if TYPE_CHECKING:
        client: EsriClient
        config: Any
        user: str
        now: Callable[[], int]
        kept: dict
        managed: Managed
        _free: Callable[[], None]
        _reason: Callable[[Mapping[str, Any]], str]
        _made: Callable[[dict[str, Any]], dict[str, Any]]
        _begun: Callable[..., dict[str, Any]]
        _value: Callable[..., dict[str, Any]]

    def check(self, _ask: Mapping[str, Any]) -> dict[str, Any]:
        """What was found when it was last looked over here (null: not yet), or how far it is."""
        run: Optional[CheckRun] = self.kept.get("check")
        return {"check": run.value() if run is not None else None}

    def check_start(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        run: Optional[CheckRun] = self.kept.get("check")
        if run is None or not run.alive:
            run = self.kept["check"] = CheckRun(self.client, self.config, self.managed, self.now)
            run.thread.start()
        return self.check(ask)

    def _looked(self) -> CheckRun:
        run: Optional[CheckRun] = self.kept.get("check")
        if run is None:
            raise CheckError("点検の結果なし（先に点検）")
        return run

    def check_rows(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{key, from}: the lines of a check, some at a time."""
        _check, result = self._looked().check(text_of(ask.get("key")))
        start = max(0, int(text_of(ask.get("from")) or 0)) if text_of(ask.get("from")).isdigit() else 0
        return {"total": len(result.found), "rows": [
            {"id": f.id, "what": f.what, "note": f.note, "count": len(f.rows) or 1, **({"ids": list(f.ids)} if f.ids else {}),
             **({"choices": [_target(t) for t in f.choices]} if f.choices else {})} for f in result.found[start:start + LINES]]}

    def choices(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{key, text}: what the rows of a check may be pointed at instead, those that hold the text in their name or ID."""
        _check, result = self._looked().check(text_of(ask.get("key")))
        words = text_of(ask.get("text")).casefold().split()
        found = [t for t in result.targets.values() if all(w in f"{t.id} {t.name} {t.note}".casefold() for w in words)]
        found.sort(key=lambda t: (len(t.name) if words else 0, t.name, t.id))
        return {"total": len(found), "choices": [_target(t) for t in found[:OFFERED]]}

    # ---- put right ----

    def fix(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{key, how, rows?, to?, reason?}: the lines `rows` of a check (all without it) put right: begun ({change})."""
        reason = self._reason(ask)
        run = self._looked()
        if run.alive:
            raise CheckError("点検中（終わってから直す）")
        self._free()
        check, result = run.check(text_of(ask.get("key")))
        how = text_of(ask.get("how"))
        if how not in result.fixes:
            raise CheckError(result.locked or "その直し方は使用不可")
        lines = self._fix_lines(result, ask.get("rows"))
        target = self._chosen(result, lines, text_of(ask.get("to"))) if how == POINT else None
        plan = self._fix_plan(run, check, how, lines, target)
        asked = {"key": check.key, "how": how, "lines": [f.what for f in lines[:CHOSEN]], "count": len(lines), "to": _target(target) if target else None}
        change = self._made({
            "kind": DATA_NUMBER if how == NUMBER else DATA_FIX, "state": CHANGE_RUNNING, "before": f"{check.table}: {check.label}",
            "after": f"「{target.name or target.id}」に付け替え" if target else SAID[how], "names": [],
            "detail": {"fix": {"how": how, "place": check.place}, "said": {"fix": asked}}, "reason": reason, "rows": 0, "total": len(plan),
            "by": self.user, "at": self.now(), "beat": self.now()})
        # (A line of which nothing can be written stays as it was found.)
        ids, place = [f.id for f in lines if not plan.keys().isdisjoint(f.rows)], run.registry.places[check.place]

        def do(work: Work) -> None:
            fix.write(work, place, plan)
            run.fixed(check.key, ids, [x["id"] for x in work.detail["left"]])

        return self._begun(change, do, "data-fix")

    @staticmethod
    def _fix_lines(result: Result, asked: Any) -> list[Found]:
        if asked is None:
            lines = list(result.found)
        else:
            ids = {text_of(i) for i in asked} if isinstance(asked, (list, tuple)) else set()
            if len(ids) > CHOSEN:
                raise CheckError(f"一度に選べるのは {CHOSEN} 行まで（全部なら「全部」で直す）")
            lines = [f for f in result.found if f.id in ids]
            if len(lines) != len(ids):
                raise CheckError("点検の結果が変わった（もう一度選択）")
        if not lines:
            raise CheckError("直す行なし")
        return lines

    @staticmethod
    def _chosen(result: Result, lines: Sequence[Found], to: str) -> Target:
        own = [t for t in lines[0].choices if to and to in (t.id, t.name)] if lines[0].choices else []
        if lines[0].choices and len(lines) > 1:
            raise CheckError("残す分類は 1 つの対象物ごとに選択")
        target = own[0] if own else result.targets.get(to.upper()) if to and not lines[0].choices else None
        if target is None:
            raise CheckError("付け替える先を選択")
        return target

    @staticmethod
    def _fix_plan(run: CheckRun, check: Check, how: str, lines: Sequence[Found], target: Optional[Target]) -> dict[int, tuple[Values, Optional[Values]]]:
        """What each row says and is to say. A row may be on two lines (two classes in one text): it is written once, with both."""
        out: dict[int, tuple[Values, Optional[Values]]] = {}
        for f in lines:
            for oid, said in f.rows.items():
                was, to = out.get(oid, ({}, {}))
                if how in (POINT, CLEAR):
                    new = check.put({**said, **(to or {})}, f, target) if check.put else None
                elif how == REMOVE:
                    new = {}
                else:
                    new = f.to.get(oid, {} if how == NUMBER else None)
                if new is not None:
                    out[oid] = ({**{r: said.get(r) for r in (new or said)}, **was}, {**(to or {}), **new})
        if not out:
            raise CheckError("直す行なし")
        _fits(run, check, out)
        return out

    def _fixed_place(self, change: Mapping[str, Any]) -> Place:
        place = registry_of(self.config, self.managed).places.get((change["detail"].get("fix") or {}).get("place"))
        if place is None:
            raise CheckError("直していた表が設定ファイルにない（管理者に連絡）")
        return place

    def fix_again(self, change: dict[str, Any]) -> dict[str, Any]:
        """A fix (or its undo) left half way gone on with."""
        place = self._fixed_place(change)
        if change["state"] == CHANGE_UNDOING:
            return self._begun(change, lambda work: fix.undo(work, place), "data-fix-undo")
        if not change["detail"].get("prepared"):
            # (Broken off before the first row was written: what was to be done is not all kept, so it is ended here.)
            ended = {"state": CHANGE_UNDONE, "undoneBy": self.user, "undoneAt": self.now(), "total": 0}
            self.managed.changes.update(change["oid"], ended)
            return {"change": self._value({**change, **ended}, None)}
        return self._begun(change, lambda work: fix.write(work, place), "data-fix")

    def fix_back(self, change: dict[str, Any]) -> dict[str, Any]:
        place = self._fixed_place(change)
        change["state"] = CHANGE_UNDOING
        self.managed.changes.update(change["oid"], {"state": CHANGE_UNDOING, "beat": self.now()})
        return self._begun(change, lambda work: fix.undo(work, place), "data-fix-undo")


def _fits(run: CheckRun, check: Check, plan: Mapping[int, tuple[Values, Optional[Values]]]) -> None:
    """A name longer than its column would be cut."""
    source = run.registry.places[check.place].source
    lengths = run.client.layer(source.url).field_lengths
    for _was, to in plan.values():
        for role, value in (to or {}).items():
            most = lengths.get(source.fields.get(role, ""))
            if isinstance(value, str) and most and len(value) > most:
                raise CheckError(f"{check.table}の {source.fields[role]} は {most} 文字まで（「{value[:40]}…」は {len(value)} 文字）")


__all__ = ["CheckDesk", "CheckError", "CheckRun"]
