"""
空間 ETL の窓口 (統合データ分析のサーバーの `/<token>/mikage/etl/<what>`, docs/spatial-etl.md): the tab 「空間 ETL」
asks MIKAGE to list what a connection or folder holds, to 試し実行 a pipeline and to make a web tool's .sd; MIKAGE runs
the engine (core/spatial_etl.py) with the ArcGIS Pro Python of the settings (`spatialEtl.python`) in a process of its
own (QGIS goes on), one at a time.

Only 試し実行 (tsudo 2026-12-20 「試しだけ」): MIKAGE never writes through the engine; the published web tool does.
An .sd is made only for a pipeline this MIKAGE ran OK (the same pipeline but where its nodes sit on the screen).

No QGIS here (the tool's browser tests run it alone: analysis_server --etl-fake).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from . import spatial_etl as etl
from .setting import setting

#: Rows read from each source in a 試し実行 (`spatialEtl.tryLimit`), and the most one may ask for.
TRY_LIMIT = etl.TRY_LIMIT
MOST_TRY_LIMIT = 5000
#: How long a run may take before it is stopped (`spatialEtl.timeoutMinutes`).
TIMEOUT_MINUTES = 30
#: Jobs kept (with their answers and .sd files); older ones are let go of.
KEPT_JOBS = 20
#: Progress lines kept per job.
KEPT_PROGRESS = 400


@dataclass(frozen=True)
class EtlSettings:
    """`spatialEtl`: ArcGIS Pro's python.exe, the SDE connections (.sde) and folders a pipeline may name."""
    python: str
    connections: dict = field(default_factory=dict)
    folders: dict = field(default_factory=dict)
    try_limit: int = TRY_LIMIT
    timeout_minutes: int = TIMEOUT_MINUTES
    #: The portal the web tools are published to (`spatialEtl.portal`); "": the one portal of `signIn`.
    portal: str = ""

    def places(self) -> dict:
        """name → {"kind": "sde"|"folder", "path"} (what the engine is given)."""
        out = {n: {"kind": "sde", "path": p} for n, p in self.connections.items()}
        out.update({n: {"kind": "folder", "path": p} for n, p in self.folders.items()})
        return out


def etl_settings_of(value: Any, problems: list) -> Optional[EtlSettings]:
    """`spatialEtl`: {"python", "connections": {名前: .sde}, "folders": {名前: フォルダ}, "portal"?, "tryLimit"?,
    "timeoutMinutes"?}."""
    from .sign_in import portal_root

    if not isinstance(value, dict):
        problems.append("spatialEtl は { \"python\", \"connections\", \"folders\" } で指定")
        return None
    python = value.get("python")
    if not isinstance(python, str) or not python.strip():
        problems.append("spatialEtl の python は ArcGIS Pro の python.exe のパス"
                        "（例 C:\\\\Program Files\\\\ArcGIS\\\\Pro\\\\bin\\\\Python\\\\envs\\\\arcgispro-py3\\\\python.exe）")
        return None
    places: dict = {"connections": {}, "folders": {}}
    seen: set = set()
    for key in ("connections", "folders"):
        given = value.get(key, {})
        if not isinstance(given, dict):
            problems.append(f"spatialEtl の {key} は {{ 名前: パス }}")
            continue
        for name, path in given.items():
            if not isinstance(path, str) or not path.strip():
                problems.append(f"spatialEtl の {key} の「{name}」にパスがない")
                continue
            if name in seen:
                problems.append(f"spatialEtl の名前「{name}」が connections と folders の両方にある")
                continue
            if key == "connections" and not path.strip().lower().endswith(".sde"):
                problems.append(f"spatialEtl の connections の「{name}」は .sde のファイル")
                continue
            seen.add(name)
            places[key][name] = path.strip()
    limit = value.get("tryLimit", TRY_LIMIT)
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MOST_TRY_LIMIT:
        problems.append(f"spatialEtl の tryLimit は 1〜{MOST_TRY_LIMIT} の整数（試し実行で読む行の数）")
        limit = TRY_LIMIT
    minutes = value.get("timeoutMinutes", TIMEOUT_MINUTES)
    if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= 24 * 60:
        problems.append("spatialEtl の timeoutMinutes は 1〜1440 の整数（分）")
        minutes = TIMEOUT_MINUTES
    portal = ""
    if value.get("portal") not in (None, ""):
        portal = portal_root(value["portal"]) if isinstance(value["portal"], str) else None
        if not portal:
            problems.append("spatialEtl の portal は Web ツールを公開するポータルの https の URL（https://gis.example.co.jp/portal など）")
            portal = ""
    return EtlSettings(python.strip(), places["connections"], places["folders"], limit, minutes, portal)


