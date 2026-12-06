"""Measures the menus of the main window with real Windows fonts; prints the gaps as JSON.

Run by test_menus_fit.py in a process of its own, like windows_font_layout_check.py: the fonts of
the offscreen platform used by the other tests are not the real ones.  Each item with a shortcut
is painted at the size the menu gives it, with and without the shortcut, and the gap between the
last column of the text and the first column of the shortcut is measured (logical pixels).
Nothing is shown on the screen.
"""

from __future__ import annotations

import json
import os
import tempfile

os.environ["QT_QPA_PLATFORM"] = "windows"

from PySide6.QtGui import QColor, QKeySequence  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


def _columns(image, rect, differs) -> list[int]:
    """Columns of rect (logical pixels; the image may be scaled) where some pixel differs."""
    ratio = image.devicePixelRatio()
    columns = []
    for x in range(int(rect.left() * ratio), int((rect.right() + 1) * ratio)):
        if any(differs(x, y) for y in range(int((rect.top() + 2) * ratio), int((rect.bottom() - 1) * ratio))):
            columns.append(x / ratio)
    return columns


def _far(a: QColor, b: QColor) -> bool:
    return abs(a.red() - b.red()) + abs(a.green() - b.green()) + abs(a.blue() - b.blue()) > 120


def measure(menu) -> list[dict]:
    """For every item with a shortcut: where its text ends and where its shortcut starts.

    The text is painted without the shortcut; the shortcut is what the full item adds to that
    picture (in some styles its place depends on the text, so it is not painted alone).
    """
    menu.ensurePolished()
    menu.adjustSize()
    found = []
    for action in menu.actions():
        shortcut = action.shortcut()
        if action.isSeparator() or shortcut.isEmpty():
            continue
        rect = menu.actionGeometry(action)
        full = menu.grab().toImage()
        action.setShortcut(QKeySequence())
        text_only = menu.grab().toImage()
        action.setShortcut(shortcut)
        background = text_only.pixelColor(int((rect.left() + 2) * text_only.devicePixelRatio()),
                                          int((rect.top() + 2) * text_only.devicePixelRatio()))
        text_ink = _columns(text_only, rect, lambda x, y: _far(text_only.pixelColor(x, y), background))
        shortcut_ink = _columns(full, rect, lambda x, y: _far(full.pixelColor(x, y), text_only.pixelColor(x, y)))
        found.append({
            "menu": menu.title(), "item": action.text(), "shortcut": shortcut.toString(),
            "text_end": max(text_ink) if text_ink else None,
            "shortcut_start": min(shortcut_ink) if shortcut_ink else None,
            "shortcut_end": max(shortcut_ink) if shortcut_ink else None,
            "item_right": rect.right(),
        })
    return found


def main() -> None:
    app = QApplication([])
    os.environ["WIN_PD_OVERRIDE_LOCAL_APPDATA"] = tempfile.mkdtemp()  # the data folder of the program
    from stitchcut.i18n.catalog import set_application_language
    from stitchcut.ui.main_window import MainWindow
    from stitchcut.ui.theme import apply_theme

    report = []
    window = MainWindow()
    for theme in ("dark", "light"):
        apply_theme(window, theme)
        for language in ("pl", "en"):
            set_application_language(language)
            window.retranslate_ui()
            for menu in (window.menu_file, window.menu_help):
                for item in measure(menu):
                    report.append({"theme": theme, "language": language, **item})
    window.close()
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
