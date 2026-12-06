"""The program started the way a user starts it opens its window and keeps running."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import textwrap

REPO_ROOT = Path(__file__).resolve().parents[2]

# Runs the real "python -m stitchcut".  The timer can only fire when the program itself
# runs the event loop, and it looks at what a user would see at that moment.
_LOOK_AT_THE_RUNNING_PROGRAM = textwrap.dedent(
    """
    import json
    from pathlib import Path
    import runpy
    import sys

    from PySide6.QtCore import QSettings, QTimer
    from PySide6.QtWidgets import QApplication

    report_path, data_dir = Path(sys.argv[1]), sys.argv[2]
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, data_dir)

    app = QApplication(["stitchcut"])
    seen = {"event_loop_ran": False, "visible_main_windows": 0}


    def look():
        from stitchcut.ui.main_window import MainWindow

        seen["event_loop_ran"] = True
        seen["visible_main_windows"] = sum(
            isinstance(w, MainWindow) and w.isVisible() for w in app.topLevelWidgets()
        )
        app.quit()


    QTimer.singleShot(500, look)
    sys.argv = ["stitchcut"]
    code = None
    try:
        runpy.run_module("stitchcut", run_name="__main__", alter_sys=True)
    except SystemExit as e:
        code = e.code
    seen["exit_code"] = code
    report_path.write_text(json.dumps(seen), encoding="utf-8")
    """
)


def _env(tmp_path: Path) -> dict[str, str]:
    return dict(os.environ, QT_QPA_PLATFORM="offscreen", WIN_PD_OVERRIDE_LOCAL_APPDATA=str(tmp_path), PYTHONPATH=str(REPO_ROOT))


def test_python_m_stitchcut_opens_the_main_window(tmp_path):
    res = subprocess.run(
        [sys.executable, "-m", "stitchcut", "--smoke-test"],
        cwd=tmp_path, env=_env(tmp_path), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    assert res.returncode == 0, res.stderr[-2000:]
    logs = list(tmp_path.rglob("stitchcut.log"))
    assert logs, f"the program did not even start logging: {res.stderr[-1000:]}"
    assert "MainWindow initialized successfully" in logs[0].read_text(encoding="utf-8", errors="replace")


def test_main_window_is_visible_while_the_event_loop_runs(tmp_path):
    script = tmp_path / "look.py"
    script.write_text(_LOOK_AT_THE_RUNNING_PROGRAM, encoding="utf-8")
    report = tmp_path / "report.json"
    res = subprocess.run(
        [sys.executable, str(script), str(report), str(tmp_path)],
        cwd=tmp_path, env=_env(tmp_path), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
    )
    assert res.returncode == 0, res.stderr[-2000:]
    seen = json.loads(report.read_text(encoding="utf-8"))
    assert seen["event_loop_ran"], "main() returned without running the event loop"
    assert seen["visible_main_windows"] == 1, "the main window was not visible"
    assert seen["exit_code"] == 0
