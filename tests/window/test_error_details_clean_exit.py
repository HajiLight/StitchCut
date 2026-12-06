"""The program ends cleanly after the error details window was opened (it used to crash at exit)."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import textwrap

from PySide6.QtCore import QCoreApplication, QEvent, QTimer
from PySide6.QtWidgets import QApplication
import pytest

from stitchcut.ui.error_display import ErrorDetailsDialog
from stitchcut.ui.main_window import MainWindow

REPO_ROOT = Path(__file__).resolve().parents[2]

# The same steps as main(): the window lives until the interpreter ends.
_PROGRAM = textwrap.dedent(
    """
    import sys
    from pathlib import Path
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from stitchcut.ui.main_window import MainWindow

    def main():
        app = QApplication(sys.argv)
        window = MainWindow(config_dir=Path(sys.argv[1]))
        window.show()
        view = getattr(window, sys.argv[2])
        view._remember_error_details("Error: full log of FFmpeg", "Error")

        def close_details():
            QApplication.activeModalWidget().btn_close.click()

        def open_details():
            QTimer.singleShot(50, close_details)
            view.btn_error_details.click()
            QTimer.singleShot(50, app.quit)

        QTimer.singleShot(100, open_details)
        return app.exec()

    sys.exit(main())
    """
)

# One crash in three runs before the fix: eight clean runs of each view leave a false pass
# about a 4% chance per view, and a real crash shows up nearly every time the file runs.
_RUNS = 8


@pytest.mark.parametrize("view_name", ["merge_view", "cut_view"])
def test_program_ends_with_code_0_after_the_details_window(tmp_path, view_name):
    script = tmp_path / "program.py"
    script.write_text(_PROGRAM, encoding="utf-8")
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", PYTHONPATH=str(REPO_ROOT))
    codes = []
    errors = ""
    for run in range(_RUNS):
        config_dir = tmp_path / f"config{run}"
        config_dir.mkdir()
        res = subprocess.run(
            [sys.executable, str(script), str(config_dir), view_name],
            env=env, capture_output=True, timeout=120,
        )
        codes.append(res.returncode)
        errors = res.stderr.decode("utf-8", "replace")[-1000:] if res.returncode else errors
    assert codes == [0] * _RUNS, f"{[hex(c & 0xFFFFFFFF) for c in codes]} {errors}"


@pytest.mark.parametrize("view_name", ["merge_view", "cut_view"])
def test_closed_details_window_does_not_stay_with_its_parent(tmp_path, view_name):
    window = MainWindow(config_dir=tmp_path)
    view = getattr(window, view_name)
    view._remember_error_details("Error\nfull log", "Error")

    for _ in range(3):
        QTimer.singleShot(0, lambda: QApplication.activeModalWidget().btn_close.click())
        view.btn_error_details.click()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    assert view.findChildren(ErrorDetailsDialog) == []
