"""Modern styling and QSS theme definitions for StitchCut.

Provides:
- Complete Dark and Light stylesheets with high-contrast text and accessible accents.
- Distinctive primary action styling (e.g. 'Merge Now', 'Cut Now').
- Dynamic theme switching at runtime without application restart.
"""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtGui import QColor

logger = logging.getLogger(__name__)


DARK_THEME_QSS = """
/* StitchCut Dark Theme */
QMainWindow, QDialog, QWidget {
    background-color: #18181b;
    color: #f4f4f5;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
    font-size: 10pt;
}

/* Tabs */
QTabWidget::pane {
    border: 1px solid #27272a;
    background-color: #18181b;
    border-radius: 4px;
}

QTabBar::tab {
    background-color: #27272a;
    color: #a1a1aa;
    padding: 10px 22px;
    margin-right: 2px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    font-weight: 500;
}

QTabBar::tab:selected {
    background-color: #3f3f46;
    color: #ffffff;
    font-weight: bold;
}

QTabBar::tab:hover:!selected {
    background-color: #333338;
    color: #e4e4e7;
}

/* Group Boxes & Panels */
QGroupBox {
    border: 1px solid #27272a;
    border-radius: 8px;
    margin-top: 20px;
    padding-top: 14px;
    font-weight: 600;
    color: #e4e4e7;
    background-color: #202024;
}

QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    padding: 0 8px;
    color: #60a5fa;
    background-color: transparent;
}

/* Labels & Checks Transparent Background */
QLabel, QCheckBox, QRadioButton {
    background-color: transparent;
    padding: 2px 4px;
}

/* Inputs & Combos */
QLineEdit, QComboBox, QSpinBox, QTextEdit {
    background-color: #18181b;
    border: 1px solid #3f3f46;
    border-radius: 5px;
    padding: 6px 10px;
    min-height: 30px;
    color: #f4f4f5;
    selection-background-color: #2563eb;
    selection-color: #ffffff;
}

QLineEdit:focus, QComboBox:focus, QTextEdit:focus {
    border: 1px solid #3b82f6;
    background-color: #18181b;
}

QComboBox::drop-down {
    border: none;
    width: 24px;
}

QComboBox QAbstractItemView {
    background-color: #27272a;
    border: 1px solid #3f3f46;
    selection-background-color: #3b82f6;
    selection-color: #ffffff;
    padding: 4px;
}

/* Buttons */
QPushButton {
    background-color: #27272a;
    color: #f4f4f5;
    border: 1px solid #3f3f46;
    border-radius: 5px;
    padding: 7px 16px;
    font-weight: 500;
    min-height: 30px;
}

QPushButton:hover {
    background-color: #3f3f46;
    border-color: #52525b;
}

QPushButton:pressed {
    background-color: #18181b;
}

QPushButton:disabled {
    background-color: #1e222d;
    color: #94a3b8;
    border-color: #27272a;
}

/* ToolTips */
QToolTip {
    background-color: #27272a;
    color: #f4f4f5;
    border: 1px solid #3f3f46;
    padding: 4px 8px;
    border-radius: 4px;
}

/* Primary Highlight Action Button (Merge Now / Cut Now) */
QPushButton[primary="true"], QPushButton#btn_primary {
    background-color: #047857;
    color: #ffffff;
    border: 1px solid #059669;
    font-weight: 700;
    font-size: 11pt;
    padding: 9px 22px;
}

QPushButton[primary="true"]:hover, QPushButton#btn_primary:hover {
    background-color: #065f46;
    border-color: #064e3b;
}

QPushButton[primary="true"]:pressed, QPushButton#btn_primary:pressed {
    background-color: #064e3b;
}

/* Secondary Action Button */
QPushButton[secondary="true"] {
    background-color: #2563eb;
    color: #ffffff;
    border: 1px solid #1d4ed8;
    font-weight: 600;
}

QPushButton[secondary="true"]:hover {
    background-color: #1d4ed8;
}

/* Tables */
QTableWidget, QTableView {
    background-color: #18181b;
    border: 1px solid #27272a;
    border-radius: 6px;
    gridline-color: #27272a;
    selection-background-color: #1e3a8a;
    selection-color: #ffffff;
    color: #f4f4f5;
}

QHeaderView::section {
    background-color: #27272a;
    color: #d4d4d8;
    border: none;
    border-right: 1px solid #18181b;
    border-bottom: 1px solid #3f3f46;
    padding: 7px 10px;
    font-weight: 600;
}

QTableWidget::item {
    padding: 6px 8px;
}

QTableWidget::item:selected {
    background-color: #2563eb;
    color: #ffffff;
}

/* Menus: with a rule for their items the style sheet lays them out, so a shortcut (F1, Ctrl+Q)
   gets its own column instead of being painted over the end of a longer text. */
QMenu {
    border: 1px solid #3f3f46;
    padding: 4px;
}

QMenu::item {
    padding: 6px 20px 6px 12px;
    border-radius: 4px;
}

QMenu::item:selected {
    background-color: #2563eb;
    color: #ffffff;
}

QMenu::separator {
    height: 1px;
    background: #3f3f46;
    margin: 4px 8px;
}

/* Progress Bar */
QProgressBar {
    border: 1px solid #3f3f46;
    border-radius: 5px;
    text-align: center;
    background-color: #18181b;
    color: #f4f4f5;
    font-weight: bold;
    min-height: 20px;
}

QProgressBar::chunk {
    background-color: #10b981;
    border-radius: 4px;
}

/* Status Bar */
QStatusBar {
    background-color: #18181b;
    border-top: 1px solid #27272a;
    color: #a1a1aa;
}

/* ScrollBars */
QScrollBar:vertical {
    border: none;
    background-color: #18181b;
    width: 10px;
    margin: 0;
}

QScrollBar::handle:vertical {
    background-color: #3f3f46;
    min-height: 24px;
    border-radius: 5px;
}

QScrollBar::handle:vertical:hover {
    background-color: #52525b;
}

QScrollBar:horizontal {
    border: none;
    background-color: #18181b;
    height: 10px;
    margin: 0;
}

QScrollBar::handle:horizontal {
    background-color: #3f3f46;
    min-width: 24px;
    border-radius: 5px;
}

/* Checkboxes */
QCheckBox {
    spacing: 8px;
    color: #e4e4e7;
}

QCheckBox::indicator {
    width: 17px;
    height: 17px;
    border: 1px solid #3f3f46;
    border-radius: 4px;
    background-color: #18181b;
}

QCheckBox::indicator:checked {
    background-color: #2563eb;
    border-color: #3b82f6;
}
"""

