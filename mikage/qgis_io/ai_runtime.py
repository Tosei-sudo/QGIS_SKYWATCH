"""
ONNX Runtime for the AI tools, as the viewer's ai/runtime.ts: imported the
first time an AI tool runs, with each model read and prepared once.

ONNX Runtime is not part of QGIS. It is used when the Python of QGIS has
it (`pip install onnxruntime`); the Windows zip of the plugin carries one
for QGIS's Python 3.12 (ext/win64, put there by scripts/build_zip.py
--win64), used when QGIS has none of its own.

A model runs on a GPU when the ONNX Runtime has a provider for one (CUDA,
DirectML, Core ML), else on the CPU. The Windows zip's is the DirectML
build when ONNX Runtime GenAI runs on it (scripts/build_zip.py; 2026-11-29,
tsudo: QGIS's OpenCL did nothing for the AI tools): any DirectX 12 GPU of
the PC is then used, the fastest one, not an NPU. A model
the GPU cannot load, or a run it fails, goes to the CPU, with a line in the
log; where a model runs is in the tools' messages (「GPU（DirectML）」).

Models are files: a path (relative paths from the settings file's folder)
or an http(s) URL, downloaded once into the plugin's folder of the QGIS
profile (through QGIS's network, its proxy and the authentication chosen
for the address).

ONNX Runtime's own telemetry is turned off (security re-check 2026-11-09):
the official builds from 1.31 send trace events to Microsoft over HTTPS
(1DS) unless ORT_DISABLE_TELEMETRY is set before it starts, and the
non-essential events are switched off through its API as well. An
ORT_DISABLE_TELEMETRY already set (by an administrator) is left as it is.
"""
from __future__ import annotations

import hashlib
import os
import platform
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional
from urllib.parse import urljoin, urlsplit

import numpy as np

from ..core.ai.api import OnnxSignature, OnnxValue
from ..core.errors import Coded
from ..core.win64 import NotCopied, add_package

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
#: Where the Windows zip keeps its ONNX Runtime.
VENDORED = os.path.join(HERE, "ext", "win64")
#: The Python the carried ONNX Runtime was built for.
VENDORED_PYTHON = (3, 12)


class AiError(Coded):
    """An AI tool that cannot run, in the person's words (its エラーコード, core/errors.py, given by the raise)."""


class RuntimeMissing(AiError):
    """ONNX Runtime is not there."""

    code = "E601"


#: Said when the Windows zip's runtime could not be copied out of the plugin's folder (core/win64.NotCopied).
NOT_COPIED = ("プラグインのフォルダからの直接の読み込みは不可（QGIS を閉じるまで更新・アンインストールが不可になるため）。%LOCALAPPDATA% か一時フォルダの書き込み・空き容量を確認"
              "")


def install_hint(system: Optional[str] = None) -> str:
    """How to add ONNX Runtime to QGIS's Python, on this system."""
    system = system or platform.system()
    if system == "Windows":
        return "OSGeo4W Shell で「python -m pip install onnxruntime」を実行、または Windows 版の zip（onnxruntime 同梱）を使用"
    if system == "Darwin":
        return "ターミナルで「/Applications/QGIS.app/Contents/MacOS/bin/python3 -m pip install onnxruntime」を実行（QGIS-LTR.app の場合は置き換え）"
    return "QGIS が使用する Python に「python3 -m pip install onnxruntime」で追加（ディストリビューションのパッケージがある場合はそれも可能）"


_ort: Any = None
#: ONNX Runtime's switch for its telemetry (official builds 1.31+: sent to Microsoft over HTTPS), read when it starts.
TELEMETRY_ENV = "ORT_DISABLE_TELEMETRY"


def quiet_telemetry(ort: Any = None) -> None:
    """Keeps ONNX Runtime from sending telemetry: the switch set before it is imported, the events off once it is."""
    os.environ.setdefault(TELEMETRY_ENV, "1")
    if ort is not None:
        try:
            ort.disable_telemetry_events()
        except Exception:  # noqa: BLE001 (a version without it)
            pass


