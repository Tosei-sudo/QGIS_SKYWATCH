"""
MIKAGE の見た目（試作 2, tsudo 2026-12-07 「UIを、機能は変えずにモダンなかっこいい感じに」→
2026-12-08 「もうちょい映える感じがいいらしい」）.

One style sheet for the plugin's own docks and windows, made from a few
colours (TOKENS), never for QGIS's: it is set on each dock (its title bar)
and its body, and on each of the plugin's dialogs, so it reaches only what
is in them. Flat colours only (no gradients, shadows, see-through or moving
parts): drawn by the CPU in a virtual desktop without a GPU, and sent cheaply
over its connection.

What makes it stand out (試作 2): the dock's title bar in navy with a stripe
of its area's colour (画像 pink, 撮像 sky, 観測記録 violet, 分析 amber, as the
toolbar icons), a cool grey canvas with the lists and groups on it as white
cards, tabs as pills (the chosen one navy), states as badges.

QGIS's dark themes (「Night Mapping」「Blend of Gray」) are followed: the
colours are chosen from QGIS's settings and palette, no setting of MIKAGE's.
"""
from __future__ import annotations

import os
import re

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QPalette
from qgis.PyQt.QtWidgets import QApplication, QWidget

TOKENS = {
    "light": {
        "text": "#152033", "muted": "#5a6578", "line": "#cdd5df", "divider": "#e3e8ef",
        "canvas": "#e9eef5",       # ドックの下地（カードの下）
        "card": "#ffffff",         # 一覧・まとまり・入力欄
        "raised": "#f6f8fb",       # 表の見出し・使えない欄
        "hover": "#e8eef6", "pressed": "#dbe4ef", "hover_line": "#9fb0c4",
        "title": "#0f1e3d",        # ドックの見出しの帯・選んだタブ
        "title_text": "#ffffff", "title_hover": "#22335a",
        "accent": "#2563eb", "accent_text": "#1d4ed8",
        "selection": "#cfe0ff",
        "disabled": "#8c96a3", "scroll": "#b9c3cf", "scroll_hover": "#8e9aa8",
        "tab_text": "#3b4a5e", "tab_hover": "#dde5ef", "heading": "#0f1e3d",
    },
    "dark": {
        "text": "#e7ebf1", "muted": "#a3adbb", "line": "#3d4757", "divider": "#2c3441",
        "canvas": "#161b24", "card": "#1f2632", "raised": "#273040",
        "hover": "#2f394b", "pressed": "#3a465b", "hover_line": "#56627a",
        "title": "#0a1020", "title_text": "#ffffff", "title_hover": "#1c2742",
        "accent": "#3b82f6", "accent_text": "#8db4ff",
        "selection": "#1d3a70",
        "disabled": "#6c7686", "scroll": "#3d4757", "scroll_hover": "#56627a",
        "tab_text": "#b7c1cf", "tab_hover": "#2a3445", "heading": "#ffffff",
    },
}

#: Each dock's area (its toolbar icon's colour): the stripe at the left of its title bar.
AREAS = {
    "#ec4899": ("SatObsImageCatalog", "SatObsNotices", "SatObsInterests", "SatObsEnhance", "SatObsShadowHeight", "SatObsSpectral",
                "SatObsSarSim"),
    "#38bdf8": ("SatObsImagingPlan", "SatObsSatellitePass", "SatObsSight", "SatObsRequests", "SatObsPlanFiles", "SatObsSchedule",
                "SatObsPlaceSchedule", "SatObsCloud"),
    "#a78bfa": ("SatObsObservations", "SatObsTaxonomy", "SatObsMoving", "SatObsAiResults", "SatObsEvents", "SatObsReferences",
                "SatObsBuildings", "SatObsOrganizations"),
    "#fbbf24": ("SatObsDashboard", "SatObsAnalysis", "SatObsDataChat"),
}
DARK_THEMES = ("Night Mapping", "Blend of Gray")
HERE = os.path.dirname(os.path.abspath(__file__))
ICONS = os.path.join(os.path.dirname(HERE), "resources", "theme")


def is_dark() -> bool:
    """QGIS draws in a dark theme: one of its dark UI themes, or a dark window colour (the system's)."""
    if os.environ.get("MIKAGE_LOOK_DARK") == "1":  # 試作: always dark, to show it
        return True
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
    return TOKENS["dark" if is_dark() else "light"]


_SHAPES = {
    "down": '<path d="M3 5.5l4 4 4-4" fill="none" stroke="{c}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>',
    "up": '<path d="M3 8.5l4-4 4 4" fill="none" stroke="{c}" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/>',
    "close": '<path d="M4 4l6 6M10 4l-6 6" fill="none" stroke="{c}" stroke-width="1.6" stroke-linecap="round"/>',
    "float": '<rect x="2.5" y="4.5" width="7" height="7" rx="1.2" fill="none" stroke="{c}" stroke-width="1.4"/>'
             '<path d="M5 4.5V2.5h6.5V9h-2" fill="none" stroke="{c}" stroke-width="1.2"/>',
}


