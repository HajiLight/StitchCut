"""The program has its own icon, and where it comes from is written down.

Before, the window and the .exe had the default icon of Qt and PyInstaller.  The icon is drawn
for this project in stitchcut/resources/stitchcut_icon.svg; tools/make_icon.py makes the .ico
from it, so the files in the repository must be exactly what the tool makes.
"""

from __future__ import annotations

from pathlib import Path
import sys

from PySide6.QtGui import QIcon
from PySide6.QtSvg import QSvgRenderer

from stitchcut.resources import ICON_FILE, RESOURCES_DIR
from stitchcut.ui.main_window import MainWindow

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import make_icon  # noqa: E402


def test_the_window_shows_the_icon_in_every_size_windows_asks_for(tmp_path):
    window = MainWindow(config_dir=tmp_path / "cfg")
    sizes = {s.width() for s in window.windowIcon().availableSizes()}
    assert {16, 24, 32, 48, 256} <= sizes, sizes
    window.close()


def test_the_icon_files_are_what_the_tool_makes_from_the_source():
    renderer = QSvgRenderer(str(make_icon.SOURCE))
    assert renderer.isValid()
    expected = make_icon.ico_file([(size, make_icon.render_png(renderer, size)) for size in make_icon.SIZES])
    assert ICON_FILE.read_bytes() == expected
    assert (RESOURCES_DIR / "stitchcut_256.png").read_bytes() == make_icon.render_png(renderer, 256)
    assert not QIcon(str(ICON_FILE)).isNull()


def test_the_source_says_where_the_icon_comes_from():
    text = make_icon.SOURCE.read_text(encoding="utf-8")
    assert "Drawn by hand for this project" in text
    assert "no third-party artwork" in text