def load_ort(vendored: str = VENDORED, system: Optional[str] = None) -> Any:
    """ONNX Runtime, imported once: QGIS's own, else the one carried by the Windows zip."""
    global _ort
    if _ort is not None:
        return _ort
    quiet_telemetry()
    try:
        import onnxruntime as ort  # noqa: PLC0415 (large, and most sessions never need it)
    except ImportError:
        ort = None
    if ort is None and os.path.isdir(os.path.join(vendored, "onnxruntime")):
        if sys.version_info[:2] != VENDORED_PYTHON:
            raise RuntimeMissing(f"同梱の onnxruntime は Python {VENDORED_PYTHON[0]}.{VENDORED_PYTHON[1]} 用"
                                 f"（この QGIS は {sys.version_info[0]}.{sys.version_info[1]}）。{install_hint(system)}")
        try:
            add_package("onnxruntime", vendored, first=True)  # From a copy outside the plugin's folder (core/win64).
        except NotCopied as error:
            raise RuntimeMissing(f"{error}。{NOT_COPIED}") from error
        try:
            import onnxruntime as ort  # noqa: PLC0415
        except ImportError as error:
            raise RuntimeMissing(f"同梱の onnxruntime の読み込みに失敗。{install_hint(system)}", detail=str(error)) from error
    if ort is None:
        raise RuntimeMissing(f"AI の実行に必要な onnxruntime なし。{install_hint(system)}")
    quiet_telemetry(ort)
    ort.set_default_logger_severity(3)
    _ort = ort
    return ort


# Where a model is.

def resolve_source(source: str, base: str = "") -> str:
    """A model's path or URL as written in the settings file, made whole: relative ones from the settings file's folder (or URL)."""
    source = source.strip()
    if re.match(r"^https?://", source, re.IGNORECASE):
        return source
    if source.startswith("//"):
        scheme = urlsplit(base).scheme if re.match(r"^https?://", base, re.IGNORECASE) else "https"
        return f"{scheme}:{source}"
    if re.match(r"^https?://", base, re.IGNORECASE):
        return urljoin(base, source.replace("\\", "/"))
    if os.path.isabs(source) or re.match(r"^[A-Za-z]:[\\/]", source):
        return source
    folder = os.path.dirname(base) if base else os.getcwd()
    return os.path.normpath(os.path.join(folder, source))


def is_remote(source: str) -> bool:
    return bool(re.match(r"^https?://", source, re.IGNORECASE))


def cache_path(url: str, folder: str) -> str:
    """Where a downloaded model is kept: by its address, with its file name."""
    name = re.sub(r"[^\w.-]", "_", os.path.basename(urlsplit(url).path) or "model.onnx")[-80:]
    return os.path.join(folder, f"{hashlib.sha1(url.encode('utf-8')).hexdigest()[:12]}-{name}")


def model_folder() -> str:
    from . import settings

    folder = os.path.join(settings.profile_folder(), "ai_models")
    os.makedirs(folder, exist_ok=True)
    return folder