class SpatialEtlKeys:
    #: `spatialEtl`: 統合データ分析's 空間 ETL (ArcGIS Pro's python.exe, SDE connections, folders; core/spatial_etl_jobs.py); None: off.
    spatial_etl: Optional[EtlSettings] = setting("spatialEtl", etl_settings_of)


def portal_of(settings: EtlSettings, rules: list) -> tuple[str, str]:
    """The portal web tools are published to and, when there is none, why: `spatialEtl.portal`, else the one portal of
    `signIn` (ArcGIS Pro must be signed in to the same portal: it makes the .sd for it)."""
    if settings.portal:
        return settings.portal, ""
    portals = sorted({r.portal for r in rules if getattr(r, "portal", "")})
    if len(portals) == 1:
        return portals[0], ""
    if portals:
        return "", "公開先のポータルが決まらない（signIn にポータルが複数。設定ファイルの spatialEtl.portal に書く）"
    return "", "公開先のポータルがない（設定ファイルの spatialEtl.portal に書く）"


def portal_access(portal: str, referer: str, renew: bool) -> dict:
    """
    The page's own token for the portal web tools are published to (as mikage/token gives for layers,
    core/analysis_direct.py): `iwa` a portal token bound to the page's origin `referer`; no `signIn` entry or `none`:
    no token (the page goes without); `saml`: none MIKAGE can give (why: the page signs in itself).
    {"token", "expires", "user", "why"}.
    """
    from . import sign_in
    from .analysis_direct import NO_WINDOWS
    from .esri import EsriError

    rule = next((r for r in sign_in.rules() if r.portal and r.portal.lower() == portal.lower()), None) \
        or sign_in.rule_for(portal + "/sharing/rest")
    out = {"token": "", "expires": 0, "user": "", "why": ""}
    if rule is None or rule.method == "none":
        return out
    if rule.method == "saml":
        return {**out, "why": "SAML のポータルのトークンは MIKAGE から渡せない（ページでサインインする）"}
    tokens = sign_in.tokens()
    if tokens is None:
        return {**out, "why": NO_WINDOWS}
    try:
        token, ends = tokens.page_token(rule, referer, renew)
    except EsriError as error:
        return {**out, "why": f"トークンの発行に失敗（{error}）"}
    try:
        user = tokens.user(rule).username
    except EsriError:
        user = ""
    return {"token": token, "expires": ends, "user": user, "why": ""}


