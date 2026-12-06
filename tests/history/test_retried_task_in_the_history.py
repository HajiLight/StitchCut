"""A retried task keeps both attempts in the history."""

from __future__ import annotations

from stitchcut.core.models import (
    TaskStatus,
    TaskType,
)
from stitchcut.services.queue_manager import QueueManager
from tests.queue.test_paused_queue_and_ffmpeg_end_off_the_window_thread import (
    StubRunner,
    _make_tone_wav,
    make_cut_task,
)


def test_a_retried_task_keeps_both_attempts_in_the_history(tmp_path):
    """The audit log must keep every attempt of a task, not only the last one.

    HistoryService.add_entry()/_merge_into_entries() replace any entry with the same
    id, and retry_task() deliberately keeps task.task_id. The retried run therefore
    overwrites the record of the failed attempt: the error message, stderr log and
    execution time of the failure are gone from history.json, which is presented as a
    permanent audit trail.
    """
    from stitchcut.services.history_service import HistoryEntry, HistoryService

    qm = QueueManager(config_dir=tmp_path)
    stub = StubRunner()
    qm._process_runner = stub
    source = _make_tone_wav(tmp_path / "h.wav", 1, 0.3, 440)
    task_id = qm.add_task(make_cut_task(source, tmp_path, "out.wav"))
    qm.get_task(task_id).status = TaskStatus.FAILED
    assert qm.retry_task(task_id) is True
    assert qm.get_task(task_id).task_id == task_id, "retry must keep the task id"

    hs = HistoryService(config_dir=tmp_path)
    base = dict(task_type=TaskType.CUT, input_paths=[source], output_path=tmp_path / "out.wav",
                output_format="wav", execution_time_sec=1.0, command=["ffmpeg"])
    hs.add_entry(HistoryEntry(id=task_id, timestamp="2026-11-05T10:00:00", status=TaskStatus.FAILED,
                              error_message="ffmpeg exploded", stderr_log="boom", **base))
    hs.add_entry(HistoryEntry(id=task_id, timestamp="2026-11-05T10:05:00", status=TaskStatus.COMPLETED,
                              **base))

    entries = hs.get_entries()
    statuses = [e.status.value for e in entries]
    assert len(entries) == 2, (
        f"history kept only {len(entries)} entry for two attempts ({statuses}); the failed "
        f"attempt was overwritten because both share id {task_id}"
    )
