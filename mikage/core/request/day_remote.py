"""
日次の計算を Web ツールで (段階 2; tsudo 2026-12-20 「ブラウザとMIKAGEから呼べるのが大事で、必要なデータは
そこから送り込むのが安全」「出力ファイルも受け取ったMIKAGEは直接、ブラウザ側はMIKAGEに書き込み依頼」):
the calls to the web tool 「日次の計算」 (day_tool.py, published as docs/arcgis-setup.md says) of
the settings file's `dailyService` (core/daily_service.py).

* Remote: the material uploaded once (`…/GPServer/uploads/upload` → itemID), each run a job
  (`DailyPlan/submitJob` with {"itemID"}, the hand's changes and 書き出し), waited for, its result
  (`jobs/<id>/results/result`, a GPString of JSON) checked to be a result of this version; the
  upload deleted when the part is done with it.

Plain Python: the requests are made by the functions given (an Esri REST call with MIKAGE's
sign-in, a multipart POST of a file), as core/sar_sim_remote.py.
"""
from __future__ import annotations

import json
import re
import time
from typing import Callable, Optional, Sequence
from urllib.parse import quote

from ..daily_service import TASK, DailyService, daily_service_of  # noqa: F401 (the settings file's; named here too)

#: The web tool's parameters (MikageDaily.pyt).
MATERIAL_PARAM, CHANGES_PARAM, WRITE_PARAM, RESULT_PARAM = "material", "changes", "write", "result"
#: The file name the material is uploaded as.
MATERIAL_NAME = "mikage_daily_material.zip"

_DONE = {"esriJobSucceeded"}
_FAILED = {"esriJobFailed", "esriJobTimedOut"}
_CANCELLED = {"esriJobCancelled", "esriJobCancelling", "esriJobDeleted"}
_ID = re.compile(r"[\w.-]{1,200}")


class RemoteError(Exception):
    """The web tool could not work the day out (said in Japanese)."""


class RemoteStopped(Exception):
    """The job was stopped by hand (Remote.run's `stopped`): no result."""


Ask = Callable[[str, dict], dict]
Upload = Callable[[str, str, bytes], dict]


