"""The session saved at closing and the queue file, and a task killed with the program."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtGui import QCloseEvent

from stitchcut.core.models import (
    CutTaskConfig,
    TaskItem,
    TaskStatus,
    TaskType,
    TimeRange,
)
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.main_window import MainWindow


def test_closing_the_idle_window_saves_the_session(tmp_path: Path):
    """Closing MainWindow when idle saves state without issue."""
    win = MainWindow(config_dir=tmp_path)
    win.show()
    assert not win.queue_manager.is_running

    close_event = QCloseEvent()
    win.closeEvent(close_event)
    assert (tmp_path / "workspace.json").exists(), "Workspace was not saved on idle exit"


def test_adding_a_task_saves_the_queue_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Adding tasks saves the queue once per task, not more: counted, without a clock."""
    qm = QueueManager(config_dir=tmp_path)
    saves = []
    real_save = qm._save_queue_state
    monkeypatch.setattr(qm, "_save_queue_state", lambda: (saves.append(1), real_save())[1])

    count = 150
    for i in range(count):
        t = TaskItem(
            task_id=f"t_{i:04d}",
            task_type=TaskType.CUT,
            source_description="src",
            target_description=f"out_{i}.wav",
            cut_config=CutTaskConfig(
                source_path=tmp_path / "src.wav",
                time_range=TimeRange(float(i), float(i + 1)),
                output_path=tmp_path / f"out_{i}.wav",
            ),
        )
        qm.add_task(t, run_now=False)

    assert len(saves) <= count, f"Adding {count} tasks saved the queue file {len(saves)} times"
    assert len(json.loads(qm.queue_file.read_text(encoding="utf-8"))) == count


def test_a_task_killed_with_the_program_is_interrupted_at_the_next_start(tmp_path: Path):
    """App dies via SIGKILL/crash during task.
    
    Upon restart:
    1. Task status is restored as INTERRUPTED.
    2. Leftover .tmp_* files from the interrupted task are NOT cleaned up."""
    config_dir = tmp_path / "crash_config"
    config_dir.mkdir()
    out_dir = tmp_path / "output_dir"
    out_dir.mkdir()

    queue_file = config_dir / "queue_state.json"
    dummy_task = {
        "task_id": "crashed_task_123",
        "task_type": "cut",
        "source_description": "source.wav",
        "target_description": "out.wav",
        "status": "running",
        "progress": 0.45,
        "cut_config": {
            "source_path": str(tmp_path / "source.wav"),
            "time_range": {"start_seconds": 0.0, "end_seconds": 10.0, "is_to_end": False, "label": None},
            "output_path": str(out_dir / "out.wav"),
            "cut_mode": "original",
            "output_config": {
                "format": "original",
                "mp3_config": {"bitrate_kbps": 192, "vbr": False, "channels": "original", "sample_rate": None},
                "aac_config": {"bitrate_kbps": 192},
            },
        },
    }
    queue_file.write_text(json.dumps([dummy_task]), encoding="utf-8")

    orphan_tmp = out_dir / ".tmp_deadbeef_out.wav"
    orphan_tmp.write_bytes(b"unfinished partial audio data")

    qm = QueueManager(config_dir=config_dir)
    tasks = qm.get_tasks()

    assert len(tasks) == 1
    assert tasks[0].status == TaskStatus.INTERRUPTED, (
        f"Expected status INTERRUPTED, got {tasks[0].status}"
    )

    # Check whether the application cleaned up the orphan temp file
    assert orphan_tmp.exists(), "Orphan temp file was unexpectedly removed"
