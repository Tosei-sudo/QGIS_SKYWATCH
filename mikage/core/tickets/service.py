"""
チケット管理's desk: everything the page (mikage/input/tickets, core/dash_inputs/tickets.py) and QGIS's
「不具合・要望の連絡」 dock ask for, as one person (docs/features/tickets.md 「窓口」 has each method's values: a method takes the
address's body or query as one dict and returns its answer).

* What cannot be done now is a TicketError (its text shown as it is); a server's refusal an EsriError.
* Two people changing one ticket: the page sends only what it changed and the `revision` it had. Items the others
  changed since stay; an item both changed is not written but told (`conflict`).
* Every change leaves a row in TBL_TICKET_CHANGE. ArcGIS edits a table at a time: when the ticket was written but its
  record could not be, the answer says so (`note`) rather than failing (the page would write it again).
* Lists read all at once are kept for a moment in `kept` (the window's, shared by its requests): the people and teams
  PEOPLE_S, the projects and their choices LISTS_S.
"""
from __future__ import annotations

import base64
import binascii
import copy
import json
import math
import re
import threading
import time
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any, Callable, Iterable, Mapping, Optional, Protocol, Sequence
from urllib.parse import quote as url_quote

from .. import classification
from ..dashboard_text import asked_id, layout_text, new_id, same_user, text_of
from ..esri import EsriClient, EsriError, UnreachableError, contains, quote
from ..notice_table import NoticeTable, targets_of
from ..sql import timestamp
from . import rules
from .people import People, load_people
from .notices import TICKET_CREATE, TICKET_ITEM, TICKET_RULE, notices as notices_of
from .rules import Access, MINUTE
from .store import KEPT_DAYS, MOST, ROW_ROLES, Tables, finished, id_of, option_value, plan_value, project_value, setting_value, ticket_value, unique
from .tables import TicketSettings
from .templates import CLASS_NAMES, CLASSES, DOING, DONE, KIND, PART, STATE, TEMPLATES, TODO, class_of, color_of, template_of

PEOPLE_S, LISTS_S = 300, 15
#: The rows of a list read whole at most (the choices of every project, everyone's saved searches).
LISTS = 100_000
#: How far back the person's own changes are looked for (what they did is not unread), as long as the notices go.
OWN_DAYS = 30
#: The largest file attached (bytes), and the tickets changed at once.
FILE_MAX, BULK_MAX = 10 * 1024 * 1024, 500
#: Two PCs' clocks: rows changed this long before the last answer are read again (ms).
OVERLAP = 5 * MINUTE
HEADS = {"projects": "TP-", "options": "TO-", "url": "TK-", "comments": "TC-", "changes": "TH-", "links": "TL-", "watches": "TW-", "works": "TT-", "plans": "TN-",
         "settings": "TS-"}
#: The settings a project has one of.
ONE_EACH = frozenset({"SLA", "FLOW", "FIELD", "APPROVAL"})
SETTING_TYPES = ONE_EACH | {"RULE", "TEMPLATE", "REPEAT", "SEARCH"}
#: What the reporter may put right in their own ticket (until it is finished), and who may only make one may set.
REPORTERS = frozenset({"title", "body", "impact", "level"})
MAKERS = REPORTERS | {"kind", "priority", "part", "labels", "start", "due", "foundVersion", "parent", "custom", "context", "errorCode", "errorKey"}
SETTABLE = MAKERS | {"state", "assignee", "fixedVersion", "sprint", "release", "estimate", "rank", "project"}
ONLY_NEW = frozenset({"context", "errorCode", "errorKey"})
#: The files the reporter attaches this soon are the report's own (ms).
SENDING = 10 * MINUTE
#: The row of TBL_TICKET_WATCH that says how far a person read the notices as a whole (and, before a ticket's id, those of a ticket
#: they do not watch: `read`).
ALL_NOTICES = "*"
#: One write at a time from this MIKAGE (the page's requests come in threads).
_writing = threading.RLock()


class TicketError(ValueError):
    """What cannot be done now, told as it is (guidance: no code)."""


class Files(Protocol):
    """How a file goes to and comes from the server (JSON requests go through the client)."""

    def post(self, url: str, name: str, data: bytes) -> dict: ...  # multipart, the file as `attachment`: the answer's JSON

    def get(self, url: str) -> bytes: ...


def _text(value: Any, limit: int, lines: bool = False) -> str:
    text = text_of(value) if isinstance(value, (str, int, float)) and not isinstance(value, bool) else ""
    if not lines:
        text = " ".join(text.split())
    return text[:limit]


def _when(value: Any) -> Optional[int]:
    return int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and abs(value) < 1e14 else None


def _amount(value: Any) -> Optional[float]:
    if isinstance(value, str) and value.strip():
        try:
            value = float(value)
        except ValueError:
            return None
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else None


def _names(value: Any, most: int = 100) -> list[str]:
    return list(dict.fromkeys(t for t in (_text(v, 255).replace(",", " ").strip() for v in (value if isinstance(value, list) else [])[:most]) if t))


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


class Board:
    """The projects, their choices, plans and settings as read together, and what the person may do in each."""

    def __init__(self, desk: "TicketDesk", rows: dict[str, list[dict]]):
        self.projects = {p["id"]: p for p in (project_value(r) for r in unique(rows["projects"]))}
        self.options = {o["id"]: o for o in sorted((option_value(r) for r in unique(rows["options"])), key=lambda o: o["order"])}
        self.plans = {p["id"]: p for p in sorted((plan_value(r) for r in unique(rows["plans"])), key=lambda p: (p["order"], p["start"] or 0))}
        self.settings = {s["id"]: s for s in sorted((setting_value(r) for r in unique(rows["settings"])), key=lambda s: s["order"])}
        self.oids = {key: {r["id"]: r["oid"] for r in unique(rows[key])} for key in ("projects", "options", "plans", "settings")}
        people = desk.people()
        self.access: dict[str, Access] = {
            i: rules.access_of(p, desk.user, people.my_teams, desk.developer, desk.settings.feedback_project) for i, p in self.projects.items()}

    def states(self, project: str, active: bool = True) -> list[dict]:
        return self.of(project, STATE, active)

    def of(self, project: str, kind: str, active: bool = True) -> list[dict]:
        return [o for o in self.options.values() if o["project"] == project and o["type"] == kind and (o["active"] or not active)]

    def setting(self, project: str, kind: str) -> dict:
        """The body of a project's one setting of a type ({} without it, or stopped)."""
        return next((s["body"] for s in self.settings.values() if s["project"] == project and s["type"] == kind and s["active"]), {})

    def with_options(self, updates: Iterable[tuple[int, Mapping[str, Any]]]) -> "Board":
        """The board as it will be once these choices ((object id, values)) are written."""
        ids = {oid: i for i, oid in self.oids["options"].items()}
        out = copy.copy(self)
        out.options = {**self.options, **{ids[oid]: {**self.options[ids[oid]], **values} for oid, values in updates}}
        return out

    def many(self, project: str, kind: str) -> list[dict]:
        return [s for s in self.settings.values() if s["project"] == project and s["type"] == kind and s["active"]]


