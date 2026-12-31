"""
設定ファイルのポータル配布 (tsudo 2026-12-27: 「ポータル側に管理を任せられることはどんどん任せていこう」): the settings file
kept as one item of the ArcGIS Enterprise portal, so that a change of the settings reaches every PC without a new zip.

    "configItem": { "group": "<ID of the group 「開発者グループ」>", "id": "<the item's ID>" }

- The settings file MIKAGE starts from (the one shipped in the zip, or the one chosen in 「設定…」: the *base*) says where
  the item is. MIKAGE then works by the item's settings; the item's own `configItem` is not followed further.
- The item is a zip (type `Code Sample`: portal 11.3 takes no plain .json) made by `pack`: the version published now and
  the KEEP before it, each with its settings file, its 付属ファイル (the JSON Schemas its `schema` names by a relative
  path), who published it, when, and what changed. A portal's item has no history of its own.
- Each PC keeps a copy (`Copies`: a folder of the profile) and reads that one. The order: the portal's newest → the copy
  → the base, only while there is no copy. A version that cannot be read, or that asks for a newer MIKAGE (`needs`), is
  not taken: the copy stays (`refusal`).
- Relative paths of the settings (models, maps) start at the base's folder as before; a 付属ファイル is looked for in the
  copy first (`Copy.file`).
- Published from the config builder (core/config_item_page.py) by the members of the portal's group `group`, whom the
  portal lets change the item (a group made with 共有更新). Who may write is the portal's to say, not MIKAGE's.

Plain Python: QGIS asks through qgis_io/config_item_io.py, the tools without QGIS through core/job_settings.py.
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import zipfile
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from . import sign_in, time_display
from .esri import EsriError
from .jsonc import JsoncError, load_jsonc
from .setting import setting

#: The portal item's type (portal 11.3 takes a zip as one), its title and the keyword it is found by.
ITEM_TYPE = "Code Sample"
ITEM_TITLE = "MIKAGE 設定ファイル"
ITEM_KEYWORD = "MIKAGE 設定ファイル"
#: The versions kept in the item before the one published now.
KEEP = 10
#: The item's own way of writing (manifest.json's `format`); a newer one is not read.
FORMAT = 1
MANIFEST = "manifest.json"
CONFIG = "config.json"
#: The most an item's zip may hold (its files' own size, how many): settings and schemas, never images or models.
MAX_BYTES = 40 * 1024 * 1024
MAX_FILES = 2000
_ID = re.compile(r"^[0-9A-Za-z_-]{1,64}$")
_WEB = re.compile(r"^[a-z][a-z0-9+.-]*://", re.IGNORECASE)
README = ("MIKAGE の設定ファイルです。MIKAGE が読み書きします（メニュー「設定ファイル作成ツール…」の「公開…」）。\r\n"
          "手で入れ替えず、作成ツールから公開してください。v<番号> のフォルダが 1 つの版で、番号の大きいものが今の版です。\r\n")


# ---------------------------------------------------------------- the settings file's key

@dataclass(frozen=True)
class ConfigItem:
    """`configItem`: where the settings file is kept on the portal."""
    #: The portal (`https://host/portal`); "": the first one `signIn` signs in to.
    portal: str = ""
    #: The item's ID; "" until it is published for the first time.
    item: str = ""
    #: The portal group whose members publish it (「開発者グループ」).
    group: str = ""


def config_item_of(value: Any, problems: list[str]) -> Optional[ConfigItem]:
    """`configItem`: `{ "group": "<group id>", "id": "<item id>", "portal": "https://…/portal" }`; None (why in `problems`)."""
    if not isinstance(value, dict):
        problems.append('configItem は { "group": "グループの ID", "id": "アイテムの ID" } の形で指定')
        return None
    portal = ""
    if value.get("portal") not in (None, ""):
        portal = (sign_in.portal_root(value["portal"]) if isinstance(value["portal"], str) else None) or ""
        if not portal:
            problems.append("configItem.portal はポータルの URL（https://…/portal）で指定")
            return None
    ids = {}
    for key, what in (("id", "アイテム"), ("group", "グループ")):
        v = value.get(key)
        text = v.strip() if isinstance(v, str) else ""
        if v not in (None, "") and not _ID.match(text):
            problems.append(f"configItem.{key} はポータルの{what}の ID で指定")
            return None
        ids[key] = text
    if not ids["id"] and not ids["group"]:
        problems.append("configItem には id（アイテムの ID）か group（公開する人のグループの ID）が必要")
        return None
    return ConfigItem(portal, ids["id"], ids["group"])


class ConfigItemKeys:
    #: `configItem`: the portal item the settings file itself is kept in and handed out from (core/config_item.py).
    config_item: Optional[ConfigItem] = setting("configItem", config_item_of)


def portal_for(link: Optional[ConfigItem], rules: Sequence[sign_in.SignInRule]) -> Optional[str]:
    """The portal the item is on: the one written, else the first one `signIn` (`rules`) signs in to; None when there is none."""
    if link is None:
        return None
    if link.portal:
        return link.portal
    return next((r.portal.rstrip("/") for r in rules if r.method in ("iwa", "saml") and r.portal), None)


def config_item_problems(link: Optional[ConfigItem], rules: Sequence[sign_in.SignInRule]) -> list[str]:
    """`configItem` without a portal: the item would silently never be read."""
    if link is None or portal_for(link, rules):
        return []
    return ["configItem のポータルが不明（signIn に iwa か saml のポータルを記述するか、configItem.portal を指定）"]


# ---------------------------------------------------------------- the settings file's text

def wrong_answer(text: str) -> str:
    """
    Why the text read from a server is not a settings file ("" when it is one): a server that wants a sign-in, or has
    an error, may answer 200 with its own page or `{"error": …}`, which would be read as a settings file saying nothing.
    """
    if re.match(r"\s*<", text):
        return "設定ファイルではなく Web ページの応答（サインインのページなど）"
    try:
        value = load_jsonc(text)
    except JsoncError as error:
        return str(error)
    if not isinstance(value, dict):
        return "設定はオブジェクトで指定"
    error = value.get("error")
    if isinstance(error, dict) and ("code" in error or "message" in error):
        return f"サーバーのエラーの応答（{error.get('code')} {error.get('message') or ''}".rstrip() + "）"
    return ""


def without_tokens(value: Any) -> Any:
    """
    A settings file's value with every `token` left out, and the secret parameters of its URLs too: tokens are never
    kept on a PC, nor used by MIKAGE.
    """
    if isinstance(value, dict):
        return {k: without_tokens(v) for k, v in value.items() if k != "token"}
    if isinstance(value, list):
        return [without_tokens(v) for v in value]
    if isinstance(value, str) and "=" in value and _WEB.match(value):
        return re.sub(r"[?&]$", "", _SECRET_PARAM.sub(lambda m: m.group(1), value))
    return value


#: A URL's query parameters that carry a secret (`?token=…` of a moving feed, an API key).
_SECRET_PARAM = re.compile(r"([?&])(token|access_token|apikey|api_key|key|password|secret)=[^&#]*&?", re.IGNORECASE)


def file_path(value: Any) -> str:
    """
    A 付属ファイル's path as the item keeps it (`schemas/order.json`), from one written in the settings; "" for one that is
    no file beside the settings file (a URL, an absolute path, one going out of the folder).
    """
    if not isinstance(value, str) or not value.strip() or _WEB.match(value.strip()):
        return ""
    text = value.strip().replace("\\", "/")
    if text.startswith("/") or ":" in text or any(ord(c) < 32 for c in text):
        return ""
    parts = [p for p in text.split("/") if p not in ("", ".")]
    if not parts or ".." in parts:
        return ""
    return "/".join(parts)


def files_of(value: Any) -> list[str]:
    """The 付属ファイル a settings file's value names: the JSON Schemas (`schema`) written as a relative path."""
    out: dict[str, None] = {}

    def walk(v: Any) -> None:
        if isinstance(v, dict):
            for k, sub in v.items():
                if k == "schema" and isinstance(sub, str):
                    if file_path(sub):
                        out.setdefault(file_path(sub))
                else:
                    walk(sub)
        elif isinstance(v, list):
            for sub in v:
                walk(sub)

    walk(value)
    return list(out)


