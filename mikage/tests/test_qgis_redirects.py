"""
A sign-in on a redirected request (qgis_io/network.py, 2026-12-17): an `iwa`
portal's token and an authentication configuration go on to the same origin
and to the hosts they are meant for, never to another host a server sends the
request on to (Qt repeats a request's headers on the redirected one); the
redirect itself is still followed, as a request of its own.
"""
import http.server
import json
import threading

import pytest

qgis_core = pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsApplication, QgsAuthMethodConfig, QgsSettings  # noqa: E402
from qgis.PyQt.QtCore import QObject, pyqtSignal  # noqa: E402

from mikage.core import sign_in, windows_auth  # noqa: E402
from mikage.core.config import parse_config  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.qgis_io import network, settings, sign_in_io  # noqa: E402
from mikage.qgis_io.network import qgis_transport  # noqa: E402
from mikage.qgis_io.tasks import run_task  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402

LAYER = {"objectIdField": "OBJECTID", "fields": [{"name": "OBJECTID", "type": "esriFieldTypeOID"}]}


class Handler(http.server.BaseHTTPRequestHandler):
    """`/moved/<status>/<host>/<rest>` sends the request on to `http://<host>:<port>/<rest>`; the rest answer a layer."""
    seen: list = []

    def _answer(self):
        size = int(self.headers.get("content-length", 0) or 0)
        body = self.rfile.read(size).decode()
        Handler.seen.append((self.command, self.headers.get("Host", "").split(":")[0], self.path, self.headers.get("X-Esri-Authorization"),
                             self.headers.get("Referer"), self.headers.get("X-Api-Key"), body))
        if self.path.startswith("/moved/"):
            _empty, _moved, status, host, rest = self.path.split("/", 4)
            self.send_response(int(status))
            self.send_header("Location", f"http://{host}:{self.server.server_address[1]}/{rest}")
            self.send_header("content-length", "0")
            self.end_headers()
            return
        answer = json.dumps(LAYER).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    do_GET = do_POST = _answer

    def log_message(self, *args):
        pass


@pytest.fixture()
def port():
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    Handler.seen = []
    yield httpd.server_address[1]
    httpd.shutdown()


@pytest.fixture(autouse=True)
def clean():
    manager = QgsApplication.authManager()
    if not manager.masterPasswordIsSet():
        manager.setMasterPassword("test", True)
    QgsSettings().remove("mikage")
    yield
    QgsSettings().remove("mikage")
    sign_in.set_rules([])
    sign_in.set_tokens(None)
    sign_in.set_authcfgs({})


class Context(QObject):
    configChanged = pyqtSignal()

    def __init__(self, value):
        super().__init__()
        self.config, self.problems = parse_config(value)


def _windows(url, form=None, body=None, content_type=None, timeout=None, ssl_context=None):
    if url.endswith("/generateToken"):
        return json.dumps({"token": "T1", "expires": 4_102_444_800_000}).encode()
    return json.dumps({"username": "tsudo@CORP", "fullName": "須藤"}).encode()


def _in_task(work):
    out = {}
    run_task("test", lambda task: work(), done=lambda r: out.setdefault("ok", r), failed=lambda m: out.setdefault("error", m))
    assert wait_for(lambda: out)
    return out


@pytest.fixture()
def iwa(port, monkeypatch):
    """`signIn`: an iwa portal at 127.0.0.1 (its domain); `localhost` is another host, as another company's server."""
    monkeypatch.setattr(windows_auth, "available", lambda: True)
    monkeypatch.setattr(windows_auth, "ask", _windows)
    context = Context({"signIn": [{"method": "iwa", "portal": f"http://127.0.0.1:{port}/portal"}]})
    keeper = sign_in_io.SignInKeeper(context)
    context.configChanged.emit()
    assert wait_for(lambda: "サインイン中" in "".join(keeper.lines()))
    yield EsriClient(qgis_transport(settings.auth_for), renew=sign_in.renew_for)
    keeper.close()


