"""The safeguards of tests/conftest.py work, and they do not hide errors of the program.

conftest.py gives every test its own data folder, answers the conversion plan window, blocks
opening files in Explorer, collects garbage only on the window thread and checks the registry.
The first tests check that these are really in place.  The last one runs the real program in its
own process, without conftest.py and with Python's usual garbage collector (thresholds lowered so
that it really runs on the worker threads too): a merge, a cut and a clean end.
"""

from __future__ import annotations

import gc
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading

import platformdirs
import pytest
from PySide6.QtWidgets import QDialog

import stitchcut.core.process_utils as process_utils
import stitchcut.services.os_utils as os_utils
from stitchcut.ui.conversion_plan_dialog import ConversionPlanDialog
from tests.media_files import write_wav
from tests.qt_wait import pump_until

REPO_ROOT = Path(__file__).resolve().parents[2]
GUARDS = (
    "registry_is_left_as_it_was",
    "isolate_qt_application_language",
    "isolate_program_wide_settings",
    "protect_windows_gui_processes_and_clean_handles",
)


def test_every_test_gets_the_guards(request):
    assert set(GUARDS) <= set(request.fixturenames)


def test_files_and_folders_are_not_opened_for_real(tmp_path):
    target = write_wav(tmp_path / "plik.wav")
    # Checked before anything is called: with the real functions the file would really be opened.
    # The replacements are defined in conftest.py; anything else may be the real function.
    replaced_here = ("tests.conftest", "conftest")
    if hasattr(os, "startfile"):
        assert os.startfile.__module__ in replaced_here, "the real os.startfile is in place"
    for module in (process_utils, os_utils):
        assert module.launch_gui.__module__ in replaced_here, f"{module.__name__}.launch_gui is the real one"
    if hasattr(os, "startfile"):
        assert os.startfile(str(target)) is None
    for module in (process_utils, os_utils):
        assert type(module.launch_gui(["explorer", str(target)])).__name__ == "MagicMock"


def test_the_data_folder_is_the_one_of_this_run(tmp_path_factory):
    folder = Path(platformdirs.user_data_dir("StitchCut", "StitchCut"))
    assert folder.is_relative_to(tmp_path_factory.getbasetemp()), folder


def test_the_plan_window_answers_continue_without_being_shown():
    assert ConversionPlanDialog.exec(None) == QDialog.DialogCode.Accepted


def test_the_garbage_collector_runs_only_on_the_window_thread():
    assert not gc.isenabled(), "the automatic collector would run on whichever thread allocates"
    threads: list[int] = []

    def seen(phase, info):
        if phase == "start":
            threads.append(threading.get_ident())

    gc.callbacks.append(seen)
    try:
        garbage = []
        for _ in range(gc.get_threshold()[0] * 2):
            cycle = []
            cycle.append(cycle)
            garbage.append(cycle)
        del garbage
        assert pump_until(lambda: bool(threads), 10), "the timer of conftest.py did not collect"
    finally:
        gc.callbacks.remove(seen)
    assert set(threads) == {threading.main_thread().ident}


_PROGRAM = r'''
import gc, json, sys
from pathlib import Path
gc.set_threshold(50, 5, 5)  # the usual collector, made to run often, also on worker threads
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog
app = QApplication(["stitchcut", "-platform", "offscreen"])
from stitchcut import main as app_main
from stitchcut.core.models import TaskStatus
from stitchcut.ui.main_window import MainWindow
from tests.qt_wait import pump_until, wait_for_cut_source, wait_for_merge_files

work = Path(sys.argv[1])
seen = {"results": [], "collections": 0}
gc.callbacks.append(lambda phase, info: seen.__setitem__("collections", seen["collections"] + (phase == "start")))

def finished(qm, count):
    assert pump_until(lambda: len(qm.get_tasks()) > count, 30)
    task = qm.get_tasks()[-1]
    assert pump_until(lambda: task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) and not qm.has_live_process, 60)
    return task

def drive():
    for widget in app.topLevelWidgets():
        if isinstance(widget, QDialog) and widget.isVisible():
            widget.reject()
    window = next(w for w in app.topLevelWidgets() if isinstance(w, MainWindow))
    qm = window.queue_manager
    merge = window.merge_view
    merge.set_files([work / "a.wav", work / "b.wav"])
    wait_for_merge_files(merge)
    merge.txt_output_dir.setText(str(work / "wyniki"))
    count = len(qm.get_tasks())
    merge.btn_merge_now.click()
    seen["results"].append(finished(qm, count).status.value)
    cut = window.cut_view
    cut.set_source(work / "a.wav")
    wait_for_cut_source(cut)
    cut.txt_output_dir.setText(str(work / "wyniki"))
    cut.txt_start_time.setText("00:00:00.5")
    cut.txt_end_time.setText("00:00:01.5")
    count = len(qm.get_tasks())
    cut.btn_cut_now.click()
    seen["results"].append(finished(qm, count).status.value)
    window.close()
    app.quit()

QTimer.singleShot(0, drive)
seen["exit"] = app_main.main(["stitchcut"])
(work / "seen.json").write_text(json.dumps(seen), encoding="utf-8")
'''


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")
def test_the_real_program_with_the_usual_garbage_collector_merges_cuts_and_ends_cleanly(tmp_path):
    work = tmp_path / "praca"
    write_wav(work / "a.wav", seconds=2.0, rate=44100, channels=2)
    write_wav(work / "b.wav", seconds=2.0, rate=44100, channels=2)
    env = dict(os.environ, WIN_PD_OVERRIDE_LOCAL_APPDATA=str(tmp_path / "appdata"), QT_QPA_PLATFORM="offscreen",
               PYTHONDONTWRITEBYTECODE="1", PYTHONFAULTHANDLER="1")
    res = subprocess.run([sys.executable, "-B", "-c", _PROGRAM, str(work)], cwd=REPO_ROOT, env=env,
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    assert res.returncode == 0, res.stderr[-3000:]
    assert "Traceback" not in res.stderr and "Fatal Python error" not in res.stderr, res.stderr[-3000:]
    seen = json.loads((work / "seen.json").read_text(encoding="utf-8"))
    assert seen["exit"] == 0
    assert seen["results"] == ["completed", "completed"]
    assert seen["collections"] > 0, "the collector never ran in the child process"
    assert len(list((work / "wyniki").glob("*.wav"))) == 2
