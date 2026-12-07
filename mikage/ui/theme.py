"""
画面の見た目「標準」「スマート」 (tsudo 2026-12-07 「UIを、機能は変えずにモダンなかっこいい感じに」,
2026-12-08 「もうちょい映える感じ」→「設定から今のやつとこれを切り替えられるように」「標準/スマートにしようか」).

The person chooses in 「担当と個人設定…」 (`set_look`, kept per user and PC); 標準 is the default.

* 標準 (STANDARD): the plugin's screens exactly as before; nothing here changes them.
* スマート (SMART): one style sheet for the plugin's own docks and windows, never for QGIS's: each
  dock's title bar in navy with a stripe of its area's colour (画像 pink, 撮像 sky, 観測記録 violet, 分析
  amber, as the toolbar icons), a cool grey canvas with the lists, fields and groups on it as white
  cards, tabs as pills, states as badges, the screens' own coloured notes in the colours of their role
  (`tint`). It follows QGIS's dark themes (「Night Mapping」「Blend of Gray」, or a dark system palette).

Flat colours only (no gradients, shadows, see-through or moving parts): drawn by the CPU in a virtual
desktop without a GPU, and sent cheaply over its connection. Sizes, order and words stay; the fonts are
QGIS's.

How the screens use it: each dock's title bar and body (ui/docks.py), each dialog (ui/fit.py `fit_text`)
and each page in the map area (ui/central_views.py) is a root (`apply`, `apply_dock`); a colour a screen
sets on one of its widgets is set with `tint(widget, css)` instead of `setStyleSheet` (as written, in
標準); the much used buttons keep ui/emphasis.py. A switch (`set_look`) redraws every one at once.
"""
from __future__ import annotations

import colorsys
import os
import re
from typing import Optional

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QPalette
from qgis.PyQt.QtWidgets import QApplication, QWidget

from ..qgis_io import qsettings

STANDARD = "standard"
SMART = "smart"
#: The looks offered, as named in 「担当と個人設定…」.
LOOKS = ((STANDARD, "標準"), (SMART, "スマート"))
#: The person's look, under the plugin's keys (qgis_io/qsettings.py).
KEY = "look"

#: The properties the plugin's widgets carry. A root (`apply`): "body", "window" or "dock", its area's colour and its own
#: style sheet (set before it was made a root). A widget coloured by `tint`: the style sheet as written, and as a badge.
MARK = "mikageLook"
AREA = "mikageLookArea"
OWN = "mikageLookOwn"
TINT = "mikageTint"
BADGE = "mikageTintBadge"

TOKENS = {
    "light": {
        "text": "#152033", "muted": "#5a6578", "line": "#cdd5df", "divider": "#e3e8ef",
        "canvas": "#e9eef5",       # ドックの下地（カードの下）
        "card": "#ffffff",         # 一覧・まとまり・入力欄
        "raised": "#f6f8fb",       # 使えない欄
        "hover": "#e8eef6", "pressed": "#dbe4ef", "hover_line": "#9fb0c4",
        "title": "#0f1e3d",        # ドックの見出しの帯・選んだタブ
        "title_text": "#ffffff", "title_hover": "#22335a",
        "heading": "#0f1e3d",      # まとまりの見出し
        "accent": "#2563eb", "accent_text": "#1d4ed8",
        "selection": "#cfe0ff",
        "disabled": "#8c96a3", "scroll": "#b9c3cf", "scroll_hover": "#8e9aa8",
        "tab_text": "#3b4a5e", "tab_hover": "#dde5ef",
        # The roles of the screens' own colours (`tint`): a note's text, and the pale strip behind one.
        "red": "#b91c1c", "orange": "#b45309", "green": "#15803d", "blue": "#1d4ed8", "violet": "#6d28d9",
        "red_fill": "#fee2e2", "orange_fill": "#fef3c7", "green_fill": "#dcfce7", "blue_fill": "#dbeafe",
        "violet_fill": "#ede9fe", "grey_fill": "#eef1f5",
    },
    "dark": {
        "text": "#e7ebf1", "muted": "#a3adbb", "line": "#3d4757", "divider": "#2c3441",
        "canvas": "#161b24", "card": "#1f2632", "raised": "#273040",
        "hover": "#2f394b", "pressed": "#3a465b", "hover_line": "#56627a",
        "title": "#0a1020", "title_text": "#ffffff", "title_hover": "#1c2742",
        "heading": "#ffffff",
        "accent": "#3b82f6", "accent_text": "#8db4ff",
        "selection": "#1d3a70",
        "disabled": "#6c7686", "scroll": "#3d4757", "scroll_hover": "#56627a",
        "tab_text": "#b7c1cf", "tab_hover": "#2a3445",
        "red": "#f87171", "orange": "#fbbf24", "green": "#4ade80", "blue": "#8db4ff", "violet": "#c4b5fd",
        "red_fill": "#3f1d24", "orange_fill": "#3a2c12", "green_fill": "#16301f", "blue_fill": "#172a4d",
        "violet_fill": "#2a2247", "grey_fill": "#262e3b",
    },
}

