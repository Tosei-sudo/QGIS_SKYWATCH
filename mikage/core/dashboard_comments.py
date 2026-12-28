"""
コメント on 統合データ分析's dashboards (tsudo 2026-12-23, card 「4つとも作る」;
the design https://claude.ai/artifact/WAVwVmzPUk1MY5Vfufnws9): the settings
file's `dashboardComments` (TBL_DASHBOARD_COMMENT), one row per comment.

* A comment is on a panel (PANEL_ID, and its title of then: the panel may be
  gone later) or on the whole screen (no PANEL_ID). A reply (PARENT_ID) is of
  the thread's first comment; 対応済み (RESOLVED_AT, RESOLVED_USER) is the
  thread's, kept on its first comment.
* Whoever can open the dashboard writes, replies and marks 対応済み. A comment is
  deleted by who wrote it or by the dashboard's owner. A first comment goes
  with its thread: its writer cannot delete it once others have replied (their
  words would go too), the owner can.
* VIEW_STATE: what the writer was looking at (period, 共通の条件, selections: JSON
  the page writes and reads, 「この表示にする」). No business rows.
* The words are plain text: `<` and `>` are written full width, as a title's
  (ArcGIS refuses what looks like HTML; core/dashboard_text.py).
* The page names a comment itself (`newId`), so that sending it again after a
  lost answer does not add it twice.

Plain Python: core/dashboards.py answers the page with it.
"""
from __future__ import annotations

from typing import Any, Optional

from .dashboard_text import (
    DashboardError, SideTable, asked_id, clean_id, layout_text, new_id, object_of, plain_text, same_user, text_of, time_of, write_twice,
)
from .edit_stamp import now_ms
from .esri import EsriError, quote
from .setting import setting
from .sources import EsriSource, esri_source_of

#: The attributes of TBL_DASHBOARD_COMMENT by role.
DEFAULT_COMMENT_FIELDS = {
    "id": "COMMENT_ID", "dashboard": "DASHBOARD_ID", "panel": "PANEL_ID", "panelTitle": "PANEL_TITLE", "parent": "PARENT_ID", "body": "BODY",
    "state": "VIEW_STATE", "author": "AUTHOR_USER", "at": "COMMENTED_AT", "doneBy": "RESOLVED_USER", "doneAt": "RESOLVED_AT",
}
#: The roles the table must have.
NEEDED = ("id", "dashboard", "panel", "parent", "body", "author", "at", "doneAt")
#: The head of a comment's id.
ID_HEAD = "DC-"
#: The most of a comment, of what was looked at (JSON), and of the comments of one dashboard.
BODY_MAX, STATE_MAX, LIMIT = 2000, 20000, 5000


def comments_settings_of(value: Any, problems: list[str]) -> Optional[EsriSource]:
    """`dashboardComments`: the table of the dashboards' comments (URL or `{ "url", "fields", "where" }`)."""
    return esri_source_of(value, "dashboardComments", DEFAULT_COMMENT_FIELDS, problems, editable=True)


class DashboardCommentKeys:
    #: `dashboardComments`: the dashboards' コメント (core/dashboard_comments.py); None: the page has no button for it.
    dashboard_comments: Optional[EsriSource] = setting("dashboardComments", comments_settings_of)


