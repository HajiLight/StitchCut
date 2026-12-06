"""The disk of the data folder is full: the queue and the history are not saved, and the reason is told.

Stage 9, on a real 64 MB drive that held the data folder and was full: the program kept working
(the result was made, the history entry kept in memory), but the status bar and the question at
closing said the file of the queue was "in use, for example by an antivirus or OneDrive", which
sends the user looking for the wrong thing.  Here the full disk is the error Windows gives then
(errno 28, ERROR_DISK_FULL), raised by the save itself.
"""

from __future__ import annotations

import errno
import shutil

import pytest
from PySide6.QtWidgets import QMessageBox

from stitchcut.core.models import TaskStatus
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.history_service import HistoryService
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_merge_files
from tests.session.test_queue_state_file_locked import merge_task

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")

FULL = {
    "pl": ("Nie udało się zapisać kolejki, bo dysk folderu danych jest pełny.", "bo dysk folderu danych jest pełny. Jeśli zamkniesz teraz"),
    "en": ("The queue could not be saved because the disk of the data folder is full.", "because the disk of the data folder is full. Changes since"),
}
IN_USE = {"pl": "bo jej plik jest zajęty", "en": "because its file is in use"}


def _disk_full(*_args, **_kwargs):
    raise OSError(errno.ENOSPC, "No space left on device")


@pytest.fixture
def asked(monkeypatch):
    texts: list[str] = []
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda _p, _t, text, *a, **k: texts.append(text) or QMessageBox.StandardButton.No))
    return texts


@pytest.fixture(params=["pl", "en"])
def window(request, tmp_path):
    win = MainWindow(config_dir=tmp_path / "cfg")
    set_application_language(request.param)
    win.retranslate_ui()
    win.show()
    win.language = request.param
    yield win
    set_application_language("en")


def test_a_queue_that_cannot_be_saved_on_a_full_disk_says_so(window, tmp_path, monkeypatch, asked):
    monkeypatch.setattr(QueueManager, "_save_queue_state", _disk_full)
    window.queue_manager.add_task(merge_task(tmp_path, "a"))
    status, question = FULL[window.language]
    assert status in window.status_bar.currentMessage()
    assert window.close() is False
    assert len(asked) == 1 and question in asked[0], asked


def test_a_history_entry_that_cannot_be_saved_on_a_full_disk_says_so_at_closing(window, tmp_path, monkeypatch, asked):
    monkeypatch.setattr(HistoryService, "_save", _disk_full)
    view = window.merge_view
    view.add_files([write_wav(tmp_path / "x.wav", seconds=0.2), write_wav(tmp_path / "y.wav", seconds=0.2)])
    wait_for_merge_files(view)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    view.btn_merge_now.click()
    task = window.queue_manager.get_tasks()[-1]
    assert pump_until(lambda: task.status is TaskStatus.COMPLETED and not window.queue_manager.has_live_process, 30)
    assert window.close() is False
    assert len(asked) == 1 and FULL[window.language][1] in asked[0], asked


def test_a_file_in_use_keeps_its_own_reason(window, tmp_path, asked):
    qm = window.queue_manager
    qm.add_task(merge_task(tmp_path, "a"))
    with open(qm.queue_file, "rb"):
        qm.add_task(merge_task(tmp_path, "b"))
        assert IN_USE[window.language] in window.status_bar.currentMessage()
        assert window.close() is False
    assert "OneDrive" in asked[0]
