"""画面の見た目「標準」「スマート」 (ui/theme.py): 標準 is the screens as before, スマート reaches the plugin's only, a switch redraws them."""
import pathlib
import re

import pytest

qgis_core = pytest.importorskip("qgis.core")
from qgis.testing import start_app  # noqa: E402

APP = start_app()

from qgis.PyQt.QtWidgets import QAbstractButton, QDialog, QLabel, QPushButton, QToolButton, QVBoxLayout, QWidget  # noqa: E402

from mikage.qgis_io import qsettings  # noqa: E402
from mikage.tests.qgis_fakes import FakeIface  # noqa: E402
from mikage.ui import emphasis, theme  # noqa: E402
from mikage.ui.emphasis import LIGHT, STRONG, emphasize  # noqa: E402
from mikage.ui.fit import fit_text  # noqa: E402
from mikage.ui.theme import SMART, STANDARD  # noqa: E402

LIGHT_T, DARK_T = theme.TOKENS["light"], theme.TOKENS["dark"]


class Kept:
    """The person's look, in memory (QgsSettings are shared by the test processes, and the others are in 標準)."""

    def __init__(self):
        self.values = {}

    def pref(self, name, default=""):
        return self.values.get(name, default)

    def set_pref(self, name, value):
        self.values[name] = value

    profile_folder = staticmethod(qsettings.profile_folder)


@pytest.fixture(autouse=True)
def kept(monkeypatch):
    k = Kept()
    monkeypatch.setattr(theme, "qsettings", k)
    monkeypatch.setattr(theme, "is_dark", lambda: False)
    yield k
    k.values.clear()
    theme.refresh()  # the module's docks back to 標準


@pytest.fixture(scope="module")
def plugin():
    from mikage import classFactory

    plugin = classFactory(FakeIface())
    plugin.initGui()
    yield plugin
    plugin.unload()


def bodies(dock) -> list:
    return [w for w in dock.findChildren(QWidget) if w.property(theme.MARK) == "body"]


def test_light_and_dark_have_the_same_colours():
    assert set(LIGHT_T) == set(DARK_T)  # (試作 2: a key missing in dark stopped QGIS with an error box)
    assert all(re.fullmatch(r"#[0-9a-f]{6}", c) for t in (LIGHT_T, DARK_T) for c in t.values())


def test_standard_is_the_screens_as_before(plugin):
    assert theme.look() == STANDARD and [label for _, label in theme.LOOKS] == ["標準", "スマート"]
    for name, dock in plugin.docks.items():
        assert dock.property(theme.MARK) == "dock", name
        assert dock.styleSheet() == "", name
        assert len(bodies(dock)) == 1 and bodies(dock)[0].styleSheet() == "", name
    search = next(b for b in plugin.docks["SatObsImageCatalog"].findChildren(QAbstractButton) if b.text() == "検索")
    assert "border-radius: 3px" in search.styleSheet()


def test_smart_reaches_the_plugins_docks_only(plugin):
    window = plugin.iface.window
    before = (APP.styleSheet(), window.styleSheet(), plugin.iface.canvas.styleSheet())
    theme.set_look(SMART)
    assert theme.look() == SMART
    for name, dock in plugin.docks.items():
        area = theme.area_of(name)
        assert "QDockWidget::title" in dock.styleSheet() and f"border-left: 5px solid {area}" in dock.styleSheet(), name
        body = bodies(dock)[0].styleSheet()
        assert LIGHT_T["canvas"] in body and f"border-top: 3px solid {area}" in body, name
    # Each area its colour (as the toolbar icons): 画像・撮像・観測記録・分析.
    assert theme.area_of("SatObsImageCatalog") == "#ec4899" and theme.area_of("SatObsImagingPlan") == "#38bdf8"
    assert theme.area_of("SatObsObservations") == "#a78bfa" and theme.area_of("SatObsDashboard") == "#fbbf24"
    assert theme.area_of("SatObsSomethingNew") == theme.OTHER_AREA
    search = next(b for b in plugin.docks["SatObsImageCatalog"].findChildren(QAbstractButton) if b.text() == "検索")
    assert "border-radius: 6px" in search.styleSheet()
    # QGIS's own window, map and the application: as they were.
    assert (APP.styleSheet(), window.styleSheet(), plugin.iface.canvas.styleSheet()) == before
    theme.set_look(STANDARD)
    assert all(d.styleSheet() == "" and bodies(d)[0].styleSheet() == "" for d in plugin.docks.values())
    assert "border-radius: 3px" in search.styleSheet()