# ---------------------------------------------------------------- versions

def version_numbers(text: str) -> tuple[int, ...]:
    """A MIKAGE version as numbers (`0.4.0.20261228090000`), for comparing; () when there is none."""
    return tuple(int(n) for n in re.findall(r"\d+", text or ""))


@dataclass(frozen=True)
class Version:
    """One version of the settings file: its number (1, 2, …), when (ISO, UTC) and by whom it was published, and why."""
    number: int
    at: str = ""
    by: str = ""
    memo: str = ""
    #: The MIKAGE it needs at least ("": any).
    needs: str = ""

    @property
    def when(self) -> str:
        """When it was published, in the person's zone (「2027-01-12 09:30」)."""
        return time_display.text(self.at) if self.at else ""

    @property
    def shown(self) -> str:
        """「第 12 版（2027-01-12 09:30）」."""
        return f"第 {self.number} 版" + (f"（{self.when}）" if self.when else "")

    def value(self) -> dict:
        return {"number": self.number, "at": self.at, "by": self.by, "memo": self.memo, "needs": self.needs}


def version_of(value: Any) -> Optional[Version]:
    if not isinstance(value, dict) or not isinstance(value.get("number"), int) or isinstance(value["number"], bool) or value["number"] < 1:
        return None
    return Version(value["number"], *(v if isinstance(v, str) else "" for v in (value.get(k) for k in ("at", "by", "memo", "needs"))))


