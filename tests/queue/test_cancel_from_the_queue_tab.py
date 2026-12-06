"""Cancelling a running task from the Queue tab."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from stitchcut.core.models import TaskStatus
from stitchcut.ui.main_window import MainWindow
from tests.qt_wait import wait_for_merge_files

AudioFactory = Callable[..., Path]


class TestCancelFromTheQueueTab:
    """Deep Behavioral Attack 5: In-flight task cancellation from QueueView."""

    def test_inflight_task_cancellation_from_queue_view(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Cancelling an active task in QueueView must set CANCELLED status, record history, and unlock UI."""
        monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)

        f1 = make_synthetic_audio("longA.wav", duration_sec=5.0)
        f2 = make_synthetic_audio("longB.wav", duration_sec=5.0)

        win = MainWindow(config_dir=tmp_path)
        win.show()
        QApplication.processEvents()

        win.merge_view.set_files([f1, f2])
        wait_for_merge_files(win.merge_view)
        win.merge_view.txt_output_dir.setText(str(tmp_path))
        win.merge_view.btn_add_to_queue.click()

        qv = win.queue_view
        assert qv.table_queue.rowCount() == 1
        assert qv.btn_start_queue.isEnabled()
        assert not qv.btn_cancel_task.isEnabled()

        # Start queue
        qv.btn_start_queue.click()
        QApplication.processEvents()

        # In-flight cancellation
        assert qv.btn_cancel_task.isEnabled()
        qv.btn_cancel_task.click()
        QApplication.processEvents()

        # Wait for cancellation
        for _ in range(60):
            QApplication.processEvents()
            if not win.queue_manager.is_running:
                break
            time.sleep(0.05)

        tasks = win.queue_manager.get_tasks()
        assert len(tasks) == 1
        assert tasks[0].status == TaskStatus.CANCELLED, (
            f"Expected CANCELLED status, got {tasks[0].status}"
        )

        # Controls must be unlocked
        assert qv.btn_start_queue.isEnabled()
        assert not qv.btn_cancel_task.isEnabled()

        # Task must be recorded in HistoryView
        win.history_view.refresh_history()
        hist = win.history_service.get_entries()
        assert len(hist) >= 1
        assert hist[0].status == TaskStatus.CANCELLED

        win.close()
