"""
チケット管理 from QGIS (tsudo 2026-12-27): the page's tab written through ui/dash_inputs_web's env, a ticket's files sent and
read with MIKAGE's own network (qgis_io/row_files.py) against the Esri stand-in.
"""
import base64
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from mikage.core.analysis_server import _ask_directly  # noqa: E402
from mikage.core.config import load_jsonc  # noqa: E402
from mikage.core.dash_inputs import Inputs  # noqa: E402
from mikage.core.dash_inputs.plain import PlainInputEnv  # noqa: E402
from mikage.core.esri import EsriError  # noqa: E402
from mikage.core.training import sample  # noqa: E402
from mikage.core.training import server as mock_esri  # noqa: E402
from mikage.qgis_io.row_files import RowFiles  # noqa: E402
from mikage.ui.dash_inputs_web import DashInputsWeb  # noqa: E402


@pytest.fixture
def config(tmp_path, monkeypatch):
    monkeypatch.setenv("USERNAME", "tester")
    store = mock_esri.Store(str(tmp_path / "mock.sqlite"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), mock_esri.make_handler(mock_esri.Service(store, log=lambda *_: None), str(tmp_path), quiet=True))
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    mock_esri.load_services(store, sample.services(str(tmp_path), base))
    path = str(tmp_path / "config.mock.jsonc")
    sample.write_config(path, base, str(tmp_path))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    with open(path, encoding="utf-8") as f:
        yield load_jsonc(f.read())
    httpd.shutdown()
    httpd.server_close()


def off_main(work):
    """`work` on a thread, as the page's server asks (MIKAGE's network refuses the main one)."""
    with ThreadPoolExecutor(1) as pool:
        future = pool.submit(work)
        while not future.done():
            APP.processEvents()
            time.sleep(0.005)
        return future.result()


def test_a_file_goes_and_comes_through_qgis_network(config):
    assert isinstance(DashInputsWeb.files_of_rows(None), RowFiles)
    inputs = Inputs(PlainInputEnv(lambda: {"config": config}, _ask_directly, row_files=RowFiles()))
    status, made = inputs.handle("POST", "/tickets/save", {}, {"project": "TP-FEEDBACK", "set": {"title": "画面が乱れる"}})
    assert status == 200
    data = bytes(range(256)) * 100
    status, answer = off_main(lambda: inputs.handle("POST", "/tickets/attach", {}, {
        "ticket": made["ticket"]["id"], "name": "画面 1.png", "data": base64.b64encode(data).decode()}))
    assert status == 200 and answer["file"]["name"] == "画面 1.png" and answer["file"]["size"] == len(data)
    status, got = off_main(lambda: inputs.handle("GET", "/tickets/file", {"ticket": [made["ticket"]["no"]], "id": [str(answer["file"]["id"])]}, None))
    assert status == 200 and base64.b64decode(got["data"]) == data
    with pytest.raises(EsriError):
        off_main(lambda: RowFiles().post(config["tickets"]["url"] + "/999999/addAttachment", "a.txt", b"x"))
