"""
The 入力 parts' env without QGIS (`python3 -m mikage.core.analysis_server`:
the tool's browser tests against mock_esri, core/dash_inputs/__init__.py):
the settings file's servers asked plainly, the user as editTracking names
it, every role allowed (`roles`: the codes to try others), 観測記録's book made
of the first observation store (no local one), its changes one at a time,
the named areas over an image not cut (no geometry library here), what was
written and the commands kept (`changes`, `commands`).
"""
from __future__ import annotations

import json
import threading
from typing import Any, Callable, Optional, Sequence

from .common import AreaPart, InputError


class PlainInputEnv:
    def __init__(self, settings: Callable[[], dict], ask: Callable[[str, dict], dict], roles: Optional[Sequence[str]] = None,
                 files: str = "", out: str = "", upload: Optional[Callable[[str, str, bytes], dict]] = None, row_files: Any = None):
        self.settings, self._ask = settings, ask
        #: チケット管理's attachments (core/tickets Files), None without.
        self.row_files = row_files
        #: 撮像計画ファイル出力's web tool 「日次の計算」: a multipart POST of a file (its uploads), None without.
        self.upload = upload
        #: 撮像計画ファイル出力: where relative schema paths start (the settings file's folder), and the folder of the
        #: systems that name none (QGIS: the dock's 出力先).
        self.files, self.out = files, out
        #: The roles' codes (core/roles.py) the person has; None: every feature (no roles ticked, admin's too).
        self.roles = roles
        #: The 表示の窓口 beside it (analysis_server sets it).
        self.dash_views: Any = None
        self.changes: list[tuple[str, list[str]]] = []
        self.commands: list[tuple[str, dict]] = []
        self._client = None
        self._book = None
        self._book_of = None
        self._lock = threading.RLock()

    def _parsed(self):
        from .. import classification, config_links
        from ..config import parse_config

        value = (self.settings() or {}).get("config")
        if value is None:
            return None
        config, _problems = parse_config(value)
        # (As qgis_io/context.py does.)
        classification.use(config.classification)
        config_links.use(config)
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

    def book(self):
        from ..obs.api import ObservationBook, store_sets

        config = self._parsed()
        stores = list(getattr(config, "observation_stores", None) or []) if config is not None else []
        if not stores:
            return None
        with self._lock:
            key = json.dumps(stores[0].url)
            if self._book is None or self._book_of != key:
                def no_gpkg():
                    raise InputError("この保存先は使用不可（ローカルの GeoPackage なし）")

                s = store_sets(stores[:1], config.observation_vocabulary, no_gpkg, self.client, local=False,
                               changes=getattr(config, "data_changes", None))[0]
                user = self.user()
                self._book = ObservationBook(s.records, s.areas, s.taxonomy, s.vocabulary, observer=lambda: user)
                self._book_of = key
            return self._book

    def run(self, label: str, work: Callable[[Any], Any], read: bool = False) -> Any:
        book = self.book()
        with self._lock:
            try:
                return work(book)
            except InputError:
                raise
            except Exception as error:  # noqa: BLE001 (said as QGIS's dock says a task's failure)
                raise InputError(f"{label}に失敗: {error}") from None

    def cut(self, found, footprint, image_id: str, shows=None) -> tuple[list[AreaPart], float, tuple]:
        """The named areas as they are (not cut by the footprint), the smaller first; no 不可範囲 read."""
        from ..shapes import ring_area

        parts = [AreaPart(area.id, area.name or area.id, rings) for area, rings in found]
        parts.sort(key=lambda p: (sum(abs(ring_area(r)) for r in p.rings), p.name.casefold()))
        return parts, 0.0, ()

    def changed(self, part: str, ids: Sequence[str]) -> None:
        self.changes.append((part, list(ids)))

    def command(self, name: str, value: dict) -> dict:
        self.commands.append((name, dict(value)))
        return {"message": f"MIKAGE なし: {name} を記録"}

    def views(self) -> Any:
        return self.dash_views

    def listed(self, record: Any) -> Any:
        """The record, or the 結合画像 of the table (`imageJoins`) it is a scene of (a box around its scenes; no 結合ルール here)."""
        from ..catalog.api import listed_image, records_by_ids
        from ..image_joins import joined_listed, load_joins

        source = getattr(self._parsed(), "image_joins", None)
        joins = load_joins(self.client(), source, [record.id]) if source is not None and record.id else []
        if not joins:
            return listed_image(record)
        return joined_listed(joins[0], records_by_ids(self.client(), record.catalog, list(joins[0].scenes), None), lambda _rings: [])

    def files_of_rows(self) -> Any:
        return self.row_files

    def folder(self) -> str:
        return ""

    def finishing(self) -> tuple:
        """No named areas (the 地域 made from the records), everyone's records reviewed."""
        return None, None


__all__ = ["PlainInputEnv"]
