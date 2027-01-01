"""
What every 入力 part shares (core/dash_inputs/__init__.py has the addresses):
the env (InputEnv: what MIKAGE gives the parts, QGIS's in
ui/dash_inputs_web.py, the plain one in plain.py), one request (`Ask`), the
values the page sends read safely, and an image found again by its id.
"""
from __future__ import annotations

import hashlib
import json
import math
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from functools import cached_property
from typing import Any, Callable, Optional, Protocol, Sequence

from .. import classification


class InputError(ValueError):
    """What the page asked cannot be done now: why, said on the page as it is (400)."""


@dataclass
class AreaPart:
    """A named area an image shows, as 画像の評価 lists it: cut by the footprint (when MIKAGE can cut), what is in it."""
    area_id: str
    name: str
    rings: list = field(default_factory=list, repr=False)
    #: The image's records inside it.
    records: int = 0
    #: The share of it the 不可範囲 cover (0–1), and their reasons.
    unseen: float = 0.0
    reasons: tuple = ()


class InputEnv(Protocol):
    """What MIKAGE gives the 入力 parts (a thread of the page's server calls these)."""

    def ready(self) -> Optional[str]: ...  # why nothing can be written now (no settings file, loading…), or None

    def config(self) -> Any: ...  # the settings file (core/config.Config), None without

    def client(self) -> Any: ...  # an EsriClient (MIKAGE's sign-in)

    def user(self) -> str: ...  # the person's user name (editTracking's: who writes)

    def names(self) -> list[str]: ...  # one's names (記録者 name and user name: 「自分の」)

    def allows(self, feature: str) -> bool: ...  # the roles (担当) in use have it (core/roles.FEATURES)

    def book(self) -> Any: ...  # 観測記録's book (core/obs ObservationBook), None before a store is chosen

    def run(self, label: str, work: Callable[[Any], Any], read: bool = False) -> Any: ...
    # work(book) in the book's order (`read`: it only reads), its value; InputError with why when it fails

    def cut(self, found: Sequence[tuple], footprint: Optional[list], image_id: str,
            shows: Optional[Callable[[str, str], bool]] = None) -> tuple[list[AreaPart], float, tuple]: ...
    # named areas (OrgArea, rings) cut by the footprint; the share of the whole image the 不可範囲 cover, their reasons
    # (`shows(table, 機密区分)`: only the records and 不可範囲 it says)

    def changed(self, part: str, ids: Sequence[str]) -> None: ...  # written: what QGIS shows of `ids` read again

    def command(self, name: str, value: dict) -> dict: ...  # 「MIKAGE で開く」 and the like: {message}

    def views(self) -> Any: ...  # the 表示の窓口 (core/dash_views.Views), whose images a record is put on; None without

    def listed(self, record: Any) -> Any: ...  # a catalog's record as 観測記録 records on it (ListedImage): the 結合画像 it is a scene of

    def files_of_rows(self) -> Any: ...  # a file POSTed to and read from an ArcGIS row's attachments (core/tickets Files), None: not here

    def folder(self) -> str: ...  # where what MIKAGE keeps on this PC goes (the QGIS profile's), '' nowhere

    def finishing(self) -> tuple: ...  # 完了: (areas_for, double_check) of book.submit_work, None each without


# ---- the values the page sends ----------------------------------------------------------------------


def text(value: Any, limit: int = 500) -> str:
    """A text the page sent (cut to `limit`), '' for anything else."""
    return value.strip()[:limit] if isinstance(value, str) else ""


def typed(value: Any, label: str, most: int) -> str:
    """
    A text typed on the page, to be kept as typed ('' for anything else): one longer than `most` is said, never cut
    without a word (`text` is for ids and choices). As MIKAGE's own screens say it (esri.too_long, which says it of a
    column shorter than `most` when it is saved).
    """
    out = value.strip() if isinstance(value, str) else ""
    if len(out) > most:
        raise InputError(f"{label}は {most} 文字以内で入力（今は {len(out)} 文字）")
    return out


