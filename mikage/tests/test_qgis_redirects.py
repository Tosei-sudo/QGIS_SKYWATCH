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

from mikage.core import server_clock, sign_in, windows_auth  # noqa: E402
from mikage.core.config import parse_config  # noqa: E402
from mikage.core.esri import EsriClient  # noqa: E402
from mikage.qgis_io import network, settings, sign_in_io  # noqa: E402
from mikage.qgis_io.network import qgis_transport  # noqa: E402
from mikage.qgis_io.tasks import run_task  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402

LAYER = {"objectIdField": "OBJECTID", "fields": [{"name": "OBJECTID", "type": "esriFieldTypeOID"}]}


class Handler(http.server.BaseHTTPRequestHandler):
    """
    `…/moved/<status>/<host>/<rest>` sends the request on to `http://<host>:<port>/<rest>`; the rest answer a layer.
    `heard`: each request's (host, path, Authorization, X-Api-Key, body).
    """
    seen: list = []
    heard: list = []

    def _answer(self):
        size = int(self.headers.get("content-length", 0) or 0)
        body = self.rfile.read(size).decode()
        host = self.headers.get("Host", "").split(":")[0]
        Handler.seen.append((self.command, host, self.path, self.headers.get("X-Esri-Authorization"),
                             self.headers.get("Referer"), self.headers.get("X-Api-Key"), body))
        Handler.heard.append((host, self.path, self.headers.get("Authorization"), self.headers.get("X-Api-Key"), body))
        if "/moved/" in self.path:
            _empty, _moved, status, host, rest = self.path[self.path.index("/moved/"):].split("/", 4)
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
    Handler.heard = []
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


# ---- #544: サーバー処理 (gp_io.http) and a model's download (ai_runtime.download) ----

@pytest.fixture()
def api_key(monkeypatch):
    """An authentication configuration (an API key header) chosen for 127.0.0.1's services."""
    authcfg = _api_key_config()
    monkeypatch.setattr(settings, "auth_for", lambda url: authcfg if "//127.0.0.1:" in url else None)
    yield authcfg
    QgsApplication.authManager().removeAuthenticationConfig(authcfg)


def test_a_processing_request_s_authentication_stays_on_its_host(port, api_key):
    from mikage.qgis_io import gp_io

    bearer = {"accept": "application/json", "authorization": "Bearer B1"}
    out = _in_task(lambda: gp_io.http("GET", f"http://127.0.0.1:{port}/moved/302/localhost/elsewhere", None, bearer))
    assert out["ok"][0] == 200 and json.loads(out["ok"][2]) == LAYER
    assert [h[:4] for h in Handler.heard] == [("127.0.0.1", "/moved/302/localhost/elsewhere", "Bearer B1", "K1"),
                                              ("localhost", "/elsewhere", None, None)]
    # 307: the same POST again, its form without the layer's token.
    Handler.heard = []
    form = {"content-type": "application/x-www-form-urlencoded", "authorization": "Bearer B1"}
    out = _in_task(lambda: gp_io.http("POST", f"http://127.0.0.1:{port}/moved/307/localhost/gp/execute", b"f=json&token=T1&a=%E8%88%B9", form))
    assert out["ok"][0] == 200
    assert Handler.heard[0][2:] == ("Bearer B1", "K1", "f=json&token=T1&a=%E8%88%B9")
    assert Handler.heard[1] == ("localhost", "/gp/execute", None, None, "f=json&a=%E8%88%B9")
    # The same host: Qt's own redirect, with all of it.
    Handler.heard = []
    out = _in_task(lambda: gp_io.http("GET", f"http://127.0.0.1:{port}/moved/302/127.0.0.1/there", None, bearer))
    assert out["ok"][0] == 200
    assert [h[2:4] for h in Handler.heard] == [("Bearer B1", "K1"), ("Bearer B1", "K1")]


def test_a_processing_request_is_not_redirected_without_end(port, api_key):
    from mikage.qgis_io import gp_io

    loop = "/".join(["moved/307/localhost/moved/307/127.0.0.1"] * 6)
    out = _in_task(lambda: gp_io.http("GET", f"http://127.0.0.1:{port}/{loop}/x", None, {}))
    assert "error" in out and "E104" in out["error"]
    assert len(Handler.heard) == network.MAX_REDIRECTS + 1


