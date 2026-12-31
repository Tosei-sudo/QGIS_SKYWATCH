"""
変更履歴 of 統合データ分析's dashboards (tsudo 2026-12-23, card 「4つとも作る」;
the design https://claude.ai/artifact/WAVwVmzPUk1MY5Vfufnws9): the settings
file's `dashboardRevisions` (TBL_DASHBOARD_REVISION), one row per saved version.

* Each save of a dashboard (core/dashboards.py) leaves its new version here:
  title, description, layout, what changed (CHANGES: the page's sentences of the
  difference from the version before), who and when. The newest KEEP stay.
  A version published after 承認 has who approved it (APPROVED_BY, when the
  table has it; core/dashboard_review.py).
* The first save after the table came leaves the version before it too (as it
  was in TBL_DASHBOARD), so that this first save can be taken back as well.
* Whoever can open the dashboard sees its versions. Going back is a save of the
  old layout as a new version (its owner only, as every save): nothing is lost.
* The history never stops a save: what could not be kept is only said.

Plain Python: core/dashboards.py answers the page with it.
"""
from __future__ import annotations

from typing import Any, Optional

from .dashboard_text import DashboardError, SideTable, layout_text, number_of, object_of, plain_text, text_of, time_of, write_twice
from .edit_stamp import now_ms
from .esri import quote
from .setting import setting
from .sources import EsriSource, esri_source_of

#: The attributes of TBL_DASHBOARD_REVISION by role.
DEFAULT_REVISION_FIELDS = {
    "dashboard": "DASHBOARD_ID", "revision": "REVISION", "title": "TITLE", "description": "DESCRIPTION", "layout": "LAYOUT",
    "changes": "CHANGES", "user": "SAVED_USER", "at": "SAVED_AT", "approved": "APPROVED_BY",
}
#: The roles the table must have.
NEEDED = ("dashboard", "revision", "layout")
#: The versions kept of one dashboard (Tableau's default too).
KEEP = 25
#: The most of what changed.
CHANGES_MAX = 2000
#: What changed, of a version put in by the save after it: from before the history began, or one its own save could not keep.
BEFORE, MISSED = "変更履歴の記録を開始する前の版", "保存時に変更履歴への記録に失敗した版"


def revisions_settings_of(value: Any, problems: list[str]) -> Optional[EsriSource]:
    """`dashboardRevisions`: the table of the dashboards' saved versions (URL or `{ "url", "fields", "where" }`)."""
    return esri_source_of(value, "dashboardRevisions", DEFAULT_REVISION_FIELDS, problems, editable=True)


class DashboardRevisionKeys:
    #: `dashboardRevisions`: the dashboards' 変更履歴 (core/dashboard_revisions.py); None: the page has no button for it.
    dashboard_revisions: Optional[EsriSource] = setting("dashboardRevisions", revisions_settings_of)


class Revisions:
    """The saved versions of one dashboard."""

    def __init__(self, client: Any, source: EsriSource, dashboard_id: str, refresh: bool = False):
        self.table = SideTable(client, source, NEEDED, "変更履歴", refresh)
        self.dashboard_id = dashboard_id

    def _where(self, more: str = "") -> str:
        return f"{self.table.source.fields['dashboard']} = {quote(self.dashboard_id)}{more}"

    @staticmethod
    def _value(r: dict[str, Any]) -> dict[str, Any]:
        return {"revision": number_of(r.get("revision")), "title": text_of(r.get("title")), "changes": text_of(r.get("changes")),
                "user": text_of(r.get("user")), "at": time_of(r.get("at")), "approved": text_of(r.get("approved"))}

    def listed(self) -> list[dict[str, Any]]:
        """As the page reads them (no layouts), newest first."""
        rows = self.table.rows(self._where(), ["revision", "title", "changes", "user", "at", "approved"])
        by = {number_of(r.get("revision")): self._value(r) for _oid, r in rows}
        return [by[n] for n in sorted(by, reverse=True)][:KEEP]

    def one(self, revision: Any) -> dict[str, Any]:
        """A version with its layout."""
        number = number_of(revision)
        rows = self.table.rows(self._where(f" AND {self.table.source.fields['revision']} = {number}"), limit=100)
        if not rows:
            raise DashboardError(f"版 {number} なし（変更履歴は新しい {KEEP} 版まで）")
        r = rows[-1][1]
        return {**self._value(r), "description": text_of(r.get("description")), "layout": object_of(r.get("layout")) or {}}

    def numbers(self) -> list[tuple[int, int]]:
        """(version, object id) of the rows, newest first."""
        return sorted(((number_of(r.get("revision")), oid) for oid, r in self.table.rows(self._where(), ["revision"])), reverse=True)

    def keep(self, had: list[tuple[int, int]], new: list[dict[str, Any]]) -> None:
        """
        Adds versions ({revision, title, description, layout, changes, user, at?})
        to those there were (`had`: numbers()), and drops the oldest over KEEP.
        """
        numbers = {v["revision"] for v in new}
        old = [oid for n, oid in had if n in numbers] + [oid for _n, oid in [x for x in had if x[0] not in numbers][max(0, KEEP - len(new)):]]
        now, room = now_ms(), self.table.room("layout", 1_000_000_000)

        def write(strict: bool) -> None:
            adds = []
            for v in new:
                layout = layout_text(v["layout"], strict)
                if len(layout) > room:
                    raise DashboardError(f"構成が変更履歴の表の上限（{room:,} 文字）より長い")
                adds.append(self.table.attributes({
                    "dashboard": self.dashboard_id, "revision": v["revision"], "title": plain_text(v["title"], strict),
                    "description": plain_text(v["description"], strict) or None, "layout": layout,
                    "changes": plain_text(text_of(v.get("changes")), strict)[:CHANGES_MAX] or None, "user": v["user"], "at": v.get("at") or now,
                    "approved": v.get("approved") or None}))
            self.table.edit(adds=adds)

        write_twice(write)
        if old:
            self.table.edit(deletes=old)

    def clear(self) -> None:
        """Deletes them all (the dashboard was deleted)."""
        oids = [oid for oid, _r in self.table.rows(self._where(), ["revision"], 1_000_000)]
        if oids:
            self.table.edit(deletes=oids)


__all__ = ["BEFORE", "DEFAULT_REVISION_FIELDS", "KEEP", "MISSED", "Revisions", "revisions_settings_of"]
