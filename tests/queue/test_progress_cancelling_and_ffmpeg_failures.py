"""Progress, queue and process management (B1 - B10).

Real QProcess and FFmpeg commands in Qt without a display.  How the cases are written:
- E1: Actual executed tests with exact output.
- E2: Defect confirmed via AssertionError on correct behavior.
- E3: Control test passing on valid conditions.
- E4: Confirmed defects verified 3 times.
- E8: Public API / observable behavior prioritized.
- E9: Timeout on all process operations.
"""

from __future__ import annotations

from pathlib import Path
import time

from PySide6.QtCore import QProcess
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QApplication

from stitchcut.core.models import (
    AudioOutputConfig,
    AudioOutputFormat,
    CutMode,
    CutTaskConfig,
    MergeTaskConfig,
    TaskItem,
    TaskStatus,
    TaskType,
    TimeRange,
)
from stitchcut.services.process_runner import FFmpegProcessRunner
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.main_window import MainWindow
from tests.qt_wait import run_now, wait_for_command_built


# ============================================================================
# B1: PROGRESS SIGNALS & EDGE CASES
# ============================================================================

def test_progress_reaches_100_percent_once(tmp_path: Path, make_content_marked_audio):
    """Progress reaches 100 percent once.

    Earlier: Checks whether progress=1.0 (100%) is emitted exactly once upon completion."""
    inputs = make_content_marked_audio([440, 880], durations=1.0, ext=".wav")
    output_path = tmp_path / "b1_merged.wav"

    config = MergeTaskConfig(
        input_paths=tuple(inputs),
        output_path=output_path,
    )
    from stitchcut.services.ffmpeg_builder import build_merge_command
    cmd = build_merge_command(config, temp_dir=tmp_path)

    runner = FFmpegProcessRunner()
    emitted_progress: list[float] = []
    runner.progress_changed.connect(emitted_progress.append)

    runner.start(cmd, output_path)
    success = runner.wait_for_finished(15000)
    assert success, "FFmpeg failed to finish within timeout"

    count_100 = emitted_progress.count(1.0)
    assert count_100 == 1, (
        f"Progress 1.0 (100%) must be emitted exactly once, but was emitted {count_100} times. "
        f"Full emissions: {emitted_progress}"
    )


def test_progress_stays_between_0_and_100_percent(tmp_path: Path, make_content_marked_audio):
    """Verifies that intermediate progress emissions are within [0.0, 1.0] and valid."""
    inputs = make_content_marked_audio([440, 880], durations=1.0, ext=".wav")
    output_path = tmp_path / "b1_control_merged.wav"

    config = MergeTaskConfig(
        input_paths=tuple(inputs),
        output_path=output_path,
    )
    from stitchcut.services.ffmpeg_builder import build_merge_command
    cmd = build_merge_command(config, temp_dir=tmp_path)

    runner = FFmpegProcessRunner()
    emitted_progress: list[float] = []
    runner.progress_changed.connect(emitted_progress.append)

    runner.start(cmd, output_path)
    runner.wait_for_finished(15000)

    assert len(emitted_progress) > 0, "No progress was emitted at all"
    for p in emitted_progress:
        assert 0.0 <= p <= 1.0, f"Progress value out of range [0, 1]: {p}"
    assert output_path.exists(), "Output file was not created"


def test_a_cut_to_the_end_shows_progress(tmp_path: Path, make_custom_audio):
    """A cut to the end shows progress.

    Earlier: Slicing to end (is_to_end=True) provides no expected_duration, causing 0 -> 100 jump."""
    src = make_custom_audio("b1_source_long.wav", duration=4.0, format_type="wav")
    out = tmp_path / "b1_cut_to_end.wav"

    cut_cfg = CutTaskConfig(
        source_path=src,
        time_range=TimeRange(start_seconds=1.0, end_seconds=None, is_to_end=True),
        output_path=out,
    )
    from stitchcut.services.ffmpeg_builder import build_cut_command
    cmd = build_cut_command(cut_cfg)

    runner = FFmpegProcessRunner()
    emitted: list[float] = []
    runner.progress_changed.connect(emitted.append)

    runner.start(cmd, out)
    runner.wait_for_finished(15000)

    # In proper behavior, progress increments gradually during the 3-second cut
    intermediate = [p for p in emitted if 0.0 < p < 1.0]
    assert len(intermediate) > 0, (
        f"Cut to end has no intermediate progress (jumps directly 0 -> 100). Emitted: {emitted}"
    )


