"""Task lifecycle on real Qt, real FFmpeg, real runner and real queue.

Validation is part of a running task.  The tests below hold the *real* output
validation in flight with a gate (a ``threading.Event`` wrapped around the real
validator function) so that the "validation in progress" window is deterministic
instead of depending on timing.  Nothing else is replaced: QProcess, FFmpeg,
FFmpegProcessRunner and QueueManager are the production objects.
"""

from __future__ import annotations

import json
from pathlib import Path
import threading
import time

import pytest
from PySide6.QtCore import QCoreApplication, QProcess
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QMessageBox

from stitchcut.core.models import (
    AudioOutputConfig,
    AudioOutputFormat,
    CutMode,
    CutTaskConfig,
    TaskItem,
    TaskStatus,
    TaskType,
    TimeRange,
)
import stitchcut.services.process_runner as process_runner_module
from stitchcut.services.queue_manager import QueueManager
from tests.qt_wait import run_now, wait_for_command_built


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def _pump_until(predicate, timeout_s: float = 20.0) -> bool:
    """Test-side event pump: runs the Qt event loop until predicate() is true."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    QCoreApplication.processEvents()
    return bool(predicate())


class ValidationGate:
    """Wraps the real validator and blocks it until released."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()
        self.calls: list[Path] = []
        real = process_runner_module.validate_cut_result
        folder = folder.resolve()

        def gated(output_path, *args, **kwargs):
            # Only gate this test's own outputs, so a straggler from another test can
            # never open (or block on) this gate.
            if Path(output_path).resolve().parent != folder:
                return real(output_path, *args, **kwargs)
            self.calls.append(Path(output_path))
            self.entered.set()
            if not self.release.wait(30.0):
                raise TimeoutError("validation gate was never released")
            return real(output_path, *args, **kwargs)

        monkeypatch.setattr(process_runner_module, "validate_cut_result", gated)


def _cut_task(src: Path, out: Path, task_id: str, start: float = 0.0, end: float = 1.0,
              fmt: AudioOutputFormat = AudioOutputFormat.ORIGINAL) -> TaskItem:
    cfg = CutTaskConfig(
        source_path=src,
        time_range=TimeRange(start_seconds=start, end_seconds=end),
        output_path=out,
        cut_mode=CutMode.ORIGINAL if fmt == AudioOutputFormat.ORIGINAL else CutMode.AUDIO_EXTRACT,
        output_config=AudioOutputConfig(format=fmt),
    )
    return TaskItem(
        task_id=task_id,
        task_type=TaskType.CUT,
        source_description=src.name,
        target_description=out.name,
        output_path=out,
        cut_config=cfg,
    )


def _tmp_leftovers(folder: Path) -> list[Path]:
    return sorted(p for p in folder.glob(".tmp_*") if "queue_state" not in p.name)


@pytest.fixture
def out_dir(tmp_path: Path) -> Path:
    d = tmp_path / "out"
    d.mkdir()
    return d


# --------------------------------------------------------------------------- #
# 1. "Cut now" while the previous task is still being validated
# --------------------------------------------------------------------------- #

def test_start_during_validation_does_not_steal_verdict(tmp_path, out_dir, make_synthetic_audio, monkeypatch):
    src = make_synthetic_audio("src.wav", duration_sec=3.0)
    gate = ValidationGate(monkeypatch, out_dir)
    qm = QueueManager(config_dir=tmp_path / "cfg")

    run_now(qm, _cut_task(src, out_dir / "a.wav", "task_a"))
    wait_for_command_built(qm)
    assert _pump_until(gate.entered.is_set), "task A never reached validation"

    # Task A is validating. The user presses "Cut now" for task B.
    run_now(qm, _cut_task(src, out_dir / "b.wav", "task_b", 1.0, 2.0))
    wait_for_command_built(qm)
    QCoreApplication.processEvents()

    a = qm.get_task("task_a")
    b = qm.get_task("task_b")
    assert a.status == TaskStatus.RUNNING, f"A must still be running while validated, got {a.status}"
    assert b.status == TaskStatus.PENDING, (
        f"B was started while A was still being validated (B status: {b.status})"
    )
    assert len(gate.calls) == 1

    gate.release.set()
    assert _pump_until(lambda: a.status != TaskStatus.RUNNING and b.status not in (TaskStatus.PENDING, TaskStatus.RUNNING)), (
        f"tasks did not finish: A={a.status} B={b.status}"
    )

    assert a.status == TaskStatus.COMPLETED, f"A: {a.status} {a.error_message}"
    assert b.status == TaskStatus.COMPLETED, f"B: {b.status} {b.error_message}"
    assert a.output_path == (out_dir / "a.wav").resolve()
    assert b.output_path == (out_dir / "b.wav").resolve()
    assert a.output_path.exists() and b.output_path.exists()
    assert _tmp_leftovers(out_dir) == [], f"orphaned temp files: {_tmp_leftovers(out_dir)}"
    assert not qm.has_live_process


# --------------------------------------------------------------------------- #
# 2. Cancel while validating
# --------------------------------------------------------------------------- #

