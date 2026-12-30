"""
「知らせを止める」 of 「稼働状況」 (ログ分析 of 統合データ分析, tsudo 2026-12-30; core/uptime/board.py): the only thing the page writes
there, a file of the shared folder the watching PC keeps its results in. For 開発者グループ (roles.DEVELOPERS_ONLY "logs.read").
"""
from __future__ import annotations

from typing import Any

from ..uptime.api import BoardError, board, mute, unmute
from .common import Ask, InputError, field_of, text, typed

LABEL = "稼働状況"


def _settings(ask: Ask) -> Any:
    ask.need("logs.read", "知らせの停止")
    settings = ask.config().uptime
    if settings is None:
        raise InputError("設定ファイルに稼働の確認の設定なし（uptime）")
    return settings


def _mute(ask: Ask, body: Any) -> dict[str, Any]:
    """{for: 1h・4h・today, title?: what is worked on}: what is shown after it, as `mikage/view/logs/uptime`."""
    settings = _settings(ask)
    try:
        mute(settings, ask.user(), text(field_of(body, "for"), 10), typed(field_of(body, "title"), "作業の内容", 60), ask.now)
        return board(settings, ask.now)
    except BoardError as error:
        raise InputError(str(error)) from None


def _unmute(ask: Ask, body: Any) -> dict[str, Any]:
    settings = _settings(ask)
    try:
        unmute(settings, ask.now)
        return board(settings, ask.now)
    except BoardError as error:
        raise InputError(str(error)) from None


ROUTES = {
    ("POST", "/mute"): _mute,
    ("POST", "/unmute"): _unmute,
}

__all__ = ["LABEL", "ROUTES"]