def test_a_model_s_download_takes_its_authentication_to_its_host_only(port, api_key, tmp_path):
    from mikage.qgis_io import ai_runtime

    target = str(tmp_path / "model.onnx")
    out = _in_task(lambda: ai_runtime.download(f"http://127.0.0.1:{port}/moved/302/localhost/store/model.onnx", target, api_key))
    assert out == {"ok": target}
    with open(target, encoding="utf-8") as f:
        assert json.load(f) == LAYER
    assert [h[:4] for h in Handler.heard] == [("127.0.0.1", "/moved/302/localhost/store/model.onnx", None, "K1"),
                                              ("localhost", "/store/model.onnx", None, None)]
    # The same host: with it (Qt's own redirect).
    Handler.heard = []
    assert "ok" in _in_task(lambda: ai_runtime.download(f"http://127.0.0.1:{port}/moved/302/127.0.0.1/m.onnx", target, api_key))
    assert [h[3] for h in Handler.heard] == ["K1", "K1"]
    # Without one: Qt follows as before.
    Handler.heard = []
    assert "ok" in _in_task(lambda: ai_runtime.download(f"http://127.0.0.1:{port}/moved/302/localhost/m.onnx", target))
    assert [h[0] for h in Handler.heard] == ["127.0.0.1", "localhost"]


def test_a_layer_s_own_token_in_the_form_does_not_follow_a_307_to_another_host(port):
    client = EsriClient(qgis_transport())
    assert _in_task(lambda: client.ask(f"http://127.0.0.1:{port}/moved/307/localhost/arcgis/FeatureServer/0", token="T9")) == {"ok": LAYER}
    assert [(h[0], h[4]) for h in Handler.heard] == [("127.0.0.1", "f=json&token=T9"), ("localhost", "f=json")]


# ---- #545: 統合データ分析's background maps, each redirect checked ----

def test_a_checked_request_follows_only_the_redirects_let_in(port):
    root = f"http://127.0.0.1:{port}/xyz/"

    def allowed(u):
        return u.startswith(root)

    out = _in_task(lambda: network.get_bytes(root + "moved/302/127.0.0.1/xyz/1/1/1.png", None, allowed))
    assert out == {"ok": json.dumps(LAYER).encode()}
    assert [h[:2] for h in Handler.heard] == [("127.0.0.1", "/xyz/moved/302/127.0.0.1/xyz/1/1/1.png"), ("127.0.0.1", "/xyz/1/1/1.png")]
    # Elsewhere, on another host or the same: refused, with no request to it (Qt follows none of them).
    for asked in ("moved/302/localhost/internal/secret.json", "moved/301/127.0.0.1/internal/secret.json"):
        Handler.heard = []
        out = _in_task(lambda: network.get_bytes(root + asked, None, allowed))
        assert "error" in out and "E104" in out["error"]
        assert [h[1] for h in Handler.heard] == ["/xyz/" + asked]


def test_the_analysis_page_s_background_map_redirected_outside_the_settings_is_refused(port):
    import http.client

    from mikage.core.analysis_server import AnalysisServer
    from urllib.parse import quote

    root = f"http://127.0.0.1:{port}/xyz/"
    config = {"baseMaps": [{"id": "t", "url": root + "{z}/{x}/{y}.png"}]}
    server = AnalysisServer(lambda: b"", lambda: {"name": "c.json", "config": config, "problem": ""}, lambda u, p: {},
                            fetch=lambda u, allowed: network.get_bytes(u, None, allowed))

    def base(url):
        c = http.client.HTTPConnection("127.0.0.1", server.port, timeout=30)
        c.request("GET", f"/mikage/base?u={quote(url, safe='')}",
                  headers={"Host": f"127.0.0.1:{server.port}", "Sec-Fetch-Site": "same-origin"})
        r = c.getresponse()
        out = r.status, r.read()
        c.close()
        return out

    try:
        assert _in_task(lambda: base(f"http://localhost:{port}/internal/secret.json"))["ok"][0] == 403
        Handler.heard = []
        status, _body = _in_task(lambda: base(root + "moved/302/localhost/internal/secret.json"))["ok"]
        assert status == 403 and [h[0] for h in Handler.heard] == ["127.0.0.1"]
        Handler.heard = []
        status, body = _in_task(lambda: base(root + "moved/302/127.0.0.1/xyz/1/1/1.png"))["ok"]
        assert status == 200 and json.loads(body) == LAYER and len(Handler.heard) == 2
    finally:
        server.stop()


def test_a_servers_clock_is_learned_from_its_answers(port):
    """Every answer to a form tells the server's clock (core/server_clock.py), with nothing asked for it."""
    server_clock.forget()
    done = []
    client = EsriClient(qgis_transport())
    run_task("t", lambda _task: client.ask(f"http://127.0.0.1:{port}/arcgis/rest/services/A/FeatureServer/0", {}), done=done.append)
    assert wait_for(lambda: done)
    o = server_clock.offset("127.0.0.1")
    assert o is not None and o.answers == 1 and abs(o.seconds) <= o.within <= 1.5
    server_clock.forget()