def download(url: str, target: str, authcfg: Optional[str] = None, progress: Optional[Callable[[float], None]] = None,
             cancelled: Callable[[], bool] = lambda: False, idle_seconds: float = 60) -> str:
    """
    Downloads `url` to `target` (off the main thread) through QGIS's network,
    written as it comes; it gives up when nothing arrives for `idle_seconds`.
    `authcfg` goes to the same host only (#544): with it Qt follows redirects
    to the same origin only, and one to another origin (a model's server
    handing the file over from storage elsewhere) is followed here by
    network.py's rules, without it on another host.
    """
    from qgis.core import QgsApplication, QgsNetworkAccessManager
    from qgis.PyQt.QtCore import QEventLoop, QThread, QTimer, QUrl
    from qgis.PyQt.QtNetwork import QNetworkReply, QNetworkRequest

    from ..core import sign_in
    from ..core.esri import EsriError
    from .network import MAX_REDIRECTS, on_main_thread, redirect_target

    if on_main_thread():
        raise RuntimeError("モデルの取得は QgsTask の中で実行")
    partial = target + ".part"
    state: dict[str, Any] = {"error": None}

    class Exchange(QThread):
        def run(self) -> None:
            try:
                fetch()
            except BaseException as error:  # noqa: BLE001 (handed to the caller's thread)
                state["error"] = error

    def fetch() -> None:
        address, auth = url, authcfg
        for _hop in range(MAX_REDIRECTS + 1):
            onward = fetch_one(address, auth)
            if onward is None:
                return
            # The person's authentication configuration was for the address asked: on its own host only.
            if sign_in.host_of(onward) != sign_in.host_of(address):
                auth = None
            address = onward
        raise AiError("モデルは取得不可", code="E104", detail=f"{url.split('?', 1)[0]}：転送が {MAX_REDIRECTS} 回を超えた")

    def fetch_one(url: str, authcfg: Optional[str]) -> Optional[str]:
        """One request, written to `partial`: None, or where it was redirected (another origin, with `authcfg`)."""
        request = QNetworkRequest(QUrl(url))
        policy = QNetworkRequest.RedirectPolicy
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             policy.SameOriginRedirectPolicy if authcfg else policy.NoLessSafeRedirectPolicy)
        # Python gets (ok, request) back: the tuple itself is always true.
        if authcfg and not QgsApplication.authManager().updateNetworkRequest(request, authcfg)[0]:
            raise AiError(code="E204", detail=f"認証設定 {authcfg}（{url.split('?', 1)[0]}）")
        reply = QgsNetworkAccessManager.instance().get(request)
        if authcfg:
            QgsApplication.authManager().updateNetworkReply(reply, authcfg)
        last = {"t": time.monotonic(), "timed_out": False}
        with open(partial, "wb") as out:
            def read() -> None:
                out.write(bytes(reply.readAll()))
                last["t"] = time.monotonic()

            def moved(done: int, total: int) -> None:
                if progress and total > 0:
                    progress(done / total)

            loop = QEventLoop()
            reply.readyRead.connect(read)
            reply.downloadProgress.connect(moved)
            reply.finished.connect(loop.quit)
            timer = QTimer()

            def watch() -> None:
                if reply.isFinished():
                    loop.quit()
                elif cancelled():
                    reply.abort()
                elif time.monotonic() - last["t"] > idle_seconds:
                    last["timed_out"] = True
                    reply.abort()

            timer.timeout.connect(watch)
            timer.start(100)
            if not reply.isFinished():
                loop.exec()
            timer.stop()
            read()
        try:
            if cancelled():
                raise AiError("中止")
            if last["timed_out"]:
                raise AiError("モデルの取得が途中で停止", code="E101", detail=url.split('?', 1)[0])
            try:
                onward = redirect_target(reply, url)
            except EsriError as e:
                raise AiError("モデルは取得不可", code=e.code, detail=e.detail) from None
            if onward is not None:
                return onward
            status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
            if reply.error() != QNetworkReply.NetworkError.NoError or (isinstance(status, int) and status >= 400):
                raise AiError("モデルは取得不可", code=("E103" if status >= 500 else "E104") if isinstance(status, int) else "E101",
                              detail=f"{url.split('?', 1)[0]}：{'HTTP ' + str(status) if isinstance(status, int) else '接続不可'}")
            return None
        finally:
            reply.deleteLater()

    exchange = Exchange()
    exchange.start()
    while not exchange.wait(100):
        pass
    if state["error"] is not None:
        if os.path.exists(partial):
            os.remove(partial)
        raise state["error"]
    os.replace(partial, target)
    return target


def local_model(source: str, base: str = "", progress: Optional[Callable[[float], None]] = None,
                cancelled: Callable[[], bool] = lambda: False, folder: Optional[str] = None) -> str:
    """The file of a model (downloaded once when it is a URL)."""
    whole = resolve_source(source, base)
    if not is_remote(whole):
        if not os.path.isfile(whole):
            raise AiError(f"モデルのファイルなし（{os.path.basename(whole) or whole}）", code="E603", detail=whole)
        return whole
    from . import settings

    target = cache_path(whole, folder or model_folder())
    if os.path.isfile(target) and os.path.getsize(target) > 0:
        return target
    return download(whole, target, settings.auth_for(whole), progress, cancelled)


# A model ready to run.