LIGHT_THEME_QSS = """
/* StitchCut Light Theme */
QMainWindow, QDialog, QWidget {
    background-color: #f8fafc;
    color: #0f172a;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
    font-size: 10pt;
}

/* Tabs */
QTabWidget::pane {
    border: 1px solid #e2e8f0;
    background-color: #ffffff;
    border-radius: 4px;
}

QTabBar::tab {
    background-color: #e2e8f0;
    color: #475569;
    padding: 10px 22px;
    margin-right: 2px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    font-weight: 500;
}

QTabBar::tab:selected {
    background-color: #ffffff;
    color: #0f172a;
    font-weight: bold;
}

QTabBar::tab:hover:!selected {
    background-color: #cbd5e1;
}

/* Group Boxes & Panels */
QGroupBox {
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    margin-top: 20px;
    padding-top: 14px;
    font-weight: 600;
    color: #1e293b;
    background-color: #ffffff;
}

QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    padding: 0 8px;
    color: #2563eb;
    background-color: transparent;
}

/* Labels & Checks Transparent Background */
QLabel, QCheckBox, QRadioButton {
    background-color: transparent;
    padding: 2px 4px;
}

/* Inputs & Combos */
QLineEdit, QComboBox, QSpinBox, QTextEdit {
    background-color: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 5px;
    padding: 6px 10px;
    min-height: 30px;
    color: #0f172a;
    selection-background-color: #2563eb;
    selection-color: #ffffff;
}

QLineEdit:focus, QComboBox:focus, QTextEdit:focus {
    border: 1px solid #2563eb;
    background-color: #ffffff;
}

QComboBox::drop-down {
    border: none;
    width: 24px;
}

QComboBox QAbstractItemView {
    background-color: #ffffff;
    border: 1px solid #cbd5e1;
    selection-background-color: #e0f2fe;
    selection-color: #0369a1;
    padding: 4px;
}

/* Buttons */
QPushButton {
    background-color: #f1f5f9;
    color: #0f172a;
    border: 1px solid #cbd5e1;
    border-radius: 5px;
    padding: 7px 16px;
    font-weight: 500;
    min-height: 30px;
}

QPushButton:hover {
    background-color: #e2e8f0;
    border-color: #94a3b8;
}

QPushButton:pressed {
    background-color: #cbd5e1;
}

QPushButton:disabled {
    background-color: #e2e8f0;
    color: #475569;
    border-color: #cbd5e1;
}

/* ToolTips */
QToolTip {
    background-color: #ffffff;
    color: #0f172a;
    border: 1px solid #cbd5e1;
    padding: 4px 8px;
    border-radius: 4px;
}

/* Primary Highlight Action Button */
QPushButton[primary="true"], QPushButton#btn_primary {
    background-color: #047857;
    color: #ffffff;
    border: 1px solid #047857;
    font-weight: 700;
    font-size: 11pt;
    padding: 9px 22px;
}

QPushButton[primary="true"]:hover, QPushButton#btn_primary:hover {
    background-color: #065f46;
}

QPushButton[primary="true"]:pressed, QPushButton#btn_primary:pressed {
    background-color: #064e3b;
}

/* Secondary Action Button */
QPushButton[secondary="true"] {
    background-color: #2563eb;
    color: #ffffff;
    border: 1px solid #1d4ed8;
    font-weight: 600;
}

QPushButton[secondary="true"]:hover {
    background-color: #1d4ed8;
}

/* Tables */
QTableWidget, QTableView {
    background-color: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 6px;
    gridline-color: #f1f5f9;
    selection-background-color: #bfdbfe;
    selection-color: #1e3a8a;
    color: #0f172a;
}

QHeaderView::section {
    background-color: #f1f5f9;
    color: #334155;
    border: none;
    border-right: 1px solid #e2e8f0;
    border-bottom: 1px solid #cbd5e1;
    padding: 7px 10px;
    font-weight: 600;
}

QTableWidget::item {
    padding: 6px 8px;
}

QTableWidget::item:selected {
    background-color: #2563eb;
    color: #ffffff;
}

/* Menus: with a rule for their items the style sheet lays them out, so a shortcut (F1, Ctrl+Q)
   gets its own column instead of being painted over the end of a longer text. */
QMenu {
    border: 1px solid #cbd5e1;
    padding: 4px;
}

QMenu::item {
    padding: 6px 20px 6px 12px;
    border-radius: 4px;
}

QMenu::item:selected {
    background-color: #2563eb;
    color: #ffffff;
}

QMenu::separator {
    height: 1px;
    background: #cbd5e1;
    margin: 4px 8px;
}

/* Progress Bar */
QProgressBar {
    border: 1px solid #cbd5e1;
    border-radius: 5px;
    text-align: center;
    background-color: #ffffff;
    color: #0f172a;
    font-weight: bold;
    min-height: 20px;
}

QProgressBar::chunk {
    background-color: #10b981;
    border-radius: 4px;
}

/* Status Bar */
QStatusBar {
    background-color: #ffffff;
    border-top: 1px solid #e2e8f0;
    color: #64748b;
}

/* Checkboxes */
QCheckBox {
    spacing: 8px;
    color: #1e293b;
}

QCheckBox::indicator {
    width: 17px;
    height: 17px;
    border: 1px solid #cbd5e1;
    border-radius: 4px;
    background-color: #ffffff;
}

QCheckBox::indicator:checked {
    background-color: #2563eb;
    border-color: #1d4ed8;
}
"""


