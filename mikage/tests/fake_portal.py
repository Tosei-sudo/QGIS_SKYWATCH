"""A stand-in ArcGIS portal for the roles' groups (担当, `roleGroups`): who is in them, joining and leaving."""
from __future__ import annotations

import json
from urllib.parse import urlsplit

from mikage.core.esri import UnreachableError

PORTAL = "https://gis.example.co.jp/portal"
#: Role code → the id of its group here.
GROUPS = {code: f"g-{code.lower()}" for code in
          ("PLANNER", "REQUESTER", "OBSERVER", "INTERPRETER", "TRAINER", "INSTRUCTOR", "ADMIN")}
SIGN_IN = [{"method": "saml", "portal": PORTAL, "clientId": "abc"}]
#: The settings file of a portal with the roles' groups.
SETTINGS = {"signIn": SIGN_IN, "roleGroups": {"groups": GROUPS}}


class FakePortal:
    """
    The sharing REST pages the roles use, asked as `user` (other requests go
    to `other`). `invited`: groups by invitation only; `asking`: groups
    whose manager approves; `down`: not answering.
    """

    def __init__(self, user: str = "tsudo@CORP", other=None):
        self.user, self.other = user, other
        #: Group id → {user name: member type}.
        self.members: dict[str, dict[str, str]] = {g: {"boss@CORP": "owner"} for g in GROUPS.values()}
        self.members["g-kacho"] = {user: "member"}
        self.invited: set[str] = set()
        self.asking: set[str] = set()
        self.down = False
        #: The joins and leaves asked, in order ("join g-planner").
        self.edits: list[str] = []

    def roles(self) -> list[str]:
        """The roles whose groups the user is in."""
        return [code for code, g in GROUPS.items() if self.user in self.members[g]]

    def put(self, *codes: str) -> None:
        """A manager of the groups makes the user's roles these, on the portal's own page."""
        for code, g in GROUPS.items():
            self.members[g].pop(self.user, None)
            if code in codes:
                self.members[g][self.user] = "member"

    def __call__(self, url: str, form: dict) -> bytes:
        if "/sharing/rest/" not in url:
            return self.other(url, form)
        assert url.startswith(PORTAL)
        if self.down:
            raise UnreachableError(detail=url)
        return json.dumps(self._answer(urlsplit(url).path.split("/sharing/rest", 1)[1])).encode()

    def _answer(self, path: str) -> dict:
        if path == "/community/self":
            return {"username": self.user, "orgId": "ORG1", "groups": [
                {"id": g, "title": g, "userMembership": {"username": self.user, "memberType": who[self.user]}}
                for g, who in self.members.items() if self.user in who]}
        group, _, operation = path.removeprefix("/community/groups/").partition("/")
        if group not in self.members:
            return {"error": {"code": 400, "message": "Group does not exist or is inaccessible."}}
        if not operation:
            return {"id": group, "title": group, "isInvitationOnly": group in self.invited,
                    "autoJoin": group not in self.invited | self.asking}
        self.edits.append(f"{operation} {group}")
        who = self.members[group]
        if operation == "join":
            if group in self.invited:
                return {"error": {"code": 403, "message": "You do not have permissions to access this resource."}}
            if group not in self.asking:
                who[self.user] = "member"
        elif who.get(self.user) == "owner":
            return {"error": {"code": 400, "message": "Unable to leave group: owner."}}
        else:
            del who[self.user]
        return {"success": True, "groupId": group}