def number(value: Any) -> Optional[float]:
    """A finite number the page sent (or a text of one), None for anything else."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str) and value.strip():
        try:
            value = float(value)
        except ValueError:
            return None
    if not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def whole(value: Any) -> Optional[int]:
    """A whole number (an object id, a time in ms), None for anything else."""
    n = number(value)
    return int(n) if n is not None and n == int(n) else None


def field_of(body: Any, name: str) -> Any:
    return body.get(name) if isinstance(body, dict) else None


def texts(value: Any, most: int = 50, limit: int = 200) -> list[str]:
    """A list of texts the page sent (each once, the empty left out)."""
    if not isinstance(value, list):
        return []
    return list(dict.fromkeys(t for t in (text(v, limit) for v in value[:most]) if t))


def wrote(*sources: Any) -> list[str]:
    """The layers written (their URLs: the page reads again the panels on them), of EsriSources or URLs; None left out."""
    out = []
    for s in sources:
        url = s if isinstance(s, str) else getattr(s, "url", None)
        if isinstance(url, str) and url and url not in out:
            out.append(url)
    return out


# ---- one request ----------------------------------------------------------------------------------


#: An image found again by its id kept this long (s): the form and its save ask once.
IMAGE_S = 300
#: Saves whose end the page did not see, kept at most (Ask.made).
SAVES = 200
#: What a part that cannot leave out one item at a time (no `CAPPED`) says under a 表示の上限.
NOT_CAPPED = "表示の上限のあるダッシュボードでは使用不可（1 件ごとに除外できない部品）"


class Capped:
    """The 表示の上限 of a request (`cap` of its address: core/classification.Cap), of both windows' Ask. Without one everything is shown."""
    query: dict

    @cached_property
    def cap(self) -> Optional[classification.Cap]:
        given = self.query.get("cap") if isinstance(self.query, dict) else None
        if isinstance(given, (list, tuple)):
            given = given[0] if given else ""
        return classification.cap_of(given)

    def shows(self, table: str, *levels: Any) -> bool:
        """Whether an item of `table` with these 機密区分 (its own, its image's) may be shown."""
        cap = self.cap
        return cap is None or cap.allows(classification.current().of_item(table, *levels))

    def shows_image(self, level: Any) -> bool:
        """Whether an image with the 機密区分 its catalog says may be shown."""
        cap = self.cap
        return cap is None or cap.allows(classification.current().of_image(level))


@dataclass
class Ask(Capped):
    """One request of the page: the env, its moment (ms), the query of its address, and what the parts keep between requests."""
    env: InputEnv
    now: int
    query: dict = field(default_factory=dict)
    #: Kept by the window across requests (InputImage by id, …): the parts' own keys.
    kept: dict = field(default_factory=dict)
    #: Which save this is (`save_key`: its address and what was sent; '' for a read).
    save: str = ""
    #: The same save was sent before and the page did not see it go through (known once `made` was asked).
    again: bool = False
    #: Something of the save is still to be done though the page is answered (a 通報 put out but not in its table).
    unfinished: bool = False

    def made(self, make: Callable[[], Any]) -> Any:
        """
        What a save makes anew (a new row's id, a 通報's batch, the moment of a memo): the same one when the page sends the
        same save again after one it did not see go through. The answer may have been lost on the way with the row
        written; the save functions look for the id first, so 保存 pressed again is that row, not a second one
        (as QGIS's docks, whose form keeps its item's id; 2026-12-28). A form changed in between is another save.
        """
        if not self.save:
            return make()
        saves: OrderedDict = self.kept.setdefault("saves", OrderedDict())
        self.again = self.save in saves
        if not self.again:
            saves[self.save] = make()
            while len(saves) > SAVES:
                saves.popitem(last=False)
        return saves[self.save]

    def went_through(self) -> None:
        """The page is told that the save is done: the same one sent once more is a new one."""
        if self.save and not self.unfinished:
            self.kept.get("saves", {}).pop(self.save, None)

    def config(self) -> Any:
        c = self.env.config()
        if c is None:
            raise InputError("MIKAGE に設定ファイルなし（MIKAGE の「設定…」で選択）")
        return c

    def client(self) -> Any:
        return self.env.client()

    def user(self) -> str:
        """Who writes; an InputError without one (as QGIS's windows refuse)."""
        user = (self.env.user() or "").strip()
        if not user:
            raise InputError("ユーザー名が不明のため書き込み不可（管理者に連絡: editTracking.user）［E205］")
        return user

    def need(self, feature: str, what: str) -> None:
        """An InputError unless the roles (担当) in use have `feature` (`what`: the action, as said)."""
        if not self.env.allows(feature):
            from ..roles import refusal

            raise InputError(f"{what}は{refusal(feature) or '担当の機能外'}")

    def book(self) -> Any:
        book = self.env.book()
        if book is None:
            raise InputError("観測記録の保存先が未選択（MIKAGE の「観測記録」で選択）")
        return book


