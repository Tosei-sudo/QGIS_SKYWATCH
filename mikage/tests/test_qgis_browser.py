"""
ブラウザ (core/browser.py, qgis_io/browser_io.py; tsudo 2026-12-19 「規定のブラウザがEDGEから変えられないんだけど、Chromeで
開きたいんだよねダッシュボードとか。こっちから無理やりChrome立ち上げにできない？」→ card 「両方」): MIKAGE starts the browser
chosen itself (the settings file's `browser`, the person's 「ブラウザ」 over it). The browsers here are small scripts that
write down what they were given.
"""
import os
import stat

import pytest

pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.core import QgsSettings  # noqa: E402
from qgis.PyQt.QtCore import QUrl  # noqa: E402

from mikage.qgis_io import browser_io, external_apps_io  # noqa: E402
from mikage.tests.qgis_fakes import wait_for  # noqa: E402

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the stand-in browsers are shell scripts")


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    QgsSettings().remove("mikage/browser")
    browser_io.use_config("default")
    # No Chrome of this PC's: only the stand-ins on PATH.
    empty = tmp_path / "nothing"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    yield
    QgsSettings().remove("mikage/browser")
    browser_io.use_config("default")


@pytest.fixture
def system(monkeypatch):
    """What went to the system's default browser (QDesktopServices)."""
    sent = []
    monkeypatch.setattr(browser_io.QDesktopServices, "openUrl", lambda url: sent.append(url.toString()) or True)
    return sent


@pytest.fixture
def told(monkeypatch):
    out = []
    monkeypatch.setattr(browser_io, "_tell", out.append)
    return out


