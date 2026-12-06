"""Finished background jobs leave memory.

Every read of a file list and every task left an object behind for as long as the program ran:
after 60 operations 23 to 39 objects under the queue and 4 to 14 in the Merge tab's list.

The Qt side was then removed, but the Python side of every job stayed for as long as the program
ran (found in hours of work, Stage 9): PySide kept the runnable given to the thread pool, and
QMetaMethod.fromSignal(job.finished) kept a hidden reference to the job (PySide6 6.12).  With
the job stayed what it held: its events (a kernel semaphore each, in CPython on Windows), its
cancel token and the finished ffprobe processes (a process handle each).  About 14 handles and
0.2 MB more after every task, for good.
"""

from __future__ import annotations

import gc
import os
from pathlib import Path
import shutil
import subprocess
import sys
import textwrap
import warnings
import weakref

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QThreadPool

from stitchcut.core.models import TaskStatus
from stitchcut.core.process_utils import AsyncJob, CancelToken, run_off_gui_thread, run_process, run_with_cancel_token
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source, wait_for_merge_files

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")
REPO_ROOT = Path(__file__).resolve().parents[2]


def jobs_under(parent: QObject) -> list[AsyncJob]:
    return parent.findChildren(AsyncJob)


def settle() -> None:
    """Runs what is waiting, deferred deletes included (they need their own event)."""
    for _ in range(5):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QCoreApplication.processEvents()


def test_a_finished_job_is_removed_and_its_result_was_delivered():
    owner = QObject()
    got: list[object] = []
    job = AsyncJob(lambda: 41 + 1, parent=owner)
    job.finished.connect(got.append)
    job.start()
    assert pump_until(lambda: got == [42], 10)
    settle()
    assert jobs_under(owner) == []
    assert job.outcome == 42 and job.is_finished


def test_a_failed_job_is_removed_and_its_error_was_delivered():
    owner = QObject()
    got: list[object] = []

    def explode() -> None:
        raise ValueError("x")

    job = AsyncJob(explode, parent=owner)
    job.failed.connect(got.append)
    job.start()
    assert pump_until(lambda: len(got) == 1, 10)
    settle()
    assert jobs_under(owner) == []
    assert isinstance(job.error, ValueError)


def test_a_job_awaited_with_join_keeps_its_result():
    job = AsyncJob(lambda: "wynik")
    job.start()
    job.join(10)
    assert job.outcome == "wynik"
    settle()
    job.join(1)
    assert job.outcome == "wynik" and job.error is None
    assert run_off_gui_thread(lambda: 7) == 7


