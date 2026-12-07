"""
MIKAGE の見た目（試作, tsudo 2026-12-07 「UIを、機能は変えずにモダンなかっこいい感じにする案」）.

One style sheet for the plugin's own docks and windows, made from a few
colours (TOKENS), never for QGIS's: it is set on each dock's body and each
of the plugin's dialogs, so it reaches only what is in them. Flat colours
only (no gradients, shadows, see-through or moving parts): drawn by the CPU
in a virtual desktop without a GPU, and sent cheaply over its connection.

QGIS's dark themes (「Night Mapping」「Blend of Gray」) are followed: the
colours are chosen from QGIS's palette when the dock is made, no setting.
"""
from __future__ import annotations

import os

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QPalette
from qgis.PyQt.QtWidgets import QApplication, QWidget

#: The few colours everything is made from: light (QGIS's default theme) and dark (QGIS's dark themes).
TOKENS = {
    "light": {
        "text": "#1f2328",       # 本文
        "muted": "#59636e",      # 補足・見出しの小さな字 (7.0:1 on white)
        "line": "#d0d7de",       # 入力欄・ボタン・表の枠
        "divider": "#e6eaef",    # 区切り線・表の行の線
        "body": "#ffffff",       # ドックの下地
        "field": "#ffffff",      # 入力欄
        "raised": "#f6f8fa",     # ボタン・表の見出し
        "hover": "#eef1f4",
        "pressed": "#e1e6eb",
        "accent": "#2563eb",     # 強調の青 (ui/emphasis.py と同じ)
        "accent_text": "#1d4ed8",
        "selection": "#dbe7fd",  # 選んだ行
        "disabled": "#8c959f",
        "scroll": "#c3cad2",
        "scroll_hover": "#9aa4ae",
    },
    "dark": {
        "text": "#e6e8eb",
        "muted": "#a3abb5",
        "line": "#4a525c",
        "divider": "#383e46",
        "body": "#25292e",
        "field": "#1c1f23",
        "raised": "#30353c",
        "hover": "#3a4048",
        "pressed": "#454c55",
        "accent": "#3b82f6",
        "accent_text": "#7aa7ff",
        "selection": "#1e3a6e",
        "disabled": "#6b737d",
        "scroll": "#4a525c",
        "scroll_hover": "#646d78",
    },
}

#: The radius of every box's corners (px).
RADIUS = 4
HERE = os.path.dirname(os.path.abspath(__file__))
ARROWS = os.path.join(os.path.dirname(HERE), "resources", "theme")


#: QGIS's own UI themes that are dark (設定 → オプション → 一般 → UI テーマ).
DARK_THEMES = ("Night Mapping", "Blend of Gray")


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
    return TOKENS["dark" if is_dark() else "light"]