def save_key(path: str, query: dict, body: Any) -> str:
    """A save's address and all that was sent, as one short text."""
    said = json.dumps([path, query, body], ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(said.encode("utf-8", "surrogatepass")).hexdigest()


# ---- an image by its id --------------------------------------------------------------------------


@dataclass
class InputImage:
    """An image chosen on the page (its id), found again in the settings' image catalogs."""
    id: str
    name: str = ""
    time: Optional[int] = None
    satellite: str = ""
    #: The catalog it was found in ('' when not found).
    catalog: str = ""
    #: The footprint (WGS 84 rings), None when not known.
    footprint: Optional[list] = None
    #: 機密区分 as its catalog says ('' when not found, or its table's).
    level: str = ""
    #: The catalog's record (core/catalog CatalogRecord), None when not found.
    record: Any = field(default=None, repr=False)

    @property
    def found(self) -> bool:
        return bool(self.catalog)

    def value(self) -> dict[str, Any]:
        """As the page shows it."""
        return {"id": self.id, "name": self.name or self.id, "time": self.time, "satellite": self.satellite, "catalog": self.catalog,
                "found": self.found, "footprint": self.footprint is not None}


def image_of(ask: Ask, item: Any) -> InputImage:
    """
    The image the page chose ({id, name?, time?, sensor?, catalog?}: the
    row's values): read from the settings' image catalogs by its id (the
    catalog named first; its time, sensor and footprint as the catalog has
    them), else as the page gave it (no footprint). Refused when it is over the 表示の上限.
    """
    image = _image_of(ask, item)
    if not ask.shows_image(image.level):
        raise InputError("表示の上限を超える画像")
    return image


def _image_of(ask: Ask, item: Any) -> InputImage:
    if isinstance(item, str):
        item = {"id": item}
    image_id = text(field_of(item, "id"), 500)
    if not image_id:
        raise InputError("画像 ID なし（画像 ID の列のある行を選択）")
    kept: OrderedDict = ask.kept.setdefault("images", OrderedDict())
    old = kept.get(image_id)
    if old is not None and time.monotonic() - old[0] < IMAGE_S:
        return old[1]
    from ..catalog.api import listed_image, records_by_ids

    wanted = text(field_of(item, "catalog"), 300)
    catalogs = list(getattr(ask.config(), "image_catalogs", None) or [])
    catalogs.sort(key=lambda c: c.label != wanted)
    found = None
    for c in catalogs:
        try:
            records = records_by_ids(ask.client(), c, [image_id], None)
        except Exception:  # noqa: BLE001 (a catalog that cannot be read: the next one)
            continue
        if records:
            found = (c, records[0])
            break
    given_time = whole(field_of(item, "time"))
    if found is None:
        image = InputImage(image_id, text(field_of(item, "name"), 500) or image_id, given_time, text(field_of(item, "sensor"), 200))
    else:
        c, r = found
        listed = listed_image(r)
        rings, box = (listed.rings, listed.box) if listed is not None else (None, None)
        if rings is None and box:
            rings = [[[box[0], box[1]], [box[2], box[1]], [box[2], box[3]], [box[0], box[3]], [box[0], box[1]]]]
        when = listed.time if listed is not None and listed.time is not None else given_time
        image = InputImage(r.id, r.id, when, (r.sensor or "").strip(), c.label, rings, r.level, r)
    kept[image_id] = (time.monotonic(), image)
    while len(kept) > 200:
        kept.popitem(last=False)
    return image


def sensor_kind_of(ask: Ask, satellite: str) -> str:
    """The kind of an image's sensor (光学・SAR…), as the 衛星の表 and the 別名 say ('' not known)."""
    from ..obs.api import alert_load_satellite_rows, alert_sensor_of
    from ..plan.api import load_satellite_names

    config, client = ask.config(), ask.client()
    rows, _problems = alert_load_satellite_rows(client, list(config.satellite_catalogs or []))
    had = ask.kept.get("sensor_names")
    if had is None or time.monotonic() - had[0] >= IMAGE_S:
        had = ask.kept["sensor_names"] = (time.monotonic(), load_satellite_names(client, list(config.satellite_aliases or []))[0])
    return alert_sensor_of(satellite, rows, had[1]).kind or ""


__all__ = ["NOT_CAPPED", "AreaPart", "Ask", "Capped", "InputEnv", "InputError", "InputImage", "field_of", "image_of", "number", "save_key", "sensor_kind_of", "text", "texts", "whole", "wrote"]
