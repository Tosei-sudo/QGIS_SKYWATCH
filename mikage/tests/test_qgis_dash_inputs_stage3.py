"""
ダッシュボードの入力の 3 段目 in QGIS (ui/dash_inputs_web.py, tsudo 2026-12-19): what the parts ask of
MIKAGE besides its book (COMMANDS, REREAD): the clipboard (通報), the outages kept by MIKAGE
(衛星の障害情報), 撮像依頼's dock read again (撮像依頼（簡易）) and 通報済み shown on the observation dock.
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.PyQt.QtWidgets import QApplication  # noqa: E402

from mikage.core.plan.outages import Outage  # noqa: E402
from mikage.ui.dash_inputs_web import COMMANDS, REREAD, DashInputsWeb  # noqa: E402
from mikage.ui.obs_dock.outside import OutsidePart  # noqa: E402


class Context:
    loading, config = False, None

    def __init__(self):
        self.outages: list = []

    def set_outages(self, outages) -> None:
        self.outages.append(list(outages))


class Store:
    label, url = "撮像依頼", "https://example.test/Requests/FeatureServer/0"


class RequestDock:
    store, loaded = Store(), True

    def __init__(self):
        self.reloads = 0

    def reload(self) -> None:
        self.reloads += 1


class Ports:
    def __init__(self, requests=None):
        self._requests = requests

    def requests(self):
        return self._requests

    def observations(self):
        return None


def test_what_the_parts_ask_of_qgis():
    context = Context()
    dock = RequestDock()
    web = DashInputsWeb(None, context, Ports(dock), lambda _f: True)
    try:
        assert web.command("copy", {"text": "通報の本文"}) == {"message": "クリップボードへコピー"}
        assert QApplication.clipboard().text() == "通報の本文"
        o = Outage(id="OUT-1", satellite="SAR-Y1", start=0.0)
        web.command("outages", {"outages": [o]})
        assert context.outages == [[o]]
        # 撮像依頼's dock reads its ledger again; not read yet: left to its first reading.
        web.changed("request", ["R-1"])
        assert dock.reloads == 1
        dock.loaded = False
        web.changed("request", ["R-2"])
        assert dock.reloads == 1
        assert {"alert", "request"} <= set(REREAD) and {"copy", "mail", "outages"} <= set(COMMANDS)
    finally:
        web.close_down()


def test_reported_records_shown_on_the_dock():
    marked: list = []

    class Dock:
        mark_reported = staticmethod(lambda ids: marked.append(set(ids)))

    OutsidePart.written_outside(Dock(), "alert", ["a", "b", ""])
    assert marked == [{"a", "b"}]