def test_a_switch_redraws_the_coloured_notes_and_buttons():
    page = QWidget()
    layout = QVBoxLayout(page)
    note = theme.tint(QLabel("保存できない"), "color: #b91c1c;")
    state = theme.tint(QLabel("分担: 自分が担当中"), "color: #2e7d32;", badge=True)
    strip = theme.tint(QLabel("送信待ち"), "QLabel { background: #fef3c7; color: #92400e; padding: 3px; }")
    button = emphasize(QPushButton("記録（Enter）"), STRONG)
    light = emphasize(QToolButton(), LIGHT)
    for w in (note, state, strip, button, light):
        layout.addWidget(w)
    as_written = [w.styleSheet() for w in (note, state, strip, button, light)]
    assert as_written[:3] == ["color: #b91c1c;", "color: #2e7d32;", "QLabel { background: #fef3c7; color: #92400e; padding: 3px; }"]
    assert theme.written(note) == "color: #b91c1c;"

    theme.set_look(SMART)
    assert note.styleSheet() == f"color: {LIGHT_T['red']};"
    assert "border-radius: 9px" in state.styleSheet() and "font-weight: bold" in state.styleSheet()  # a badge
    assert f"background: {LIGHT_T['orange_fill']}" in strip.styleSheet()
    assert "border-radius: 6px" in button.styleSheet() and "border-radius: 6px" in light.styleSheet()
    assert theme.written(note) == "color: #b91c1c;"
    # Set again while スマート: in スマート.
    theme.tint(note, "color: #6b7280;")
    assert note.styleSheet() == f"color: {LIGHT_T['muted']};"

    theme.set_look(STANDARD)
    assert note.styleSheet() == "color: #6b7280;"
    assert [w.styleSheet() for w in (state, strip, button, light)] == as_written[1:]
    page.deleteLater()


def test_a_dialog_takes_the_look_and_keeps_its_own_style():
    own = "QLabel#title { font-weight: bold; }"
    dialog = QDialog()
    dialog.setStyleSheet(own)
    fit_text(dialog)
    assert dialog.property(theme.MARK) == "window" and dialog.styleSheet() == own
    theme.set_look(SMART)
    assert dialog.styleSheet().startswith("\nQWidget[mikageLook=\"body\"], QDialog") and dialog.styleSheet().endswith(own)
    later = fit_text(QDialog())  # opened while スマート
    assert LIGHT_T["canvas"] in later.styleSheet()
    theme.set_look(STANDARD)
    assert dialog.styleSheet() == own and later.styleSheet() == ""
    dialog.deleteLater()
    later.deleteLater()


def test_the_colours_by_their_role():
    css = theme.smart_css
    # A note's text: its role's colour; greys: the text's or the muted one.
    assert css("color: #b45309;", LIGHT_T) == f"color: {LIGHT_T['orange']};"
    assert css("color: #b91c1c", DARK_T) == f"color: {DARK_T['red']}"
    assert css("color: #555;", DARK_T) == f"color: {DARK_T['muted']};"
    assert css("color: #333;", DARK_T) == f"color: {DARK_T['text']};"
    assert css("QLabel { color: #1565c0; }", DARK_T) == f"QLabel {{ color: {DARK_T['blue']}; }}"
    # A pale strip: its role's pale colour; a white one: a card; a grey line: the line's colour.
    assert css("background-color: #fef9c3;", DARK_T) == f"background-color: {DARK_T['orange_fill']};"
    assert css("QPushButton { background: white; color: #7a4b00; }", DARK_T) == \
        f"QPushButton {{ background: {DARK_T['card']}; color: {DARK_T['orange']}; }}"
    assert css("border: 1px solid #d0d7de;", DARK_T) == f"border: 1px solid {DARK_T['line']};"
    # A strong fill (a coloured button, a mark) with its white text: as written, also in dark.
    for strong in ("color:white; background:#2563eb; border-radius:3px;",
                   "QToolButton, QPushButton { background: #2e7d32; color: white; } QPushButton:disabled { background: #a5d6a7; }",
                   "border: none; background: #0f2233;"):
        assert css(strong, DARK_T) == strong
    # QGIS's palette and no colour: as written.
    for plain in ("color: palette(mid);", "QFrame { border: none; background: palette(mid); }", "font-weight: bold;", ""):
        assert css(plain, DARK_T) == plain


def test_a_dark_qgis(plugin, monkeypatch):
    monkeypatch.setattr(theme, "is_dark", lambda: True)
    theme.set_look(SMART)
    assert DARK_T["canvas"] in bodies(plugin.docks["SatObsObservations"])[0].styleSheet()
    # Every level of the much used buttons, plain and with a menu (試作 2: a missing colour stopped QGIS here).
    for level in emphasis.LEVELS:
        for kind in ("QPushButton", "QToolButton"):
            for menu in (False, True):
                assert DARK_T["disabled"] in emphasis.style_sheet(level, kind, menu=menu)
    assert DARK_T["card"] in emphasis.style_sheet(LIGHT, "QPushButton")
    # In 標準 a dark QGIS draws the plugin's screens as before.
    theme.set_look(STANDARD)
    assert emphasis.style_sheet(LIGHT, "QPushButton").startswith("QPushButton { background: #ffffff;")


def test_every_colour_a_screen_sets_goes_through_tint():
    """A colour set with setStyleSheet would not follow the look: theme.tint (as written in 標準)."""
    ui = pathlib.Path(theme.__file__).parent
    found = [f"{path.relative_to(ui)}:{n}" for path in sorted(ui.rglob("*.py")) if path.name not in ("theme.py", "emphasis.py")
             for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if ".setStyleSheet(" in line]
    assert found == []
