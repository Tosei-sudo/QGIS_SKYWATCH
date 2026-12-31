"""
The files attached to a row of an ArcGIS layer (チケット管理's 添付, core/tickets Files) with MIKAGE's sign-in: sent as
multipart, read as they are. In a task or a thread of the page's server, never on QGIS's main thread.
"""
from __future__ import annotations

import json

from ..core.esri import EsriError
from . import settings
from .network import get_bytes, post_file


class RowFiles:
    def post(self, url: str, name: str, data: bytes) -> dict:
        """`<layer>/<objectid>/addAttachment`'s answer."""
        answer = post_file(url, {"f": "json"}, "attachment", name, data, settings.auth_for(url))
        try:
            value = json.loads(answer.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError):
            raise EsriError("添付の送信に対する応答が読み込み不可") from None
        if isinstance(value, dict) and isinstance(value.get("error"), dict):
            error = value["error"]
            said = " ".join(str(x) for x in (error.get("code"), error.get("message"), *(error.get("details") or [])) if x)
            raise EsriError(f"添付をサーバーが拒否: {said}")
        return value if isinstance(value, dict) else {}

    def get(self, url: str) -> bytes:
        return get_bytes(url, settings.auth_for(url))


__all__ = ["RowFiles"]