def _icon(name: str, colour: str) -> str:
    """The path of a small picture in `colour` (made once, in the plugin's folder or the temporary one)."""
    import tempfile

    for folder in (ICONS, os.path.join(tempfile.gettempdir(), "mikage-theme")):
        path = os.path.join(folder, f"{name}-{colour.lstrip('#')}.svg")
        if os.path.exists(path):
            return path.replace("\\", "/")
        try:
            os.makedirs(folder, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write('<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 14 14">'
                        + _SHAPES[name].format(c=colour) + "</svg>")
            return path.replace("\\", "/")
        except OSError:
            continue
    return ""


def area_of(object_name: str) -> str:
    for colour, names in AREAS.items():
        if object_name in names:
            return colour
    return "#94a3b8"


def dock_sheet(object_name: str, t: dict | None = None) -> str:
    """The title bar of a dock: navy, white bold title after a stripe of the dock's area colour."""
    t = t or tokens()
    close, float_ = _icon("close", t["title_text"]), _icon("float", t["title_text"])
    return f"""
QDockWidget {{ color: {t['title_text']}; font-weight: 600; titlebar-close-icon: url("{close}"); titlebar-normal-icon: url("{float_}"); }}
QDockWidget::title {{ background: {t['title']}; border-left: 5px solid {area_of(object_name)}; padding: 6px 8px; text-align: left; }}
QDockWidget::close-button, QDockWidget::float-button {{ background: transparent; border: none; padding: 1px; icon-size: 12px; }}
QDockWidget::close-button:hover, QDockWidget::float-button:hover {{ background: {t['title_hover']}; border-radius: 3px; }}
"""


def style_sheet(t: dict | None = None) -> str:
    t = t or tokens()
    down, up = _icon("down", t["muted"]), _icon("up", t["muted"])
    return f"""
QWidget#mikageBody, QDialog {{ background: {t['canvas']}; }}
QScrollArea {{ background: transparent; }}
QScrollArea > QWidget#qt_scrollarea_viewport {{ background: transparent; }}
QScrollArea > QWidget#qt_scrollarea_viewport > QWidget {{ background: transparent; }}
QScrollArea > QWidget#qt_scrollarea_viewport > QWidget#mikageBody {{ background: {t['canvas']}; }}
QLabel, QCheckBox, QRadioButton {{ color: {t['text']}; }}
QLabel:disabled {{ color: {t['disabled']}; }}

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
QAbstractSpinBox {{ padding-right: 16px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{ subcontrol-origin: border; width: 16px; border: none; background: transparent; }}
QAbstractSpinBox::up-button {{ subcontrol-position: top right; }}
QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; }}
QAbstractSpinBox::up-arrow {{ image: url("{up}"); width: 10px; height: 10px; }}
QAbstractSpinBox::down-arrow {{ image: url("{down}"); width: 10px; height: 10px; }}
QDateTimeEdit[calendarPopup="true"] {{ padding-left: 4px; padding-right: 18px; }}
QDateTimeEdit::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; width: 18px; border: none; }}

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
QGroupBox::title {{ subcontrol-origin: margin; subcontrol-position: top left; left: 4px; padding: 0 2px; }}
QgsCollapsibleGroupBoxBasic {{ color: {t['text']}; background: transparent; border: none; border-radius: 0; margin-top: 1.3em; padding: 2px 0 0 0; }}
QgsCollapsibleGroupBoxBasic::title {{ subcontrol-origin: margin; subcontrol-position: top left; left: 0; margin-left: 20px; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {t['scroll']}; border-radius: 4px; min-height: 24px; margin: 1px; }}
QScrollBar::handle:horizontal {{ background: {t['scroll']}; border-radius: 4px; min-width: 24px; margin: 1px; }}
QScrollBar::handle:hover {{ background: {t['scroll_hover']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; border: none; background: none; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
"""


def _mix(colour: str, into: str, share: float) -> str:
    a = [int(colour[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(into[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x * share + y * (1 - share)):02x}" for x, y in zip(a, b))


def badge(css: str) -> str:
    """A label's colour (「color: #2e7d32;」) as a badge: its colour on a pale tint of it, rounded."""
    found = re.search(r"color:\s*(#[0-9a-fA-F]{6}|#[0-9a-fA-F]{3})\b", css or "")
    if not found:
        return css
    colour = found.group(1)
    if len(colour) == 4:
        colour = "#" + "".join(c * 2 for c in colour[1:])
    t = tokens()
    if is_dark():
        fill, text = _mix(colour, t["canvas"], 0.28), _mix(colour, "#ffffff", 0.55)
    else:
        fill, text = _mix(colour, "#ffffff", 0.14), _mix(colour, "#000000", 0.85)
    return f"QLabel {{ color: {text}; background: {fill}; border-radius: 9px; padding: 1px 9px; font-weight: 700; }}"


def apply(widget: QWidget, body: bool = False, area: str = "") -> QWidget:
    """`widget` (a dock's body, a dialog) and all in it drawn in the plugin's look; `body`: its background too; `area`: its colour."""
    if body:
        widget.setObjectName("mikageBody")
        widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    extra = (f"QGroupBox {{ border-top: 3px solid {area}; }}\nQgsCollapsibleGroupBoxBasic {{ border: none; }}\n" if area else "")
    widget.setStyleSheet(style_sheet() + extra + (widget.styleSheet() or ""))
    return widget


def apply_dock(dock) -> None:
    """The dock's title bar in the plugin's look (its body: `apply`)."""
    dock.setStyleSheet(dock_sheet(dock.objectName()) + (dock.styleSheet() or ""))
