"""
ダッシュボードの入力の部品 (tsudo, 2026-12-19: 「手元で開いてデータ分析の補助や
作業の補助」をするダッシュボードに「インプットコンテンツも欲しい」「汎用
コンテンツはなかなか難しい気がするから、多様な専用編集コンポーネント」;
設計方針案に「とりあえずこの１２個を」): MIKAGE's 入力の窓口 for the dashboards
of the 統合データ分析 page (Tosei-sudo/mikage-analysis), through the page's server
(core/analysis_server.py, `/<token>/mikage/input/<part>/…`).

* The page never writes to ArcGIS itself (its read-only test): a part says
  what to change and MIKAGE writes it with the same functions as its own
  windows (their checks, editTracking, the audit log, the slow server's
  sending behind), as the person using MIKAGE on this PC; the roles (担当)
  allow the same as in QGIS. Only a page opened from MIKAGE reaches it; the
  page's scripts and 言葉で作る cannot write.
* What a part writes on is chosen in the dashboard's other panels (an image
  id, a review, …): the page sends ids and values, MIKAGE reads the rest
  again. After a write MIKAGE says the layers written (`wrote`: their URLs;
  the page reads the panels on them again) and QGIS's docks showing them
  read again (InputEnv.changed).

A part is a module of this package (its name the address's `<part>`, listed
in PARTS): `LABEL` (the page's name of it), `state(ask)` → {ok, why, …}
(whether it can be used now, and what its form needs to know first), and
`ROUTES` {(method, "/path"): fn(ask, body) → JSON value}. A route raises
InputError for what the person can put right (said on the page, 400).

A dashboard with a 表示の上限 (機密区分: core/classification.Cap) says it with
every request (`?cap=…`). A part whose answers leave out what is over it, one
item at a time (Ask.shows, Ask.shows_image, image_of), says so with
`CAPPED = True`; the others are refused under one (what they put together
cannot be told apart, or would be wrong with items missing: a 引き継ぎメモ, a
day's plan written to files). The page hides those, and any part reading a
table that is over it as a whole.

The parts (段 1, this package; 段 2・3 add theirs): 画像の評価 (review.py),
判読済み・分担 (work.py), 観測記録の確認 (check.py), 引き継ぎメモ (handover.py).
Added later, one at a time as tsudo thinks of them: 撮像依頼の有効・無効
(request_board.py, a まとめ役's drag board), 撮像依頼の詳細 (request_detail.py), 共有の関心地域
(org_areas.py: the organisation's areas drawn on the page's map and looked over), 撮像計画ファイル出力
(plan_files.py: the day's candidates taken, held back and put in order by dragging, and the files written),
年間撮像上限 (quota.py: the teams' shares of the yearly quotas, moved by dragging) and 観測記録の作成 (obs_new.py: new records on
the image shown by 「画像を見る」, the things of the images before and after, 「点検して完了」).
"""
from __future__ import annotations

import importlib
import threading
import time
from typing import Any, Callable, Optional

from .. import page_audit
from .common import NOT_CAPPED, Ask, InputEnv, InputError, save_key

#: The parts, by the name of their module (and address): one line each, under their 段
#: (the page lists them in its own order: mikage-analysis src/dash/inputs.ts INPUT_PARTS).
PARTS = (
    # 段 1
    "review",
    "work",
    "check",
    "handover",

    # 段 2
    "reference",
    "events",
    "approval",
    "interests",

    # 段 3
    "obs_edit",
    "alert",
    "request",
    "outage",

    # 追加の部品（思いついたもの）
    "request_board",
    "request_detail",
    "org_areas",
    "plan_files",
    "quota",
    "obs_new",
)
#: Addresses of a tab of its own rather than a dashboard's part (not in `state`): チケット管理's, ナレッジ's and データ管理's (tickets.py,
#: knowledge.py, data_manage.py; the page shows the tab when `mikage/config` says `tickets`・`knowledge`・`dataManage`), and
#: 「知らせを止める」 of ログ分析's 「稼働状況」 (uptime.py), and 「外形の入力」 (outline.py: the screen where records of one or two points
#: are measured one after another).
PAGES = ("tickets", "knowledge", "uptime", "data_manage", "outline")


def part_module(name: str) -> Any:
    """A part's or a tab's module (None for a name not in PARTS or PAGES)."""
    if name not in PARTS and name not in PAGES:
        return None
    return importlib.import_module(f"{__name__}.{name}")


def _error(status: int, message: str) -> tuple[int, dict]:
    return status, {"error": {"code": status, "message": message}}


class Inputs:
    """The `mikage/input/…` addresses of the page's server (see the package's text)."""

    def __init__(self, env: InputEnv, now: Callable[[], int] = lambda: int(time.time() * 1000)):
        self.env, self.now = env, now
        #: What the parts keep between requests (Ask.kept).
        self.kept: dict = {}
        self._lock = threading.Lock()

    def ask(self, query: Optional[dict] = None) -> Ask:
        return Ask(self.env, self.now(), query or {}, self.kept)

    def handle(self, method: str, path: str, query: dict, body: Any) -> tuple[int, Any]:
        """One request (`path` after `mikage/input`): (status, its JSON value)."""
        if (method, path) == ("GET", "/state"):
            return 200, self.state(query)
        name, _, rest = path.lstrip("/").partition("/")
        module = part_module(name)
        work = getattr(module, "ROUTES", {}).get((method, "/" + rest)) if module is not None else None
        if work is None:
            return _error(404, "ない")
        why = self.env.ready()
        if why:
            return _error(400, why)
        ask = self.ask(query)
        if ask.cap is not None and not getattr(module, "CAPPED", False):
            return _error(400, NOT_CAPPED)
        if method == "POST":
            ask.save = save_key(path, query, body)
        try:
            value = work(ask, body)
            ask.went_through()
            return 200, value
        except InputError as error:
            page_audit.refused("/mikage/input" + path, error)
            return _error(400, str(error))

    def state(self, query: Optional[dict] = None) -> dict[str, Any]:
        """What the page asks first: why nothing can be written (''), who writes, and each part's {label, ok, why, …}."""
        why = self.env.ready() or ""
        parts: dict[str, Any] = {}
        for name in PARTS:
            module = part_module(name)
            label = getattr(module, "LABEL", name)
            if why:
                parts[name] = {"label": label, "ok": False, "why": why}
                continue
            try:
                parts[name] = {"label": label, "ok": True, "why": "", **module.state(self.ask(query)), "capped": bool(getattr(module, "CAPPED", False))}
            except Exception as error:  # noqa: BLE001 (that part is not offered, why told)
                parts[name] = {"label": label, "ok": False, "why": str(error) or type(error).__name__}
        user = ""
        if not why:
            try:
                user = self.env.user()
            except Exception:  # noqa: BLE001
                user = ""
        return {"problem": why, "user": user, "parts": parts}


__all__ = ["Ask", "InputEnv", "InputError", "Inputs", "PAGES", "PARTS", "part_module"]
