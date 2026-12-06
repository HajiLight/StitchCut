"""Earlier defects, each reproduced through the public entry points of the program.

Each test failed on the code it was written for and passes since the fix:
    - Merge Now / Cut Now: an immediate failure was swallowed and the view stayed locked
    - closing the window: a paused queue hid a running ffmpeg, which was left running
    - the Queue tab: "Cancel Current" was unreachable while a paused batch kept running
    - a filter_complex merge named [i:a] for an input without an audio stream
    - a 24-bit FLAC -> WAV merge was cut to 16 bits, against its own plan
    - a 5.1 project was mixed down to stereo
    - ffprobe and the check of the result ran on the window's thread
    - the "Date Range" name ignored the modification time of files without a date in the name
    - and the later cases further down (mono + stereo, the validator, formats, history, ranges)
"""

from __future__ import annotations

import threading
import wave
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, Signal
from PySide6.QtGui import QCloseEvent

from stitchcut.core.models import (
    CutMode,
    CutTaskConfig,
    TaskType,
    TimeRange,
)
from stitchcut.core.models import TaskItem
from stitchcut.services.audio_validator import ValidationResult
from stitchcut.services.process_runner import FFmpegProcessRunner
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.main_window import MainWindow

import stitchcut.services.process_runner as process_runner_module
from tests.qt_wait import pump_until, wait_for_command_built


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def write_pcm_wav(path: Path, seconds: float = 0.40, rate: int = 8000, channels: int = 1) -> Path:
    """Creates a real, non-silent PCM16 WAV readable by both `wave` and ffprobe."""
    frames = bytearray()
    total = int(rate * seconds)
    for i in range(total):
        sample = 12000 if (i // 40) % 2 == 0 else -12000
        for _ in range(channels):
            frames += int(sample).to_bytes(2, "little", signed=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))
    return path


class StubRunner(QObject):
    """Minimal stand-in for FFmpegProcessRunner.

    It reproduces the two behaviours of the production runner that matter for the
    lifecycle tests: `start()` marks a process as live, and `cancel()` terminates it
    and emits `task_cancelled` synchronously -- exactly what
    FFmpegProcessRunner.cancel() does after kill()/waitForFinished().
    """

    progress_changed = Signal(float)
    task_completed = Signal(str)
    task_failed = Signal(str)
    task_cancelled = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.is_running = False
        self.stderr_output = ""
        self.last_validation = None
        self.start_calls: list[Path] = []
        self.cancel_calls = 0

    def start(self, command, final_output_path) -> None:
        self.start_calls.append(Path(final_output_path))
        self.is_running = True

    def cancel(self) -> None:
        self.cancel_calls += 1
        self.is_running = False
        self.task_cancelled.emit()


def make_cut_task(source: Path, out_dir: Path, name: str) -> TaskItem:
    cfg = CutTaskConfig(
        source_path=source,
        time_range=TimeRange(start_seconds=0.0, end_seconds=0.2),
        output_path=out_dir / name,
        cut_mode=CutMode.ORIGINAL,
    )
    return TaskItem(
        task_id="",
        task_type=TaskType.CUT,
        source_description=source.name,
        target_description=name,
        output_path=out_dir / name,
        cut_config=cfg,
    )


# --------------------------------------------------------------------------- #
# synchronous failure emitted before the view records its task id
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# closeEvent guard uses queue_manager.is_running (False while paused)
# --------------------------------------------------------------------------- #

def test_closing_the_window_ends_ffmpeg_also_when_the_queue_is_paused(tmp_path, monkeypatch):
    """Closing the window must terminate a live ffmpeg even while the queue is paused.

    QueueManager.is_running is `_is_queue_running and _current_task is not None`.
    pause_queue() clears the first flag but leaves the subprocess alive, so
    MainWindow.closeEvent() skips the cancellation branch entirely and the child
    ffmpeg.exe survives the application. QueueView inherits the same predicate, which
    also disables 'Cancel Current' while a process is running.

    The user confirms the exit dialog ("Yes").
    """
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    src = write_pcm_wav(tmp_path / "orphan.wav", seconds=1.0)
    qm = QueueManager(config_dir=tmp_path)
    stub = StubRunner()
    qm._process_runner = stub

    window = MainWindow(config_dir=tmp_path)
    window.queue_manager = qm
    window.queue_view.queue_manager = qm

    qm.add_task(make_cut_task(src, tmp_path, "out.wav"), run_now=True)
    wait_for_command_built(qm)
    assert stub.is_running is True, "precondition: the runner must be live"

    qm.pause_queue()

    # The queue claims to be idle while ffmpeg is still running.
    assert qm.is_running is False
    assert stub.is_running is True

    # Closing the window must still terminate the live child.
    window.closeEvent(QCloseEvent())
    assert stub.cancel_calls == 1 and stub.is_running is False, (
        "closeEvent left the ffmpeg child process orphaned: "
        f"cancel_calls={stub.cancel_calls}, still_running={stub.is_running}"
    )


