"""Hours of work leave no closed dialog and no endless probe cache behind.

Found in a run of several hours in one window (Stage 9): the windows About, Welcome, pasted
ranges and the details of a queue task or a history entry were made with the window as their
parent and never removed, so each opening stayed until the end (the plan and error details
windows were already removed).  The cache of ffprobe answers kept every file ever read, and
every result is a new file: about 0.1 MB more after every task, for good.
"""

from __future__ import annotations

import shutil

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QDialog

from stitchcut.core import audio_metadata
from stitchcut.core.audio_metadata import clear_probe_cache, get_probe_cache_size, probe_media_files_batch_worker
from stitchcut.core.models import TaskStatus
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source, wait_for_merge_files

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")


def settle() -> None:
    """What the program's event loop does between two clicks, deferred deletes included."""
    for _ in range(5):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QCoreApplication.processEvents()


@pytest.fixture
def window(tmp_path, monkeypatch):
    win = MainWindow(config_dir=tmp_path / "cfg")
    win.show()
    files = [write_wav(tmp_path / f"{n}.wav", seconds=0.2) for n in "ab"]
    win.merge_view.add_files(files)
    wait_for_merge_files(win.merge_view)
    win.merge_view.txt_output_dir.setText(str(tmp_path / "out"))
    win.merge_view.btn_merge_now.click()
    task = win.queue_manager.get_tasks()[-1]
    assert pump_until(lambda: task.status is TaskStatus.COMPLETED and not win.queue_manager.has_live_process, 30), task.error_message
    win.cut_view.set_source(files[0])
    wait_for_cut_source(win.cut_view)
    # A person closes each window at once.
    monkeypatch.setattr(QDialog, "exec", lambda self: QDialog.DialogCode.Rejected)
    settle()
    yield win
    win.close()


def _open_every_dialog(win) -> None:
    win._show_about_dialog()
    win._handle_welcome_dialog()
    win.cut_view._on_paste_ranges_clicked()
    win.queue_view.table_queue.selectRow(0)
    win.queue_view._on_show_command_clicked()
    win.history_view.table_history.selectRow(0)
    win.history_view._on_show_details_clicked()


def test_closed_dialogs_are_removed(window):
    before = len(window.findChildren(QDialog))
    for _ in range(3):
        _open_every_dialog(window)
        settle()
    left = [type(d).__name__ for d in window.findChildren(QDialog)]
    assert len(left) == before, left


def test_the_probe_cache_has_a_limit_and_keeps_the_newest(tmp_path, monkeypatch):
    clear_probe_cache()
    monkeypatch.setattr(audio_metadata, "PROBE_CACHE_LIMIT", 20)
    files = [write_wav(tmp_path / f"f{i:03d}.wav", seconds=0.01) for i in range(50)]
    probe_media_files_batch_worker(files)
    assert get_probe_cache_size() == 20
    # The newest answers are kept: reading them again starts no ffprobe.
    assert all((str(p), p.stat().st_size, p.stat().st_mtime) in audio_metadata._PROBE_CACHE for p in files[-20:])
    clear_probe_cache()


def test_the_limit_of_the_program_is_large_enough_for_a_big_merge():
    """A merge of a few hundred files must stay in the cache while it is planned and checked."""
    assert audio_metadata.PROBE_CACHE_LIMIT >= 2000
