"""
共通の指標 of 統合データ分析's dashboards (tsudo 2026-12-23, card 「2 つとも作る」;
the design https://claude.ai/artifact/WE4i2w6nZSGvZ95tKHa4AG): the settings
file's `dashboardMetrics` (TBL_DASHBOARD_METRIC): what 「撮像率」 means, once
for every dashboard.

* Two kinds (ITEM_KIND): 「データ」 (a query whose row is one record, its ID and
  its time for the period) and 「指標」 (an expression over the rows of one of
  those data, SOURCE_ID, with its unit). The same expression over other rows
  is another number: so both are shared.
* A save adds a row and changes none: the newest REVISION of an id is the
  definition, the rows before it are its history. Nothing is deleted; one no
  longer used is 「廃止」 (STATUS), which the dashboards that have it still read.
* An id keeps its kind and its name: the dashboards' SQL calls it by the name.
* Everyone reads; only the role 「管理者」 writes (core/roles.FEATURES: tsudo
  2026-12-23, card). As every role, it keeps mistakes away, it is no lock.
* The expression and the query are JSON in DEFINITION, without `<`, `>` or `&`
  (ArcGIS refuses what looks like HTML; core/dashboard_text.py); the words are
  plain text, those letters full width.

Plain Python: core/dashboards.py answers the page with it.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

from .dashboard_text import (
    DashboardError, SideTable, asked_id, clean_id, layout_text, new_id, number_of, object_of, plain_text, same_user, text_of, time_of, write_twice,
)
from .edit_stamp import now_ms
from .esri import ConflictError, EsriError, quote
from .setting import setting
from .sources import EsriSource, esri_source_of

#: The attributes of TBL_DASHBOARD_METRIC by role.
DEFAULT_METRIC_FIELDS = {
    "id": "METRIC_ID", "revision": "REVISION", "kind": "ITEM_KIND", "name": "METRIC_NAME", "source": "SOURCE_ID", "definition": "DEFINITION",
    "key": "KEY_COLUMN", "time": "TIME_COLUMN", "unit": "UNIT_NAME", "digits": "DECIMAL_PLACES", "note": "DESCRIPTION", "status": "STATUS",
    "reason": "REASON", "user": "SAVED_USER", "at": "SAVED_AT",
}
#: The roles the table must have.
NEEDED = ("id", "revision", "kind", "name", "source", "definition", "status")
#: The head of an id.
ID_HEAD = "DM-"
#: ITEM_KIND ↔ the page's word, and STATUS.
KINDS = {"data": "データ", "metric": "指標"}
USED, RETIRED = "使用中", "廃止"
#: The most of a query, an expression (the page's own limits), a name, a column, a unit, a description and a reason; of one save's items.
TEXT_MAX = {"data": 20000, "metric": 4000}
NAME_MAX, COLUMN_MAX, UNIT_MAX, NOTE_MAX, REASON_MAX, ITEMS_MAX = 64, 200, 40, 400, 1000, 50
#: The most rows read.
LIMIT = 20000
#: The feature (core/roles.FEATURES) of those who write.
FEATURE = "dashboards.metrics"
#: What a value depends on: these changed, the dashboards say so for a while.
MEANING = ("source", "text", "time", "unit")
#: What a version holds besides who, when and why.
CONTENT = ("kind", "name", "source", "text", "key", "time", "unit", "digits", "note", "retired")


def metrics_settings_of(value: Any, problems: list[str]) -> Optional[EsriSource]:
    """`dashboardMetrics`: the table of the dashboards' shared data and metrics (URL or `{ "url", "fields", "where" }`)."""
    return esri_source_of(value, "dashboardMetrics", DEFAULT_METRIC_FIELDS, problems, editable=True)


class DashboardMetricKeys:
    #: `dashboardMetrics`: the dashboards' 共通の指標 (core/dashboard_metrics.py); None: each dashboard has its own only.
    dashboard_metrics: Optional[EsriSource] = setting("dashboardMetrics", metrics_settings_of)


