"""queue_state.json or workspace.json held by another program at the moment the program starts.

Redteam 3, C-01: an antivirus or OneDrive holding the files at start gave an empty queue and the
default settings without a word, and the next save replaced both files: three queued tasks, the
language, the FFmpeg path and the Merge list were gone.  The history was already protected (it is
never written before it has been read).  The queue and the settings are now protected the same
way, and a banner says what could not be read.

The lock is a real Windows handle that denies reading but allows replacing the file (sharing
DELETE only), so a write in the program would really go through.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import sys

import pytest
from PySide6.QtWidgets import QMessageBox

from stitchcut.core.models import MergeTaskConfig, TaskItem, TaskType
from stitchcut.services.history_service import HistoryService
from stitchcut.services.queue_manager import QueueManager
from stitchcut.services.workspace import WorkspaceService, WorkspaceState
from stitchcut.ui.main_window import MainWindow
from tests.history.test_history_keeps_the_plan_and_survives_a_lock import _entry, _lock_against_reading, _unlock
from tests.media_files import write_wav
from tests.qt_wait import pump_until

pytestmark = [
    pytest.mark.skipif(sys.platform != "win32", reason="Windows file sharing semantics"),
    pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available"),
]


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


def saved_ids(path: Path) -> list[str]:
    return [t["task_id"] for t in json.loads(path.read_text(encoding="utf-8"))]


@pytest.fixture
def data_folder(tmp_path) -> Path:
    """Three queued tasks, Polish with an own FFmpeg path and a Merge list, two history entries."""
    cfg = tmp_path / "cfg"
    state = WorkspaceState()
    state.settings.language = "pl"
    state.settings.custom_ffmpeg_path = Path(shutil.which("ffmpeg")).resolve()
    state.merge_view.custom_name = "moja_nazwa"
    WorkspaceService(config_dir=cfg).save(state)
    history = HistoryService(config_dir=cfg)
    history.add_entry(_entry(1))
    history.add_entry(_entry(2))
    qm = QueueManager(config_dir=cfg, history_service=history)
    for name in ("a", "b", "c"):
        qm.add_task(merge_task(tmp_path, name))
    return cfg


def test_the_queue_held_at_start_is_not_replaced_and_comes_back_when_free(data_folder, tmp_path):
    queue_file = data_folder / "queue_state.json"
    handle = _lock_against_reading(queue_file)
    try:
        qm = QueueManager(config_dir=data_folder)
        assert qm.get_tasks() == []
        qm.add_task(merge_task(tmp_path, "d"))  # the user goes on working
    finally:
        _unlock(handle)
    assert saved_ids(queue_file) == ["a", "b", "c"], "the file was replaced before it was read"

    assert pump_until(lambda: saved_ids(queue_file) == ["a", "b", "c", "d"], 10)
    assert [t.task_id for t in qm.get_tasks()] == ["a", "b", "c", "d"]
    assert not qm.queue_file_unread


def test_the_settings_held_at_start_are_never_replaced(data_folder):
    workspace_file = data_folder / "workspace.json"
    before = workspace_file.read_bytes()
    handle = _lock_against_reading(workspace_file)
    try:
        service = WorkspaceService(config_dir=data_folder)
        state = service.load()
        assert state.settings.language == "en", "the defaults, since nothing could be read"
    finally:
        _unlock(handle)
    with pytest.raises(OSError):
        service.save(state)  # e.g. at close, once the file is free again
    assert workspace_file.read_bytes() == before


@pytest.fixture
def answers(monkeypatch) -> list[str]:
    asked: list[str] = []

    def question(_parent, _title, text, *args, **kwargs):
        asked.append(text)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    return asked


def test_the_window_says_what_could_not_be_read_and_keeps_all_three_files(data_folder, tmp_path, answers):
    files = [data_folder / n for n in ("queue_state.json", "workspace.json", "history.json")]
    workspace_before = files[1].read_bytes()
    handles = [_lock_against_reading(p) for p in files]
    try:
        window = MainWindow(config_dir=data_folder)
        window.show()
        assert window.banner_state_files.isVisible()
        text = window.lbl_state_files.text()
        assert "settings" in text and "queue" in text and "history" in text, text
        assert window.queue_manager.get_tasks() == [] and window.history_service.get_entries() == []
    finally:
        for h in handles:
            _unlock(h)

    qm = window.queue_manager
    assert pump_until(lambda: len(qm.get_tasks()) == 3 and len(window.history_service.get_entries()) == 2, 10)
    assert window.history_view.table_history.rowCount() == 2
    text = window.lbl_state_files.text()
    assert "settings" in text and "queue" not in text and "history" not in text, text

    qm.add_task(merge_task(tmp_path, "d"))
    assert window.close() is True
    assert answers == []
    assert saved_ids(files[0]) == ["a", "b", "c", "d"]
    assert files[1].read_bytes() == workspace_before, "the defaults replaced the user's settings"
    assert len(json.loads(files[2].read_text(encoding="utf-8"))) == 2


def test_closing_while_the_queue_is_still_held_asks_only_when_something_would_be_lost(data_folder, tmp_path, answers):
    queue_file = data_folder / "queue_state.json"
    handle = _lock_against_reading(queue_file)
    try:
        window = MainWindow(config_dir=data_folder)
        window.show()
        assert window.close() is True, "nothing added: the file itself holds the whole queue"
        assert answers == []

        window = MainWindow(config_dir=data_folder)
        window.show()
        window.queue_manager.add_task(merge_task(tmp_path, "d"))
        assert window.close() is False, "the new task would be lost"
        assert len(answers) == 1
    finally:
        _unlock(handle)
    assert saved_ids(queue_file)[:3] == ["a", "b", "c"]


def test_the_banner_can_be_hidden(data_folder):
    handle = _lock_against_reading(data_folder / "workspace.json")
    try:
        window = MainWindow(config_dir=data_folder)
    finally:
        _unlock(handle)
    window.show()
    assert window.banner_state_files.isVisible()
    window.btn_hide_state_files.click()
    assert not window.banner_state_files.isVisible()
    window.retranslate_ui()
    assert not window.banner_state_files.isVisible(), "hidden stays hidden"
    window.close()