@dataclass(frozen=True)
class Published:
    """A version with what it holds: the settings file's text and its 付属ファイル (path → bytes)."""
    version: Version
    text: str
    files: Mapping[str, bytes] = field(default_factory=dict)


def refusal(published: Published, mikage: str) -> str:
    """Why this MIKAGE (its version `mikage`) does not work by a version ("" when it does)."""
    why = wrong_answer(published.text)
    if why:
        return f"設定ファイルは読み込み不可（{why}）"
    needs, own = version_numbers(published.version.needs), version_numbers(mikage)
    if needs and own < needs:
        return f"MIKAGE {published.version.needs} 以降が必要（この PC は {mikage or '版が不明'}）"
    return ""


class BrokenItem(EsriError):
    """The item's file is not what MIKAGE publishes."""

    code = "E702"


class NewerItem(BrokenItem):
    """The item was published by a newer MIKAGE, in a way this one cannot read (nor write over)."""


def pack(versions: Sequence[Published]) -> bytes:
    """The item's zip: the newest version and at most KEEP before it."""
    kept = sorted(versions, key=lambda p: p.version.number, reverse=True)[:KEEP + 1]
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", README)
        z.writestr(MANIFEST, json.dumps({"format": FORMAT, "versions": [{**p.version.value(), "files": sorted(p.files)} for p in kept]},
                                        ensure_ascii=False, indent=1))
        for p in kept:
            z.writestr(f"v{p.version.number}/{CONFIG}", p.text)
            for path in sorted(p.files):
                z.writestr(f"v{p.version.number}/files/{path}", p.files[path])
    return out.getvalue()


def unpack(data: bytes) -> list[Published]:
    """The versions of an item's zip, the newest first; raises BrokenItem (or EsriError with the portal's own answer)."""
    if data[:2] != b"PK":
        if data.lstrip()[:1] in (b"{", b"<"):
            raise EsriError(code="E104", detail=f"アイテムのファイル：{wrong_answer(data.decode('utf-8', 'replace')) or 'zip 以外の応答'}")
        raise BrokenItem(detail="アイテムのファイルは zip 以外")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            infos = z.infolist()
            if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_BYTES:
                raise BrokenItem(detail="アイテムの zip が過大")
            manifest = json.loads(z.read(MANIFEST).decode("utf-8-sig"))
            if not isinstance(manifest, dict) or not isinstance(manifest.get("versions"), list):
                raise ValueError("manifest.json")
            if manifest.get("format") != FORMAT:
                raise NewerItem("ポータルの設定ファイルは新しい MIKAGE で公開したもの（MIKAGE の更新が必要）", detail=f"format {manifest.get('format')}")
            out: list[Published] = []
            for v in manifest["versions"]:
                version = version_of(v)
                if version is None:
                    raise ValueError("versions")
                files = {}
                for path in v.get("files") or []:
                    if file_path(path) != path:  # (never written outside the copy's folder)
                        raise ValueError(f"files: {path}")
                    files[path] = z.read(f"v{version.number}/files/{path}")
                out.append(Published(version, z.read(f"v{version.number}/{CONFIG}").decode("utf-8-sig"), files))
    except (zipfile.BadZipFile, KeyError, ValueError, AttributeError, TypeError, NotImplementedError, RuntimeError, EOFError, OSError) as error:
        raise BrokenItem(detail=f"アイテムの zip は読み込み不可（{error}）") from None
    if not out:
        raise BrokenItem(detail="アイテムの zip に版なし")
    return sorted(out, key=lambda p: p.version.number, reverse=True)


