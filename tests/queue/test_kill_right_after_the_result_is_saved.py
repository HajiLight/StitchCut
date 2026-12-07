"""The program killed right after the checked result got its final name.

Redteam 3, C-02: between the rename of the result and the save of the queue the program writes
the whole history (with fsync), seconds with a big history.  A kill then left a finished,
checked file on disk, while the next start showed the task as "Interrupted" (4 of 4 kills), and
"Retry" made a second, identical file (_2).  Now the queue records the final name and size of
the result just before the rename; a start that finds exactly that file marks the task done.

What is on disk at the moment of the kill is taken from a real run: the files of the data
folder are copied the moment the result is about to get its name.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil

import pytest

from stitchcut.core.models import MergeTaskConfig, TaskItem, TaskStatus, TaskType
from stitchcut.services.history_service import HistoryService
from stitchcut.services.queue_manager import QueueManager
from tests.media_files import write_wav
from tests.qt_wait import pump_until

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")


@pytest.fixture
def killed_run(tmp_path):
    """(data folder as it was at the kill, data folder after the task ended, the result)."""
    config = tmp_path / "cfg"
    at_kill = tmp_path / "cfg_at_kill"
    a = write_wav(tmp_path / "a.wav", seconds=0.3)
    b = write_wav(tmp_path / "b.wav", seconds=0.3)
    qm = QueueManager(config_dir=config)

    def copy_data_folder(_path: str, _size: int) -> None:  # runs after the queue saved the name
        shutil.copytree(config, at_kill)

    qm._process_runner.result_name_chosen.connect(copy_data_folder)
    task = TaskItem("t1", TaskType.MERGE, "[2]", "out.wav",
                    merge_config=MergeTaskConfig(input_paths=(a, b), output_path=tmp_path / "out" / "out.wav"))
    qm.add_task(task)
    qm.start_queue()
    assert pump_until(lambda: qm.get_task("t1").status is TaskStatus.COMPLETED and not qm.has_live_process, 60)
    result = qm.get_task("t1").output_path
    assert result.is_file() and at_kill.is_dir()
    [saved] = json.loads((at_kill / "queue_state.json").read_text(encoding="utf-8"))
    assert saved["status"] == "running", "the moment of the kill: the queue does not know the task ended"
    return at_kill, config, result


def restart(config: Path) -> tuple[TaskItem, list]:
    qm = QueueManager(config_dir=config)
    return qm.get_task("t1"), qm.history_service.get_entries()


def test_the_finished_result_makes_the_task_completed_after_a_restart(killed_run):
    at_kill, _, result = killed_run
    task, history = restart(at_kill)
    assert task.status is TaskStatus.COMPLETED
    assert task.output_path == result and task.progress == 1.0
    assert [(e.status, e.output_path) for e in history if e.id == "t1"] == [(TaskStatus.COMPLETED, result)]
    # And it stays so: the next start has nothing more to change or record.
    task, history = restart(at_kill)
    assert task.status is TaskStatus.COMPLETED and len([e for e in history if e.id == "t1"]) == 1


def test_an_entry_written_just_before_the_kill_is_not_doubled(killed_run):
    at_kill, after, result = killed_run
    shutil.copy2(after / "history.json", at_kill / "history.json")  # the kill came after the history was saved
    task, history = restart(at_kill)
    assert task.status is TaskStatus.COMPLETED
    assert len([e for e in history if e.id == "t1"]) == 1


def test_no_file_under_that_name_leaves_the_task_interrupted(killed_run):
    at_kill, _, result = killed_run
    result.unlink()  # the kill came before the rename
    task, history = restart(at_kill)
    assert task.status is TaskStatus.INTERRUPTED
    assert [e.status for e in history if e.id == "t1"] == [TaskStatus.INTERRUPTED]


def test_a_file_of_another_size_is_not_taken_for_the_result(killed_run):
    at_kill, _, result = killed_run
    with open(result, "ab") as f:
        f.write(b"\0" * 10)
    task, _ = restart(at_kill)
    assert task.status is TaskStatus.INTERRUPTED


@pytest.mark.parametrize("record", [None, "text", {"path": 5, "size": 1}, {"path": "x.wav", "size": "1"}, {"path": "x.wav", "size": True}], ids=repr)
def test_a_damaged_record_leaves_the_task_interrupted(killed_run, record):
    at_kill, _, _ = killed_run
    queue_file = at_kill / "queue_state.json"
    [saved] = json.loads(queue_file.read_text(encoding="utf-8"))
    saved["result_being_saved"] = record
    queue_file.write_text(json.dumps([saved]), encoding="utf-8")
    task, _ = restart(at_kill)
    assert task.status is TaskStatus.INTERRUPTED


def test_the_record_is_gone_once_the_task_ended(killed_run):
    _, after, _ = killed_run
    [saved] = json.loads((after / "queue_state.json").read_text(encoding="utf-8"))
    assert saved["status"] == "completed" and saved["result_being_saved"] is None
    assert HistoryService(config_dir=after).get_entries()[0].status is TaskStatus.COMPLETED


@pytest.mark.parametrize("size", [2**31 - 1, 2**31, 3_931_650_162, 2**32, 50 * 2**30])
def test_the_size_of_a_result_over_2_gib_reaches_the_queue(tmp_path, size):
    """0.1.0 declared the size as a Qt int (32 bits): every result over 2 GiB ended the program."""
    qm = QueueManager(config_dir=tmp_path / "cfg")
    task = TaskItem("t1", TaskType.MERGE, "[1]", "out.wav",
                    merge_config=MergeTaskConfig(input_paths=(tmp_path / "a.wav",), output_path=tmp_path / "out.wav"))
    qm.add_task(task)
    qm._current_task = qm.get_task("t1")
    qm._process_runner.result_name_chosen.emit(str(tmp_path / "out.wav"), size)
    qm._current_task = None
    [saved] = json.loads((tmp_path / "cfg" / "queue_state.json").read_text(encoding="utf-8"))
    assert saved["result_being_saved"]["size"] == size
