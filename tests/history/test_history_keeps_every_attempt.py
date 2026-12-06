"""A retried task keeps its id; the history must still show every attempt, on real FFmpeg."""

from __future__ import annotations

from pathlib import Path
import shutil

import pytest

from stitchcut.core.models import (
    AudioOutputConfig,
    AudioOutputFormat,
    CutMode,
    CutTaskConfig,
    TaskItem,
    TaskStatus,
    TaskType,
    TimeRange,
)
from stitchcut.services.history_service import HistoryEntry, HistoryService
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.history_view import HistoryView
from tests.media_files import write_wav
from tests.qt_wait import pump_until

requires_ffmpeg = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg and ffprobe"
)


def _cut_task(source: Path, output: Path) -> TaskItem:
    return TaskItem(
        task_id="",
        task_type=TaskType.CUT,
        source_description=source.name,
        target_description=output.name,
        output_path=output,
        cut_config=CutTaskConfig(
            source_path=source,
            time_range=TimeRange(0.0, 0.02),
            output_path=output,
            cut_mode=CutMode.ORIGINAL,
            output_config=AudioOutputConfig(format=AudioOutputFormat.ORIGINAL),
        ),
    )


@requires_ffmpeg
def test_failed_attempt_and_its_retry_are_both_in_the_history(tmp_path):
    history = HistoryService(config_dir=tmp_path / "cfg")
    qm = QueueManager(config_dir=tmp_path / "cfg", history_service=history)
    source = tmp_path / "later.wav"  # does not exist yet: the first attempt really fails
    task_id = qm.add_task(_cut_task(source, tmp_path / "out.wav"))

    qm.start_queue()
    assert pump_until(lambda: not qm.is_running, 30)
    assert qm.get_task(task_id).status is TaskStatus.FAILED

    write_wav(source, seconds=0.1)
    assert qm.retry_task(task_id)
    qm.start_queue()
    assert pump_until(lambda: qm.get_task(task_id).status is TaskStatus.COMPLETED, 30)
    assert pump_until(lambda: not qm.is_running, 30)

    # Read back from the file, the way the next start of the program does.
    entries = HistoryService(config_dir=tmp_path / "cfg").get_entries()
    assert [e.status for e in entries] == [TaskStatus.COMPLETED, TaskStatus.FAILED]
    assert {e.id for e in entries} == {task_id}
    assert entries[1].error_message
    assert entries[0].error_message is None

    view = HistoryView(history_service=history)
    view.refresh_history()
    assert view.table_history.rowCount() == 2


def _entry(entry_id: str, timestamp: str, status: TaskStatus) -> HistoryEntry:
    return HistoryEntry(
        id=entry_id, timestamp=timestamp, task_type=TaskType.CUT, input_paths=[], output_path=None,
        output_format="wav", status=status, execution_time_sec=0.1, command=[],
    )


def test_same_attempt_saved_again_is_not_doubled(tmp_path):
    history = HistoryService(config_dir=tmp_path)
    history.add_entry(_entry("a", "2026-11-06T10:00:00", TaskStatus.FAILED))
    history.add_entry(_entry("a", "2026-11-06T10:00:00", TaskStatus.COMPLETED))
    assert [e.status for e in history.get_entries()] == [TaskStatus.COMPLETED]


def test_attempts_written_while_the_file_is_locked_are_all_kept(tmp_path):
    history = HistoryService(config_dir=tmp_path)
    history.add_entry(_entry("first", "2026-11-06T09:00:00", TaskStatus.COMPLETED))

    with open(history.history_file, "r+b") as locked:
        msvcrt = pytest.importorskip("msvcrt")

        msvcrt.locking(locked.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            history.add_entry(_entry("a", "2026-11-06T10:00:00", TaskStatus.FAILED))
            history.add_entry(_entry("a", "2026-11-06T10:05:00", TaskStatus.COMPLETED))
        finally:
            locked.seek(0)
            msvcrt.locking(locked.fileno(), msvcrt.LK_UNLCK, 1)

    history.add_entry(_entry("b", "2026-11-06T10:10:00", TaskStatus.COMPLETED))
    saved = HistoryService(config_dir=tmp_path).get_entries()
    assert [(e.id, e.timestamp[-8:]) for e in saved] == [
        ("b", "10:10:00"), ("a", "10:05:00"), ("a", "10:00:00"), ("first", "09:00:00"),
    ]

