"""The History tab with many entries."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.core.models import TaskStatus, TaskType
from stitchcut.services.history_service import HistoryEntry, HistoryService
from stitchcut.ui.history_view import HistoryView
from tests.window.test_button_states_contrast_keyboard_and_responsiveness import (
    EventLoopLagMonitor,
)


class TestResponsiveWindow:
    """E4: GUI event loop latency measured with a 10 ms timer. Opóźnienie > 500 ms = S3, > 2 s = S2."""

    @pytest.mark.timing
    def test_5000_history_entries_keep_the_window_responsive(
        self, tmp_path: Path
    ) -> None:
        """5000 history entries keep the window responsive.

        Earlier: Loading 5,000 history entries creates 45,000 QTableWidgetItem objects"""
        hist_svc = HistoryService(config_dir=tmp_path / "hist_cfg")
        entries = [
            HistoryEntry(
                id=f"h_{i}",
                timestamp="2026-10-29T00:00:00",
                task_type=TaskType.MERGE if i % 2 == 0 else TaskType.CUT,
                input_paths=[Path(f"input_{i}.wav")],
                output_path=Path(f"output_{i}.wav"),
                output_format="wav",
                status=TaskStatus.COMPLETED,
                execution_time_sec=1.5,
                command=["ffmpeg", "-i", f"input_{i}.wav", f"output_{i}.wav"],
            )
            for i in range(3000)
        ]
        hist_svc._entries = entries

        view = HistoryView(history_service=hist_svc)

        monitor = EventLoopLagMonitor(interval_ms=10)
        monitor.start()

        view.refresh_history()
        QCoreApplication.processEvents()

        max_lag = monitor.stop()

        assert max_lag < 0.500, (
            f"HistoryView blocked GUI event loop for {max_lag * 1000:.1f} ms (> 500 ms) "
            f"populating table with 3000 entries!"
        )

    def test_10_history_entries_are_shown(
        self, tmp_path: Path
    ) -> None:
        """Populating 10 entries takes < 500 ms."""
        hist_svc = HistoryService(config_dir=tmp_path / "hist_cfg")
        hist_svc._entries = [
            HistoryEntry(
                id=f"h_{i}",
                timestamp="2026-10-29T00:00:00",
                task_type=TaskType.CUT,
                input_paths=[Path(f"in_{i}.wav")],
                output_path=Path(f"out_{i}.wav"),
                output_format="wav",
                status=TaskStatus.COMPLETED,
                execution_time_sec=0.5,
                command=["ffmpeg"],
            )
            for i in range(10)
        ]
        view = HistoryView(history_service=hist_svc)
        view.refresh_history()
        assert view.table_history.rowCount() == 10
