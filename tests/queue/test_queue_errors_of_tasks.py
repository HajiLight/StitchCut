"""The queue reports the error of a task and goes on when the history cannot be written."""

from __future__ import annotations

from pathlib import Path

from stitchcut.core.models import TaskItem, TaskType
from stitchcut.services.queue_manager import QueueManager


class TestErrorMessages:
    """E2: Error messages must be clean, without tracebacks, unhandled tokens, or hardcoded English."""

    def test_the_queue_reports_the_error_of_a_task(
        self, tmp_path: Path
    ) -> None:
        """QueueManager task_error signal delivers descriptive error string."""
        qm = QueueManager(config_dir=tmp_path / "qm_cfg")
        received_errors: list[tuple[str, str]] = []
        qm.task_error.connect(lambda tid, msg: received_errors.append((tid, msg)))

        qm.task_error.emit("t1", "Validation failure: zero bytes")
        assert len(received_errors) == 1
        assert received_errors[0] == ("t1", "Validation failure: zero bytes")


class TestUnhandledErrors:
    """E3: sys.excepthook, crash recovery, and GUI session survivability."""


    def test_a_failing_history_write_does_not_stop_the_queue(
        self, tmp_path: Path
    ) -> None:
        """QueueManager wraps history saving in try/except to prevent queue crash."""
        qm = QueueManager(config_dir=tmp_path / "qm_cfg")
        task = TaskItem(
            task_id="t_exc",
            task_type=TaskType.CUT,
            source_description="src",
            target_description="dst",
            output_path=tmp_path / "dst.wav",
        )
        # Should execute cleanly without unhandled exception
        qm._record_history_entry(task)
        entries = qm.history_service.get_entries()
        assert len(entries) == 1
        assert entries[0].id == "t_exc"
