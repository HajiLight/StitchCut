"""A wrong FFmpeg path in Settings is an error, not a silent switch to another FFmpeg.

The user chose that file on purpose (a version, a build with other encoders), so a task finished
by a different copy from PATH would be untrue.  ffprobe already behaves this way.
"""

from __future__ import annotations

import shutil

import pytest

from stitchcut.core.models import TaskStatus
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_merge_files

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")


@pytest.fixture
def window(tmp_path):
    win = MainWindow(config_dir=tmp_path / "cfg")
    win.resize(1280, 800)
    win.show()
    yield win
    win.close()


def merge(window, tmp_path):
    view = window.merge_view
    view.add_files([write_wav(tmp_path / "x.wav", seconds=0.2), write_wav(tmp_path / "y.wav", seconds=0.2)])
    wait_for_merge_files(view)
    view.txt_output_dir.setText(str(tmp_path))
    view.btn_merge_now.click()
    task = window.queue_manager.get_tasks()[-1]
    ended = (TaskStatus.COMPLETED, TaskStatus.FAILED)
    assert pump_until(lambda: task.status in ended and not window.queue_manager.has_live_process, 30)
    return task


def test_a_missing_file_stops_the_task_and_names_the_path(window, tmp_path):
    wrong = tmp_path / "nie_ma.exe"
    window.settings_view.txt_ffmpeg_path.setText(str(wrong))

    task = merge(window, tmp_path)

    assert task.status is TaskStatus.FAILED
    assert str(wrong) in task.error_message
    assert not task.output_path.exists()
    assert not list(tmp_path.glob(".tmp_*"))
    assert window.merge_view.lbl_status.isVisibleTo(window.merge_view)
    assert "Settings" in window.merge_view.lbl_status.text() or "Ustawienia" in window.merge_view.lbl_status.text()


def test_the_banner_shows_up_for_a_wrong_path(window, tmp_path):
    window.settings_view.txt_ffmpeg_path.setText(str(tmp_path / "nie_ma.exe"))
    assert window.banner_tools_missing.isVisibleTo(window)


def test_a_real_custom_path_is_used(window, tmp_path):
    copy = tmp_path / "moj_ffmpeg.exe"
    shutil.copy(shutil.which("ffmpeg"), copy)
    window.settings_view.txt_ffmpeg_path.setText(str(copy))

    task = merge(window, tmp_path)

    assert task.status is TaskStatus.COMPLETED, task.error_message
    assert task.ffmpeg_command[0] == str(copy)
    assert not window.banner_tools_missing.isVisibleTo(window)


def test_an_empty_field_means_the_system_path(window, tmp_path):
    window.settings_view.txt_ffmpeg_path.setText("")
    task = merge(window, tmp_path)
    assert task.status is TaskStatus.COMPLETED, task.error_message
    assert task.ffmpeg_command[0] == "ffmpeg"
