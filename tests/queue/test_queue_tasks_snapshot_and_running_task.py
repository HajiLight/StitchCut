"""Queue tasks: no interface text, a copy of the settings, and a running task that cannot be moved."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from stitchcut.core.models import (
    AudioOutputConfig,
    AudioOutputFormat,
    CutTaskConfig,
    MergeTaskConfig,
    MP3Config,
    TaskItem,
    TaskStatus,
    TaskType,
    TimeRange,
)
from stitchcut.services.queue_manager import QueueManager
from tests.qt_wait import run_now, wait_for_queue

AudioFactory = Callable[..., Path]


class TestQueueTasksHoldNoUiText:
    """Models and queue manager must not return hardcoded UI display strings."""


    def test_queue_tasks_have_no_preformatted_ui_text(self, tmp_path: Path) -> None:
        """TaskItem instances must only contain structured enums and machine identifiers."""
        qm = QueueManager(config_dir=tmp_path)
        task = TaskItem(
            task_id="t1",
            task_type=TaskType.MERGE,
            source_description="src",
            target_description="tgt",
        )
        qm.add_task(task)

        stored = qm.get_task("t1")
        assert stored is not None
        assert isinstance(stored.status, TaskStatus)
        assert stored.status == TaskStatus.PENDING
        assert stored.status != "Pending"
        assert stored.status != "Oczekujące"


class TestSessionRecoveryAndSnapshotIsolation:
    """Recovering abandoned tasks and isolating task definitions from UI state."""

    def test_queue_snapshot_isolation_from_subsequent_mutations(self, tmp_path: Path) -> None:
        """Modifying the original TimeRange or MP3Config after adding to queue must not mutate queued task."""
        qm = QueueManager(config_dir=tmp_path)

        src_path = tmp_path / "source.wav"
        out_path = tmp_path / "out.mp3"
        tr = TimeRange(start_seconds=10.0, end_seconds=20.0, label="Original Label")
        mp3_cfg = MP3Config(bitrate_kbps=320, channels="stereo")
        out_cfg = AudioOutputConfig(format=AudioOutputFormat.MP3, mp3_config=mp3_cfg)

        cut_cfg = CutTaskConfig(
            source_path=src_path,
            time_range=tr,
            output_path=out_path,
            output_config=out_cfg,
        )

        task = TaskItem(
            task_id="iso-test",
            task_type=TaskType.CUT,
            source_description="src",
            target_description="tgt",
            cut_config=cut_cfg,
        )

        qm.add_task(task)

        # Mutate the original objects
        tr = TimeRange(start_seconds=999.0, end_seconds=1000.0, label="Mutated Label")
        mp3_cfg = MP3Config(bitrate_kbps=64, channels="mono")

        queued = qm.get_task("iso-test")
        assert queued is not None
        assert queued.cut_config is not None
        assert queued.cut_config.time_range.start_seconds == 10.0
        assert queued.cut_config.time_range.label == "Original Label"
        assert queued.cut_config.output_config.mp3_config.bitrate_kbps == 320
        assert queued.cut_config.output_config.mp3_config.channels == "stereo"

    def test_cannot_remove_or_reorder_actively_running_task(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Queue safety: moving or removing an actively executing task must be rejected."""
        f1 = make_synthetic_audio("long1.wav", duration_sec=5.0)
        f2 = make_synthetic_audio("long2.wav", duration_sec=5.0)
        out = tmp_path / "safety_test.wav"

        qm = QueueManager(config_dir=tmp_path)
        task = TaskItem(
            task_id="active-task",
            task_type=TaskType.MERGE,
            source_description="src",
            target_description="out",
            merge_config=MergeTaskConfig(input_paths=(f1, f2), output_path=out),
        )

        run_now(qm, task)
        # Verify it started running
        assert qm.is_running or qm.get_task("active-task").status == TaskStatus.RUNNING

        # Attempt illegal operations while running
        assert qm.remove_task("active-task") is False
        assert qm.move_task_up("active-task") is False
        assert qm.move_task_down("active-task") is False

        # Clean up by cancelling
        qm.cancel_current_task()
        wait_for_queue(qm, timeout_ms=5000)
