"""The program has its own icon, and where it comes from is written down.

Before, the window and the .exe had the default icon of Qt and PyInstaller.  The icon is drawn
for this project in stitchcut/resources/stitchcut_icon.svg; tools/make_icon.py makes the .ico
from it, so the files in the repository must be exactly what the tool makes.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

from PySide6.QtGui import QIcon
from PySide6.QtSvg import QSvgRenderer

from stitchcut.resources import ICON_FILE, RESOURCES_DIR
from stitchcut.ui.main_window import MainWindow

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import make_icon  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]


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


def test_the_program_has_its_own_identity_on_the_taskbar_before_the_first_window(tmp_path):
    """Without one, Windows showed the picture it remembered for the path of the .exe.

    In the author's 0.1.2 that was the empty default picture, next to a window with the right icon.
    """
    script = """
import ctypes
import PySide6.QtWidgets as widgets
from stitchcut import main as program

def identity():
    text = ctypes.c_wchar_p()
    result = ctypes.windll.shell32.GetCurrentProcessExplicitAppUserModelID(ctypes.byref(text))
    return text.value if result == 0 else None

class Application(widgets.QApplication):
    def __init__(self, *args):
        print("identity:", identity())
        super().__init__(*args)

assert identity() is None
program.QApplication = Application
program.main(["StitchCut", "--smoke-test"])
"""
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "WIN_PD_OVERRIDE_LOCAL_APPDATA": str(tmp_path)}
    done = subprocess.run([sys.executable, "-c", script], cwd=REPO_ROOT, env=env,
                          capture_output=True, text=True, timeout=60)
    assert "identity: HajiLight.StitchCut" in done.stdout, done.stdout + done.stderr
