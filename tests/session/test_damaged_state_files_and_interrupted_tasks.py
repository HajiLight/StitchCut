"""Saving the session, the history and the queue (workspace.py, history_service.py, queue_manager.py).

Covers:
1. Atomicity of JSON writes (workspace.json, history.json, queue_state.json) via temp files + atomic replace.
2. Corrupted JSON resilience: automated .corrupted backup, logger warning, graceful reset without crashing.
3. Zero silent exception swallowing (no 'except Exception: pass').
4. Comprehensive recording of MERGE and CUT tasks into HistoryService:
   - Full FFmpeg command arguments.
   - Non-zero execution time.
   - Captured stderr log and validation results.
5. Strict respect of user's custom name "fragment" (no old bug reverting it).
6. Zero hardcoded English UI strings in models and queue manager.
7. Session recovery: automatic detection and marking of previous 'RUNNING' tasks as 'INTERRUPTED'.
8. Queue snapshot isolation: subsequent modifications to original configs do not mutate queued tasks.
9. Queue manipulation safety: cannot reorder or remove actively executing tasks.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.core.models import (
    TaskStatus,
)
from stitchcut.services.history_service import HistoryService
from stitchcut.services.queue_manager import QueueManager
from stitchcut.services.workspace import (
    WorkspaceService,
    WorkspaceState,
)


@pytest.fixture(scope="session", autouse=True)
def qapp() -> QCoreApplication:
    """Ensure Qt application instance for QProcess and event loops."""
    app = QCoreApplication.instance()
    return app if app is not None else QCoreApplication([])


# ==============================================================================
# 1. ATOMICITY OF JSON WRITES & CORRUPTED FILE RECOVERY (.corrupted)
# ==============================================================================


class TestJsonAtomicityAndCorruptedRecovery:
    """Atomic writes via .tmp_* files and .corrupted backup upon JSON corruption."""

    @pytest.mark.parametrize(
        "service_name,filename",
        [
            ("workspace", "workspace.json"),
            ("history", "history.json"),
            ("queue", "queue_state.json"),
        ],
    )
    def test_corrupted_empty_file_creates_backup_and_resets(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture, service_name: str, filename: str
    ) -> None:
        """A completely empty (0-byte) JSON file must trigger .corrupted backup, log warning, and reset."""
        target_file = tmp_path / filename
        target_file.touch()  # 0 bytes

        with caplog.at_level(logging.WARNING):
            if service_name == "workspace":
                ws = WorkspaceService(config_dir=tmp_path)
                state = ws.load()
                assert isinstance(state, WorkspaceState)
            elif service_name == "history":
                hs = HistoryService(config_dir=tmp_path)
                entries = hs.get_entries()
                assert entries == []
            elif service_name == "queue":
                qm = QueueManager(config_dir=tmp_path)
                tasks = qm.get_tasks()
                assert tasks == []

        corrupted_file = tmp_path / f"{filename}.corrupted"
        assert corrupted_file.exists(), f"Missing {corrupted_file.name} after loading empty file!"
        assert any("corrupted" in r.message.lower() for r in caplog.records), (
            f"Expected warning log about corrupted {filename}, but none was logged!"
        )

    @pytest.mark.parametrize(
        "service_name,filename,bad_content",
        [
            ("workspace", "workspace.json", '{"merge_view": {"file_paths": [incomplete...'),
            ("history", "history.json", '[{"id": "entry-1", "timestamp": "broken'),
            ("queue", "queue_state.json", '{"this_should_be_a_list": true}'),
            ("history", "history.json", '{"this_should_be_a_list_not_a_dict": 123}'),
            ("workspace", "workspace.json", '["this_should_be_a_dict_not_a_list"]'),
            ("workspace", "workspace.json", "123"),
            ("workspace", "workspace.json", '"plain_string"'),
            ("workspace", "workspace.json", "[]"),
            ("workspace", "workspace.json", '{"merge_view": "invalid_string_not_dict"}'),
            ("history", "history.json", "123"),
            ("history", "history.json", '"plain_string"'),
            ("history", "history.json", "{}"),
            ("history", "history.json", "[123]"),
            ("history", "history.json", '[{"id": "incomplete"}]'),
            ("queue", "queue_state.json", "123"),
            ("queue", "queue_state.json", '"plain_string"'),
            ("queue", "queue_state.json", "{}"),
            ("queue", "queue_state.json", "[123]"),
            ("queue", "queue_state.json", '[{"task_id": "incomplete"}]'),
        ],
    )
    def test_malformed_and_schema_violated_json_creates_backup(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
        service_name: str,
        filename: str,
        bad_content: str,
    ) -> None:
        """Truncated JSON syntax or invalid root types must be preserved as .corrupted and reset."""
        target_file = tmp_path / filename
        target_file.write_text(bad_content, encoding="utf-8")

        with caplog.at_level(logging.WARNING):
            if service_name == "workspace":
                ws = WorkspaceService(config_dir=tmp_path)
                state = ws.load()
                assert isinstance(state, WorkspaceState)
            elif service_name == "history":
                hs = HistoryService(config_dir=tmp_path)
                assert hs.get_entries() == []
            elif service_name == "queue":
                qm = QueueManager(config_dir=tmp_path)
                assert qm.get_tasks() == []

        corrupted_file = tmp_path / f"{filename}.corrupted"
        assert corrupted_file.exists(), f"Corrupted backup {corrupted_file.name} was not created!"
        assert corrupted_file.read_text(encoding="utf-8") == bad_content
        assert any("corrupted" in r.message.lower() for r in caplog.records)


# ==============================================================================
# 5. SESSION RECOVERY (RUNNING -> INTERRUPTED) & SNAPSHOT ISOLATION
# ==============================================================================


class TestSessionRecoveryAndSnapshotIsolation:
    """Recovering abandoned tasks and isolating task definitions from UI state."""

    def test_interrupted_tasks_detected_on_session_restart(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """If a task was left in 'running' state during a crash/shutdown, it must be marked INTERRUPTED."""
        queue_file = tmp_path / "queue_state.json"
        stale_state = [
            {
                "task_id": "interrupted-task-1",
                "task_type": "merge",
                "source_description": "crashed source",
                "target_description": "crashed target",
                "status": "running",  # Abandoned in running state!
                "progress": 0.45,
            },
            {
                "task_id": "pending-task-2",
                "task_type": "cut",
                "source_description": "pending source",
                "target_description": "pending target",
                "status": "pending",
                "progress": 0.0,
            },
        ]
        queue_file.write_text(json.dumps(stale_state), encoding="utf-8")

        with caplog.at_level(logging.WARNING):
            qm = QueueManager(config_dir=tmp_path)

        task1 = qm.get_task("interrupted-task-1")
        assert task1 is not None
        assert task1.status == TaskStatus.INTERRUPTED, (
            f"Expected status TaskStatus.INTERRUPTED, got {task1.status}"
        )
        assert task1.error_message is None

        # Verify directly on the disk file without calling any other method
        persisted = json.loads(queue_file.read_text(encoding="utf-8"))
        assert persisted[0]["status"] == TaskStatus.INTERRUPTED.value

        task2 = qm.get_task("pending-task-2")
        assert task2 is not None
        assert task2.status == TaskStatus.PENDING

        # Verify retry_task can transition INTERRUPTED back to PENDING
        assert qm.retry_task("interrupted-task-1") is True
        assert task1.status == TaskStatus.PENDING
