"""Test helpers that wait for the asynchronous parts of the views.

ffprobe never runs on the GUI thread: ``CutView.set_source`` and
``MergeView.set_files`` / ``add_files`` return at once and the metadata arrives later
through the Qt event loop.  Tests that read the result wait for it here.
The waiting (processEvents) lives in the tests, never in the application.
"""

from __future__ import annotations

import time

from PySide6.QtCore import QCoreApplication


def pump_until(predicate, timeout_s: float = 30.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.005)
    QCoreApplication.processEvents()
    return bool(predicate())


def wait_for_cut_source(view, timeout_s: float = 30.0):
    """Waits until CutView finished analysing the file given to set_source()."""
    assert pump_until(lambda: not view.is_probing_source, timeout_s), "CutView source probe did not finish"
    return view


def wait_for_merge_files(view, timeout_s: float = 30.0):
    """Waits until MergeView finished analysing every file of its list."""
    assert pump_until(lambda: not view.is_probing, timeout_s), "MergeView file probe did not finish"
    return view


def wait_for_command_built(queue_manager, timeout_s: float = 30.0) -> None:
    """Waits until the current task (if any) left the 'preparing' phase."""
    assert pump_until(lambda: not queue_manager._is_preparing(), timeout_s), "task still preparing"


def wait_for_task_started(queue_manager, task_id: str, timeout_s: float = 30.0) -> None:
    """Waits until the task left the 'preparing' phase (its FFmpeg command was built)."""
    assert pump_until(
        lambda: not queue_manager._is_preparing(task_id), timeout_s
    ), f"task {task_id} still preparing"


def run_now(queue_manager, task) -> str:
    """'Merge Now' / 'Cut Now' as the tabs do it: the task is added and only it is run."""
    task_id = queue_manager.add_task(task, run_now=False)
    queue_manager.run_tasks_now([task_id])
    return task_id


def wait_for_queue(queue_manager, timeout_ms: int = 15000) -> bool:
    """Waits until the queue has nothing running; True when it ended in time."""
    return pump_until(lambda: not queue_manager.is_running, timeout_ms / 1000)
