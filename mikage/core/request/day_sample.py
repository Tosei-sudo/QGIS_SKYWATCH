"""
日次の計算の材料の試し: the 練習モード's sample data (core/training: the mock server's services, asked
in this process, nothing listening) read as 「撮像計画ファイル出力」 reads a day. The web tool is run
once in ArcGIS Pro with it before it is shared (Pro shares only a tool that ran), and the tests
compare the calculation on it with MIKAGE's own (tests/test_day_material.py).
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any, Optional
from urllib.parse import urlsplit

#: The sample's address (never asked: the service answers in this process).
BASE = "https://mikage-sample.invalid"


@dataclass
class Sample:
    """The sample's settings (parsed and as JSON), a client of its services, the store and the day."""
    config: Any
    settings: dict
    client: Any
    service: Any


def service_transport(service: Any, base: str = BASE):
    """A transport (core/esri.Transport) answered by a mock service (core/training/server.Service) in this process."""
    from ..training.api import ServiceError

    def transport(url: str, form: dict) -> bytes:
        path = urlsplit(url).path
        try:
            value = service.answer(path, {k: str(v) for k, v in form.items()}, {})
        except ServiceError as error:
            value = {"error": {"code": error.code, "message": str(error), "details": error.details}}
        return json.dumps(value, ensure_ascii=False).encode("utf-8")

    return transport


def open_sample(folder: Optional[str] = None, now: Optional[int] = None) -> Sample:
    """The sample's services in `folder` (a new temporary one when None), their settings and a client."""
    from ..config import load_jsonc, parse_config
    from ..esri import EsriClient
    from ..training.api import Service, Store, load_services, sample

    folder = folder or tempfile.mkdtemp(prefix="mikage_daily_sample_")
    files = os.path.join(folder, "files")
    os.makedirs(files, exist_ok=True)
    store = Store(os.path.join(folder, "mock.sqlite"))
    if not store.layers:
        load_services(store, sample.services(files, BASE, with_features=True, now=now))
    service = Service(store, log=lambda *_a, **_k: None)
    settings = load_jsonc(sample.config_text(BASE, files))
    config, _problems = parse_config(settings)
    return Sample(config, settings, EsriClient(service_transport(service)), service)


@dataclass
class Inputs:
    """What 「計算」 takes besides the day (gather_day's arguments as MIKAGE gives them): of the sample's settings."""
    repo: Any
    systems: list
    sats: list
    read_outages: Any
    names: Any
    catalog: Any
    forecast: Any


def sample_inputs(s: Sample) -> Inputs:
    """The sample's store, systems, satellites (modes, other names), outages and catalog, read as MIKAGE reads them."""
    from ..plan.api import load_outages, load_satellite_names, load_satellites, load_sensor_modes, with_modes
    from .day_material import catalog_of
    from .repository import ScheduleRepository

    config = s.config
    store = config.request_stores[0]
    sats, _ = load_satellites(s.client, config.satellite_catalogs[0])
    modes, _ = load_sensor_modes(s.client, list(config.sensor_catalogs or []))
    sats = with_modes(sats, modes)
    names, _ = load_satellite_names(s.client, list(config.satellite_aliases or []))
    sats = [replace(x, aliases=tuple(sorted(names.expand(x.name, x.id)))) for x in sats] if names else sats
    source = config.satellite_outages

    def outages(client, cancelled):
        return (load_outages(client, source, None, cancelled), "") if source is not None else ([], "")

    return Inputs(ScheduleRepository(s.client, store, None), list(config.request_exports or []), sats, outages, names,
                  catalog_of(config, store), config.cloud_forecast)


def sample_read(day: Optional[date] = None, now: Optional[float] = None, folder: Optional[str] = None,
                fetch: Optional[Any] = None):
    """The sample's material of `day` (tomorrow, 日本時間): day_material.Read."""
    from .day_material import read_material
    from .model import jst_day

    now = float(now if now is not None else time.time() * 1000)
    s = open_sample(folder, int(now))
    x = sample_inputs(s)
    day = day or jst_day(now) + timedelta(days=1)
    return read_material(x.repo, x.systems, x.sats, day, now, settings=s.settings, forecast=x.forecast, fetch=fetch,
                         read_outages=x.read_outages, satellite_names=lambda client, cancelled: x.names, catalog=x.catalog,
                         made_by="サンプル")


__all__ = ["BASE", "Inputs", "Sample", "open_sample", "sample_inputs", "sample_read", "service_transport"]
