"""
QGIS なしで動くツール（定期照合 scheduled_follow.py・観測記録の取り込み
import_observations.py）の共通の部品: urllib での要求（システムのプロキシと
証明書）、サインイン（設定ファイルの signIn、generateToken のトークン、
Windows の資格情報マネージャー）、1 回ずつの実行（ロック）、日ごとのログ、
監査ログ（auditLog）の控えと送信、コマンドの共通のオプション。

Moved out of core/request/follow_job.py (2026-12-03) when a second tool
needed the same pieces; each tool names itself (`tool`: its log's logger,
its folder) and keeps its own work and settings reading.
"""
from __future__ import annotations

import argparse
import http.client
import json
import logging
import os
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from dataclasses import replace
from typing import Any, Callable, Optional, Sequence
from urllib.parse import urljoin

from . import audit, job_runs, sign_in, windows_auth
from .esri import EsriClient, EsriError, UnreachableError, form_body
from .sign_in import PortalTokens

#: The plugin's folder (mikage/), where a settings file may be shipped (config.json / config.jsonc).
PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUNDLED_NAMES = ("config.json", "config.jsonc")
#: Seconds a read may take, and an edit (applyEdits…: a large batch on a busy server takes longer, as in qgis_io/network.py).
READ_TIMEOUT = 60
EDIT_TIMEOUT = 180
_EDITS = re.compile(r"/(applyEdits|addFeatures|updateFeatures|deleteFeatures)/?$", re.IGNORECASE)
USER_AGENT = "MIKAGE-tool"
#: The environment variable the password is read from (with --user).
PASSWORD_VARIABLE = "MIKAGE_PASSWORD"
#: Minutes a token from generateToken lasts (a run takes a few; asked again each run).
TOKEN_MINUTES = 60


def logger_of(tool: str) -> logging.Logger:
    """The log of a tool (`mikage.scheduled_follow`, `mikage.import_observations`)."""
    return logging.getLogger(f"mikage.{tool}")


class UsageError(Exception):
    """The options or the settings file are wrong: nothing was tried (exit code 2)."""


# ---------------------------------------------------------------- requests (urllib)

def _address(url: str) -> str:
    """The address without its query (a token may be in it)."""
    return url.split("?", 1)[0]


