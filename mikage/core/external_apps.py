"""
外部ソフトで開く (tsudo 2026-12-18: 「画像をQGIS外で開きたいことがあって、なので、画像カタログのコンテキストメニューから、
外部ソフトを呼べるようにしたい。外部ソフトのパスを設定ファイルにして、画像のフルパスを第1引数で渡す」).

The settings file's `externalApps` lists the programs (`label`, `path`); an
image's file is handed to one as its first argument, from the image
catalog's list (「その他」 and the right-click menu), the right-click menu of
a raster layer, or the menu's 「外部ソフトで開く…」 (a file chosen); with
「ENVI と連携」 ticked, every image MIKAGE opens is handed over by itself
(qgis_io/external_auto.py). The program runs on its own: MIKAGE does not wait for it.

    "externalApps": [
      { "label": "ENVI", "path": "%ProgramFiles%/Harris/ENVI57/IDL89/bin/bin.x86_64/envi.exe" }
    ]

This module reads the key and makes the command and its environment; the
program is started by qgis_io/external_apps_io.py.
"""
from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from .overviews import expand_folder
from .setting import setting
from .util import is_record

#: At most this many images handed on at once (a program started for each), as 「フォルダを開く」's windows.
MOST_AT_ONCE = 5


@dataclass(frozen=True)
class ExternalApp:
    """A program of `externalApps`."""
    #: What the menus call it (「ENVI で開く」).
    label: str
    #: Its path as the settings file writes it (`%ProgramFiles%` and `~` filled in when it is started).
    path: str

    def program(self, environ: Optional[Mapping[str, str]] = None) -> str:
        """Its path on this PC: environment variables (`%NAME%`) and a leading `~` filled in, the separators the system's."""
        expanded = expand_folder(self.path, environ)
        return os.path.normpath(expanded) if expanded else ""


def external_apps_of(value: Any, problems: list[str]) -> list[ExternalApp]:
    """`externalApps`: the programs, in the order written (one without a path, or of a label already used, left out)."""
    if value is None or value == []:
        return []
    if not isinstance(value, list):
        problems.append("externalApps は配列で指定")
        return []
    apps: list[ExternalApp] = []
    for i, item in enumerate(value):
        app = _app_of(item, problems, i)
        if app is None:
            continue
        if any(a.label == app.label for a in apps):
            problems.append(f"externalApps[{i}] の label「{app.label}」が重複")
            continue
        apps.append(app)
    return apps


class ExternalAppKeys:
    #: `externalApps`: programs an image's file is handed to (its first argument; core/external_apps.py), in order.
    external_apps: list[ExternalApp] = setting("externalApps", external_apps_of, make=list)


def _app_of(value: Any, problems: list[str], index: int) -> Optional[ExternalApp]:
    if isinstance(value, str):
        value = {"path": value}
    if not is_record(value):
        problems.append(f"externalApps[{index}] はオブジェクトで指定")
        return None
    path, label = value.get("path"), value.get("label")
    if not isinstance(path, str) or not path.strip():
        problems.append(f"externalApps[{index}] に path（ソフトのファイルのパス）なし")
        return None
    if label is not None and not isinstance(label, str):
        problems.append(f"externalApps[{index}] の label は文字で指定")
        label = None
    path = path.strip()
    return ExternalApp((label or "").strip() or program_name(path), path)


def linked_apps(apps: Sequence[ExternalApp], labels: Iterable[str]) -> list[ExternalApp]:
    """The programs the images opened are handed to as well (「ENVI と連携」 ticked: `labels`), in the settings file's order."""
    ticked = set(labels)
    return [a for a in apps if a.label in ticked]


def program_name(path: str) -> str:
    """A program's name from its path, when the settings file gives it no label: its file name without .exe・.app."""
    name = re.split(r"[\\/]", path.rstrip("\\/"))[-1]
    return re.sub(r"\.(exe|app|bat|cmd)$", "", name, flags=re.IGNORECASE) or path


def command(program: str, file: str, platform: str = sys.platform) -> list[str]:
    """
    What is run: the program with the file as its first argument (on a Mac, an application bundle `….app` is
    opened by `open -a`). The file's separators are the system's.
    """
    file = os.path.normpath(file)
    if platform == "darwin" and program.rstrip("/").lower().endswith(".app"):
        return ["open", "-a", program, file]
    return [program, file]


#: The environment variables that hold several paths (each one dropped by itself when it is QGIS's own).
PATH_LISTS = ("PATH", "PYTHONPATH")


def child_environment(environ: Mapping[str, str], roots: Iterable[str],
                      resolve: Optional[Callable[[str], str]] = None) -> dict[str, str]:
    """
    The environment the program gets: QGIS's own taken out, the rest as it is. QGIS (OSGeo4W) sets variables for
    itself that would steer another program to QGIS's Python, Qt and GDAL (PYTHONHOME, QT_PLUGIN_PATH, GDAL_DATA…):
    a variable whose value is in QGIS's folders (`roots`) is dropped, and so are those folders in PATH. `resolve`
    gives a path's long form too (Windows: `C:\\PROGRA~1\\QGIS33~1` is `C:\\Program Files\\QGIS 3.34`).
    """
    roots = [r for r in (_norm(r) for r in roots) if r]
    if not roots:
        return dict(environ)

    def qgis_own(path: str) -> bool:
        if inside(path, roots):
            return True
        if resolve is None or not _norm(path):
            return False
        try:
            return inside(resolve(path), roots)
        except (OSError, ValueError):
            return False

    out: dict[str, str] = {}
    for name, value in environ.items():
        if name.upper() in PATH_LISTS:
            kept = [p for p in value.split(os.pathsep) if p and not qgis_own(p)]
            if kept:
                out[name] = os.pathsep.join(kept)
            continue
        if any(qgis_own(p) for p in value.split(os.pathsep) if p):
            continue
        out[name] = value
    return out


def inside(path: str, roots: Sequence[str]) -> bool:
    """Whether a path is one of the folders `roots` (normalized: _norm) or below one."""
    p = _norm(path)
    return bool(p) and any(p == r or p.startswith(r.rstrip("/") + "/") for r in roots)


def _norm(path: str) -> str:
    """A path for comparing: absolute, `/` separators, case folded where the system ignores case."""
    if not path or not path.strip():
        return ""
    path = path.strip().strip('"')
    if not (os.path.isabs(path) or re.match(r"^[A-Za-z]:[\\/]", path) or path.startswith(("\\\\", "//"))):
        return ""
    p = os.path.normcase(os.path.normpath(path)).replace("\\", "/")
    return p.rstrip("/") or p
