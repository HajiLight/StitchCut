"""The live previews of result names at 1280x800 with real Windows fonts; prints JSON.

Run by test_preview_names_stay_on_one_line.py in a process of its own (the fonts of the offscreen
platform are not the real ones).  The window is laid out for real but not shown on the screen.
For each preview: its text, what is painted, its height against one line, and whether the painted
text ends inside the label.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile

os.environ["QT_QPA_PLATFORM"] = "windows"

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


def _last_ink_column(label) -> float | None:
    image = label.grab().toImage()
    ratio = image.devicePixelRatio()
    background = image.pixelColor(0, 0)
    last = None
    for x in range(image.width()):
        for y in range(image.height()):
            c = image.pixelColor(x, y)
            if abs(c.red() - background.red()) + abs(c.green() - background.green()) + abs(c.blue() - background.blue()) > 120:
                last = x / ratio
                break
    return last


def main() -> None:
    app = QApplication([])
    base = Path(tempfile.mkdtemp())
    os.environ["WIN_PD_OVERRIDE_LOCAL_APPDATA"] = str(base)  # the data folder of the program
    from stitchcut.i18n.catalog import set_application_language
    from stitchcut.ui.main_window import MainWindow

    name = sys.argv[1] if len(sys.argv) > 1 else "r01_wynik"
    report = []
    for language in ("pl", "en"):
        window = MainWindow(config_dir=base / language)
        set_application_language(language)
        window.retranslate_ui()
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
        window.show()
        window.resize(1280, 800)
        merge, cut = window.merge_view, window.cut_view
        merge.combo_template.setCurrentIndex(merge.combo_template.findData("custom"))
        merge.txt_custom_name.setText(name)
        for view, label in ((merge, merge.lbl_preview), (cut, cut.lbl_filename_preview)):
            window.tabs.setCurrentWidget(view)
            for _ in range(8):
                app.processEvents()
            report.append({
                "language": language, "view": type(view).__name__, "text": label.text(),
                "shown": label.shown_text() if hasattr(label, "shown_text") else label.text(),
                "height": label.height(), "line": label.fontMetrics().height(), "width": label.width(),
                "last_ink": _last_ink_column(label),
            })
        window.close()
    print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