class _NoPostRedirect(urllib.request.HTTPRedirectHandler):
    """A POST sent elsewhere would arrive as a GET without its form (urllib's way): said instead."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if req.get_method() == "POST":
            raise EsriError(f"転送された（{_address(req.full_url)} → {_address(newurl)}）。設定ファイルの URL を転送先に変更")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _opener(context: Optional[ssl.SSLContext] = None) -> urllib.request.OpenerDirector:
    handlers: list = [_NoPostRedirect()]
    if context is not None:
        handlers.append(urllib.request.HTTPSHandler(context=context))
    return urllib.request.build_opener(*handlers)


def _open(opener: urllib.request.OpenerDirector, request: urllib.request.Request, timeout: float) -> bytes:
    """The body of the answer; UnreachableError when the server cannot be reached or is down, EsriError when it refuses."""
    address = _address(request.full_url)
    try:
        with opener.open(request, timeout=timeout) as reply:
            return reply.read()
    except urllib.error.HTTPError as error:
        status = error.code
        if status >= 500:
            raise UnreachableError(f"サーバーのエラー（{address}：HTTP {status}）") from None
        hint = ""
        if status == 401:
            schemes = " ".join(error.headers.get_all("WWW-Authenticate") or []) if error.headers else ""
            if re.search(r"negotiate|ntlm", schemes, re.IGNORECASE):
                hint = "。統合 Windows 認証のサービス（設定ファイルの signIn に method \"iwa\" で指定）"
            else:
                hint = "。サインインが必要（設定ファイルの signIn か --user・--credential）"
        raise EsriError(f"接続不可（{address}：HTTP {status}{hint}）") from None
    except urllib.error.URLError as error:
        reason = error.reason
        if isinstance(reason, (socket.timeout, TimeoutError)):
            raise UnreachableError(f"応答なし（タイムアウト）（{address}）") from None
        if isinstance(reason, ssl.SSLCertVerificationError):
            raise EsriError(f"接続不可（{address}：サーバーの証明書は確認不可。社内の認証局なら --ca-file で指定）") from None
        raise UnreachableError(f"接続不可（{address}：{reason}）") from None
    except (socket.timeout, TimeoutError):
        raise UnreachableError(f"応答なし（タイムアウト）（{address}）") from None
    except (OSError, http.client.HTTPException) as error:
        raise UnreachableError(f"接続不可（{address}：{error or type(error).__name__}）") from None


def url_transport(context: Optional[ssl.SSLContext] = None, timeout: float = READ_TIMEOUT,
                  edit_timeout: float = EDIT_TIMEOUT, agent: str = USER_AGENT) -> Callable[..., bytes]:
    """
    A `Transport` for EsriClient: form POSTs through urllib (the system's
    proxy; `context`: the certificates trusted), with `headers` when given.
    """
    opener = _opener(context)

    def send(url: str, form: dict[str, str], headers: Optional[dict[str, str]] = None) -> bytes:
        request = urllib.request.Request(url, data=form_body(form), method="POST", headers={
            "Content-Type": "application/x-www-form-urlencoded", "User-Agent": agent, **(headers or {})})
        return _open(opener, request, edit_timeout if _EDITS.search(_address(url)) else timeout)

    return send


def signed_transport(send: Callable[..., bytes], password: Optional["SignIn"] = None,
                     context: Optional[ssl.SSLContext] = None, timeout: float = READ_TIMEOUT) -> Callable[[str, dict], bytes]:
    """
    `send` (url_transport) with each request signed in: a server of an `iwa`
    entry of `signIn` with the portal's token (the portal itself asked with
    the Windows logon), one of a `none` entry as it is, any other with the
    token of `password` (--user, --credential) when there is one.
    """
    def signed(url: str, form: dict[str, str]) -> bytes:
        rule = sign_in.rule_for(url)
        if rule is not None and rule.method == "iwa":
            if sign_in.under_portal(rule, url):
                return windows_auth.ask(url, form, timeout=timeout, ssl_context=context)
            return send(url, form, sign_in.headers_for(url, rule))
        if password is not None and (rule is None or rule.method == "saml") and "token" not in form:
            token = password.token(url)
            if token:
                form = {**form, "token": token}
        return send(url, form)

    return signed


def signed_get(signed: Optional[tuple[str, str]] = None, context: Optional[ssl.SSLContext] = None, timeout: float = READ_TIMEOUT,
               agent: str = USER_AGENT) -> Callable[[str], bytes]:
    """
    GETs a file of a portal's own pages (an item's data): with the Windows logon where `signIn` says so (`iwa`), else with
    a token for `signed` (--user, --credential) in ArcGIS's own header, so it never goes into a URL.
    """
    password = SignIn(url_transport(context, timeout, agent=agent), *signed) if signed else None

    def get(url: str) -> bytes:
        rule = sign_in.rule_for(url)
        if rule is not None and rule.method == "iwa" and sign_in.under_portal(rule, url):
            return windows_auth.ask(url, timeout=timeout, ssl_context=context)
        request = urllib.request.Request(url, headers={"User-Agent": agent})
        token = password.token(url) if password is not None else None
        if token:
            request.add_unredirected_header("X-Esri-Authorization", f"Bearer {token}")  # (sent on to no other server)
        return _open(_opener(context), request, timeout)

    return get


def renewing(password: Optional["SignIn"]) -> Callable[[str], Optional[str]]:
    """EsriClient's `renew` (the token sent was refused): the portal's again for an `iwa` server, else `password`'s."""
    def renew(url: str) -> Optional[str]:
        rule = sign_in.rule_for(url)
        if rule is not None and rule.method == "iwa":
            return sign_in.renew_for(url)
        if password is not None and (rule is None or rule.method == "saml"):
            return password.renew(url)
        return None

    return renew


