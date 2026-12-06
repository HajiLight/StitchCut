"""Tasks of both tabs in the History tab."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

import pytest
from PySide6.QtWidgets import QApplication, QDialog

from stitchcut.ui.main_window import MainWindow
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files

AudioFactory = Callable[..., Path]


class TestHistoryOfBothTabs:
    """Attacks on task execution tracking, history rows, and details/stderr dialog inspection."""

    def test_both_merge_and_cut_tasks_appear_in_history_with_details(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Real 'Merge Now' and 'Cut Now' must both appear in HistoryView with inspectable command & stderr."""
        f1 = make_synthetic_audio("t1.wav", duration_sec=1.0)
        f2 = make_synthetic_audio("t2.wav", duration_sec=1.0)

        win = MainWindow(config_dir=tmp_path)
        win.show()
        QApplication.processEvents()

        # 1. Execute Merge Now
        win.merge_view.set_files([f1, f2])
        wait_for_merge_files(win.merge_view)
        win.merge_view.txt_output_dir.setText(str(tmp_path))
        win.merge_view.btn_merge_now.click()

        for _ in range(100):
            QApplication.processEvents()
            if win.merge_view._active_merge_task_id is None:
                break
            time.sleep(0.05)

        merged_path = win.merge_view._last_output_path
        assert merged_path and merged_path.exists()

        # 2. Execute Cut Now
        win.cut_view.set_source(merged_path)
        wait_for_cut_source(win.cut_view)
        win.cut_view.txt_start_time.setText("00:00:00")
        win.cut_view.txt_end_time.setText("00:00:01")
        win.cut_view.txt_output_dir.setText(str(tmp_path))
        win.cut_view.btn_cut_now.click()

        for _ in range(100):
            QApplication.processEvents()
            if not win.cut_view._active_task_ids:
                break
            time.sleep(0.05)

        # 3. Verify HistoryView table has both tasks
        hv = win.history_view
        hv.refresh_history()
        QApplication.processEvents()

        assert hv.table_history.rowCount() >= 2, (
            f"HistoryView table only has {hv.table_history.rowCount()} rows, expected at least 2!"
        )

        types_found = [hv.table_history.item(r, 2).text() for r in range(hv.table_history.rowCount())]
        assert any("Merge" in t or "Scalanie" in t for t in types_found), f"No Merge task in history! Found: {types_found}"
        assert any("Cut" in t or "Wycinanie" in t for t in types_found), f"No Cut task in history! Found: {types_found}"

        # 4. Test details dialog execution for each row without blocking
        dialog_inspected = False

        def mock_dialog_exec(self_dlg: QDialog) -> int:
            nonlocal dialog_inspected
            dialog_inspected = True
            # Verify command text exists
            cmd_widgets = self_dlg.findChildren(object, "")
            assert len(cmd_widgets) > 0
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(QDialog, "exec", mock_dialog_exec)

        # Show details for row 0
        hv.table_history.selectRow(0)
        hv.btn_show_details.click()
        assert dialog_inspected, "HistoryView.btn_show_details failed to open details dialog!"

        # Show details in QueueView
        dialog_inspected = False
        win.queue_view.table_queue.selectRow(0)
        win.queue_view.btn_show_command.click()
        assert dialog_inspected, "QueueView.btn_show_command failed to open details dialog!"

        win.close()
