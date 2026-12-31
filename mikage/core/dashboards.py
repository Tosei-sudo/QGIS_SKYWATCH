"""
ダッシュボード (tsudo 2026-12-17, card 「この設計で作る」): the 統合データ分析 page
(Tosei-sudo/mikage-analysis) lays charts, maps, tables, numbers and texts out
on one screen; MIKAGE keeps each dashboard as one row of the settings file's
`dashboards` (TBL_DASHBOARD) and opens it by a link everyone can use
(`http://127.0.0.1:<analysisPort>/dashboard/<ID>`, core/analysis_server.py).

* The row holds the layout only (LAYOUT: JSON the page writes and reads: the
  panels' places, queries and looks). No business rows: whoever opens it
  reads them again with their own sign-in.
* The person who made it (OWNER_USER, compared in capitals as Windows user
  names are) and those they shared it with as 「編集できる」 (SHARED_WITH: teams
  and people, core/dashboard_sharing.py, 2026-12-23) save it; the others copy
  it (the page saves the copy as a new one of theirs). The 作成者 alone changes
  with whom it is shared, hands it over (someone with the 担当 「管理者」 too:
  its 作成者 may have left) and deletes it.
* SHARED 1: in everyone's list; 0: in its owner's only (anyone with the link
  still opens it).
* REVISION counts the saves: a save of a dashboard someone saved since it was
  read is refused (E301), so nobody overwrites another window's work.
* The page asks MIKAGE (`mikage/dashboards/…`); MIKAGE writes with its own
  client. The page itself still sends the servers nothing but `query`.
* 「MIKAGE の地図で見る」 (第 3 弾, 2026-12-19): POST `/show` {title, shapes: [WKT…]}
  hands a panel's records' shapes to QGIS's map (the plugin's environment
  only: ui/dashboard_map.py, as layers of 「受け取った図形」).
* ArcGIS refuses a text it takes for HTML (「信頼できない HTML コンテンツ」,
  the service's xssPreventionInfo), and a layout is full of `<` (SQL, 式, the
  colours' rules): it is written without one (layout_text, tsudo 2026-12-23).
* コメント and 変更履歴 (tsudo 2026-12-23, card 「4つとも作る」) are in two tables
  beside it, the settings file's `dashboardComments` and `dashboardRevisions`
  (core/dashboard_comments.py, core/dashboard_revisions.py): without one the
  page has no button for it. Everyone who can open a dashboard comments on it;
  each save leaves its version. Both go when the dashboard is deleted.
* 同時に編集したとき (tsudo 2026-12-23, card 「全部作る」): while a page edits a
  dashboard it asks each minute who else does (`dashboardEditing`,
  core/dashboard_editing.py) and which version there is now. After an E301 the
  page reads the newer version, puts the two together and saves on top of it.
* 共通の指標 (tsudo 2026-12-23, card 「2 つとも作る」): what 「撮像率」 means, once for
  every dashboard, in the settings file's `dashboardMetrics`
  (core/dashboard_metrics.py). A dashboard keeps its reference and a copy; the
  page reads the definitions as it opens one.
* 影響範囲 (tsudo 2026-12-23, card 「2 つとも作る」): the page tries every
  dashboard's queries on empty tables without a column, to say what a change
  of it breaks; GET `/layouts` gives them all with their layouts. Another
  person's own (SHARED 0) comes with its owner alone (`hidden`: no title).
* 承認してから公開 (tsudo 2026-12-23, core/dashboard_review.py): a dashboard may
  have a 確認用, a row of its own (id `DR-…`) that saves go to until somebody
  else approves it. It comes with its dashboard (`draft`), never by itself.

Plain Python (the plugin and `python3 -m mikage.core.analysis_server` give the
environment: the table, a client, the user name).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Optional, Protocol, Sequence

from . import page_audit
from .dashboard_comments import Comments
from .dashboard_editing import ID_HEAD as WINDOW_HEAD, Editing
from .dashboard_metrics import FEATURE as METRICS_FEATURE, Metrics
from .dashboard_review import (
    ALONE, DRAFT_ID, NOT_ASKED, NO_DRAFT, REVIEW, ROLES, Asked, approver, asked_of, draft_id, mode_of, note_of, original_id,
)
from .dashboard_revisions import BEFORE, MISSED, Revisions
from .dashboard_sharing import EDIT, NAME_MAX, OWNER, Member, Viewer, asked_members, handed_over, members_of, members_text, teams_of
from .dashboard_text import (
    DashboardError, SideTable, asked_id, clean_id, layout_text, new_id, number_of, of_html, plain_text, same_user, text_of, time_of, write_twice,
)
from .edit_stamp import now_ms
from .errors import Coded
from .esri import ConflictError, EsriError, fit_value, quote, too_long
from .link_shapes import MAX_SHAPES
from .setting import setting
from .sources import EsriSource, esri_source_of

#: The attributes of TBL_DASHBOARD by role.
DEFAULT_DASHBOARD_FIELDS = {
    "id": "DASHBOARD_ID", "title": "TITLE", "description": "DESCRIPTION", "layout": "LAYOUT",
    "owner": "OWNER_USER", "shared": "SHARED", "revision": "REVISION", "members": "SHARED_WITH",
    "mode": "PUBLISH_MODE", "askedBy": "ASKED_BY", "askedAt": "ASKED_AT", "returnedBy": "RETURNED_BY", "returnedAt": "RETURNED_AT", "note": "REVIEW_NOTE",
}
#: The roles a table must have (the others are left out when it lacks them).
NEEDED = ("id", "title", "layout", "owner")
#: What the page writes in LAYOUT (mikage-analysis src/dash/model.ts).
LAYOUT_FORMAT = "mikage-dashboard"
#: One with a 表示の上限 (機密区分, 2026-12-25): another name, so that a page and a MIKAGE from before it, which would show
#: everything, do not open it.
CAPPED_FORMAT = "mikage-dashboard-capped"
#: The most dashboards listed.
LIMIT = 5000
#: The dashboards read at once with their layouts (a layout is up to some 100 KB).
LAYOUT_PAGE = 100
#: The most of a title and a description (the table's own length when shorter).
TITLE_MAX, DESCRIPTION_MAX = 255, 1000
#: The most shapes 「MIKAGE の地図で見る」 takes at once (as many as 「受け取った図形」 shows: the page sends the first ones).
SHOW_MAX = MAX_SHAPES
#: Where QGIS's map is not at hand (`python3 -m mikage.core.analysis_server`).
NO_MAP = "MIKAGE の地図での表示は、MIKAGE（QGIS）から開いたときのみ可能"
#: The feature (core/roles.FEATURES) of handing over somebody else's dashboard.
HAND_OVER = "dashboards.owner"


def dashboards_settings_of(value: Any, problems: list[str]) -> Optional[EsriSource]:
    """`dashboards`: the table of the dashboards (URL or `{ "url", "fields", "where" }`)."""
    return esri_source_of(value, "dashboards", DEFAULT_DASHBOARD_FIELDS, problems, editable=True)


class DashboardKeys:
    #: `dashboards`: the table of 統合データ分析's dashboards (TBL_DASHBOARD, core/dashboards.py); None: no dashboards.
    dashboards: Optional[EsriSource] = setting("dashboards", dashboards_settings_of)


@dataclass(frozen=True)
class Dashboard:
    """A row of the table (`layout` only when read whole)."""
    id: str
    title: str
    description: str = ""
    owner: str = ""
    shared: bool = True
    revision: int = 0
    updated: Optional[int] = None
    layout: Optional[dict] = None
    members: tuple[Member, ...] = ()
    #: Who changed the row last (the edit tracking's; "" without).
    updated_by: str = ""
    #: 公開の仕方 (dashboard_review.REVIEW, or "": a save is what everyone sees), and of a 確認用 its 申請.
    mode: str = ""
    asked: Asked = Asked()

    def value(self, viewer: Viewer, draft: Optional["Dashboard"] = None) -> dict[str, Any]:
        """
        As the page reads it (`role`: what the viewer may do with it). `draft`:
        its 確認用, told to those who may edit it.
        """
        role = viewer.role(self.owner, self.members)
        out: dict[str, Any] = {"id": self.id, "title": self.title, "description": self.description, "owner": self.owner,
               "shared": self.shared, "revision": self.revision, "updated": self.updated, "updatedBy": self.updated_by,
               "mine": role == OWNER, "role": role, "members": [m.value() for m in self.members],
               "publishing": "review" if self.mode == REVIEW else ""}
        if draft is not None and role in (OWNER, EDIT):
            out["draft"] = {"id": draft.id, "revision": draft.revision, "updated": draft.updated, "updatedBy": draft.updated_by, "asked": draft.asked.value()}
        if self.layout is not None:
            out["layout"] = self.layout
        return out

    def value_of_draft(self, viewer: Viewer, original: "Dashboard") -> dict[str, Any]:
        """A 確認用 as the page reads it: its own contents, whose it is and who may do what as its dashboard's."""
        out = replace(self, owner=original.owner, members=original.members, shared=original.shared, mode=original.mode).value(viewer)
        return {**out, "draftOf": original.id, "published": original.revision, "asked": self.asked.value()}