def set_sign_in(config: Any, context: Optional[ssl.SSLContext] = None, timeout: float = READ_TIMEOUT) -> list[str]:
    """The settings file's `signIn` (`config`: the PluginConfig read) set for this run's requests; what cannot be used of it (for the log)."""
    rules = list(config.sign_in)
    sign_in.set_rules(rules)
    notes = []
    iwa = [r for r in rules if r.method == "iwa"]
    if iwa and windows_auth.available():
        sign_in.set_tokens(PortalTokens(lambda url, form: windows_auth.ask(url, form, timeout=timeout, ssl_context=context)))
    else:
        sign_in.set_tokens(None)
        if iwa:
            notes.append(f"統合 Windows 認証（signIn の {'・'.join(r.label for r in iwa)}）は Windows でのみ使用可能")
    saml = [r for r in rules if r.method == "saml"]
    if saml:
        notes.append(f"SAML（signIn の {'・'.join(r.label for r in saml)}）はこのツールでは使用不可（--user・--credential のトークンなら使用可能）")
    return notes


def get_text(url: str, context: Optional[ssl.SSLContext] = None, timeout: float = READ_TIMEOUT, agent: str = USER_AGENT) -> str:
    """A text file at a URL (the settings file), read as UTF-8."""
    request = urllib.request.Request(url, headers={"User-Agent": agent})
    return _open(_opener(context), request, timeout).decode("utf-8-sig", errors="replace")


# ---------------------------------------------------------------- sign-in

def server_root(url: str) -> str:
    """
    Where a server's REST API is: https://gis.example/arcgis/rest/services/… → https://gis.example/arcgis; a portal's:
    https://gis.example/portal/sharing/rest/… → https://gis.example/portal/sharing (its `rest/info` says where its tokens are).
    """
    m = re.match(r"^(.*?)/rest/services(/|$)", url, re.IGNORECASE) or re.match(r"^(.*?/sharing)/rest(/|$)", url, re.IGNORECASE)
    if m:
        return m.group(1)
    m = re.match(r"^([a-z][a-z0-9+.-]*://[^/]+)", url, re.IGNORECASE)
    return m.group(1) if m else url


def _answer(body: bytes, what: str) -> dict:
    try:
        value = json.loads(body.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError):
        raise EsriError(f"{what} の応答が JSON 以外") from None
    if not isinstance(value, dict):
        raise EsriError(f"{what} の応答が JSON 以外")
    error = value.get("error")
    if isinstance(error, dict):
        details = [str(d) for d in error.get("details") or [] if d]
        raise EsriError(f"{what} がエラー応答: " + " ".join([str(error.get("message") or ""), *details]).strip())
    return value


class SignIn:
    """
    Tokens of the servers' generateToken for a user name and password, one
    per server (asked the first time a service of it is used, again when the
    server says it is no longer good). The password goes only over https.
    """

    def __init__(self, transport: Callable[[str, dict], bytes], user: str, password: str, minutes: int = TOKEN_MINUTES):
        self.transport, self.user, self.password, self.minutes = transport, user, password, minutes
        self._tokens: dict[str, Optional[str]] = {}

    def token(self, url: str) -> Optional[str]:
        """The token for a service's URL (None: its server does not sign in with tokens)."""
        root = server_root(url)
        if root not in self._tokens:
            self._tokens[root] = self._generate(root)
        return self._tokens[root]

    def renew(self, url: str) -> Optional[str]:
        """A new token (EsriClient's `renew`: the one sent was refused)."""
        self._tokens.pop(server_root(url), None)
        return self.token(url)

    def _generate(self, root: str) -> Optional[str]:
        info = _answer(self.transport(f"{root}/rest/info", {"f": "json"}), f"{root}/rest/info")
        auth = info.get("authInfo") if isinstance(info.get("authInfo"), dict) else {}
        token_url = auth.get("tokenServicesUrl")
        if not isinstance(token_url, str) or not token_url.strip():
            if auth.get("isTokenBasedSecurity") is False:
                return None
            raise EsriError(f"{root} の情報にトークンの発行先（tokenServicesUrl）なし")
        token_url = urljoin(root + "/", token_url.strip())
        if not token_url.lower().startswith("https://"):
            raise EsriError(f"トークンの発行先が https でないためパスワードを送信しない（{_address(token_url)}）")
        value = _answer(self.transport(token_url, {"username": self.user, "password": self.password, "client": "requestip",
                                                   "expiration": str(self.minutes), "f": "json"}), "サインイン")
        token = value.get("token")
        if not isinstance(token, str) or not token:
            raise EsriError(f"トークンが発行されなかった（{_address(token_url)}）")
        return token


