"""
A stand-in ArcGIS portal for the settings file's item (`configItem`, 設定ファイルのポータル配布): the group 「開発者グループ」, the
item's information, file, sharing and update, asked as `user`. `ConfigPortal` answers like a transport (`__call__`),
`get` and `send`; `Env` is what core/config_item_page.py needs of MIKAGE, without QGIS.
"""
from __future__ import annotations

import json
from typing import Any, Optional
from urllib.parse import unquote, urlsplit

from mikage.core import config_item as ci
from mikage.core.esri import EsriClient, UnreachableError
from mikage.tests.fake_portal import PORTAL, SIGN_IN, FakePortal

GROUP = "g-developers"
ITEM = "item1"
#: A settings file that keeps its settings on the portal (`configItem` before the first publishing).
SETTINGS = {"signIn": SIGN_IN, "configItem": {"group": GROUP}}


class ConfigPortal(FakePortal):
    """`items`: id → {owner, data, modified, access, groups, type, typeKeywords}; `calls`: the content pages asked (the path)."""

    def __init__(self, user: str = "tsudo@CORP", other=None):
        super().__init__(user, other)
        self.members[GROUP] = {"boss@CORP": "owner", user: "member"}
        self.items: dict[str, dict] = {}
        self.calls: list[str] = []
        self.clock = 1_800_000_000_000
        #: Groups whose members may not be given the item (no 共有更新 made, or not a member of it).
        self.closed: set[str] = set()

    def publish(self, *versions: ci.Published, item: str = ITEM, owner: str = "boss@CORP") -> int:
        """Somebody else's publishing: the item with these versions; when it changed."""
        self.clock += 1000
        self.items[item] = {"owner": owner, "data": ci.pack(versions), "modified": self.clock, "access": "org", "groups": [GROUP],
                            "type": ci.ITEM_TYPE, "typeKeywords": [ci.ITEM_KEYWORD]}
        return self.clock

    def versions(self, item: str = ITEM) -> list[ci.Published]:
        return ci.unpack(self.items[item]["data"])

    # ---- its pages

    def _may(self, item: dict) -> bool:
        return item["owner"] == self.user or any(self.user in self.members.get(g, {}) for g in item["groups"])

    def __call__(self, url: str, form: dict) -> bytes:
        path = unquote(urlsplit(url).path)
        if "/sharing/rest/content/" not in path:
            return super().__call__(url, form)
        if self.down:
            raise UnreachableError(detail=url)
        self.calls.append(path.split("/sharing/rest", 1)[1])
        return json.dumps(self._content(path.split("/sharing/rest/content/", 1)[1].split("/"), form)).encode()

    def _content(self, parts: list[str], form: dict) -> dict:
        if parts[0] == "groups":
            return {"items": [{"id": i, **{k: v[k] for k in ("owner", "type", "typeKeywords", "modified")}} for i, v in self.items.items() if parts[1] in v["groups"]]}
        item = self.items.get(parts[1] if parts[0] == "items" else parts[3])
        if item is None or (item["access"] == "private" and not self._may(item)):
            return {"error": {"code": 400, "messageCode": "CONT_0001", "message": "Item does not exist or is inaccessible.", "details": []}}
        if parts[0] == "items":
            return {"id": parts[1], "owner": item["owner"], "modified": item["modified"], "type": item["type"]}
        if parts[4:] == ["share"]:
            asked = [g for g in form["groups"].split(",") if g]
            item["groups"] = [g for g in asked if g not in self.closed]
            item["access"] = "public" if form["everyone"] == "true" else "org" if form["org"] == "true" else "shared"
            return {"notSharedWith": [g for g in asked if g in self.closed], "itemId": parts[3]}
        return {"item": {"id": parts[3]}, "sharing": {"access": item["access"], "groups": item["groups"]}}

    def get(self, url: str) -> bytes:
        if self.down:
            raise UnreachableError(detail=url)
        path = urlsplit(url).path.split("/sharing/rest/content/", 1)[1].split("/")
        self.calls.append("/content/" + "/".join(path))
        assert path[0] == "items" and path[2] == "data"
        item = self.items.get(path[1])
        return item["data"] if item is not None else b'{"error": {"code": 400, "message": "Item does not exist or is inaccessible."}}'

    def send(self, url: str, fields: dict, name: str, data: bytes) -> bytes:
        if self.down:
            raise UnreachableError(detail=url)
        path = unquote(urlsplit(url).path).split("/sharing/rest/content/", 1)[1].split("/")
        self.calls.append("/content/" + "/".join(path))
        assert name.endswith(".zip") and fields["f"] == "json" and path[0] == "users"
        self.clock += 1000
        if path[2:] == ["addItem"]:
            assert path[1] == self.user
            new = f"item{len(self.items) + 1}"
            self.items[new] = {"owner": self.user, "data": data, "modified": self.clock, "access": "private", "groups": [], "type": fields["type"],
                               "typeKeywords": fields["typeKeywords"].split(",")}
            return json.dumps({"success": True, "id": new, "folder": None}).encode()
        assert path[2] == "items" and path[4] == "update"
        item = self.items[path[3]]
        if path[1] != item["owner"] or not self._may(item):
            return json.dumps({"error": {"code": 403, "messageCode": "GWM_0003", "message": "You do not have permissions to access this resource or perform this operation.", "details": []}}).encode()
        item.update(data=data, modified=self.clock)
        return json.dumps({"success": True, "id": path[3]}).encode()


class Env:
    """What the page needs of MIKAGE (core/config_item_page.PageEnv), by a ConfigPortal."""

    def __init__(self, portal: ConfigPortal, base: Any = None, mikage: str = "0.4.0.20261227200000"):
        self.portal, self.mikage = portal, mikage
        self.base = SETTINGS if base is None else base
        self.item: Optional[ci.ConfigItem] = ci.ConfigItem(PORTAL, "", GROUP)
        self.files: dict[str, bytes] = {}
        self.told: list = []
        self.known = 0

    def link(self) -> Optional[ci.ConfigItem]:
        return self.item

    def client(self) -> EsriClient:
        return EsriClient(self.portal)

    def get(self, url: str) -> bytes:
        return self.portal.get(url)

    def send(self, url: str, fields: dict, name: str, data: bytes) -> bytes:
        return self.portal.send(url, fields, name, data)

    def config(self) -> Any:
        return self.base

    def number(self) -> int:
        return self.known

    def beside(self, path: str) -> Optional[bytes]:
        return self.files.get(path)

    def found(self, link: ci.ConfigItem) -> None:
        self.item = link

    def published(self, link: ci.ConfigItem, version: ci.Published, modified: int) -> None:
        self.told.append((link, version, modified))

    def results(self, config: Any) -> list:
        from mikage.core.health import check_all

        return check_all(self.client(), config)
