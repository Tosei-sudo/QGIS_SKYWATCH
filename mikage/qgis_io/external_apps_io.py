"""
外部ソフトで開く (core/external_apps.py, tsudo 2026-12-18): a program of `externalApps` started with an image's file as its
first argument, on its own (nothing waits for it), and the image file a raster layer shows (the original, not a copy
or a VRT MIKAGE made of it).
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from typing import Optional

from qgis.core import Qgis, QgsApplication, QgsMessageLog, QgsRasterLayer

from ..core import audit, errors
from ..core.errors import Failed, FileFailed
from ..core.external_apps import ExternalApp, child_environment, command

LOG_TAG = "MIKAGE"
#: The programs started and still running (held so Python does not warn of them; asked so the ended ones are let go).
_running: list = []


def _log(text: str, level=Qgis.MessageLevel.Info) -> None:
    QgsMessageLog.logMessage(f"外部ソフト: {text}", LOG_TAG, level, notifyUser=False)


def qgis_roots(platform: str = sys.platform) -> list[str]:
    """
    QGIS's own folders, whose environment variables the program does not get (core/external_apps.child_environment):
    on Windows the OSGeo4W root (`OSGEO4W_ROOT`, else the folder above QGIS's `apps`), on a Mac QGIS's application
    bundle. None elsewhere (QGIS is the system's: nothing of its own to take out).
    """
    prefix = QgsApplication.prefixPath() or ""
    roots: list[str] = []
    if platform == "win32":
        root = os.environ.get("OSGEO4W_ROOT", "")
        if root:
            roots.append(root)
        parts = os.path.normpath(prefix).split(os.sep)
        if "apps" in (p.lower() for p in parts):
            at = [p.lower() for p in parts].index("apps")
            if at >= 1:
                roots.append(os.sep.join(parts[:at]))
    elif platform == "darwin":
        at = prefix.find(".app/")
        if at > 0:
            roots.append(prefix[:at + 4])
    # Never a drive or the file system's top: everything would be taken out.
    return [r for r in roots if r and os.path.normpath(r) != os.path.splitdrive(os.path.normpath(r))[0] + os.sep
            and os.path.dirname(os.path.normpath(r)) != os.path.normpath(r)]


def program_of(app: ExternalApp) -> str:
    """
    The program's file on this PC (its path with the environment variables filled in; a bare name like
    `notepad.exe` looked for on PATH). Raises Failed (E707) when there is none.
    """
    program = app.program()
    if program and (os.path.isfile(program) or (sys.platform == "darwin" and program.lower().endswith(".app") and os.path.isdir(program))):
        return program
    if program and not os.path.dirname(program):
        found = shutil.which(program)
        if found:
            return found
    raise Failed(errors.text("E707", f"（{app.label}。管理者に連絡: externalApps）"), code="E707",
                 detail=f"{app.label}: {program or app.path} なし")


def launch(app: ExternalApp, file: str) -> list[str]:
    """
    Starts the program with the file (a path on this PC) as its first argument, on its own, in the program's folder,
    without QGIS's own environment variables. What was run. Raises FileFailed (E401) when the file is not there,
    Failed (E707) when the program is not or cannot start.
    """
    if not file or not os.path.exists(file):
        raise FileFailed(f"{os.path.basename(file or '') or '画像'} のファイルなし", code="E401", detail=file or "")
    program = program_of(app)
    args = command(program, file)
    kwargs: dict = dict(env=child_environment(os.environ, qgis_roots(), os.path.realpath if sys.platform == "win32" else None),
                        cwd=os.path.dirname(program) or None, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, close_fds=True)
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    _running[:] = [r for r in _running if r.poll() is None]
    try:
        _running.append(subprocess.Popen(args, **kwargs))  # noqa: S603 (the administrator's program, the person's file)
    except OSError as error:
        _log(f"{app.label} を起動できない: {args}（{error}）", Qgis.MessageLevel.Warning)
        raise Failed(errors.text("E707", f"（{app.label}。管理者に連絡: externalApps）"), code="E707",
                     detail=f"{program}: {error}") from None
    _log(f"{app.label} で開く: {args}")
    return args


def hand_over(app: ExternalApp, files: list[str], ids: Optional[list] = None, linked: bool = False) -> tuple[list[str], list[str]]:
    """
    Each file to the program (one start each, at most core/external_apps.MOST_AT_ONCE): those handed over and the
    screen's text of each failure. Recorded in the audit log (`linked`: by 「ENVI と連携」, not by hand).
    """
    handed: list[str] = []
    problems: list[str] = []
    for file in files:
        try:
            launch(app, file)
        except (Failed, FileFailed) as error:
            text, detail = errors.describe(error)
            problems.append(text)
            audit.error("external-app", app.label, text, detail={"file": file, "why": detail})
            if error.code == "E707":
                break  # (the same program for the others)
            continue
        handed.append(file)
    if handed:
        audit.record("open", "external-app", app.label, count=len(handed), ids=ids,
                     detail={"files": handed, **({"linked": True} if linked else {})})
    return handed, problems


# ---- the image file of a layer ----

def layer_file(layer) -> str:
    """
    The image file a raster layer shows, as it is on the disk: not the copy on this PC, nor a VRT MIKAGE made to show
    it (位置ずらし・複素 SAR・置き直し・ピラミッド; obs_images.image_path, as 観測記録 knows the image). Raises Failed (no
    code: guidance) for a layer of no file here (a URL, a service).
    """
    from .obs_images import image_path

    if not isinstance(layer, QgsRasterLayer):
        raise Failed("ラスターレイヤーを選択", code="")
    path = image_path(layer)
    lowered = path.lower()
    if not path or re.match(r"^(https?:|/vsicurl|/vsis3|/vsiaz|/vsigs|/vsiadls|/vsioss|/vsiswift)", lowered) or layer.providerType() != "gdal":
        raise Failed(f"「{layer.name()}」の画像はサーバー上（URL・サービス）。外部ソフトに渡せるファイルなし", code="")
    if lowered.startswith("/vsi"):
        raise Failed(f"「{layer.name()}」の画像は圧縮ファイルなどの中。外部ソフトに渡せるファイルなし", code="")
    return path