def password_of(blob: bytes) -> str:
    """
    The password of a credential: UTF-16 (cmdkey, the control panel), or
    UTF-8 as some tools keep it (no zero byte, which UTF-16 of Latin
    letters always has, and good UTF-8).
    """
    if b"\x00" not in blob:
        try:
            return blob.decode("utf-8")
        except UnicodeDecodeError:
            pass
    return blob.decode("utf-16-le", errors="replace")


def read_windows_credential(target: str) -> tuple[str, str]:
    """
    (user name, password) of a generic credential of Windows' credential
    manager (`cmdkey /generic:<target> /user:<name> /pass`, as the account
    the task runs as).
    """
    if os.name != "nt":
        raise UsageError("--credential は Windows でのみ使用可能（ほかは --user と環境変数 MIKAGE_PASSWORD）")
    import ctypes
    from ctypes import wintypes

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME), ("CredentialBlobSize", wintypes.DWORD),
                    ("CredentialBlob", ctypes.POINTER(ctypes.c_char)), ("Persist", wintypes.DWORD),
                    ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
                    ("UserName", wintypes.LPWSTR)]

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    read = advapi32.CredReadW
    read.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.POINTER(CREDENTIAL))]
    read.restype = wintypes.BOOL
    free = advapi32.CredFree
    free.argtypes = [ctypes.c_void_p]
    free.restype = None
    pointer = ctypes.POINTER(CREDENTIAL)()
    if not read(target, 1, 0, ctypes.byref(pointer)):  # 1: CRED_TYPE_GENERIC
        code = ctypes.get_last_error()
        why = "登録なし（タスクを実行するアカウントで cmdkey /generic で登録）" if code == 1168 else f"エラー {code}"
        raise UsageError(f"資格情報「{target}」は読み込み不可（{why}）")
    try:
        credential = pointer.contents
        blob = ctypes.string_at(credential.CredentialBlob, credential.CredentialBlobSize) if credential.CredentialBlobSize else b""
        user = credential.UserName or ""
    finally:
        free(pointer)
    if not user or not blob:
        raise UsageError(f"資格情報「{target}」にユーザー名かパスワードなし")
    return user, password_of(blob)


def credentials(args: argparse.Namespace, environ=None) -> Optional[tuple[str, str]]:
    """(user name, password) for generateToken; None: the settings file's `signIn` only."""
    environ = os.environ if environ is None else environ
    if args.credential:
        return read_windows_credential(args.credential)
    if not args.user:
        return None
    password = environ.get(PASSWORD_VARIABLE) or ""
    if not password:
        raise UsageError(f"--user のパスワードなし（環境変数 {PASSWORD_VARIABLE}、Windows なら --credential）")
    return args.user, password


# ---------------------------------------------------------------- one run at a time

class RunLock:
    """A lock on a file: held while a run goes on, let go of by the system when the process ends (even killed)."""

    def __init__(self, path: str):
        self.path = path
        self._fd: Optional[int] = None

    def acquire(self) -> bool:
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
        try:
            if os.name == "nt":
                import msvcrt
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        self._fd = fd
        try:
            os.ftruncate(fd, 0)
            os.write(fd, f"{os.getpid()} {time.strftime('%Y-%m-%d %H:%M:%S')}\n".encode("ascii"))
        except OSError:
            pass
        return True

    def release(self) -> None:
        if self._fd is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                os.lseek(self._fd, 0, os.SEEK_SET)
                msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        os.close(self._fd)
        self._fd = None


# ---------------------------------------------------------------- folders and the log