def test_a_portal_token_does_not_follow_a_redirect_to_another_host(port, iwa):
    referer = f"http://127.0.0.1:{port}"
    # (302: the browsers' GET; the answer still comes from where the server sent the request on to.)
    assert _in_task(lambda: iwa.ask(f"http://127.0.0.1:{port}/moved/302/localhost/elsewhere/FeatureServer/0")) == {"ok": LAYER}
    assert Handler.seen == [
        ("POST", "127.0.0.1", "/moved/302/localhost/elsewhere/FeatureServer/0", "Bearer T1", referer, None, "f=json"),
        ("GET", "localhost", "/elsewhere/FeatureServer/0", None, None, None, ""),
    ]
    # 307: the same request again, its form too, without the token.
    Handler.seen = []
    assert _in_task(lambda: iwa.ask(f"http://127.0.0.1:{port}/moved/307/localhost/elsewhere/FeatureServer/0")) == {"ok": LAYER}
    assert Handler.seen[1] == ("POST", "localhost", "/elsewhere/FeatureServer/0", None, None, None, "f=json")


def test_a_portal_token_follows_a_redirect_within_its_host(port, iwa):
    referer = f"http://127.0.0.1:{port}"
    assert _in_task(lambda: iwa.ask(f"http://127.0.0.1:{port}/moved/307/127.0.0.1/arcgis/rest/services/S/FeatureServer/0")) == {"ok": LAYER}
    assert Handler.seen[1] == ("POST", "127.0.0.1", "/arcgis/rest/services/S/FeatureServer/0", "Bearer T1", referer, None, "f=json")


def _api_key_config() -> str:
    config = QgsAuthMethodConfig()
    config.setName("test redirects")
    config.setMethod("APIHeader")
    config.setConfigMap({"X-Api-Key": "K1"})
    manager = QgsApplication.authManager()
    assert manager.storeAuthenticationConfig(config)[0]
    return config.id()


def test_an_authentication_configuration_stays_on_its_host(port):
    authcfg = _api_key_config()
    try:
        out = _in_task(lambda: network.get_bytes(f"http://127.0.0.1:{port}/moved/302/localhost/elsewhere", authcfg))
        assert out == {"ok": json.dumps(LAYER).encode()}
        assert [(s[1], s[5]) for s in Handler.seen] == [("127.0.0.1", "K1"), ("localhost", None)]
        # The same host (and origin): Qt's own redirect, the configuration with it.
        Handler.seen = []
        assert "ok" in _in_task(lambda: network.get_bytes(f"http://127.0.0.1:{port}/moved/302/127.0.0.1/there", authcfg))
        assert [(s[1], s[5]) for s in Handler.seen] == [("127.0.0.1", "K1"), ("127.0.0.1", "K1")]
    finally:
        QgsApplication.authManager().removeAuthenticationConfig(authcfg)


def test_a_portal_token_follows_a_redirect_to_another_host_of_its_domains_and_not_without_end(port, monkeypatch):
    monkeypatch.setattr(windows_auth, "available", lambda: True)
    monkeypatch.setattr(windows_auth, "ask", _windows)
    context = Context({"signIn": [{"method": "iwa", "portal": f"http://127.0.0.1:{port}/portal", "domains": ["localhost"]}]})
    keeper = sign_in_io.SignInKeeper(context)
    context.configChanged.emit()
    assert wait_for(lambda: "サインイン中" in "".join(keeper.lines()))
    client = EsriClient(qgis_transport(settings.auth_for), renew=sign_in.renew_for)
    try:
        # Another host, of the same entry: the token is meant for it too.
        assert _in_task(lambda: client.ask(f"http://127.0.0.1:{port}/moved/307/localhost/arcgis/FeatureServer/0")) == {"ok": LAYER}
        assert [(s[1], s[3]) for s in Handler.seen] == [("127.0.0.1", "Bearer T1"), ("localhost", "Bearer T1")]
        # 127.0.0.1 → localhost → 127.0.0.1 → …: given up after MAX_REDIRECTS (each is a request of its own here).
        Handler.seen = []
        loop = "/".join(["moved/307/localhost/moved/307/127.0.0.1"] * 6)
        out = _in_task(lambda: client.ask(f"http://127.0.0.1:{port}/{loop}/FeatureServer/0"))
        assert "error" in out and "E104" in out["error"]
        assert len(Handler.seen) == network.MAX_REDIRECTS + 1
    finally:
        keeper.close()
