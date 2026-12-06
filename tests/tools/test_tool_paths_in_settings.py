"""Behaviour that used to be bent to fit the test environment.

All tests use real Qt widgets and the real QueueManager / FFmpegProcessRunner.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import time

import pytest

from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication, QMessageBox

from stitchcut.core.models import CutMode, CutTaskConfig, TaskItem, TaskStatus, TaskType, TimeRange
from stitchcut.ui.main_window import MainWindow
from tests.qt_wait import run_now


def _pump_until(predicate, timeout_s: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def _cut_task(src: Path, out: Path, task_id: str) -> TaskItem:
    return TaskItem(
        task_id=task_id,
        task_type=TaskType.CUT,
        source_description=src.name,
        target_description=out.name,
        output_path=out,
        cut_config=CutTaskConfig(
            source_path=src,
            time_range=TimeRange(start_seconds=0.0, end_seconds=1.0),
            output_path=out,
            cut_mode=CutMode.ORIGINAL,
        ),
    )


def test_test_tools_reports_missing_custom_ffmpeg(tmp_path):
    """A custom path that does not exist must fail the check, whatever its name."""
    win = MainWindow(config_dir=tmp_path / "cfg")
    sv = win.settings_view
    sv.txt_ffmpeg_path.setText(str(tmp_path / "moj_ffmpeg.exe"))
    sv._on_test_tools_clicked()
    status = sv.lbl_tools_status.text()
    assert "properly installed" not in status, (
        f"missing custom ffmpeg was reported as working (fell back to PATH): {status!r}"
    )


@pytest.mark.parametrize(("language", "words"), [
    ("en", ("Test failed", "exit codes: ffmpeg 3, ffprobe 0")),
    ("pl", ("Test nie powiódł się", "kody wyjścia: ffmpeg 3, ffprobe 0")),
])
def test_test_tools_names_the_exit_codes_of_a_program_that_fails(tmp_path, language, words):
    """A program at the FFmpeg path that runs but ends with an error: the check says so, with its code."""
    ffprobe = shutil.which("ffprobe")
    if ffprobe is None:
        pytest.skip("needs ffprobe")
    failing = tmp_path / "ffmpeg_konczy_bledem.bat"
    failing.write_text("@echo off\r\necho not ffmpeg\r\nexit /b 3\r\n", encoding="ascii")
    win = MainWindow(config_dir=tmp_path / "cfg")
    win._on_language_changed(language)
    sv = win.settings_view
    sv.txt_ffmpeg_path.setText(str(failing))
    sv.txt_ffprobe_path.setText(ffprobe)
    sv.btn_test_tools.click()
    status = sv.lbl_tools_status.text()
    for word in words:
        assert word in status, status
    assert sv.lbl_tools_status.property("tone") == "error"


def test_ffmpeg_path_change_applies_without_restart(tmp_path, make_synthetic_audio):
    """A path edited in Settings is used by the next task, without saving or restarting."""
    src = make_synthetic_audio("src.wav", duration_sec=2.0)
    # An existing executable that is not ffmpeg: it exits with an error immediately.
    fake = tmp_path / "not_ffmpeg.bat"
    fake.write_text("@echo off\r\nexit /b 7\r\n", encoding="utf-8")

    win = MainWindow(config_dir=tmp_path / "cfg")
    win.settings_view.txt_ffmpeg_path.setText(str(fake))

    qm = win.queue_manager
    run_now(qm, _cut_task(src, tmp_path / "out.wav", "t1"))
    task = qm.get_task("t1")
    assert _pump_until(lambda: task.status not in (TaskStatus.PENDING, TaskStatus.RUNNING))
    assert task.ffmpeg_command and Path(task.ffmpeg_command[0]) == fake, (
        f"task ignored the ffmpeg path set in Settings: {task.ffmpeg_command[:1]}"
    )


def test_close_with_running_task_asks_with_real_dialog(tmp_path, make_synthetic_audio):
    """With the real QMessageBox, closing during a task must ask; 'No' keeps the window."""
    src = make_synthetic_audio("long.wav", duration_sec=600.0, sample_rate=8000, channels=1)
    win = MainWindow(config_dir=tmp_path / "cfg")
    qm = win.queue_manager

    from stitchcut.core.models import AudioOutputConfig, AudioOutputFormat

    task = _cut_task(src, tmp_path / "out.mp3", "t1")
    task.cut_config = CutTaskConfig(
        source_path=src,
        time_range=TimeRange(start_seconds=0.0, end_seconds=600.0),
        output_path=tmp_path / "out.mp3",
        cut_mode=CutMode.AUDIO_EXTRACT,
        output_config=AudioOutputConfig(format=AudioOutputFormat.MP3),
    )
    run_now(qm, task)
    assert qm.has_live_process

    seen: list[str] = []

    def answer_no() -> None:
        box = QApplication.activeModalWidget()
        if isinstance(box, QMessageBox):
            seen.append(box.text())
            box.button(QMessageBox.StandardButton.No).click()
        else:
            QTimer.singleShot(20, answer_no)

    QTimer.singleShot(0, answer_no)
    event = QCloseEvent()
    win.closeEvent(event)

    try:
        assert seen, "closing with a running task did not show the confirmation dialog"
        assert not event.isAccepted(), "answering 'No' still closed the window"
        assert qm.get_task("t1").status == TaskStatus.RUNNING
    finally:
        qm.shutdown()
