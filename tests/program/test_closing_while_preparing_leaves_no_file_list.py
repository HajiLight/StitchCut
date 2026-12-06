"""Closing the window while a merge is being prepared leaves no list of the user's files behind.

Redteam 3, C-03: the merge list (concat_*.txt, with the full paths of the user's files) is
written at the end of the preparing phase, on a worker thread.  Closing the window during that
phase cancelled the task, but the worker went on, wrote the list after the window was gone, and
nobody removed it: 2 of 2 closes left one in the data folder for good, and the next start did
not remove it either (nor one left by a kill at that moment).  Now the worker removes what it
wrote when the task was cancelled, and every start removes such lists.

The close is real: a separate program with the real window, ending the way the program does.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import textwrap

import pytest

from stitchcut.services.workspace import WorkspaceService
from tests.media_files import write_wav

REPO_ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")

_CLOSE_WHILE_PREPARING = textwrap.dedent(
    """
    import sys, time
    from pathlib import Path
    from PySide6.QtWidgets import QApplication, QMessageBox
    app = QApplication(["x", "-platform", "offscreen"])
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)  # "exit and cancel": yes
    from stitchcut.core.models import MergeTaskConfig, TaskItem, TaskType
    from stitchcut.ui.main_window import MainWindow
    config, out = Path(sys.argv[1]), Path(sys.argv[2])
    inputs = tuple(sorted(Path(sys.argv[3]).glob("*.wav")))
    window = MainWindow(config_dir=config)
    window.show()
    qm = window.queue_manager
    qm.add_task(TaskItem("t1", TaskType.MERGE, "[n]", "x.wav", merge_config=MergeTaskConfig(input_paths=inputs, output_path=out)))
    qm.start_queue()
    end = time.monotonic() + 0.3
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    print("PREPARING" if qm._is_preparing() else "NOT PREPARING", flush=True)
    window.close()
    app.processEvents()
    """
)


def file_lists(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.name.startswith(("concat_", "filter_")))


def test_closing_during_preparation_leaves_no_list_after_the_program_ends(tmp_path):
    sources = tmp_path / "sources"
    sources.mkdir()
    for i in range(40):
        write_wav(sources / f"{i:02d}.wav", seconds=0.1)
    config = tmp_path / "cfg"
    result = subprocess.run(
        [sys.executable, "-c", _CLOSE_WHILE_PREPARING, str(config), str(tmp_path / "out.wav"), str(sources)],
        capture_output=True, text=True, timeout=180,
        env=dict(os.environ, PYTHONPATH=str(REPO_ROOT), QT_QPA_PLATFORM="offscreen"),
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert "PREPARING" in result.stdout.split(), "closed too late to test the preparing phase"
    assert file_lists(config) == []
    assert not (tmp_path / "out.wav").exists()


def test_a_cancel_while_the_list_is_written_removes_it_on_the_worker(tmp_path, monkeypatch):
    """The other moment of a close: the list is on disk already when the cancel comes."""
    import threading

    from stitchcut.core.models import MergeTaskConfig, TaskItem, TaskType
    from stitchcut.services import queue_manager as qm_module

    cancelled = threading.Event()
    real_build = qm_module.build_merge_command
    written: list[Path] = []

    def build_then_window_closes(*args, **kwargs):
        cmd = real_build(*args, **kwargs)
        written.append(cmd.concat_file_path)
        cancelled.set()
        return cmd

    monkeypatch.setattr(qm_module, "build_merge_command", build_then_window_closes)
    inputs = tuple(write_wav(tmp_path / f"{i}.wav", seconds=0.1) for i in range(3))
    task = TaskItem("t1", TaskType.MERGE, "[3]", "x.wav", merge_config=MergeTaskConfig(input_paths=inputs, output_path=tmp_path / "x.wav"))
    config = tmp_path / "cfg"
    config.mkdir()
    with pytest.raises(Exception):
        qm_module.QueueManager._build_command(task, shutil.which("ffmpeg"), config, cancelled)
    assert written and written[0] is not None and written[0].parent == config
    assert file_lists(config) == []


def test_a_start_removes_the_lists_left_by_a_kill_and_nothing_else(tmp_path):
    own = ["concat_d72f5a90.txt", "filter_0123abcd.txt"]
    others = ["concat_notes.txt", "concat_d72f5a90.txt.bak", "my_concat_d72f5a90.txt", "concat_d72f5a9.txt", "history.json"]
    for name in own + others:
        (tmp_path / name).write_text("file 'C:/Music/private.wav'\n", encoding="utf-8")
    WorkspaceService(config_dir=tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(others)


def test_a_start_with_no_data_folder_yet_is_fine(tmp_path):
    WorkspaceService(config_dir=tmp_path / "not_there")
