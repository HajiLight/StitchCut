"""The list and result buttons of the tabs, pressed as the user presses them (a real click).

Other tests call the methods behind these buttons, so a button that lost its connection went
unnoticed.  Here every button is clicked on the widget and the result is checked.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QMessageBox

from stitchcut.core.models import CutTaskConfig, TaskItem, TaskStatus, TaskType, TimeRange
from stitchcut.services.history_service import HistoryEntry, HistoryService
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.history_view import HistoryView
from stitchcut.ui.merge_view import MergeView
from stitchcut.ui.queue_view import QueueView
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_merge_files


def click(button) -> None:
    assert button.isEnabled(), f"'{button.text()}' is disabled"
    button.click()


@pytest.fixture
def opened(monkeypatch):
    """What the views asked the system to open: ('file' | 'folder', path)."""
    calls: list[tuple[str, Path]] = []
    for module in ("stitchcut.ui.history_view", "stitchcut.ui.queue_view", "stitchcut.ui.cut_view", "stitchcut.ui.merge_view"):
        monkeypatch.setattr(f"{module}.open_file_with_default_app", lambda p: calls.append(("file", Path(p))), raising=False)
        monkeypatch.setattr(f"{module}.show_in_file_manager", lambda p: calls.append(("folder", Path(p))), raising=False)
    return calls


@pytest.fixture
def answer_yes(monkeypatch):
    asked: list[str] = []

    def yes(_parent, _title, text, *args, **kwargs):
        asked.append(text)
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", staticmethod(yes))
    return asked


# --------------------------------------------------------------------------- Queue tab

def _queue(tmp_path: Path, statuses: list[TaskStatus]) -> tuple[QueueManager, QueueView]:
    qm = QueueManager(config_dir=tmp_path / "cfg")
    for i, status in enumerate(statuses):
        qm.add_task(TaskItem(f"t{i}", TaskType.CUT, f"zrodlo{i}.wav", f"wynik{i}.wav", output_path=tmp_path / f"wynik{i}.wav"))
        qm.get_task(f"t{i}").status = status
        if status in (TaskStatus.FAILED, TaskStatus.CANCELLED):
            qm.get_task(f"t{i}").error_message = "wczesniejszy blad"
    qm.queue_state_changed.emit()
    return qm, QueueView(queue_manager=qm)


@pytest.mark.parametrize("status", [TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.INTERRUPTED])
def test_retry_in_the_queue_tab_puts_the_task_back(tmp_path, status):
    qm, view = _queue(tmp_path, [status])
    view.table_queue.selectRow(0)
    click(view.btn_retry_task)
    task = qm.get_task("t0")
    assert task.status == TaskStatus.PENDING
    assert task.error_message is None


def test_remove_task_in_the_queue_tab_removes_the_selected_one(tmp_path):
    qm, view = _queue(tmp_path, [TaskStatus.PENDING, TaskStatus.PENDING, TaskStatus.PENDING])
    view.table_queue.selectRow(1)
    click(view.btn_remove_task)
    assert [t.task_id for t in qm.get_tasks()] == ["t0", "t2"]


def test_up_and_down_in_the_queue_tab_move_the_selected_task(tmp_path):
    qm, view = _queue(tmp_path, [TaskStatus.PENDING, TaskStatus.PENDING, TaskStatus.PENDING])
    view.table_queue.selectRow(2)
    click(view.btn_move_up)
    assert [t.task_id for t in qm.get_tasks()] == ["t0", "t2", "t1"]
    click(view.btn_move_up)
    assert [t.task_id for t in qm.get_tasks()] == ["t2", "t0", "t1"]
    click(view.btn_move_down)
    assert [t.task_id for t in qm.get_tasks()] == ["t0", "t2", "t1"]


def test_clear_finished_in_the_queue_tab_keeps_what_is_still_to_do(tmp_path):
    qm, view = _queue(tmp_path, [TaskStatus.COMPLETED, TaskStatus.PENDING, TaskStatus.CANCELLED])
    click(view.btn_clear_finished)
    assert [t.task_id for t in qm.get_tasks()] == ["t1"]


def test_open_folder_in_the_queue_tab_opens_the_folder_of_the_result(tmp_path, opened):
    qm, view = _queue(tmp_path, [TaskStatus.COMPLETED])
    write_wav(tmp_path / "wynik0.wav")
    view.table_queue.selectRow(0)
    click(view.btn_open_output_dir)
    assert opened == [("folder", tmp_path / "wynik0.wav")]


def test_start_and_pause_in_the_queue_tab(tmp_path):
    source = write_wav(tmp_path / "zrodlo.wav", seconds=2.0)
    qm = QueueManager(config_dir=tmp_path / "cfg")
    for i in range(2):
        out = tmp_path / f"wynik{i}.wav"
        qm.add_task(TaskItem(
            f"t{i}", TaskType.CUT, source.name, out.name,
            cut_config=CutTaskConfig(source_path=source, time_range=TimeRange(0.0, 1.0), output_path=out),
        ), run_now=False)
    view = QueueView(queue_manager=qm)
    click(view.btn_start_queue)
    assert qm.is_running
    click(view.btn_pause_queue)
    assert pump_until(lambda: qm.get_task("t0").status not in (TaskStatus.PENDING, TaskStatus.RUNNING), 60)
    assert qm.get_task("t0").status == TaskStatus.COMPLETED
    assert pump_until(lambda: not qm.has_live_process, 30)
    assert qm.get_task("t1").status == TaskStatus.PENDING, "the paused queue started the next task"


# --------------------------------------------------------------------------- History tab

def _history(tmp_path: Path, output: Path) -> HistoryView:
    service = HistoryService(config_dir=tmp_path / "cfg")
    service.add_entry(HistoryEntry(
        id="t1", timestamp="2026-11-07T10:00:00", task_type=TaskType.CUT, input_paths=[output],
        output_path=output, output_format="wav", status=TaskStatus.COMPLETED,
        execution_time_sec=0.1, command=[], stderr_log="",
    ))
    view = HistoryView(history_service=service)
    view.refresh_history()
    view.table_history.selectRow(0)
    return view


def test_open_file_in_the_history_tab(tmp_path, opened):
    result = write_wav(tmp_path / "wynik.wav")
    view = _history(tmp_path, result)
    click(view.btn_open_file)
    assert opened == [("file", result)]


def test_open_folder_in_the_history_tab(tmp_path, opened):
    result = write_wav(tmp_path / "wynik.wav")
    view = _history(tmp_path, result)
    click(view.btn_open_folder)
    assert opened == [("folder", result)]


def test_clear_history_in_the_history_tab_asks_and_clears(tmp_path, answer_yes):
    view = _history(tmp_path, write_wav(tmp_path / "wynik.wav"))
    click(view.btn_clear_history)
    assert len(answer_yes) == 1
    assert view.history_service.get_entries() == []
    assert view.table_history.rowCount() == 0


# --------------------------------------------------------------------------- Merge tab list

def _merge(tmp_path: Path, count: int) -> tuple[MergeView, list[Path]]:
    files = [write_wav(tmp_path / f"plik{i}.wav") for i in range(count)]
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.add_files(files)
    wait_for_merge_files(view)
    return view, files


def test_remove_in_the_merge_tab_removes_the_selected_file(tmp_path):
    view, files = _merge(tmp_path, 3)
    view.table_files.selectRow(1)
    click(view.btn_remove)
    assert view.get_files() == [files[0], files[2]]


def test_up_and_down_in_the_merge_tab_move_the_selected_file(tmp_path):
    view, files = _merge(tmp_path, 3)
    view.table_files.selectRow(0)
    click(view.btn_move_down)
    assert view.get_files() == [files[1], files[0], files[2]]
    view.table_files.selectRow(2)
    click(view.btn_move_up)
    assert view.get_files() == [files[1], files[2], files[0]]
    assert view.combo_sort.currentData() == "manual"


def test_clear_in_the_merge_tab_asks_and_empties_the_list(tmp_path, answer_yes):
    view, _ = _merge(tmp_path, 2)
    click(view.btn_clear)
    assert len(answer_yes) == 1
    assert view.get_files() == []


# --------------------------------------------------------------------------- Cut tab result

def test_the_buttons_of_the_cut_result_open_the_file_and_its_folder(tmp_path, opened):
    from stitchcut.ui.cut_view import CutView
    from tests.qt_wait import wait_for_cut_source

    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = CutView(queue_manager=qm)
    view.set_source(write_wav(tmp_path / "zrodlo.wav", seconds=3.0))
    wait_for_cut_source(view)
    (tmp_path / "out").mkdir()
    view.txt_output_dir.setText(str(tmp_path / "out"))
    view.txt_start_time.setText("00:00:01")
    view.txt_end_time.setText("00:00:02")
    view.show()
    click(view.btn_cut_now)
    assert pump_until(lambda: not qm.is_running and not view._batch_active(), 60)
    result = qm.get_tasks()[-1].output_path
    assert result.exists()
    assert view.btn_open_output_file.isVisible()
    click(view.btn_open_output_file)
    click(view.btn_open_output_dir_success)
    assert opened == [("file", result), ("folder", result)]  # the folder with the result selected


@pytest.mark.parametrize("tab", ["cut", "merge"])
def test_the_folder_button_of_a_result_selects_it_also_after_the_folder_field_changed(tmp_path, opened, tab):
    """It opened the folder of the field, with nothing selected: the result had to be looked for."""
    from stitchcut.ui.cut_view import CutView

    view = (CutView if tab == "cut" else MergeView)(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    result = write_wav(tmp_path / "wynik.wav")
    other = tmp_path / "inny"
    other.mkdir()
    view.txt_output_dir.setText(str(other))
    view._last_output_path = result
    click(view.btn_open_output_dir_success)
    click(view.btn_open_output_dir)  # the button next to the field opens the field's folder, as before
    result.unlink()
    click(view.btn_open_output_dir_success)  # moved or deleted in the meantime: the folder alone
    assert opened == [("folder", result), ("folder", other), ("folder", other)]
