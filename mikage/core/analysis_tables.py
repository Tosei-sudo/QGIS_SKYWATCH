"""
The settings file's `analysisTables` (2026-12-19, tsudo 「ダッシュボードから、
データベースViewも参照したい」): tables 統合データ分析 (the browser tool,
Tosei-sudo/mikage-analysis) reads besides MIKAGE's own, such as the Oracle
views of tools/arcgis/dashboard_views_oracle.sql published as a query-only
service (MIKAGE_DASHBOARD). Read only, like every table of the tool.

An entry is a service's URL (`…/FeatureServer` or `…/MapServer`: every layer
and table in it, the tool asks the service which) or a layer's
(`…/FeatureServer/3`: that one), or `{url, name, label, where}` (`name`, the
SQL name, for a layer's URL only; without it the layer's name in the service,
its owner `MIKAGE.` left out). MIKAGE itself does not read them: its server
(core/analysis_server.py) lets the page read a service's information and its
layers' information and query, and nothing else of them.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional

from .setting import setting

#: A feature or map service (every layer and table in it).
SERVICE_URL = re.compile(r"^https?://[^\s?#]+/(?:FeatureServer|MapServer)$", re.IGNORECASE)
#: A layer or table of one.
LAYER_URL = re.compile(r"^https?://[^\s?#]+/(?:FeatureServer|MapServer)/\d+$", re.IGNORECASE)
#: An SQL name as the tool takes it (letters, digits, _; not starting with a digit).
_NAME = re.compile(r"^[^\W\d][\w]*$")


@dataclass(frozen=True)
class AnalysisTable:
    #: The service's or the layer's URL (without its query and trailing slashes).
    url: str
    #: A service's URL (every layer and table in it).
    service: bool
    #: The SQL name (a layer's URL only; "" the layer's name).
    name: str = ""
    label: str = ""
    where: str = ""


def clean_url(url: str) -> str:
    return re.split(r"[?#]", url.strip(), maxsplit=1)[0].rstrip("/")


def analysis_table_of(value: Any, problems: list[str], at: str) -> Optional[AnalysisTable]:
    """One entry (None, and why, when it cannot be read)."""
    raw = value if isinstance(value, str) else value.get("url") if isinstance(value, dict) else None
    if not isinstance(raw, str):
        problems.append(f'{at} は URL か {{ "url", "name", "label", "where" }} で指定')
        return None
    url = clean_url(raw)
    service = bool(SERVICE_URL.match(url))
    if not service and not LAYER_URL.match(url):
        problems.append(f"{at} は …/FeatureServer（サービス内のすべて）か …/FeatureServer/3（そのレイヤーのみ）の URL で指定")
        return None
    o = value if isinstance(value, dict) else {}
    name = o.get("name").strip() if isinstance(o.get("name"), str) else ""
    if name and service:
        problems.append(f"{at}.name はレイヤーの URL のときのみ指定可能（サービス内の表はレイヤーの名前）")
        name = ""
    elif name and not _NAME.match(name):
        problems.append(f"{at}.name「{name}」は文字・数字・_ のみで、先頭は数字以外")
    label = o.get("label").strip() if isinstance(o.get("label"), str) else ""
    where = o.get("where").strip() if isinstance(o.get("where"), str) else ""
    return AnalysisTable(url, service, name, label, where)


def analysis_tables_of(value: Any, problems: list[str]) -> list[AnalysisTable]:
    """`analysisTables`: a list (or one entry), each read on its own."""
    if isinstance(value, (str, dict)):
        one = analysis_table_of(value, problems, "analysisTables")
        return [one] if one else []
    if not isinstance(value, list):
        problems.append("analysisTables は配列（サービスかレイヤーの URL）で指定")
        return []
    out = [analysis_table_of(v, problems, f"analysisTables[{i}]") for i, v in enumerate(value)]
    return [x for x in out if x is not None]


class AnalysisTableKeys:
    #: `analysisTables`: tables 統合データ分析 reads besides MIKAGE's (database views' services, core/analysis_tables.py).
    analysis_tables: list[AnalysisTable] = setting("analysisTables", analysis_tables_of, make=list)


def services_of(config: Any) -> set[str]:
    """The services of a settings file's value's `analysisTables` (lowercase): the page may read their information and their layers'."""
    if not isinstance(config, dict) or "analysisTables" not in config:
        return set()
    return {t.url.lower() for t in analysis_tables_of(config["analysisTables"], []) if t.service}