class TicketDesk:
    """See the module's text. Off the main thread (it waits for the server)."""

    def __init__(self, client: EsriClient, config: Any, user: str, developer: bool = False, files: Optional[Files] = None,
                 kept: Optional[dict] = None, now: Optional[Callable[[], int]] = None):
        settings: Optional[TicketSettings] = getattr(config, "tickets", None)
        if settings is None:
            raise TicketError("設定ファイルにチケット管理の表（tickets）なし")
        if not (user or "").strip():
            raise TicketError("ユーザー名が不明のため使用不可（管理者に連絡: editTracking.user）［E205］")
        self.client, self.config, self.settings = client, config, settings
        self.user, self.developer, self.files = user.strip(), developer, files
        self.kept = kept if kept is not None else {}
        self.now = now or (lambda: int(time.time() * 1000))
        self.tables = Tables(client, settings)
        #: 汎用通知 (TBL_NOTICE; None without the settings' `notices`).
        self.told: Optional[NoticeTable] = NoticeTable(client, config.notices) if getattr(config, "notices", None) is not None else None
        #: チケットの定期処理 is at work (`tick`): what it does is nobody's doing.
        self.alone = False
        #: The tables written by the request (their URLs, for the page's panels on them).
        self.written: list[str] = []
        self.notes: list[str] = []

    # ---- what is read together ---------------------------------------------------------------------

    def _kept(self, key: str, seconds: float, make: Callable[[], Any]) -> Any:
        key = f"{key}|{self.user.upper()}|{self.developer}|{self.settings.tables['url'].url}"
        old = self.kept.get(key)
        if old is not None and time.monotonic() - old[0] < seconds:
            return old[1]
        value = make()
        self.kept[key] = (time.monotonic(), value)
        return value

    def people(self) -> People:
        return self._kept("people", PEOPLE_S, lambda: load_people(self.client, self.config, self.user))

    def board(self, fresh: bool = False) -> Board:
        def read() -> Board:
            return Board(self, {key: self.tables.rows(key, limit=LISTS) for key in ("projects", "options", "plans", "settings")})

        return self._kept("board", 0 if fresh else LISTS_S, read)

    def _forget(self) -> None:
        for key in [k for k in self.kept if k.startswith("board|")]:
            self.kept.pop(key, None)

    def _write(self, key: str, **edits: Any) -> None:
        self.tables.write(key, **edits)
        url = self.tables.url(key)
        if url not in self.written:
            self.written.append(url)

    def _note(self, text: str) -> None:
        if text not in self.notes:
            self.notes.append(text)

    def _answer(self, **values: Any) -> dict[str, Any]:
        return {**values, "wrote": list(self.written), **({"note": "。".join(self.notes)} if self.notes else {})}

    # ---- tickets read ------------------------------------------------------------------------------

    def _find(self, given: Any, roles: Optional[Sequence[str]] = None) -> dict[str, Any]:
        """A ticket by its id or number, as the table has it now."""
        text = id_of(given)
        role = "no" if text.upper().startswith("TKT-") else "id"
        rows = self.tables.rows("url", self.tables.equals("url", role, text.upper()), roles) if text else []
        if not rows:
            raise TicketError(f"チケットなし（{text or '番号なし'}）")
        return rows[0]

    def _seen(self, board: Board, ticket: Mapping[str, Any]) -> bool:
        project = board.projects.get(ticket["project"])
        if project is None:
            return self.developer
        access = board.access[project["id"]]
        # (Who said 「自分も同じ」 reads the ticket too.)
        return rules.sees(project, access, ticket, self.user) or bool((self._watch_rows().get(ticket["id"]) or {}).get("watching"))

    def _open(self, given: Any, board: Board) -> dict[str, Any]:
        """A ticket the person may see."""
        ticket = self._find(given)
        if not self._seen(board, ticket):
            raise TicketError("このチケットは、プロジェクトの「閲覧できる人」のみに表示")
        return ticket

    def _access(self, board: Board, ticket: Mapping[str, Any]) -> Access:
        """What the person may do to a ticket: its 担当 works on it too."""
        a = board.access.get(ticket["project"], Access(manage=self.developer, work=self.developer))
        project = board.projects.get(ticket["project"])
        if not a.work and same_user(ticket.get("assignee") or "", self.user) and project is not None and not project["archived"]:
            return Access(a.create, True, a.manage)
        return a

    def _watch_rows(self) -> dict[str, dict]:
        """The person's rows of TBL_TICKET_WATCH by ticket."""
        f = self.tables.field("watches", "user")
        return self._kept("watches", LISTS_S, lambda: {r["ticket"]: r for r in unique(
            self.tables.rows("watches", f"UPPER({f}) = {quote(self.user.upper())}", limit=20000), lambda r: r["ticket"])})

    def _forget_watches(self) -> None:
        for key in [k for k in self.kept if k.startswith("watches|")]:
            self.kept.pop(key, None)

    def _watching(self, ticket: Mapping[str, Any]) -> bool:
        """Watching: as their row says (stopped: 0), without one the 報告者 and the 担当."""
        row = self._watch_rows().get(ticket["id"])
        if row is not None:
            return row["watching"]
        return same_user(ticket.get("reporter") or "", self.user) or same_user(ticket.get("assignee") or "", self.user)

    def _own(self) -> dict[str, int]:
        """When the person last did something themselves, by ticket (up to then it is not unread to them): read once, then kept as they write."""
        def read() -> dict[str, int]:
            out: dict[str, int] = {}
            t, after = self.tables, timestamp(self.now() - OWN_DAYS * rules.DAY)
            for key, who in (("changes", "actor"), ("comments", "author")):
                for r in t.rows(key, f"UPPER({t.field(key, who)}) = {quote(self.user.upper())} AND {t.field(key, 'at')} >= {after}", ("ticket", "at"), 20000):
                    out[r["ticket"]] = max(out.get(r["ticket"], 0), r["at"] or 0)
            return out

        return self._kept("own", 86400, read)

    def _values(self, rows: Iterable[Mapping[str, Any]], blockers: Optional[Mapping[str, list[str]]] = None,
                open_ids: Optional[set[str]] = None) -> list[dict[str, Any]]:
        """Rows of the page: with what is the person's own, and the tickets to finish first."""
        rows = list(rows)
        if blockers is None:
            blockers, open_ids = self._blockers([r["id"] for r in rows])
        watch, own = self._watch_rows(), self._own()
        all_read = (watch.get(ALL_NOTICES) or {}).get("readAt") or 0
        out = []
        for r in rows:
            value = ticket_value(r)
            watching = self._watching(r)
            read = max(all_read, (watch.get(r["id"]) or {}).get("readAt") or 0, own.get(r["id"], 0))
            by = blockers.get(r["id"], [])
            value |= {"watching": watching, "unread": watching and value["activityAt"] > read, "blockedBy": by,
                      "blocked": any(b in (open_ids or set()) for b in by)}
            out.append(value)
        return out

    def _blockers(self, ids: Sequence[str]) -> tuple[dict[str, list[str]], set[str]]:
        """The tickets to finish before each of `ids`, and those of them not finished."""
        blocks = self.tables.equals("links", "type", "BLOCKS")
        found = [r for where in self.tables.is_in("links", "to", ids) for r in self.tables.rows("links", f"{blocks} AND {where}", ("ticket", "to"))]
        out: dict[str, list[str]] = defaultdict(list)
        for r in found:
            if r["ticket"] not in out[r["to"]]:
                out[r["to"]].append(r["ticket"])
        states = self.tables.found("url", "id", [r["ticket"] for r in found], ("id", "stateClass")) if found else []
        return dict(out), {r["id"] for r in states if not finished(r)}

    # ---- GET home, list, ticket ----------------------------------------------------------------------

    def home(self, ask: Mapping[str, Any] = {}) -> dict[str, Any]:  # noqa: B006 (read only)
        """What the page needs once: the people, the projects and their choices, what the person may do."""
        try:
            board, people = self.board(fresh=True), self.people()
        except UnreachableError:
            raise
        except EsriError as error:  # (the settings have the tables' addresses, the service not the tables yet: デプロイの途中)
            raise TicketError(f"チケット管理の表の取得に失敗（管理者に連絡: 表の公開と、設定ファイルの tickets の URL）: {error}") from None
        people = people.with_users([u for p in board.projects.values() for u in [*p["managers"], p["owner"]]])
        return {
            "user": self.user, "developer": self.developer, "now": self.now(), "note": people.problem,
            "people": sorted(({"user": u, "name": n} for u, n in people.names.items()), key=lambda p: p["name"].casefold()),
            "teams": [{"id": t.id, "name": t.name, "parent": t.parent, "mine": t.mine} for t in people.teams],
            "projects": [{**p, "can": board.access[i].value()} for i, p in sorted(board.projects.items(), key=lambda x: (x[1]["archived"], x[1]["order"], x[1]["name"]))],
            "options": list(board.options.values()), "plans": list(board.plans.values()),
            "settings": [s for s in board.settings.values() if s["type"] != "SEARCH" or s["shared"] or same_user(s["owner"], self.user)],
            "templates": [{"id": t.id, "name": t.name, "about": t.about, "options": _template_options(t)} for t in TEMPLATES],
            "feedbackProject": self.settings.feedback_project if self.settings.feedback_project in board.projects else "",
            "attachments": self.files is not None and self.tables.attachments, "fileMax": FILE_MAX, "levels": self._keeps_level(),
            "maxLevels": self._keeps_level() and self.tables["projects"].has("maxLevel"),
            "notices": self.told is not None, "noticeGroup": self.told is not None and bool(self.group),
        }

    def _listed(self, board: Board, where: str) -> tuple[list[dict], list[str], bool]:
        """(the tickets of `where` the person sees, the ids of the others, whether there were more)."""
        rows = self.tables.rows("url", where, ("oid", *ROW_ROLES), MOST * 4)  # (in the order made: the newest MOST are kept)
        cut = len(rows) > MOST
        rows = unique(rows[-MOST:])
        seen = [r for r in rows if self._seen(board, r)]
        ids = {r["id"] for r in seen}
        return seen, [r["id"] for r in rows if r["id"] not in ids], cut

    def list(self, ask: Mapping[str, Any] = {}) -> dict[str, Any]:  # noqa: B006
        """The tickets the person sees: those not finished, and those finished that something happened to lately."""
        since, now, board = _when(_number(ask.get("since"))), self.now(), self.board()
        f = self.tables.field
        after = timestamp((since - OVERLAP) if since else now - KEPT_DAYS * rules.DAY)
        where = f"{f('url', 'activityAt')} >= {after}"
        if not since:
            where = f"{f('url', 'stateClass')} <> {quote(DONE)} OR {where}"
        rows, gone, cut = self._listed(board, where)
        blocks = self.tables.rows("links", self.tables.equals("links", "type", "BLOCKS"), ("ticket", "to"), 20000)
        by: dict[str, list[str]] = defaultdict(list)
        for r in blocks:
            if r["ticket"] not in by[r["to"]]:
                by[r["to"]].append(r["ticket"])
        if since:
            wanted = [b for r in rows for b in by.get(r["id"], [])]
            open_ids = {r["id"] for r in self.tables.found("url", "id", wanted, ("id", "stateClass")) if not finished(r)}
        else:
            open_ids = {r["id"] for r in rows if not finished(r)} | set(gone)
        return {"rows": self._values(rows, by, open_ids), "gone": gone, "at": now, "cut": cut}

    def mine(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """What the person reported in a project or said 「自分も同じ」 on, the newest first (QGIS's dock; not an address)."""
        t, project = self.tables, id_of(ask.get("project"))
        inside = t.equals("url", "project", project)
        roles = ("oid", *ROW_ROLES)
        rows = t.rows("url", f"{inside} AND UPPER({t.field('url', 'reporter')}) = {quote(self.user.upper())}", roles, 2000)
        rows += [r for r in t.found("url", "id", [i for i, w in self._watch_rows().items() if w["same"]], roles) if r["project"] == project]
        return {"rows": self._values(sorted(unique(rows), key=lambda r: -(r["reportedAt"] or 0))[:200]), "at": self.now()}

    def ticket(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """A ticket with everything on it."""
        board, people, t = self.board(), self.people(), self.tables
        ticket = self._open(ask.get("id"), board)
        i, access = ticket["id"], self._access(board, ticket)
        comments = sorted(unique(t.rows("comments", t.equals("comments", "ticket", i))), key=lambda c: c["at"] or 0)
        changes = sorted(unique(t.rows("changes", t.equals("changes", "ticket", i))), key=lambda c: c["at"] or 0)
        links = unique(t.rows("links", f"{t.equals('links', 'ticket', i)} OR {t.equals('links', 'to', i)}"))
        works = sorted(unique(t.rows("works", t.equals("works", "ticket", i))), key=lambda w: w["at"] or 0)
        watches = unique(t.rows("watches", t.equals("watches", "ticket", i)), lambda w: w["user"].upper())
        children = [r for r in unique(t.rows("url", t.equals("url", "parent", i), ("oid", *ROW_ROLES))) if self._seen(board, r)]
        others = {r["id"]: r for r in unique(t.found("url", "id", [x["to"] if x["ticket"] == i else x["ticket"] for x in links], ("oid", *ROW_ROLES)))
                  if self._seen(board, r)}
        rows = {v["id"]: v for v in self._values([ticket, *children, *others.values()])}
        off = {w["user"].upper() for w in watches if not w["watching"]}
        on = [w["user"] for w in watches if w["watching"]]
        on += [u for u in (ticket["reporter"], ticket["assignee"]) if u and u.upper() not in off]
        approval = board.setting(ticket["project"], "APPROVAL")
        waiting = ticket.get("approval") == "WAITING"
        requested = next((c for c in reversed(changes) if c["action"] == "REQUEST"), None)
        approver = rules.approver(approval, self.user, people.my_teams, access.manage) and (
            bool(approval.get("self")) or requested is None or not same_user(requested["actor"], self.user))
        states = [s["id"] for s in board.states(ticket["project"])]
        own = same_user(ticket["reporter"], self.user)
        return {
            "ticket": {**rows[i], "body": ticket.get("body") or "", "context": ticket.get("context")},
            "comments": [{"id": c["id"], "author": c["author"], "body": c["body"], "at": c["at"], "editedAt": c.get("editedAt"), "mentions": c["mentions"],
                          "files": [int(x) for x in c["files"] if x.isdigit()], "mine": same_user(c["author"], self.user),
                          "canDelete": access.manage or same_user(c["author"], self.user)} for c in comments],
            "changes": [{"id": c["id"], "action": c["action"], "actor": c["actor"], "at": c["at"], "note": c.get("note") or "", "changes": [
                {"field": _text(x.get("field"), 64), "label": _text(x.get("label"), 255), "from": _text(x.get("fromText"), 2000, True), "to": _text(x.get("toText"), 2000, True)}
                for x in c["changes"] if isinstance(x, dict)]} for c in changes],
            "links": [v for v in (self._link_value(x, i, rows) for x in links) if v is not None],
            "children": [rows[c["id"]] for c in children],
            "works": [{"id": w["id"], "user": w["user"], "at": w["at"], "hours": w["hours"] or 0, "note": w.get("note") or "", "mine": same_user(w["user"], self.user)} for w in works],
            "files": self._files(ticket["oid"]) if t.attachments and self.files is not None else [],
            "approvals": self._approvals(changes) if waiting or ticket.get("approval") == "APPROVED" else [],
            "watchers": list({u.upper(): u for u in on}.values()),
            "same": any(w["same"] and same_user(w["user"], self.user) for w in watches),
            "can": {"edit": access.work or (own and not finished(ticket)), "work": access.work, "manage": access.manage,
                    "approve": waiting and approver, "request": (access.work or own) and ticket.get("approval") in ("NEEDED", "RETURNED")},
            "moves": rules.moves(board.setting(ticket["project"], "FLOW"), states, ticket["state"]) if access.work else [],
        }

    def _link_value(self, x: Mapping[str, Any], here: str, rows: Mapping[str, dict]) -> Optional[dict[str, Any]]:
        out = x["ticket"] == here
        base = {"id": x["id"], "type": x["type"], "direction": "out" if out else "in", "user": x.get("user") or "", "at": x.get("at"), "ticket": None, "item": None}
        if x["type"] == "ITEM":
            return {**base, "item": {"kind": x.get("itemKind") or "", "id": x.get("itemId") or "", "name": x.get("itemName") or x.get("itemId") or ""}}
        other = rows.get(x["to"] if out else x["ticket"])
        return {**base, "ticket": other} if other is not None else None  # (one the person does not see is left out)

    @staticmethod
    def _approvals(changes: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        """Who approved since it was last asked for (each person once)."""
        out: dict[str, dict] = {}
        for c in changes:
            if c["action"] in ("REQUEST", "RETURN"):
                out = {}
            elif c["action"] == "APPROVE":
                out.setdefault(c["actor"].upper(), {"user": c["actor"], "at": c["at"], "note": c.get("note") or ""})
        return list(out.values())

    # ---- a ticket's values put right -------------------------------------------------------------------

    def _clean(self, board: Board, project: str, given: Mapping[str, Any], old: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
        """The page's `set` as the table keeps it; a TicketError for a value that cannot be."""
        out: dict[str, Any] = {}
        for role, value in given.items():
            if role not in SETTABLE:
                raise TicketError(f"変更できない項目: {role}")
            if role == "title":
                out[role] = _text(value, self.tables["url"].room("title", 255))
                if not out[role]:
                    raise TicketError("題名を入力")
            elif role == "body":
                room = self.tables["url"].room("body", 20000)
                text = value if isinstance(value, str) else ""
                if len(text) > room:
                    raise TicketError(f"内容が長すぎ（{len(text):,} 文字。{room:,} 文字まで）")
                out[role] = text.strip()
            elif role in ("state", "kind", "part"):
                out[role] = self._choice(board, project, {"state": STATE, "kind": KIND, "part": PART}[role], value, old and old.get(role))
            elif role == "priority":
                if value not in rules.PRIORITIES:
                    raise TicketError("優先度は緊急・高・中・低から指定")
                out[role] = value
            elif role == "impact":
                out[role] = value if value in rules.IMPACT_NAMES else ""
            elif role == "assignee":
                user = _text(value, 255)
                out[role] = (self.people().user(user) or user) if user else ""
            elif role == "labels":
                out[role] = _names(value, 30)
                if len(",".join(out[role])) > self.tables["url"].room("labels", 1000):
                    raise TicketError("ラベルが多すぎ")
            elif role in ("start", "due"):
                out[role] = _when(value)
            elif role == "estimate":
                amount = _amount(value)
                if amount is not None and not 0 <= amount < 100_000:
                    raise TicketError("見積もりは 0 以上の時間で指定")
                out[role] = amount
            elif role == "rank":
                amount = _amount(value)
                if amount is None:
                    raise TicketError("並び順は数で指定")
                out[role] = amount
            elif role in ("sprint", "release"):
                plan = id_of(value)
                if plan and (plan not in board.plans or board.plans[plan]["project"] != project or board.plans[plan]["type"] != role.upper()):
                    raise TicketError(f"{rules.FIELD_NAMES[role]}がこのプロジェクトになし")
                out[role] = plan
            elif role == "parent":
                out[role] = self._parent(value, old["id"] if old else "")
            elif role == "custom":
                out[role] = self._custom(board, project, value, (old or {}).get("custom") or {})
            elif role == "context":
                context = _dict(value)
                out[role] = context if len(json.dumps(context, ensure_ascii=False)) <= 60_000 else {k: v for k, v in context.items() if k not in ("log", "detail")}
            elif role == "project":
                out[role] = id_of(value)
            elif role == "level":
                if self._keeps_level():
                    level = _text(value, 400)
                    out[role] = classification.kept(rules.TICKET, level) if level else ""
            else:
                out[role] = _text(value, self.tables["url"].room(role, 64))
        if out.get("start") and out.get("due") and out["start"] > out["due"]:
            raise TicketError("開始が期限より後")
        return out

    def _choice(self, board: Board, project: str, kind: str, value: Any, now: Any) -> str:
        """An option of the project (one no longer in use only where it is already)."""
        i = id_of(value)
        if not i and kind != STATE:
            return ""
        o = board.options.get(i)
        if o is None or o["project"] != project or o["type"] != kind or not (o["active"] or i == now):
            raise TicketError({STATE: "状態", KIND: "種類", PART: "部品"}[kind] + "がこのプロジェクトになし（最新を取得して再選択）")
        return i

    def _parent(self, value: Any, own: str) -> str:
        if not id_of(value):
            return ""
        parent = self._find(value, ("id", "parent"))
        up, seen = parent, set()
        while up is not None and up["id"] not in seen:
            if up["id"] == own:
                raise TicketError("自分の下にあるチケットは親にできない")
            seen.add(up["id"])
            up = self._find(up["parent"], ("id", "parent")) if up["parent"] and len(seen) < 20 else None
        return parent["id"]

    def _custom(self, board: Board, project: str, value: Any, old: Mapping[str, Any]) -> dict[str, Any]:
        """The project's own items: those of `value` laid over the ticket's, each as its type takes it."""
        fields = {str(f["id"]): f for f in rules.fields_of(board.setting(project, "FIELD"))}
        out = dict(old)
        for i, v in _dict(value).items():
            f = fields.get(i)
            if f is None:
                continue
            kind, choices = f.get("type"), [str(c) for c in f.get("choices") or []]
            if v in (None, "", []):
                out.pop(i, None)
                continue
            if kind == "number":
                v = _amount(v)
            elif kind == "date":
                v = _when(v)
            elif kind == "check":
                v = bool(v)
            elif kind == "choice":
                v = _text(v, 255)
                v = v if v in choices else None
            elif kind == "multi":
                v = [c for c in choices if c in (v if isinstance(v, list) else [])] or None
            else:
                v = _text(v, 4000 if kind == "long" else 500, kind == "long")
            if v is None:
                raise TicketError(f"「{f['name']}」の値が使用不可")
            out[i] = v
        if len(layout_text(out, True)) > self.tables["url"].room("custom", 20000):
            raise TicketError("独自の項目の文が長すぎ")
        return out

    # ---- 機密区分 -------------------------------------------------------------------------------------------

    def _keeps_level(self) -> bool:
        """Whether a ticket has a 機密区分 of its own: the settings file's `classification`, and the table's column."""
        return bool(classification.current()) and self.tables["url"].has("securityLevel")

    def _kept_level(self, own: str, parent: str, oid: Optional[int] = None) -> str:
        """`own`, never below the 親チケット's nor (`oid`: the ticket's row) what the marks before its files' names say."""
        if not self._keeps_level():
            return own
        under = [p["level"] for p in self.tables.found("url", "id", [parent], ("id", "level"))] if parent else []
        if oid is not None and self.files is not None and self.tables.attachments:
            under += [m.value for f in self._files(oid) if (m := classification.current().of_mark(f["name"])) is not None]
        return rules.raised(own, *under)

    def _over(self, project: Mapping[str, Any], level: str) -> str:
        return rules.over_level(project, level) if self._keeps_level() else ""

    def _within(self, project: Mapping[str, Any], level: str) -> None:
        why = self._over(project, level)
        if why:
            raise TicketError(f"{why}。このチケットは「{classification.own(rules.TICKET, level)}」")

    # ---- a ticket made ---------------------------------------------------------------------------------

    def save(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """Makes a ticket (`newId`, `project`) or changes one (`id`, `revision`)."""
        with _writing:
            if body.get("id"):
                return self._change(body)
            return self._make(body)

    def _make(self, body: Mapping[str, Any]) -> dict[str, Any]:
        board, given = self.board(), _dict(body.get("set"))
        i = asked_id(body.get("newId"), HEADS["url"])
        old = next(iter(self.tables.rows("url", self.tables.equals("url", "id", i))), None) if i else None
        if old is not None and self._made(old):
            return self._made_before(board, old, body)
        project = board.projects.get(id_of(body.get("project")))
        if project is None:
            raise TicketError("プロジェクトなし（最新を取得して再選択）")
        access = board.access[project["id"]]
        if project["archived"]:
            raise TicketError("終了したプロジェクトにはチケットを作成不可")
        if not access.create:
            raise TicketError(f"「{project['name']}」のチケットを作成できるのは、プロジェクトの「作成できる人」のみ")
        template = self._template(board, project["id"], body)
        limited = {k: v for k, v in given.items() if access.work or k in MAKERS}
        base = self._of_template(board, project["id"], template, template["body"].get("set"), but=limited) if template is not None else {}
        ticket = self._add(board, project, {**base, **limited}, i or new_id(HEADS["url"]), self.user, over=old)
        self._make_children(board, project, template, ticket, again=old is not None)
        return self._answer(ticket=self._values([ticket])[0])

    def _made(self, ticket: Mapping[str, Any]) -> bool:
        """Whether a ticket already there was made to its end: its CREATE is told (or it is another's, or changed since)."""
        t = self.tables
        return (not same_user(ticket["reporter"], self.user) or ticket["revision"] > 1
                or bool(t.rows("changes", f"{t.equals('changes', 'ticket', ticket['id'])} AND {t.equals('changes', 'action', 'CREATE')}", ("id",))))

    def _made_before(self, board: Board, old: Mapping[str, Any], body: Mapping[str, Any]) -> dict[str, Any]:
        """A ticket asked for again though it was made (its answer was lost): the words put right since then, and the サブチケット it lacks."""
        words = {k: v for k, v in _dict(body.get("set")).items() if k in ("title", "body")}
        answer = self._change({"id": old["id"], "revision": 1, "set": words})
        if answer.get("conflict"):
            self._note("作成済みのチケット。他の人が変更した題名・内容は変更なし")
        project = board.projects.get(old["project"])
        template = self._template(board, old["project"], body)
        if project is not None and template is not None and same_user(old["reporter"], self.user):
            self._make_children(board, project, template, old, again=True)
        return self._answer(ticket=answer["ticket"])

    @staticmethod
    def _template(board: Board, project: str, body: Mapping[str, Any]) -> Optional[dict[str, Any]]:
        found = board.settings.get(id_of(body.get("template")))
        return found if found is not None and (found["type"], found["project"]) == ("TEMPLATE", project) else None

    def _of_template(self, board: Board, project: str, template: Mapping[str, Any], wanted: Any, but: Iterable[str] = ()) -> dict[str, Any]:
        """What a テンプレート puts in a ticket (`but`: the person gives those); what the project no longer has is left out, and told."""
        wanted = {k: v for k, v in _dict(wanted).items() if k in SETTABLE and k not in ("project", *but)}
        out, refused = self._takes(board, project, wanted)
        for label, why in refused:
            self._note(f"テンプレート「{template['name']}」の{label}は未入力のまま作成: {why}")
        return out

    def _make_children(self, board: Board, project: Mapping[str, Any], template: Optional[Mapping[str, Any]], ticket: Mapping[str, Any],
                       again: bool) -> None:
        """The サブチケット of the テンプレート a ticket was made with (`again`: but for those it has already)."""
        children = template["body"].get("children") if template is not None else None
        children = [c for c in (children if isinstance(children, list) else [])[:50] if isinstance(c, dict) and text_of(c.get("title"))]
        have = Counter(r["title"] for r in self.tables.rows("url", self.tables.equals("url", "parent", ticket["id"]), ("title",))) if again and children else Counter()
        for child in children:
            own = self._of_template(board, project["id"], template, child, but=("parent",))
            if have[own.get("title")]:
                have[own["title"]] -= 1
                continue
            self._add(board, project, {**own, "parent": ticket["id"]}, new_id(HEADS["url"]), self.user, told=False)

    def _takes(self, board: Board, project: str, wanted: Mapping[str, Any], base: Mapping[str, Any] = {}) -> tuple[dict[str, Any], list[tuple[str, str]]]:  # noqa: B006
        """
        Of what a setting of the project (自動化・テンプレート) puts in a ticket (`base`: as it is): the items as it takes them, and
        (what, why) of those it cannot take. A 部品 deleted since must not stop the ticket: the person at it did not choose it.
        """
        out: dict[str, Any] = {}
        refused: list[tuple[str, str]] = []
        for role, value in wanted.items():
            for part in [{i: v} for i, v in value.items()] if role == "custom" and isinstance(value, dict) else [value]:
                try:
                    got = self._clean(board, project, {role: part}, {"id": "", **base, **out})
                    days = {**base, **out, **got}
                    if role in ("start", "due") and days.get("start") and days.get("due") and days["start"] > days["due"]:
                        raise TicketError("開始が期限より後")
                    out |= got
                except TicketError as error:
                    label = self._field(board, project, next(iter(part))).get("name") if role == "custom" and part else None
                    refused.append((f"「{label or rules.FIELD_NAMES.get(role, role)}」", str(error).split("（")[0]))
        return out, refused

    def _by_rules(self, board: Board, project: str, ran: rules.Effects, base: Mapping[str, Any]) -> dict[str, Any]:
        """The items the 自動化 set, as the ticket takes them; those it cannot take are told beside what the 自動化 did."""
        out, refused = self._takes(board, project, ran.set, base)
        ran.refused += [f"自動化の{label}の変更は中止: {why}" for label, why in refused]
        return out

    def _words(self, board: Board, tickets: Mapping[str, str] = {}) -> rules.Words:  # noqa: B006
        return rules.Words({i: o["name"] for i, o in board.options.items()}, {i: p["name"] for i, p in board.plans.items()},
                           {i: p["name"] for i, p in board.projects.items()}, self.people(), tickets)

    def _rules(self, board: Board, project: str) -> list[tuple[str, dict]]:
        return [(s["name"], s["body"]) for s in board.many(project, "RULE")]

    @staticmethod
    def _gate(board: Board, project: str, new: bool = False) -> rules.Gate:
        return rules.Gate({s["id"]: s for s in board.states(project, active=False)}, *(board.setting(project, kind) for kind in ("FLOW", "FIELD", "APPROVAL")), new)

    def _add(self, board: Board, project: Mapping[str, Any], given: Mapping[str, Any], i: str, actor: str, checked: bool = True,
             told: bool = True, over: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
        """
        A new ticket's row and its first change; the row as the table has it (`told`: with 通知; not for those made under one
        told of. `over`: its row, there already though the answer was lost: written again as it is given now).
        """
        p, now = project["id"], self.now()
        states = board.states(p)
        if not states:
            raise TicketError(f"「{project['name']}」に状態なし（プロジェクトの設定で状態を追加）")
        values = {**{k: None for k in ("start", "due", "estimate")}, "kind": "", "part": "", "assignee": "", "labels": [], "custom": {},
                  "priority": "MIDDLE", "body": "", "title": "", **self._clean(board, p, given)}
        if not values["title"]:
            raise TicketError("題名を入力")
        kinds = board.of(p, KIND)
        values["kind"] = values["kind"] or (kinds[0]["id"] if kinds else "")
        values["state"] = values.get("state") or next((s["id"] for s in states if s["stateClass"] == TODO), states[0]["id"])
        values["stateClass"] = board.options[values["state"]]["stateClass"]
        ran = rules.effects(self._rules(board, p), ["CREATE", *(["ASSIGN"] if values["assignee"] else [])], values, self._gate(board, p, new=True))
        values |= self._by_rules(board, p, ran, {**values, "id": i})
        approval = board.setting(p, "APPROVAL")
        if checked:
            lacking = rules.missing(board.setting(p, "FIELD"), values["state"], values, new=True)
            if lacking:
                raise TicketError(f"入力が必要: {'・'.join(lacking)}")
            if rules.needs_approval(approval, values["kind"]) and values["state"] in approval["states"]:
                raise TicketError(f"「{board.options[values['state']]['name']}」に進むには承認が必要。他の状態で作成してから申請")
        values["level"] = self._kept_level(values.get("level") or "", values.get("parent") or "")
        self._within(project, values["level"])
        state = board.options[values["state"]]
        response, resolve = rules.dues(board.setting(p, "SLA"), values["priority"], now)
        row = {**values, "id": i, "project": p, "stateClass": state["stateClass"], "reporter": actor, "reportedAt": now, "activityAt": now, "revision": 1,
               "rank": values.get("rank") if values.get("rank") is not None else now / 1000, "sameCount": 1 if values.get("errorCode") else 0,
               "responseDue": response, "resolveDue": resolve, "closedAt": now if state["stateClass"] == DONE else None,
               "pausedAt": now if state["pauses"] and state["stateClass"] != DONE else None, "pausedMinutes": 0.0,
               "approval": "NEEDED" if rules.needs_approval(approval, values["kind"]) else ""}
        if over is not None:
            self._write("url", updates=[(over["oid"], row)])
        else:
            self._write("url", adds=[row])
        made = self._numbered(i)
        self._own()[i] = now
        self._record([{"ticket": i, "project": p, "action": "CREATE", "actor": actor, "at": now, "toState": values["state"], "changes": [
            {"field": "assignee", "label": "担当", "to": values["assignee"], "toText": self.people().name(values["assignee"]), "rev": 1}] if values["assignee"] else [],
                       "note": ran.note()}])
        self._after(ran, made, new=project if told else None)
        return made

    def _numbered(self, i: str) -> dict[str, Any]:
        """The ticket just added, with its number (the attribute rule's; without the rule, the next one)."""
        ticket = self._find(i)
        if ticket.get("no"):
            return ticket
        table, no = self.tables["url"], self.tables.field("url", "no")
        found = self.client.ask(f"{table.source.url}/query", {
            "where": f"{no} LIKE 'TKT-%'", "outFields": no, "orderByFields": f"{no} DESC", "resultRecordCount": "1", "returnGeometry": "false"})
        last = next((text_of(v) for f in found.get("features") or [] for k, v in (f.get("attributes") or {}).items() if k.upper() == no.upper()), "")
        n = int(m[1]) if (m := re.fullmatch(r"TKT-(\d+)", last)) else 0
        ticket["no"] = f"TKT-{n + 1:06d}"
        self._write("url", updates=[(ticket["oid"], {"no": ticket["no"]})])
        return ticket

    def _record(self, rows: Sequence[Mapping[str, Any]]) -> None:
        """Rows of the 変更の記録; the ticket is written already, so a failure is told, not raised."""
        if not rows:
            return
        room = self.tables["changes"].room("changes", 20000)

        def fitted(items: list[dict]) -> list[dict]:
            """The items so that their JSON is not cut: long texts shortened, then their values left out."""
            for most in (4000, 800, 200):
                said = [{k: v[:most] + "…" if k.endswith("Text") and isinstance(v, str) and len(v) > most else v for k, v in x.items()} for x in items]
                if len(layout_text(said, True)) <= room:
                    return said
            return [{k: x.get(k) for k in ("field", "label", "rev")} for x in items]

        try:
            self._write("changes", adds=[{"id": new_id(HEADS["changes"]), **r, "changes": fitted(r.get("changes") or [])} for r in rows])
        except EsriError as error:
            self.notes.append(f"保存済み。変更の記録のみ書き込みに失敗: {error}")

    def _after(self, ran: rules.Effects, ticket: Mapping[str, Any], new: Optional[Mapping[str, Any]] = None) -> None:
        """What the 自動化 do besides the ticket's own items: comments, watchers and 通知 (`new`: the project the ticket was just made in)."""
        if ran.comments:
            self._write("comments", adds=[{"id": new_id(HEADS["comments"]), "ticket": ticket["id"], "project": ticket["project"], "body": text, "author": self.user,
                                           "at": self.now(), "mentions": self._mentions(self.board(), text, ticket), "files": []} for text in ran.comments])
        for user in dict.fromkeys(ran.watchers):
            self._watch(ticket["id"], user, watching=True)
        self._tell(ran, ticket, new)

    @property
    def group(self) -> str:
        """「開発者グループ」's ID on the portal (`configItem.group`; "" when the settings name none)."""
        return getattr(getattr(self.config, "config_item", None), "group", "") or ""

    def _tell(self, ran: rules.Effects, ticket: Mapping[str, Any], new: Optional[Mapping[str, Any]] = None) -> None:
        """
        通知 (TBL_NOTICE) of a ticket made (its project's 管理者, 「不具合・要望の連絡」's 開発者グループ too, and those its 自動化 tell:
        one event) and of the 自動化 「知らせる」 of any other moment. The ticket is written already: a failure is told, not raised.
        """
        if self.told is None or not (new or ran.told):
            return
        now, by = self.now(), "" if self.alone else self.user
        about = {"title": f"{ticket['no']} {ticket['title']}", "itemKind": TICKET_ITEM, "item": ticket["id"], "level": ticket.get("level") or "", "at": now}

        def group(wanted: bool) -> list[str]:
            return [self.group] if wanted and self.group else []

        if new is not None:
            targets = targets_of([*new["managers"], *(u for _n, w in ran.told for u in w["users"])], [i for _n, w in ran.told for i in w["teams"]],
                                 group(new["id"] == self.settings.feedback_project or any(w["developers"] for _n, w in ran.told)), but=ticket["reporter"])
            event = {**about, "event": f"{TICKET_ITEM}:{ticket['id']}:CREATE", "kind": TICKET_CREATE, "body": "新しいチケット", "by": ticket["reporter"]}
            rows = [(t, event) for t in targets]
        else:
            rows = [(t, {**about, "event": f"{TICKET_ITEM}:{ticket['id']}:RULE:{now}:{k}", "kind": TICKET_RULE, "body": name or "自動化", "by": by})
                    for k, (name, w) in enumerate(ran.told) for t in targets_of(w["users"], w["teams"], group(w["developers"]), but=by)]
        try:
            self.told.post(rows)
        except EsriError as error:
            self._note(f"保存済み。通知のみ書き込みに失敗: {error}")

    # ---- a ticket changed --------------------------------------------------------------------------------

    def _change(self, body: Mapping[str, Any]) -> dict[str, Any]:
        board = self.board()
        ticket = self._open(body.get("id"), board)
        given = _dict(body.get("set"))
        revision = _when(body.get("revision"))
        if revision is not None and revision < ticket["revision"]:
            hits = self._conflicts(board, ticket, given, revision)
            if hits:
                return {"conflict": hits, "ticket": self._values([ticket])[0], "wrote": []}
        planned = self._planned(board, ticket, given, _text(body.get("note"), 1000, True))
        if planned is not None:
            self._put([planned])
            ticket = {**ticket, **planned["values"]}
        return self._answer(ticket=self._values([ticket])[0])

    def _conflicts(self, board: Board, ticket: Mapping[str, Any], given: Mapping[str, Any], revision: int) -> list[dict[str, Any]]:
        """The items of `given` others changed to something else since `revision`."""
        after = self.tables.rows("changes", self.tables.equals("changes", "ticket", ticket["id"]))
        words, new = self._words(board), self._clean(board, ticket["project"], {k: v for k, v in given.items() if k in SETTABLE - {"project", "parent"}}, ticket)
        out: dict[str, dict] = {}
        for c in sorted(after, key=lambda c: c["at"] or 0):
            for x in c["changes"]:
                if not isinstance(x, dict) or (_when(x.get("rev")) or 0) <= revision:
                    continue
                field = str(x.get("field") or "")
                if field.startswith("custom:"):
                    i = field[7:]
                    if i not in _dict(given.get("custom")):
                        continue
                    mine, theirs = new["custom"].get(i), (ticket.get("custom") or {}).get(i)
                    said = lambda v: rules.said_custom(self._field(board, ticket["project"], i), v, self.people())  # noqa: E731,B023
                elif field in new and field != "rank":
                    mine, theirs = new[field], ticket.get(field)
                    said = lambda v: v if field == "body" else words.said(field, v)  # noqa: E731,B023
                else:
                    continue
                if (mine or None) != (theirs or None):
                    out[field] = {"field": field, "label": _text(x.get("label"), 255), "mine": said(mine), "theirs": said(theirs), "by": c["actor"], "at": c["at"]}
        return list(out.values())

    @staticmethod
    def _field(board: Board, project: str, i: str) -> dict:
        return next((f for f in rules.fields_of(board.setting(project, "FIELD")) if str(f["id"]) == i), {})

    def _refuse(self, access: Access, ticket: Mapping[str, Any], roles: Iterable[str]) -> None:
        """A TicketError unless the person may change these items."""
        roles = set(roles)
        if access.work or not roles:
            return
        if same_user(ticket["reporter"], self.user) and not finished(ticket) and roles <= REPORTERS:
            return
        names = "・".join(rules.FIELD_NAMES.get(r, r) for r in sorted(roles - REPORTERS) or sorted(roles))
        raise TicketError(f"{names}を変更できるのは、プロジェクトの「進める人」と担当の本人のみ")

    def _planned(self, board: Board, ticket: Mapping[str, Any], given: Mapping[str, Any], note: str = "") -> Optional[dict[str, Any]]:
        """The write a change of `ticket` needs (None: nothing changes): {ticket, values, record, ran}."""
        now, access = self.now(), self._access(board, ticket)
        project = id_of(given.get("project")) or ticket["project"]
        moved = project != ticket["project"]
        given = {k: v for k, v in given.items() if k not in ONLY_NEW}
        base: dict[str, Any] = dict(ticket)
        values: dict[str, Any] = {}
        if moved:
            if board.access.get(project) is None or not board.access[project].create:
                raise TicketError("移動先のプロジェクトのチケットは作成不可")
            self._refuse(access, ticket, ["project"])
            values = self._moved(board, ticket, project)
            base |= values
        new = {**values, **self._clean(board, project, {k: v for k, v in given.items() if k != "project"}, base)}
        if moved:
            new["project"] = project
        self._plan_level(board, ticket, given, project, moved, new)
        changed = {k: v for k, v in new.items() if (v if v not in ("", []) else None) != (ticket.get(k) if ticket.get(k) not in ("", []) else None)}
        self._refuse(access, ticket, changed)
        if "start" in changed or "due" in changed:
            start, due = new.get("start", ticket.get("start")), new.get("due", ticket.get("due"))
            if start and due and start > due:
                raise TicketError("開始が期限より後")
        if not changed:
            return None
        changed, own, gate, after, ran = self._plan_flow(board, ticket, project, moved, new, changed)
        changed |= self._clock(board, project, ticket, after, now)
        revision = ticket["revision"] + 1
        words = self._words(board, self._numbers([ticket.get("parent"), changed.get("parent")]) if "parent" in changed else {})
        items = self._items(board, project, ticket, changed, words, revision)
        changed |= {"revision": revision, "activityAt": now}
        # (初動: someone else did something, or the one who reported it began it.)
        if ticket.get("respondedAt") is None and set(changed) - {"rank", "revision", "activityAt"} and (
                not same_user(ticket["reporter"], self.user) or changed.get("stateClass", TODO) != TODO):
            changed["respondedAt"] = now
        record = {"ticket": ticket["id"], "project": project, "action": "UPDATE", "actor": self.user, "at": now, "changes": items,
                  "fromState": ticket["state"] if "state" in changed else "", "toState": changed.get("state", ""),
                  "note": "。".join(x for x in (note, ran.note()) if x)}
        for text in ran.refused:
            self._note(text)
        # (What a 自動化 finished starts no others: only what the person did.)
        finishing = bool(own) and not finished(ticket) and gate.states[own]["stateClass"] == DONE and changed.get("stateClass") == DONE
        return {"ticket": ticket, "values": changed, "record": record if items or note or ran.refused else None, "ran": ran, "finished": finishing}

    def _plan_flow(self, board: Board, ticket: Mapping[str, Any], project: str, moved: bool, new: dict, changed: dict) -> tuple:
        """The order of the states, 承認 as the project asks it, the 自動化 of the change, and what a state needs of the ticket."""
        events = [*(["STATE"] if "state" in changed else []), *(["ASSIGN"] if changed.get("assignee") else [])]
        own, gate = changed.get("state"), self._gate(board, project)
        why = gate.order(ticket["state"], own) if own and not moved else ""
        if why:
            raise TicketError(why)

        def asked(kind: str) -> dict[str, Any]:
            """承認 as the project asks it of a ticket of another kind (or from another project)."""
            needs = rules.needs_approval(gate.approval, kind)
            return {"approval": "NEEDED" if needs else ""} if needs != bool(ticket.get("approval")) else {}

        if "kind" in changed or moved:
            changed |= asked(new.get("kind", ticket.get("kind") or ""))
        after = {**ticket, **changed, "stateClass": (gate.states.get(own or ticket["state"]) or ticket).get("stateClass") or TODO}
        ran = rules.effects(self._rules(board, project), events, after, gate)
        if ran.set:
            changed |= {k: v for k, v in self._by_rules(board, project, ran, after).items() if v != after.get(k)}
            if "kind" in ran.set:
                changed |= asked(changed.get("kind", after["kind"]))
            changed = {k: v for k, v in changed.items() if v != ticket.get(k)}
        after = {**ticket, **changed}
        why = gate.entry(own, after) if own else ""
        if why:
            raise TicketError(why)
        return changed, own, gate, after, ran

    def _plan_level(self, board: Board, ticket: Mapping[str, Any], given: Mapping[str, Any], project: str, moved: bool,
                    new: dict) -> None:
        """機密区分: never below the parent's and the attachments', and within what the project takes."""
        if "level" in new or new.get("parent"):
            asked = new.get("level", ticket.get("level") or "")
            new["level"] = self._kept_level(asked, new.get("parent", ticket.get("parent")) or "", ticket["oid"] if "level" in new else None)
            if "level" in given and new["level"] != asked:
                self._note(f"機密区分は「{classification.own(rules.TICKET, new['level'])}」（親チケット・添付の区分より下は選択不可）")
        was, level = ticket.get("level") or "", new.get("level", ticket.get("level") or "")
        if moved or rules.raised(was, level) != was:
            self._within(board.projects[project], level)

    @staticmethod
    def _option(board: Board, i: str) -> str:
        return board.options[i]["name"] if i in board.options else i or "なし"

    def _numbers(self, ids: Iterable[Optional[str]]) -> dict[str, str]:
        return {r["id"]: f"{r['no']} {r['title']}" for r in self.tables.found("url", "id", [i for i in ids if i], ("id", "no", "title"))}

    def _items(self, board: Board, project: str, ticket: Mapping[str, Any], changed: Mapping[str, Any], words: rules.Words, revision: int) -> list[dict]:
        """The items changed as the 変更の記録 keeps them (the order of FIELD_NAMES; 並び順 is not told)."""
        out = []
        for field, label in rules.FIELD_NAMES.items():
            if field not in changed or field in ("rank", "spent"):
                continue
            if field == "custom":
                old, new = ticket.get("custom") or {}, changed["custom"] or {}
                for i in dict.fromkeys([*old, *new]):
                    if old.get(i) != new.get(i):
                        f = self._field(board, project, i)
                        out.append({"field": f"custom:{i}", "label": f.get("name") or i, "from": old.get(i), "to": new.get(i), "rev": revision,
                                    "fromText": rules.said_custom(f, old.get(i), self.people()), "toText": rules.said_custom(f, new.get(i), self.people())})
                continue
            old, new = ticket.get(field), changed[field]
            long = field == "body"
            out.append({"field": field, "label": label, "from": None if long else old, "to": None if long else new, "rev": revision,
                        "fromText": _text(old, 4000, True) if long else words.said(field, old), "toText": _text(new, 4000, True) if long else words.said(field, new)})
        return out

    def _moved(self, board: Board, ticket: Mapping[str, Any], project: str) -> dict[str, Any]:
        """A ticket moved to another project: the state, kind and part of the same name there (the state: else the first of its class)."""
        def named(kind: str, i: str) -> str:
            name = board.options[i]["name"] if i in board.options else ""
            return next((o["id"] for o in board.of(project, kind) if o["name"] == name), "")

        states = board.states(project)
        if not states:
            raise TicketError("移動先のプロジェクトに状態なし")
        state = named(STATE, ticket["state"]) or next((s["id"] for s in states if s["stateClass"] == ticket["stateClass"]), states[0]["id"])
        kinds = board.of(project, KIND)
        return {"state": state, "kind": named(KIND, ticket.get("kind") or "") or (kinds[0]["id"] if kinds else ""), "part": named(PART, ticket.get("part") or ""),
                "sprint": "", "release": "", "custom": {}}

    def _clock(self, board: Board, project: str, ticket: Mapping[str, Any], after: Mapping[str, Any], now: int, again: bool = False) -> dict[str, Any]:
        """The state's class, 完了 and the clocks of 目標の時間 as the change leaves them (`again`: the state is the same, its 区分 not)."""
        out: dict[str, Any] = {}
        state = board.options.get(after["state"])
        sla, paused = board.setting(project, "SLA"), ticket.get("pausedMinutes") or 0.0
        if (again or after["state"] != ticket["state"]) and state is not None:
            done, was = state["stateClass"] == DONE, finished(ticket)
            out["stateClass"] = state["stateClass"]
            if done != was:
                out["closedAt"] = now if done else None
            stands = state["pauses"] and not done
            if ticket.get("pausedAt") and not stands:
                paused += rules.minutes_between(ticket["pausedAt"], now, rules.hours_of(sla))
                out |= {"pausedAt": None, "pausedMinutes": round(paused, 1)}
            elif stands and not ticket.get("pausedAt"):
                out["pausedAt"] = now
        if "pausedMinutes" in out or after["priority"] != ticket.get("priority") or project != ticket["project"]:
            response, resolve = rules.dues(sla, after["priority"], ticket["reportedAt"] or now, paused)
            out |= {"responseDue": response, "resolveDue": resolve}
        return {k: v for k, v in out.items() if v != ticket.get(k)}

    def _put(self, planned: Sequence[Mapping[str, Any]]) -> None:
        """Changes planned written together: the tickets, then their records."""
        self._write("url", updates=[(p["ticket"]["oid"], p["values"]) for p in planned])
        for p in planned:
            self._own()[p["ticket"]["id"]] = p["values"].get("activityAt") or self.now()
        self._record([p["record"] for p in planned if p.get("record")])
        for p in planned:
            if p.get("ran") is not None:
                self._after(p["ran"], {**p["ticket"], **p["values"]})
        done = [p["ticket"] for p in planned if p.get("finished")]
        if done:
            self._others(done)

    def bulk(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """The same change on many tickets; those that cannot take it are told, the others written."""
        ids = [i for i in dict.fromkeys(id_of(i) for i in body.get("ids") or []) if i]
        if not ids or len(ids) > BULK_MAX:
            raise TicketError(f"チケットを 1〜{BULK_MAX} 件選択")
        given, add, remove = _dict(body.get("set")), _names(body.get("addLabels")), set(_names(body.get("removeLabels")))
        note = _text(body.get("note"), 1000, True)
        with _writing:
            board = self.board()
            tickets = {t["id"]: t for t in unique(self.tables.found("url", "id", ids))}
            planned, refused, after = [], [], []
            for i in ids:
                ticket = tickets.get(i)
                try:
                    if ticket is None or not self._seen(board, ticket):
                        raise TicketError("チケットなし")
                    own = {**given, **({"labels": [x for x in [*ticket["labels"], *(a for a in add if a not in ticket["labels"])] if x not in remove]}
                                       if add or remove else {})}
                    one = self._planned(board, ticket, own, note)
                except TicketError as error:
                    refused.append({"id": i, "no": (ticket or {}).get("no") or "", "why": str(error)})
                    continue
                if one is not None:
                    planned.append(one)
                after.append({**ticket, **(one["values"] if one else {})})
            if planned:
                self._put(planned)
            return self._answer(rows=self._values(after), refused=refused)

    # ---- コメント ------------------------------------------------------------------------------------------

    def _mentions(self, board: Board, text: str, ticket: Mapping[str, Any] = {}) -> list[str]:  # noqa: B006
        """The people named with `@` (a user name or a shown name: the longest that fits, so 「@yamadaさん」 too)."""
        people = self.people().with_users([*(m for p in board.projects.values() for m in p["managers"]), ticket.get("reporter") or "", ticket.get("assignee") or ""])
        names = sorted({**{u.casefold(): u for u in people.names}, **{n.casefold(): u for u, n in people.names.items()}}.items(), key=lambda x: -len(x[0]))
        out = []
        for m in re.finditer("[@＠]", text):
            rest = text[m.end():m.end() + 100].casefold()
            user = next((u for n, u in names if n and rest.startswith(n)), None)
            if user is not None and user not in out:
                out.append(user)
        return out

    def comment(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with _writing:
            board = self.board()
            ticket = self._open(body.get("ticket"), board)
            text = text_of(body.get("body"))
            room = self.tables["comments"].room("body", 10000)
            files = [str(int(x)) for x in body.get("files") or [] if _when(x) is not None][:50]
            if not text and not files:
                raise TicketError("コメントを入力")
            if len(text) > room:
                raise TicketError(f"コメントが長すぎ（{len(text):,} 文字。{room:,} 文字まで）")
            now, i = self.now(), asked_id(body.get("newId"), HEADS["comments"]) or new_id(HEADS["comments"])
            row = {"id": i, "ticket": ticket["id"], "project": ticket["project"], "body": text, "author": self.user, "at": now,
                   "mentions": self._mentions(board, text, ticket), "files": files}
            old = next(iter(self.tables.rows("comments", self.tables.equals("comments", "id", i))), None)
            if old is None:
                self._write("comments", adds=[row])
            elif not same_user(old["author"], self.user) or old["ticket"] != ticket["id"]:
                raise TicketError("コメントを編集できるのは投稿した本人のみ")
            elif old["body"] != text or files and old["files"] != files:  # (written before, its answer lost: as it is sent now)
                self._write("comments", updates=[(old["oid"], {k: row[k] for k in ("body", "mentions", *(["files"] if files else []))})])
            if old is None or (ticket.get("activityAt") or 0) < (old["at"] or 0):  # (what follows a comment was not done yet)
                values: dict[str, Any] = {"activityAt": now}
                if ticket.get("respondedAt") is None and not same_user(ticket["reporter"], self.user):
                    values["respondedAt"] = now
                self._write("url", updates=[(ticket["oid"], values)])
                self._own()[ticket["id"]] = now
                if not self._watching(ticket):
                    self._watch(ticket["id"], self.user, watching=True)
                self._run(board, {**ticket, **values}, "COMMENT", *(["REPLY"] if same_user(ticket["reporter"], self.user) else []))
            return self._answer(comment={"id": i, "author": self.user, "body": text, "at": now, "editedAt": None, "mentions": row["mentions"],
                                         "files": [int(x) for x in files], "mine": True, "canDelete": True})

    def _run(self, board: Board, ticket: Mapping[str, Any], *events: str, only: str = "", told: Sequence[Mapping[str, Any]] = ()) -> Optional[dict[str, Any]]:
        """
        The 自動化 (`only`: one of them) of events that change nothing on the ticket themselves (コメント・承認・期限切れ…),
        written as MIKAGE's change with `told` (what happened to its data) before it; what changed on the ticket (None: none ran).
        """
        if (board.projects.get(ticket["project"]) or {"archived": True})["archived"]:
            return None
        found = [(s["name"], s["body"]) for s in board.many(ticket["project"], "RULE") if only in ("", s["id"])]
        ran = rules.effects(found, events, ticket, self._gate(board, ticket["project"]))
        if not ran.names:
            return None
        now = self.now()
        values = {k: v for k, v in self._by_rules(board, ticket["project"], ran, ticket).items() if v != ticket.get(k)}
        if values or told or ran.refused:
            after = {**ticket, **values}
            values |= self._clock(board, ticket["project"], ticket, after, now)
            revision = ticket["revision"] + 1
            items = [*told, *self._items(board, ticket["project"], ticket, values, self._words(board), revision)]
            state = {"fromState": ticket["state"], "toState": values["state"]} if "state" in values else {}
            values = {**values, "revision": revision, "activityAt": now} if values else {}
            if values:
                self._write("url", updates=[(ticket["oid"], values)])
            self._record([{"ticket": ticket["id"], "project": ticket["project"], "action": "AUTO", "actor": self.user, "at": now, "changes": items, **state,
                           "note": ran.note()}])
        self._after(ran, ticket)
        return values

    def _others(self, done: Sequence[Mapping[str, Any]]) -> None:
        """
        The 自動化 of the tickets that waited for those a person just finished: the 親チケット whose サブチケット are all
        finished (CHILDREN), and those whose 「先に終わらせる」 are (UNBLOCKED). One step only, and never what was asked for that fails.
        """
        t, board = self.tables, self.board()
        wanted = {key for s in board.settings.values() if s["type"] == "RULE" and s["active"] and (key := rules.key_of(s["body"])) in ("CHILDREN", "UNBLOCKED")}
        waiting: dict[str, list[str]] = {}
        try:
            if "CHILDREN" in wanted:
                for i in dict.fromkeys(p["parent"] for p in done if p.get("parent")):
                    if all(finished(c) for c in unique(t.rows("url", t.equals("url", "parent", i), ("id", "stateClass")))):
                        waiting.setdefault(i, []).append("CHILDREN")
            if "UNBLOCKED" in wanted:
                blocks = t.equals("links", "type", "BLOCKS")
                after = {r["to"] for where in t.is_in("links", "ticket", [p["id"] for p in done]) for r in t.rows("links", f"{blocks} AND {where}", ("ticket", "to"))}
                by, still = self._blockers(sorted(after))
                for i in sorted(after):
                    if not set(by.get(i, [])) & still:
                        waiting.setdefault(i, []).append("UNBLOCKED")
            for ticket in unique(t.found("url", "id", waiting)):
                if finished(ticket):
                    continue
                values = self._run(board, ticket, *waiting[ticket["id"]])
                if values and "state" in values:
                    self._note(f"{ticket['no']} を「{self._option(board, values['state'])}」に変更（自動化）")
        except EsriError as error:
            self._note(f"保存済み。他のチケットの自動化のみ失敗: {error}")

    def _comment(self, i: Any) -> dict[str, Any]:
        rows = self.tables.rows("comments", self.tables.equals("comments", "id", id_of(i))) if id_of(i) else []
        if not rows:
            raise TicketError("コメントなし（削除済み）")
        return rows[0]

    def comment_edit(self, body: Mapping[str, Any]) -> dict[str, Any]:
        c, text = self._comment(body.get("id")), text_of(body.get("body"))
        if not same_user(c["author"], self.user):
            raise TicketError("コメントを編集できるのは投稿した本人のみ")
        if not text:
            raise TicketError("コメントを入力")
        if len(text) > self.tables["comments"].room("body", 10000):
            raise TicketError("コメントが長すぎ")
        self._write("comments", updates=[(c["oid"], {"body": text, "editedAt": self.now(), "mentions": self._mentions(self.board(), text)})])
        return self._answer()

    def comment_delete(self, body: Mapping[str, Any]) -> dict[str, Any]:
        c, board = self._comment(body.get("id")), self.board()
        if not same_user(c["author"], self.user) and not board.access.get(c["project"], Access(manage=self.developer)).manage:
            raise TicketError("コメントを削除できるのは、投稿した本人とプロジェクトの管理者のみ")
        self._write("comments", deletes=[c["oid"]])
        return self._answer()

    # ---- 添付 ------------------------------------------------------------------------------------------------

    def _attach(self) -> Files:
        if self.files is None or not self.tables.attachments:
            raise TicketError("この環境では添付ファイルを使用不可（サービスの添付が無効）")
        return self.files

    def _files(self, oid: int) -> list[dict[str, Any]]:
        found = self.client.ask(f"{self.tables.url('url')}/{oid}/attachments", {})
        return [{"id": int(a["id"]), "name": text_of(a.get("name")), "type": text_of(a.get("contentType")), "size": int(a.get("size") or 0)}
                for a in found.get("attachmentInfos") or [] if isinstance(a, dict) and isinstance(a.get("id"), (int, float))]

    def attach(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """{ticket, name, data (base64)}: the file attached to the ticket's row. (QGIS's dock gives the `bytes` themselves.)"""
        files, board = self._attach(), self.board()
        ticket = self._open(body.get("ticket"), board)
        if not self._access(board, ticket).work and not same_user(ticket["reporter"], self.user):
            raise TicketError("添付できるのは、プロジェクトの「進める人」・担当・報告した本人のみ")
        name = re.sub(r'[\\/:*?"<>|\r\n]', "_", _text(body.get("name"), 200)) or "添付"
        data = body.get("bytes")
        if not isinstance(data, bytes):
            try:
                data = base64.b64decode(str(body.get("data") or ""), validate=True)
            except (binascii.Error, ValueError):
                raise TicketError("ファイルの内容は読み込み不可") from None
        if not data or len(data) > FILE_MAX:
            raise TicketError(f"添付は 1 ファイル {FILE_MAX // 1024 // 1024} MB まで" if data else "空のファイルは添付不可")
        # (A ticket is never below its files: the mark before the name, and what QGIS's dock says of its picture of the screen.)
        was = level = ticket.get("level") or ""
        if self._keeps_level():
            mark = classification.current().of_mark(name)
            own = rules.raised("", mark.value if mark is not None else "", _text(body.get("level"), 400))
            level = rules.raised(was, own)
            why = self._over(board.projects.get(ticket["project"], {}), own) if level != was else ""
            if why:
                raise TicketError(f"「{name}」は「{classification.own(rules.TICKET, own)}」のため添付不可。{why}")
        answer = _dict(files.post(f"{self.tables.url('url')}/{ticket['oid']}/addAttachment", name, data).get("addAttachmentResult"))
        if not answer.get("success") or _when(answer.get("objectId")) is None:
            why = text_of(_dict(answer.get("error")).get("description"))
            raise TicketError(f"「{name}」の添付をサーバーが拒否{f': {why}' if why else '（サービスで許可していない種類のファイルなど）'}")
        file, now = int(answer["objectId"]), self.now()
        values: dict[str, Any] = {"activityAt": now}
        records = [{"ticket": ticket["id"], "project": ticket["project"], "action": "ATTACH", "actor": self.user, "at": now,
                    "changes": [{"field": "file", "label": "添付", "to": file, "toText": name}]}]
        if level != was:
            values |= {"level": level, "revision": ticket["revision"] + 1}
            records.append({"ticket": ticket["id"], "project": ticket["project"], "action": "AUTO", "actor": self.user, "at": now, "note": "添付の区分",
                            "changes": self._items(board, ticket["project"], ticket, {"level": level}, self._words(board), ticket["revision"] + 1)})
            self._note(f"添付に合わせて、機密区分を「{classification.own(rules.TICKET, level)}」に変更")
        self._write("url", updates=[(ticket["oid"], values)])
        self._own()[ticket["id"]] = now
        self._record(records)
        # (The files a report is sent with are part of it, not something done to it.)
        if not same_user(ticket["reporter"], self.user) or now - (ticket["reportedAt"] or 0) > SENDING:
            self._run(board, {**ticket, **values}, "ATTACH")
        found = next((f for f in self._files(ticket["oid"]) if f["id"] == file), {"id": file, "name": name, "type": "", "size": len(data)})
        return self._answer(file=found)

    def file(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """{ticket, id}: an attached file ({name, type, data: base64, bytes})."""
        files = self._attach()
        ticket = self._open(ask.get("ticket"), self.board())
        i = _when(_number(ask.get("id")))
        found = next((f for f in self._files(ticket["oid"]) if f["id"] == i), None)
        if found is None:
            raise TicketError("添付なし（削除済み）")
        data = files.get(f"{self.tables.url('url')}/{ticket['oid']}/attachments/{url_quote(str(i))}")
        return {"name": found["name"], "type": found["type"], "data": base64.b64encode(data).decode("ascii")}

    def detach(self, body: Mapping[str, Any]) -> dict[str, Any]:
        self._attach()
        board = self.board()
        ticket, i = self._open(body.get("ticket"), board), _when(body.get("id"))
        if not self._access(board, ticket).work and not same_user(ticket["reporter"], self.user):
            raise TicketError("添付を削除できるのは、プロジェクトの「進める人」・担当・報告した本人のみ")
        found = next((f for f in self._files(ticket["oid"]) if f["id"] == i), None)
        if found is not None:
            self.client.ask(f"{self.tables.url('url')}/{ticket['oid']}/deleteAttachments", {"attachmentIds": str(i)})
            self._record([{"ticket": ticket["id"], "project": ticket["project"], "action": "ATTACH", "actor": self.user, "at": self.now(),
                           "changes": [{"field": "file", "label": "添付", "from": i, "fromText": found["name"], "toText": ""}]}])
        return self._answer()

    # ---- つながり --------------------------------------------------------------------------------------------

    def link(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with _writing:
            board = self.board()
            ticket, kind = self._open(body.get("ticket"), board), str(body.get("type") or "")
            if not self._access(board, ticket).work and not same_user(ticket["reporter"], self.user):
                raise TicketError("つながりを変更できるのは、プロジェクトの「進める人」・担当・報告した本人のみ")
            now, i = self.now(), asked_id(body.get("newId"), HEADS["links"]) or new_id(HEADS["links"])
            row: dict[str, Any] = {"id": i, "ticket": ticket["id"], "type": kind, "user": self.user, "at": now}
            if kind == "ITEM":
                item = _dict(body.get("item"))
                row |= {"itemKind": _text(item.get("kind"), 16), "itemId": _text(item.get("id"), 255), "itemName": _text(item.get("name"), 1000)}
                if not row["itemKind"] or not row["itemId"]:
                    raise TicketError("つながりに追加するデータを選択")
                said = row["itemName"] or row["itemId"]
                same = [r for r in self.tables.rows("links", self.tables.equals("links", "ticket", ticket["id"])) if r["itemKind"] == row["itemKind"] and r["itemId"] == row["itemId"]]
            elif kind in ("BLOCKS", "DUPLICATE", "RELATED"):
                other = self._open(body.get("to"), board)
                if other["id"] == ticket["id"]:
                    raise TicketError("自分自身とのつながりは追加不可")
                row["to"], said = other["id"], f"{other['no']} {other['title']}"
                near = self.tables.rows("links", self.tables.equals("links", "type", kind), limit=20000)
                same = [r for r in near if (r["ticket"], r["to"]) == (ticket["id"], other["id"]) or kind != "BLOCKS" and (r["to"], r["ticket"]) == (ticket["id"], other["id"])]
                if kind == "BLOCKS" and _reaches(near, other["id"], ticket["id"]):
                    raise TicketError("順番が循環するため、つながりは追加不可")
            else:
                raise TicketError("つながりの種類が不明")
            if not same:
                self._write("links", adds=[row])
                self._touch(ticket, now)
                self._record([{"ticket": ticket["id"], "project": ticket["project"], "action": "LINK", "actor": self.user, "at": now,
                               "changes": [{"field": "link", "label": LINK_NAMES[kind], "to": row.get("to") or row.get("itemId"), "toText": said}]}])
            return self._answer()

    def unlink(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with _writing:
            board, i = self.board(), id_of(body.get("id"))
            rows = self.tables.rows("links", self.tables.equals("links", "id", i)) if i else []
            for r in rows[:1]:
                ticket = self._open(r["ticket"], board)
                if not self._access(board, ticket).work and not same_user(r.get("user") or "", self.user):
                    raise TicketError("つながりを解除できるのは、プロジェクトの「進める人」・担当・追加した本人のみ")
                self._write("links", deletes=[x["oid"] for x in rows])
                self._touch(ticket, self.now())
                said = r.get("itemName") or r.get("itemId") or next(iter(self._numbers([r.get("to")]).values()), "")
                self._record([{"ticket": ticket["id"], "project": ticket["project"], "action": "LINK", "actor": self.user, "at": self.now(),
                               "changes": [{"field": "link", "label": LINK_NAMES.get(r["type"], "つながり"), "fromText": said, "toText": ""}]}])
            return self._answer()

    def _touch(self, ticket: Mapping[str, Any], now: int, **more: Any) -> None:
        self._write("url", updates=[(ticket["oid"], {"activityAt": now, **more})])
        self._own()[ticket["id"]] = now

    # ---- ウォッチ・既読・自分も同じ -------------------------------------------------------------------------------

    def _watch(self, ticket: str, user: str, **values: Any) -> None:
        """The person's row on a ticket made to hold `values` (watching, same, readAt)."""
        t = self.tables
        f = t.field("watches", "user")
        rows = t.rows("watches", f"{t.equals('watches', 'ticket', ticket)} AND UPPER({f}) = {quote(user.upper())}")
        if rows:
            changed = {k: v for k, v in values.items() if rows[0].get(k) != v}
            if changed or len(rows) > 1:
                self._write("watches", updates=[(rows[0]["oid"], changed)] if changed else [], deletes=[r["oid"] for r in rows[1:]])
        else:
            self._write("watches", adds=[{"id": new_id(HEADS["watches"]), "ticket": ticket, "user": user, "watching": False, "same": False, **values}])
        self._forget_watches()

    def watch(self, body: Mapping[str, Any]) -> dict[str, Any]:
        ticket, on = self._open(body.get("ticket"), self.board()), bool(body.get("on"))
        self._watch(ticket["id"], self.user, watching=on)
        return {"watching": on}

    def read(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """
        The person opened a ticket: read until now, one they watch and (`told`: a notice of it is unread) any other. One they never
        watched keeps a row beside the 「すべて既読」's (`*` and the ticket): a row of the ticket itself would stop its notices to them
        once they are its 担当.
        """
        ticket = self._find(body.get("ticket"), ("id", "reporter", "assignee", "activityAt"))
        row, told = self._watch_rows().get(ticket["id"]), body.get("told") is True
        if self._watching(ticket):
            if told or ((row or {}).get("readAt") or 0) < (ticket["activityAt"] or 0):
                self._watch(ticket["id"], self.user, watching=True, readAt=self.now())
        elif told:
            self._watch(ticket["id"] if row is not None else ALL_NOTICES + ticket["id"], self.user, readAt=self.now())
        return {}

    def same(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """「自分も同じ」 on another's error: counted once a person, and watched."""
        with _writing:
            ticket = self._find(body.get("ticket"))
            if ticket["project"] != self.settings.feedback_project:
                ticket = self._open(ticket["id"], self.board())
            row = self._watch_rows().get(ticket["id"])
            count = ticket.get("sameCount") or 0
            if not (row or {}).get("same"):
                count += 1
                self._watch(ticket["id"], self.user, watching=True, same=True)
                self._touch(ticket, self.now(), sameCount=count)
                self._record([{"ticket": ticket["id"], "project": ticket["project"], "action": "SAME", "actor": self.user, "at": self.now(), "changes": [],
                               "note": _text(body.get("note"), 1000, True)}])
            return {"count": count}

    # ---- 作業時間 --------------------------------------------------------------------------------------------

    def _spent(self, ticket: Mapping[str, Any]) -> float:
        rows = unique(self.tables.rows("works", self.tables.equals("works", "ticket", ticket["id"]), ("id", "hours")))
        spent = round(sum(r["hours"] or 0 for r in rows), 2)
        self._touch(ticket, self.now(), spent=spent)
        return spent

    def work(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with _writing:
            board = self.board()
            ticket, hours = self._open(body.get("ticket"), board), _amount(body.get("hours"))
            if not self._access(board, ticket).work:
                raise TicketError("作業時間を記録できるのは、プロジェクトの「進める人」と担当のみ")
            if hours is None or not 0 < hours <= 1000:
                raise TicketError("作業時間は 0 より大きい時間で指定（1.5 = 1 時間半）")
            i = asked_id(body.get("newId"), HEADS["works"]) or new_id(HEADS["works"])
            old = next(iter(self.tables.rows("works", self.tables.equals("works", "id", i))), None)
            values = {"at": _when(body.get("at")) or (old or {}).get("at") or self.now(), "hours": hours, "note": _text(body.get("note"), 1000, True)}
            if old is None:
                self._write("works", adds=[{"id": i, "ticket": ticket["id"], "project": ticket["project"], "user": self.user, **values}])
            elif not same_user(old["user"], self.user) or old["ticket"] != ticket["id"]:
                raise TicketError("作業時間を編集できるのは記録した本人のみ")
            elif any((old.get(k) or "") != (v or "") for k, v in values.items()):  # (written before, its answer lost: as it is sent now)
                self._write("works", updates=[(old["oid"], values)])
            spent = self._spent(ticket)
            if old is None or spent != (ticket.get("spent") or 0):
                self._run(board, {**ticket, "spent": spent}, "WORK")
            return self._answer(spent=spent)

    def work_delete(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with _writing:
            board, i = self.board(), id_of(body.get("id"))
            rows = self.tables.rows("works", self.tables.equals("works", "id", i)) if i else []
            if not rows:
                return self._answer(spent=None)
            ticket = self._open(rows[0]["ticket"], board)
            if not same_user(rows[0]["user"], self.user) and not self._access(board, ticket).manage:
                raise TicketError("作業時間を削除できるのは、記録した本人とプロジェクトの管理者のみ")
            self._write("works", deletes=[r["oid"] for r in rows])
            return self._answer(spent=self._spent(ticket))

    # ---- 承認 ------------------------------------------------------------------------------------------------

    def approval(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with _writing:
            board, action, note = self.board(), body.get("action"), _text(body.get("note"), 1000, True)
            ticket = self._open(body.get("ticket"), board)
            setting, access = board.setting(ticket["project"], "APPROVAL"), self._access(board, ticket)
            now, state = self.now(), ticket.get("approval") or ""
            if not rules.needs_approval(setting, ticket.get("kind") or ""):
                raise TicketError("このチケットに承認は不要")
            if action == "request":
                if not access.work and not same_user(ticket["reporter"], self.user):
                    raise TicketError("承認を申請できるのは、プロジェクトの「進める人」・担当・報告した本人のみ")
                if state not in ("", "NEEDED", "RETURNED"):
                    raise TicketError(f"すでに{rules.APPROVAL_NAMES[state]}")
                new = "WAITING"
            elif action in ("approve", "return"):
                if state != "WAITING":
                    raise TicketError("承認待ちではない（最新を取得）")
                changes = sorted(self.tables.rows("changes", self.tables.equals("changes", "ticket", ticket["id"])), key=lambda c: c["at"] or 0)
                asked = next((c["actor"] for c in reversed(changes) if c["action"] == "REQUEST"), "")
                if not rules.approver(setting, self.user, self.people().my_teams, access.manage):
                    raise TicketError("承認できるのは、プロジェクトの「承認者」のみ")
                if same_user(asked, self.user) and not setting.get("self"):
                    raise TicketError("申請した本人は承認できない")
                if action == "return" and not note:
                    raise TicketError("差し戻す理由を入力")
                have = {a["user"].upper() for a in self._approvals(changes)} | {self.user.upper()}
                new = "RETURNED" if action == "return" else "APPROVED" if len(have) >= rules.approvals_needed(setting) else "WAITING"
            else:
                raise TicketError("操作が不明")
            values = {"approval": new, "activityAt": now, "revision": ticket["revision"] + 1}
            self._write("url", updates=[(ticket["oid"], values)])
            self._own()[ticket["id"]] = now
            self._record([{"ticket": ticket["id"], "project": ticket["project"], "action": {"request": "REQUEST", "approve": "APPROVE", "return": "RETURN"}[action],
                           "actor": self.user, "at": now, "note": note, "changes": [] if new == state else [
                               {"field": "approval", "label": "承認", "from": state, "to": new, "fromText": rules.APPROVAL_NAMES[state], "toText": rules.APPROVAL_NAMES[new]}]}])
            ticket = {**ticket, **values}
            if new in ("APPROVED", "RETURNED"):
                ticket |= self._run(board, ticket, new) or {}
            return self._answer(ticket=self._values([ticket])[0])

    # ---- プロジェクト --------------------------------------------------------------------------------------------

    def project_save(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """A project made (by anyone: they are its first 管理者) or changed by its 管理者, its choices with it."""
        with _writing:
            board, given = self.board(fresh=True), _dict(body.get("set"))
            i = id_of(body.get("id"))
            new = not i
            i = i or asked_id(body.get("newId"), HEADS["projects"]) or new_id(HEADS["projects"])
            old = board.projects.get(i)  # (a new one's, there already: made, its answer lost)
            if old is None and not new:
                raise TicketError("プロジェクトなし（最新を取得）")
            if old is not None and not board.access[i].manage:
                raise TicketError("プロジェクトの設定を変更できるのは、プロジェクトの管理者のみ")
            values = self._project_values(given, old)
            wanted = body.get("options") if isinstance(body.get("options"), list) else None
            if new:
                template = template_of(body.get("template"))
                values["managers"] = list({m.upper(): m for m in [self.user, *(values.get("managers") or [])]}.values())
                if wanted is None and (old is None or not any(o["project"] == i for o in board.options.values())):
                    values["template"], wanted = template.id, _template_options(template)
            if old is None:
                values = {"createAll": True, "workAll": True, "viewMode": "ALL", "order": max((p["order"] for p in board.projects.values()), default=0) + 1, **values,
                          "id": i, "template": template.id, "owner": self.user, "revision": 1, "archived": False}
                adds, _updates, _deletes = self._options(board, i, wanted, {})
                self._write("projects", adds=[values])
                self._write("options", adds=adds)
            else:
                self._project_change(board, old, values, wanted, {id_of(k): id_of(v) for k, v in _dict(body.get("moves")).items()}, _when(body.get("revision")))
            self._forget()
            board = self.board()
            return self._answer(project=self._project(board, i), options=board_options(board, i))

    def _project_change(self, board: Board, old: Mapping[str, Any], values: Mapping[str, Any], wanted: Optional[Sequence[Any]], moves: Mapping[str, str],
                        revision: Optional[int]) -> None:
        """A project's own values and (`wanted`) its choices as they are to be, its tickets kept right with them."""
        i, late = old["id"], revision is not None and revision < old["revision"]
        changed = {k: v for k, v in values.items() if v != old.get(k)}
        try:
            adds, updates, deletes = self._options(board, i, wanted, moves) if wanted is not None else ([], [], [])
        except TicketError:
            if not late:
                raise
        else:
            late = late and bool(changed or adds or updates or deletes)  # (the same again: saved before, its answer lost)
        if late:
            raise TicketError("他の人がプロジェクトの設定を保存済み（最新を取得して、再度変更）")
        if "managers" in changed and not changed["managers"]:
            raise TicketError("管理者を 1 人以上選択")
        if changed.get("maxLevel"):
            self._roomy({**old, **values})
        if wanted is not None:
            # (The tickets first: they are looked for by what is not right yet, so a save that failed half way can be made again.)
            after = board.with_options(updates)
            self._move_states(after, i, moves)
            self._keep_clocks(after, i)
        if adds or updates or deletes:
            self._write("options", adds=adds, updates=updates, deletes=deletes)
        if changed or adds or updates or deletes:
            self._write("projects", updates=[(board.oids["projects"][i], {**changed, "revision": old["revision"] + 1})])

    @staticmethod
    def _project(board: Board, i: str) -> dict[str, Any]:
        return {**board.projects[i], "can": board.access[i].value()}

    def _project_values(self, given: Mapping[str, Any], old: Optional[Mapping[str, Any]]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for role, value in given.items():
            if role == "name":
                out[role] = _text(value, 255)
            elif role == "description":
                out[role] = _text(value, 2000, True)
            elif role == "color":
                out[role] = value if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value) else color_of(value, "")
            elif role in ("createAll", "workAll", "archived"):
                out[role] = bool(value)
            elif role in ("createTeams", "workTeams", "managers"):
                out[role] = _names(value, 500)
                if len(",".join(out[role])) > self.tables["projects"].room(role, 4000):
                    raise TicketError("チームか人が多すぎ")
            elif role == "viewMode":
                out[role] = "MEMBERS" if value == "MEMBERS" else "ALL"
            elif role == "maxLevel":
                if self._keeps_level() and self.tables["projects"].has("maxLevel"):
                    most = classification.current().find(value) if _text(value, 400) else None
                    if _text(value, 400) and most is None:
                        raise TicketError(f"機密区分の上限「{_text(value, 64)}」が設定ファイルの一覧になし")
                    out[role] = classification.split(classification.kept(rules.TICKET, most.value))[0] if most is not None else ""
            elif role == "order":
                out[role] = _amount(value) or 0
        if not (out.get("name") or old and "name" not in out):
            raise TicketError("プロジェクトの名前を入力")
        merged = {"createAll": True, "workAll": True, **(old or {}), **out}
        for flag, teams, said in (("createAll", "createTeams", "作成できる人"), ("workAll", "workTeams", "進める人")):
            if not merged[flag] and not merged.get(teams):
                raise TicketError(f"「{said}」のチームを選択（全員の場合は「全員」）")
        return out

    def _roomy(self, project: Mapping[str, Any]) -> None:
        """Refuses a 上限 of 機密区分 that tickets of the project are above already."""
        t = self.tables
        rows = t.rows("url", t.equals("url", "project", project["id"]), ("id", "no", "level"), 100_000)
        over = [r["no"] for r in unique(rows) if self._over(project, r["level"])]
        if over:
            some = "・".join(over[:5]) + (" など" if len(over) > 5 else "")
            raise TicketError(f"機密区分の上限を超えるチケットが {len(over)} 件（{some}）。先にチケットの区分を下げるか、他のプロジェクトへ移動")

    def _options(self, board: Board, project: str, given: Sequence[Any], moves: Mapping[str, str]) -> tuple[list[dict], list[tuple[int, dict]], list[int]]:
        """(adds, updates, deletes) that make the project's choices `given`; one used by tickets is stopped rather than deleted."""
        have = {o["id"]: o for o in board.options.values() if o["project"] == project}
        adds, updates, rows, names = [], [], {}, set()
        for order, o in enumerate((o for o in given[:300] if isinstance(o, dict)), 1):
            kind, name = o.get("type"), _text(o.get("name"), 255)
            if kind not in (STATE, KIND, PART) or not name:
                raise TicketError("状態・種類・部品の名前を入力")
            active = o.get("active") is not False
            if active and (kind, name) in names:
                raise TicketError(f"同じ名前が 2 つ: {name}")
            if active:
                names.add((kind, name))
            limit = _when(o.get("limit"))
            row = {"project": project, "type": kind, "name": name, "color": color_of(o.get("color")), "order": order, "active": active,
                   "stateClass": (class_of(o.get("stateClass")) or TODO) if kind == STATE else "", "limit": limit if kind == STATE and limit and limit > 0 else None,
                   "pauses": kind == STATE and bool(o.get("pauses"))}
            i = id_of(o.get("id"))
            if i in have:
                rows[i] = row
                old = have[i]
                if any((old.get(k) or None) != (v or None) for k, v in row.items() if k != "active") or old["active"] != active:
                    updates.append((board.oids["options"][i], row))
            else:
                i = i if asked_id(i, HEADS["options"]) and i not in board.options else new_id(HEADS["options"])
                rows[i] = row
                adds.append({"id": i, **row})
        classes = {r["stateClass"] for r in rows.values() if r["type"] == STATE and r["active"]}
        if TODO not in classes or DONE not in classes:
            raise TicketError("状態には「未着手」と「完了」の区分が 1 つずつ以上必要")
        gone = [i for i in have if i not in rows and have[i]["active"]]
        for i in gone:
            to = moves.get(i)
            if have[i]["type"] == STATE and to and not (to in rows and rows[to]["type"] == STATE and rows[to]["active"]):
                raise TicketError("移動先の状態がこのプロジェクトになし")
        used = self._used(project, gone)
        lost = [have[i]["name"] for i in gone if have[i]["type"] == STATE and used.get(i) and not moves.get(i)]
        if lost:
            raise TicketError(f"チケットのある状態は、移動先を選択してから削除: {'・'.join(lost)}")
        # (Used before, or named in the 変更の記録: stopped, so that its name is still said.)
        updates += [(board.oids["options"][i], {"active": False}) for i in gone if used.get(i)]
        return adds, updates, [board.oids["options"][i] for i in gone if not used.get(i)]

    def _used(self, project: str, options: Sequence[str]) -> dict[str, int]:
        """How many tickets of the project each of `options` is on."""
        if not options:
            return {}
        rows = self.tables.rows("url", self.tables.equals("url", "project", project), ("state", "kind", "part"), 100_000)
        count = Counter(v for r in rows for v in (r["state"], r["kind"], r["part"]) if v)
        return {i: count[i] for i in options}

    def _move_states(self, board: Board, project: str, moves: Mapping[str, str]) -> None:
        """The tickets of a state being removed moved to another (as a change of each)."""
        moves = {a: b for a, b in moves.items() if a in board.options and board.options[a]["project"] == project and board.options[a]["type"] == STATE and a != b and b}
        if not moves:
            return
        rows = [t for where in self.tables.is_in("url", "state", moves) for t in self.tables.rows("url", where, limit=100_000) if t["project"] == project]
        now, planned = self.now(), []
        for t in rows:
            to = moves[t["state"]]
            if to not in board.options:  # (a state added in the same save: written with its id first)
                raise TicketError("追加した直後の状態へは、一度保存してから移動")
            after = {**t, "state": to}
            values = {"state": to, **self._clock(board, project, t, after, now)}
            items = self._items(board, project, t, values, self._words(board), t["revision"] + 1)
            planned.append({"ticket": t, "values": {**values, "revision": t["revision"] + 1, "activityAt": now}, "record": {
                "ticket": t["id"], "project": project, "action": "UPDATE", "actor": self.user, "at": now, "changes": items, "fromState": t["state"], "toState": to,
                "note": "状態の見直し"}})
        if planned:
            self._put(planned)

    def _keep_clocks(self, board: Board, project: str) -> None:
        """The tickets whose 区分 (未着手・進行中・完了) and clocks are not those of their state any more: its 区分 or 「止める」 was changed."""
        groups: dict[tuple[str, bool], list[str]] = defaultdict(list)
        for s in board.states(project, active=False):
            groups[s["stateClass"], bool(s["pauses"]) and s["stateClass"] != DONE].append(s["id"])
        t, now, planned = self.tables, self.now(), []
        class_, stopped, inside = t.field("url", "stateClass"), t.field("url", "pausedAt"), t.equals("url", "project", project)
        for (name, stops), states in groups.items():
            wrong = f"({class_} <> {quote(name)} OR {stopped} IS {'' if stops else 'NOT '}NULL)"
            for ticket in unique(r for where in t.is_in("url", "state", states) for r in t.rows("url", f"{inside} AND {where} AND {wrong}", limit=100_000)):
                values = self._clock(board, project, ticket, ticket, now, again=True)
                if values:
                    was, revision = ticket["stateClass"], ticket["revision"] + 1
                    note = f"状態の区分の見直し: {CLASS_NAMES.get(was, was)} → {CLASS_NAMES[name]}" if was != name else "状態の見直し"
                    planned.append({"ticket": ticket, "values": {**values, "revision": revision, "activityAt": now}, "record": {
                        "ticket": ticket["id"], "project": project, "action": "UPDATE", "actor": self.user, "at": now, "changes": [], "note": note}})
        if planned:
            self._put(planned)

    # ---- 計画 ----------------------------------------------------------------------------------------------------

    def _worker(self, board: Board, project: str, what: str) -> dict[str, Any]:
        p = board.projects.get(project)
        if p is None:
            raise TicketError("プロジェクトなし（最新を取得）")
        if not board.access[project].work:
            raise TicketError(f"{what}を変更できるのは、プロジェクトの「進める人」のみ")
        return p

    def plan_save(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with _writing:
            board, given = self.board(fresh=True), _dict(body.get("set"))
            i = id_of(body.get("id"))
            old = board.plans.get(i or asked_id(body.get("newId"), HEADS["plans"]))  # (`newId` there already: made, its answer lost)
            if i and old is None:
                raise TicketError("スプリント・リリースなし（削除済み）")
            project = old["project"] if old else id_of(body.get("project"))
            self._worker(board, project, "スプリント・リリース")
            values: dict[str, Any] = {}
            for role, value in given.items():
                if role in ("name", "goal", "notes"):
                    values[role] = _text(value, {"name": 255, "goal": 2000, "notes": 20000}[role], role != "name")
                elif role in ("start", "end"):
                    values[role] = _when(value)
                elif role == "status":
                    values[role] = value if value in ("PLANNED", "ACTIVE", "DONE") else "PLANNED"
                elif role == "order":
                    values[role] = _amount(value) or 0
                elif role == "type" and old is None:
                    values[role] = "RELEASE" if value == "RELEASE" else "SPRINT"
            merged = {**(old or {}), **values}
            if not merged.get("name"):
                raise TicketError("名前を入力")
            if merged.get("start") and merged.get("end") and merged["start"] > merged["end"]:
                raise TicketError("開始日が終了日より後")
            if old is None:
                i = asked_id(body.get("newId"), HEADS["plans"]) or new_id(HEADS["plans"])
                self._write("plans", adds=[{"type": "SPRINT", "status": "PLANNED", "order": max((p["order"] for p in board.plans.values()), default=0) + 1, **values,
                                            "id": i, "project": project}])
            else:
                i = old["id"]
                changed = {k: v for k, v in values.items() if v != old.get(k)}
                if changed:
                    self._write("plans", updates=[(board.oids["plans"][i], changed)])
            self._forget()
            return self._answer(plan=self.board().plans[i])

    def _in_plan(self, plan: Mapping[str, Any]) -> list[dict]:
        return self.tables.rows("url", self.tables.equals("url", plan["type"].lower(), plan["id"]), limit=20000)

    def _replan(self, board: Board, plan: Mapping[str, Any], tickets: Sequence[Mapping[str, Any]], to: str) -> int:
        """Tickets moved out of a plan (to the plan `to`, "": none)."""
        role, now, planned = plan["type"].lower(), self.now(), []
        for t in tickets:
            revision = t["revision"] + 1
            values = {role: to}
            planned.append({"ticket": t, "values": {**values, "revision": revision, "activityAt": now}, "record": {
                "ticket": t["id"], "project": t["project"], "action": "UPDATE", "actor": self.user, "at": now,
                "changes": self._items(board, t["project"], t, values, self._words(board), revision)}})
        if planned:
            self._put(planned)
        return len(planned)

    def plan_delete(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with _writing:
            board, i = self.board(fresh=True), id_of(body.get("id"))
            plan = board.plans.get(i)
            if plan is not None:
                self._worker(board, plan["project"], "スプリント・リリース")
                self._replan(board, plan, self._in_plan(plan), "")
                self._write("plans", deletes=[board.oids["plans"][i]])
                self._forget()
            return self._answer()

    def plan_finish(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with _writing:
            board, i, to = self.board(fresh=True), id_of(body.get("id")), id_of(body.get("to"))
            plan = board.plans.get(i)
            if plan is None:
                raise TicketError("スプリント・リリースなし（削除済み）")
            self._worker(board, plan["project"], "スプリント・リリース")
            if to and (to == i or to not in board.plans or board.plans[to]["project"] != plan["project"] or board.plans[to]["type"] != plan["type"]):
                raise TicketError("移動先がこのプロジェクトになし")
            moved = self._replan(board, plan, [t for t in self._in_plan(plan) if not finished(t)], to)
            self._write("plans", updates=[(board.oids["plans"][i], {"status": "DONE", **({} if plan["end"] else {"end": self.now()})})])
            self._forget()
            return self._answer(plan=self.board().plans[i], moved=moved)

    # ---- 設定 ----------------------------------------------------------------------------------------------------

    def setting_save(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with _writing:
            board, given, kind = self.board(fresh=True), _dict(body.get("set")), str(body.get("type") or "")
            i = id_of(body.get("id"))
            old = board.settings.get(i or asked_id(body.get("newId"), HEADS["settings"]))  # (`newId` there already: made, its answer lost)
            if i and old is None:
                raise TicketError("設定なし（削除済み）")
            kind, project = (old["type"], old["project"]) if old else (kind, id_of(body.get("project")))
            if kind not in SETTING_TYPES:
                raise TicketError("設定の種類が不明")
            if old is None and kind in ONE_EACH:
                old = next((s for s in board.settings.values() if s["project"] == project and s["type"] == kind), None)
            self._setter(board, project, kind, old)
            revision = _when(body.get("revision"))
            values: dict[str, Any] = {}
            if "name" in given:
                values["name"] = _text(given["name"], 255)
            if "body" in given:
                values["body"] = _dict(given["body"])
                if len(json.dumps(values["body"], ensure_ascii=False)) > 90_000:
                    raise TicketError("設定が大きすぎ")
            if kind == "RULE" and values.get("body", {}).get("on") == "DATA":
                # (What happened to the data before the 自動化 was made, or while it was about something else, does not start it.)
                before = (old or {}).get("body") or {}
                since = before.get("since") if rules.key_of(before) == rules.key_of(values["body"]) else None
                values["body"] = {**values["body"], "since": since or self.now()}
            values |= {k: bool(given[k]) for k in ("active", "shared") if k in given}
            if "order" in given:
                values["order"] = _amount(given["order"]) or 0
            if kind == "SEARCH" and not (values.get("name") or (old or {}).get("name")):
                raise TicketError("検索の名前を入力")
            if old is None:
                i = asked_id(body.get("newId"), HEADS["settings"]) or new_id(HEADS["settings"])
                self._write("settings", adds=[{"active": True, "shared": False, "body": {}, "order": len(board.many(project, kind)) + 1, **values, "id": i,
                                               "project": project, "type": kind, "owner": self.user, "revision": 1}])
            else:
                i = old["id"]
                if any(v != old.get(k) for k, v in values.items()):  # (the same again: saved before, its answer lost)
                    if revision is not None and revision < old["revision"]:
                        raise TicketError("他の人が保存済み（最新を取得して、再度変更）")
                    self._write("settings", updates=[(board.oids["settings"][i], {**values, "revision": old["revision"] + 1})])
            self._forget()
            return self._answer(setting=self.board().settings[i])

    def _setter(self, board: Board, project: str, kind: str, old: Optional[Mapping[str, Any]]) -> None:
        """A TicketError unless the person may write this setting (one's own search: anyone; the rest: the 管理者)."""
        if kind == "SEARCH":
            if old is not None and not same_user(old["owner"], self.user) and not (project and board.access.get(project, Access()).manage or self.developer):
                raise TicketError("保存した検索を変更できるのは、作成した本人とプロジェクトの管理者のみ")
        elif project not in board.projects or not board.access[project].manage:
            raise TicketError("プロジェクトの設定を変更できるのは、プロジェクトの管理者のみ")

    def setting_delete(self, body: Mapping[str, Any]) -> dict[str, Any]:
        with _writing:
            board, i = self.board(fresh=True), id_of(body.get("id"))
            old = board.settings.get(i)
            if old is not None:
                self._setter(board, old["project"], old["type"], old)
                self._write("settings", deletes=[board.oids["settings"][i]])
                self._forget()
            return self._answer()

    # ---- 検索・同じエラー --------------------------------------------------------------------------------------------

    def search(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """The tickets whose number, title, text or comments hold every word."""
        words = _text(ask.get("q"), 200).split()[:8]
        if not words:
            return {"hits": [], "rows": []}
        board, t = self.board(), self.tables
        hits: dict[str, dict] = {}

        def look(key: str, role: str, where: str, i: str) -> None:
            condition = " AND ".join(contains(t.field(key, role), w, any_case=True) for w in words)
            try:
                rows = t.rows(key, condition, (i, role), 300)
            except EsriError:
                if where in ("title",):
                    raise
                return  # (a large text column this database cannot be searched by: the rest)
            for r in rows:
                if r[i]:
                    hits.setdefault(r[i], {"id": r[i], "where": where, "text": _around(r[role], words[0])})

        look("url", "no", "title", "id")
        look("url", "title", "title", "id")
        look("url", "body", "body", "id")
        look("comments", "body", "comment", "ticket")
        rows = [r for r in unique(t.found("url", "id", list(hits)[:400], ("oid", *ROW_ROLES))) if self._seen(board, r)][:200]
        seen = {r["id"] for r in rows}
        return {"hits": [h for i, h in hits.items() if i in seen], "rows": self._values(rows)}

    def similar(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        """Tickets of the same error (not finished first), else those with a title much like it."""
        board, t = self.board(), self.tables
        project, key, code, title = id_of(ask.get("project")), _text(ask.get("key"), 64), _text(ask.get("code"), 16), _text(ask.get("title"), 255)
        inside = f" AND {t.equals('url', 'project', project)}" if project else ""
        rows: list[dict] = []
        if key:
            rows = t.rows("url", t.equals("url", "errorKey", key) + inside, ("oid", *ROW_ROLES), 200)
        if not rows and code and not key:
            rows = t.rows("url", f"{t.equals('url', 'errorCode', code)} AND {t.field('url', 'stateClass')} <> {quote(DONE)}{inside}", ("oid", *ROW_ROLES), 200)
        if not rows and title and not key and not code:
            near = t.rows("url", f"{t.field('url', 'stateClass')} <> {quote(DONE)}{inside}", ("oid", *ROW_ROLES), MOST)
            scored = sorted(((_alike(title, r["title"]), r) for r in near), key=lambda x: -x[0])
            rows = [r for score, r in scored[:20] if score >= 0.35]
        else:
            rows.sort(key=lambda r: (finished(r), -(r["activityAt"] or 0)))
        # (「不具合・要望の連絡」's are told to everyone: else the same error is reported again and again.)
        told = [r for r in unique(rows) if r["project"] == self.settings.feedback_project or self._seen(board, r)]
        return {"rows": self._values(told[:5])}

    def draft(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """文章から仮入力: a text made into a new ticket's fields by its words (core/ticket_draft.py). Nothing is written."""
        from ..ticket_draft import DraftError, draft, level_in  # (Read only when someone uses it.)

        board = self.board()
        project = board.projects.get(id_of(body.get("project")))
        if project is None or not board.access[project["id"]].create:
            raise TicketError("プロジェクトなし（最新を取得して再選択）")
        text = body.get("text")
        if not isinstance(text, str):
            raise TicketError("文章が空")
        kinds, parts = ([(o["id"], o["name"]) for o in board.of(project["id"], of)] for of in (KIND, PART))
        try:
            d = draft(text, datetime.fromtimestamp(self.now() / 1000, rules.JST).date(), kinds, parts, self.people().names)
        except DraftError as error:
            raise TicketError(str(error)) from None
        c = classification.current()
        if self._keeps_level() and text:
            marking, words = level_in(text, c)
            if marking is not None:
                if why := self._over(project, marking.value):
                    d.notes.append(f"文章の機密区分「{marking.name}」は未入力: {why}")
                elif own := rules.raised("", marking.value):  # ("": what every ticket has by its table)
                    d.put("level", own, words)
        return {"set": d.set, "read": d.read, "dropped": list(d.dropped), "notes": d.notes}

    # ---- 通知・レポート・繰り返し（モジュールごとに） ----------------------------------------------------------------------

    def notices(self, ask: Mapping[str, Any] = {}) -> dict[str, Any]:  # noqa: B006
        return notices_of(self)

    def notices_read(self, body: Mapping[str, Any]) -> dict[str, Any]:
        at = _when(body.get("at")) or self.now()
        self._watch(ALL_NOTICES, self.user, readAt=min(at, self.now()))
        return {}

    def report(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        from .report import report

        return report(self, id_of(ask.get("project")), _when(_number(ask.get("from"))), _when(_number(ask.get("to"))))

    def burndown(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        from .report import burndown

        return burndown(self, id_of(ask.get("plan")))

    def brief(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        from .report import brief

        return brief(self, self.ticket({"id": ask.get("ticket")}))

    def release_notes(self, ask: Mapping[str, Any]) -> dict[str, Any]:
        from .report import release_notes

        return release_notes(self, id_of(ask.get("plan")))

    # ---- 自分で動くもの ---------------------------------------------------------------------------------------------

    def tick(self, cancelled: Callable[[], bool] = lambda: False) -> dict[str, Any]:
        """繰り返し and the 自動化 of the clock and of MIKAGE's data, over all the projects: the tool's (ticket_job.py), not an address."""
        from .clockwork import tick

        with _writing:
            self.alone = True
            try:
                return tick(self, cancelled)
            finally:
                self.alone = False

    def trained(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """{ticket, name, text}: 「AI 学習（物体検出）」 done in this QGIS for a ticket, told in its 変更の記録 and to its 自動化 (not an address)."""
        from .facts import TRAINED, Fact

        with _writing:
            board, now = self.board(), self.now()
            ticket, name = self._open(body.get("ticket"), board), _text(body.get("name"), 255)
            told = Fact(TRAINED, f"{name}:{now}", now, " ".join(x for x in (name, _text(body.get("text"), 500)) if x)).told("")
            values = None if finished(ticket) else self._run(board, ticket, f"DATA:{TRAINED}", told=[told])
            if values is None:
                self._touch(ticket, now)
                self._record([{"ticket": ticket["id"], "project": ticket["project"], "action": "AUTO", "actor": self.user, "at": now, "changes": [told]}])
            return self._answer(ticket=self._values([{**ticket, **(values or {})}])[0])


LINK_NAMES = {"BLOCKS": "先に終わらせる", "DUPLICATE": "重複", "RELATED": "関連", "ITEM": "データ"}


def _number(value: Any) -> Any:
    """A number of an address's query (a text there)."""
    return _amount(value)


def _template_options(template: Any) -> list[dict[str, Any]]:
    """A template's choices as the page sends a project's (without ids)."""
    return [{"id": "", "project": "", "type": c.type, "name": c.name, "color": c.color, "order": k, "active": True,
             **({"stateClass": c.state_class, "limit": None, "pauses": c.pauses} if c.type == STATE else {})} for k, c in enumerate(template.choices, 1)]


def board_options(board: Board, project: str) -> list[dict[str, Any]]:
    return [o for o in board.options.values() if o["project"] == project]


def _reaches(links: Sequence[Mapping[str, Any]], start: str, end: str) -> bool:
    """Whether `end` comes after `start` along 「先に終わらせる」."""
    after: dict[str, list[str]] = defaultdict(list)
    for r in links:
        after[r["ticket"]].append(r["to"])
    todo, seen = [start], set()
    while todo:
        here = todo.pop()
        if here == end:
            return True
        if here not in seen:
            seen.add(here)
            todo += after.get(here, [])
    return False


def _around(text: str, word: str, width: int = 60) -> str:
    """The part of a text around a word."""
    text = " ".join(text.split())
    at = text.casefold().find(word.casefold())
    start = max(0, at - width // 2)
    return ("…" if start else "") + text[start:start + width * 2] + ("…" if start + width * 2 < len(text) else "")


def _alike(a: str, b: str) -> float:
    """How much two titles are alike (their pairs of letters shared, 0–1)."""
    def pairs(t: str) -> Counter:
        t = re.sub(r"\s+", "", t).casefold()
        return Counter(t[i:i + 2] for i in range(len(t) - 1))

    x, y = pairs(a), pairs(b)
    total = sum(x.values()) + sum(y.values())
    return 2 * sum((x & y).values()) / total if total else 0.0


__all__ = ["ALL_NOTICES", "Board", "FILE_MAX", "Files", "HEADS", "LINK_NAMES", "TicketDesk", "TicketError", "CLASSES", "DOING"]
