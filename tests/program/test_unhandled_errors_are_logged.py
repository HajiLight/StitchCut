"""An error nobody catches is written to the log, also without a console."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


class TestUnhandledErrors:
    """E3: sys.excepthook, crash recovery, and GUI session survivability."""

    def test_an_unhandled_error_without_a_console_is_logged(self, tmp_path: Path) -> None:
        """An unhandled error without a console is logged.

        Earlier: In windowed mode (sys.stderr is None), unhandled exceptions in Qt slots"""
        log_dir = tmp_path / "logs"
        script = f"""
import sys
import os
from pathlib import Path

# Simulate PyInstaller windowed/noconsole mode
sys.stderr = None
sys.stdout = None

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer
from stitchcut import main as app_main

log_dir = Path({repr(str(log_dir))})
app_main.setup_logging(log_dir=log_dir)
sys.excepthook = app_main.handle_exception

app = QApplication(["app", "-platform", "offscreen"])

def trigger_slot_crash():
    raise RuntimeError("Simulated crash in Qt slot under sys.stderr=None")

QTimer.singleShot(10, trigger_slot_crash)
QTimer.singleShot(50, app.quit)
app.exec()
"""
        res = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert res.returncode == 0, f"Subprocess failed with code {res.returncode}: {res.stderr}"

        log_file = log_dir / "stitchcut.log"
        assert log_file.exists(), f"Log file was not created at {log_file}"
        log_content = log_file.read_text(encoding="utf-8")
        assert "Simulated crash in Qt slot under sys.stderr=None" in log_content
        assert "Unhandled exception captured by GUI excepthook" in log_content