class Comments:
    """The comments of one dashboard, for `user` (`owner`: whether the dashboard is theirs)."""

    def __init__(self, client: Any, source: EsriSource, dashboard_id: str, user: str, owner: bool = False, refresh: bool = False):
        self.table = SideTable(client, source, NEEDED, "コメント", refresh)
        self.dashboard_id, self.user, self.owner = dashboard_id, user.strip(), owner

    def _rows(self, roles: Optional[list[str]] = None) -> list[tuple[int, dict[str, Any]]]:
        return self.table.rows(f"{self.table.source.fields['dashboard']} = {quote(self.dashboard_id)}", roles, LIMIT)

    def listed(self) -> list[dict[str, Any]]:
        """As the page reads them, oldest first."""
        out, seen = [], set()
        for _oid, r in self._rows():
            comment_id = text_of(r.get("id"))
            if not comment_id or comment_id in seen:
                continue
            seen.add(comment_id)
            author = text_of(r.get("author"))
            mine = same_user(author, self.user)
            out.append({
                "id": comment_id, "panel": text_of(r.get("panel")), "panelTitle": text_of(r.get("panelTitle")), "parent": text_of(r.get("parent")),
                "body": text_of(r.get("body")), "state": object_of(r.get("state")), "author": author, "mine": mine, "at": time_of(r.get("at")),
                "doneBy": text_of(r.get("doneBy")), "doneAt": time_of(r.get("doneAt")), "canDelete": mine or self.owner,
            })
        return sorted(out, key=lambda c: c["at"] or 0)

    def _writer(self) -> str:
        if not self.user:
            raise EsriError(code="E205")
        return self.user

    def _found(self, comment_id: Any, rows: list[tuple[int, dict[str, Any]]]) -> tuple[int, dict[str, Any]]:
        comment_id = clean_id(comment_id)
        found = next(((oid, r) for oid, r in rows if comment_id and text_of(r.get("id")) == comment_id), None)
        if found is None:
            raise DashboardError("コメントなし（削除済み）")
        return found

    def add(self, body: dict[str, Any]) -> None:
        """Adds {newId, body, panel?, panelTitle?, parent?, state?}; one added already (its answer lost) is left as it is."""
        user = self._writer()
        text = text_of(body.get("body"))
        if not text:
            raise DashboardError("コメントを入力")
        room = self.table.room("body", BODY_MAX)
        if len(text) > room:
            raise DashboardError(f"コメントが長すぎ（{len(text):,} 文字。{room:,} 文字まで）")
        rows = self._rows(["id", "panel", "panelTitle", "parent", "author"])
        comment_id = asked_id(body.get("newId"), ID_HEAD)
        taken = next((r for _oid, r in rows if comment_id and text_of(r.get("id")) == comment_id), None)
        if taken is not None and same_user(text_of(taken.get("author")), user):
            return
        values: dict[str, Any] = {"id": comment_id if comment_id and taken is None else new_id(ID_HEAD), "dashboard": self.dashboard_id,
                                  "author": user, "at": now_ms()}
        panel, title = clean_id(body.get("panel")), " ".join(text_of(body.get("panelTitle")).split())[:255]
        if body.get("parent"):
            # A reply is of the thread's first comment, on its panel.
            _oid, first = self._found(body.get("parent"), rows)
            if text_of(first.get("parent")):
                _oid, first = self._found(first.get("parent"), rows)
            values["parent"] = text_of(first.get("id"))
            panel, title = text_of(first.get("panel")), text_of(first.get("panelTitle"))
        state = body.get("state") if isinstance(body.get("state"), dict) and body.get("state") else None

        def write(strict: bool) -> None:
            kept = layout_text(state, strict) if state else ""
            self.table.edit(adds=[self.table.attributes({
                **values, "panel": panel or None, "panelTitle": plain_text(title, strict) or None, "body": plain_text(text, strict),
                # (More than the table takes: the comment without what was looked at.)
                "state": kept if kept and len(kept) <= self.table.room("state", STATE_MAX) else None,
            })])

        write_twice(write)

    def resolve(self, comment_id: Any, done: bool) -> None:
        """「対応済みにする」 on a thread's first comment, or takes it back."""
        user = self._writer()
        oid, row = self._found(comment_id, self._rows(["id", "parent", "doneAt"]))
        if text_of(row.get("parent")):
            raise DashboardError("対応済みは、返信ではなく最初のコメントに")
        if (time_of(row.get("doneAt")) is not None) != done:
            self.table.edit(updates=[self.table.attributes({"doneAt": now_ms() if done else None, "doneBy": user if done else None}, oid)])

    def delete(self, comment_id: Any) -> None:
        """Deletes a comment (a first one with its thread). Gone already: nothing to do."""
        user, comment_id = self._writer(), clean_id(comment_id)
        rows = self._rows(["id", "parent", "author"])
        gone = [(oid, r) for oid, r in rows if comment_id and text_of(r.get("id")) == comment_id]
        if not gone:
            return
        author = text_of(gone[0][1].get("author"))
        if not self.owner:
            if not same_user(author, user):
                raise DashboardError(f"書いた人（{author}）とダッシュボードの作成者以外は削除不可")
            if any(text_of(r.get("parent")) == comment_id and not same_user(text_of(r.get("author")), user) for _oid, r in rows):
                raise DashboardError("ほかの人の返信があるため削除不可。「対応済みにする」で閉じる（ダッシュボードの作成者は削除可）")
        self.table.edit(deletes=[oid for oid, r in rows if comment_id in (text_of(r.get("id")), text_of(r.get("parent")))])

    def clear(self) -> None:
        """Deletes them all (the dashboard was deleted)."""
        oids = [oid for oid, _r in self.table.rows(f"{self.table.source.fields['dashboard']} = {quote(self.dashboard_id)}", ["id"], 1_000_000)]
        if oids:
            self.table.edit(deletes=oids)


__all__ = ["BODY_MAX", "Comments", "DEFAULT_COMMENT_FIELDS", "ID_HEAD", "comments_settings_of"]