def pipeline_key(pipeline: Any) -> str:
    """The same pipeline (for 「試し実行が通ったものだけ .sd に」): its JSON without where the nodes sit on the screen."""
    if not isinstance(pipeline, dict):
        return ""
    plain = dict(pipeline)
    plain["nodes"] = [{k: v for k, v in n.items() if k != "pos"} if isinstance(n, dict) else n for n in pipeline.get("nodes") or []]
    return hashlib.sha256(json.dumps(plain, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


class Cancelled(Exception):
    pass


#: An engine run: (command, request, folder, progress, cancelled) → the answer. `cancelled()` is True once 取消 was asked.
Engine = Callable[[str, dict, str, Callable[[dict], None], Callable[[], bool]], dict]


def _clean_env() -> dict:
    """The environment for ArcGIS Pro's Python: QGIS's Python, GDAL, PROJ and Qt settings (OSGeo4W) taken out, which
    would make it load QGIS's libraries."""
    drop = ("PYTHON", "QGIS", "GDAL", "PROJ", "QT_", "O4W", "OSGEO4W", "GEOTIFF", "SSL_CERT", "CURL_CA", "PDAL", "SPATIALITE")
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(drop)}
    path = [p for p in env.get("PATH", "").split(os.pathsep)
            if p and not re.search(r"osgeo4w|qgis", p, re.IGNORECASE)]
    env["PATH"] = os.pathsep.join(path)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env


def process_engine(python: str, timeout_minutes: int = TIMEOUT_MINUTES) -> Engine:
    """Runs a copy of the engine with ArcGIS Pro's Python in `folder` (its own folder: no module of the plugin beside it),
    progress read from its output line by line."""

    def run(command: str, request: dict, folder: str, progress: Callable[[dict], None], cancelled: Callable[[], bool]) -> dict:
        if not os.path.isfile(python):
            raise etl.EtlError(f"ArcGIS Pro の Python がない: {python}（設定ファイルの spatialEtl.python）")
        engine = os.path.join(folder, "spatial_etl.py")
        shutil.copyfile(etl.__file__, engine)
        req, ans = os.path.join(folder, "request.json"), os.path.join(folder, "answer.json")
        with open(req, "w", encoding="utf-8") as f:
            json.dump(request, f, ensure_ascii=False)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen([python, "-I", engine, command, req, ans], cwd=folder, env=_clean_env(),  # noqa: S603 (the settings' python)
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, creationflags=flags)
        errors: list = []
        reader = threading.Thread(target=lambda: errors.append(proc.stderr.read()), daemon=True)
        reader.start()
        until = time.monotonic() + timeout_minutes * 60

        def watch():
            while proc.poll() is None:
                if cancelled() or time.monotonic() > until:
                    proc.kill()
                    return
                time.sleep(0.2)
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        for raw in proc.stdout:
            try:
                line = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            if isinstance(line, dict) and isinstance(line.get("progress"), dict):
                progress(line["progress"])
        proc.wait()
        reader.join(5)
        if cancelled():
            raise Cancelled()
        if time.monotonic() > until:
            raise etl.EtlError(f"{timeout_minutes} 分で終わらないので止めた（spatialEtl.timeoutMinutes）")
        if not os.path.isfile(ans):
            tail = (errors[0] if errors else b"").decode("utf-8", "replace").strip().splitlines()[-8:]
            raise etl.EtlError("ArcGIS Pro の Python が答えずに終わった（終了コード " + str(proc.returncode) + "）"
                               + ("\n" + "\n".join(tail) if tail else ""))
        with open(ans, encoding="utf-8") as f:
            return json.load(f)
    return run


@dataclass
class Job:
    id: str
    what: str
    folder: str
    key: str = ""
    state: str = "running"
    started: float = field(default_factory=time.time)
    finished: Optional[float] = None
    progress: list = field(default_factory=list)
    answer: Optional[dict] = None
    error: str = ""
    sd: str = ""
    cancel: bool = False

    def value(self) -> dict:
        out = {"id": self.id, "what": self.what, "state": self.state,
               "seconds": round((self.finished or time.time()) - self.started, 1), "progress": list(self.progress)}
        if self.answer is not None:
            out["answer"] = self.answer
        if self.error:
            out["error"] = self.error
        return out


class EtlJobs:
    """
    The window's answers (`handle(method, path, query, body)` → (status, value), as core/dash_inputs.Inputs). `settings()`
    gives the settings file's `spatialEtl` (None: not set); `engine(settings)` how the engine runs (process_engine;
    the tool's browser tests give a fake ArcPy's, which needs no python.exe: `needs_python` False). `origin` (handle):
    the page's origin, which a portal token is bound to.
    """

    def __init__(self, settings: Callable[[], Optional[EtlSettings]],
                 engine: Optional[Callable[[EtlSettings], Engine]] = None, root: Optional[str] = None, needs_python: bool = True,
                 access: Callable[[str, str, bool], dict] = portal_access, rules: Optional[Callable[[], list]] = None):
        from . import sign_in

        self.settings = settings
        #: (portal, the page's origin, renew) → the page's token for the portal (portal_access).
        self.access = access
        #: The settings file's `signIn` entries (where the portal is found when spatialEtl names none).
        self.rules = rules or sign_in.rules
        self.engine = engine or (lambda s: process_engine(s.python, s.timeout_minutes))
        self.needs_python = needs_python
        #: The jobs' work folders (made at the first job; gone when MIKAGE closes).
        self._root = root
        self.jobs: dict[str, Job] = {}
        #: Pipelines (pipeline_key) whose 試し実行 went through: the ones an .sd may be made of.
        self.tried: set = set()
        self._lock = threading.Lock()
        self._n = 0

    # the window

    def handle(self, method: str, path: str, query: dict, body: Any, origin: str = "") -> tuple[int, Any]:
        what = path.strip("/")
        if method == "GET" and what == "places":
            return 200, self._places()
        if method == "GET" and what == "job":
            job = self.jobs.get((query.get("id") or [""])[0])
            return (200, job.value()) if job else (404, {"error": {"code": 404, "message": "その実行はない（MIKAGE を開き直した・古い）"}})
        if method == "GET" and what == "sd":
            job = self.jobs.get((query.get("id") or [""])[0])
            if not job or job.what != "stage" or job.state != "done" or not os.path.isfile(job.sd):
                return 404, {"error": {"code": 404, "message": "サービス定義（.sd）がない"}}
            with open(job.sd, "rb") as f:
                return 200, SdFile(f.read(), os.path.basename(job.sd))
        if method != "POST" or not isinstance(body, dict):
            return 404, {"error": {"code": 404, "message": "ない"}}
        if what == "portal":
            s = self.settings()
            if s is None:
                return 409, {"error": {"code": 409, "message": "設定ファイルに spatialEtl（ArcGIS Pro の Python・接続・フォルダ）がない"}}
            portal, why = portal_of(s, self.rules())
            if not portal:
                return 200, {"portal": "", "user": "", "token": "", "expires": 0, "why": why}
            return 200, {"portal": portal, **self.access(portal, origin, body.get("renew") is True)}
        if what == "check":
            settings = self.settings()
            return 200, {"problems": etl.check(body.get("pipeline"), settings.places() if settings else {})}
        if what == "cancel":
            job = self.jobs.get(str(body.get("id")))
            if job and job.state == "running":
                job.cancel = True
                return 200, {"cancelled": True}
            return 200, {"cancelled": False}
        if what in ("describe", "try", "stage"):
            return self._start(what, body)
        return 404, {"error": {"code": 404, "message": "ない"}}

    def _places(self) -> dict:
        s = self.settings()
        if s is None:
            return {"ready": False, "why": "設定ファイルに spatialEtl（ArcGIS Pro の Python・接続・フォルダ）がない", "places": [],
                    "tryLimit": TRY_LIMIT, "portal": "", "portalWhy": ""}
        why = "" if self._python_ok(s) else f"ArcGIS Pro の Python がない: {s.python}"
        portal, portal_why = portal_of(s, self.rules())
        return {"ready": not why, "why": why, "tryLimit": s.try_limit, "portal": portal, "portalWhy": portal_why,
                "places": [{"name": n, "kind": p["kind"]} for n, p in s.places().items()]}

    def _python_ok(self, s: EtlSettings) -> bool:
        return not self.needs_python or os.path.isfile(s.python)

    def _start(self, what: str, body: dict) -> tuple[int, Any]:
        s = self.settings()
        if s is None:
            return 409, {"error": {"code": 409, "message": "設定ファイルに spatialEtl（ArcGIS Pro の Python・接続・フォルダ）がない"}}
        places = s.places()
        if what in ("try", "stage"):
            problems = [p for p in etl.check(body.get("pipeline"), places) if p["level"] == "error" or what == "stage"]
            if problems:
                return 400, {"error": {"code": 400, "message": "組み立てに直すところがある"}, "problems": problems}
        key = pipeline_key(body.get("pipeline")) if what in ("try", "stage") else ""
        if what == "stage" and key not in self.tried:
            return 409, {"error": {"code": 409, "message": "この組み立ては試し実行が通っていない（直したら試し実行し直す）"}}
        local = what == "describe" and self._local_listing(body, places)
        with self._lock:
            running = [j for j in self.jobs.values() if j.state == "running" and j.what != "local"]
            if running and not local:
                return 409, {"error": {"code": 409, "message": f"実行中（{_WORDS.get(running[0].what, running[0].what)}）。終わるか取り消してから"}}
            self._n += 1
            job_id = f"{int(time.time())}-{self._n}"
            if not self._root or not os.path.isdir(self._root):
                self._root = tempfile.mkdtemp(prefix="mikage-etl-")
            folder = os.path.join(self._root, job_id)
            os.makedirs(folder)
            job = Job(job_id, "local" if local else what, folder, key)
            self.jobs[job_id] = job
            self._forget_old()
        if local:
            self._finish(job, lambda: etl.describe(None, places, body))
            job.what = "describe"
            return 200, {"job": job_id}
        request = {"places": places}
        if what == "describe":
            request.update({k: body[k] for k in ("place", "path", "source") if k in body})
        elif what == "try":
            limit = body.get("limit", s.try_limit)
            limit = limit if isinstance(limit, int) and not isinstance(limit, bool) and 1 <= limit <= MOST_TRY_LIMIT else s.try_limit
            request.update({"pipeline": body["pipeline"], "values": body.get("values") or {}, "mode": "try", "limit": limit})
        else:
            service = body.get("service") if isinstance(body.get("service"), dict) else {}
            request.update({"pipeline": body["pipeline"], "service": service, "folder": os.path.join(folder, "tool")})
            os.makedirs(request["folder"])
        engine = self.engine(s)

        def work():
            answer = engine(what if what != "try" else "run", request, folder, lambda p: self._progress(job, p), lambda: job.cancel)
            if not answer.get("ok", True) and what != "try":
                raise etl.EtlError(answer.get("error") or "失敗")
            if what == "try" and answer.get("ok"):
                self.tried.add(key)
            if what == "stage":
                job.sd = answer.get("sd") or ""
                answer = {"name": answer.get("name"), "warnings": answer.get("warnings") or [],
                          "size": os.path.getsize(job.sd) if job.sd and os.path.isfile(job.sd) else 0}
            return answer

        threading.Thread(target=self._finish, args=(job, work), name=f"mikage-etl-{what}", daemon=True).start()
        return 200, {"job": job_id}

    def _local_listing(self, body: dict, places: dict) -> bool:
        """A folder's files are listed here (no ArcGIS Pro: quick); a connection or a geodatabase needs ArcPy."""
        place = places.get(body.get("place")) if isinstance(body.get("place"), str) else None
        sub = str(body.get("path") or "")
        return bool(place and place["kind"] == "folder" and "source" not in body and ".gdb" not in sub.lower())

    def _progress(self, job: Job, p: dict) -> None:
        job.progress.append(p)
        del job.progress[:-KEPT_PROGRESS]

    def _finish(self, job: Job, work: Callable[[], dict]) -> None:
        try:
            job.answer = work()
            job.state = "done"
        except Cancelled:
            job.state = "cancelled"
        except etl.EtlError as e:
            job.state, job.error = "failed", str(e)
        except Exception as e:  # noqa: BLE001 (every failure goes back to the page with its reason)
            job.state, job.error = "failed", f"{type(e).__name__}: {e}"
        finally:
            job.finished = time.time()

    def _forget_old(self) -> None:
        done = [j for j in self.jobs.values() if j.state != "running"]
        for j in sorted(done, key=lambda j: j.started)[:max(0, len(self.jobs) - KEPT_JOBS)]:
            self.jobs.pop(j.id, None)
            shutil.rmtree(j.folder, ignore_errors=True)

    def stop(self) -> None:
        """MIKAGE closes: a running engine is stopped and the work folders go."""
        for j in self.jobs.values():
            j.cancel = True
        self.jobs.clear()
        self.tried.clear()
        if self._root:
            shutil.rmtree(self._root, ignore_errors=True)
            self._root = None


_WORDS = {"try": "試し実行", "stage": "サービス定義（.sd）を作る", "describe": "一覧を読む"}


@dataclass(frozen=True)
class SdFile:
    """A web tool's .sd the page uploads to the server (bytes, not kept by the browser)."""
    data: bytes
    name: str


def fake_engine(sde_paths: Optional[list] = None) -> Callable[[EtlSettings], Engine]:
    """The tool's browser tests (analysis_server --etl-fake): the engine in this process with a fake ArcPy holding the
    sample data (mikage/tests/fake_arcpy_etl.py) under every SDE connection of the settings."""

    def make(settings: EtlSettings) -> Engine:
        def run(command: str, request: dict, folder: str, progress: Callable[[dict], None], cancelled: Callable[[], bool]) -> dict:
            import importlib

            # The repository's tests (not in the plugin's zip): the browser tests run MIKAGE from the repository.
            fake = importlib.import_module(__package__.rsplit(".", 1)[0] + ".tests.fake_arcpy_etl")
            arcpy = fake.FakeArcpy()
            arcpy.env.scratchFolder = folder
            for path in sde_paths or list(settings.connections.values()):
                fake.sample_data(arcpy, path)
            places = request.get("places") or {}
            if command == "run":
                return etl.Runner(arcpy, request["pipeline"], request.get("values"), "try", places, int(request.get("limit") or TRY_LIMIT),
                                  progress=progress).run()
            if command == "describe":
                return etl.describe(arcpy, places, request)
            return {"ok": True, **etl.stage(arcpy, request["pipeline"], places, request["folder"], request.get("service") or {}, progress)}
        return run
    return make