def _dims(shape) -> list:
    return [d if isinstance(d, int) and d >= 0 else (d if isinstance(d, str) else None) for d in (shape or [])]


@dataclass
class LoadedModel:
    name: str
    session: Any
    #: The model's own metadata (`metadata_props`).
    metadata: dict[str, str] = field(default_factory=dict)
    signature: OnnxSignature = field(default_factory=OnnxSignature)
    #: Where it runs, for messages.
    backend: str = "CPU"
    #: Its file, to make it again on the CPU when the GPU fails while it runs.
    path: str = ""
    #: The provider its session runs on (CPU when not on a GPU).
    provider: str = "CPUExecutionProvider"
    #: When the GPU failed it and it moved to the CPU (time.monotonic(); 0: never): model_from loads it again, the GPU
    #: tried first, GPU_RETRY_SECONDS after (the GPU's memory another model held given back, a driver reset over).
    fell_at: float = 0.0
    #: One run at a time on a GPU (ONNX Runtime's DirectML takes no parallel calls on one session).
    _lock: Any = field(default_factory=threading.Lock, repr=False, compare=False)

    @property
    def input_names(self) -> list[str]:
        return [v.name for v in self.signature.inputs]

    @property
    def output_names(self) -> list[str]:
        return [v.name for v in self.signature.outputs]

    def output_types(self) -> dict[str, str]:
        return {v.name: v.type for v in self.signature.outputs}

    @property
    def on_gpu(self) -> bool:
        return self.provider in GPU_PROVIDERS

    def run(self, feeds: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
        """
        The outputs by name, in the model's order. On a GPU, one run at a
        time; a run the GPU fails (a driver reset, its memory full, an
        operator it cannot do) is run again on the CPU, which this model
        then keeps to (said in the log once).
        """
        names = self.output_names
        if not self.on_gpu:
            return dict(zip(names, self.session.run(names, feeds)))
        with self._lock:
            if self.on_gpu:
                try:
                    return dict(zip(names, self.session.run(names, feeds)))
                except Exception as error:  # noqa: BLE001 (any failure of the GPU: the CPU then runs it)
                    self._to_cpu(error)
            session = self.session
        return dict(zip(names, session.run(names, feeds)))

    def _to_cpu(self, error: BaseException) -> None:
        if not self.path or type(error).__name__ == "InvalidArgument":  # Inputs the model does not take: the same on the CPU.
            raise error
        gpu = self.backend
        self.session = _session(load_ort(), self.path, "CPUExecutionProvider")
        self.provider, self.backend = "CPUExecutionProvider", "CPU（GPU での動作に失敗）"
        self.fell_at = time.monotonic()
        _say(f"AI のモデル {self.name} は {_on(gpu)}動作しなかったため CPU で実行（{first_line(error)}）")


#: Providers that run on a GPU, in the order they are tried.
GPU_PROVIDERS = ("CUDAExecutionProvider", "DmlExecutionProvider", "CoreMLExecutionProvider")
_PROVIDER_LABELS = {"CUDAExecutionProvider": "GPU（CUDA）", "DmlExecutionProvider": "GPU（DirectML）",
                    "CoreMLExecutionProvider": "GPU（Core ML）", "CPUExecutionProvider": "CPU"}
#: DirectML's choice of adapter, tried first: the fastest GPU (the separate one of a laptop that also has one in its
#: processor), never an NPU. ONNX Runtime before 1.20 does not know these: DirectML's first adapter then.
DML_OPTIONS = {"performance_preference": "high_performance", "device_filter": "gpu"}


def threads() -> int:
    """Threads for one session: all cores but one (QGIS keeps answering)."""
    return max(1, min(8, (os.cpu_count() or 2) - 1))


def _on(label: str) -> str:
    """「GPU（DirectML）で」「CPU で」: where a model runs, in a sentence."""
    return f"{label}で" if label.endswith("）") else f"{label} で"


def first_line(error: BaseException) -> str:
    text = str(error).strip()
    return text.splitlines()[0] if text else type(error).__name__


def _say(text: str) -> None:
    """A line in QGIS's log (tab MIKAGE); nothing outside QGIS."""
    try:
        from qgis.core import Qgis, QgsMessageLog
    except ImportError:
        return
    QgsMessageLog.logMessage(text, "MIKAGE", Qgis.MessageLevel.Info, notifyUser=False)


def _session(ort: Any, path: str, provider: str, provider_options: Optional[dict] = None) -> Any:
    """A session for the model in `path` on `provider` (ONNX Runtime still runs on the CPU what that provider cannot)."""
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads()
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    if provider == "DmlExecutionProvider":
        # DirectML takes neither (ONNX Runtime's DirectML notes): turned off here rather than left to its warning.
        options.enable_mem_pattern = False
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    providers = [(provider, provider_options)] if provider_options else [provider]
    return ort.InferenceSession(path, sess_options=options, providers=providers)


def _attempts(provider: str) -> list[Optional[dict]]:
    """The provider options tried for `provider`, in order."""
    return [DML_OPTIONS, None] if provider == "DmlExecutionProvider" else [None]


def create_model(path: str, name: str = "", use_gpu: bool = True) -> LoadedModel:
    """A session for the model in `path`: on a GPU when ONNX Runtime has one (falling back to the CPU if the model cannot run there)."""
    ort = load_ort()
    available = list(ort.get_available_providers())
    tried = [p for p in GPU_PROVIDERS if use_gpu and p in available] + ["CPUExecutionProvider"]
    session, error, failed = None, None, []
    for provider in tried:
        for provider_options in _attempts(provider):
            try:
                session = _session(ort, path, provider, provider_options)
                break
            except Exception as e:  # noqa: BLE001 (some models use operators a GPU provider does not have; no GPU at all)
                error = e
        if session is not None:
            break
        if provider != "CPUExecutionProvider":
            failed.append(f"{_on(_PROVIDER_LABELS.get(provider, provider))}実行不可: {first_line(error)}")
    if session is None:
        raise AiError(f"モデルは読み込み不可（{os.path.basename(path)}）", code="E604", detail=first_line(error) if error else "")
    meta = session.get_modelmeta()
    signature = OnnxSignature(
        [OnnxValue(v.name, v.type, _dims(v.shape)) for v in session.get_inputs()],
        [OnnxValue(v.name, v.type, _dims(v.shape)) for v in session.get_outputs()],
    )
    used = session.get_providers()[0] if session.get_providers() else "CPUExecutionProvider"
    label = _PROVIDER_LABELS.get(used, used)
    if failed:
        _say(f"AI のモデル {name or os.path.basename(path)} は {_on(label)}実行（{'; '.join(failed)}）")
    return LoadedModel(name or os.path.basename(path), session, dict(meta.custom_metadata_map or {}), signature,
                       label, path=path, provider=used)


_loaded: dict[tuple, LoadedModel] = {}


def forget_models() -> int:
    """
    Lets every loaded model go (the plugin unloaded: QGIS updates or
    removes it next): ONNX Runtime keeps a model's external data file
    (model.onnx.data) mapped while its session lives, which on Windows locks
    the file, and a reloaded plugin would load the models again beside the
    old ones. How many there were.
    """
    n = len(_loaded)
    _loaded.clear()
    return n


#: How long a model the GPU failed stays on the CPU before the GPU is tried for it again (model_from).
GPU_RETRY_SECONDS = 600


def model_from(path: str, name: str = "") -> LoadedModel:
    """
    The model in `path`, loaded once: again when the file changes (the
    session of its file before let go: a GPU's memory with it), and when it
    moved to the CPU GPU_RETRY_SECONDS ago (the GPU tried again).
    """
    stat = os.stat(path)
    whole = os.path.abspath(path)
    key = (whole, stat.st_size, stat.st_mtime)
    kept = _loaded.get(key)
    if kept is not None and kept.fell_at and time.monotonic() - kept.fell_at >= GPU_RETRY_SECONDS:
        kept = None
    if kept is None:
        for old in [k for k in _loaded if k[0] == whole]:
            del _loaded[old]
        kept = _loaded[key] = create_model(path, name)
    return kept


def name_of(names: list[str], wanted: str, index: int) -> str:
    """The input or output called `wanted`, else the `index`-th."""
    return wanted if wanted in names else names[index]
