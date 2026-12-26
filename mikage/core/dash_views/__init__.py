"""
ダッシュボードの表示の部品 (tsudo, 2026-12-20: 「MIKAGE本体にある表示はすべてできるようにしたい」
「無いものでもあったほうが高度化できるものとかは入れてね」; 設計に「ほな全部作って」): MIKAGE's
表示の窓口 for the dashboards of the 統合データ分析 page (Tosei-sudo/mikage-analysis), through the
page's server (core/analysis_server.py, `/<token>/mikage/view/<part>/…`).

* Read only: a part reads and shows, it never writes (what a dashboard writes goes through the
  入力 parts, core/dash_inputs). What the page cannot read by itself comes through here: what QGIS
  has open now (MIKAGE と連動), pictures MIKAGE makes from the image files with GDAL (a tile with
  画像補正, a chip around a record), files and feeds the browser cannot reach (a forecast file, a
  moving-object feed without CORS), what only MIKAGE knows (its connections, its notices).
* A picture is answered as its bytes (`Picture`), never kept by the browser (no-store): the page
  holds it in memory only.
* Only a page opened from MIKAGE reaches it. The roles (担当) allow what QGIS allows (Ask.need).

A part is a module of this package (its name the address's `<part>`, listed in PARTS): `LABEL`
(the page's name of it), `state(ask)` → {…} (what the page needs to know first; raises ViewError
with why it cannot be used now), and `ROUTES` {(method, "/path"): fn(ask, body) → a JSON value or
a Picture}. GET routes read the address's query (Ask.arg), POST routes the JSON body (ids, a
shape: what does not fit an address); neither writes. A route raises ViewError for what the person
can put right (said on the page, 400). What only QGIS has (the image open, the selection, the
map's extent) a part asks with Ask.qgis(name, value): QGIS's LOOKS (ui/dash_views_web.py).

Under a dashboard's 表示の上限 (`?cap=…`) only the parts with `CAPPED = True` answer, leaving out what is over it
(Ask.shows, Ask.shows_image): as the 入力 parts (core/dash_inputs/__init__.py).

The page lists the parts in its own order (mikage-analysis src/dash/views.ts VIEW_PARTS); here
each thread of the work adds its lines under its own heading.
"""
from __future__ import annotations

import importlib
import time
from typing import Any, Callable, Optional

from .. import page_audit
from ..dash_inputs.common import NOT_CAPPED
from .common import Ask, Picture, ViewEnv, ViewError

#: The parts, by the name of their module (and address): one line each, under their heading.
PARTS: tuple[str, ...] = (
    # MIKAGE とのつながり（連動・分担・通知・接続）
    "follow",

    # 撮像計画
    "sky",
    "cloud_map",

    # 画像と地図
    "image_view",
    "moving",

    # 観測記録と基礎情報
    "obs_flow",
    "teach_export",

    # 見せ方

    # 管理（「ログ分析」のタブ。ダッシュボードの部品ではない）
    "logs",
)


def part_module(name: str) -> Any:
    """A part's module (None for a name not in PARTS)."""
    if name not in PARTS:
        return None
    return importlib.import_module(f"{__name__}.{name}")


def _error(status: int, message: str) -> tuple[int, dict]:
    return status, {"error": {"code": status, "message": message}}


class Views:
    """The `mikage/view/…` addresses of the page's server (see the package's text)."""

    def __init__(self, env: ViewEnv, now: Callable[[], int] = lambda: int(time.time() * 1000), parts: Optional[dict] = None):
        self.env, self.now = env, now
        #: The parts by name (PARTS' modules; tests give their own).
        self._parts = parts
        #: What the parts keep between requests (Ask.kept).
        self.kept: dict = {}

    def names(self) -> list[str]:
        return list(self._parts) if self._parts is not None else list(PARTS)

    def module(self, name: str) -> Any:
        if self._parts is not None:
            return self._parts.get(name)
        return part_module(name)

    def ask(self, query: Optional[dict] = None) -> Ask:
        return Ask(self.env, self.now(), query or {}, self.kept)

    def handle(self, method: str, path: str, query: dict, body: Any) -> tuple[int, Any]:
        """One request (`path` after `mikage/view`): (status, its JSON value or a Picture)."""
        if (method, path) == ("GET", "/state"):
            return 200, self.state(query)
        name, _, rest = path.lstrip("/").partition("/")
        module = self.module(name)
        work = getattr(module, "ROUTES", {}).get((method, "/" + rest)) if module is not None else None
        if work is None:
            return _error(404, "ない")
        why = self.env.ready()
        if why:
            return _error(400, why)
        ask = self.ask(query)
        if ask.cap is not None and not getattr(module, "CAPPED", False):
            return _error(400, NOT_CAPPED)
        try:
            return 200, work(ask, body)
        except ViewError as error:
            page_audit.refused("/mikage/view" + path, error)
            return _error(400, str(error))

    def state(self, query: Optional[dict] = None) -> dict[str, Any]:
        """What the page asks first: why nothing can be shown (''), and each part's {label, ok, why, …}."""
        why = self.env.ready() or ""
        parts: dict[str, Any] = {}
        for name in self.names():
            module = self.module(name)
            label = getattr(module, "LABEL", name)
            if why:
                parts[name] = {"label": label, "ok": False, "why": why}
                continue
            try:
                parts[name] = {"label": label, "ok": True, "why": "", **module.state(self.ask(query)), "capped": bool(getattr(module, "CAPPED", False))}
            except Exception as error:  # noqa: BLE001 (that part is not offered, why told)
                parts[name] = {"label": label, "ok": False, "why": str(error) or type(error).__name__}
        return {"problem": why, "parts": parts}


__all__ = ["Ask", "PARTS", "Picture", "ViewEnv", "ViewError", "Views", "part_module"]
