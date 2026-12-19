"""
ブラウザ (core/browser.py, tsudo 2026-12-19 「規定のブラウザがEDGEから変えられないんだけど、Chromeで開きたいんだよね
ダッシュボードとか」→「両方」): the settings file's `browser` for everybody, the person's choice over it.
"""
from mikage.core import browser
from mikage.core.config import parse_config


def read(value):
    problems = []
    return browser.browser_of(value, problems), problems


def test_the_settings_file_says_chrome_default_or_a_path():
    assert read(None) == ("default", [])
    assert read("chrome") == ("chrome", []) and read(" Chrome ") == ("chrome", [])
    assert read("DEFAULT") == ("default", [])
    path = r"%ProgramFiles%\Mozilla Firefox\firefox.exe"
    assert read(path) == (path, [])
    for wrong in ("", "  ", 3, True, ["chrome"], {"path": "x"}):
        value, problems = read(wrong)
        assert value == "default" and problems == ['browser は "chrome"・"default" かブラウザの実行ファイルのパスで指定']


def test_the_key_is_read_with_the_settings_file():
    config, problems = parse_config({"browser": "chrome"})
    assert config.browser == "chrome" and problems == []
    assert parse_config({})[0].browser == "default"
    wrong, problems = parse_config({"browser": 1})
    assert wrong.browser == "default" and any(p.startswith("browser は") for p in problems)


def test_the_persons_choice_goes_over_the_settings_files():
    assert browser.chosen("", "chrome") == "chrome"
    assert browser.chosen("default", "chrome") == "default"
    assert browser.chosen("chrome", "default") == "chrome"
    assert browser.chosen("", "") == "default"
    assert browser.chosen("", r"C:\b\firefox.exe") == r"C:\b\firefox.exe"
    # Anything else kept in the profile: as the settings file says.
    assert browser.person_choice_of("firefox") == "" and browser.person_choice_of(None) == ""
    assert [c for c, _ in browser.CHOICES] == ["", "default", "chrome"]


def test_what_the_screens_call_a_browser():
    assert browser.label_of("chrome") == "Google Chrome"
    assert browser.label_of("default") == browser.label_of("") == "既定のブラウザ"
    assert browser.label_of(r"%ProgramFiles%\Mozilla Firefox\firefox.exe") == "firefox"
    assert browser.label_of("/Applications/Firefox.app") == "Firefox"


def test_only_web_pages_go_to_the_browser_chosen():
    for web in ("http://127.0.0.1:47632/abc/#dashboard/D1", "HTTPS://example.com/x", "file:///C:/MIKAGE/help/index.html#first",
                "file:///home/a/help/page.HTM?x=1"):
        assert browser.is_web(web), web
    # Mail, folders, other files and other schemes: as Windows opens them.
    for other in ("mailto:a@example.com", "file:///C:/data", "file:///C:/data/a.tif", "javascript:alert(1)", "", "  ",
                  "-–headless", "ftp://example.com/a.html", r"\\server\share\a.html"):
        assert not browser.is_web(other), other


def test_where_chrome_is_looked_for():
    environ = {"ProgramFiles": r"C:\Program Files", "ProgramW6432": r"C:\Program Files", "ProgramFiles(x86)": r"C:\Program Files (x86)",
               "LOCALAPPDATA": r"C:\Users\a\AppData\Local"}
    assert browser.chrome_candidates("win32", environ) == [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Users\a\AppData\Local\Google\Chrome\Application\chrome.exe",
    ]
    assert browser.chrome_candidates("win32", {}) == []
    assert browser.chrome_candidates("darwin", {"HOME": "/Users/a"}) == ["/Applications/Google Chrome.app",
                                                                          "/Users/a/Applications/Google Chrome.app"]
    assert browser.chrome_candidates("linux", {})[0] == "google-chrome"


def test_the_command():
    url = "http://127.0.0.1:47632/abc/#dashboard/D1"
    exe = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    assert browser.command(exe, url, "win32") == [exe, url]
    assert browser.command("/Applications/Google Chrome.app", url, "darwin") == ["open", "-a", "/Applications/Google Chrome.app", url]
    assert browser.command("/usr/bin/google-chrome", url, "linux") == ["/usr/bin/google-chrome", url]