def version_of(d: Dashboard, number: int, user: str, changes: str, approved: str = "") -> dict[str, Any]:
    """A dashboard as 変更履歴 keeps it (`user`: who saved it, `approved`: 承認した人)."""
    return {"revision": number, "title": d.title, "description": d.description, "layout": d.layout or {}, "user": user, "changes": changes,
            "approved": approved}


@dataclass
class _Past:
    """変更履歴 around one save, which it never stops (`history` None: no such table, or it could not be read: `why`)."""
    numbered: bool
    history: Optional[Revisions] = None
    had: list[tuple[int, int]] = field(default_factory=list)
    kept: list[dict[str, Any]] = field(default_factory=list)
    why: str = ""

    def keep(self, saved: Dashboard, user: str, changes: str, approved: str = "") -> str:
        """Leaves the version just saved; what to tell the person when it cannot be kept ("": it is)."""
        if self.history is not None:
            number = saved.revision if self.numbered else (self.had[0][0] if self.had else len(self.kept)) + 1
            try:
                self.history.keep(self.had, [*self.kept, version_of(saved, number, user, changes, approved)])
            except (Coded, DashboardError) as error:
                self.why = str(error)
        return f"変更履歴の記録に失敗: {self.why}" if self.why else ""


class DashboardEnv(Protocol):
    def source(self) -> tuple[Optional[EsriSource], str]: ...  # the table, or None and why
    def client(self) -> Any: ...  # an EsriClient (MIKAGE's sign-in)
    def user(self) -> str: ...  # the person's user name (editTracking's)
    # Optional: `comments()`, `revisions()`, `editing()` → the tables of コメント, 変更履歴 and 編集中の人 (EsriSource, or None: none of them).
    # Optional: `teams()` → the names of the person's teams, those above them too (core/request/groups.user_teams; none without).
    # Optional: `metrics()` → the table of 共通の指標 (as those), `allows(feature)` → whether the person's roles (担当) have it.
    # Optional: `show_on_map(title, wkts)` → {message, shown} (the plugin's: ui/dashboard_map.py; raises DashboardError).


def _named(body: dict) -> tuple[str, str]:
    """The title and the description a save sends, as the table keeps them; too long ones are said, never cut without a word."""
    title, description = plain_text(text_of(body.get("title"))), plain_text(text_of(body.get("description")))
    if not title:
        raise DashboardError("題名を入力")
    long = too_long({"title": ("題", title), "description": ("説明", description)}, {"title": TITLE_MAX, "description": DESCRIPTION_MAX})
    if long:
        raise DashboardError(long)
    return title, description


