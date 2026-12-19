"""手元用ダッシュボードの入力部品「衛星の障害情報」 (core/dash_inputs/outage.py): the form's values, the list, 登録・復旧・削除."""
from __future__ import annotations

from dataclasses import replace

import pytest

from mikage.core.dash_inputs import outage as part
from mikage.core.esri import EsriClient
from mikage.core.plan.outages import load_outages
from mikage.tests.fake_esri import FakeEsri, FakeLayer
from mikage.tests.test_request_pick import BASE
from mikage.tests.test_satellite_outages import TYPES, URL
from mikage.core.config import parse_config
from mikage.core.dash_inputs.common import InputError
from mikage.tests.fake_input_env import FakeInputEnv

T = 1_795_000_020_000.0  # 2026-11-18 (a whole minute)
H = 3_600_000


SATS = [replace(BASE, name="ICEYE-X27", id="X27", series="ICEYE", sensor="SAR", mode="スポット"),
        replace(BASE, name="ICEYE-X27", id="X27", series="ICEYE", sensor="SAR", mode="ストリップ"),
        replace(BASE, name="WV-3", id="WV3", series="WorldView")]


@pytest.fixture(autouse=True)
def known_satellites(monkeypatch):
    """撮像計画's satellites (read from the satellite catalog in MIKAGE)."""
    monkeypatch.setattr(part, "satellites", lambda _ask: SATS)


class Setup:
    """The outage table on the Esri stand-in, and MIKAGE without QGIS."""

    def __init__(self, roles=("撮像計画",), systems=False):
        self.fake = FakeEsri()
        types = dict(TYPES, **({"SYSTEM_NAME": "esriFieldTypeString"} if systems else {}))
        self.layer = self.fake.add_layer(URL, FakeLayer(types, "esriGeometryNull"))
        config, problems = parse_config({"satelliteOutages": URL, "requestExports": [
            {"system": "SYS-A", "columns": [{"key": "ID", "source": "id"}]}] if systems else []})
        assert problems == []
        features = {part.SEE} | ({part.EDIT} if "撮像計画" in roles else set())
        self.env = FakeInputEnv(config, EsriClient(self.fake), features=features)

    def ask(self, at=T):
        return self.env.ask(at)


def test_the_form_values():
    o = part.outage_of({"satellite": " ICEYE-X27 ", "sensor": "SAR", "start": T + 59_999, "expected": T + 2 * H, "stop": True,
                        "closed": ["noAscRight", "noDescLeft", "x"], "maxOffNadir": "20", "maxPerDay": 2, "noNight": True,
                        "ordersPerDay": 5, "other": "画質", "reason": "姿勢制御"}, now=T)
    assert o.id.startswith("OUT-") and o.satellite == "ICEYE-X27" and o.start == T and o.stop and o.no_night
    assert o.closed == frozenset({(True, "right"), (False, "left")}) and o.max_off_nadir == 20.0 and o.max_per_day == 2
    # A satellite's outage has no system limits; a system's names no satellite.
    assert o.orders_per_day is None
    s = part.outage_of({"forSystem": True, "system": "SYS-A", "satellite": "WV-3", "start": T, "ordersPerDay": "3"})
    assert (s.system, s.satellite, s.orders_per_day, s.for_system) == ("SYS-A", "", 3, True)
    v = part.value_of(o, T + H)
    assert v["closed"] == ["noAscRight", "noDescLeft"] and v["status"] == "発生中" and "撮像停止" in v["impacts"]
    assert part.outage_of(v, o) == o
    for bad, why in (({"satellite": "", "start": T}, "衛星かシステム"), ({"satellite": "A"}, "発生日時を入力"),
                     ({"satellite": "A", "start": "x"}, "日時でない"), ({"satellite": "A", "start": T, "expected": T - H}, "復旧見込み"),
                     ({"satellite": "A", "start": T, "maxPerDay": 1.5}, "整数"), ({"satellite": "A", "start": T, "maxOffNadir": -1}, "0 以上")):
        with pytest.raises(part.OutageInputError, match=why):
            part.outage_of(bad)


def test_choices_of_satellites():
    choices = part.choices_of(SATS)
    assert choices == {"ICEYE-X27": {"SAR": ["スポット", "ストリップ"]}, "WV-3": {"": []}, "ICEYE": {}, "WorldView": {}}


def test_state_list_save_recover_delete():
    setup = Setup()
    ask, env = setup.ask(), setup.env
    first = part.state(ask)
    assert first["canSave"] and first["outages"] == [] and first["systems"] == []
    assert first["directions"][0] == ["noAscRight", "昇交・右"]
    saved = part.ROUTES[("POST", "/save")](ask, {"outage": {"satellite": "ICEYE-X27", "start": T - H, "reason": "電力", "stop": True}})
    assert saved["said"] == "「ICEYE-X27」の障害を登録" and saved["wrote"] == [URL] and len(setup.layer.rows) == 1
    assert env.outages and env.outages[-1][0].reason == "電力"
    oid = saved["outage"]["id"]
    # Changed: the same row.
    again = part.ROUTES[("POST", "/save")](ask, {"outage": {**saved["outage"], "reason": "電力系の不具合"}})
    assert again["said"].endswith("を更新") and len(setup.layer.rows) == 1
    # Recovered now: left out of the list unless asked.
    done = part.ROUTES[("POST", "/recover")](ask, {"ids": [oid]})
    assert done["said"] == "1 件を復旧に"
    assert part.ROUTES[("POST", "/list")](ask, {})["outages"] == []
    listed = part.ROUTES[("POST", "/list")](ask, {"recovered": True})["outages"]
    assert listed[0]["status"] == "復旧済み" and listed[0]["recovered"] == T
    with pytest.raises(part.OutageInputError, match="復旧にできる障害なし"):
        part.ROUTES[("POST", "/recover")](ask, {"ids": [oid]})
    gone = part.ROUTES[("POST", "/delete")](ask, {"ids": [oid]})
    assert gone["said"] == "1 件を削除" and setup.layer.rows == [] and load_outages(ask.client(), ask.config().satellite_outages) == []
    assert env.outages[-1] == []
    with pytest.raises(part.OutageInputError, match="見つからない"):
        part.ROUTES[("POST", "/delete")](ask, {"ids": [oid]})


def test_who_may_and_systems():
    ask = Setup(roles=()).ask()
    assert part.state(ask)["canSave"] is False
    with pytest.raises(InputError, match="障害の登録・復旧・削除は担当「撮像計画の担当」"):
        part.ROUTES[("POST", "/save")](ask, {"outage": {"satellite": "A", "start": T}})
    assert part.state(Setup(systems=True).ask())["systems"] == ["SYS-A"]
    none = Setup()
    none.env._config = replace(none.env.config(), satellite_outages=None)
    with pytest.raises(InputError, match="satelliteOutages"):
        part.state(none.ask())
