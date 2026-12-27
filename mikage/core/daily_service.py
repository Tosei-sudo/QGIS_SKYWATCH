"""
設定ファイルの `dailyService` (日次の計算の Web ツール; tsudo 2026-12-20): the web tool 「日次の計算」
(core/request/day_tool.py, published as docs/arcgis-setup.md says) that 撮像計画ファイル出力 computes
on, and the page may call. Its URL (…/GPServer or …/GPServer/DailyPlan), or {"url", "use",
"timeoutSeconds"}: `use` "server" (computed on the tool) or "local" (this PC, as without).
Here (not in core/request) as the settings file reads it (core/config.py; the calls: request/day_remote.py).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional

from .setting import setting

#: The web tool's task (MikageDaily.pyt).
TASK = "DailyPlan"
#: How long a run may take on the server (s), by default and at most.
TIMEOUT_S, MOST_TIMEOUT_S = 180, 1800
USES = ("server", "local")


@dataclass(frozen=True)
class DailyService:
    """`dailyService`: the web tool 「日次の計算」, whether the part uses it, how long a run may take."""
    url: str
    use: str = "server"
    timeout: int = TIMEOUT_S

    @property
    def on(self) -> bool:
        return self.use == "server"

    @property
    def service_url(self) -> str:
        return re.sub(r"/GPServer/[^/]+$", "/GPServer", self.url.rstrip("/"), flags=re.IGNORECASE)

    @property
    def task_url(self) -> str:
        return f"{self.service_url}/{TASK}"

    def covers(self, url: str) -> bool:
        """Whether `url` is the service's or one of its pages (uploads, the task, its jobs)."""
        low, base = url.split("?", 1)[0].rstrip("/").lower(), self.service_url.lower()
        return low == base or low.startswith(base + "/")

    def as_json(self) -> dict:
        return {"service": self.service_url, "task": self.task_url, "use": self.use, "timeoutSeconds": self.timeout}


def daily_service_of(value: Any, problems: list) -> Optional[DailyService]:
    """`dailyService`: a URL, or {"url", "use", "timeoutSeconds"}."""
    entry = {"url": value} if isinstance(value, str) else value
    if not isinstance(entry, dict) or not isinstance(entry.get("url"), str):
        problems.append("dailyService は Web ツール「日次の計算」の URL（…/GPServer）か { \"url\", \"use\", \"timeoutSeconds\" } で指定")
        return None
    url = entry["url"].strip().rstrip("/")
    if not re.match(r"^https?://[^/]+/.*/GPServer(/[^/]+)?$", url, re.IGNORECASE):
        problems.append("dailyService の url は Web ツールの …/GPServer（または …/GPServer/DailyPlan）")
        return None
    use = entry.get("use", "server")
    if use not in USES:
        problems.append("dailyService の use は \"server\"（Web ツールで計算）か \"local\"（この PC で計算）。この PC で計算")
        use = "local"
    timeout = entry.get("timeoutSeconds", TIMEOUT_S)
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 10 <= timeout <= MOST_TIMEOUT_S:
        problems.append(f"dailyService の timeoutSeconds は 10〜{MOST_TIMEOUT_S} の整数（1 回の計算を待つ秒数）")
        timeout = TIMEOUT_S
    return DailyService(url, use, timeout)


class DailyServiceKeys:
    #: `dailyService`: the web tool 「日次の計算」 撮像計画ファイル出力 computes on (core/daily_service.py, its calls core/request/day_remote.py); None: this PC only.
    daily_service: Optional[DailyService] = setting("dailyService", daily_service_of)


__all__ = ["DailyService", "MOST_TIMEOUT_S", "TASK", "TIMEOUT_S", "USES", "daily_service_of"]