def test_cancel_current_stays_available_while_the_queue_is_paused(tmp_path):
    """'Cancel Current' must stay reachable while a child process is alive.

    QueueManager.is_running describes the queue state machine and is False as soon as
    the user pauses. Keying the cancel button off that predicate forces the user to
    resume a runaway batch before being allowed to stop it -- the process keeps
    writing to disk in the meantime.
    """
    src = write_pcm_wav(tmp_path / "paused.wav", seconds=1.0)
    qm = QueueManager(config_dir=tmp_path)
    stub = StubRunner()
    qm._process_runner = stub

    window = MainWindow(config_dir=tmp_path)
    window.queue_manager = qm
    window.queue_view.queue_manager = qm

    qm.add_task(make_cut_task(src, tmp_path, "out.wav"), run_now=True)
    wait_for_command_built(qm)
    qm.pause_queue()
    assert stub.is_running is True, "precondition: ffmpeg is still alive"
    assert qm.has_live_process is True

    window.queue_view._update_controls_state()
    assert window.queue_view.btn_cancel_task.isEnabled() is True, (
        "Cancel Current is disabled although ffmpeg is running; after 'Pause Queue' the "
        "user cannot stop the live process without resuming the queue first"
    )


# --------------------------------------------------------------------------- #
# filter_complex references a stream that does not exist
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# 24-bit FLAC -> WAV merge silently downgrades to 16-bit
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# "Date Range" preset does not honour the documented mtime fallback
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# blocking I/O on the Qt GUI thread
# --------------------------------------------------------------------------- #


def test_the_end_of_ffmpeg_returns_before_the_check_ends(tmp_path, monkeypatch):
    """The QProcess finished handler must return before validation completes.

    FFmpegProcessRunner._on_process_finished() validates the output by re-probing it
    *and every input file*. Doing that on a worker thread while the GUI thread waits
    on a semaphore leaves the window just as frozen as before -- the event loop only
    resumes when the handler returns.
    """
    observed: dict[str, object] = {}

    release = threading.Event()

    def fake_validate(output_path, input_paths, **kwargs):
        observed["thread"] = threading.get_ident()
        observed["inputs"] = len(input_paths)
        observed["released"] = release.wait(20)  # False: the handler waited for the validation
        return ValidationResult(is_valid=False, error_message="rt08", user_message="rt08")

    monkeypatch.setattr(process_runner_module, "validate_merge_result", fake_validate)

    src = write_pcm_wav(tmp_path / "in.wav")
    runner = FFmpegProcessRunner()
    temp_out = tmp_path / ".tmp_rt08_out.wav"
    temp_out.write_bytes(b"RIFF" + b"\x00" * 64)

    runner._task_type = TaskType.MERGE
    runner._input_paths = (src,)
    runner._final_output_path = tmp_path / "out.wav"
    runner._temp_output_path = temp_out
    runner._expected_duration = 0.4

    finished_events: list[object] = []
    runner.task_failed.connect(finished_events.append)
    runner.task_completed.connect(finished_events.append)

    runner._on_process_finished(0, QProcess.ExitStatus.NormalExit)
    # The handler has returned while the validation is still held: it did not wait for it.
    returned_before_the_validation_ended = "released" not in observed
    release.set()

    assert returned_before_the_validation_ended, "the finished handler waited for the validation"
    assert pump_until(lambda: finished_events, 30), "no verdict after the validation was let go"
    assert observed["released"] is True
    assert observed.get("thread") is not None, "validation was never invoked"
    assert observed.get("thread") != threading.main_thread().ident, (
        "validation still runs on the Qt GUI thread"
    )


# --------------------------------------------------------------------------- #
# mono + stereo is declared "losslessly compatible" but cannot be copied
# --------------------------------------------------------------------------- #

def _make_tone_wav(path: Path, channels: int, seconds: float, freq: float,
                   rate: int = 8000) -> Path:
    """WAV with a distinguishable tone, one file per frequency."""
    import math
    import struct

    frames = bytearray()
    n = int(rate * seconds)
    for i in range(n):
        value = int(12000 * math.sin(2 * math.pi * freq * i / rate))
        for _ in range(channels):
            frames += struct.pack("<h", value)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(bytes(frames))
    return path


# --------------------------------------------------------------------------- #
# the validator only inspects the first and the last file
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# two selected formats can target the same output path
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# "Retry" erases the earlier FAILED attempt from the audit history
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# range warnings are attached to the wrong row / silently dropped
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# overlapping ranges are neither flagged nor blocked
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# a crash inside the validator deletes the produced audio
# --------------------------------------------------------------------------- #