def test_a_view_dropped_right_after_reading_its_files_does_not_crash(tmp_path):
    """The job's connection held the last reference to its parent: a real abort, of the whole process.

    A crash here ends the test run, which is why these steps run in a process of their own.
    """
    code = textwrap.dedent(
        """
        import sys
        from pathlib import Path
        from PySide6.QtCore import QCoreApplication, QEvent
        from PySide6.QtWidgets import QApplication
        app = QApplication(["x", "-platform", "offscreen"])
        from stitchcut.services.queue_manager import QueueManager
        from stitchcut.ui.merge_view import MergeView
        from tests.media_files import write_wav
        from tests.qt_wait import wait_for_merge_files
        folder = Path(sys.argv[1])
        def read_files():
            view = MergeView(queue_manager=QueueManager(config_dir=folder / "cfg"))
            view.set_files([write_wav(folder / "a.wav"), write_wav(folder / "b.wav")])
            wait_for_merge_files(view)
        for _ in range(5):
            read_files()
            for _ in range(5):
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                QCoreApplication.processEvents()
        """
    )
    env = dict(os.environ, PYTHONPATH=str(REPO_ROOT), QT_QPA_PLATFORM="offscreen")
    result = subprocess.run([sys.executable, "-c", code, str(tmp_path)], env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr[-800:]


def test_no_warning_about_jobs_without_receivers():
    job = AsyncJob(lambda: 1)
    job.start()
    job.join(10)
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        settle()


def test_sixty_operations_in_the_real_window_leave_nothing_behind(tmp_path):
    window = MainWindow(config_dir=tmp_path / "cfg")
    window.show()
    merge, cut, queue = window.merge_view, window.cut_view, window.queue_manager
    a, b = write_wav(tmp_path / "a.wav", seconds=2.0), write_wav(tmp_path / "b.wav", seconds=0.2)
    merge.txt_output_dir.setText(str(tmp_path))
    cut.txt_output_dir.setText(str(tmp_path))

    for round_number in range(20):
        merge.set_files([])
        merge.add_files([a, b])
        wait_for_merge_files(merge)
        merge.btn_merge_now.click()
        task = queue.get_tasks()[-1]
        assert pump_until(lambda: task.status is TaskStatus.COMPLETED and not queue.has_live_process, 30), task.error_message

        cut.set_source(a)
        wait_for_cut_source(cut)

        unreadable = tmp_path / f"zly_{round_number}.mp3"
        unreadable.write_bytes(b"to nie jest dzwiek" * 50)
        merge.add_files([unreadable])
        wait_for_merge_files(merge)

    settle()
    assert jobs_under(queue) == [], jobs_under(queue)
    assert jobs_under(queue._process_runner) == []
    assert jobs_under(merge) == []
    assert jobs_under(cut) == []
    assert merge._probe_jobs == []
    assert cut._source_probe_jobs == []
    # The unreadable files would be read again on the next activation of the window, in the next test.
    merge.set_files([])
    window.close()
    settle()
    assert QThreadPool.globalInstance().waitForDone(20000)
    settle()


def live(kind: type) -> int:
    gc.collect()
    return sum(1 for o in gc.get_objects() if isinstance(o, kind))


def test_a_finished_job_is_freed_with_its_token_and_its_child_process():
    owner = QObject()
    token = CancelToken()
    got: list[object] = []
    job = AsyncJob(run_with_cancel_token, token, lambda: run_process(["ffmpeg", "-version"], capture_output=True).returncode, parent=owner)
    job.finished.connect(got.append)
    job.start()
    assert pump_until(lambda: got == [0], 30)
    [process] = token._processes
    gone = [weakref.ref(job), weakref.ref(token), weakref.ref(process)]
    del job, token, process
    settle()
    gc.collect()
    assert [ref() is None for ref in gone] == [True, True, True], [type(ref()).__name__ for ref in gone if ref() is not None]


def test_many_tasks_in_the_real_window_keep_no_job_and_no_process(tmp_path):
    window = MainWindow(config_dir=tmp_path / "cfg")
    window.show()
    merge, cut, queue = window.merge_view, window.cut_view, window.queue_manager
    a, b = write_wav(tmp_path / "a.wav", seconds=2.0), write_wav(tmp_path / "b.wav", seconds=0.2)
    merge.txt_output_dir.setText(str(tmp_path / "out"))
    cut.txt_output_dir.setText(str(tmp_path / "out"))
    settle()
    jobs_before, processes_before = live(AsyncJob), live(subprocess.Popen)

    for _ in range(10):
        merge.set_files([])
        merge.add_files([a, b])
        wait_for_merge_files(merge)
        merge.btn_merge_now.click()
        task = queue.get_tasks()[-1]
        assert pump_until(lambda: task.status is TaskStatus.COMPLETED and not queue.has_live_process, 30), task.error_message
        cut.set_source(a)
        wait_for_cut_source(cut)
        cut.btn_cut_now.click()
        task = queue.get_tasks()[-1]
        assert pump_until(lambda: task.status is TaskStatus.COMPLETED and not queue.has_live_process and not cut._batch_active(), 30)

    settle()
    assert QThreadPool.globalInstance().waitForDone(20000)
    settle()
    # Before: about 7 jobs and 5 finished processes more after every round, for good.  The runner
    # keeps the cancel token of its last check until the next task: up to 3 processes.
    assert live(AsyncJob) - jobs_before <= 2
    assert live(subprocess.Popen) - processes_before <= 3
    merge.set_files([])
    window.close()
    settle()