class Remote:
    """
    Calls the web tool: `ask(url, params)` an Esri REST call (JSON, MIKAGE's
    sign-in), `upload(url, file_name, data)` a multipart POST of a file
    (its JSON answer).
    """

    def __init__(self, service: DailyService, ask: Ask, upload: Upload,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic):
        self.service = service
        self.ask = ask
        self.upload = upload
        self.sleep = sleep
        self.clock = clock

    def put(self, data: bytes) -> str:
        """Uploads a material (pack): its item id."""
        try:
            answer = self.upload(f"{self.service.service_url}/uploads/upload", MATERIAL_NAME, data)
        except RemoteError:
            raise
        except Exception as error:  # noqa: BLE001 (said as the tool's failure)
            raise RemoteError(f"材料を Web ツールへの送信に失敗: {error}") from None
        item = answer.get("item") if isinstance(answer, dict) and isinstance(answer.get("item"), dict) else {}
        item_id = item.get("itemID")
        if not isinstance(item_id, str) or not _ID.fullmatch(item_id) or answer.get("success") is False:
            raise RemoteError("材料を Web ツールへの送信に失敗（Web ツールの「アップロード」が無効か、.zip に非対応）")
        return item_id

    def run(self, item_id: str, changes: Sequence = (), write: Optional[dict] = None,
            stopped: Optional[Callable[[], bool]] = None) -> dict:
        """
        A job of the material `item_id` with the hand's `changes` (and `write`):
        its result (day_tool.compute's), RemoteError when it fails, is
        cancelled or takes longer than `timeoutSeconds` (then cancelled);
        RemoteStopped once `stopped` says so (the job cancelled).
        """
        from .day_tool import RESULT_KIND, RESULT_VERSION

        task = self.service.task_url
        params = {MATERIAL_PARAM: json.dumps({"itemID": item_id}), CHANGES_PARAM: json.dumps(list(changes), ensure_ascii=False)}
        if write is not None:
            params[WRITE_PARAM] = json.dumps(write, ensure_ascii=False)
        try:
            job = self.ask(f"{task}/submitJob", params)
        except Exception as error:  # noqa: BLE001 (said as the tool's failure)
            raise RemoteError(f"Web ツールにジョブの送信に失敗: {error}") from None
        job_id = job.get("jobId") if isinstance(job, dict) else None
        if not isinstance(job_id, str) or not _ID.fullmatch(job_id):
            raise RemoteError("Web ツールがジョブを拒否")
        url = f"{task}/jobs/{quote(job_id, safe='')}"
        end = self.clock() + self.service.timeout
        delay = 0.5
        state = str(job.get("jobStatus") or "")
        while state not in _DONE:
            if state in _FAILED or state in _CANCELLED:
                if "messages" not in job:
                    # Failed at once (submitJob's answer has no messages): the job's own answer says why.
                    try:
                        job = self.ask(url, {})
                    except Exception:  # noqa: BLE001 (said without its reason)
                        pass
                if state in _CANCELLED:
                    raise RemoteError("Web ツールのジョブが取り消し済み")
                raise RemoteError(f"Web ツールの計算が失敗（{said(job) or state}）")
            if stopped is not None and stopped():
                self._cancel(url)
                raise RemoteStopped()
            if self.clock() >= end:
                self._cancel(url)
                raise RemoteError(f"Web ツールの計算が {self.service.timeout} 秒以内に未完了（dailyService の timeoutSeconds）")
            self.sleep(min(delay, max(0.0, end - self.clock())))
            delay = min(delay * 1.5, 3.0)
            try:
                job = self.ask(url, {})
            except Exception as error:  # noqa: BLE001 (said as the tool's failure)
                raise RemoteError(f"Web ツールのジョブの状態の読み込みに失敗: {error}") from None
            state = str(job.get("jobStatus") or "") if isinstance(job, dict) else ""
        try:
            answer = self.ask(f"{url}/results/{RESULT_PARAM}", {})
        except Exception as error:  # noqa: BLE001 (said as the tool's failure)
            raise RemoteError(f"Web ツールの結果の読み込みに失敗: {error}") from None
        value = answer.get("value") if isinstance(answer, dict) else None
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                raise RemoteError("Web ツールの結果が JSON 以外") from None
        if not isinstance(value, dict) or value.get("kind") != RESULT_KIND:
            raise RemoteError("Web ツールの結果が日次の計算の結果でない（URL の確認）")
        if value.get("version") != RESULT_VERSION:
            raise RemoteError(f"Web ツールの結果の版（{value.get('version')}）はこの MIKAGE では読み込み不可（Web ツールの再公開が必要）")
        return value

    def _cancel(self, url: str) -> None:
        try:
            self.ask(f"{url}/cancel", {})
        except Exception:  # noqa: BLE001 (stopping anyway)
            pass

    def forget(self, item_id: str) -> None:
        """The uploaded material is deleted from the server (it would stay until its cleanup otherwise)."""
        try:
            self.ask(f"{self.service.service_url}/uploads/{quote(item_id, safe='')}/delete", {})
        except Exception:  # noqa: BLE001 (the server cleans its uploads anyway)
            pass


def said(job: dict) -> str:
    """The job's error messages (the tool's 「…」), the last three."""
    messages = job.get("messages") if isinstance(job.get("messages"), list) else []
    errors = [str(m.get("description") or "") for m in messages if isinstance(m, dict) and m.get("type") == "esriJobMessageTypeError"]
    return " / ".join(e for e in errors[-3:] if e)[:300]


__all__ = ["DailyService", "Remote", "RemoteError", "RemoteStopped", "TASK", "daily_service_of", "said"]
