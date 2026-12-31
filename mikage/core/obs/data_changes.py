"""
データの変更の記録 (tsudo 2026-12-30, 「データ管理」): the settings file's `dataChanges`, two Esri tables. TBL_DATA_CHANGE has a row for each
change of the classification (分類の統合 made in 統合データ分析's tab 「データ管理」, a class renamed or moved in QGIS): what became what, why,
who and when, and how far it is. TBL_DATA_CHANGE_ITEM has what each row changed was before and is after (many rows' in one: 元に戻す
reads them all, nothing else does).

Kept beside the classification, as its reader needs the former names (former_names.py); the tab itself is core/data_manage.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from .. import errors
from ..dashboard_text import SideTable, layout_text, new_id, object_of, plain_text, text_of, time_of, write_twice
from ..edit_stamp import user_name
from ..esri import EsriClient, quote
from ..sources import EsriSource, esri_source_of
from ..util import is_record
from .former_names import NO_NAMES, FormerNames, NamePair, pairs_of
from .taxonomy import kind_of

#: The attributes of TBL_DATA_CHANGE by role: what is published now.
DEFAULT_CHANGE_FIELDS = {
    "id": "CHANGE_ID", "kind": "CHANGE_KIND", "state": "STATE", "before": "BEFORE_NAMES", "after": "AFTER_NAME", "names": "NAME_PAIRS",
    "detail": "DETAIL", "reason": "REASON", "rows": "ROW_COUNT", "total": "TOTAL_COUNT", "by": "CHANGED_USER", "at": "CHANGED_AT",
    "beat": "PROGRESS_AT", "doneAt": "FINISHED_AT", "undoneBy": "UNDONE_USER", "undoneAt": "UNDONE_AT",
}
#: The attributes of TBL_DATA_CHANGE_ITEM by role.
DEFAULT_ITEM_FIELDS = {
    "id": "ITEM_ID", "change": "CHANGE_ID", "order": "SORT_ORDER", "table": "TABLE_NAME", "rows": "ROW_COUNT", "values": "ROW_VALUES",
}
#: The keys of `dataChanges` → the table's attributes by role (`url`: the changes). tools/arcgis/mikage_schema.py DATA_CHANGE_KEYS
#: says which table each is.
TABLES: dict[str, dict[str, str]] = {"url": DEFAULT_CHANGE_FIELDS, "items": DEFAULT_ITEM_FIELDS}
#: The roles a table must have (E704 without).
NEEDED: dict[str, tuple[str, ...]] = {
    "url": tuple(r for r in DEFAULT_CHANGE_FIELDS if r not in ("undoneBy", "undoneAt", "doneAt")), "items": tuple(DEFAULT_ITEM_FIELDS),
}
SAID: dict[str, str] = {"url": "データの変更の記録", "items": "データの変更の中身"}

#: CHANGE_KIND: classes merged, a class renamed or moved, individuals made one, 活動 put together; rows put right after データの点検, given their IDs;
#: the records of some 対象物 given another class, some records another 活動 (記録の付け直し).
CLASS_MERGE, CLASS_RENAME, MEMBER_MERGE, ACTIVITY_MERGE = "CLASS_MERGE", "CLASS_RENAME", "MEMBER_MERGE", "ACTIVITY_MERGE"
DATA_FIX, DATA_NUMBER, CLASS_RELABEL, ACTIVITY_RELABEL = "DATA_FIX", "DATA_NUMBER", "CLASS_RELABEL", "ACTIVITY_RELABEL"
#: 新しく増えた項目 (core/data_manage/news.py), kept here too though they change no data: when it was begun, an item left as it is.
REVIEW_START, REVIEW_KEEP = "REVIEW_START", "REVIEW_KEEP"
#: STATE: being made (or left half way: 続きから), made, being taken back, taken back.
RUNNING, DONE, UNDOING, UNDONE = "RUNNING", "DONE", "UNDOING", "UNDONE"
#: The changes read at most; written at a time.
ROWS, WRITTEN = 100_000, 200
#: How much text one row of the items takes (ROW_VALUES), its JSON's escapes counted.
VALUES_MAX = 90_000

_TIMES = frozenset({"at", "beat", "doneAt", "undoneAt"})
_WHOLE = frozenset({"rows", "total", "order"})
_JSON = frozenset({"names", "detail", "values"})


@dataclass(frozen=True)
class DataChangeSettings:
    """`dataChanges`: the two tables (by the key of `TABLES`)."""
    tables: dict[str, EsriSource] = field(default_factory=dict)


def data_changes_of(value: Any, problems: list[str]) -> Optional[DataChangeSettings]:
    """
    `dataChanges`: `{ "url", "items" }` (each table a URL, or `{ url, fields, where }`; the changes' own `fields` and `where` beside
    `url`); None when one is missing or cannot be used.
    """
    at = "dataChanges"
    if not is_record(value):
        problems.append(f'{at} はデータの変更の記録の表の {{ "url", "items" }} で指定（docs/admin/config-file.md）')
        return None
    known = (*TABLES, "fields", "where")
    for k in value:
        if k not in known and k != "token":
            problems.append(f"{at}.{k} は使用不可のキー（{'・'.join(known)}）")
    missing = [k for k in TABLES if value.get(k) in (None, "", False)]
    if missing:
        problems.append(f"{at} に表の指定なし: {'・'.join(missing)}（「データ管理」は 2 個の表がそろうと使用可能）")
        return None
    tables: dict[str, EsriSource] = {}
    for key, defaults in TABLES.items():
        given = {k: v for k, v in value.items() if k in ("url", "fields", "where")} if key == "url" else value[key]
        source = esri_source_of(given, at if key == "url" else f"{at}.{key}", defaults, problems, editable=True)
        if source is not None:
            tables[key] = source
    return DataChangeSettings(tables) if len(tables) == len(TABLES) else None


def _read(role: str, value: Any) -> Any:
    if role in _TIMES:
        return time_of(value)
    if role in _WHOLE:
        return time_of(value) or 0
    if role == "names":
        try:
            return pairs_of(json.loads(value)) if value else []
        except ValueError:
            return []
    if role in _JSON:
        return object_of(value) or {}
    return text_of(value)


def _written(role: str, value: Any, strict: bool) -> Any:
    if role == "names":
        return layout_text([p.to_json() for p in value], strict) if value else None
    if role in _JSON:
        return layout_text(value, strict) if value else None
    if isinstance(value, str):
        # (A class's name as every table has it, 船舶 > 貨物船, unless the server refuses it.)
        return (value if role in ("before", "after") and not strict else plain_text(value, strict)) or None
    return value


def now_ms() -> int:
    return int(time.time() * 1000)


class DataChanges:
    """The two tables, each opened when first asked."""

    def __init__(self, client: EsriClient, settings: DataChangeSettings):
        self.client, self.settings = client, settings
        self._open: dict[str, SideTable] = {}

    def table(self, key: str) -> SideTable:
        if key not in self._open:
            self._open[key] = SideTable(self.client, self.settings.tables[key], NEEDED[key], SAID[key])
        return self._open[key]

    def url(self, key: str = "url") -> str:
        return self.settings.tables[key].url

    def _rows(self, key: str, where: str, but: Iterable[str]) -> list[dict[str, Any]]:
        roles = [r for r in self.settings.tables[key].fields if r not in tuple(but)]
        return [{"oid": oid, **{r: _read(r, row.get(r)) for r in roles}} for oid, row in self.table(key).rows(where, roles, ROWS)]

    def _write(self, key: str, adds: Sequence[Mapping[str, Any]] = (), updates: Sequence[tuple[int, Mapping[str, Any]]] = ()) -> None:
        table = self.table(key)

        def features(strict: bool) -> dict[str, list]:
            def of(values: Mapping[str, Any], oid: Optional[int] = None) -> dict[str, Any]:
                return table.attributes({r: _written(r, v, strict) for r, v in values.items() if r != "oid"}, oid)

            return {"adds": [of(v) for v in adds], "updates": [of(v, oid) for oid, v in updates]}

        write_twice(lambda strict: table.edit(**features(strict), key=table.source.fields["id"]))

    # ---- the changes --------------------------------------------------------------------------------

    @property
    def of_data(self) -> str:
        """The where of what changed the data (without 新しく増えた項目's rows, one for each item looked at)."""
        return f"{self.settings.tables['url'].fields['kind']} NOT IN ('{REVIEW_START}', '{REVIEW_KEEP}')"

    def changes(self, where: str = "1=1", but: Iterable[str] = ("detail",)) -> list[dict[str, Any]]:
        """The changes of `where` by role (`oid`: the row's object id), the oldest first."""
        return sorted(self._rows("url", where, but), key=lambda r: (r["at"] or 0, r["oid"]))

    def change(self, change_id: str) -> Optional[dict[str, Any]]:
        """A change with all of it."""
        return next(iter(self._rows("url", f"{self.settings.tables['url'].fields['id']} = {quote(change_id)}", ())), None)

    def add(self, values: Mapping[str, Any]) -> str:
        """A change begun: its CHANGE_ID, given here."""
        return self.add_all([values])[0]

    def add_all(self, changes: Sequence[Mapping[str, Any]]) -> list[str]:
        """Several, `WRITTEN` at a time: their CHANGE_IDs."""
        now = now_ms()
        rows = [{"id": new_id("DC-"), "at": now, "beat": now, "by": user_name(), "rows": 0, "total": 0, **values} for values in changes]
        for n in range(0, len(rows), WRITTEN):
            self._write("url", adds=rows[n:n + WRITTEN])
        return [row["id"] for row in rows]

    def update(self, oid: int, values: Mapping[str, Any]) -> None:
        self.update_all([oid], values)

    def update_all(self, oids: Sequence[int], values: Mapping[str, Any]) -> None:
        """Several changes given the same values."""
        for n in range(0, len(oids), WRITTEN):
            self._write("url", updates=[(oid, values) for oid in oids[n:n + WRITTEN]])

    def drop(self, oid: int) -> None:
        """A change begun by mistake (another was begun at the same time): its row taken off."""
        self.table("url").edit(deletes=[oid])

    # ---- what each row was ---------------------------------------------------------------------------

    def items(self, change_id: str, but: Iterable[str] = ()) -> list[dict[str, Any]]:
        """What a change wrote, in the order it was written."""
        rows = self._rows("items", f"{self.settings.tables['items'].fields['change']} = {quote(change_id)}", but)
        return sorted(rows, key=lambda r: (r["order"], r["oid"]))

    def add_items(self, change_id: str, order: int, table: str, values: Mapping[str, Any]) -> int:
        """The rows `values` ({a row's key: [before, after]}) of a table, as many to a row of ROW_VALUES as it takes; the next order."""
        parts: list[dict[str, Any]] = [{}]
        size = 0
        for key, value in values.items():
            more = len(layout_text({key: value}))
            if parts[-1] and size + more > VALUES_MAX:
                parts.append({})
                size = 0
            parts[-1][key] = value
            size += more
        rows = [{"id": new_id("DI-"), "change": change_id, "order": order + i, "table": table, "rows": len(p), "values": p}
                for i, p in enumerate(parts) if p]
        if rows:
            self._write("items", adds=rows)
        return order + len(rows)

    def clear_items(self, change_id: str) -> None:
        """The items of a change not written whole: taken off."""
        oids = [r["oid"] for r in self.items(change_id, but=("values",))]
        if oids:
            self.table("items").edit(deletes=oids)

    # ---- the former names ------------------------------------------------------------------------------

    def former(self, but: str = "") -> FormerNames:
        """What the classes were called before, of the changes that stand (`but` one)."""
        f = self.settings.tables["url"].fields
        rows = self._rows("url", f"{f['state']} IN ('{DONE}', '{RUNNING}') AND {f['names']} IS NOT NULL", [r for r in f if r not in ("id", "names", "at")])
        return FormerNames(r["names"] for r in sorted(rows, key=lambda r: (r["at"] or 0, r["oid"])) if r["id"] != but)

    def renamed(self, path: Sequence[str], to: Sequence[str], rows: int = 0) -> None:
        """A class was renamed or moved (分類体系の編集): kept, so that its former name is still read as it."""
        pair, now = NamePair(kind_of(path), kind_of(to)), now_ms()
        self.add({"kind": CLASS_RENAME, "state": DONE, "before": pair.before, "after": pair.after, "names": [pair], "rows": rows, "total": rows,
                  "at": now, "beat": now, "doneAt": now})


def former_or_none(store: Any, before: FormerNames = NO_NAMES, log: Optional[Callable[[str], None]] = None) -> FormerNames:
    """
    A classification store's former names (former_names.py); those read `before` when they cannot be read: records and
    classes are read all the same, only a former name then waits as a kind that is no class.
    """
    read = getattr(store, "former", None)
    try:
        return read() if read is not None else NO_NAMES
    except Exception as error:  # noqa: BLE001
        if log is not None:
            log(f"{SAID['url']}の取得に失敗（前の名前の読み替えは前に読んだまま）: {errors.detailed(error)}")
        return before


__all__ = ["ACTIVITY_MERGE", "ACTIVITY_RELABEL", "CLASS_MERGE", "CLASS_RELABEL", "CLASS_RENAME", "DATA_FIX", "DATA_NUMBER", "VALUES_MAX", "DEFAULT_CHANGE_FIELDS", "DEFAULT_ITEM_FIELDS", "DONE", "DataChangeSettings", "DataChanges", "MEMBER_MERGE", "REVIEW_KEEP", "REVIEW_START", "RUNNING",
           "TABLES", "UNDOING", "UNDONE", "data_changes_of", "former_or_none"]
