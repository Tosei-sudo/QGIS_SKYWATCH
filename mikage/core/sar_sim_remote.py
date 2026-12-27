"""
SAR シミュレーションをサーバーで計算 (tsudo 2026-12-07 「ミカゲの高負荷処理をプロセッシング
ツールで公開して呼び出すのも一案」「ArcGIS Enterprise 11.3 の環境調査…行けそうだったら分け方を
入れて」; card 「PC が読んで送る（今の案）」): the tiles of a run computed by the web tool
of `sarSimService` (tools/arcgis/sar_sim/MikageSarSim.pyt, ArcGIS Enterprise 11.3).

This PC reads the buildings and the ground and cuts the area into tiles as
for a run of its own (core/sar_sim.py); each tile's job file goes to the
service's uploads (`…/GPServer/uploads/upload`, a .zip), a job is submitted
with its item (`{"itemID": …}`), and the job's result file (the tile's slant
sums) comes back to be summed here. Up to `jobs` tiles are on the server at
once: its instances compute them side by side. The server reads nothing of
its own (no SDE, no DEM), so its results are those this PC would compute.

Plain Python: the requests are made by the functions given (qgis_io/sar_sim_io.py).
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional
from urllib.parse import quote, urljoin, urlsplit

from . import sar_sim as ss
from .setting import setting

#: The web tool's task and its parameters (MikageSarSim.pyt).
TASK = "SarSimulate"
JOB_PARAM, RESULT_PARAM = "job", "result"
#: Tiles on the server at once, by default and at most.
JOBS, MOST_JOBS = 4, 16
#: A result file larger than this is refused (bytes).
MOST_RESULT = 800_000_000

_DONE = {"esriJobSucceeded"}
_FAILED = {"esriJobFailed", "esriJobTimedOut"}
_CANCELLED = {"esriJobCancelled", "esriJobCancelling", "esriJobDeleted"}


@dataclass
class ServerSettings:
    """`sarSimService`: the web tool's URL (its GPServer or its task) and how many tiles it gets at once."""
    url: str
    jobs: int = JOBS

    @property
    def service_url(self) -> str:
        return re.sub(r"/GPServer/[^/]+$", "/GPServer", self.url.rstrip("/"), flags=re.IGNORECASE)

    @property
    def task_url(self) -> str:
        return f"{self.service_url}/{TASK}"


def server_settings_of(value: Any, problems: list) -> Optional[ServerSettings]:
    """`sarSimService`: a URL, or {"url", "jobs"}."""
    entry = {"url": value} if isinstance(value, str) else value
    if not isinstance(entry, dict) or not isinstance(entry.get("url"), str):
        problems.append("sarSimService は Web ツールの URL（…/GPServer）か { \"url\", \"jobs\" } で指定")
        return None
    url = entry["url"].strip().rstrip("/")
    if not re.match(r"^https?://[^/]+/.*/GPServer(/[^/]+)?$", url, re.IGNORECASE):
        problems.append("sarSimService の url は Web ツールの …/GPServer（または …/GPServer/SarSimulate）")
        return None
    jobs = entry.get("jobs", JOBS)
    if isinstance(jobs, bool) or not isinstance(jobs, int) or not 1 <= jobs <= MOST_JOBS:
        problems.append(f"sarSimService の jobs は 1〜{MOST_JOBS} の整数（同時にサーバーへ送る区画の数）")
        jobs = JOBS
    return ServerSettings(url, jobs)


class SarSimKeys:
    #: `sarSimService`: the web tool SAR シミュレーション may compute its tiles with (core/sar_sim_remote.py); None: this PC only.
    sar_sim_service: Optional[ServerSettings] = setting("sarSimService", server_settings_of)


class ServerError(Exception):
    """The server could not compute a tile (said in Japanese)."""


Ask = Callable[[str, dict], dict]
Upload = Callable[[str, str, bytes], dict]
Fetch = Callable[[str], bytes]


@dataclass
class _Running:
    number: int
    job_id: str
    item_id: str
    state: str = "esriJobSubmitted"
    next_poll: float = 0.0
    delay: float = 1.0


