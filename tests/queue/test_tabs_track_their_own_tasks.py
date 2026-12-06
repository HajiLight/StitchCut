"""Views track their own tasks and never block or act on someone else's.

Real MergeView / CutView, real QueueManager + runner + FFmpeg, real Qt event loop.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import time

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

from stitchcut.core.models import (
    AudioOutputConfig,
    AudioOutputFormat,
    CutMode,
    CutTaskConfig,
    TaskItem,
    TaskStatus,
    TaskType,
    TimeRange,
)
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.merge_view import MergeView
from stitchcut.ui.queue_view import QueueView
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files, wait_for_task_started


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(["stitchcut_test", "-platform", "offscreen"])


def _pump_until(predicate, timeout_s: float = 60.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def _wav(path: Path, seconds: float, freq: int = 440) -> Path:
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}",
                    "-c:a", "pcm_s16le", str(path)], check=True)
    return path


def _foreign_cut_task(src: Path, out: Path, end_s: float) -> TaskItem:
    """A task the user queued elsewhere (e.g. from an earlier session / another view)."""
    return TaskItem(
        task_id="",
        task_type=TaskType.CUT,
        source_description=src.name,
        target_description=out.name,
        output_path=out,
        cut_config=CutTaskConfig(source_path=src, time_range=TimeRange(start_seconds=0.0, end_seconds=end_s),
                                 output_path=out, cut_mode=CutMode.AUDIO_EXTRACT,
                                 output_config=AudioOutputConfig(format=AudioOutputFormat.MP3)),
    )


def _merge_view_with_files(tmp_path: Path, qm: QueueManager) -> MergeView:
    files = [_wav(tmp_path / f"m{i}.wav", 1.0, 300 + 100 * i) for i in range(2)]
    view = MergeView(queue_manager=qm)
    view.set_files(files)
    wait_for_merge_files(view)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    (tmp_path / "out").mkdir(exist_ok=True)
    assert view.btn_merge_now.isEnabled()
    return view


def _cut_view_with_source(tmp_path: Path, qm: QueueManager, seconds: float = 3.0) -> CutView:
    src = _wav(tmp_path / "cut_src.wav", seconds)
    view = CutView(queue_manager=qm)
    view.set_source(src)
    wait_for_cut_source(view)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    (tmp_path / "out").mkdir(exist_ok=True)
    return view


# --------------------------------------------------------------------------- #
# 1. An id the queue no longer knows must not block the view
# --------------------------------------------------------------------------- #

def test_merge_view_unlocks_after_failed_task_is_removed_from_queue(tmp_path, qapp):
    """Regression guard.  Did NOT reproduce on real Qt before the fix: every user action
    in MergeView first calls _reset_completed_state(), which forgets the task id."""
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = _merge_view_with_files(tmp_path, qm)
    try:
        view._files[1].unlink()  # the user deleted a source file after adding it
        view.btn_merge_now.click()
        task_id = view._active_merge_task_id
        assert _pump_until(lambda: qm.get_task(task_id).status not in (TaskStatus.PENDING, TaskStatus.RUNNING))
        assert qm.get_task(task_id).status == TaskStatus.FAILED

        queue_tab = QueueView(queue_manager=qm)  # Queue tab: the failed task is removed
        queue_tab.table_queue.selectRow(0)
        queue_tab.btn_remove_task.click()
        assert qm.get_task(task_id) is None
        QCoreApplication.processEvents()
        _wav(view._files[1], 1.0, 400)  # the user puts the file back ...
        # ... and changes the sort order (any action that refreshes the view)
        view.combo_sort.setCurrentIndex((view.combo_sort.currentIndex() + 1) % view.combo_sort.count())
        assert view.btn_add_files.isEnabled(), "view stays locked by a task the queue no longer has"
        assert view.btn_merge_now.isEnabled()
    finally:
        view.deleteLater()


def test_cut_view_unlocks_after_clear_finished(tmp_path, qapp):
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = _cut_view_with_source(tmp_path, qm, seconds=3.0)
    try:
        good = TimeRange(start_seconds=0.0, end_seconds=1.0)
        beyond_end = TimeRange(start_seconds=100.0, end_seconds=101.0)  # fails validation
        view._enqueue_range_list([good, beyond_end], run_now=True)
        ids = list(view._active_task_ids)
        assert _pump_until(lambda: all(qm.get_task(i).status not in (TaskStatus.PENDING, TaskStatus.RUNNING) for i in ids))
        assert {qm.get_task(i).status for i in ids} == {TaskStatus.COMPLETED, TaskStatus.FAILED}

        qm.clear_finished_tasks()  # Queue tab: "Clear finished" removes the completed one
        QCoreApplication.processEvents()
        view.set_source(view._source_path)  # any later refresh of the view
        wait_for_cut_source(view)
        assert view.btn_choose_source.isEnabled(), "view stays locked by a task the queue no longer has"
        assert view.btn_cut_now.isEnabled()
    finally:
        view.deleteLater()


# --------------------------------------------------------------------------- #
# 2. "Cancel" cancels the view's own task, not whatever runs now
# --------------------------------------------------------------------------- #

def test_merge_cancel_does_not_cancel_foreign_running_task(tmp_path, qapp):
    qm = QueueManager(config_dir=tmp_path / "cfg")
    long_src = _wav(tmp_path / "long.wav", 120.0)
    foreign_id = qm.add_task(_foreign_cut_task(long_src, tmp_path / "foreign.mp3", 110.0))
    qm.start_queue()  # user pressed Start in the Queue tab
    wait_for_task_started(qm, foreign_id)
    assert qm.get_task(foreign_id).status == TaskStatus.RUNNING
    view = _merge_view_with_files(tmp_path, qm)
    try:
        view.btn_merge_now.click()
        own_id = view._active_merge_task_id
        assert qm.get_task(own_id).status == TaskStatus.PENDING

        view.btn_cancel.click()
        assert qm.get_task(foreign_id).status == TaskStatus.RUNNING, "Cancel in Merge stopped another task"
        assert qm.get_task(own_id).status == TaskStatus.CANCELLED
    finally:
        qm.cancel_task(foreign_id)
        _pump_until(lambda: not qm.has_live_process)
        view.deleteLater()


def test_cut_cancel_does_not_cancel_foreign_running_task(tmp_path, qapp):
    qm = QueueManager(config_dir=tmp_path / "cfg")
    long_src = _wav(tmp_path / "long.wav", 120.0)
    foreign_id = qm.add_task(_foreign_cut_task(long_src, tmp_path / "foreign.mp3", 110.0))
    qm.start_queue()
    wait_for_task_started(qm, foreign_id)
    assert qm.get_task(foreign_id).status == TaskStatus.RUNNING
    view = _cut_view_with_source(tmp_path, qm)
    try:
        view._enqueue_range_list([TimeRange(start_seconds=0.0, end_seconds=1.0)], run_now=True)
        own_ids = list(view._active_task_ids)
        assert all(qm.get_task(i).status == TaskStatus.PENDING for i in own_ids)

        view.btn_cancel.click()
        assert qm.get_task(foreign_id).status == TaskStatus.RUNNING, "Cancel in Cut stopped another task"
        assert all(qm.get_task(i).status == TaskStatus.CANCELLED for i in own_ids)
    finally:
        qm.cancel_task(foreign_id)
        _pump_until(lambda: not qm.has_live_process)
        view.deleteLater()


# --------------------------------------------------------------------------- #
# 3. "Merge now" / "Cut now" runs only what the user started
# --------------------------------------------------------------------------- #

def _track_started(qm: QueueManager) -> list[str]:
    started: list[str] = []
    qm.task_started.connect(lambda t: started.append(t.task_id))
    return started


def test_merge_now_does_not_start_other_pending_tasks(tmp_path, qapp):
    qm = QueueManager(config_dir=tmp_path / "cfg")
    other_src = _wav(tmp_path / "other.wav", 2.0)
    other_id = qm.add_task(_foreign_cut_task(other_src, tmp_path / "other.mp3", 2.0))  # "Add to queue", not started
    started = _track_started(qm)
    view = _merge_view_with_files(tmp_path, qm)
    try:
        view.btn_merge_now.click()
        own_id = view._active_merge_task_id
        assert _pump_until(lambda: qm.get_task(own_id).status not in (TaskStatus.PENDING, TaskStatus.RUNNING))
        assert qm.get_task(own_id).status == TaskStatus.COMPLETED, qm.get_task(own_id).error_message
        _pump_until(lambda: not qm.has_live_process, timeout_s=5)
        assert other_id not in started, "Merge now also ran a task the user only queued"
        assert qm.get_task(other_id).status == TaskStatus.PENDING
    finally:
        view.deleteLater()


def test_cut_now_does_not_start_other_pending_tasks(tmp_path, qapp):
    qm = QueueManager(config_dir=tmp_path / "cfg")
    other_src = _wav(tmp_path / "other.wav", 2.0)
    other_id = qm.add_task(_foreign_cut_task(other_src, tmp_path / "other.mp3", 2.0))
    started = _track_started(qm)
    view = _cut_view_with_source(tmp_path, qm)
    try:
        view._enqueue_range_list([TimeRange(start_seconds=0.0, end_seconds=1.0)], run_now=True)
        own_ids = list(view._active_task_ids)
        assert _pump_until(lambda: all(qm.get_task(i).status not in (TaskStatus.PENDING, TaskStatus.RUNNING) for i in own_ids))
        _pump_until(lambda: not qm.has_live_process, timeout_s=5)
        assert other_id not in started, "Cut now also ran a task the user only queued"
        assert qm.get_task(other_id).status == TaskStatus.PENDING
    finally:
        view.deleteLater()


def test_start_queue_still_runs_everything(tmp_path, qapp):
    """The Queue tab's Start keeps running all pending tasks in order."""
    qm = QueueManager(config_dir=tmp_path / "cfg")
    ids = [qm.add_task(_foreign_cut_task(_wav(tmp_path / f"s{i}.wav", 1.0), tmp_path / f"s{i}.mp3", 1.0)) for i in range(2)]
    qm.start_queue()
    assert _pump_until(lambda: all(qm.get_task(i).status == TaskStatus.COMPLETED for i in ids)), \
        [qm.get_task(i).status for i in ids]