#: Each dock's area (its toolbar icon's colour): the stripe at the left of its title bar and at the top of its groups.
AREAS = {
    "#ec4899": ("SatObsImageCatalog", "SatObsNotices", "SatObsInterests", "SatObsEnhance", "SatObsShadowHeight", "SatObsSpectral",
                "SatObsSarSim"),
    "#38bdf8": ("SatObsImagingPlan", "SatObsSatellitePass", "SatObsSight", "SatObsRequests", "SatObsPlanFiles", "SatObsSchedule",
                "SatObsPlaceSchedule", "SatObsCloud"),
    "#a78bfa": ("SatObsObservations", "SatObsTaxonomy", "SatObsMoving", "SatObsAiResults", "SatObsEvents", "SatObsReferences",
                "SatObsBuildings", "SatObsOrganizations"),
    "#fbbf24": ("SatObsDashboard", "SatObsAnalysis", "SatObsDataChat"),
}
#: The stripe of a dock of no area (one added later).
OTHER_AREA = "#94a3b8"
#: QGIS's own UI themes that are dark (設定 → オプション → 一般 → UI テーマ).
DARK_THEMES = ("Night Mapping", "Blend of Gray")
#: The folder of the small pictures of スマート (arrows, the title bar's buttons), made when first used: in the plugin's
#: folder of the QGIS user profile (the plugin's own may not be writable), else in the temporary one.
PICTURES = "look"


# --- Which look ---------------------------------------------------------------------------------

def look() -> str:
    """The person's look (STANDARD unless SMART was chosen)."""
    return SMART if qsettings.pref(KEY, STANDARD) == SMART else STANDARD


def smart() -> bool:
    return look() == SMART


def set_look(name: str) -> None:
    """Keeps the person's look and redraws every dock and window of the plugin in it."""
    if name not in (STANDARD, SMART):
        raise ValueError(name)
    if name == look():
        return
    qsettings.set_pref(KEY, name)
    refresh()


def is_dark() -> bool:
    """QGIS draws in a dark theme: one of its dark UI themes, or a dark window colour (the system's)."""
    try:
        from qgis.core import QgsSettings
        if str(QgsSettings().value("UI/UITheme", "default")) in DARK_THEMES:
            return True
    except Exception:  # noqa: BLE001 (no QGIS settings: the palette alone)
        pass
    app = QApplication.instance()
    if app is None:
        return False
    return app.palette().color(QPalette.ColorRole.Window).lightness() < 128


def tokens() -> dict:
    """The colours of スマート now (light, or dark when QGIS is)."""
    return TOKENS["dark" if is_dark() else "light"]


# --- The style sheets of スマート -----------------------------------------------------------------

_SHAPES = {
    "down": '<path d="M3 5.5l4 4 4-4" fill="none" stroke="{c}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>',
    "up": '<path d="M3 8.5l4-4 4 4" fill="none" stroke="{c}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>',
    "close": '<path d="M4 4l6 6M10 4l-6 6" fill="none" stroke="{c}" stroke-width="1.6" stroke-linecap="round"/>',
    "float": '<rect x="2.5" y="4.5" width="7" height="7" rx="1.2" fill="none" stroke="{c}" stroke-width="1.4"/>'
             '<path d="M5 4.5V2.5h6.5V9h-2" fill="none" stroke="{c}" stroke-width="1.2"/>',
}


