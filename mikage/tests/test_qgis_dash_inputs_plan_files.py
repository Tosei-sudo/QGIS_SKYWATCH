"""
ダッシュボードの入力部品「撮像計画ファイル出力」in QGIS (ui/dash_inputs_web.py, tsudo 2026-12-19): what it asks of
MIKAGE besides the book: 撮像計画's satellites, the dock's 出力先, the outages kept (plan_tools), the docks told after
a writing (REREAD) and 「フォルダを開く」 (COMMANDS).
"""
import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from mikage.core.dash_inputs.common import InputError  # noqa: E402
from mikage.ui.dash_inputs_web import COMMANDS, REREAD, DashInputsWeb  # noqa: E402


class Context:
    loading, config = False, None

    def __init__(self):
        self.outages: list = []

    def set_outages(self, outages) -> None:
        self.outages.append(list(outages))

    def read_outages(self, client, cancelled):
        return [], ""

    def satellite_names(self, client, cancelled):
        return None


class Satellites:
    def __init__(self, found=None, error=""):
        self.found, self.error = found or [], error

    def read(self, then, failed) -> None:
        if self.error:
            failed(self.error)
        else:
            then(self.found)


class PlanFiles:
    def __init__(self):
        self.told = 0

    def written_outside(self) -> None:
        self.told += 1


class Ports:
    def __init__(self, satellites=None, plan_files=None):
        self._satellites, self._plan_files = satellites, plan_files

    def satellites(self):
        return self._satellites

    def plan_files(self):
        return self._plan_files

    def requests(self):
        return None

    def observations(self):
        return None


def test_plan_tools_ask_mikage(monkeypatch):
    from mikage.qgis_io.prefs import requests as request_prefs

    monkeypatch.setattr(request_prefs, "request_export_folder", lambda: "C:/出力")
    context = Context()
    web = DashInputsWeb(None, context, Ports(Satellites(["OPT-1", "SAR-1"])), lambda _f: True)
    try:
        tools = web.plan_tools(None)
        assert tools.satellites() == ["OPT-1", "SAR-1"]
        assert tools.folder() == "C:/出力"
        assert tools.outages == context.read_outages and tools.names == context.satellite_names
        assert tools.follow(None) is None  # 地域の形に合わせる: no named areas configured
        tools.outages_read(["障害"])
        assert context.outages == [["障害"]]
    finally:
        web.close_down()


def test_satellites_not_read():
    web = DashInputsWeb(None, Context(), Ports(Satellites(error="401")), lambda _f: True)
    try:
        with pytest.raises(InputError, match="衛星カタログの取得に失敗: 401"):
            web.plan_tools(None).satellites()
        assert DashInputsWeb(None, Context(), Ports(), lambda _f: True).plan_tools(None).satellites() == []
    finally:
        web.close_down()


def test_written_then_open_folder(monkeypatch):
    from mikage.qgis_io import file_manager

    shown: list = []
    monkeypatch.setattr(file_manager, "show_folder", lambda path: shown.append(path) or True)
    port = PlanFiles()
    web = DashInputsWeb(None, Context(), Ports(plan_files=port), lambda _f: True)
    try:
        web.changed("plan_files", ["R-1", "R-2"])
        assert port.told == 1
        assert web.command("open_folder", {"path": "C:/出力/SYS-A"}) == {"message": "フォルダを表示"}
        assert shown == ["C:/出力/SYS-A"]
        with pytest.raises(InputError, match="フォルダの表示に失敗"):
            web.command("open_folder", {"path": ""})
        assert "plan_files" in REREAD and "open_folder" in COMMANDS
    finally:
        web.close_down()