def stand_in(folder, name="google-chrome"):
    """A browser that writes down its arguments (and whether it got QGIS's own variable) in given.txt beside it."""
    folder.mkdir(exist_ok=True)
    path = folder / name
    # (PATH holds the stand-ins only: nothing but the shell's own commands.)
    out = folder / "given.txt"
    path.write_text(f'#!/bin/sh\nprintf \'%s|%s\\n\' "$*" "${{MIKAGE_TEST_QGIS:-none}}" >> "{out}"\n', encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def given(folder, n):
    out = folder / "given.txt"
    assert wait_for(lambda: out.exists() and len(out.read_text(encoding="utf-8").splitlines()) >= n)
    return out.read_text(encoding="utf-8").splitlines()


def test_the_default_browser_as_before(system, told):
    assert browser_io.chosen() == "default" and browser_io.person_choice() == ""
    assert browser_io.open_url("http://127.0.0.1:47632/dashboard/D1") is True
    assert system == ["http://127.0.0.1:47632/dashboard/D1"] and told == []


def test_chrome_started_by_mikage(tmp_path, monkeypatch, system, told):
    chrome = tmp_path / "chrome-bin"
    stand_in(chrome)
    monkeypatch.setenv("PATH", str(chrome))
    # QGIS's own environment is not handed on (here a variable in a folder taken as QGIS's).
    monkeypatch.setenv("MIKAGE_TEST_QGIS", str(tmp_path / "qgis" / "share"))
    monkeypatch.setattr(external_apps_io, "qgis_roots", lambda: [str(tmp_path / "qgis")])
    assert browser_io.find_chrome() == str(chrome / "google-chrome")
    browser_io.set_person_choice("chrome")
    url = QUrl("http://127.0.0.1:47632/abc/#dashboard/D1")
    assert browser_io.open_url(url) is True
    assert given(chrome, 1) == ["http://127.0.0.1:47632/abc/#dashboard/D1|none"]
    assert system == [] and told == []
    # A local HTML file (the help's 「ブラウザで開く」) too, its address encoded.
    page = tmp_path / "ヘルプ" / "index.html"
    page.parent.mkdir()
    page.write_text("<p>x</p>", encoding="utf-8")
    assert browser_io.open_url(QUrl.fromLocalFile(str(page))) is True
    assert given(chrome, 2)[1] == QUrl.fromLocalFile(str(page)).toEncoded().data().decode() + "|none"
    # Mail and folders: as Windows opens them.
    assert browser_io.open_url(QUrl("mailto:a@example.com")) is True
    assert browser_io.open_url(QUrl.fromLocalFile(str(tmp_path))) is True
    assert system == ["mailto:a@example.com", QUrl.fromLocalFile(str(tmp_path)).toString()]
    assert len(given(chrome, 2)) == 2


def test_no_chrome_here_opens_the_default_browser_and_says_so(system, told):
    browser_io.set_person_choice("chrome")
    assert browser_io.find_chrome() == ""
    assert browser_io.open_url("https://example.com/") is True
    assert system == ["https://example.com/"]
    assert told == ["この PC に Google Chrome なし。既定のブラウザで表示"]


def test_a_browser_that_cannot_start(tmp_path, monkeypatch, system, told):
    chrome = tmp_path / "chrome-bin"
    path = stand_in(chrome)
    monkeypatch.setenv("PATH", str(chrome))
    browser_io.set_person_choice("chrome")

    def fails(*_args, **_kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(browser_io.subprocess, "Popen", fails)
    assert browser_io.open_url("https://example.com/") is True
    assert system == ["https://example.com/"]
    assert told and told[0].startswith("Google Chrome は起動不可。既定のブラウザで表示（") and path.exists()


def test_the_settings_file_for_everybody_and_the_person_over_it(tmp_path, monkeypatch, system, told):
    chrome = tmp_path / "chrome-bin"
    stand_in(chrome)
    monkeypatch.setenv("PATH", str(chrome))
    # The settings file's `chrome`: everybody who has not chosen.
    browser_io.use_config("chrome")
    assert browser_io.chosen() == "chrome"
    browser_io.open_url("https://example.com/a")
    assert given(chrome, 1)[0].startswith("https://example.com/a|") and system == []
    # The person's 既定のブラウザ goes over it.
    browser_io.set_person_choice("default")
    assert browser_io.chosen() == "default"
    browser_io.open_url("https://example.com/b")
    assert system == ["https://example.com/b"]
    # 設定ファイルのとおり again.
    browser_io.set_person_choice("")
    assert browser_io.chosen() == "chrome"
    with pytest.raises(ValueError):
        browser_io.set_person_choice("firefox")
    # A browser's path in the settings file (environment variables filled in).
    other = tmp_path / "other-bin"
    stand_in(other, "mybrowser")
    monkeypatch.setenv("MIKAGE_TEST_BROWSER", str(other))
    browser_io.use_config("%MIKAGE_TEST_BROWSER%/mybrowser")
    browser_io.open_url("https://example.com/c")
    assert given(other, 1)[0].startswith("https://example.com/c|")
    browser_io.use_config(str(tmp_path / "nowhere" / "mybrowser"))
    browser_io.open_url("https://example.com/d")
    assert system[-1] == "https://example.com/d" and told == ["この PC に mybrowser なし。既定のブラウザで表示"]


def test_the_settings_file_is_read_into_it(tmp_path):
    """features/platform.py gives the settings file's `browser` each time MIKAGE reads it."""
    import json

    from mikage.qgis_io import settings
    from mikage.tests.test_qgis_first_setup import start

    plugin = start(fresh=False)
    try:
        path = tmp_path / "config.json"
        path.write_text(json.dumps({"browser": "chrome"}), encoding="utf-8")
        settings.set_config_source(str(path))
        plugin.context.reload()
        assert wait_for(lambda: browser_io.config_choice() == "chrome", ms=5000)
        path.write_text(json.dumps({}), encoding="utf-8")
        plugin.context.reload()
        assert wait_for(lambda: browser_io.config_choice() == "default", ms=5000)
    finally:
        plugin.unload()
        QgsSettings().remove("mikage/config_source")


def test_the_person_chooses_in_the_settings_page(tmp_path, monkeypatch):
    """担当と個人設定 「ブラウザ」: 設定ファイルのとおり (what it says), 既定のブラウザ, Google Chrome (whether this PC has it)."""
    from mikage.ui import first_setup
    from mikage.tests.test_qgis_first_setup import start

    import json

    from mikage.qgis_io import settings

    monkeypatch.setattr(first_setup, "ENABLED", True)
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"browser": "chrome"}), encoding="utf-8")
    plugin = start()
    try:
        settings.set_config_source(str(path))
        plugin.context.reload()
        assert wait_for(lambda: browser_io.config_choice() == "chrome", ms=5000)
        wait_for(lambda: plugin.setup_dialog is not None, ms=5000)
        page = plugin.setup_dialog
        assert [page.browser.itemText(i) for i in range(page.browser.count())] == [
            "設定ファイルのとおり（Google Chrome）", "既定のブラウザ", "Google Chrome（この PC になし）"]
        assert page.browser.currentData() == ""
        page.browser.setCurrentIndex(page.browser.findData("default"))
        page.accept()
        assert browser_io.person_choice() == "default" and browser_io.chosen() == "default"
        # With Chrome here, as it is; the choice shown again.
        chrome = tmp_path / "chrome-bin"
        stand_in(chrome)
        monkeypatch.setenv("PATH", str(chrome))
        page = plugin.open_first_setup()
        assert page.browser.itemText(2) == "Google Chrome" and page.browser.currentData() == "default"
        page.browser.setCurrentIndex(page.browser.findData("chrome"))
        page.accept()
        assert browser_io.person_choice() == "chrome"
    finally:
        plugin.unload()
        QgsSettings().remove("mikage/config_source")
