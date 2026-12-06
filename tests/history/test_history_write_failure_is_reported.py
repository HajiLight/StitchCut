"""A failed write of the history is reported."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import pytest

from stitchcut.core.models import CutTaskConfig, TaskItem, TaskType, TimeRange
from stitchcut.services.history_service import HistoryEntry, HistoryService
from stitchcut.services.queue_manager import QueueManager
from tests.qt_wait import run_now, wait_for_queue

AudioFactory = Callable[..., Path]


def _cut_task(source: Path, output: Path, task_id: str = "cut-audit") -> TaskItem:
    return TaskItem(
        task_id=task_id,
        task_type=TaskType.CUT,
        source_description="source",
        target_description=output.name,
        cut_config=CutTaskConfig(
            source_path=source,
            output_path=output,
            time_range=TimeRange(0.0, 1.0, label="etykieta"),
        ),
    )


def test_a_history_write_failure_is_reported(
    make_synthetic_audio: AudioFactory, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A completed media task cannot be presented as fully successful if its audit record was lost."""
    history = HistoryService(config_dir=tmp_path)

    def fail_add(_: HistoryEntry) -> None:
        raise OSError("simulated history disk failure")

    monkeypatch.setattr(history, "add_entry", fail_add)
    queue = QueueManager(config_dir=tmp_path, history_service=history)
    errors: list[str] = []
    queue.task_error.connect(lambda _task_id, message: errors.append(message))

    source = make_synthetic_audio("source.wav", duration_sec=1.0)
    run_now(queue, _cut_task(source, tmp_path / "result.wav", "history-write-failure"))
    assert wait_for_queue(queue, 10_000)
    assert errors, "history persistence failure was hidden from the caller"
