"""
設定ファイル作成ツール opened from MIKAGE: the page (tools/config_builder.html, in the zip as web/config_builder.html) and
what core/config_item_page.py needs of this QGIS to publish the settings file: the context's sign-in and its keeper of
the portal's copies (config_item_io.py). Everything here is asked on a thread of the page's server.
"""
from __future__ import annotations

import os
from typing import Any, Optional
from urllib.parse import urljoin

from ..core.config_item import ConfigItem, Published
from ..core.config_item_page import ConfigPage
from ..core.esri import EsriClient, EsriError
from ..core.health import check_all
from ..core.job_tools import plugin_version
from . import network, settings
from .request_io import is_url

#: The page: in the plugin's zip (scripts/build_zip.py puts it there), else the repository's own.
PAGES = (os.path.join(settings.PLUGIN_DIR, "web", "config_builder.html"),
         os.path.join(os.path.dirname(settings.PLUGIN_DIR), "tools", "config_builder.html"))


def builder_page() -> bytes:
    """The page, told that MIKAGE serves it (`data-mikage`: it then has 「公開…」). Raises OSError when it is not there."""
    path = next((p for p in PAGES if os.path.isfile(p)), PAGES[0])
    with open(path, "rb") as f:
        return f.read().replace(b"<html ", b'<html data-mikage="1" ', 1)


class ContextPageEnv:
    """core/config_item_page.PageEnv of a PluginContext."""

    def __init__(self, context):
        self.context = context
        self.mikage = plugin_version()

    def link(self) -> Optional[ConfigItem]:
        return self.context.item.link

    def client(self) -> EsriClient:
        return self.context.esri()

    def get(self, url: str) -> bytes:
        return network.get_bytes(url, settings.auth_for(url))

    def send(self, url: str, fields: dict, name: str, data: bytes) -> bytes:
        return network.post_file(url, fields, "file", name, data, settings.auth_for(url))

    def config(self) -> Any:
        from .analysis_web import settings_of

        return settings_of(self.context.source or "", self.context.config_text)["config"]

    def number(self) -> int:
        item = self.context.item
        return max([v.number for v in (item.waiting, item.copy.version if item.copy is not None else None) if v is not None], default=0)

    def beside(self, path: str) -> Optional[bytes]:
        base = self.context.source or ""
        try:
            if is_url(base):
                url = urljoin(base, path)
                return network.get_bytes(url, settings.auth_for(url))
            with open(os.path.join(os.path.dirname(os.path.abspath(base)), *path.split("/")), "rb") as f:
                return f.read()
        except (OSError, EsriError):
            return None

    def found(self, link: ConfigItem) -> None:
        self.context.item.told_found.emit(link)

    def published(self, link: ConfigItem, version: Published, modified: int) -> None:
        self.context.item.told_published.emit(link, version, modified)

    def results(self, config: Any) -> list:
        return check_all(self.context.esri(), config)


def config_page(context) -> ConfigPage:
    return ConfigPage(ContextPageEnv(context))
