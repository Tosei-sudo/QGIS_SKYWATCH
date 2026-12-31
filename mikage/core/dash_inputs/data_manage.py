"""
データ管理's addresses (`mikage/input/data_manage/…`: docs/features/data-management.md 「窓口」), for 統合データ分析's tab 「データ管理」: each hands its
body or its query to core/data_manage's DataManageDesk. For the role 管理者 only (`data.manage`): the tab is not shown to others, and
nothing is answered to them here.
"""
from __future__ import annotations

from typing import Any, Callable

from ..data_manage.api import LABEL, CheckError, DataManageDesk
from ..data_manage.api import stop as stop_job
from ..esri import EsriError
from .common import Ask, InputError

FEATURE = "data.manage"


def _routed(name: str, body: bool) -> Callable[[Ask, Any], Any]:
    def route(ask: Ask, given: Any) -> Any:
        ask.need(FEATURE, LABEL)
        value = (given if isinstance(given, dict) else {}) if body else {k: v[0] if isinstance(v, (list, tuple)) and v else v for k, v in ask.query.items()}
        env = ask.env
        try:
            desk = DataManageDesk(ask.client(), ask.config(), ask.user(), ask.kept.setdefault("data_manage", {}), changed=lambda: env.changed("data_manage", []),
                                  name=lambda: next(iter(env.names()), ""))
            return getattr(desk, name)(value)
        except (CheckError, EsriError) as error:
            raise InputError(str(error)) from None

    return route


def stop(kept: dict) -> None:
    """The window closes: a merge being made stops at its next step."""
    stop_job(kept.get("data_manage") or {})


ROUTES = {
    **{("GET", f"/{n}"): _routed(n, False) for n in ("home", "individuals", "activities", "changes", "change", "progress", "check", "check_rows", "choices",
                                                "news", "news_count", "news_item", "conditions", "deleted")},
    # (POST though it writes nothing: what is chosen may be long.)
    **{("POST", f"/{n}"): _routed(n, True) for n in ("preview", "merge", "resume", "undo", "fix", "news_start", "news_keep", "news_back",
                                                "records", "relabel_preview", "relabel", "deleted_rows", "restore")},
    ("POST", "/check"): _routed("check_start", True),
}

__all__ = ["FEATURE", "LABEL", "ROUTES", "stop"]
