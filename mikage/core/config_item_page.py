"""
設定ファイル作成ツール opened from MIKAGE (「設定ファイル作成ツール…」, tsudo 2026-12-27: 「設定ファイルの公開は設定ファイル作成ツールから
できるんだよね？」): what its page (tools/config_builder.html, served on 127.0.0.1 by core/analysis_server.py) asks MIKAGE,
to publish the settings file to the portal's item (core/config_item.py). The page itself never speaks to the portal.

Addresses (under `/mikage/config-item`), for the members of `configItem.group` only (the portal refuses the others too):

- `GET state` → {portal, page, group, mikage, now, history, config, files, problem}: the portal's version now (`now`, null
  before the first one; its settings are `config`), the versions before, and why the portal could not be read (`problem`:
  then the settings MIKAGE works by);
- `POST version` {number} → {config, files}: a version before, to go back to;
- `POST problems` {config, files} → {problems, files}: what MIKAGE says of the settings, and where each 付属ファイル comes from;
- `POST check` {config} → {results}: 接続と表の点検 with them (core/health.py; asks every service once);
- `POST publish` {config, files, memo, base, needs} → {version, page, config}: a new version. `base`: the number of the
  version the page started from; 409 when somebody published meanwhile (nothing is written).

`files`: {path: base64} of the 付属ファイル chosen on the page; the others are taken from the version now, else from beside
the settings file.
"""
from __future__ import annotations

import base64
import binascii
import json
import threading
from datetime import datetime, timezone
from typing import Any, Optional, Protocol
from urllib.parse import quote

from . import audit, portal_groups
from .config import parse_config, token_problem
from .config_item import (
    ITEM_KEYWORD, ITEM_TITLE, ITEM_TYPE, BrokenItem, ConfigItem, NewerItem, Published, Version, file_path, files_of, item_page, pack, portal_for,
    read_item, rest,
)
from .esri import EsriClient, EsriError
from .jsonc import JsoncError, load_jsonc

ZIP_NAME = "mikage-config.zip"
#: The most a memo may be.
MAX_MEMO = 1000
#: Where a 付属ファイル comes from, as the page is told.
SENT, KEPT, BESIDE, MISSING = "sent", "now", "beside", "missing"


class PageEnv(Protocol):
    """What the page needs of MIKAGE (qgis_io/config_item_web.py)."""
    #: This MIKAGE's version.
    mikage: str

    def link(self) -> Optional[ConfigItem]:
        """The item of the settings file (its portal filled in), None when it names none."""

    def client(self) -> EsriClient:
        """Asks the portal and the services with MIKAGE's sign-in."""

    def get(self, url: str) -> bytes:
        """A portal page's bytes."""

    def send(self, url: str, fields: dict, name: str, data: bytes) -> bytes:
        """POSTs a file (`file`) with text fields; the answer's bytes."""

    def config(self) -> Any:
        """The settings MIKAGE works by now (a settings file's value; None when there is none)."""

    def number(self) -> int:
        """The newest version known on this PC (0: none)."""

    def beside(self, path: str) -> Optional[bytes]:
        """A file beside the settings file MIKAGE starts from, None when there is none."""

    def found(self, link: ConfigItem) -> None:
        """The item was found by its group, or made: this PC uses it from now on."""

    def published(self, link: ConfigItem, version: Published, modified: int) -> None:
        """A version was just published from here."""

    def results(self, config: Any) -> list:
        """接続と表の点検 with these settings (core/health.Result)."""


