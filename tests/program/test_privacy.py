"""What the program writes and starts while it works, and that it sends nothing.

The README promises local work without network requests.  A separate process runs the real
``stitchcut.main.main`` with its own data folder (the same override the release package honours,
WIN_PD_OVERRIDE_LOCAL_APPDATA), merges two files and cuts one through the window with the real
FFmpeg, and closes.  A Python audit hook records every socket, every started process, every file
opened for writing, every rename and every registry call made from Python.
"""

from __future__ import annotations

import json
import os
import shlex
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                                reason="ffmpeg/ffprobe not available")

_SCRIPT = r'''
import json, os, sys
events = []
def hook(name, args):
    if name.startswith(("socket.", "urllib.", "http.", "ftplib.", "smtplib.", "winreg.", "webbrowser")):
        events.append([name, repr(args)[:300]])
    elif name == "subprocess.Popen":
        events.append([name, str(args[0]), [str(a) for a in (args[1] if isinstance(args[1], (list, tuple)) else [args[1]])][:3]])
    elif name == "open":
        path, mode, flags = args
        writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
            isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT))
        if writing and not isinstance(path, int):
            events.append([name, os.fspath(path)])
    elif name in ("os.rename", "os.replace", "os.mkdir", "shutil.copyfile"):
        events.append([name, os.fspath(args[1] if name != "os.mkdir" else args[0])])
sys.addaudithook(hook)

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from pathlib import Path
from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import QApplication, QDialog
work = Path(sys.argv[1])
QSettings.setDefaultFormat(QSettings.Format.IniFormat)  # QSettings() would write to the real registry
QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(work / "qsettings"))
app = QApplication(["stitchcut", "-platform", "offscreen"])
from stitchcut import main as app_main
from stitchcut.core.models import TaskStatus
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source, wait_for_merge_files

out = work / "wyniki"
out.mkdir()
inputs = [write_wav(work / "wejscie" / n, seconds=0.5) for n in ("a.wav", "b.wav")]
events.clear()  # from here on, only what the program does
done = {}

def drive():
    for widget in app.topLevelWidgets():
        if isinstance(widget, QDialog) and widget.isVisible():
            widget.reject()
    window = next(w for w in app.topLevelWidgets() if isinstance(w, MainWindow))
    merge = window.merge_view
    merge.add_files(inputs)
    wait_for_merge_files(merge)
    merge.txt_output_dir.setText(str(out))
    merge.btn_merge_now.click()
    qm = window.queue_manager
    task = qm.get_tasks()[-1]
    assert pump_until(lambda: task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) and not qm.has_live_process, 60)
    done["merge"] = [task.status.value, task.error_message]
    cut = window.cut_view
    cut.set_source(inputs[0])
    wait_for_cut_source(cut)
    cut.txt_output_dir.setText(str(out))
    cut.txt_start_time.setText("0")
    cut.txt_end_time.setText("0.25")
    cut.btn_cut_now.click()
    assert pump_until(lambda: not qm.is_running and not cut._batch_active() and qm.get_tasks()[-1] is not task, 60)
    cut_task = qm.get_tasks()[-1]
    assert pump_until(lambda: cut_task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED), 60)
    done["cut"] = [cut_task.status.value, cut_task.error_message]
    window.close()
    app.quit()

QTimer.singleShot(0, drive)
code = app_main.main(["stitchcut"])
done["exit"] = code
done["outputs"] = sorted(p.name for p in out.iterdir())
(work / "events.json").write_text(json.dumps({"events": events, "done": done}), encoding="utf-8")
'''


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    work = tmp_path_factory.mktemp("privacy")
    appdata = work / "LocalAppData"
    appdata.mkdir()
    env = dict(os.environ, WIN_PD_OVERRIDE_LOCAL_APPDATA=str(appdata), PYTHONDONTWRITEBYTECODE="1")
    res = subprocess.run([sys.executable, "-B", "-c", _SCRIPT, str(work)], cwd=REPO_ROOT, env=env,
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    assert res.returncode == 0, res.stderr[-3000:]
    data = json.loads((work / "events.json").read_text(encoding="utf-8"))
    return work, appdata / "StitchCut" / "StitchCut", data


def test_the_work_itself_succeeded(run):
    _, _, data = run
    done = data["done"]
    assert done["merge"][0] == "completed", done
    assert done["cut"][0] == "completed", done
    assert done["exit"] == 0
    assert len(done["outputs"]) == 2, done["outputs"]


def test_nothing_opens_a_network_connection_or_touches_the_registry(run):
    _, _, data = run
    assert [e for e in data["events"] if e[0].startswith(("socket.", "urllib.", "http.", "ftplib.", "smtplib.",
                                                          "webbrowser", "winreg."))] == []


def test_the_only_programs_started_are_ffmpeg_and_ffprobe(run):
    _, _, data = run
    # Python passes the command line as one string on Windows; FFmpeg's work itself runs through
    # QProcess, which a Python hook does not see (its command is in the history instead).
    started = {Path(shlex.split(e[2][0], posix=False)[0].strip('"')).stem.casefold()
               for e in data["events"] if e[0] == "subprocess.Popen"}
    assert started, "the probe and the work must have started FFmpeg"
    assert started <= {"ffmpeg", "ffprobe"}, started


def test_files_are_written_only_in_the_data_folder_and_the_output_folder(run):
    work, data_dir, data = run
    # data_dir.parent: the "StitchCut" folder above the data folder is made with it.
    allowed = [data_dir.resolve(), data_dir.parent.resolve(), (work / "wyniki").resolve()]
    written = {Path(e[1]).resolve() for e in data["events"]
               if e[0] in ("open", "os.rename", "os.replace", "os.mkdir") and e[1].casefold() != os.devnull.casefold()}
    assert written
    outside = [p for p in written if not any(p == a or a in p.parents for a in allowed)]
    assert outside == []


def test_the_data_folder_holds_what_the_readme_lists(run):
    _, data_dir, _ = run
    names = sorted(p.relative_to(data_dir).as_posix() for p in data_dir.rglob("*") if p.is_file())
    # Listed in README ("Privacy"); the lock file of the running copy is gone after a normal exit.
    assert set(names) <= {"history.json", "queue_state.json", "workspace.json", "logs/stitchcut.log", "crash.log"}, names
    assert {"history.json", "queue_state.json", "workspace.json", "logs/stitchcut.log"} <= set(names), names
    history = (data_dir / "history.json").read_text(encoding="utf-8")
    assert "a.wav" in history  # full paths of the files are kept, as the README says
