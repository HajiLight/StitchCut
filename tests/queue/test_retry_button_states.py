"""The Retry button of the Queue tab."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QApplication

from stitchcut.core.models import (
    TaskItem,
    TaskStatus,
    TaskType,
)
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.queue_view import QueueView


class TestQueueRetryButton:
    """Attacks QueueView: btn_retry_task must be disabled for COMPLETED/RUNNING tasks."""

    def test_queue_view_retry_button_disabled_for_completed_or_running_tasks(
        self, tmp_path: Path
    ) -> None:
        qm = QueueManager(config_dir=tmp_path)
        qv = QueueView(queue_manager=qm)
        qv.show()
        QApplication.processEvents()

        t_completed = TaskItem(
            task_id="t_done",
            task_type=TaskType.CUT,
            status=TaskStatus.COMPLETED,
            source_description="done.wav",
            target_description="done_out.wav",
        )
        t_failed = TaskItem(
            task_id="t_fail",
            task_type=TaskType.CUT,
            status=TaskStatus.FAILED,
            source_description="fail.wav",
            target_description="fail_out.wav",
        )
        qm._tasks = [t_completed, t_failed]
        qv._refresh_table()
        QApplication.processEvents()

        # Select completed task
        qv.table_queue.selectRow(0)
        QApplication.processEvents()
        assert qv.btn_retry_task.isEnabled() is False, (
            "btn_retry_task is enabled for COMPLETED task!"
        )

        # Select failed task
        qv.table_queue.selectRow(1)
        QApplication.processEvents()
        assert qv.btn_retry_task.isEnabled() is True, (
            "btn_retry_task is disabled for FAILED task!"
        )
        qv.close()
