"""The history records the details of merges, cuts and failures."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from stitchcut.core.models import (
    CutMode,
    CutTaskConfig,
    MergeTaskConfig,
    TaskItem,
    TaskStatus,
    TaskType,
    TimeRange,
)
from stitchcut.services.history_service import HistoryService
from stitchcut.services.queue_manager import QueueManager
from tests.qt_wait import run_now, wait_for_queue

AudioFactory = Callable[..., Path]


class TestHistoryServiceRecording:
    """Verifies that both MERGE and CUT tasks are recorded into HistoryService with full audit details."""

    def test_merge_task_recorded_with_full_cmd_duration_and_log(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Executing a MERGE task via QueueManager must record a complete HistoryEntry in HistoryService."""
        f1 = make_synthetic_audio("input_1.wav", duration_sec=2.0)
        f2 = make_synthetic_audio("input_2.wav", duration_sec=2.0)
        merged_out = tmp_path / "merged_history_test.wav"

        hs = HistoryService(config_dir=tmp_path)
        qm = QueueManager(config_dir=tmp_path, history_service=hs)

        task = TaskItem(
            task_id="merge-audit-1",
            task_type=TaskType.MERGE,
            source_description="input_1.wav + input_2.wav",
            target_description="merged_history_test.wav",
            merge_config=MergeTaskConfig(input_paths=(f1, f2), output_path=merged_out),
        )

        run_now(qm, task)
        finished = wait_for_queue(qm, timeout_ms=15000)
        assert finished, "Queue execution timed out"

        # Inspect HistoryService entries
        entries = hs.get_entries()
        assert len(entries) == 1, f"Expected 1 history entry, got {len(entries)}"
        entry = entries[0]

        assert entry.id == "merge-audit-1"
        assert entry.task_type == TaskType.MERGE
        assert entry.status == TaskStatus.COMPLETED
        assert entry.output_format == "wav"
        assert entry.output_path == merged_out
        assert len(entry.input_paths) == 2

        # Verify command, duration, and log
        assert len(entry.command) >= 5
        assert entry.command[0] == "ffmpeg"
        assert "concat" in entry.command
        assert entry.execution_time_sec > 0.0, "Execution time was not measured"
        assert len(entry.stderr_log) > 0, "FFmpeg stderr log was not captured in HistoryEntry"
        assert entry.error_message is None

    def test_cut_task_recorded_with_full_details_and_time_range(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Executing a CUT task via QueueManager must record time_range, label, format, and stderr."""
        src = make_synthetic_audio("source_for_cut.mp3", duration_sec=5.0)
        cut_out = tmp_path / "slice_result.mp3"
        tr = TimeRange(start_seconds=1.0, end_seconds=3.0, label="Część z audytu")

        hs = HistoryService(config_dir=tmp_path)
        qm = QueueManager(config_dir=tmp_path, history_service=hs)

        task = TaskItem(
            task_id="cut-audit-1",
            task_type=TaskType.CUT,
            source_description="source_for_cut.mp3",
            target_description="slice_result.mp3",
            cut_config=CutTaskConfig(
                source_path=src,
                time_range=tr,
                output_path=cut_out,
                cut_mode=CutMode.ORIGINAL,
            ),
        )

        run_now(qm, task)
        finished = wait_for_queue(qm, timeout_ms=15000)
        assert finished, "Queue execution timed out"

        entries = hs.get_entries()
        assert len(entries) == 1
        entry = entries[0]

        assert entry.id == "cut-audit-1"
        assert entry.task_type == TaskType.CUT
        assert entry.status == TaskStatus.COMPLETED
        assert entry.output_format == "mp3"
        assert entry.label == "Część z audytu"
        assert entry.time_range is not None
        assert entry.time_range.start_seconds == 1.0
        assert entry.time_range.end_seconds == 3.0
        assert entry.command[0] == "ffmpeg"
        assert "-ss" in entry.command
        assert entry.execution_time_sec > 0.0
        assert len(entry.stderr_log) > 0

    def test_failed_task_recorded_with_error_and_stderr(
        self, tmp_path: Path
    ) -> None:
        """A failed task must be recorded in HistoryService with TaskStatus.FAILED and error_message."""
        missing_src = tmp_path / "nonexistent_source.wav"
        cut_out = tmp_path / "never_created.wav"
        tr = TimeRange(start_seconds=0.0, end_seconds=5.0)

        hs = HistoryService(config_dir=tmp_path)
        qm = QueueManager(config_dir=tmp_path, history_service=hs)

        task = TaskItem(
            task_id="fail-audit-1",
            task_type=TaskType.CUT,
            source_description="ghost file",
            target_description="never_created.wav",
            cut_config=CutTaskConfig(
                source_path=missing_src,
                time_range=tr,
                output_path=cut_out,
            ),
        )

        run_now(qm, task)
        wait_for_queue(qm, timeout_ms=10000)

        entries = hs.get_entries()
        assert len(entries) == 1
        entry = entries[0]
        assert entry.status == TaskStatus.FAILED
        assert entry.error_message is not None
        assert len(entry.error_message) > 0