def _arrow(name: str, colour: str) -> str:
    """The path of a small arrow picture in `colour` (made once, in the plugin's folder or the temporary one)."""
    import tempfile

    for folder in (ARROWS, os.path.join(tempfile.gettempdir(), "mikage-theme")):
        path = os.path.join(folder, f"{name}-{colour.lstrip('#')}.svg")
        if os.path.exists(path):
            return path.replace("\\", "/")
        shape = {"down": "M3 5.5l4 4 4-4", "up": "M3 8.5l4-4 4 4"}[name]
        try:
            os.makedirs(folder, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(f'<svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 14 14">'
                        f'<path d="{shape}" fill="none" stroke="{colour}" stroke-width="1.6" stroke-linecap="round" '
                        f'stroke-linejoin="round"/></svg>')
            return path.replace("\\", "/")
        except OSError:
            continue
    return ""


def style_sheet(t: dict | None = None) -> str:
    t = t or tokens()
    down = _arrow("down", t["muted"])
    up = _arrow("up", t["muted"])
    r = RADIUS
    return f"""
QWidget#mikageBody, QDialog {{ background: {t['body']}; }}
QScrollArea {{ background: transparent; }}
QScrollArea > QWidget#qt_scrollarea_viewport {{ background: transparent; }}
QScrollArea > QWidget#qt_scrollarea_viewport > QWidget {{ background: transparent; }}
QScrollArea > QWidget#qt_scrollarea_viewport > QWidget#mikageBody {{ background: {t['body']}; }}
QLabel {{ color: {t['text']}; }}
QLabel:disabled {{ color: {t['disabled']}; }}

QLineEdit, QComboBox, QAbstractSpinBox, QDateEdit, QDateTimeEdit, QPlainTextEdit, QTextEdit {{
  background: {t['field']}; color: {t['text']}; border: 1px solid {t['line']}; border-radius: {r}px;
  padding: 2px 6px; selection-background-color: {t['accent']}; selection-color: #ffffff;
}}
QPlainTextEdit, QTextEdit {{ padding: 2px; }}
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
QDateTimeEdit[calendarPopup="true"] {{ padding-right: 20px; }}
QDateTimeEdit::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; width: 20px; border: none; }}

QPushButton, QToolButton {{
  background: {t['raised']}; color: {t['text']}; border: 1px solid {t['line']}; border-radius: {r}px; padding: 2px 10px;
}}
QToolButton {{ padding: 2px 6px; }}
QPushButton:hover, QToolButton:hover {{ background: {t['hover']}; }}
QPushButton:pressed, QToolButton:pressed, QPushButton:checked, QToolButton:checked {{ background: {t['pressed']}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {t['disabled']}; background: {t['raised']}; border-color: {t['divider']}; }}
QPushButton:focus, QToolButton:focus {{ border-color: {t['accent']}; }}
QToolButton[popupMode="1"] {{ padding-right: 16px; }}
QToolButton[popupMode="2"] {{ padding-right: 16px; }}
QToolButton[autoRaise="true"], QPushButton:flat {{ background: transparent; border: none; padding: 2px 4px; }}
QToolButton[autoRaise="true"]:hover, QPushButton:flat:hover {{ background: {t['hover']}; }}
QgsGroupBoxCollapseButton, QgsGroupBoxCollapseButton[autoRaise="true"], QgsGroupBoxCollapseButton[autoRaise="false"] {{
  background: transparent; border: none; padding: 0; }}
QToolButton::menu-button {{ border: none; border-left: 1px solid {t['line']}; width: 14px; }}
QToolButton::menu-indicator, QPushButton::menu-indicator {{ image: url("{down}"); width: 10px; height: 10px;
  subcontrol-origin: padding; subcontrol-position: center right; right: 3px; }}
QToolButton::menu-arrow {{ image: url("{down}"); width: 10px; height: 10px; }}

QTabWidget::pane {{ border: none; border-top: 1px solid {t['divider']}; top: -1px; }}
QTabBar::tab {{ background: transparent; color: {t['muted']}; border: none; border-bottom: 2px solid transparent;
  padding: 4px 12px; margin-right: 2px; }}
QTabBar::tab:hover {{ color: {t['text']}; }}
QTabBar::tab:selected {{ color: {t['accent_text']}; border-bottom-color: {t['accent']}; }}
QTabBar::tab:disabled {{ color: {t['disabled']}; }}

QTableView, QTreeView, QListView, QTableWidget, QTreeWidget, QListWidget {{
  background: {t['field']}; color: {t['text']}; border: 1px solid {t['line']}; border-radius: {r}px;
  gridline-color: {t['divider']}; selection-background-color: {t['selection']}; selection-color: {t['text']};
  alternate-background-color: {t['raised']};
}}
QHeaderView {{ background: {t['raised']}; border: none; }}
QHeaderView::section {{ background: {t['raised']}; color: {t['muted']}; border: none; border-bottom: 1px solid {t['line']};
  border-right: 1px solid {t['divider']}; padding: 3px 6px; font-weight: 600; }}
QTableCornerButton::section {{ background: {t['raised']}; border: none; border-bottom: 1px solid {t['line']}; }}

QGroupBox {{ color: {t['text']}; font-weight: 600; background: {t['raised']}; border: 1px solid {t['divider']};
  border-radius: 6px; margin-top: 1.3em; padding: 4px 2px 2px 2px; }}
QGroupBox::title {{ subcontrol-origin: margin; subcontrol-position: top left; left: 2px; padding: 0 2px; }}
QgsCollapsibleGroupBoxBasic {{ background: transparent; border: none; border-top: 1px solid {t['divider']}; border-radius: 0;
  margin-top: 1.3em; padding: 2px 0 0 0; }}
QgsCollapsibleGroupBoxBasic::title {{ subcontrol-origin: margin; subcontrol-position: top left; left: 0; margin-left: 20px; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {t['scroll']}; border-radius: 4px; min-height: 24px; margin: 1px; }}
QScrollBar::handle:horizontal {{ background: {t['scroll']}; border-radius: 4px; min-width: 24px; margin: 1px; }}
QScrollBar::handle:hover {{ background: {t['scroll_hover']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; border: none; background: none; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
"""


def apply(widget: QWidget, body: bool = False) -> QWidget:
    """`widget` (a dock's body, a dialog) and all in it drawn in the plugin's look; `body`: its background too."""
    if body:
        widget.setObjectName("mikageBody")
        widget.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    widget.setStyleSheet(style_sheet() + (widget.styleSheet() or ""))
    return widget
