"""Everything StitchCut remembers is in its data folder; it writes nothing to the Windows registry.

The only setting that once went to the registry is "Do not show this window for lossless
conversions" in the conversion plan.  It is now kept in workspace.json with the other settings.
A separate process runs the real ``stitchcut.main.main`` without any test setup of Qt's settings
(the tests' own conftest does not apply there), ticks the box, merges again, and starts once more.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from tests.registry_snapshot import STITCHCUT_KEY, registry_tree

REPO_ROOT = Path(__file__).resolve().parents[2]

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                                  reason="ffmpeg/ffprobe not available")


_SCRIPT = r'''
import json, sys
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog
app = QApplication(["stitchcut", "-platform", "offscreen"])
from stitchcut import main as app_main
from stitchcut.core.models import TaskStatus
from stitchcut.ui.conversion_plan_dialog import ConversionPlanDialog
from stitchcut.ui.main_window import MainWindow
from tests.qt_wait import pump_until, wait_for_merge_files

work, runs = Path(sys.argv[1]), int(sys.argv[2])
inputs = [work / "a.wav", work / "b.wav"]
out = work / "wyniki"
seen = {"dialogs": [], "results": []}

def answer_the_plan():
    dialog = app.activeModalWidget()
    if isinstance(dialog, ConversionPlanDialog) and dialog.isVisible():
        seen["dialogs"].append(dialog.chk_do_not_show is not None)
        if dialog.chk_do_not_show is not None:
            dialog.chk_do_not_show.setChecked(True)
        dialog.btn_continue.click()

watcher = QTimer()
watcher.timeout.connect(answer_the_plan)
watcher.start(20)

def merge_once(window):
    merge = window.merge_view
    merge.set_files(inputs)
    wait_for_merge_files(merge)
    merge.combo_target_format.setCurrentIndex(merge.combo_target_format.findData("wav"))
    merge.txt_output_dir.setText(str(out))
    qm = window.queue_manager
    count = len(qm.get_tasks())
    merge.btn_merge_now.click()
    assert pump_until(lambda: len(qm.get_tasks()) > count, 30)
    task = qm.get_tasks()[-1]
    assert pump_until(lambda: task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) and not qm.has_live_process, 60)
    seen["results"].append(task.status.value)

def drive():
    for widget in app.topLevelWidgets():
        if isinstance(widget, QDialog) and widget.isVisible() and not isinstance(widget, ConversionPlanDialog):
            widget.reject()
    window = next(w for w in app.topLevelWidgets() if isinstance(w, MainWindow))
    for _ in range(runs):
        merge_once(window)
    window.close()
    app.quit()

QTimer.singleShot(0, drive)
seen["exit"] = app_main.main(["stitchcut"])
(work / f"seen_{runs}.json").write_text(json.dumps(seen), encoding="utf-8")
'''


def _run_program(work: Path, appdata: Path, merges: int) -> dict:
    env = dict(os.environ, WIN_PD_OVERRIDE_LOCAL_APPDATA=str(appdata), QT_QPA_PLATFORM="offscreen",
               PYTHONDONTWRITEBYTECODE="1")
    res = subprocess.run([sys.executable, "-B", "-c", _SCRIPT, str(work), str(merges)], cwd=REPO_ROOT, env=env,
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    assert res.returncode == 0, res.stderr[-3000:]
    return json.loads((work / f"seen_{merges}.json").read_text(encoding="utf-8"))


@needs_ffmpeg
def test_do_not_show_again_is_kept_in_workspace_json_and_not_in_the_registry(tmp_path):
    from tests.media_files import write_wav

    write_wav(tmp_path / "a.wav", seconds=0.5)
    # 24-bit next to 16-bit: the merge converts, and nothing is lost, so the box is offered.
    subprocess.run([shutil.which("ffmpeg"), "-y", "-v", "error", "-i", str(tmp_path / "a.wav"),
                    "-c:a", "pcm_s24le", str(tmp_path / "b.wav")], check=True, timeout=60)
    appdata = tmp_path / "LocalAppData"
    appdata.mkdir()
    registry_before = registry_tree(STITCHCUT_KEY)

    first = _run_program(tmp_path, appdata, merges=2)
    assert first["dialogs"] == [True], "the plan is shown once, with the box, and not again after it was ticked"
    assert first["results"] == ["completed", "completed"]

    data_dir = appdata / "StitchCut" / "StitchCut"
    workspace = json.loads((data_dir / "workspace.json").read_text(encoding="utf-8"))
    assert workspace["settings"]["suppress_lossless_plan_dialog"] is True

    second = _run_program(tmp_path, appdata, merges=1)
    assert second["dialogs"] == [], "the choice is remembered after a restart"
    assert second["results"] == ["completed"]

    assert registry_tree(STITCHCUT_KEY) == registry_before
    assert sorted(p.name for p in data_dir.rglob("*.ini")) == []