def default_folder(tool: str, environ=None) -> str:
    """Where a tool's log, lock and audit log's own files are kept (--folder): %LOCALAPPDATA%\\MIKAGE\\<tool>."""
    environ = os.environ if environ is None else environ
    if os.name == "nt":
        base = environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "MIKAGE", tool)
    base = environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "mikage", tool)


def bundled_config(folder: str = PLUGIN_DIR) -> str:
    """The settings file shipped in the plugin's folder ('' when there is none)."""
    for name in BUNDLED_NAMES:
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            return path
    return ""


def start_log(folder: str, keep_days: float, quiet: bool, tool: str, prefix: str) -> list[logging.Handler]:
    """A file a day (<prefix>YYYYMMDD.log, UTF-8) in `folder` for a tool's log, the old ones forgotten; also to the console unless `quiet`."""
    log = logger_of(tool)
    os.makedirs(folder, exist_ok=True)
    oldest = time.strftime("%Y%m%d", time.localtime(time.time() - keep_days * 86400))
    for name in os.listdir(folder):
        m = re.match(rf"^{re.escape(prefix)}(\d{{8}})\.log$", name)
        if m and m.group(1) < oldest:
            try:
                os.remove(os.path.join(folder, name))
            except OSError:
                pass
    form = logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S")
    handlers: list[logging.Handler] = [logging.FileHandler(os.path.join(folder, f"{prefix}{time.strftime('%Y%m%d')}.log"),
                                                           encoding="utf-8")]
    if not quiet and sys.stderr is not None:
        try:
            sys.stderr.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
        handlers.append(logging.StreamHandler(sys.stderr))
    for handler in handlers:
        handler.setFormatter(form)
        log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False
    return handlers


def stop_log(handlers: Sequence[logging.Handler], tool: str) -> None:
    log = logger_of(tool)
    for handler in handlers:
        log.removeHandler(handler)
        handler.close()


# ---------------------------------------------------------------- the audit log

def plugin_version() -> str:
    try:
        with open(os.path.join(PLUGIN_DIR, "metadata.txt"), encoding="utf-8") as f:
            m = re.search(r"^version\s*=\s*(.+)$", f.read(), re.MULTILINE)
    except OSError:
        return ""
    return m.group(1).strip() if m else ""


class RunAudit:
    """
    The audit log (`auditLog`) of a run: its edits between a session's start
    and end, written only when the run changed something (a run every few
    minutes that finds nothing leaves no line), sent to the folder every
    `sendMinutes` at most (else as many files as runs). Kept here in the
    tool's own folder (not `localFolder`, the plugin's on the same PC).
    """

    def __init__(self, settings: "audit.AuditSettings", folder: str, tool: str = "scheduled_follow"):
        self.tool = tool
        self.log = audit.AuditLog(os.path.join(folder, "audit"), replace(settings, local_folder=""))
        audit.set_log(self.log)
        audit.record("session", "start", detail={"tool": tool, "plugin": plugin_version()})

    def finish(self, now: Optional[float] = None) -> None:
        audit.record("session", "end")
        audit.set_log(None)
        items = []
        while True:
            try:
                items.append(self.log.queue.get_nowait())
            except Exception:  # noqa: BLE001 (queue.Empty)
                break
        if any(kind != "session" for _, kind, _, _ in items):
            try:
                self.log.write(items)
            except Exception as error:  # noqa: BLE001 (the log never stops the work)
                logger_of(self.tool).info(f"注意: 監査ログは書き込み不可（{error}）")
                return
        # Also the lines an earlier run kept here (not due then), though this one changed nothing.
        if self.due(now) and self.log.unsent() > 0:
            result = self.log.send_safely(now)
            if result.error:
                logger_of(self.tool).info(f"注意: 監査ログは送信不可（{result.error}）。次回に送信")

    def due(self, now: Optional[float] = None) -> bool:
        """Whether the lines kept here are sent now: `sendMinutes` since the last send (or never sent)."""
        s = self.log.settings
        if not s.enabled or not s.folder:
            return False
        now = time.time() if now is None else now
        try:
            last = os.path.getmtime(os.path.join(self.log.folder, audit.STATE))
        except OSError:
            return True
        return now - last >= max(60.0, s.send_minutes * 60)




