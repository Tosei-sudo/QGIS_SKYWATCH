"""
What every 表示 part shares (core/dash_views/__init__.py has the addresses): the env (ViewEnv:
what MIKAGE gives the parts, QGIS's in ui/dash_views_web.py, the plain one in plain.py), one
request (`Ask`), a picture answered as its bytes (`Picture`). The values the page sends are read
with the 入力 parts' helpers (core/dash_inputs/common.py: text, number, whole, field_of, texts).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Protocol

from ..dash_inputs.common import Capped, field_of, number, text, texts, whole


class ViewError(ValueError):
    """What the page asked cannot be shown now: why, said on the page as it is (400)."""


#: What is said of an image over the 表示の上限 of the dashboard.
OVER = "表示の上限を超える画像"
#: The most bytes a picture may have (a tile, a chip, a sky chart: far less).
MAX_PICTURE = 32 * 1024 * 1024


@dataclass(frozen=True)
class Placed:
    """
    An image's file as QGIS shows it on the map (ViewEnv.placed): what GDAL opens for it (the file itself, or a VRT of it:
    画像の置き直し, 位置ずらし, クイック幾何補正).
    """
    path: str
    #: Said on the page: the move or the correction shown, or why the one kept could not be ('' neither).
    note: str = ""
    #: クイック幾何補正: the VRT and GDAL's transformer options that find the file's own pixels (`path`'s pixels are the map's then).
    model: str = ""
    options: tuple = ()
    #: What GDAL opens for the file as its own georeferencing places it, when `path` is moved or corrected ('' `path` does).
    own: str = ""
    #: 位置ずらし: how far it is moved (dx, dy) and the CRS of that (WKT); () not moved.
    shift: tuple = ()


@dataclass
class FoundImage:
    """An image of the image catalogs found by its id (ViewEnv.image): its files here, and what the catalog says of it."""
    id: str
    #: Its files: (the path here or the URL, its name as shown), the catalog's order.
    files: list = field(default_factory=list)
    #: When it was taken (ms), None when the catalog does not say.
    acquired: Optional[int] = None
    #: The catalog it was found in (its label).
    catalog: str = ""
    #: 機密区分 as its catalog says ('' its table's).
    level: str = ""
    #: An image open in QGIS that no catalog has: as its layer shows it.
    placed: Optional[Placed] = None


@dataclass
class Picture:
    """An answer that is not JSON: its bytes and their kind (image/png, image/jpeg, …). Never kept by the browser."""
    data: bytes = field(repr=False)
    kind: str = "image/png"


class ViewEnv(Protocol):
    """What MIKAGE gives the 表示 parts (a thread of the page's server calls these)."""

    def ready(self) -> Optional[str]: ...  # why nothing can be shown now (no settings file, loading…), or None

    def config(self) -> Any: ...  # the settings file (core/config.Config), None without

    def client(self) -> Any: ...  # an EsriClient (MIKAGE's sign-in)

    def user(self) -> str: ...  # the person's user name (editTracking's)

    def names(self) -> list[str]: ...  # one's names (記録者 name and user name: 「自分の」)

    def allows(self, feature: str) -> bool: ...  # the roles (担当) in use have it (core/roles.FEATURES)

    def fetch(self, url: str) -> bytes: ...  # a file or feed the browser cannot reach, through MIKAGE (its sign-in, proxy)

    def qgis(self, name: str, value: dict) -> Any: ...  # what QGIS has now (LOOKS of ui/dash_views_web.py); ViewError without QGIS

    def image(self, image_id: str) -> FoundImage: ...  # an image of the catalogs by its id, its files found here; ViewError why not

    def placed(self, image_id: str, path: str, file: str) -> Placed: ...  # a file of an image as QGIS places it when opened (`file`: as shown)

    def inputs(self) -> Any: ...  # the 入力の窓口 (core/dash_inputs.Inputs), whose book of 観測記録 is read; None without


@dataclass
class Ask(Capped):
    """One request of the page: the env, its moment (ms), the query of its address, and what the parts keep between requests."""
    env: ViewEnv
    now: int
    query: dict = field(default_factory=dict)
    #: Kept by the window across requests: the parts' own keys.
    kept: dict = field(default_factory=dict)

    def config(self) -> Any:
        c = self.env.config()
        if c is None:
            raise ViewError("MIKAGE に設定ファイルなし（MIKAGE の「設定…」で選ぶ）")
        return c

    def client(self) -> Any:
        return self.env.client()

    def need(self, feature: str, what: str) -> None:
        """A ViewError unless the roles (担当) in use have `feature` (`what`: what is shown, as said)."""
        if not self.env.allows(feature):
            from ..roles import refusal

            raise ViewError(f"{what}は{refusal(feature) or '担当の機能外'}")

    def arg(self, name: str, limit: int = 500) -> str:
        """A value of the address's query (its first; '' without)."""
        values = self.query.get(name) if isinstance(self.query, dict) else None
        if isinstance(values, (list, tuple)):
            values = values[0] if values else ""
        return text(values, limit)

    def fetch(self, url: str) -> bytes:
        return self.env.fetch(url)

    def qgis(self, name: str, value: Optional[dict] = None) -> Any:
        """What QGIS has now (`name`: a LOOK of ui/dash_views_web.py); ViewError when MIKAGE runs without QGIS."""
        return self.env.qgis(name, dict(value or {}))

    def image(self, image_id: str) -> FoundImage:
        """
        An image of the image catalogs by its id, with its files found on this PC (as 画像カタログ's 「開く」 finds them).
        Refused when it is over the 表示の上限.
        """
        found = self.env.image(image_id)
        if not self.shows_image(found.level):
            raise ViewError(OVER)
        return found


__all__ = ["Ask", "FoundImage", "MAX_PICTURE", "OVER", "Picture", "Placed", "ViewEnv", "ViewError", "field_of", "number", "text", "texts", "whole"]
