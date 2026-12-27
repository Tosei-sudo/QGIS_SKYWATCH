"""
ブラウザ (tsudo 2026-12-19: 「規定のブラウザがEDGEから変えられないんだけど、Chromeで開きたいんだよねダッシュボードとか。
こっちから無理やりChrome立ち上げにできない？」; card 「どこで選べるようにする？」 → 「両方」).

The web pages MIKAGE opens (統合データ分析・ダッシュボード・新着画像, the help's 「ブラウザで開く」 and its links, the links of
参考情報 and 分類体系) open in the browser chosen, MIKAGE starting it itself instead of asking Windows for its default one:
the settings file's `browser` for everybody, the person's 「ブラウザ」 (担当と個人設定) over it.

    "browser": "chrome"

- `"default"` (or no key): Windows' default browser, as before.
- `"chrome"`: Google Chrome, looked for on this PC (qgis_io/browser_io.find_chrome); the default browser when there is none.
- a path: that browser's program (`%ProgramFiles%` and `~` filled in, a bare name like `firefox.exe` looked for on PATH).

Mail (mailto:) and folders are still opened by Windows. This module reads the key and the person's choice and makes the
command; qgis_io/browser_io.py starts the browser.
"""
from __future__ import annotations

import ntpath
import os
import sys
from typing import Any, Mapping, Optional

from .external_apps import program_name
from .setting import setting

#: Windows' default browser (as before), and Google Chrome looked for on this PC.
DEFAULT = "default"
CHROME = "chrome"
#: The person's choices (担当と個人設定 「ブラウザ」), in the order shown: "" = as the settings file says.
CHOICES = (("", "設定ファイルのとおり"), (DEFAULT, "既定のブラウザ"), (CHROME, "Google Chrome"))
#: Chrome's own (per user or for the PC) under Windows' 「App Paths」 in the registry.
CHROME_APP_PATH = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"


def browser_of(value: Any, problems: list[str]) -> str:
    """`browser`: `default`, `chrome` or a browser program's path (as written)."""
    if value is None:
        return DEFAULT
    if isinstance(value, str) and value.strip():
        text = value.strip()
        return text.lower() if text.lower() in (DEFAULT, CHROME) else text
    problems.append('browser は "chrome"・"default" かブラウザの実行ファイルのパスで指定')
    return DEFAULT


class BrowserKeys:
    #: `browser`: the browser MIKAGE opens web pages in (core/browser.py): `default` (Windows' default browser), `chrome`
    #: or a browser program's path; the person's 「ブラウザ」 (担当と個人設定) over it.
    browser: str = setting("browser", browser_of, DEFAULT)


def person_choice_of(text: Optional[str]) -> str:
    """The person's choice as kept (anything else: "", the settings file's)."""
    return text if text in (DEFAULT, CHROME) else ""


def chosen(person: str, config: str) -> str:
    """The browser used: the person's own choice, else the settings file's (`default` when it has none)."""
    return person_choice_of(person) or (config or DEFAULT)


def label_of(choice: str) -> str:
    """What the screens call a browser: 「Google Chrome」, 「既定のブラウザ」 or a program's name (its file name)."""
    if choice == CHROME:
        return "Google Chrome"
    if not choice or choice == DEFAULT:
        return "既定のブラウザ"
    return program_name(choice)


def is_web(url: str) -> bool:
    """
    Whether an address is a web page the browser chosen opens: http・https, and a local HTML file (the help's
    「ブラウザで開く」). Mail, folders and other files are opened by Windows as before.
    """
    lowered = (url or "").strip().lower()
    if lowered.startswith(("http://", "https://")):
        return True
    if lowered.startswith("file:"):
        path = lowered.split("#", 1)[0].split("?", 1)[0]
        return path.endswith((".html", ".htm"))
    return False


def chrome_candidates(platform: str = sys.platform, environ: Optional[Mapping[str, str]] = None) -> list[str]:
    """
    Where Google Chrome is put when the registry does not say (Windows: for the PC in Program Files, for one user in
    LOCALAPPDATA; a Mac: Applications), in the order looked at; elsewhere its program names, looked for on PATH.
    """
    environ = os.environ if environ is None else environ
    if platform == "win32":
        bases = [environ.get(n, "") for n in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)", "LOCALAPPDATA")]
        found: list[str] = []
        for base in bases:
            path = ntpath.join(base, "Google", "Chrome", "Application", "chrome.exe") if base else ""
            if path and path.lower() not in (f.lower() for f in found):
                found.append(path)
        return found
    if platform == "darwin":
        home = environ.get("HOME", "")
        return ["/Applications/Google Chrome.app"] + ([f"{home}/Applications/Google Chrome.app"] if home else [])
    return ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser"]


def command(program: str, url: str, platform: str = sys.platform) -> list[str]:
    """What is run: the browser with the address (on a Mac, an application bundle `….app` is opened by `open -a`)."""
    if platform == "darwin" and program.rstrip("/").lower().endswith(".app"):
        return ["open", "-a", program, url]
    return [program, url]
