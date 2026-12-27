"""
A desk of tickets in memory (core/tickets TicketDesk's methods, by docs/features/tickets.md's shapes), for the tests of what
asks it on the QGIS side: 「不具合・要望の連絡」 (ui/ticket_dock) and 通知 ▸ チケット (ui/ticket_feed.py). What was asked is in `calls`.
"""
from __future__ import annotations

import base64
import mimetypes
from typing import Any

from mikage.core.tickets.templates import BY_ID
from mikage.core.training.sample import FEEDBACK_PROJECT

T0 = 1_798_340_000_000
#: The kinds and states of the sample's project, by name.
OPTIONS = [{"id": f"TO-SAMPLE{i:02d}", "project": FEEDBACK_PROJECT, "type": c.type, "name": c.name, "color": c.color, "order": i, "active": True,
            "stateClass": c.state_class} for i, c in enumerate(BY_ID["DEV"].choices, 1)]
ID_OF = {o["name"]: o["id"] for o in OPTIONS}


class FakeDesk:
    def __init__(self, user: str = "tanaka"):
        self.user = user
        self.calls: list[tuple[str, dict]] = []
        self.tickets: dict[str, dict[str, Any]] = {}
        self.comments: list[dict[str, Any]] = []
        self.files: dict[int, dict[str, Any]] = {}
        self.sames: set[tuple[str, str]] = set()
        self.items: list[dict[str, Any]] = []
        self.now = T0
        #: The highest 機密区分 the project takes ("": any), and whether tickets have one of their own.
        self.max_level, self.levels = "", True
        #: The methods that fail, and how (an exception): once each.
        self.fail: dict[str, Exception] = {}

    def _asked(self, name: str, given: dict) -> None:
        self.calls.append((name, given))
        if name in self.fail:
            raise self.fail.pop(name)

    def asked(self, name: str) -> list[dict]:
        return [given for n, given in self.calls if n == name]

    def add(self, title: str, reporter: str = "suzuki", state: str = "新規", **more) -> dict:
        """A ticket there already."""
        self.now += 60_000
        n = len(self.tickets) + 1
        row = {"id": f"TK-{n:08d}", "no": f"TKT-{n:06d}", "project": FEEDBACK_PROJECT, "title": title, "kind": ID_OF["不具合"], "state": ID_OF[state],
               "stateClass": next(o["stateClass"] for o in OPTIONS if o["name"] == state), "impact": "", "assignee": "", "reporter": reporter,
               "reportedAt": self.now, "activityAt": self.now, "errorCode": "", "sameCount": int(bool(more.get("errorCode"))), "unread": False, "body": "", "context": None, "level": "", **more}
        self.tickets[row["id"]] = row
        return row

    def comment_by(self, ticket: str, author: str, body: str, files=()) -> dict:
        self.now += 60_000
        c = {"id": f"TC-{len(self.comments):08d}", "ticket": ticket, "author": author, "body": body, "at": self.now, "editedAt": None, "mentions": [],
             "files": list(files), "mine": author == self.user, "canDelete": False}
        self.comments.append(c)
        self.tickets[ticket]["activityAt"] = self.now
        return c

    # ---- the desk's methods ----------------------------------------------------------------------------------------

    def home(self, given: dict) -> dict:
        self._asked("home", given)
        return {"user": self.user, "developer": False, "now": self.now, "people": [{"user": "suzuki", "name": "鈴木"}, {"user": "tanaka", "name": "田中"}],
                "projects": [{"id": FEEDBACK_PROJECT, "name": "MIKAGE の改善", "maxLevel": self.max_level}], "levels": self.levels, "maxLevels": self.levels,
                "options": OPTIONS, "feedbackProject": FEEDBACK_PROJECT, "attachments": True, "fileMax": 10 * 1024 * 1024}

    def mine(self, given: dict) -> dict:
        self._asked("mine", given)
        rows = [t for t in self.tickets.values() if t["reporter"] == self.user or (t["id"], self.user) in self.sames]
        return {"rows": sorted((dict(t) for t in rows), key=lambda t: -t["reportedAt"]), "at": self.now}

    def similar(self, given: dict) -> dict:
        self._asked("similar", given)
        return {"rows": [dict(t) for t in self.tickets.values() if t["stateClass"] != "DONE" and (
            given["key"] and t.get("errorKey") == given["key"] or not given["key"] and given["title"] and given["title"][:4] in t["title"])][:5]}

    def save(self, given: dict) -> dict:
        self._asked("save", given)
        row = self.tickets.get(given["newId"])
        if row is None:
            row = self.add(given["set"]["title"], self.user, id=given["newId"], **{k: v for k, v in given["set"].items() if k != "title"})
        return {"ticket": dict(row), "wrote": []}

    def attach(self, given: dict) -> dict:
        self._asked("attach", given)
        n = len(self.files) + 1
        self.files[n] = {"id": n, "name": given["name"], "type": mimetypes.guess_type(given["name"])[0] or "", "size": len(given["bytes"]),
                         "ticket": given["ticket"], "data": base64.b64encode(given["bytes"]).decode("ascii")}
        return {"file": {k: self.files[n][k] for k in ("id", "name", "type", "size")}, "wrote": []}

    def file(self, given: dict) -> dict:
        self._asked("file", given)
        return {k: self.files[given["id"]][k] for k in ("name", "type", "data")}

    def same(self, given: dict) -> dict:
        self._asked("same", given)
        self.sames.add((given["ticket"], self.user))
        self.tickets[given["ticket"]]["sameCount"] += 1
        return {"count": self.tickets[given["ticket"]]["sameCount"]}

    def ticket(self, given: dict) -> dict:
        self._asked("ticket", given)
        row = next(t for t in self.tickets.values() if given["id"] in (t["id"], t["no"]))
        return {"ticket": dict(row), "comments": [dict(c) for c in self.comments if c["ticket"] == row["id"]],
                "changes": [{"id": "1", "action": "CREATE", "actor": row["reporter"], "at": row["reportedAt"], "note": "", "changes": []},
                            *row.get("changes", [])],
                "files": [{k: f[k] for k in ("id", "name", "type", "size")} for f in self.files.values() if f["ticket"] == row["id"]],
                "watchers": [], "same": (row["id"], self.user) in self.sames, "can": {"edit": True, "work": False, "manage": False}}

    def read(self, given: dict) -> dict:
        self._asked("read", given)
        self.tickets[given["ticket"]]["unread"] = False
        return {}

    def comment(self, given: dict) -> dict:
        self._asked("comment", given)
        return {"comment": self.comment_by(given["ticket"], self.user, given["body"], given.get("files") or ()), "wrote": []}

    def notices(self, given: dict) -> dict:
        self._asked("notices", given)
        return {"items": [dict(n) for n in self.items], "unread": sum(1 for n in self.items if n["unread"]), "at": self.now}

    def notices_read(self, given: dict) -> dict:
        self._asked("notices_read", given)
        for n in self.items:
            n["unread"] = n["unread"] and n["at"] > given["at"]
        return {}

    def tick(self, given: dict) -> dict:
        self._asked("tick", given)
        return {"made": 0, "changed": 0}

    def told(self, ticket: dict, kind: str = "COMMENT", by: str = "suzuki", text: str = "") -> dict:
        """A notice for the person."""
        self.now += 1000
        n = {"id": f"N{len(self.items)}", "ticket": ticket["id"], "no": ticket["no"], "title": ticket["title"], "project": FEEDBACK_PROJECT, "kind": kind,
             "by": by, "at": self.now, "text": text, "unread": True}
        self.items.append(n)
        return n