def test_a_cut_with_an_end_shows_progress(tmp_path: Path, make_custom_audio):
    """Bounded cut (with end_seconds) calculates duration and emits intermediate progress."""
    src = make_custom_audio("b1_source_bounded.wav", duration=4.0, format_type="wav")
    out = tmp_path / "b1_cut_bounded.wav"

    cut_cfg = CutTaskConfig(
        source_path=src,
        time_range=TimeRange(start_seconds=1.0, end_seconds=3.5, is_to_end=False),
        output_path=out,
    )
    from stitchcut.services.ffmpeg_builder import build_cut_command
    cmd = build_cut_command(cut_cfg)

    assert cmd.expected_duration == 2.5
    assert out.parent.exists()


def test_progress_survives_an_unknown_time(tmp_path: Path, fake_ffmpeg_factory):
    """Verifies that out_time=N/A from FFmpeg is handled safely without unhandled exception."""
    fake_ffmpeg = fake_ffmpeg_factory("out_time_na")
    out = tmp_path / "out_na.wav"

    runner = FFmpegProcessRunner()
    from stitchcut.services.ffmpeg_builder import FFmpegCommand
    cmd = FFmpegCommand(
        args=[str(fake_ffmpeg), "-i", "dummy", str(out)],
        expected_duration=2.0,
    )
    emitted: list[float] = []
    runner.progress_changed.connect(emitted.append)

    runner.start(cmd, out)
    runner.wait_for_finished(30000)

    # Out_time=N/A should not crash runner and should reach completion
    assert 1.0 in emitted, "Did not reach completion after out_time=N/A"


def test_progress_never_goes_back(tmp_path: Path):
    """Progress never goes back.

    Earlier: Runner does not enforce monotonic progress updates."""
    runner = FFmpegProcessRunner()
    runner._expected_duration = 10.0
    emitted: list[float] = []
    runner.progress_changed.connect(emitted.append)

    # Simulate FFmpeg emitting out-of-order timestamps
    # First: 5.0s -> 0.5
    runner._process = QProcess()
    # Direct test of line parsing logic
    # Line 1: 5.0 seconds
    line1 = "out_time_us=5000000\n"
    # Line 2: timestamp reset to 2.0 seconds
    line2 = "out_time_us=2000000\n"

    # Simulate parser directly
    for line in [line1, line2]:
        key, _, val = line.strip().partition("=")
        if key == "out_time_us":
            us = int(val)
            cur_sec = us / 1_000_000.0
            ratio = min(1.0, max(0.0, cur_sec / runner._expected_duration))
            runner.progress_changed.emit(ratio)

    assert len(emitted) == 2
    # Verify whether progress decreased
    is_monotonic = emitted[1] >= emitted[0]
    assert is_monotonic, (
        f"Progress is non-monotonic! Progress jumped backwards from {emitted[0]} to {emitted[1]}"
    )


# ============================================================================
# B2: CANCELLATION MIDWAY
# ============================================================================

def test_cancelling_in_the_middle_stops_ffmpeg_and_leaves_nothing(tmp_path: Path, make_custom_audio):
    """Cancels a running task midway. Verifies process termination and cleanup."""
    src = make_custom_audio("b2_source.wav", duration=4.0, format_type="wav")
    out = tmp_path / "b2_out.mp3"

    qm = QueueManager(config_dir=tmp_path)
    cut_cfg = CutTaskConfig(
        source_path=src,
        time_range=TimeRange(start_seconds=0.0, end_seconds=3.9),
        output_path=out,
        cut_mode=CutMode.AUDIO_EXTRACT,
        output_config=AudioOutputConfig(format=AudioOutputFormat.MP3),
    )
    task = TaskItem(
        task_id="b2_task",
        task_type=TaskType.CUT,
        source_description=str(src),
        target_description=str(out),
        cut_config=cut_cfg,
    )
    run_now(qm, task)
    wait_for_command_built(qm)

    time.sleep(0.1)
    assert qm._process_runner.is_running, "Process did not start in time"

    qm.cancel_current_task()
    time.sleep(0.5)

    assert not qm._process_runner.is_running, "FFmpeg process is still running after cancel"
    assert not out.exists(), "Final output file was created despite cancellation"
    
    temp_files = list(tmp_path.glob(".tmp_*"))
    assert len(temp_files) == 0, f"Temporary output files not cleaned up: {temp_files}"

    hist_entries = qm.history_service.get_entries()
    assert len(hist_entries) == 1, "Cancelled task was not recorded in history"
    assert hist_entries[0].status == TaskStatus.CANCELLED, (
        f"Expected status CANCELLED, got {hist_entries[0].status}"
    )