class Dashboards:
    """
    The page's `mikage/dashboards/…` (core/analysis_server.py): GET `/list`,
    GET `/layouts` (影響範囲), GET `/one?id=`, POST `/save` {id? or newId?, title, description, shared,
    layout, revision, changes?}, POST `/delete` {id, revision}, POST `/show` {title, shapes};
    共有: POST `/share` {id, members: [{kind, name, role}], shared}, POST `/owner` {id, owner}
    (each answers the dashboard without its layout; neither counts as a save);
    承認してから公開: POST `/mode` {id, publishing: "review" | ""} (as `/share`), and of a 確認用 POST
    `/ask` {id, revision, note?}, `/unask` {id}, `/return` {id, revision, note}, `/publish` {id,
    revision, published, changes?, alone?} (each {id}: its dashboard's or its own), POST `/restore`
    {id, revision, version, changes?} (an older published version, at once);
    コメント: GET `/comments?id=`, POST `/comment` {dashboard, newId, body, panel?, panelTitle?,
    parent?, state?}, POST `/comment-done` {dashboard, id, done}, POST `/comment-delete`
    {dashboard, id} (each answers the dashboard's comments as they are now); 変更履歴: GET
    `/revisions?id=`, GET `/revision?id=&revision=`; 今の版: GET `/version?id=`; 編集中の人: POST
    `/editing` {dashboard, window, on}; 共通の指標: GET `/metrics`, GET
    `/metric-history?id=`, POST `/metric-save` {items} (answers as `/metrics`). Answers (status, JSON value).
    """

    def __init__(self, env: DashboardEnv):
        self.env = env

    # ---- the requests -------------------------------------------------------------------------------

    def handle(self, method: str, path: str, query: dict[str, list[str]], body: Any) -> tuple[int, Any]:
        routes: dict[tuple[str, str], Callable[[], Any]] = {
            ("GET", "/list"): self.listed,
            ("GET", "/layouts"): self.layouts,
            ("GET", "/one"): lambda: self.one((query.get("id") or [""])[0]),
            ("POST", "/save"): lambda: self.save(body),
            ("POST", "/delete"): lambda: self.delete(body),
            ("POST", "/share"): lambda: self.share(body),
            ("POST", "/owner"): lambda: self.hand_over(body),
            ("POST", "/mode"): lambda: self.publish_how(body),
            ("POST", "/ask"): lambda: self.ask(body),
            ("POST", "/unask"): lambda: self.unask(body),
            ("POST", "/return"): lambda: self.send_back(body),
            ("POST", "/publish"): lambda: self.publish(body),
            ("POST", "/restore"): lambda: self.restore(body),
            ("POST", "/show"): lambda: self.show(body),
            ("GET", "/comments"): lambda: self.comments((query.get("id") or [""])[0]),
            ("POST", "/comment"): lambda: self.comments(self._of(body), lambda c: c.add(body), True),
            ("POST", "/comment-done"): lambda: self.comments(self._of(body), lambda c: c.resolve(body.get("id"), body.get("done") is not False)),
            ("POST", "/comment-delete"): lambda: self.comments(self._of(body), lambda c: c.delete(body.get("id"))),
            ("GET", "/version"): lambda: self.version((query.get("id") or [""])[0]),
            ("POST", "/editing"): lambda: self.editing(body),
            ("GET", "/revisions"): lambda: {"items": self._revisions((query.get("id") or [""])[0]).listed()},
            ("GET", "/metrics"): lambda: self._metrics().listed(),
            ("GET", "/metric-history"): lambda: self._metrics().history((query.get("id") or [""])[0]),
            ("POST", "/metric-save"): lambda: self._save_metrics(body),
            ("GET", "/revision"): lambda: {"item": self._revisions((query.get("id") or [""])[0]).one((query.get("revision") or [""])[0])},
        }
        work = routes.get((method, path))
        if work is None:
            return 404, {"error": {"code": 404, "message": "ない"}}
        try:
            return 200, work()
        except DashboardError as error:
            page_audit.refused("/mikage/dashboards" + path, error)
            return 400, {"error": {"code": 400, "message": str(error)}}

    def show(self, body: Any) -> dict[str, Any]:
        """「MIKAGE の地図で見る」: a panel's records' shapes (WKT in WGS 84) on QGIS's map."""
        show = getattr(self.env, "show_on_map", None)
        if not callable(show):
            raise DashboardError(NO_MAP)
        if not isinstance(body, dict):
            raise DashboardError("送信形式が不正（JSON のオブジェクトで指定）")
        shapes = body.get("shapes")
        if not isinstance(shapes, list) or not all(isinstance(s, str) for s in shapes):
            raise DashboardError("送信形式が不正（shapes は WKT の文字列の配列で指定）")
        shapes = [s for s in shapes if s.strip()]
        if not shapes:
            raise DashboardError("位置のある記録なし")
        if len(shapes) > SHOW_MAX:
            raise DashboardError(f"図形が多すぎ（一度に {SHOW_MAX:,} 個まで）")
        title = " ".join(text_of(body.get("title")).split())[:100] or "ダッシュボード"
        return show(title, shapes)

    # ---- コメント・変更履歴 ---------------------------------------------------------------------------

    def _beside(self, name: str) -> Optional[EsriSource]:
        """The table of `comments` or `revisions` (None: the settings file has none)."""
        get = getattr(self.env, name, None)
        return get() if callable(get) else None

    @staticmethod
    def _of(body: Any) -> Any:
        if not isinstance(body, dict):
            raise DashboardError("送信形式が不正（JSON のオブジェクトで指定）")
        return body.get("dashboard")

    def comments(self, dashboard_id: Any, change: Optional[Callable[[Comments], None]] = None, refresh: bool = False) -> dict[str, Any]:
        """The dashboard's comments as they are (after `change`)."""
        table = self._beside("comments")
        if table is None:
            raise DashboardError("設定ファイルに dashboardComments（ダッシュボードのコメントの表）なし。管理者に連絡")
        # Said on the 確認用, it is about the dashboard: it stays when the 確認用 is published and gone.
        found, client, user = self._known(original_id(clean_id(dashboard_id)) or dashboard_id)
        comments = Comments(client, table, found.id, user, same_user(found.owner, user), refresh)
        if change is not None:
            change(comments)
        return {"items": comments.listed()}

    def version(self, dashboard_id: Any) -> dict[str, Any]:
        """Which version of a dashboard there is now (no layout: cheap enough to ask each minute). `gone`: it was deleted."""
        source, client = self._source(), self.env.client()
        wanted = clean_id(dashboard_id)
        _oid_, found = self._by_id(client, source, self._info(client, source), wanted, whole=False) if wanted else (None, None)
        if found is None:
            of = original_id(wanted)
            # (Its 確認用 is not there, or not there any more; one may begin it, and two at once hear of each other.)
            return {"revision": 0} if of and self._by_id(client, source, self._info(client, source), of, whole=False)[1] else {"gone": True}
        out = {"revision": found.revision, "updated": found.updated, "updatedBy": found.updated_by}
        # (A 申請 of a 確認用, and its 差し戻し, are not a version of it.)
        return {**out, "asked": found.asked.value()} if original_id(found.id) else out

    def editing(self, body: Any) -> dict[str, Any]:
        """
        A page's window edits a dashboard (`on` false: no longer): the others who
        do (none without the table), and the version there is now, so that the
        page can say someone saved meanwhile. `gone`: the dashboard was deleted.
        """
        dashboard_id, window = clean_id(self._of(body)), asked_id(body.get("window"), WINDOW_HEAD)
        if not dashboard_id or not window:
            raise DashboardError("送信形式が不正（dashboard と window の ID）")
        table, user = self._beside("editing"), self.env.user().strip()
        if body.get("on") is False:
            if table is not None:
                Editing(self.env.client(), table, dashboard_id, user).stop(window)
            return {"editors": []}
        out = {"editors": [], **self.version(dashboard_id)}
        if table is not None and user and not out.get("gone"):
            try:
                out["editors"] = Editing(self.env.client(), table, dashboard_id, user).tell(window)
            except (Coded, DashboardError) as error:
                # (The version is told even so.)
                out["note"] = str(error)
        return out

    def _revisions(self, dashboard_id: Any) -> Revisions:
        table = self._beside("revisions")
        if table is None:
            raise DashboardError("設定ファイルに dashboardRevisions（ダッシュボードの変更履歴の表）なし。管理者に連絡")
        found, client, _user = self._known(dashboard_id)
        return Revisions(client, table, found.id)

    def _metrics(self, refresh: bool = False) -> Metrics:
        table = self._beside("metrics")
        if table is None:
            raise DashboardError("設定ファイルに dashboardMetrics（ダッシュボードの共通の指標の表）なし。管理者に連絡")
        allows = getattr(self.env, "allows", None)
        return Metrics(self.env.client(), table, self.env.user(), callable(allows) and bool(allows(METRICS_FEATURE)), refresh)

    def _save_metrics(self, body: Any) -> dict[str, Any]:
        metrics = self._metrics(refresh=True)
        metrics.save(body)
        return metrics.listed()

    def _known(self, dashboard_id: Any) -> tuple[Dashboard, Any, str]:
        """The dashboard of an id the page sent (no layout), the client and the user."""
        dashboard_id = clean_id(dashboard_id)
        if not dashboard_id:
            raise DashboardError("ダッシュボードの ID が不正")
        source = self._source()
        client = self.env.client()
        _oid_, found = self._by_id(client, source, self._info(client, source), dashboard_id, whole=False)
        if found is None:
            raise DashboardError(f"ダッシュボード {dashboard_id} なし（削除済みか、ID の誤り）")
        return found, client, self.env.user().strip()

    # ---- the table ----------------------------------------------------------------------------------

    def _source(self) -> EsriSource:
        source, why = self.env.source()
        if source is None:
            raise DashboardError(why or "設定ファイルに dashboards（ダッシュボードの表）なし。管理者に連絡")
        return source

    def _info(self, client, source: EsriSource, refresh: bool = False):
        info = client.layer(source.url, refresh=refresh)
        missing = [source.fields[k] for k in NEEDED if source.fields.get(k) not in info.field_types]
        if missing:
            raise EsriError(f"ダッシュボードの表に必要な項目なし（管理者に連絡: {'・'.join(missing)}）", code="E704")
        return info

    @staticmethod
    def _has(source: EsriSource, info, role: str) -> bool:
        return source.fields.get(role) in info.field_types

    def _where(self, source: EsriSource, more: str = "") -> str:
        parts = [p for p in (source.where, more) if p]
        return " AND ".join(f"({p})" for p in parts) if parts else "1=1"

    def _row(self, a: dict, source: EsriSource, info, whole: bool, teams=None) -> Dashboard:
        f = source.fields
        upper = {str(k).upper(): v for k, v in a.items()}

        def get(role: str) -> Any:
            return upper.get(f[role].upper()) if self._has(source, info, role) else None

        layout = None
        if whole:
            try:
                value = json.loads(text_of(get("layout")) or "{}")
            except ValueError:
                value = None
            layout = value if isinstance(value, dict) else {}
        from .edit_stamp import tracked_fields

        stamps = tracked_fields(info.field_types)
        updated, updated_by = (upper.get(stamps[role][0].upper()) if role in stamps else None for role in ("updatedAt", "updatedBy"))
        shared = get("shared")
        return Dashboard(id=text_of(get("id")), title=text_of(get("title")) or "（無題）", description=text_of(get("description")),
                         owner=text_of(get("owner")), shared=shared is None or number_of(shared) != 0,
                         revision=number_of(get("revision")), updated=time_of(updated), layout=layout, members=members_of(get("members"), teams),
                         updated_by=text_of(updated_by), mode=text_of(get("mode")).upper(), asked=asked_of(get))

    def _read(self, client, source: EsriSource, info, where: str, whole: bool, limit: int = LIMIT) -> list[tuple[Optional[int], Dashboard]]:
        roles = [r for r in DEFAULT_DASHBOARD_FIELDS if self._has(source, info, r) and (whole or r != "layout")]
        from .edit_stamp import tracked_fields

        stamps = tracked_fields(info.field_types)
        names = [info.object_id_field, *(source.fields[r] for r in roles), *(stamps[r][0] for r in ("updatedAt", "updatedBy") if r in stamps)]
        features = client.query_all(source.url, self._where(source, where), out_fields=",".join(names), geometry=False,
                                    page=LAYOUT_PAGE if whole else 2000, limit=limit, cut=True)
        rows = []
        teams = teams_of(client, source) if features and "members" in roles else None
        for feature in features:
            a = feature.get("attributes") or {}
            oid = time_of(next((v for k, v in a.items() if str(k).upper() == info.object_id_field.upper()), None))
            rows.append((oid, self._row(a, source, info, whole, teams)))
        rows.sort(key=lambda r: (r[0] is None, r[0] or 0))
        return rows

    def _by_id(self, client, source: EsriSource, info, dashboard_id: str, whole: bool) -> tuple[Optional[int], Optional[Dashboard]]:
        rows = self._read(client, source, info, f"{source.fields['id']} = {quote(dashboard_id)}", whole, limit=100)
        # Two rows of one id (added twice by hand): the oldest is the dashboard.
        return rows[0] if rows else (None, None)

    def _reviews(self, source: EsriSource, info) -> bool:
        """Whether the table keeps what 承認してから公開 needs."""
        return all(self._has(source, info, r) for r in (*ROLES, "members", "revision"))

    def _draft(self, client, source: EsriSource, info, dashboard_id: str, whole: bool = False) -> tuple[Optional[int], Optional[Dashboard]]:
        """A dashboard's 確認用."""
        name = draft_id(dashboard_id) if self._reviews(source, info) else ""
        return self._by_id(client, source, info, name, whole) if name else (None, None)

    def _original(self, client, source: EsriSource, info, dashboard_id: str) -> tuple[int, Dashboard]:
        """The dashboard of a 確認用."""
        oid, found = self._by_id(client, source, info, dashboard_id, whole=False)
        if found is None or oid is None:
            raise DashboardError(f"確認用の元のダッシュボード {dashboard_id} なし（削除済み）")
        return oid, found

    def _viewer(self) -> Viewer:
        return Viewer(self.env.user(), getattr(self.env, "teams", None))

    def _administers(self) -> bool:
        allows = getattr(self.env, "allows", None)
        return bool(callable(allows) and allows(HAND_OVER))

    # ---- what the page asks -------------------------------------------------------------------------

    def listed(self) -> dict[str, Any]:
        """
        Everyone's shared dashboards, the person's own and those shared with them or their teams, newest first (no
        layouts). `sharing`: whether the table keeps with whom one is shared; `administers`: whether they may hand over
        somebody else's.
        """
        source, why = self.env.source()
        user = self.env.user()
        if source is None:
            return {"ready": False, "why": why or "設定ファイルに dashboards（ダッシュボードの表）なし", "user": user, "items": []}
        client = self.env.client()
        info = self._info(client, source, refresh=True)
        mine = f"UPPER({source.fields['owner']}) = {quote(user.strip().upper())}" if user.strip() else ""
        shared = f"{source.fields['shared']} <> 0" if self._has(source, info, "shared") else ""
        sharing = self._has(source, info, "members")
        given = f"{source.fields['members']} IS NOT NULL" if sharing and mine else ""
        reviews = self._reviews(source, info)
        drafts = f"{source.fields['id']} LIKE '{DRAFT_ID}%'" if reviews else ""
        where = " OR ".join(f"({p})" for p in (shared, mine, given, drafts) if p) if shared else ""
        rows = self._read(client, source, info, where, whole=False)
        viewer = self._viewer()
        beside = {original_id(d.id): d for d in self._each(rows) if original_id(d.id)}
        items = self._each([(oid, d) for oid, d in rows
                            if not original_id(d.id) and (d.shared or not shared or viewer.role(d.owner, d.members))])
        values = [d.value(viewer, beside.get(d.id)) for d in items]
        return {"ready": True, "why": "", "user": user, "items": values, "sharing": sharing, "reviews": reviews, "administers": self._administers(),
                "comments": self._beside("comments") is not None, "revisions": self._beside("revisions") is not None,
                "metrics": self._beside("metrics") is not None,
                **({"note": f"チームに共有されたダッシュボードは表示不可: {viewer.why}"} if viewer.why else {})}

    @staticmethod
    def _each(rows: list[tuple[Optional[int], Dashboard]]) -> list[Dashboard]:
        """The dashboards of the rows, one of an id (the oldest row's), newest first."""
        first: dict[str, Dashboard] = {}
        for _oid_, d in rows:
            if d.id:
                first.setdefault(d.id, d)
        return sorted(first.values(), key=lambda d: -(d.updated or 0))

    def layouts(self) -> dict[str, Any]:
        """
        影響範囲: every dashboard with its layout, newest first. Another person's
        own (not in everyone's list, not shared with the asker) has no title and
        no description (`hidden`): the page counts it under its owner. A 確認用
        is one of them (what breaks there breaks when it is published).
        """
        source = self._source()
        user = self.env.user()
        client = self.env.client()
        info = self._info(client, source, refresh=True)
        viewer = self._viewer()
        items = []
        found = self._each(self._read(client, source, info, "", whole=True))
        by = {d.id: d for d in found}
        for d in found:
            of = original_id(d.id)
            if of and of not in by:
                continue  # Its dashboard was deleted by hand.
            value = d.value_of_draft(viewer, by[of]) if of else d.value(viewer)
            if of:
                value["title"] += "（確認用）"
            if not value["shared"] and not value["role"]:
                value.update(title="", description="", members=[], hidden=True)
            items.append(value)
        return {"user": user, "items": items}

    def one(self, dashboard_id: str) -> dict[str, Any]:
        """A dashboard with its layout (anyone may open one by its id)."""
        dashboard_id = clean_id(dashboard_id)
        if not dashboard_id:
            raise DashboardError("ダッシュボードの ID が不正")
        source = self._source()
        client = self.env.client()
        info = self._info(client, source)
        _oid_, found = self._by_id(client, source, info, dashboard_id, whole=True)
        of, viewer = original_id(dashboard_id), self._viewer()
        if found is None:
            if of:
                raise EsriError(code="E302", detail=NO_DRAFT)
            raise DashboardError(f"ダッシュボード {dashboard_id} なし（削除済みか、ID の誤り）")
        if of:
            return {"item": found.value_of_draft(viewer, self._original(client, source, info, of)[1])}
        # Its 確認用 is read only for one who may edit it (a request less for everybody else).
        editor = found.mode == REVIEW and viewer.role(found.owner, found.members) in (OWNER, EDIT)
        return {"item": found.value(viewer, self._draft(client, source, info, found.id)[1] if editor else None)}

    def save(self, body: Any) -> dict[str, Any]:
        """
        Adds a dashboard (no `id`) or changes one the person may edit; the saved
        row as the page reads it. A dashboard saved by another window since
        `revision` was read is not overwritten (E301).

        The page names a new one itself (`newId`) and keeps the name until it is
        told of the save: when the answer was lost (a slow server, E102) and the
        person presses 「保存」 again, the row the first press added is changed,
        not added a second time (tsudo 2026-12-22 「重複して新規作成」).

        A 確認用 (承認してから公開) is saved the same way by its own id: the first
        save (`revision` 0) adds it.
        """
        if not isinstance(body, dict):
            raise DashboardError("要求は読み込み不可")
        title, description = _named(body)
        layout = body.get("layout")
        if not isinstance(layout, dict) or layout.get("format") not in (LAYOUT_FORMAT, CAPPED_FORMAT):
            raise DashboardError("構成の形式が不正（format が mikage-dashboard 以外）")
        user = self.env.user().strip()
        if not user:
            raise EsriError(code="E205")
        viewer = self._viewer()
        source = self._source()
        client = self.env.client()
        info = self._info(client, source, refresh=True)
        f, types, lengths = source.fields, info.field_types, info.field_lengths
        text = layout_text(layout)
        room = lengths.get(f["layout"])
        if room and len(text) > room:
            raise DashboardError(f"構成が過大（{len(text):,} 文字。表の上限は {room:,} 文字）。パネルか式の削減が必要")

        def fit(role: str, value: Any) -> Any:
            name = f[role]
            if isinstance(value, str) and lengths.get(name):
                value = value[:lengths[name]]
            return fit_value(value, types.get(name))

        values = {"title": title, "layout": text}
        if self._has(source, info, "description"):
            values["description"] = description or None
        if self._has(source, info, "shared"):
            values["shared"] = 0 if body.get("shared") is False else 1
        dashboard_id = clean_id(body.get("id"))
        revision = number_of(body.get("revision"))
        adding = not dashboard_id
        of = original_id(dashboard_id)
        original = self._original(client, source, info, of)[1] if of else None
        if adding:
            named = asked_id(body.get("newId"))
            for dashboard_id in (named or new_id(), *(new_id() for _ in range(4))):
                taken = self._by_id(client, source, info, dashboard_id, whole=False)[1]
                if taken is None:
                    break
                if dashboard_id == named and same_user(taken.owner, user):
                    # An earlier press got through (its answer did not): that row, however often it was pressed.
                    adding, revision = False, taken.revision
                    break
            else:
                raise EsriError(code="E305", detail="ダッシュボードの ID が 5 回重複")
        oid, found = (None, None) if adding else self._by_id(client, source, info, dashboard_id, whole=False)
        if not adding:
            whose = original or found
            if whose is None:
                raise EsriError(code="E302", detail=f"ダッシュボード {dashboard_id}")
            role = viewer.role(whose.owner, whose.members)
            if role not in (OWNER, EDIT):
                if viewer.why:
                    raise DashboardError(f"編集の可否の確認に失敗: {viewer.why}")
                others = "と「編集できる」で共有された人" if self._has(source, info, "members") else ""
                raise DashboardError(f"作成者（{whose.owner}）{others}以外は変更不可。「複製」で自分のダッシュボードとして保存")
            if role != OWNER:
                # Whom it is shown to is the 作成者's to change, not a save's of what the page read before.
                values.pop("shared", None)
            if original is None and whose.mode == REVIEW:
                raise DashboardError("承認してから公開するダッシュボードのため、直接の保存は不可。確認用に保存して公開を申請")
        if original is not None:
            values["shared"] = 0
            if found is None:
                if revision:
                    raise EsriError(code="E302", detail=NO_DRAFT)
                if original.mode != REVIEW:
                    raise DashboardError("公開方法が「承認してから公開」以外のため、確認用は作成不可")
                adding = True
            elif not revision and found.revision == 1 and same_user(found.owner, user):
                revision = 1  # An earlier press got through (its answer did not).
            if found is not None and found.asked.state == "asked":
                values.update(NOT_ASKED)  # What was asked to be published is not this any more.
        if adding or found is None:
            head = {f["id"]: fit("id", dashboard_id), f["owner"]: fit("owner", user)}
            if self._has(source, info, "revision"):
                head[f["revision"]] = 1
        else:
            if self._has(source, info, "revision") and revision != found.revision:
                raise ConflictError()
            head = {info.object_id_field: oid}
            if self._has(source, info, "revision"):
                head[f["revision"]] = found.revision + 1
        past = self._past(client, source, info, dashboard_id, found)

        def write() -> None:
            row = {"attributes": {**head, **{f[k]: fit(k, v) for k, v in values.items()}}}
            result = client.apply_edits(source.url, **{"adds" if adding else "updates": [row]})
            failures = result.failures()
            if failures:
                raise EsriError(code="E305", detail="ダッシュボードの表: " + "、".join(failures[:3]))

        try:
            write()
        except EsriError as error:
            # Refused as HTML even so (nothing was written): once more with every mark escaped.
            strict = layout_text(layout, strict=True)
            if not of_html(error.detail) or (room and len(strict) > room):
                raise
            values["layout"] = strict
            values.update({k: plain_text(v, strict=True) for k, v in values.items() if k in ("title", "description") and v})
            write()
        _oid_, saved = self._by_id(client, source, info, dashboard_id, whole=True)
        if saved is None:
            raise EsriError(code="E305", detail=f"ダッシュボード {dashboard_id} が保存後に見つからない")
        note = past.keep(saved, user, text_of(body.get("changes")))
        return {"item": saved.value(viewer) if original is None else saved.value_of_draft(viewer, original), **({"note": note} if note else {})}

    def _past(self, client, source: EsriSource, info, dashboard_id: str, found: Optional[Dashboard]) -> "_Past":
        """
        変更履歴 as it is before a save of `found` (None: a new one), with the
        version there is now, when it is not in it (saved before the table came).
        """
        past = _Past(self._has(source, info, "revision"))
        try:
            table = self._beside("revisions")
            if table is not None:
                past.history = Revisions(client, table, dashboard_id, refresh=True)
                past.had = past.history.numbers()
                if found is not None and (found.revision not in {n for n, _row in past.had} if past.numbered else not past.had):
                    _row, was = self._by_id(client, source, info, dashboard_id, whole=True)
                    if was is not None:
                        past.kept = [{**version_of(was, was.revision if past.numbered else 1, was.updated_by or was.owner, MISSED if past.had else BEFORE),
                                      "at": was.updated}]
        except (Coded, DashboardError) as error:
            past.history, past.why = None, str(error)
        return past

    # ---- 共有 ---------------------------------------------------------------------------------------

    def _one_to_change(self, body: Any) -> tuple[SideTable, int, Dashboard]:
        """The table (its columns read again), and the row of the dashboard whose people are changed (`id`: its 確認用's does too)."""
        if not isinstance(body, dict):
            raise DashboardError("送信形式が不正（JSON のオブジェクトで指定）")
        dashboard_id = clean_id(body.get("id"))
        dashboard_id = original_id(dashboard_id) or dashboard_id
        if not dashboard_id:
            raise DashboardError("ダッシュボードの ID が不正")
        if not self.env.user().strip():
            raise EsriError(code="E205")
        source = self._source()
        table = SideTable(self.env.client(), source, NEEDED, "ダッシュボード", refresh=True)
        oid, found = self._by_id(table.client, source, table.info, dashboard_id, whole=False)
        if found is None or oid is None:
            raise EsriError(code="E302", detail=f"ダッシュボード {dashboard_id}")
        return table, oid, found

    def _change(self, table: SideTable, oid: int, found: Dashboard, values: dict[str, Any], members: Optional[tuple[Member, ...]]) -> dict[str, Any]:
        """
        Writes who the dashboard is for (not its layout, and not as a save: whoever is editing it saves on). The row as
        it is then.
        """
        teams = teams_of(table.client, table.source) if members else None

        def write(strict: bool) -> None:
            text = {} if members is None else {"members": members_text(members, strict, teams)}
            if text.get("members") and table.has("members"):
                room = table.room("members", 1_000_000)
                if len(text["members"]) > room:
                    # (Without the teams' IDs: told by their names.)
                    text = {"members": members_text(members, strict)}
                if len(text["members"]) > room:
                    raise DashboardError("共有の相手が過多（人の代わりにチームを選択）")
            table.edit(updates=[table.attributes({**values, **text}, oid)])

        write_twice(write)
        return {"item": self._now(table, found)}

    def _now(self, table: SideTable, found: Dashboard, whole: bool = False) -> dict[str, Any]:
        """The dashboard as it is after a change, for the page."""
        now = self._by_id(table.client, table.source, table.info, found.id, whole)[1] or found
        draft = self._draft(table.client, table.source, table.info, found.id)[1] if now.mode == REVIEW else None
        return now.value(self._viewer(), draft)

    def share(self, body: Any) -> dict[str, Any]:
        """With whom the dashboard is shared, and whether it is in everyone's list (its 作成者 only)."""
        table, oid, found = self._one_to_change(body)
        if not same_user(found.owner, self.env.user()):
            raise DashboardError(f"共有の相手の変更は作成者（{found.owner}）のみ可能")
        members = asked_members(body["members"], found.owner) if "members" in body else None
        if members and not table.has("members"):
            raise DashboardError(f"ダッシュボードの表に共有の相手の項目なし（管理者に連絡: {table.source.fields['members']}）")
        return self._change(table, oid, found, {"shared": int(body["shared"])} if isinstance(body.get("shared"), bool) else {}, members)

    def hand_over(self, body: Any) -> dict[str, Any]:
        """「作成者を変更…」: another person is the 作成者; the one before stays as 編集できる. By the 作成者, or the 担当 「管理者」."""
        table, oid, found = self._one_to_change(body)
        if not same_user(found.owner, self.env.user()) and not self._administers():
            raise DashboardError(f"作成者の変更は作成者（{found.owner}）か担当「管理者」のみ可能")
        owner = plain_text(" ".join(text_of(body.get("owner")).split()))
        if not owner:
            raise DashboardError("新しい作成者のユーザー名を入力")
        if len(owner) > table.room("owner", NAME_MAX):
            raise DashboardError("新しい作成者のユーザー名が長すぎ")
        if same_user(owner, found.owner):
            return {"item": found.value(self._viewer())}
        return self._change(table, oid, found, {"owner": owner}, handed_over(found.members, found.owner, owner))

    # ---- 承認してから公開 (dashboard_review.py) ------------------------------------------------------

    def publish_how(self, body: Any) -> dict[str, Any]:
        """公開の仕方 (the 作成者 only): `publishing` "review", or "" (a save is what everyone sees)."""
        table, oid, found = self._one_to_change(body)
        if not same_user(found.owner, self.env.user()):
            raise DashboardError(f"公開の仕方の変更は作成者（{found.owner}）のみ可能")
        self._can_review(table)
        mode = mode_of(body.get("publishing"))
        if mode and not draft_id(found.id):
            raise DashboardError(f"ID が {found.id} のダッシュボードは「承認してから公開」に設定不可。「複製」したものなら可能")
        if mode and not any(m.role == EDIT for m in found.members):
            raise DashboardError("公開を承認できる人なし。「共有…」で「編集できる」相手を追加")
        if not mode and self._draft(table.client, table.source, table.info, found.id)[1] is not None:
            raise DashboardError("確認用があるため変更不可。公開するか、確認用を削除")
        return self._change(table, oid, found, {"mode": mode}, None)

    def _can_review(self, table: SideTable) -> None:
        missing = [table.source.fields[r] for r in (*ROLES, "members", "revision") if not table.has(r)]
        if missing:
            raise DashboardError(f"ダッシュボードの表に「承認してから公開」の項目なし（管理者に連絡: {'・'.join(missing)}）")

    def _may_edit(self, found: Dashboard) -> str:
        """What the person may do with it, at least 編集できる."""
        viewer = self._viewer()
        role = viewer.role(found.owner, found.members)
        if role not in (OWNER, EDIT):
            raise DashboardError(f"編集の可否の確認に失敗: {viewer.why}" if viewer.why else "申請・承認・公開は「編集できる」人のみ可能")
        return role

    def _under_review(self, body: Any, whole: bool = False) -> tuple[SideTable, int, Dashboard, int, Dashboard, str]:
        """The table, a dashboard and its 確認用 (each with its object id), and what the person may do with them."""
        table, oid, found = self._one_to_change(body)
        self._can_review(table)
        role = self._may_edit(found)
        draft_oid, draft = self._draft(table.client, table.source, table.info, found.id, whole)
        if draft is None or draft_oid is None:
            raise EsriError(code="E302", detail=NO_DRAFT)
        if "revision" in body and number_of(body.get("revision")) != draft.revision:
            raise ConflictError()
        return table, oid, found, draft_oid, draft, role

    def _mark(self, table: SideTable, found: Dashboard, draft_oid: int, values: dict[str, Any], note: Any) -> dict[str, Any]:
        """Writes the 申請 of a 確認用 (nobody's edit: who saved it last stays); the 確認用 as it is then."""
        write_twice(lambda strict: table.edit(updates=[table.attributes({**NOT_ASKED, **values, "note": note_of(note, strict)}, draft_oid)], stamp=False))
        draft = self._draft(table.client, table.source, table.info, found.id)[1]
        if draft is None:
            raise EsriError(code="E302", detail=NO_DRAFT)
        return {"item": draft.value_of_draft(self._viewer(), found)}

    def ask(self, body: Any) -> dict[str, Any]:
        """「公開を申請」."""
        table, _oid_, found, draft_oid, _draft, _role = self._under_review(body)
        return self._mark(table, found, draft_oid, {"askedBy": self.env.user().strip(), "askedAt": now_ms()}, body.get("note"))

    def unask(self, body: Any) -> dict[str, Any]:
        """「申請を取り消す」 (any of those who may edit it: a save of theirs does so too)."""
        table, _oid_, found, draft_oid, _draft, _role = self._under_review(body)
        return self._mark(table, found, draft_oid, {}, None)

    def send_back(self, body: Any) -> dict[str, Any]:
        """「差し戻し」, with its reason."""
        table, _oid_, found, draft_oid, draft, role = self._under_review(body)
        user = self.env.user().strip()
        why = approver(role, user, draft.asked)
        if why:
            raise DashboardError(why)
        if not text_of(body.get("note")):
            raise DashboardError("差し戻しの理由を入力")
        return self._mark(table, found, draft_oid, {"askedBy": draft.asked.by, "askedAt": draft.asked.at, "returnedBy": user, "returnedAt": now_ms()},
                          body.get("note"))

    def publish(self, body: Any) -> dict[str, Any]:
        """
        「承認して公開」, or the 作成者's 「承認なしで公開」 (`alone`): the 確認用
        becomes what everyone sees. `revision` and `published`: the versions of
        the two that the person looked at.
        """
        table, oid, found, draft_oid, draft, role = self._under_review(body, whole=True)
        user, changes = self.env.user().strip(), text_of(body.get("changes"))
        if number_of(body.get("published")) != found.revision:
            raise ConflictError()
        if body.get("alone") is True:
            if role != OWNER:
                raise DashboardError(f"承認なしで公開できるのは作成者（{found.owner}）のみ")
            out = self._put(table, oid, found, draft, user, "。".join(x for x in (ALONE, changes) if x))
        else:
            why = approver(role, user, draft.asked)
            if why:
                raise DashboardError(why)
            out = self._put(table, oid, found, draft, draft.asked.by, changes, user)
        try:
            table.edit(deletes=[draft_oid])
            beside = self._beside("revisions")
            if beside is not None:
                Revisions(table.client, beside, draft.id).clear()
        except (Coded, DashboardError) as error:
            out["note"] = "、".join(x for x in (out.get("note", ""), f"確認用は削除できず: {error}") if x)
        return {**out, "item": self._now(table, found, whole=True)}

    def restore(self, body: Any) -> dict[str, Any]:
        """An older published version (`version`) is what everyone sees again, at once: somebody had approved it. The 確認用 stays."""
        table, oid, found = self._one_to_change(body)
        self._may_edit(found)
        if number_of(body.get("revision")) != found.revision:
            raise ConflictError()
        was = self._revisions(found.id).one(body.get("version"))
        old = replace(found, title=was["title"], description=was["description"], layout=was["layout"])
        out = self._put(table, oid, found, old, self.env.user().strip(), text_of(body.get("changes")) or f"版 {was['revision']} に戻す")
        return {**out, "item": self._now(table, found, whole=True)}

    def _put(self, table: SideTable, oid: int, found: Dashboard, new: Dashboard, user: str, changes: str, approved: str = "") -> dict[str, Any]:
        """Writes the contents of `new` over a dashboard as its next version (its people and 公開の仕方 stay); what 変更履歴 could not keep (`note`)."""
        past = self._past(table.client, table.source, table.info, found.id, found)

        def write(strict: bool) -> None:
            text = layout_text(new.layout or {}, strict)
            if len(text) > table.room("layout", 1_000_000_000):
                raise DashboardError("構成が過大。パネルか式の削減が必要")
            table.edit(updates=[table.attributes({
                "title": plain_text(new.title, strict), "description": plain_text(new.description, strict) or None, "layout": text,
                "revision": found.revision + 1}, oid)])

        write_twice(write)
        note = past.keep(replace(new, revision=found.revision + 1), user, changes, approved)
        return {"note": note} if note else {}

    def delete(self, body: Any) -> dict[str, Any]:
        """Deletes one of the person's own dashboards (every row of its id, and its 確認用), or a 確認用 (by whoever may edit it)."""
        dashboard_id = clean_id(body.get("id") if isinstance(body, dict) else None)
        if not dashboard_id:
            raise DashboardError("ダッシュボードの ID が不正")
        user = self.env.user().strip()
        source = self._source()
        client = self.env.client()
        info = self._info(client, source, refresh=True)
        rows = self._read(client, source, info, f"{source.fields['id']} = {quote(dashboard_id)}", whole=False, limit=100)
        if not rows:
            return {"deleted": dashboard_id}
        found, of, ids = rows[0][1], original_id(dashboard_id), [dashboard_id]
        if of:
            self._may_edit(self._original(client, source, info, of)[1])
        elif not same_user(found.owner, user):
            raise DashboardError(f"作成者（{found.owner}）以外は削除不可")
        elif draft_id(dashboard_id):
            ids.append(draft_id(dashboard_id))
            rows += self._read(client, source, info, f"{source.fields['id']} = {quote(ids[1])}", whole=False, limit=100)
        if self._has(source, info, "revision") and "revision" in body and number_of(body.get("revision")) != found.revision:
            raise ConflictError()
        result = client.apply_edits(source.url, deletes=[oid for oid, _d in rows if oid is not None])
        failures = result.failures()
        if failures:
            raise EsriError(code="E305", detail="ダッシュボードの表: " + "、".join(failures[:3]))
        notes = []
        for name, what, beside in (("comments", "コメント", lambda t: [] if of else [Comments(client, t, dashboard_id, user, True)]),
                                   ("revisions", "変更履歴", lambda t: [Revisions(client, t, one) for one in ids]),
                                   ("editing", "編集中の人の記録", lambda t: [Editing(client, t, one) for one in ids])):
            table = self._beside(name)
            if table is not None:
                try:
                    for x in beside(table):
                        x.clear()
                except (Coded, DashboardError) as error:
                    notes.append(f"{what}は削除できず: {error}")
        return {"deleted": dashboard_id, **({"note": "、".join(notes)} if notes else {})}


