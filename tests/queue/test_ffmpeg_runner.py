"""Tests for the asynchronous QProcess runner."""

from pathlib import Path
import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.core.models import CutTaskConfig, TimeRange
from stitchcut.services.ffmpeg_builder import build_cut_command
from stitchcut.services.process_runner import FFmpegProcessRunner


@pytest.fixture(scope="session", autouse=True)
def qapp():
    app = QCoreApplication.instance()
    if app is None:
        app = QCoreApplication([])
    return app


def test_process_runner_successful_execution(make_synthetic_audio, tmp_path: Path):
    src = make_synthetic_audio("src.wav", duration_sec=4.0)
    out = tmp_path / "cut_output.wav"

    tr = TimeRange(start_seconds=1.0, end_seconds=3.0)
    cfg = CutTaskConfig(source_path=src, time_range=tr, output_path=out)
    cmd = build_cut_command(cfg)

    runner = FFmpegProcessRunner()
    progress_events: list[float] = []
    completed_events: list[str] = []
    failed_events: list[str] = []

    runner.progress_changed.connect(progress_events.append)
    runner.task_completed.connect(completed_events.append)
    runner.task_failed.connect(failed_events.append)

    runner.start(cmd, out)
    assert runner.is_running is True

    # Wait for completion
    finished = runner.wait_for_finished(10000)
    assert finished is True
    assert len(failed_events) == 0
    assert len(completed_events) == 1
    assert completed_events[0] == str(out.resolve())
    assert out.exists()
    assert out.stat().st_size > 0

    # Ensure no lingering .tmp_* files
    tmp_files = list(tmp_path.glob(".tmp_*"))
    assert len(tmp_files) == 0


def test_process_runner_cancellation_cleans_up(make_synthetic_audio, tmp_path: Path):
    src = make_synthetic_audio("src_long.wav", duration_sec=10.0)
    out = tmp_path / "cancelled_output.wav"

    tr = TimeRange(start_seconds=0.0, end_seconds=10.0)
    cfg = CutTaskConfig(source_path=src, time_range=tr, output_path=out)
    cmd = build_cut_command(cfg)

    runner = FFmpegProcessRunner()
    cancelled_events: list[bool] = []
    runner.task_cancelled.connect(lambda: cancelled_events.append(True))

    runner.start(cmd, out)
    assert runner.is_running is True

    # Cancel immediately
    runner.cancel()
    assert len(cancelled_events) == 1
    assert not out.exists()

    # Ensure no temp files left behind
    tmp_files = list(tmp_path.glob(".tmp_*"))
    assert len(tmp_files) == 0