def test_cancel_during_validation_cancels_task(tmp_path, out_dir, make_synthetic_audio, monkeypatch):
    src = make_synthetic_audio("src.wav", duration_sec=2.0)
    gate = ValidationGate(monkeypatch, out_dir)
    qm = QueueManager(config_dir=tmp_path / "cfg")

    run_now(qm, _cut_task(src, out_dir / "a.wav", "task_a"))
    wait_for_command_built(qm)
    assert _pump_until(gate.entered.is_set), "task A never reached validation"

    qm.cancel_current_task()
    QCoreApplication.processEvents()

    a = qm.get_task("task_a")
    assert a.status == TaskStatus.CANCELLED, f"cancel during validation was ignored: {a.status}"

    # The (late) verdict of the cancelled run must not resurrect the task.
    gate.release.set()
    assert _pump_until(lambda: not qm.has_live_process and _tmp_leftovers(out_dir) == [], 20.0), (
        f"temp files left after cancel: {_tmp_leftovers(out_dir)}"
    )
    QCoreApplication.processEvents()

    assert a.status == TaskStatus.CANCELLED, f"late verdict overwrote cancellation: {a.status}"
    assert not (out_dir / "a.wav").exists(), "cancelled task still produced its output file"
    statuses = [e.status for e in qm.history_service.get_entries() if e.id == "task_a"]
    assert statuses == [TaskStatus.CANCELLED], f"history entries for A: {statuses}"


# --------------------------------------------------------------------------- #
# 3. Closing the window while validating (also after "Pause queue")
# --------------------------------------------------------------------------- #

def test_close_window_during_validation_after_pause(tmp_path, out_dir, make_synthetic_audio, monkeypatch):
    from stitchcut.ui.main_window import MainWindow

    src = make_synthetic_audio("src.wav", duration_sec=2.0)
    gate = ValidationGate(monkeypatch, out_dir)

    asked: list[str] = []

    def answer_yes(parent, title, text, *args, **kwargs):
        asked.append(str(text))
        # The user confirms; validation may now be allowed to run to its end.
        gate.release.set()
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", answer_yes)

    cfg_dir = tmp_path / "cfg"
    win = MainWindow(config_dir=cfg_dir)
    qm = win.queue_manager
    run_now(qm, _cut_task(src, out_dir / "a.wav", "task_a"))
    wait_for_command_built(qm)
    assert _pump_until(gate.entered.is_set), "task A never reached validation"

    qm.pause_queue()
    event = QCloseEvent()
    win.closeEvent(event)

    assert asked, "closing the window during validation (paused queue) did not ask the user"
    assert event.isAccepted()
    assert _tmp_leftovers(out_dir) == [], f"temp files left after closing: {_tmp_leftovers(out_dir)}"
    assert not (out_dir / "a.wav").exists(), "a cancelled task committed its output"

    state = json.loads((cfg_dir / "queue_state.json").read_text(encoding="utf-8"))
    status_a = next(t["status"] for t in state if t["task_id"] == "task_a")
    assert status_a == TaskStatus.CANCELLED.value, f"queue_state.json records A as {status_a}"
    statuses = [e.status for e in qm.history_service.get_entries() if e.id == "task_a"]
    assert statuses == [TaskStatus.CANCELLED], f"history entries for A: {statuses}"


# --------------------------------------------------------------------------- #
# 4. FFmpeg crash must fail only its own task
# --------------------------------------------------------------------------- #

def test_ffmpeg_crash_does_not_cascade_to_next_task(tmp_path, out_dir, make_synthetic_audio):
    long_src = make_synthetic_audio("long.wav", duration_sec=600.0, sample_rate=8000, channels=1)
    short_src = make_synthetic_audio("short.wav", duration_sec=2.0)
    qm = QueueManager(config_dir=tmp_path / "cfg")

    errors: list[tuple[str, str]] = []
    qm.task_error.connect(lambda tid, msg: errors.append((tid, msg)))

    qm.add_task(_cut_task(long_src, out_dir / "a.mp3", "task_a", 0.0, 600.0, AudioOutputFormat.MP3))
    qm.add_task(_cut_task(short_src, out_dir / "b.wav", "task_b", 0.0, 1.0))
    qm.start_queue()
    wait_for_command_built(qm)

    proc = qm._process_runner._process
    assert proc.waitForStarted(10000)
    assert proc.state() == QProcess.ProcessState.Running
    proc.kill()

    a = qm.get_task("task_a")
    b = qm.get_task("task_b")
    assert _pump_until(lambda: b.status not in (TaskStatus.PENDING, TaskStatus.RUNNING), 30.0), (
        f"queue did not finish: A={a.status} B={b.status}"
    )
    assert _pump_until(lambda: not qm.has_live_process, 10.0)

    assert a.status == TaskStatus.FAILED
    assert b.status == TaskStatus.COMPLETED, f"crash of A cascaded into B: {b.status} {b.error_message}"
    assert [tid for tid, _ in errors] == ["task_a"], f"task_error emissions: {errors}"
    assert (out_dir / "b.wav").exists()
    assert _tmp_leftovers(out_dir) == []


def test_failed_to_start_fails_once_and_queue_continues(tmp_path, out_dir, make_synthetic_audio, monkeypatch):
    """errorOccurred(FailedToStart) is the only error that ends a task without 'finished'."""
    src = make_synthetic_audio("src.wav", duration_sec=2.0)
    qm = QueueManager(config_dir=tmp_path / "cfg")

    errors: list[str] = []
    qm.task_error.connect(lambda tid, msg: errors.append(tid))

    real_bin = qm._get_ffmpeg_bin
    bins = iter([str(tmp_path / "missing_ffmpeg.exe")])
    monkeypatch.setattr(qm, "_get_ffmpeg_bin", lambda: next(bins, real_bin()))

    qm.add_task(_cut_task(src, out_dir / "a.wav", "task_a"))
    qm.add_task(_cut_task(src, out_dir / "b.wav", "task_b", 1.0, 2.0))
    qm.start_queue()
    wait_for_command_built(qm)

    b = qm.get_task("task_b")
    assert _pump_until(lambda: b.status not in (TaskStatus.PENDING, TaskStatus.RUNNING), 30.0)
    assert qm.get_task("task_a").status == TaskStatus.FAILED
    assert b.status == TaskStatus.COMPLETED, f"B: {b.status} {b.error_message}"
    assert errors == ["task_a"], f"task_error emissions: {errors}"