# ---- without QGIS (the page's browser tests) -------------------------------------------------------------


class PlainDashboardEnv:
    """
    `python3 -m mikage.core.analysis_server`'s (no QGIS: the tool's browser
    tests against mock_esri): the settings file's `dashboards` asked plainly,
    the user as editTracking names it.
    """

    def __init__(self, settings: Callable[[], dict], ask: Callable[[str, dict], dict], roles: Optional[Sequence[str]] = None,
                 user_teams: Optional[Callable[..., tuple[bool, list[str]]]] = None):
        self.settings, self._ask = settings, ask
        #: The roles' codes (core/roles.py) the person has; None: every feature.
        self.roles = roles
        #: core/request/groups.user_teams (given: this module is the settings file's too, below 撮像依頼).
        self._user_teams = user_teams
        self._client = None

    def _config(self):
        from .config import parse_config

        value = (self.settings() or {}).get("config")
        if value is None:
            return None
        config, _problems = parse_config(value)
        return config

    def source(self) -> tuple[Optional[EsriSource], str]:
        config = self._config()
        if config is None:
            return None, "設定ファイルなし"
        if config.dashboards is None:
            return None, "設定ファイルに dashboards（ダッシュボードの表）なし。管理者に連絡"
        return config.dashboards, ""

    def comments(self) -> Optional[EsriSource]:
        return getattr(self._config(), "dashboard_comments", None)

    def revisions(self) -> Optional[EsriSource]:
        return getattr(self._config(), "dashboard_revisions", None)

    def editing(self) -> Optional[EsriSource]:
        return getattr(self._config(), "dashboard_editing", None)

    def metrics(self) -> Optional[EsriSource]:
        return getattr(self._config(), "dashboard_metrics", None)

    def allows(self, feature: str) -> bool:
        from .roles import allows

        return self.roles is None or allows(feature, self.roles)

    def client(self):
        from .esri import EsriClient

        if self._client is None:
            def transport(url: str, form: dict) -> bytes:
                return json.dumps(self._ask(url, {k: v for k, v in form.items() if k != "f"})).encode("utf-8")

            self._client = EsriClient(transport)
        return self._client

    def user(self) -> str:
        from .edit_stamp import user_name

        config = self._config()
        return user_name(getattr(config, "edit_tracking", None))

    def teams(self) -> list[str]:
        if self._user_teams is None:
            return []
        return self._user_teams(self.client(), getattr(self._config(), "request_stores", None) or [], self.user())[1]
