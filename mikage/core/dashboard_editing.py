"""
Who is editing 統合データ分析's dashboards now (tsudo 2026-12-23, card 「全部作る」;
the design https://claude.ai/artifact/J469Dej9vEuZqoPGHdf8qW, 「同時に編集したとき」):
the settings file's `dashboardEditing` (TBL_DASHBOARD_EDITING), one row per
window that edits a dashboard.

* The page says it is editing when it starts and each minute after (SEEN_AT),
  and that it no longer is when it saves, stops or closes: the row goes. A row
  not said again for ALIVE_MS (a PC put to sleep, the browser ended) is of
  nobody; one older than DROP_MS goes with the next word of anyone.
* A window has its own id (EDITING_ID, the page's), so that a person's second
  window is told of too: what it saves is another's version all the same.
* It stops nobody: two may edit at once, and the later save is put together
  with the earlier one by the page (mikage-analysis src/dash/merge.ts).

Plain Python: core/dashboards.py answers the page with it.
"""
from __future__ import annotations

from typing import Any, Optional

from .dashboard_text import SideTable, same_user, text_of, time_of
from .edit_stamp import now_ms
from .esri import EsriError, quote
from .setting import setting
from .sources import EsriSource, esri_source_of

#: The attributes of TBL_DASHBOARD_EDITING by role.
DEFAULT_EDITING_FIELDS = {"id": "EDITING_ID", "dashboard": "DASHBOARD_ID", "user": "EDIT_USER", "since": "STARTED_AT", "seen": "SEEN_AT"}
#: The roles the table must have.
NEEDED = ("id", "dashboard", "user", "seen")
#: The head of a window's id.
ID_HEAD = "DE-"
#: How long a window is taken to be editing after it said so (the page says it each minute), and when its row is dropped.
ALIVE_MS, DROP_MS = 3 * 60_000, 24 * 3600_000


def editing_settings_of(value: Any, problems: list[str]) -> Optional[EsriSource]:
    """`dashboardEditing`: the table of who is editing the dashboards (URL or `{ "url", "fields", "where" }`)."""
    return esri_source_of(value, "dashboardEditing", DEFAULT_EDITING_FIELDS, problems, editable=True)


class DashboardEditingKeys:
    #: `dashboardEditing`: who is editing the dashboards now (core/dashboard_editing.py); None: the page does not tell.
    dashboard_editing: Optional[EsriSource] = setting("dashboardEditing", editing_settings_of)


class Editing:
    """The windows that edit one dashboard, for `user`."""

    def __init__(self, client: Any, source: EsriSource, dashboard_id: str, user: str = ""):
        self.table = SideTable(client, source, NEEDED, "編集中の人")
        self.dashboard_id, self.user = dashboard_id, user.strip()

    def _rows(self) -> list[tuple[int, dict[str, Any]]]:
        return self.table.rows(f"{self.table.source.fields['dashboard']} = {quote(self.dashboard_id)}")

    def tell(self, window: str, now: Optional[int] = None) -> list[dict[str, Any]]:
        """`window` is editing: kept, and the others who are, as the page reads them (one per person, the earliest first)."""
        now = now_ms() if now is None else now
        rows = self._rows()
        own = [oid for oid, r in rows if text_of(r.get("id")) == window]
        if own:
            self.table.edit(updates=[self.table.attributes({"seen": now}, own[0])])
        else:
            self.table.edit(adds=[self.table.attributes({"id": window, "dashboard": self.dashboard_id, "user": self.user, "since": now, "seen": now})])
        old = own[1:] + [oid for oid, r in rows if oid not in own and (time_of(r.get("seen")) or 0) < now - DROP_MS]
        self._drop(old)
        out: dict[str, dict[str, Any]] = {}
        for oid, r in rows:
            name, seen = text_of(r.get("user")), time_of(r.get("seen")) or 0
            if oid in own or not name or seen < now - ALIVE_MS:
                continue
            since = time_of(r.get("since")) or seen
            had = out.get(name.upper())
            if had is None or since < had["since"]:
                out[name.upper()] = {"user": name, "mine": same_user(name, self.user), "since": since}
        return sorted(out.values(), key=lambda e: e["since"])

    def stop(self, window: str) -> None:
        """`window` no longer edits."""
        self._drop([oid for oid, r in self._rows() if text_of(r.get("id")) == window])

    def clear(self) -> None:
        """Nobody does (the dashboard was deleted)."""
        self._drop([oid for oid, _r in self._rows()])

    def _drop(self, oids: list[int]) -> None:
        """
        Drops rows. One that is gone by now is as wished: a window may say twice
        at once that it no longer edits, and two windows drop the same old rows.
        """
        if not oids:
            return
        try:
            self.table.edit(deletes=oids)
        except EsriError as error:
            if error.code != "E305":
                raise
            left = [oid for oid, _r in self._rows() if oid in oids]
            if len(left) == len(oids):
                raise
            if left:
                # (A server that took none of them for the one that was gone.)
                self.table.edit(deletes=left)


__all__ = ["ALIVE_MS", "DEFAULT_EDITING_FIELDS", "DROP_MS", "Editing", "ID_HEAD", "editing_settings_of"]