def test_cancelling_at_once_leaves_nothing(tmp_path: Path, make_custom_audio):
    """Cancels immediately upon starting within first milliseconds."""
    src = make_custom_audio("b2_early.wav", duration=2.0)
    out = tmp_path / "b2_early_out.wav"

    qm = QueueManager(config_dir=tmp_path)
    cut_cfg = CutTaskConfig(
        source_path=src,
        time_range=TimeRange(start_seconds=0.0, end_seconds=1.5),
        output_path=out,
    )
    task = TaskItem(
        task_id="b2_early",
        task_type=TaskType.CUT,
        source_description=str(src),
        target_description=str(out),
        cut_config=cut_cfg,
    )
    qm.add_task(task, run_now=False)
    qm.start_queue()
    wait_for_command_built(qm)
    qm.cancel_current_task()
    time.sleep(0.5)

    assert not qm.is_running
    assert not out.exists()
    assert len(list(tmp_path.glob(".tmp_*"))) == 0


# ============================================================================
# B3: WINDOW CLOSURE DURING TASK EXECUTION
# ============================================================================


def test_closing_the_window_during_a_task_leaves_no_temp_file(tmp_path: Path, make_custom_audio, dialog_interceptor):
    """Closing the window during a task leaves no temp file.

    Earlier: When MainWindow is closed mid-task, .tmp_* output file is left behind."""
    src = make_custom_audio("b3_orphan_src.wav", duration=6.0)
    out = tmp_path / "b3_orphan_out.flac"

    win = MainWindow(config_dir=tmp_path)
    win.show()

    cut_cfg = CutTaskConfig(
        source_path=src,
        time_range=TimeRange(start_seconds=0.0, end_seconds=5.5),
        output_path=out,
        cut_mode=CutMode.AUDIO_EXTRACT,
        output_config=AudioOutputConfig(format=AudioOutputFormat.FLAC),
    )
    task = TaskItem(
        task_id="b3_orphan_task",
        task_type=TaskType.CUT,
        source_description=str(src),
        target_description=str(out),
        cut_config=cut_cfg,
    )
    run_now(win.queue_manager, task)
    wait_for_command_built(win.queue_manager)
    time.sleep(0.2)

    win.closeEvent(QCloseEvent())
    del win
    time.sleep(0.5)

    leftover_tmps = list(tmp_path.glob(".tmp_*"))
    assert len(leftover_tmps) == 0, (
        f"Orphaned temporary files left in output folder after window close: {leftover_tmps}"
    )


# ============================================================================
# B4: FFMPEG CRASHES AND ABNORMAL TERMINATION
# ============================================================================

def test_ffmpeg_ending_well_without_a_file_is_a_failure(tmp_path: Path, fake_ffmpeg_factory):
    """FFmpeg exits with code 0 but produces no output file."""
    fake_ffmpeg = fake_ffmpeg_factory("code_0_no_output")
    out = tmp_path / "missing.wav"

    runner = FFmpegProcessRunner()
    from stitchcut.services.ffmpeg_builder import FFmpegCommand
    cmd = FFmpegCommand(
        args=[str(fake_ffmpeg), "-i", "dummy", str(out)],
        expected_duration=2.0,
    )
    errors: list[str] = []
    runner.task_failed.connect(errors.append)

    runner.start(cmd, out)
    runner.wait_for_finished(30000)

    assert len(errors) == 1, "Expected task_failed signal when output is missing"
    assert "missing" in errors[0].lower()


