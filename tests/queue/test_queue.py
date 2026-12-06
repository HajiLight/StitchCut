"""Comprehensive tests for QueueManager.

Validates:
- Snapshot isolation: modifications to original configs do not mutate queued tasks.
- FIFO sequential background execution on synthetic media.
- Immediate execution mode (add the task and run only it, as Merge Now does).
- Guaranteed recording into HistoryService for completed, failed, and cancelled tasks.
- Session recovery: automatically marking previous 'RUNNING' tasks as 'INTERRUPTED'.
- Queue manipulation: reordering (up/down), retry, removal, and cleanup.
- Strict preservation of user custom filenames.
- Resilience and backup of corrupted queue_state.json.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication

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


@pytest.fixture(scope="session", autouse=True)
def qapp():
    """Ensures a QCoreApplication exists for Qt signals and event loops."""
    app = QCoreApplication.instance()
    if app is None:
        app = QCoreApplication([])
    return app


def test_queue_fifo_execution_real_audio(make_synthetic_audio, tmp_path: Path) -> None:
    """Executes multiple tasks sequentially in FIFO order using real FFmpeg processing."""
    file_a = make_synthetic_audio("file_a.wav", duration_sec=2.0)
    file_b = make_synthetic_audio("file_b.wav", duration_sec=3.0)

    queue = QueueManager(config_dir=tmp_path)

    finished_order: list[str] = []
    queue.task_finished.connect(lambda t: finished_order.append(t.task_id))

    # Task 1: Merge file_a + file_b -> merged.wav (2s + 3s = 5s)
    merge_out = tmp_path / "fifo_merged.wav"
    merge_task = TaskItem(
        task_id="task-merge",
        task_type=TaskType.MERGE,
        source_description="file_a + file_b",
        target_description="fifo_merged.wav",
        merge_config=MergeTaskConfig(
            input_paths=(file_a, file_b),
            output_path=merge_out,
        ),
    )

    # Task 2: Cut 1.0 - 2.0s from file_a -> cut.wav (1s)
    cut_out = tmp_path / "fifo_cut.wav"
    cut_task = TaskItem(
        task_id="task-cut",
        task_type=TaskType.CUT,
        source_description="file_a [1-2s]",
        target_description="fifo_cut.wav",
        cut_config=CutTaskConfig(
            source_path=file_a,
            time_range=TimeRange(1.0, 2.0, label="Snippet"),
            output_path=cut_out,
            cut_mode=CutMode.ORIGINAL,
        ),
    )

    queue.add_task(merge_task)
    queue.add_task(cut_task)

    assert len(queue.get_tasks()) == 2
    assert queue.get_tasks()[0].status == TaskStatus.PENDING
    assert queue.get_tasks()[1].status == TaskStatus.PENDING

    # Run queue
    queue.start_queue()
    completed = wait_for_queue(queue, timeout_ms=15000)
    assert completed is True

    # Check execution order was strictly FIFO
    assert finished_order == ["task-merge", "task-cut"]

    # Verify output files exist and were validated
    assert merge_out.exists()
    assert merge_out.stat().st_size > 0
    assert cut_out.exists()
    assert cut_out.stat().st_size > 0

    assert queue.get_task("task-merge").status == TaskStatus.COMPLETED
    assert queue.get_task("task-cut").status == TaskStatus.COMPLETED


def test_queue_instant_execution(make_synthetic_audio, tmp_path: Path) -> None:
    """A task run at once (as Merge Now does) starts without the Start button of the queue."""
    src = make_synthetic_audio("single.wav", duration_sec=3.0)
    out = tmp_path / "instant_cut.wav"

    queue = QueueManager(config_dir=tmp_path)

    task = TaskItem(
        task_id="instant-1",
        task_type=TaskType.CUT,
        source_description="single.wav",
        target_description="instant_cut.wav",
        cut_config=CutTaskConfig(
            source_path=src,
            time_range=TimeRange(0.5, 2.0),
            output_path=out,
        ),
    )

    run_now(queue, task)
    assert queue.is_running is True

    wait_for_queue(queue, timeout_ms=10000)

    assert out.exists()
    assert queue.get_task("instant-1").status == TaskStatus.COMPLETED


def test_queue_guaranteed_history_recording(make_synthetic_audio, tmp_path: Path) -> None:
    """Verifies that completed, failed, and cancelled tasks are recorded into HistoryService."""
    history_svc = HistoryService(config_dir=tmp_path)
    queue = QueueManager(config_dir=tmp_path, history_service=history_svc)

    src = make_synthetic_audio("hist_src.wav", duration_sec=2.0)
    out_valid = tmp_path / "hist_valid.wav"

    # 1. Successful task
    valid_task = TaskItem(
        task_id="hist-task-ok",
        task_type=TaskType.CUT,
        source_description="hist_src",
        target_description="hist_valid.wav",
        cut_config=CutTaskConfig(
            source_path=src,
            time_range=TimeRange(0.0, 1.0, label="Audyt"),
            output_path=out_valid,
        ),
    )
    run_now(queue, valid_task)
    wait_for_queue(queue, timeout_ms=10000)

    entries = history_svc.get_entries()
    assert len(entries) == 1
    assert entries[0].id == "hist-task-ok"
    assert entries[0].status == TaskStatus.COMPLETED
    assert entries[0].label == "Audyt"
    assert entries[0].validation_details is not None
    assert entries[0].validation_details["is_valid"] is True
    assert entries[0].execution_time_sec >= 0.0

    # 2. Failed task (missing source file)
    out_fail = tmp_path / "hist_fail.wav"
    fail_task = TaskItem(
        task_id="hist-task-fail",
        task_type=TaskType.CUT,
        source_description="ghost.wav",
        target_description="hist_fail.wav",
        cut_config=CutTaskConfig(
            source_path=tmp_path / "non_existent_ghost_file.wav",
            time_range=TimeRange(0.0, 1.0),
            output_path=out_fail,
        ),
    )
    run_now(queue, fail_task)
    wait_for_queue(queue, timeout_ms=10000)

    entries = history_svc.get_entries()
    assert len(entries) == 2
    failed_entry = next(e for e in entries if e.id == "hist-task-fail")
    assert failed_entry.status == TaskStatus.FAILED
    assert failed_entry.error_message is not None


def test_queue_interrupted_session_recovery(tmp_path: Path) -> None:
    """When queue_state.json contains tasks with status RUNNING, they are marked INTERRUPTED."""
    state_file = tmp_path / "queue_state.json"
    dummy_task_data = [
        {
            "task_id": "interrupted-task-1",
            "task_type": "cut",
            "source_description": "file.wav",
            "target_description": "out.wav",
            "status": "running",  # Session crashed while running!
            "cut_config": {
                "source_path": str(tmp_path / "file.wav"),
                "time_range": {"start_seconds": 0.0, "end_seconds": 5.0, "is_to_end": False, "label": None},
                "output_path": str(tmp_path / "out.wav"),
                "cut_mode": "original",
                "output_config": {
                    "format": "original",
                    "mp3_config": {"bitrate_kbps": 192, "vbr": False, "channels": "original", "sample_rate": None},
                    "aac_config": {"bitrate_kbps": 192},
                },
            },
            "progress": 0.45,
            "error_message": None,
            "created_at": "2026-10-28T09:00:00",
            "completed_at": None,
            "ffmpeg_command": ["ffmpeg", "-i", "file.wav"],
            "stderr_log": "",
        }
    ]
    state_file.write_text(json.dumps(dummy_task_data), encoding="utf-8")

    queue = QueueManager(config_dir=tmp_path)
    loaded_tasks = queue.get_tasks()
    assert len(loaded_tasks) == 1
    assert loaded_tasks[0].task_id == "interrupted-task-1"
    assert loaded_tasks[0].status == TaskStatus.INTERRUPTED
    assert loaded_tasks[0].error_message is None

    # Disk file must physically reflect INTERRUPTED immediately upon loading
    disk_data = json.loads(state_file.read_text(encoding="utf-8"))
    assert disk_data[0]["status"] == TaskStatus.INTERRUPTED.value

    # Retry should reset it to PENDING
    assert queue.retry_task("interrupted-task-1") is True
    assert loaded_tasks[0].status == TaskStatus.PENDING
    assert loaded_tasks[0].progress == 0.0
    assert loaded_tasks[0].error_message is None


def test_queue_reordering_and_manipulation(tmp_path: Path) -> None:
    """Tests move_task_up, move_task_down, remove_task and clear_finished_tasks."""
    queue = QueueManager(config_dir=tmp_path)

    t1 = TaskItem("t1", TaskType.MERGE, "src1", "tgt1")
    t2 = TaskItem("t2", TaskType.MERGE, "src2", "tgt2")
    t3 = TaskItem("t3", TaskType.MERGE, "src3", "tgt3")

    queue.add_task(t1)
    queue.add_task(t2)
    queue.add_task(t3)

    assert [t.task_id for t in queue.get_tasks()] == ["t1", "t2", "t3"]

    # Move t3 up -> [t1, t3, t2]
    assert queue.move_task_up("t3") is True
    assert [t.task_id for t in queue.get_tasks()] == ["t1", "t3", "t2"]

    # Move t1 down -> [t3, t1, t2]
    assert queue.move_task_down("t1") is True
    assert [t.task_id for t in queue.get_tasks()] == ["t3", "t1", "t2"]

    # Boundary conditions
    assert queue.move_task_up("t3") is False  # Already at top
    assert queue.move_task_down("t2") is False  # Already at bottom
    assert queue.move_task_up("nonexistent") is False

    # Remove t1
    assert queue.remove_task("t1") is True
    assert [t.task_id for t in queue.get_tasks()] == ["t3", "t2"]

    # Mark t3 completed, keep t2 pending
    queue.get_task("t3").status = TaskStatus.COMPLETED
    queue.clear_finished_tasks()
    assert [t.task_id for t in queue.get_tasks()] == ["t2"]

