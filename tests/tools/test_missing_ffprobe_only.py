"""FFmpeg is there, ffprobe is not: the file is fine and the message must say what is missing.

The missing tool is real: PATH points at a folder without ffprobe for the whole test.  WAV files
are read without ffprobe, so the task used to run, and only its check then called the good result
"corrupted" and left a BLAD_WALIDACJI_ file behind.
"""

from __future__ import annotations

from pathlib import Path
import shutil

import pytest

from stitchcut.core.audio_metadata import clear_probe_cache, set_configured_ffprobe_path
from stitchcut.core.models import MergeTaskConfig, TaskStatus, TaskType
from stitchcut.services.ffmpeg_builder import build_merge_command
from stitchcut.services.process_runner import FFmpegProcessRunner
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source, wait_for_merge_files

REAL_FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(REAL_FFMPEG is None, reason="ffmpeg not available")


@pytest.fixture
def window(tmp_path, monkeypatch):
    empty = tmp_path / "pusty_path"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    clear_probe_cache()
    win = MainWindow(config_dir=tmp_path / "cfg")
    win.settings_view.txt_ffmpeg_path.setText(REAL_FFMPEG)
    win.resize(1280, 800)
    win.show()
    yield win
    win.close()
    clear_probe_cache()


def finished(window) -> object:
    task = window.queue_manager.get_tasks()[-1]
    ended = (TaskStatus.COMPLETED, TaskStatus.FAILED)
    assert pump_until(lambda: task.status in ended and not window.queue_manager.has_live_process, 30)
    return task


def assert_says_ffprobe_is_missing(task, folder: Path) -> None:
    assert task.status is TaskStatus.FAILED
    assert "ffprobe" in task.error_message.splitlines()[0]
    for word in ("uszkodzony", "corrupted"):
        assert word not in task.error_message
    assert not list(folder.glob("BLAD_WALIDACJI_*"))
    assert not list(folder.glob(".tmp_*"))
    assert not task.ffmpeg_command, "FFmpeg must not even start: its work could not be checked"


def test_merge(window, tmp_path):
    view = window.merge_view
    view.add_files([write_wav(tmp_path / "x.wav", seconds=0.2), write_wav(tmp_path / "y.wav", seconds=0.2)])
    wait_for_merge_files(view)
    view.txt_output_dir.setText(str(tmp_path))
    view.btn_merge_now.click()
    assert_says_ffprobe_is_missing(finished(window), tmp_path)
    assert window.banner_tools_missing.isVisibleTo(window)


def test_cut(window, tmp_path):
    view = window.cut_view
    view.set_source(write_wav(tmp_path / "x.wav", seconds=2.0))
    wait_for_cut_source(view)
    view.txt_output_dir.setText(str(tmp_path))
    # The Cut tab reads its source with ffprobe, so it knows at once and offers nothing to run.
    assert not view.btn_cut_now.isEnabled()
    assert "ffprobe" in view.lbl_source_meta.text().lower()
    assert window.queue_manager.get_tasks() == []


def test_wrong_ffprobe_path_in_settings(tmp_path):
    set_configured_ffprobe_path(tmp_path / "nie_ma_ffprobe.exe")
    try:
        win = MainWindow(config_dir=tmp_path / "cfg")
        win.settings_view.txt_ffprobe_path.setText(str(tmp_path / "nie_ma_ffprobe.exe"))
        view = win.merge_view
        view.add_files([write_wav(tmp_path / "x.wav", seconds=0.2), write_wav(tmp_path / "y.wav", seconds=0.2)])
        wait_for_merge_files(view)
        view.txt_output_dir.setText(str(tmp_path))
        view.btn_merge_now.click()
        assert_says_ffprobe_is_missing(finished(win), tmp_path)
        win.close()
    finally:
        set_configured_ffprobe_path(None)


def test_ffprobe_gone_during_the_task_keeps_the_file_and_says_so(tmp_path):
    """FFmpeg has finished but the check cannot run: the result may be good, so it stays."""
    files = (write_wav(tmp_path / "x.wav", seconds=0.2), write_wav(tmp_path / "y.mp3.wav", seconds=0.2))
    out = tmp_path / "wynik.wav"
    cmd = build_merge_command(MergeTaskConfig(input_paths=files, output_path=out), temp_dir=tmp_path)
    assert cmd.task_type is TaskType.MERGE

    runner = FFmpegProcessRunner()
    messages: list[str] = []
    runner.task_failed.connect(messages.append)
    set_configured_ffprobe_path(tmp_path / "nie_ma_ffprobe.exe")
    clear_probe_cache()
    try:
        runner.start(cmd, out)
        assert pump_until(lambda: not runner.is_running, 30)
    finally:
        set_configured_ffprobe_path(None)
        clear_probe_cache()

    assert len(messages) == 1
    assert "uszkodzony" not in messages[0] and "corrupted" not in messages[0]
    assert "ffprobe" in messages[0]
    assert list(tmp_path.glob("BLAD_WALIDACJI_*")), "the finished work is kept for the user"