class Refused(Exception):
    """The page's request is not done: the status and why."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _text(v: Any) -> str:
    return v.strip() if isinstance(v, str) else ""


def _shown(p: Published) -> dict:
    return {**p.version.value(), "when": p.version.when, "shown": p.version.shown}


def _config(value: Any) -> dict:
    if not isinstance(value, dict):
        raise Refused(400, "設定（config）はオブジェクトで送信")
    return value


def _sent(value: Any) -> dict[str, bytes]:
    """The files the page sent ({path: base64})."""
    out = {}
    for path, data in (value.items() if isinstance(value, dict) else ()):
        if file_path(path) != path or not isinstance(data, str):
            raise Refused(400, f"付属ファイル「{path}」は送信不可")
        try:
            out[path] = base64.b64decode(data, validate=True)
        except (binascii.Error, ValueError):
            raise Refused(400, f"付属ファイル「{path}」は読み込み不可") from None
    return out


class ConfigPage:
    """The page's addresses (`handle`), each asked on a thread of the server."""

    def __init__(self, env: PageEnv):
        self.env = env
        #: One publishing at a time.
        self._lock = threading.Lock()

    def handle(self, method: str, path: str, _query: dict, body: Any) -> tuple[int, Any]:
        body = body if isinstance(body, dict) else {}
        try:
            link, client = self._member()
            if (method, path) == ("GET", "/state"):
                return 200, self.state(link, client)
            if method == "POST" and path == "/version":
                return 200, self.version(link, client, body)
            if method == "POST" and path == "/problems":
                return 200, self.problems(link, client, body)
            if method == "POST" and path == "/check":
                return 200, self.check(body)
            if method == "POST" and path == "/publish":
                with self._lock:
                    return 200, self.publish(link, client, body)
        except Refused as error:
            return error.status, {"error": {"code": error.status, "message": str(error)}}
        return 404, {"error": {"code": 404, "message": "ない"}}

    def _member(self) -> tuple[ConfigItem, EsriClient]:
        """The item and how to ask, for a member of its group (the groups read again when they are old)."""
        link = self.env.link()
        if link is None:
            raise Refused(404, "設定ファイルに configItem なし（ポータルの設定ファイルの場所と、公開する人のグループを記述）")
        client = self.env.client()
        why = portal_groups.refresh(client, link.portal)
        if not link.group:
            raise Refused(403, "設定ファイルの configItem に group（公開する人のグループの ID）なし")
        if not portal_groups.is_member(link.group) and not why:
            why = portal_groups.refresh(client, link.portal, 0)  # (added to the group a moment ago)
        if not portal_groups.is_member(link.group):
            raise Refused(403, why or "ポータルの「開発者グループ」のメンバーのみ使用可能")
        if not link.item:
            item = self._in_group(client, link)
            if item:
                link = ConfigItem(link.portal, item, link.group)
                self.env.found(link)
        return link, client

    @staticmethod
    def _in_group(client: EsriClient, link: ConfigItem) -> str:
        """The settings file's item among those shared with the group ("" for none): published from another PC already."""
        try:
            items = client.ask(f"{rest(link.portal)}/content/groups/{quote(link.group)}", {"num": "100"}).get("items")
        except EsriError:
            return ""
        for v in items if isinstance(items, list) else []:
            if isinstance(v, dict) and v.get("type") == ITEM_TYPE and _text(v.get("id")) and ITEM_KEYWORD in (v.get("typeKeywords") or []):
                return _text(v["id"])
        return ""

    def _versions(self, link: ConfigItem, client: EsriClient) -> list[Published]:
        """The portal's versions, the newest first ([]: not published yet)."""
        if not link.item:
            return []
        found = read_item(client.ask, self.env.get, link.portal, link.item)
        return found[1] if found is not None else []

    # ---- what the page shows

    def state(self, link: ConfigItem, client: EsriClient) -> dict:
        problem, versions = "", []
        try:
            versions = self._versions(link, client)
        except EsriError as error:
            problem = f"{error}（{error.detail}）" if error.detail else str(error)
        now = versions[0] if versions else None
        config = self.env.config()
        if now is not None:
            try:
                config = load_jsonc(now.text)
            except JsoncError as error:
                problem = f"ポータルの{now.version.shown}は読み込み不可（{error}）"
        return {"portal": link.portal, "page": item_page(link.portal, link.item) if link.item else "", "group": link.group,
                "mikage": self.env.mikage, "now": _shown(now) if now is not None else None, "history": [_shown(p) for p in versions[1:]],
                "config": config if isinstance(config, dict) else {}, "files": sorted(now.files) if now is not None else [], "problem": problem}

    def version(self, link: ConfigItem, client: EsriClient, body: dict) -> dict:
        found = next((p for p in self._versions(link, client) if p.version.number == body.get("number")), None)
        if found is None:
            raise Refused(404, "その版はポータルになし（残るのは直前の 10 版）")
        return {"config": load_jsonc(found.text), "version": _shown(found),
                "files": {path: base64.b64encode(data).decode("ascii") for path, data in found.files.items()}}

    def problems(self, link: ConfigItem, client: EsriClient, body: dict) -> dict:
        value = _config(body.get("config"))
        sent, now = _sent(body.get("files")), {}
        try:
            versions = self._versions(link, client)
            now = versions[0].files if versions else {}
        except EsriError:
            pass  # (what the portal has is said by `state`)
        return {"problems": parse_config(value)[1], "files": [{"path": p, "from": self._file(p, sent, now)[0]} for p in files_of(value)]}

    def _file(self, path: str, sent: dict, now: Any) -> tuple[str, Optional[bytes]]:
        for where, data in ((SENT, sent.get(path)), (KEPT, now.get(path)), (BESIDE, self.env.beside(path))):
            if data is not None:
                return where, data
        return MISSING, None

    def check(self, body: dict) -> dict:
        config, _problems = parse_config(_config(body.get("config")))
        return {"results": [{"level": r.level, "name": r.target.name, "url": r.target.url,
                             "findings": [{"level": f.level, "text": f.text} for f in r.findings]} for r in self.env.results(config)]}

    # ---- publishing

    def publish(self, link: ConfigItem, client: EsriClient, body: dict) -> dict:
        value = dict(_config(body.get("config")))
        leftover = token_problem(value)
        if leftover:
            raise Refused(400, leftover)
        try:
            versions = self._versions(link, client)
        except NewerItem as error:
            raise Refused(409, str(error)) from None
        except BrokenItem:
            versions = []  # (put in the portal by hand: a good one goes over it)
        now = versions[0] if versions else None
        if (now.version.number if now is not None else 0) != (body.get("base") or 0):
            raise Refused(409, f"開いている間に{now.version.shown}が公開された（{now.version.by}）。違いを確認してから、再度公開"
                          if now is not None else "ポータルの版が変更済み。違いを確認してから、再度公開")
        rules = parse_config(value)[0].sign_in
        if not any(r.method in ("iwa", "saml") and r.portal and r.portal.rstrip("/") == link.portal for r in rules):
            # (Every PC would work by it, and then not be able to sign in to the portal for the version that mends it.)
            raise Refused(400, f"signIn にこのポータル（{link.portal}）なし。公開すると、全員の MIKAGE がポータルの次の版を読み込み不可になる")
        needs = _text(body.get("needs"))
        if needs not in ("", self.env.mikage, now.version.needs if now is not None else ""):
            raise Refused(400, "必要な MIKAGE の版は、この PC の版か、今の指定のどちらか")
        sent, files, missing = _sent(body.get("files")), {}, []
        for path in files_of(value):
            where, data = self._file(path, sent, now.files if now is not None else {})
            if where == MISSING or data is None:
                missing.append(path)
            else:
                files[path] = data
        if missing:
            raise Refused(400, f"付属ファイルなし: {'・'.join(missing)}（「付属ファイル」で選択）")
        user = portal_groups.user_of(link.portal)
        number = max(now.version.number if now is not None else 0, self.env.number()) + 1
        version = Version(number, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), user, _text(body.get("memo"))[:MAX_MEMO], needs)

        def made(item: str) -> Published:
            """The version, its settings saying which item they are in."""
            own = value.get("configItem") if isinstance(value.get("configItem"), dict) else {}
            said = {**own, "group": _text(own.get("group")) or link.group, **({"id": item} if item else {})}
            config = {**value, "configItem": said}
            if portal_for(ConfigItem(_text(said.get("portal")), item, link.group), parse_config(config)[0].sign_in) != link.portal:
                said["portal"] = link.portal
            return Published(version, json.dumps(config, ensure_ascii=False, indent=2) + "\n", files)

        try:
            owner, item = (_text(client.ask(f"{rest(link.portal)}/content/items/{link.item}").get("owner")), link.item) if link.item else (user, "")
            if not item:
                item = self._add(client, link, user, pack([made("")]))
                link = ConfigItem(link.portal, item, link.group)
                self.env.found(link)  # (a publishing that stops here goes on with this item, not another)
            if owner == user:
                self._share(client, link, owner)
            published = made(item)
            answer = self._answer(self.env.send(f"{rest(link.portal)}/content/users/{quote(owner)}/items/{item}/update", {"f": "json"},
                                                ZIP_NAME, pack([published, *versions])), "アイテムの更新")
            if answer.get("success") is not True:
                raise EsriError("ポータルがアイテムの更新を拒否", code="E104")
            modified = client.ask(f"{rest(link.portal)}/content/items/{item}").get("modified")
        except EsriError as error:
            audit.record("config", "publish", link.portal, result="error", error=f"{error} {error.detail}".strip())
            raise
        page = item_page(link.portal, item)
        audit.record("config", "publish", page, detail={"item": item, "version": number, "memo": version.memo, "needs": needs, "files": sorted(files)},
                     text=published.text)
        self.env.published(link, published, int(modified) if isinstance(modified, (int, float)) else 0)
        return {"version": _shown(published), "page": page, "config": json.loads(published.text)}

    @staticmethod
    def _answer(body: bytes, what: str) -> dict:
        """The portal's JSON answer to a file sent; raises EsriError with its error."""
        try:
            value = json.loads(body.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError):
            raise EsriError(code="E105", detail=f"{what}：JSON 以外の応答") from None
        error = value.get("error") if isinstance(value, dict) else None
        if isinstance(error, dict):
            said = " ".join([str(error.get("message") or ""), *(str(d) for d in error.get("details") or [] if d)])
            raise EsriError(code="E202" if error.get("code") == 403 else "E104", detail=f"{what}：{error.get('code')} {said}".strip())
        return value if isinstance(value, dict) else {}

    def _add(self, client: EsriClient, link: ConfigItem, user: str, data: bytes) -> str:
        """The item made in the person's own content (the first publishing)."""
        answer = self._answer(self.env.send(f"{rest(link.portal)}/content/users/{quote(user)}/addItem", {
            "f": "json", "type": ITEM_TYPE, "title": ITEM_TITLE, "tags": "MIKAGE,設定ファイル", "typeKeywords": ITEM_KEYWORD,
            "snippet": "MIKAGE の設定ファイル。MIKAGE が起動時に読み込み。変更は MIKAGE の「設定ファイル作成ツール…」から"}, ZIP_NAME, data), "アイテムの作成")
        item = _text(answer.get("id"))
        if answer.get("success") is not True or not item:
            raise EsriError("ポータルでのアイテム作成に失敗", code="E104")
        return item

    @staticmethod
    def _share(client: EsriClient, link: ConfigItem, owner: str) -> None:
        """The item shared with its group, whose members may then change it, and (a new one) shown to the organization."""
        mine = f"{rest(link.portal)}/content/users/{quote(owner)}/items/{link.item}"
        sharing = client.ask(mine).get("sharing")
        sharing = sharing if isinstance(sharing, dict) else {}
        groups = [g for g in sharing.get("groups") or [] if isinstance(g, str)]
        if link.group in groups:
            return
        access = _text(sharing.get("access"))
        answer = client.ask(f"{mine}/share", {"everyone": "true" if access == "public" else "false", "org": "true" if access != "shared" else "false",
                                              "groups": ",".join([*groups, link.group]), "confirmItemControl": "true"})
        if link.group in (answer.get("notSharedWith") or []):
            raise EsriError("アイテムを「開発者グループ」に共有できず（グループの ID と、「グループのメンバーが更新できるアイテム」が「すべてのアイテム」かを確認）", code="E104")