# ---------------------------------------------------------------- the command

def add_common_options(p: argparse.ArgumentParser, tool: str, time_limit: float, time_limit_help: str) -> None:
    """The options every tool has: the settings file, the sign-in, who edits, its folder and log, the time limit, the certificates."""
    p.add_argument("--config", default="", help="設定ファイル（パスか http(s) の URL）。省略時はプラグインのフォルダの config.json")
    p.add_argument("--user", default="", help=f"generateToken でサインインするユーザー名（パスワードは環境変数 {PASSWORD_VARIABLE}）")
    p.add_argument("--credential", default="", metavar="名前",
                   help="Windows の資格情報マネージャーの汎用資格情報（cmdkey /generic:名前）からユーザー名とパスワードを読む")
    p.add_argument("--editor", default="", metavar="名前", help="更新者（UPDATED_USER・監査ログの user）に書く名前。省略時は実行するアカウント")
    p.add_argument("--folder", default="", help=f"ログ・ロック・監査ログの控えの置き場所。省略時は %%LOCALAPPDATA%%\\MIKAGE\\{tool}")
    p.add_argument("--keep-days", type=float, default=30, help="ログを残す日数（既定 30）")
    p.add_argument("--time-limit", type=float, default=time_limit, help=time_limit_help)
    p.add_argument("--ca-file", default="", help="信頼する認証局の証明書（PEM）。社内の認証局のサーバー用")
    p.add_argument("--quiet", action="store_true", help="画面に表示せず、ログファイルのみに出力")


def signed_client(config: Any, signed: Optional[tuple[str, str]], context: Optional[ssl.SSLContext],
                  transport: Callable[..., bytes], log: logging.Logger, timeout: float = READ_TIMEOUT) -> EsriClient:
    """
    An EsriClient whose requests are signed in as the settings file's
    `signIn` says, else with a token for a user name and password (`signed`:
    credentials' of --user / --credential; `transport`: url_transport's;
    `timeout`: of the portal's own requests, with the Windows logon).
    """
    for note in set_sign_in(config, context, timeout):
        log.info(f"注意: {note}")
    password = SignIn(transport, *signed) if signed else None
    return EsriClient(signed_transport(transport, password, context, timeout), renew=renewing(password))


def run_main(args: argparse.Namespace, tool: str, prefix: str, lock_name: str, busy: str,
             work: Callable[[argparse.Namespace, str], int], counted: bool = True) -> int:
    """
    A tool's run: its log started in its folder, one run at a time (`busy`
    is said when another holds the lock: exit 0), `work(args, folder)`'s exit
    code; 2 for the options or settings (UsageError), 1 for an error not
    looked for (said in the log with where it happened). `counted`: kept as
    the tool's 最後の実行 (core/job_runs.py; not a trial made by hand).
    """
    if args.time_limit <= 0 or args.keep_days < 1:
        print("--time-limit は 0 より大きく、--keep-days は 1 以上で指定", file=sys.stderr)
        return 2
    folder = os.path.abspath(args.folder or default_folder(tool))
    try:
        handlers = start_log(folder, args.keep_days, args.quiet, tool, prefix)
    except OSError as error:
        print(f"ログのフォルダは使用不可（{folder}: {error.strerror or error}）", file=sys.stderr)
        return 2
    log = logger_of(tool)
    lock = RunLock(os.path.join(folder, lock_name))
    try:
        if not lock.acquire():
            log.info(busy)
            return 0
        record = job_runs.RunRecord(tool, folder, bool(args.folder), log, args.time_limit,
                                    f"{prefix}{time.strftime('%Y%m%d')}.log") if counted else None
        code = 1
        try:
            if record is not None:
                record.start()
            code = work(args, folder)
        except UsageError as error:
            log.info(f"失敗: {error}")
            code = 2
        except Exception as error:  # noqa: BLE001 (said in the log, with where it happened)
            log.exception(f"失敗: 予期しないエラー（{type(error).__name__}: {audit.mask(str(error))}）")
        finally:
            if record is not None:
                record.finish(code)
            lock.release()
        return code
    finally:
        stop_log(handlers, tool)