# Colours of messages by their role, per theme.  Each meets WCAG AA (4.5:1) on every
# background a text of the theme stands on (dark: #18181b to #27272a, light: #ffffff to #f1f5f9).
TONES = {
    "dark": {"error": "#f87171", "success": "#34d399", "warning": "#fbbf24", "muted": "#a1a1aa", "accent": "#60a5fa"},
    "light": {"error": "#b91c1c", "success": "#047857", "warning": "#92400e", "muted": "#52525b", "accent": "#1d4ed8"},
}
_active_theme = "dark"


def _theme_name(theme: str) -> str:
    return "light" if str(theme).lower() == "light" else "dark"


def _tone_rules(theme: str) -> str:
    return "\n".join(f'*[tone="{name}"] {{ color: {colour}; }}' for name, colour in TONES[_theme_name(theme)].items())


# The colours of a disabled button: the main buttons use them too, so a button that cannot be
# pressed never looks like one that can (their own colours would otherwise win).
_DISABLED_BUTTON = {"dark": ("#1e222d", "#94a3b8", "#27272a"), "light": ("#e2e8f0", "#475569", "#cbd5e1")}


def _disabled_action_rule(theme: str) -> str:
    background, text, border = _DISABLED_BUTTON[_theme_name(theme)]
    return (
        'QPushButton[primary="true"]:disabled, QPushButton#btn_primary:disabled, QPushButton[secondary="true"]:disabled '
        f"{{ background-color: {background}; color: {text}; border-color: {border}; }}"
    )


def get_theme_stylesheet(theme: str) -> str:
    """Returns the QSS stylesheet string for the specified theme ('dark' or 'light')."""
    base = LIGHT_THEME_QSS if _theme_name(theme) == "light" else DARK_THEME_QSS
    return f"{base}\n/* Message colours */\n{_tone_rules(theme)}\n{_disabled_action_rule(theme)}\n"


def apply_theme(target: Any, theme: str) -> None:
    """Applies the stylesheet corresponding to the given theme to the target widget or application."""
    global _active_theme
    _active_theme = _theme_name(theme)
    qss = get_theme_stylesheet(theme)
    if hasattr(target, "setStyleSheet"):
        target.setStyleSheet(qss)
        logger.info("Applied '%s' theme stylesheet", theme)


def tone_color(tone: str) -> QColor:
    """The colour of a message role in the active theme, for texts painted without a stylesheet."""
    return QColor(TONES[_active_theme][tone])


def set_tone(widget: Any, tone: str, style: str = "") -> None:
    """Gives a widget the colour of a message role; ``style`` holds its other properties (font...).

    The colour itself comes from the theme, so it follows a change of theme.
    """
    widget.setProperty("tone", tone)
    widget.setStyleSheet(style)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()