class Metrics:
    """The shared data and metrics, for `user` (`allowed`: whether their roles write them)."""

    def __init__(self, client: Any, source: EsriSource, user: str, allowed: bool = False, refresh: bool = False):
        self.table = SideTable(client, source, NEEDED, "共通の指標", refresh)
        self.user, self.allowed = user.strip(), allowed

    # ---- read ---------------------------------------------------------------------------------------

    @staticmethod
    def _version(r: dict[str, Any]) -> dict[str, Any]:
        """A row as the page reads it."""
        kind = next((k for k, word in KINDS.items() if word == text_of(r.get("kind"))), "")
        digits = r.get("digits")
        return {
            "id": text_of(r.get("id")), "revision": number_of(r.get("revision")), "kind": kind, "name": text_of(r.get("name")),
            "source": text_of(r.get("source")), "text": text_of((object_of(r.get("definition")) or {}).get("text")), "key": text_of(r.get("key")),
            "time": text_of(r.get("time")), "unit": text_of(r.get("unit")), "digits": None if digits is None else number_of(digits),
            "note": text_of(r.get("note")), "retired": text_of(r.get("status")) == RETIRED, "reason": text_of(r.get("reason")),
            "user": text_of(r.get("user")), "at": time_of(r.get("at")),
        }

    def _versions(self, more: str = "") -> dict[str, list[dict[str, Any]]]:
        """Each id's versions, newest first (two rows of one version: the one added first; a row of no known kind: none)."""
        found: dict[str, dict[int, dict[str, Any]]] = {}
        for _oid, r in self.table.rows(more, limit=LIMIT):
            v = self._version(r)
            if v["id"] and v["kind"] and v["name"] and v["text"]:
                found.setdefault(v["id"], {}).setdefault(v["revision"], v)
        return {i: [by[n] for n in sorted(by, reverse=True)] for i, by in found.items()}

    @staticmethod
    def _changed(versions: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
        """The last change of what the value means: who, when, why, and the definition before it (None: never changed)."""
        for now, before in zip(versions, versions[1:]):
            if any(now[k] != before[k] for k in MEANING):
                return {**{k: now[k] for k in ("revision", "user", "at", "reason")}, "before": {k: before[k] for k in ("revision", *MEANING)}}
        return None

    def listed(self) -> dict[str, Any]:
        """The definitions as they are now, by name (those 廃止 too), each with its last change of meaning."""
        items = [{**versions[0], "changed": self._changed(versions)} for versions in self._versions().values()]
        return {"canEdit": self.allowed and bool(self.user), "items": sorted(items, key=lambda x: (x["kind"], x["name"]))}

    def history(self, metric_id: Any) -> dict[str, Any]:
        """A definition's versions, newest first."""
        metric_id = clean_id(metric_id)
        versions = self._versions(f"{self.table.source.fields['id']} = {quote(metric_id)}").get(metric_id) if metric_id else None
        if not versions:
            raise DashboardError("共通の指標なし（ID の誤り）")
        return {"items": versions}

    # ---- write --------------------------------------------------------------------------------------

    def _asked(self, value: Any) -> dict[str, Any]:
        """A definition the page sent, checked by itself."""
        if not isinstance(value, dict):
            raise DashboardError("送信形式が不正（JSON のオブジェクトで指定）")
        kind, name, text = value.get("kind"), text_of(value.get("name")), text_of(value.get("text"))
        if kind not in KINDS:
            raise DashboardError("種類が不明（データか指標）")
        if not name:
            raise DashboardError("名前を入力")
        what = f"「{name}」"
        if len(name) > NAME_MAX:
            raise DashboardError(f"名前が長すぎ（{NAME_MAX} 文字まで）")
        if not text:
            raise DashboardError(f"{what}の{'SQL' if kind == 'data' else '式'}を入力")
        if len(text) > TEXT_MAX[kind]:
            raise DashboardError(f"{what}の{'SQL' if kind == 'data' else '式'}が長すぎ（{len(text):,} 文字。{TEXT_MAX[kind]:,} 文字まで）")
        data, digits = kind == "data", value.get("digits")
        source = "" if data else clean_id(value.get("source"))
        if not data and not source:
            raise DashboardError(f"{what}の元のデータを選択")
        return {
            "kind": kind, "name": plain_text(name), "source": source, "text": text,
            "key": text_of(value.get("key"))[:COLUMN_MAX] if data else "", "time": text_of(value.get("time"))[:COLUMN_MAX] if data else "",
            "unit": "" if data else plain_text(text_of(value.get("unit")))[:UNIT_MAX],
            "digits": digits if not data and isinstance(digits, int) and not isinstance(digits, bool) and 0 <= digits <= 6 else None,
            "note": plain_text(text_of(value.get("note")))[:NOTE_MAX], "retired": value.get("retired") is True,
            "reason": plain_text(text_of(value.get("reason")))[:REASON_MAX],
        }

    def _new_versions(self, items: Iterable[Any], had: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
        """The versions to add for what the page sent (one that is there already, its answer lost: none)."""
        now = {i: versions[0] for i, versions in had.items()}
        out = []
        for value in items:
            asked = self._asked(value)
            metric_id = clean_id(value.get("id"))
            if metric_id:
                was = now.get(metric_id)
                if was is None:
                    raise EsriError(code="E302", detail=f"共通の指標 {metric_id}")
            else:
                metric_id = asked_id(value.get("newId"), ID_HEAD) or new_id(ID_HEAD)
                was = now.get(metric_id)
                if was is not None and not (was["revision"] == 1 and same_user(was["user"], self.user)):
                    raise ConflictError()
            if was is not None:
                if all(was[k] == asked[k] for k in (*CONTENT, "reason")) and same_user(was["user"], self.user):
                    continue
                if value.get("id") is None or number_of(value.get("revision")) != was["revision"]:
                    raise ConflictError()
                if (was["kind"], was["name"]) != (asked["kind"], asked["name"]):
                    raise DashboardError(f"「{was['name']}」の名前と種類は変更不可（ダッシュボードの SQL が名前で呼ぶため）。新しい指標を追加し、前の指標は「廃止」に変更")
                if all(was[k] == asked[k] for k in CONTENT):
                    raise DashboardError(f"「{was['name']}」に変更なし")
                if not asked["reason"]:
                    raise DashboardError("変更の理由を入力")
            elif any(x["kind"] == asked["kind"] and x["name"].casefold() == asked["name"].casefold() for x in now.values()):
                raise DashboardError(f"「{asked['name']}」は登録済み（廃止したものも含めて、名前の重複は不可）")
            version = {"id": metric_id, "revision": was["revision"] + 1 if was else 1, **asked}
            now[metric_id] = {**version, "user": self.user}
            out.append(version)
        for v in out:
            if v["kind"] == "metric" and now.get(v["source"], {}).get("kind") != "data":
                raise DashboardError(f"「{v['name']}」の元のデータなし（共通のデータから選択）")
            if v["kind"] == "data" and v["retired"]:
                users = [x["name"] for x in now.values() if x["kind"] == "metric" and x["source"] == v["id"] and not x["retired"]]
                if users:
                    raise DashboardError(f"「{v['name']}」を使う指標（{'・'.join(users[:3])}）を先に「廃止」に変更")
        return out

    def save(self, body: Any) -> None:
        """
        Adds the versions of {items: [{id, revision} or {newId}, kind, name, source, text,
        key, time, unit, digits, note, retired, reason]}: all of them, or none.
        """
        if not self.allowed:
            from .roles import refusal

            raise DashboardError(f"共通の指標の変更は、{refusal(FEATURE)}")
        if not self.user:
            raise EsriError(code="E205")
        items = body.get("items") if isinstance(body, dict) else None
        if not isinstance(items, list) or not items or len(items) > ITEMS_MAX:
            raise DashboardError(f"送信形式が不正（items は 1〜{ITEMS_MAX} 件の配列で指定）")
        new = self._new_versions(items, self._versions())
        if not new:
            return
        at, room = now_ms(), self.table.room("definition", 1_000_000_000)

        def write(strict: bool) -> None:
            adds = []
            for v in new:
                definition = layout_text({"text": v["text"]}, strict)
                if len(definition) > room:
                    raise DashboardError(f"「{v['name']}」の{'SQL' if v['kind'] == 'data' else '式'}が表の上限（{room:,} 文字）より長い")
                words = {k: plain_text(v[k], strict) or None for k in ("unit", "note", "reason")}
                adds.append(self.table.attributes({
                    "id": v["id"], "revision": v["revision"], "kind": KINDS[v["kind"]], "name": v["name"], "source": v["source"] or None,
                    "definition": definition, "key": v["key"] or None, "time": v["time"] or None, "digits": v["digits"], **words,
                    "status": RETIRED if v["retired"] else USED, "user": self.user, "at": at}))
            self.table.edit(adds=adds)

        write_twice(write)
        self._settle(new)

    def _settle(self, new: list[dict[str, Any]]) -> None:
        """Two people saved the same version at once: the row added first stays, the other's are taken back and it is told (E301)."""
        ids, f = {v["id"] for v in new}, self.table.source.fields
        mine = {(v["id"], v["revision"]) for v in new}
        where = f"{f['id']} IN ({', '.join(quote(i) for i in sorted(ids))})"
        rows: dict[tuple[str, int], list[tuple[int, str]]] = {}
        for oid, r in self.table.rows(where, ["id", "revision", "user"], LIMIT):
            rows.setdefault((text_of(r.get("id")), number_of(r.get("revision"))), []).append((oid, text_of(r.get("user"))))
        if any(not same_user(rows[k][0][1], self.user) for k in mine if k in rows):
            self.table.edit(deletes=[oid for k in mine for oid, user in rows.get(k, []) if same_user(user, self.user)])
            raise ConflictError()


__all__ = ["DEFAULT_METRIC_FIELDS", "FEATURE", "ID_HEAD", "Metrics", "metrics_settings_of"]