def picture(name: str, colour: str) -> str:
    """The path of a small picture (`_SHAPES`) in `colour`, for a style sheet (made once)."""
    import tempfile

    for folder in (qsettings.profile_folder(PICTURES), os.path.join(tempfile.gettempdir(), "mikage-look")):
        path = os.path.join(folder, f"{name}-{colour.lstrip('#')}.svg")
        if os.path.exists(path):
            return path.replace("\\", "/")
        try:
            os.makedirs(folder, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write('<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 14 14">'
                        + _SHAPES[name].format(c=colour) + "</svg>")
            return path.replace("\\", "/")
        except OSError:  # a folder that can't be written: the next one
            continue
    return ""


def area_of(object_name: str) -> str:
    """A dock's area colour, by its object name."""
    for colour, names in AREAS.items():
        if object_name in names:
            return colour
    return OTHER_AREA


def dock_sheet(area: str, t: Optional[dict] = None) -> str:
    """
    A dock's title bar: navy, its title in white bold after a stripe of its area's colour. Its two buttons
    where they are put here (QGIS's 「Night Mapping」 aligns them both at the right end, one over the other).
    """
    t = t or tokens()
    close, float_ = picture("close", t["title_text"]), picture("float", t["title_text"])
    return f"""
QDockWidget {{ color: {t['title_text']}; font-weight: 600; titlebar-close-icon: url("{close}"); titlebar-normal-icon: url("{float_}"); }}
QDockWidget::title {{ background: {t['title']}; border-left: 5px solid {area or OTHER_AREA}; padding: 6px 8px; text-align: left; }}
QDockWidget::close-button, QDockWidget::float-button {{ background: transparent; border: none; padding: 1px; icon-size: 12px;
  subcontrol-origin: padding; subcontrol-position: right center; }}
QDockWidget::close-button {{ right: 4px; }}
QDockWidget::float-button {{ right: 22px; }}
QDockWidget::close-button:hover, QDockWidget::float-button:hover {{ background: {t['title_hover']}; border-radius: 3px; }}
"""


def style_sheet(area: str = "", t: Optional[dict] = None) -> str:
    """What is in a dock or a window: the canvas, cards, fields, buttons, tabs, lists, groups and scroll bars."""
    t = t or tokens()
    down, up = picture("down", t["muted"]), picture("up", t["muted"])
    group_top = f"QGroupBox {{ border-top: 3px solid {area}; }}\n" if area else ""
    return f"""
QWidget[{MARK}="body"], QDialog {{ background: {t['canvas']}; }}
QScrollArea {{ background: transparent; }}
QScrollArea > QWidget#qt_scrollarea_viewport {{ background: transparent; }}
QScrollArea > QWidget#qt_scrollarea_viewport > QWidget {{ background: transparent; }}
QScrollArea > QWidget#qt_scrollarea_viewport > QWidget[{MARK}="body"] {{ background: {t['canvas']}; }}
QLabel, QCheckBox, QRadioButton {{ color: {t['text']}; }}
QLabel:disabled, QCheckBox:disabled, QRadioButton:disabled {{ color: {t['disabled']}; }}

QLineEdit, QComboBox, QAbstractSpinBox, QPlainTextEdit, QTextEdit {{
  background: {t['card']}; color: {t['text']}; border: 1px solid {t['line']}; border-radius: 6px;
  padding: 2px 6px; selection-background-color: {t['accent']}; selection-color: #ffffff;
}}
QPlainTextEdit, QTextEdit {{ padding: 2px; }}
QLineEdit:hover, QComboBox:hover, QAbstractSpinBox:hover {{ border-color: {t['hover_line']}; }}
QLineEdit:focus, QComboBox:focus, QAbstractSpinBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{ border-color: {t['accent']}; }}
QLineEdit:disabled, QComboBox:disabled, QAbstractSpinBox:disabled {{ background: {t['raised']}; color: {t['disabled']}; }}
QComboBox {{ padding-right: 20px; }}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; width: 20px; border: none; }}
QComboBox::down-arrow {{ image: url("{down}"); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {t['card']}; color: {t['text']}; selection-background-color: {t['selection']};
  selection-color: {t['text']}; border: 1px solid {t['line']}; }}
QAbstractSpinBox {{ padding-right: 16px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ subcontrol-origin: border; width: 16px; border: none; background: transparent; }}
QAbstractSpinBox::up-button {{ subcontrol-position: top right; }}
QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; }}
QAbstractSpinBox::up-arrow {{ image: url("{up}"); width: 10px; height: 10px; }}
QAbstractSpinBox::down-arrow {{ image: url("{down}"); width: 10px; height: 10px; }}
QDateTimeEdit[calendarPopup="true"] {{ padding-left: 4px; padding-right: 18px; }}
QDateTimeEdit::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; width: 18px; border: none; }}
QDateTimeEdit::down-arrow {{ image: url("{down}"); width: 10px; height: 10px; }}

QPushButton, QToolButton {{
  background: {t['card']}; color: {t['text']}; border: 1px solid {t['line']}; border-radius: 6px; padding: 2px 10px;
}}
QToolButton {{ padding: 2px 6px; }}
QPushButton:hover, QToolButton:hover {{ background: {t['hover']}; border-color: {t['hover_line']}; }}
QPushButton:pressed, QToolButton:pressed, QPushButton:checked, QToolButton:checked {{ background: {t['pressed']}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {t['disabled']}; background: {t['raised']}; border-color: {t['divider']}; }}
QPushButton:focus, QToolButton:focus {{ border-color: {t['accent']}; }}
QToolButton[popupMode="1"], QToolButton[popupMode="2"] {{ padding-right: 16px; }}
QToolButton[autoRaise="true"], QPushButton:flat {{ background: transparent; border: none; padding: 2px 4px; }}
QToolButton[autoRaise="true"]:hover, QPushButton:flat:hover {{ background: {t['hover']}; }}
QgsGroupBoxCollapseButton, QgsGroupBoxCollapseButton[autoRaise="true"], QgsGroupBoxCollapseButton[autoRaise="false"] {{
  background: transparent; border: none; padding: 0; }}
QToolButton::menu-button {{ border: none; border-left: 1px solid {t['line']}; width: 14px; }}
QToolButton::menu-indicator, QPushButton::menu-indicator {{ image: url("{down}"); width: 10px; height: 10px;
  subcontrol-origin: padding; subcontrol-position: center right; right: 3px; }}
QToolButton::menu-arrow {{ image: url("{down}"); width: 10px; height: 10px; }}

QTabWidget::pane {{ border: none; }}
QTabBar {{ qproperty-drawBase: 0; }}
QTabBar::tab {{ background: transparent; color: {t['tab_text']}; border: 1px solid transparent; border-radius: 11px;
  padding: 3px 14px; margin: 1px 4px 5px 0; }}
QTabBar::tab:hover {{ background: {t['tab_hover']}; }}
QTabBar::tab:selected {{ background: {t['title']}; border-color: {t['title']}; color: #ffffff; }}
QTabBar::tab:disabled {{ color: {t['disabled']}; }}

QTableView, QTreeView, QListView, QTableWidget, QTreeWidget, QListWidget {{
  background: {t['card']}; color: {t['text']}; border: 1px solid {t['divider']}; border-radius: 8px;
  gridline-color: {t['divider']}; selection-background-color: {t['selection']}; selection-color: {t['text']};
  alternate-background-color: {t['raised']};
}}
QHeaderView {{ background: transparent; border: none; }}
QHeaderView::section {{ background: {t['card']}; color: {t['muted']}; border: none; border-bottom: 2px solid {t['divider']};
  padding: 5px 6px; font-weight: 700; }}
QHeaderView::section:hover {{ color: {t['text']}; }}
QTableCornerButton::section {{ background: {t['card']}; border: none; border-bottom: 2px solid {t['divider']}; }}

QGroupBox {{ color: {t['heading']}; font-weight: 700; background: {t['card']}; border: 1px solid {t['divider']};
  border-radius: 8px; margin-top: 1.5em; padding: 6px 4px 4px 4px; }}
{group_top}QGroupBox::title {{ subcontrol-origin: margin; subcontrol-position: top left; left: 4px; padding: 0 2px; }}
QgsCollapsibleGroupBoxBasic {{ color: {t['text']}; background: transparent; border: none; border-radius: 0; margin-top: 1.3em;
  padding: 2px 0 0 0; }}
QgsCollapsibleGroupBoxBasic::title {{ subcontrol-origin: margin; subcontrol-position: top left; left: 0; margin-left: 20px; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {t['scroll']}; border-radius: 4px; min-height: 24px; margin: 1px; }}
QScrollBar::handle:horizontal {{ background: {t['scroll']}; border-radius: 4px; min-width: 24px; margin: 1px; }}
QScrollBar::handle:hover {{ background: {t['scroll_hover']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; border: none; background: none; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
"""


# --- Roots: the docks and windows that take the look -----------------------------------------------

def apply(widget: QWidget, body: bool = False, area: str = "") -> QWidget:
    """
    `widget` (a dock's body, a page, a dialog) and all in it drawn in the person's look; `body`: its
    background too (a window has its own); `area`: the colour of its groups' tops. Its own style sheet
    (set before) is kept, after the look's. Returns it.
    """
    if widget.property(MARK) is None:
        widget.setProperty(OWN, widget.styleSheet() or "")
    widget.setProperty(MARK, "body" if body else "window")
    widget.setProperty(AREA, area)
    _draw_root(widget)
    return widget


def apply_dock(dock: QWidget) -> QWidget:
    """A dock's title bar in the person's look, its area by its object name (its body: `apply`). Returns it."""
    if dock.property(MARK) is None:
        dock.setProperty(OWN, dock.styleSheet() or "")
    dock.setProperty(MARK, "dock")
    dock.setProperty(AREA, area_of(dock.objectName()))
    _draw_root(dock)
    return dock


def _draw_root(widget: QWidget) -> None:
    own = widget.property(OWN) or ""
    sheet = own
    if smart():
        area = widget.property(AREA) or ""
        sheet = (dock_sheet(area) if widget.property(MARK) == "dock" else style_sheet(area)) + own
        if widget.property(MARK) == "body":  # a plain QWidget draws a background only so
            widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    if widget.styleSheet() != sheet:
        widget.setStyleSheet(sheet)


# --- The colours a screen sets itself -----------------------------------------------------------------

_HEX = r"#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b"
_COLOUR = re.compile(rf"{_HEX}|\b(?:white|black)\b")
_NAMED = {"white": "#ffffff", "black": "#000000"}
_DECLARATION = re.compile(r"(?P<name>[a-z-]+)\s*:\s*(?P<value>[^;{}]+)")
_BLOCK = re.compile(r"\{([^{}]*)\}")
#: Below this chroma (the most of red, green, blue less the least) a colour is a grey.
GREY_CHROMA = 0.15
#: From this lightness a background is a pale strip (behind a note), not a coloured button.
PALE = 0.85


def _rgb(colour: str) -> tuple:
    h = _NAMED.get(colour, colour).lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def _role(colour: str, grey_chroma: float = GREY_CHROMA) -> str:
    """A colour's role by its hue: grey, red, orange, green, blue, violet."""
    r, g, b = _rgb(colour)
    if max(r, g, b) - min(r, g, b) < grey_chroma:
        return "grey"
    degrees = colorsys.rgb_to_hls(r, g, b)[0] * 360
    if degrees < 15 or degrees >= 340:
        return "red"
    if degrees < 70:
        return "orange"
    if degrees < 170:
        return "green"
    if degrees < 255:
        return "blue"
    return "violet"


def role_colour(colour: str, use: str, t: Optional[dict] = None) -> str:
    """
    The colour of スマート for a colour a screen wrote, by its role (`use`: "text", "fill", "line"):
    a note's text in its role's colour, a pale strip in its role's pale colour, a grey line in the
    line's colour. A strong fill (a coloured button or mark) and a coloured line stay as written.
    """
    t = t or tokens()
    light = colorsys.rgb_to_hls(*_rgb(colour))[1]
    if use == "text":
        role = _role(colour)
        if role != "grey":
            return t[role]
        if light >= 0.9:  # white text: on a strong fill
            return colour
        return t["text"] if light < 0.3 else t["muted"]
    if use == "fill":
        if light < PALE:
            return colour
        if _rgb(colour) == (1.0, 1.0, 1.0):
            return t["card"]
        role = _role(colour, 0.06)
        return t[f"{role}_fill"]
    return t["line"] if _role(colour, 0.06) == "grey" and light >= 0.6 else colour


def _smart_block(text: str, t: dict) -> str:
    """One rule's declarations in スマート; all as written when it fills with a strong colour (white text on it…)."""
    for m in _DECLARATION.finditer(text):
        if m.group("name") in ("background", "background-color"):
            for found in _COLOUR.finditer(m.group("value")):
                if colorsys.rgb_to_hls(*_rgb(found.group(0)))[1] < PALE:
                    return text

    def declaration(m: re.Match) -> str:
        name = m.group("name")
        use = "text" if name == "color" else "fill" if name in ("background", "background-color") else "line"
        value = _COLOUR.sub(lambda c: role_colour(c.group(0), use, t), m.group("value"))
        return f"{name}: {value}"

    return _DECLARATION.sub(declaration, text)


def smart_css(css: str, t: Optional[dict] = None) -> str:
    """A screen's style sheet with its colours by their role (スマート)."""
    if not css or not _COLOUR.search(css):
        return css
    t = t or tokens()
    if "{" in css:
        return _BLOCK.sub(lambda m: "{" + _smart_block(m.group(1), t) + "}", css)
    return _smart_block(css, t)


def _mix(colour: str, into: str, share: float) -> str:
    a, b = _rgb(colour), _rgb(into)
    return "#" + "".join(f"{round((x * share + y * (1 - share)) * 255):02x}" for x, y in zip(a, b))


def badge_css(css: str, t: Optional[dict] = None) -> str:
    """A label's colour (「color: #2e7d32;」) as a badge: its colour on a pale tint of it, rounded (スマート)."""
    found = re.search(rf"(?<![-\w])color:\s*({_HEX})", css or "")
    if not found:
        return smart_css(css, t)
    colour = found.group(1)
    if is_dark():
        fill, text = _mix(colour, (t or tokens())["canvas"], 0.28), _mix(colour, "#ffffff", 0.55)
    else:
        fill, text = _mix(colour, "#ffffff", 0.14), _mix(colour, "#000000", 0.85)
    return f"QLabel {{ color: {text}; background: {fill}; border-radius: 9px; padding: 1px 9px; font-weight: bold; }}"


def tint(widget: QWidget, css: str, badge: bool = False) -> QWidget:
    """
    `widget.setStyleSheet(css)` for a colour a screen sets on one of its widgets (a note in red, a state
    in green…): as written in 標準; in スマート its colours by their role, and with `badge` (a label of a
    state) a rounded badge. Kept on the widget, so that a switch of the look redraws it. Returns it.
    """
    css = css or ""
    widget.setProperty(TINT, css)
    widget.setProperty(BADGE, bool(badge))
    widget.setStyleSheet(_tinted(css, badge))
    return widget


def written(widget: QWidget) -> str:
    """A widget's style sheet as the screen wrote it (before `tint` coloured it for スマート)."""
    css = widget.property(TINT)
    return widget.styleSheet() if css is None else css


def _tinted(css: str, badge: bool) -> str:
    if not css or not smart():
        return css
    return badge_css(css) if badge else smart_css(css)


# --- Switching ------------------------------------------------------------------------------------------

def refresh() -> int:
    """Every dock, window and coloured widget of the plugin redrawn in the person's look; returns how many."""
    from qgis.PyQt.QtWidgets import QAbstractButton

    from .emphasis import emphasize, level_of

    app = QApplication.instance()
    if app is None:
        return 0
    done = 0
    widgets = app.allWidgets()
    for widget in widgets:
        try:
            if widget.property(MARK) is not None:
                _draw_root(widget)
                done += 1
        except RuntimeError:  # deleted meanwhile
            continue
    for widget in widgets:
        try:
            css = widget.property(TINT)
            if css is not None:
                sheet = _tinted(css, bool(widget.property(BADGE)))
                if widget.styleSheet() != sheet:
                    widget.setStyleSheet(sheet)
                done += 1
            if isinstance(widget, QAbstractButton) and level_of(widget):
                emphasize(widget, level_of(widget))
                done += 1
        except RuntimeError:
            continue
    return done


def root_of(widget: Optional[QWidget]) -> Optional[QWidget]:
    """The root (`apply`, `apply_dock`) `widget` is in, if any."""
    while widget is not None:
        if widget.property(MARK) is not None:
            return widget
        widget = widget.parentWidget()
    return None
