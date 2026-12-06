"""Opening a result can fail: no program for that file type, a folder gone meanwhile.

Every click must end in a message, not in an unhandled exception and the crash window.

``os.startfile`` is replaced here.  The real condition (error 1155, no associated program) needs
changing Windows file associations, or it opens the system's own "Open with" window.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QMessageBox

from stitchcut.core.models import TaskItem, TaskStatus, TaskType
from stitchcut.services.history_service import HistoryEntry
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.history_view import HistoryView
from stitchcut.services.history_service import HistoryService
from stitchcut.ui.merge_view import MergeView
from stitchcut.ui.queue_view import QueueView
from tests.media_files import write_wav

NO_PROGRAM = OSError(22, "No application is associated with the specified file", None, 1155)


@pytest.fixture
def warnings_shown(monkeypatch):
    shown: list[str] = []

    def record(_parent, _title, text, *args, **kwargs):
        shown.append(text)
        return QMessageBox.StandardButton.Ok

    monkeypatch.setattr(QMessageBox, "warning", staticmethod(record))
    return shown


@pytest.fixture
def no_program(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise NO_PROGRAM

    monkeypatch.setattr("os.startfile", refuse, raising=False)


def test_cut_view_open_result(tmp_path, warnings_shown, no_program):
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view._last_output_path = write_wav(tmp_path / "wynik.wav")
    view._on_open_output_file_clicked()
    assert len(warnings_shown) == 1
    assert "wynik.wav" in warnings_shown[0] and "No application" in warnings_shown[0]


def test_cut_view_open_folder(tmp_path, warnings_shown, no_program):
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.txt_output_dir.setText(str(tmp_path))
    view._on_open_output_dir_clicked()
    assert len(warnings_shown) == 1 and str(tmp_path) in warnings_shown[0]


def _history_view(tmp_path: Path, output: Path) -> HistoryView:
    service = HistoryService(config_dir=tmp_path / "cfg")
    service.add_entry(
        HistoryEntry(
            id="t1", timestamp="2026-11-07T10:00:00", task_type=TaskType.CUT, input_paths=[output],
            output_path=output, output_format="wav", status=TaskStatus.COMPLETED,
            execution_time_sec=0.1, command=[], stderr_log="",
        )
    )
    view = HistoryView(history_service=service)
    view.refresh_history()
    view.table_history.selectRow(0)
    return view


def test_history_view_open_file(tmp_path, warnings_shown, no_program):
    view = _history_view(tmp_path, write_wav(tmp_path / "wynik.wav"))
    view._on_open_file_clicked()
    assert len(warnings_shown) == 1 and "wynik.wav" in warnings_shown[0]


def test_history_view_open_folder_of_a_missing_file(tmp_path, warnings_shown, no_program):
    view = _history_view(tmp_path, tmp_path / "usuniety.wav")
    view._on_open_folder_clicked()
    assert len(warnings_shown) == 1 and str(tmp_path) in warnings_shown[0]


def test_queue_view_open_folder(tmp_path, warnings_shown, no_program):
    qm = QueueManager(config_dir=tmp_path / "cfg")
    qm.add_task(TaskItem("t1", TaskType.MERGE, "[2]", "x.wav", output_path=tmp_path / "x.wav"))
    view = QueueView(queue_manager=qm)
    view.table_queue.selectRow(0)
    view._on_open_output_dir_clicked()
    assert len(warnings_shown) == 1 and str(tmp_path) in warnings_shown[0]


def test_merge_view_still_warns(tmp_path, warnings_shown, no_program):
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view._last_output_path = write_wav(tmp_path / "wynik.wav")
    view._on_open_output_file_clicked()
    assert len(warnings_shown) == 1 and "wynik.wav" in warnings_shown[0]