# ---------------------------------------------------------------- the portal

#: `ask(url, params)`: a portal page's JSON (EsriClient.ask); `get(url)`: a page's bytes.
Ask = Callable[[str, dict], dict]
Get = Callable[[str], bytes]


def rest(portal: str) -> str:
    return f"{portal.rstrip('/')}/sharing/rest"


def item_page(portal: str, item: str) -> str:
    """The item's page in the portal."""
    return f"{portal.rstrip('/')}/home/item.html?id={item}"


def read_item(ask: Ask, get: Get, portal: str, item: str, known: Optional[int] = None) -> Optional[tuple[int, list[Published]]]:
    """
    What the portal has now: (when the item last changed there (ms), its versions, the newest first); None when that is
    still `known`. Raises EsriError.
    """
    info = ask(f"{rest(portal)}/content/items/{item}", {})
    modified = info.get("modified")
    modified = int(modified) if isinstance(modified, (int, float)) and not isinstance(modified, bool) else 0
    if known is not None and modified and modified == known:
        return None
    return modified, unpack(get(f"{rest(portal)}/content/items/{item}/data"))


# ---------------------------------------------------------------- the copies on this PC

@dataclass(frozen=True)
class Copy:
    """A version kept on this PC: the settings file's text and the folder of its 付属ファイル."""
    version: Version
    text: str
    folder: str
    #: When the portal's item last changed as this one was read (ms).
    modified: int = 0

    def file(self, path: Any) -> str:
        """Where a 付属ファイル (written in the settings as a relative path) is on this PC; "" when this version has none."""
        name = file_path(path)
        full = os.path.join(self.folder, "files", *name.split("/")) if name else ""
        return full if full and os.path.isfile(full) else ""


def with_files(value: Any, copy: Optional[Copy]) -> Any:
    """A settings file's value whose 付属ファイル are written as where they are on this PC (for settings written elsewhere)."""
    if copy is None:
        return value
    if isinstance(value, dict):
        return {k: (copy.file(v) or v) if k == "schema" and isinstance(v, str) else with_files(v, copy) for k, v in value.items()}
    if isinstance(value, list):
        return [with_files(v, copy) for v in value]
    return value


