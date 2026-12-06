"""Opening a result that no longer exists from the history."""

from __future__ import annotations

from pathlib import Path

from stitchcut.core.models import (
    TaskStatus,
    TaskType,
)
from stitchcut.services.history_service import HistoryEntry, HistoryService
from stitchcut.ui.history_view import HistoryView


def test_opening_a_missing_result_from_the_history_says_so(tmp_path: Path) -> None:
    """Opening a missing result from the history says so.

    Earlier: HistoryView 'Open File' / 'Open Output Folder' silently do nothing when target is missing."""
    hs = HistoryService(config_dir=tmp_path)
    missing_output = tmp_path / "deleted_file.wav"
    entry = HistoryEntry(
        id="task_test_missing",
        timestamp="2026-10-28T12:00:00",
        task_type=TaskType.CUT,
        input_paths=[tmp_path / "source.wav"],
        output_path=missing_output,
        output_format="wav",
        status=TaskStatus.COMPLETED,
        execution_time_sec=1.5,
        command=["ffmpeg", "-i"],
    )
    hs.add_entry(entry)

    dialog_calls: list[str] = []
    hv = HistoryView(history_service=hs)
    try:
        # Select the entry in the table
        hv.table_history.selectRow(0)

        # Monkeypatch QMessageBox to see if user is informed
        from PySide6.QtWidgets import QMessageBox
        orig_warn = QMessageBox.warning

        def fake_warning(parent, title, msg, *args, **kwargs):
            dialog_calls.append(str(msg))
            return QMessageBox.StandardButton.Ok

        QMessageBox.warning = fake_warning
        try:
            hv._on_open_file_clicked()
            assert len(dialog_calls) > 0, (
                "Expected user notification when clicking 'Open File' on a nonexistent file, but action was silently ignored"
            )
        finally:
            QMessageBox.warning = orig_warn
    finally:
        hv.close()