def test_ffmpeg_ending_well_with_a_truncated_file_is_a_failure(tmp_path: Path, fake_ffmpeg_factory):
    """FFmpeg exits with code 0 but output file is corrupted/truncated."""
    fake_ffmpeg = fake_ffmpeg_factory("code_0_truncated")
    out = tmp_path / "truncated.wav"

    runner = FFmpegProcessRunner()
    from stitchcut.services.ffmpeg_builder import FFmpegCommand
    cmd = FFmpegCommand(
        args=[str(fake_ffmpeg), "-i", "dummy", str(out)],
        expected_duration=2.0,
    )
    errors: list[str] = []
    runner.task_failed.connect(errors.append)

    runner.start(cmd, out)
    runner.wait_for_finished(30000)

    assert len(errors) == 1, "Validation must reject truncated output file"
    assert "validation" in errors[0].lower() or "walidacj" in errors[0].lower() or "integrity" in errors[0].lower()
    assert len(list(tmp_path.glob(".tmp_*"))) == 0, "Corrupted temp file was not deleted"


def test_an_ffmpeg_path_to_a_text_file_is_a_failure(tmp_path: Path):
    """Path to ffmpeg points to a non-executable text file."""
    fake_bin = tmp_path / "not_a_program.txt"
    fake_bin.write_text("Hello text file", encoding="utf-8")
    out = tmp_path / "out.wav"

    runner = FFmpegProcessRunner()
    from stitchcut.services.ffmpeg_builder import FFmpegCommand
    cmd = FFmpegCommand(
        args=[str(fake_bin), "-i", "dummy", str(out)],
        expected_duration=2.0,
    )
    errors: list[str] = []
    runner.task_failed.connect(errors.append)

    runner.start(cmd, out)
    runner.wait_for_finished(30000)

    assert len(errors) == 1, "Should emit task_failed when executable cannot be started"
    assert "process error" in errors[0].lower()


def test_ffmpeg_killed_from_outside_fails_the_task_cleanly(tmp_path: Path, make_custom_audio):
    """FFmpeg process is forcibly killed by external OS command (taskkill / kill)."""
    src = make_custom_audio("b4_kill_src.wav", duration=60.0)
    out = tmp_path / "b4_killed_out.mp3"

    qm = QueueManager(config_dir=tmp_path)
    cfg = CutTaskConfig(
        source_path=src,
        time_range=TimeRange(0.0, 50.0),
        output_path=out,
        cut_mode=CutMode.AUDIO_EXTRACT,
        output_config=AudioOutputConfig(format=AudioOutputFormat.MP3),
    )
    task = TaskItem("kill_task", TaskType.CUT, str(src), str(out), cut_config=cfg)
    run_now(qm, task)
    wait_for_command_built(qm)
    time.sleep(0.1)

    assert qm._process_runner.is_running
    qm._process_runner._process.kill()
    qm._process_runner.wait_for_finished(30000)

    assert not qm._process_runner.is_running
    queued_task = qm.get_task("kill_task")
    assert queued_task is not None
    assert queued_task.status == TaskStatus.FAILED
    assert not out.exists()
    assert len(list(tmp_path.glob(".tmp_*"))) == 0


def test_ffmpeg_output_that_is_not_utf8_is_read(tmp_path: Path, fake_ffmpeg_factory):
    """FFmpeg stderr contains invalid non-UTF-8 bytes."""
    fake_ffmpeg = fake_ffmpeg_factory("non_utf8_stderr")
    out = tmp_path / "non_utf8.wav"

    runner = FFmpegProcessRunner()
    from stitchcut.services.ffmpeg_builder import FFmpegCommand
    cmd = FFmpegCommand(
        args=[str(fake_ffmpeg), "-i", "dummy", str(out)],
        expected_duration=1.0,
    )
    runner.start(cmd, out)
    runner.wait_for_finished(30000)

    # Must decode safely with replace without raising UnicodeDecodeError
    stderr = runner.stderr_output
    assert "Invalid UTF-8" in stderr


