"""The imaging requests' keys of the settings file (core/setting.py)."""
from __future__ import annotations

from typing import Any

from ..setting import setting
from .store import RequestStoreConfig, request_store_of
from .systems import ExportSystem, export_systems_of


class RequestKeys:
    #: The imaging request ledgers (撮像依頼) and their history tables.
    request_stores: list[RequestStoreConfig] = setting("requestStores", request_store_of, make=list, listed=True)
    #: The satellite systems the day's requests are written for (in the order they are tried).
    request_exports: list[ExportSystem] = setting("requestExports", export_systems_of, make=list)


def kind_problems(config: Any) -> list[str]:
    """The kinds (`requestExports[].kind`) that are none of `satelliteKinds`."""
    names = {n.casefold() for n in config.satellite_kinds.names}
    out = []
    for i, s in enumerate(config.request_exports):
        unknown = [k for k in s.kinds if k.casefold() not in names]
        if unknown:
            out.append(f"requestExports[{i}] の kind「{'・'.join(unknown)}」は satelliteKinds にない種別")
    return out
