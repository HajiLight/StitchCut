"""The file queue_state.json held by another program (antivirus, OneDrive, a backup tool).

Saving the queue replaces that file, which Windows refuses while it is open elsewhere.  Holding
it open here is the real condition: every click used to raise PermissionError out of the handler.
The queue keeps working from memory and saves itself as soon as the file is free.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil

import pytest
from PySide6.QtWidgets import QMessageBox

from stitchcut.core.models import MergeTaskConfig, TaskItem, TaskStatus, TaskType
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_merge_files

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")


def merge_task(tmp_path: Path, task_id: str) -> TaskItem:
    a = write_wav(tmp_path / f"{task_id}_a.wav", seconds=0.2)
    b = write_wav(tmp_path / f"{task_id}_b.wav", seconds=0.2)
    return TaskItem(
        task_id=task_id,
        task_type=TaskType.MERGE,
        source_description="[2]",
        target_description=f"{task_id}.wav",
        merge_config=MergeTaskConfig(input_paths=(a, b), output_path=tmp_path / f"{task_id}.wav"),
    )


def saved_tasks(qm: QueueManager) -> list[dict]:
    return json.loads(qm.queue_file.read_text(encoding="utf-8"))


@pytest.fixture
def qm(tmp_path):
    manager = QueueManager(config_dir=tmp_path / "cfg")
    for name in ("a", "b", "c"):
        manager.add_task(merge_task(tmp_path, name))
    manager._tasks[2].status = TaskStatus.FAILED
    manager._save_queue_state()
    return manager


OPERATIONS = {
    "cancel": lambda qm: qm.cancel_task("a"),
    "retry": lambda qm: qm.retry_task("c"),
    "remove": lambda qm: qm.remove_task("b"),
    "move_up": lambda qm: qm.move_task_up("b"),
    "move_down": lambda qm: qm.move_task_down("a"),
    "clear_finished": lambda qm: qm.clear_finished_tasks(),
}


@pytest.mark.parametrize("name", OPERATIONS)
def test_no_operation_raises_and_memory_is_right(qm, name):
    before = [t.task_id for t in qm.get_tasks()]
    with open(qm.queue_file, "rb"):
        OPERATIONS[name](qm)
    after = [t.task_id for t in qm.get_tasks()]
    expected = {
        "cancel": before, "retry": before, "clear_finished": before,
        "remove": ["a", "c"], "move_up": ["b", "a", "c"], "move_down": ["b", "a", "c"], "clear_all": [],
    }[name]
    assert after == expected


def test_adding_a_task_does_not_raise(qm, tmp_path):
    with open(qm.queue_file, "rb"):
        qm.add_task(merge_task(tmp_path, "d"))
    assert qm.get_task("d") is not None


def test_nothing_is_left_behind_and_the_state_is_saved_once_the_file_is_free(qm):
    problems: list[str] = []
    qm.state_save_failed.connect(problems.append)
    with open(qm.queue_file, "rb"):
        qm.remove_task("b")
        assert [t["task_id"] for t in saved_tasks(qm)] == ["a", "b", "c"], "the file was held"
        assert not list(qm.config_dir.glob(".tmp_*"))
    assert len(problems) == 1, "said once, not on every click"
    assert pump_until(lambda: [t["task_id"] for t in saved_tasks(qm)] == ["a", "c"], 10)
    assert not list(qm.config_dir.glob(".tmp_*"))


def test_through_the_window_merge_now_works_and_the_status_bar_says_it(tmp_path):
    window = MainWindow(config_dir=tmp_path / "cfg")
    window.resize(1280, 800)
    window.show()
    view = window.merge_view
    view.add_files([write_wav(tmp_path / "x.wav", seconds=0.2), write_wav(tmp_path / "y.wav", seconds=0.2)])
    wait_for_merge_files(view)
    view.txt_output_dir.setText(str(tmp_path))
    qm = window.queue_manager
    qm._save_queue_state()

    with open(qm.queue_file, "rb"):
        view.btn_merge_now.click()
        task = qm.get_tasks()[-1]
        assert pump_until(lambda: task.status is TaskStatus.COMPLETED and not qm.has_live_process, 30), task.error_message
        assert task.output_path.exists()
        assert "queue" in window.status_bar.currentMessage().lower()

    assert pump_until(lambda: [t["status"] for t in saved_tasks(qm)] == ["completed"], 10)
    window.close()


@pytest.fixture
def answers(monkeypatch):
    """The real question box waits for a click, so its answer is given here."""
    asked: list[str] = []
    answer = {"button": QMessageBox.StandardButton.No}

    def question(_parent, _title, text, *args, **kwargs):
        asked.append(text)
        return answer["button"]

    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    return asked, answer


def _window_with_unsaved_queue(tmp_path) -> MainWindow:
    window = MainWindow(config_dir=tmp_path / "cfg")
    window.show()
    qm = window.queue_manager
    qm.add_task(merge_task(tmp_path, "a"))
    return window


def test_closing_with_an_unsaved_queue_warns_and_can_be_refused(tmp_path, answers):
    asked, _ = answers
    window = _window_with_unsaved_queue(tmp_path)
    qm = window.queue_manager
    with open(qm.queue_file, "rb"):
        qm.add_task(merge_task(tmp_path, "b"))
        assert window.close() is False
        assert len(asked) == 1 and "queue" in asked[0].lower()
        assert window.isVisible()
    assert window.close() is True, "the file is free now"
    assert len(asked) == 1, "a save that works needs no warning"
    assert [t["task_id"] for t in saved_tasks(qm)] == ["a", "b"]


def test_closing_anyway_is_the_users_choice(tmp_path, answers):
    asked, answer = answers
    answer["button"] = QMessageBox.StandardButton.Yes
    window = _window_with_unsaved_queue(tmp_path)
    qm = window.queue_manager
    with open(qm.queue_file, "rb"):
        qm.add_task(merge_task(tmp_path, "b"))
        assert window.close() is True
    assert len(asked) == 1


def test_a_lock_gone_before_closing_needs_no_warning(tmp_path, answers):
    """The retry timer had no time to run: closing itself tries once more first."""
    asked, _ = answers
    window = _window_with_unsaved_queue(tmp_path)
    qm = window.queue_manager
    with open(qm.queue_file, "rb"):
        qm.add_task(merge_task(tmp_path, "b"))
    assert window.close() is True
    assert asked == []
    assert [t["task_id"] for t in saved_tasks(qm)] == ["a", "b"]


def test_unsaved_history_counts_as_well(tmp_path, answers):
    asked, answer = answers
    window = MainWindow(config_dir=tmp_path / "cfg")
    window.show()
    view = window.merge_view
    view.add_files([write_wav(tmp_path / "x.wav", seconds=0.2), write_wav(tmp_path / "y.wav", seconds=0.2)])
    wait_for_merge_files(view)
    view.txt_output_dir.setText(str(tmp_path))
    history_file = window.history_service.history_file
    history_file.parent.mkdir(parents=True, exist_ok=True)
    history_file.write_text("[]", encoding="utf-8")
    with open(history_file, "rb"):
        view.btn_merge_now.click()
        task = window.queue_manager.get_tasks()[-1]
        assert pump_until(lambda: task.status is TaskStatus.COMPLETED and not window.queue_manager.has_live_process, 30)
        assert window.close() is False
        assert len(asked) == 1
    assert window.close() is True
    assert task.task_id in [e["id"] for e in json.loads(history_file.read_text(encoding="utf-8"))]