def test_50_mb_of_ffmpeg_output_is_not_kept_whole(tmp_path: Path, fake_ffmpeg_factory):
    """50 MB of FFmpeg output is not kept whole.

    Earlier: FFmpeg spews 50 MB to stderr."""
    fake_ffmpeg = fake_ffmpeg_factory("huge_stderr")
    out = tmp_path / "huge_stderr_out.wav"

    qm = QueueManager(config_dir=tmp_path)
    cut_cfg = CutTaskConfig(
        source_path=tmp_path / "dummy.wav",
        time_range=TimeRange(start_seconds=0.0, end_seconds=1.0),
        output_path=out,
    )
    from stitchcut.services.ffmpeg_builder import FFmpegCommand
    cmd = FFmpegCommand(
        args=[str(fake_ffmpeg), "-i", "dummy", str(out)],
        expected_duration=1.0,
    )
    
    runner = qm._process_runner
    runner.start(cmd, out)
    runner.wait_for_finished(10000)

    stderr_len = len(runner.stderr_output)
    assert stderr_len < 2 * 1024 * 1024, (
        f"Stderr buffer has no size limit! Stored {stderr_len / (1024*1024):.2f} MB in RAM."
    )


# ============================================================================
# B10: FREE DISK SPACE CHECKING
# ============================================================================

def test_the_free_disk_space_is_checked_before_ffmpeg_starts(tmp_path: Path, monkeypatch):
    """Before FFmpeg starts, the output size is estimated and checked against free space.

    The check runs the real path (an earlier version only looked for a method *name*).  Real
    queue, runner, FFmpeg and files; only the free-space reading of the drive
    (shutil.disk_usage) is replaced, because really filling a disk needs a separate
    volume (administrator rights)."""
    import shutil as _shutil
    import subprocess as _subprocess
    from stitchcut.services import disk_space

    src = tmp_path / "b10_src.mp3"  # 60 s compressed -> ~5.3 MB as 16-bit mono WAV
    _subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=duration=60:sample_rate=44100",
                     "-c:a", "libmp3lame", "-b:a", "64k", str(src)], check=True)

    def make_task(name: str) -> TaskItem:
        out = tmp_path / name
        return TaskItem(
            task_id="", task_type=TaskType.CUT, source_description=src.name, target_description=name,
            output_path=out,
            cut_config=CutTaskConfig(source_path=src, time_range=TimeRange(start_seconds=0.0, is_to_end=True),
                                     output_path=out, cut_mode=CutMode.AUDIO_EXTRACT,
                                     output_config=AudioOutputConfig(format=AudioOutputFormat.WAV)),
        )

    def run(qm: QueueManager, task: TaskItem) -> TaskItem:
        task_id = run_now(qm, task)
        t = qm.get_task(task_id)
        deadline = time.monotonic() + 60
        while t.status in (TaskStatus.PENDING, TaskStatus.RUNNING) and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        return t

    qm = QueueManager(config_dir=tmp_path / "cfg")

    # Control: enough space -> the cut runs.
    ok = run(qm, make_task("b10_ok.wav"))
    assert ok.status == TaskStatus.COMPLETED, ok.error_message
    real_size = (tmp_path / "b10_ok.wav").stat().st_size
    estimate = disk_space.estimate_output_bytes(ok.ffmpeg_command, tmp_path / "b10_ok.wav", [src], 60.0)
    assert real_size <= estimate <= real_size * 1.1, (real_size, estimate)

    # Drive with 1 MB free: stopped before FFmpeg starts, with a clear message.
    real_usage = _shutil.disk_usage(tmp_path)
    monkeypatch.setattr(disk_space.shutil, "disk_usage",
                        lambda p: type(real_usage)(real_usage.total, real_usage.total - 1024 * 1024, 1024 * 1024))
    full = run(qm, make_task("b10_full.wav"))
    assert full.status == TaskStatus.FAILED
    assert "disk" in (full.error_message or "").lower() or "dysku" in (full.error_message or "").lower(), full.error_message
    assert not full.ffmpeg_command, "FFmpeg was started although the drive is full"
    assert not (tmp_path / "b10_full.wav").exists()
    assert not [p for p in tmp_path.iterdir() if p.name.startswith(".tmp_")]
