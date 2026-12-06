"""Unusual cases of saving the session, the history and the queue."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Callable

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.core.models import TaskItem, TaskStatus, TaskType
from stitchcut.services.history_service import HistoryEntry, HistoryService
from stitchcut.services.queue_manager import QueueManager
from stitchcut.services.workspace import MergeViewState, WorkspaceService, WorkspaceState


@pytest.fixture(scope="session", autouse=True)
def qapp() -> QCoreApplication:
    """Provide Qt's event-loop owner for real queue execution."""
    app = QCoreApplication.instance()
    return app if app is not None else QCoreApplication([])


def test_every_state_file_is_valid_json_after_saving(tmp_path: Path) -> None:
    """A completed atomic save leaves JSON, not a temp file, for all three stores."""
    workspace = WorkspaceService(config_dir=tmp_path)
    workspace.save(WorkspaceState(merge_view=MergeViewState(custom_name="fragment")))

    history = HistoryService(config_dir=tmp_path)
    history.add_entry(
        HistoryEntry(
            id="history-audit",
            timestamp="2026-10-28T12:00:00",
            task_type=TaskType.MERGE,
            input_paths=[],
            output_path=None,
            output_format="wav",
            status=TaskStatus.COMPLETED,
            execution_time_sec=0.01,
            command=["ffmpeg", "-version"],
        )
    )

    queue = QueueManager(config_dir=tmp_path, history_service=history)
    queue.add_task(TaskItem("queue-audit", TaskType.MERGE, "source", "fragment.wav"))

    for filename in ("workspace.json", "history.json", "queue_state.json"):
        saved = tmp_path / filename
        assert saved.exists()
        assert json.loads(saved.read_text(encoding="utf-8")) is not None
    assert not list(tmp_path.glob(".tmp_*"))


def test_workspace_schema_corruption_is_backed_up_and_does_not_crash(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Valid JSON with an invalid schema is corruption, not an AttributeError crash."""
    original = '{"merge_view": []}'
    (tmp_path / "workspace.json").write_text(original, encoding="utf-8")

    with caplog.at_level(logging.WARNING):
        restored = WorkspaceService(config_dir=tmp_path).load()

    assert restored.merge_view.custom_name == ""
    backup = tmp_path / "workspace.json.corrupted"
    assert backup.read_text(encoding="utf-8") == original
    assert any("corrupted" in record.message.lower() for record in caplog.records)


@pytest.mark.parametrize(
    ("filename", "factory"),
    [
        ("history.json", HistoryService),
        ("queue_state.json", QueueManager),
    ],
)
def test_semantically_invalid_json_is_preserved_as_corrupted(
    tmp_path: Path,
    filename: str,
    factory: Callable[..., object],
) -> None:
    """A syntactically valid array with a broken record must not be silently discarded."""
    original = '[{"id": "incomplete"}]'
    state_file = tmp_path / filename
    state_file.write_text(original, encoding="utf-8")

    factory(config_dir=tmp_path)

    backup = tmp_path / f"{filename}.corrupted"
    assert backup.exists(), f"{filename} malformed record was silently discarded"
    assert backup.read_text(encoding="utf-8") == original


def test_queue_state_write_failure_is_reported_to_caller(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed queue_state write must not make add_task appear to have succeeded."""
    queue = QueueManager(config_dir=tmp_path)
    reported: list[str] = []
    queue.state_save_failed.connect(reported.append)

    def fail_replace(_: Path, __: Path) -> None:
        raise OSError("simulated queue state disk failure")

    monkeypatch.setattr("stitchcut.services.queue_manager.os.replace", fail_replace)
    queue.add_task(TaskItem("cannot-persist", TaskType.MERGE, "source", "target"))
    assert reported
    assert queue.get_task("cannot-persist") is not None