class Copies:
    """
    The copies of a PC (or of a tool without QGIS) in `folder`: `state.json` says which item the base's settings name,
    the copy in use (`current`) and one read since and not used yet (`waiting`); each version is a folder of its own, so
    one in use is never written over (two QGIS of one profile).
    """

    STATE = "state.json"

    def __init__(self, folder: str):
        self.folder = folder

    # ---- state.json

    def _state(self) -> dict:
        try:
            with open(os.path.join(self.folder, self.STATE), encoding="utf-8") as f:
                value = json.load(f)
        except (OSError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    def _write(self, state: dict) -> None:
        os.makedirs(self.folder, exist_ok=True)
        path = os.path.join(self.folder, self.STATE)
        beside = f"{path}.{os.getpid()}"
        with open(beside, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        os.replace(beside, path)

    # ---- which item

    def link(self, base: str) -> Optional[ConfigItem]:
        """The item the base's settings named when they were last read (its portal filled in), or None."""
        state = self._state()
        if state.get("base") != base or not state.get("portal"):
            return None
        return ConfigItem(*(str(state.get(k) or "") for k in ("portal", "item", "group")))

    def remember(self, base: str, link: Optional[ConfigItem]) -> Optional[ConfigItem]:
        """
        Keeps the item `base` names (its portal known), None for none, and gives it. One without an ID yet takes the ID
        published from this PC for the same portal and group (until a settings file with the ID is handed out).
        """
        state = self._state()
        if link is None:
            if state:
                self.forget()
            return None
        if not link.item and state.get("portal") == link.portal and state.get("group") == link.group and state.get("item"):
            link = replace(link, item=str(state["item"]))
        said = {"base": base, "portal": link.portal, "item": link.item, "group": link.group}
        if any(state.get(k) != v for k, v in said.items()):
            if (state.get("portal"), state.get("item")) != (link.portal, link.item):
                state = {}  # another item: the copies of the one before are not its
            self._write({**state, **said})
        return link

    def forget(self) -> None:
        """The settings name no item any more: the copies go."""
        shutil.rmtree(self.folder, ignore_errors=True)

    # ---- the versions

    def _copy(self, name: Any) -> Optional[Copy]:
        if not isinstance(name, str) or not name or os.path.basename(name) != name:
            return None
        folder = os.path.join(self.folder, name)
        try:
            with open(os.path.join(folder, "version.json"), encoding="utf-8") as f:
                value = json.load(f)
            with open(os.path.join(folder, CONFIG), encoding="utf-8-sig") as f:
                text = f.read()
        except (OSError, ValueError):
            return None
        version = version_of(value)
        if version is None or wrong_answer(text):
            return None
        return Copy(version, text, folder, int(value.get("modified") or 0))

    def current(self) -> Optional[Copy]:
        """The copy in use, None when there is none (or it cannot be read)."""
        return self._copy(self._state().get("current"))

    def waiting(self) -> Optional[Copy]:
        """A newer version read since, used from the next reading of the settings; None when there is none."""
        return self._copy(self._state().get("waiting"))

    def modified(self) -> Optional[int]:
        """The portal's last change known here (what need not be read again), None when there is no copy."""
        newest = self.waiting() or self.current()
        return newest.modified if newest is not None else None

    def keep(self, published: Published, modified: int) -> Copy:
        """Writes a version read from the portal beside the one in use; it waits for `use`. Raises OSError."""
        name = f"{published.version.number}-{modified}"
        folder = os.path.join(self.folder, name)
        text = published.text
        value = load_jsonc(text)
        if without_tokens(value) != value:
            text = json.dumps(without_tokens(value), ensure_ascii=False, indent=2) + "\n"
        os.makedirs(folder, exist_ok=True)
        for path, data in published.files.items():
            full = os.path.join(folder, "files", *path.split("/"))
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as f:
                f.write(data)
        with open(os.path.join(folder, CONFIG), "w", encoding="utf-8", newline="") as f:
            f.write(text)
        with open(os.path.join(folder, "version.json"), "w", encoding="utf-8") as f:
            json.dump({**published.version.value(), "modified": modified}, f, ensure_ascii=False)
        self._write({**self._state(), "waiting": name})
        return Copy(published.version, text, folder, modified)

    def use(self) -> Optional[Copy]:
        """The copy to work by from now on: the one waiting when there is one, else the one in use; None for none."""
        state = self._state()
        if state.get("waiting") and self._copy(state["waiting"]) is not None:
            state = {**state, "before": state.get("current") or "", "current": state["waiting"], "waiting": ""}
            try:
                self._write(state)
            except OSError:
                pass  # (the next start takes it again)
            self._clean({str(state.get(k) or "") for k in ("current", "before")})
        return self._copy(state.get("current"))

    def _clean(self, keep: Iterable[str]) -> None:
        """The versions no longer needed go; the one before stays (another QGIS of this profile may still read it)."""
        keep = set(keep)
        try:
            names = os.listdir(self.folder)
        except OSError:
            return
        for name in names:
            path = os.path.join(self.folder, name)
            if name not in keep and os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)


@dataclass(frozen=True)
class Taken:
    """What asking the portal came to: a newer version kept (`copy`), or one that is not used and `why`; neither: nothing new."""
    copy: Optional[Copy] = None
    why: str = ""
    #: When the item last changed there (ms); 0 when it is still the one known.
    modified: int = 0


def take(copies: Copies, ask: Ask, get: Get, link: ConfigItem, mikage: str, refused: int = 0) -> Taken:
    """
    Asks the portal for a version newer than the copy and keeps it (waiting for `Copies.use`). `refused`: the change
    (ms) already found of no use here (not read again). Raises EsriError or OSError when it cannot.
    """
    found = read_item(ask, get, link.portal, link.item, refused or copies.modified())
    if found is None:
        return Taken()
    modified, versions = found
    why = refusal(versions[0], mikage)
    if why:
        return Taken(None, f"ポータルの{versions[0].version.shown}は使用不可: {why}", modified)
    return Taken(copies.keep(versions[0], modified), "", modified)
