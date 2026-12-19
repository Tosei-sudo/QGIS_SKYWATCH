"""
ブラウザ (core/browser.py, tsudo 2026-12-19): the web pages MIKAGE opens, in the browser chosen. With `chrome` (or a
browser's path) MIKAGE starts that browser itself with the address, on its own (nothing waits for it; a Chrome already
open takes it as a new tab), without QGIS's own environment variables (as 外部ソフトで開く). When it is not on this PC or
cannot start, the page opens in Windows' default browser and the message bar says so.

    open_url(QUrl("http://127.0.0.1:47632/…"))   # instead of QDesktopServices.openUrl

The person's choice is kept in this profile (`mikage/browser`: `default`・`chrome`; none: the settings file's). The
settings file's `browser` is given by features/platform.py each time MIKAGE reads it (use_config).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from typing import Mapping, Optional, Union

from qgis.core import Qgis, QgsMessageLog
from qgis.PyQt.QtCore import QUrl
from qgis.PyQt.QtGui import QDesktopServices

from ..core import browser
from ..core.external_apps import child_environment
from ..core.overviews import expand_folder
from .qsettings import pref, set_pref

LOG_TAG = "MIKAGE"
PREF = "browser"
#: The settings file's `browser` (use_config; `default` until a settings file is read).
_config = {"browser": browser.DEFAULT}
#: The browsers started and still running (held so Python does not warn of them; asked so the ended ones are let go).
_running: list = []


def _log(text: str, level=Qgis.MessageLevel.Info) -> None:
    QgsMessageLog.logMessage(f"ブラウザ: {text}", LOG_TAG, level, notifyUser=False)


def use_config(value: Optional[str]) -> None:
    """The settings file's `browser` (each time MIKAGE reads it)."""
    _config["browser"] = value or browser.DEFAULT


def config_choice() -> str:
    """The settings file's `browser`."""
    return _config["browser"]


def person_choice() -> str:
    """The person's 「ブラウザ」: `default`, `chrome`, or "" (as the settings file says)."""
    return browser.person_choice_of(pref(PREF))


def set_person_choice(name: str) -> None:
    if name not in (n for n, _ in browser.CHOICES):
        raise ValueError(name)
    set_pref(PREF, name)


def chosen() -> str:
    """The browser used now: the person's choice, else the settings file's."""
    return browser.chosen(person_choice(), config_choice())


def _registered_chrome() -> str:
    """Chrome's program as Windows' registry gives it (App Paths, the user's first, then the PC's), "" without."""
    try:
        import winreg
    except ImportError:
        return ""
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            value = winreg.QueryValue(hive, browser.CHROME_APP_PATH)
        except OSError:
            continue
        path = (value or "").strip().strip('"')
        if path and os.path.isfile(path):
            return path
    return ""


def find_chrome(platform: str = sys.platform, environ: Optional[Mapping[str, str]] = None) -> str:
    """Google Chrome's program on this PC ("" when there is none)."""
    if platform == "win32":
        found = _registered_chrome()
        if found:
            return found
    for candidate in browser.chrome_candidates(platform, environ):
        if platform == "win32" and os.path.isfile(candidate):
            return candidate
        if platform == "darwin" and os.path.isdir(candidate):
            return candidate
        if platform not in ("win32", "darwin"):
            path = shutil.which(candidate)
            if path:
                return path
    return ""


def program_of(choice: str) -> str:
    """The program of a choice on this PC ("" for the default browser, and when it is not here)."""
    if not choice or choice == browser.DEFAULT:
        return ""
    if choice == browser.CHROME:
        return find_chrome()
    expanded = expand_folder(choice)
    program = os.path.normpath(expanded) if expanded else ""
    if program and (os.path.isfile(program) or (sys.platform == "darwin" and program.lower().endswith(".app") and os.path.isdir(program))):
        return program
    if program and not os.path.dirname(program):
        return shutil.which(program) or ""
    return ""


def _tell(text: str) -> None:
    """The message bar (when QGIS's window is there), and the log."""
    _log(text, Qgis.MessageLevel.Warning)
    try:
        from qgis.utils import iface
    except ImportError:
        return
    if iface is not None and hasattr(iface, "messageBar"):
        iface.messageBar().pushWarning("ブラウザ", text)


def _environment() -> dict:
    from .external_apps_io import qgis_roots

    return child_environment(os.environ, qgis_roots(), os.path.realpath if sys.platform == "win32" else None)


def launch(program: str, url: str) -> list[str]:
    """Starts the browser with the address, on its own. What was run. Raises OSError when it cannot start."""
    args = browser.command(program, url)
    kwargs: dict = dict(env=_environment(), cwd=os.path.dirname(program) or None, stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    _running[:] = [r for r in _running if r.poll() is None]
    _running.append(subprocess.Popen(args, **kwargs))  # noqa: S603 (a browser of this PC, a web page's address)
    return args


def open_url(url: Union[QUrl, str]) -> bool:
    """
    Opens an address: a web page (http・https, a local HTML file) in the browser chosen, anything else (mail, a folder,
    another file) as Windows opens it. Whether it opened.
    """
    qurl = url if isinstance(url, QUrl) else QUrl(url)
    text = bytes(qurl.toEncoded()).decode("ascii", "replace")
    choice = chosen()
    if choice != browser.DEFAULT and browser.is_web(text):
        label = browser.label_of(choice)
        program = program_of(choice)
        if program:
            try:
                args = launch(program, text)
            except OSError as error:
                _tell(f"{label} は起動不可。既定のブラウザで表示（{error}）")
            else:
                _log(f"{label} で開く: {args}")
                return True
        else:
            _tell(f"この PC に {label} なし。既定のブラウザで表示")
    return bool(QDesktopServices.openUrl(qurl))
