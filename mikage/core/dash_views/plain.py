"""
The 表示 parts' env without QGIS (`python3 -m mikage.core.analysis_server`: the tool's browser
tests against mock_esri, core/dash_views/__init__.py): the settings file's servers asked plainly,
the user as editTracking names it, every role allowed (`roles`: the codes to try others), files
fetched without a sign-in, what QGIS would have now given as it is (`looks`: name → a value, or
fn(value), or a function giving that dict each time (a file read again: the browser tests change it); a name not
given: ViewError, as without QGIS), and an image's file as its catalog record writes it (no `pathMappings`, no
folders looked into).
"""
from __future__ import annotations

import json
from typing import Any, Callable, Optional, Sequence

from .common import FoundImage, Placed, ViewError

#: What a part that needs QGIS is told here.
NO_QGIS = "QGIS なし（MIKAGE のプラグインから開いたときに使用可能）"


class PlainViewEnv:
    def __init__(self, settings: Callable[[], dict], ask: Callable[[str, dict], dict], fetch: Optional[Callable[[str], bytes]] = None,
                 roles: Optional[Sequence[str]] = None, looks: Any = None):
        self.settings, self._ask, self._fetch = settings, ask, fetch
        #: The roles' codes (core/roles.py) the person has; None: every feature.
        self.roles = roles
        self.looks = looks if callable(looks) else dict(looks or {})
        #: The 入力の窓口 beside it (analysis_server sets it).
        self.dash_inputs: Any = None
        self._client = None

    def _parsed(self):
        from ..config import parse_config

        value = (self.settings() or {}).get("config")
        if value is None:
            return None
        config, _problems = parse_config(value)
        return config

    def ready(self) -> Optional[str]:
        return None if self._parsed() is not None else "設定ファイルなし"

    def config(self):
        return self._parsed()

    def client(self):
        from ..esri import EsriClient

        if self._client is None:
            def transport(url: str, form: dict) -> bytes:
                return json.dumps(self._ask(url, {k: v for k, v in form.items() if k != "f"})).encode("utf-8")

            self._client = EsriClient(transport)
        return self._client

    def user(self) -> str:
        from ..edit_stamp import user_name

        config = self._parsed()
        return user_name(getattr(config, "edit_tracking", None)) if config is not None else ""

    def names(self) -> list[str]:
        from ..obs.api import my_names

        return my_names("", self.user())

    def allows(self, feature: str) -> bool:
        if self.roles is None:
            return True
        from ..roles import allows

        return allows(feature, self.roles)

    def fetch(self, url: str) -> bytes:
        if self._fetch is None:
            raise ViewError("この MIKAGE はファイルを取得しない")
        return self._fetch(url)

    def image(self, image_id: str) -> FoundImage:
        from .images import image_of

        config = self._parsed()
        return image_of(list(config.image_catalogs) if config is not None else [], self.client(), image_id)

    def placed(self, image_id: str, path: str, file: str) -> Placed:
        """The file as GDAL reads it (the VRTs of 画像の置き直し and クイック幾何補正 are kept in QGIS's profile)."""
        return Placed(path)

    def inputs(self) -> Any:
        return self.dash_inputs

    def qgis(self, name: str, value: dict) -> Any:
        looks = self.looks() if callable(self.looks) else self.looks
        if not isinstance(looks, dict) or name not in looks:
            raise ViewError(NO_QGIS)
        look = looks[name]
        return look(value) if callable(look) else look


__all__ = ["NO_QGIS", "PlainViewEnv"]
