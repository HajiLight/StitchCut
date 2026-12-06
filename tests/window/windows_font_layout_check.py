"""Measures Merge and Cut at the smallest window with real Windows fonts; prints problems as JSON.

Run by test_small_window_layout.py in a process of its own, because the fonts of the offscreen
platform used by the other tests are about twice as wide as the real ones.  The window is laid
out for real but not shown on the screen.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile

os.environ["QT_QPA_PLATFORM"] = "windows"

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QLineEdit

from stitchcut.core.audio_metadata import clear_probe_cache
from stitchcut.i18n.catalog import set_application_language
from stitchcut.ui.main_window import MainWindow


def _problems(view, content) -> list[str]:
    found: list[str] = []
    rects: list[tuple[str, QRect, object]] = []
    bottom_bar = getattr(view, "bottom_bar", None)
    for control in view.findChildren(QAbstractButton) + view.findChildren(QComboBox) + view.findChildren(QLineEdit):
        if (
            not control.isVisibleTo(view)
            or isinstance(control.parent(), QComboBox)
            or "Corner" in type(control).__name__
            or type(control).__name__ == "QAbstractButton"
        ):
            continue
        name = control.text() if hasattr(control, "text") else "combo"
        # The buttons under the scrolled area are measured in their own bar.
        box = bottom_bar if bottom_bar is not None and bottom_bar.isAncestorOf(control) else content
        rect = QRect(control.mapTo(box, QPoint(0, 0)), control.size())
        if isinstance(control, QAbstractButton) and control.width() < control.sizeHint().width():
            found.append(f"cut: {name}")
        if not box.rect().contains(rect):
            found.append(f"outside: {name}")
        rects.append((name, rect, box))
    for i, (first, first_rect, first_box) in enumerate(rects):
        for second, second_rect, second_box in rects[i + 1:]:
            if first_box is second_box and first_rect.intersects(second_rect):
                found.append(f"overlap: {first} / {second}")
    return found


def main() -> None:
    app = QApplication([])
    base = Path(tempfile.mkdtemp())
    os.environ["WIN_PD_OVERRIDE_LOCAL_APPDATA"] = str(base)  # the data folder of the program
    real_path = os.environ["PATH"]
    report: dict[str, dict] = {}
    for language in ("pl", "en"):
        for tools in (True, False):
            os.environ["PATH"] = real_path if tools else str(base)
            clear_probe_cache()
            window = MainWindow(config_dir=base / f"{language}_{tools}")
            set_application_language(language)
            window.retranslate_ui()
            window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
            window.show()
            window.resize(window.minimumSize())
            merge, cut = window.merge_view, window.cut_view
            merge._show_merge_error("One sentence about a failure.\ndetails", "log")
            for name, view in (("merge", merge), ("cut", cut)):
                window.tabs.setCurrentWidget(view)
                for _ in range(6):
                    app.processEvents()
                report[f"{language}/{'tools' if tools else 'no tools'}/{name}"] = {
                    "problems": _problems(view, view.scroll_content),
                    "sideways": view.scroll_area.horizontalScrollBar().maximum(),
                    "table": merge.table_files.height(),
                    "banner": window.banner_tools_missing.isVisible(),
                }
            window.close()
    print("REPORT" + json.dumps(report))


if __name__ == "__main__":
    sys.exit(main())