class Server:
    """
    Runs tiles on the web tool: `ask(url, params)` an Esri REST call (JSON,
    the plugin's sign-in), `upload(url, file_name, data)` a multipart POST of
    a file (JSON answer), `fetch(url)` a file's bytes.
    """

    def __init__(self, settings: ServerSettings, ask: Ask, upload: Upload, fetch: Fetch,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic):
        self.settings = settings
        self.ask = ask
        self.upload = upload
        self.fetch = fetch
        self.sleep = sleep
        self.clock = clock

    def run(self, count: int, job_of: Callable[[int], bytes], take: Callable[[ss.Part], None], slant: ss.Slant,
            status: Callable[[float, str], None] = lambda _f, _t: None, cancelled: Callable[[], bool] = lambda: False) -> None:
        """
        Tiles 0 … count−1 (`job_of(k)` packs the k-th when it is sent), each
        result given to `take` as it comes; ServerError on a failure,
        ss.Cancelled when stopped (the jobs on the server are cancelled).
        """
        waiting = list(range(count))
        running: list[_Running] = []
        done = 0
        try:
            while waiting or running:
                if cancelled():
                    raise ss.Cancelled()
                while waiting and len(running) < self.settings.jobs:
                    k = waiting.pop(0)
                    status(done / max(count, 1), f"区画 {k + 1}/{count} をサーバーへ送信中…")
                    running.append(self._submit(k, job_of(k), count))
                now = self.clock()
                due = [r for r in running if r.next_poll <= now]
                if not due:
                    self._wait(min(r.next_poll for r in running) - now, cancelled)
                    continue
                for r in due:
                    if cancelled():
                        raise ss.Cancelled()
                    job = self.ask(self._job_url(r), {})
                    r.state = str(job.get("jobStatus") or "")
                    if r.state in _DONE:
                        status(done / max(count, 1), f"区画 {r.number + 1}/{count} の結果を受信中…")
                        take(self._result(r, slant))
                        running.remove(r)
                        self._forget(r)
                        done += 1
                        status(done / max(count, 1), f"サーバーで計算中（{done}/{count} 区画）")
                    elif r.state in _FAILED:
                        running.remove(r)
                        self._forget(r)
                        raise ServerError(f"区画 {r.number + 1} の計算がサーバーで失敗（{_said(job) or r.state}）")
                    elif r.state in _CANCELLED:
                        running.remove(r)
                        self._forget(r)
                        raise ServerError(f"区画 {r.number + 1} のジョブがサーバーで取り消された")
                    else:
                        r.delay = min(r.delay * 1.5, 5.0)
                        r.next_poll = self.clock() + r.delay
                        if r.state == "esriJobExecuting":
                            status(done / max(count, 1), f"サーバーで計算中（{done}/{count} 区画、{len(running)} 区画を計算中）")
        except BaseException:
            for r in running:
                try:
                    self.ask(f"{self._job_url(r)}/cancel", {})
                except Exception:  # noqa: BLE001 (stopping anyway)
                    pass
                self._forget(r)
            raise

    def _wait(self, seconds: float, cancelled) -> None:
        end = self.clock() + max(0.0, seconds)
        while self.clock() < end:
            if cancelled():
                raise ss.Cancelled()
            self.sleep(min(0.1, max(0.0, end - self.clock())))

    def _submit(self, k: int, data: bytes, count: int) -> _Running:
        s = self.settings
        answer = self.upload(f"{s.service_url}/uploads/upload", f"mikage_sar_sim_{k + 1}_of_{count}.zip", data)
        item = answer.get("item") if isinstance(answer.get("item"), dict) else {}
        item_id = item.get("itemID")
        if not answer.get("success", True) or not isinstance(item_id, str) or not re.fullmatch(r"[\w.-]{1,200}", item_id):
            raise ServerError("区画のファイルをサーバーに送れなかった（Web ツールの「アップロード」が無効か、.zip を受け付けない）")
        job = self.ask(f"{s.task_url}/submitJob", {JOB_PARAM: json.dumps({"itemID": item_id})})
        job_id = job.get("jobId")
        if not isinstance(job_id, str) or not re.fullmatch(r"[\w.-]{1,200}", job_id):
            raise ServerError("サーバーがジョブを受け付けなかった")
        return _Running(k, job_id, item_id, next_poll=self.clock() + 1.0)

    def _job_url(self, r: _Running) -> str:
        return f"{self.settings.task_url}/jobs/{quote(r.job_id, safe='')}"

    def _result(self, r: _Running, slant: ss.Slant) -> ss.Part:
        answer = self.ask(f"{self._job_url(r)}/results/{RESULT_PARAM}", {"returnType": "data"})
        value = answer.get("value") if isinstance(answer.get("value"), dict) else {}
        url = value.get("url")
        if not isinstance(url, str) or not url:
            raise ServerError(f"区画 {r.number + 1} の結果のファイルなし")
        url = urljoin(f"{self._job_url(r)}/", url)
        # Only from the server of the service (a token is sent with the request).
        if urlsplit(url).scheme not in ("http", "https") or urlsplit(url).netloc.lower() != urlsplit(self.settings.url).netloc.lower():
            raise ServerError(f"区画 {r.number + 1} の結果がサービスと別のサーバーにある")
        data = self.fetch(url)
        if len(data) > MOST_RESULT:
            raise ServerError(f"区画 {r.number + 1} の結果が過大")
        try:
            return ss.unpack_part(data, slant)
        except ss.SarSimError as error:
            raise ServerError(f"区画 {r.number + 1}: {error}") from None

    def _forget(self, r: _Running) -> None:
        """The uploaded file is deleted from the server (it would stay until its cleanup otherwise)."""
        try:
            self.ask(f"{self.settings.service_url}/uploads/{quote(r.item_id, safe='')}/delete", {})
        except Exception:  # noqa: BLE001 (the server cleans its uploads anyway)
            pass


def _said(job: dict) -> str:
    """The job's error messages (the tool's 「エラー: …」), the last three."""
    messages = job.get("messages") if isinstance(job.get("messages"), list) else []
    errors = [str(m.get("description") or "") for m in messages if isinstance(m, dict) and m.get("type") == "esriJobMessageTypeError"]
    return " / ".join(e for e in errors[-3:] if e)[:300]
