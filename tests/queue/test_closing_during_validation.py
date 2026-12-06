"""Closing the window while a big result is being checked.

The check compares the whole file, which takes longer than the 10 s the window waits for it: the
worker kept the file open, Windows refused to delete it, and a 17 GB temporary file stayed forever.
Cancelling now stops the check itself.  If something still holds the file (a disk that hangs), the
window does not wait without end and the next start removes the file.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import struct
import threading
import time

import pytest
from PySide6.QtWidgets import QMessageBox

from stitchcut.core.models import MergeTaskConfig, TaskItem, TaskStatus, TaskType
from stitchcut.core.process_utils import (
    CancelToken,
    OperationCancelled,
    popen_process,
    raise_if_cancelled,
    run_process,
    run_with_cancel_token,
)
from stitchcut.core.wav_samples import frames_are_equal, open_wav_samples
import stitchcut.services.process_runner as process_runner_module
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import pump_until

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")


def big_wav(path: Path, gigabytes: float) -> Path:
    """Zeros without writing them, so only FFmpeg's result takes real disk space and time."""
    data_bytes = int(gigabytes * 1024**3) // 4 * 4
    with open(path, "wb") as f:
        f.write(
            b"RIFF" + struct.pack("<I", 36 + data_bytes) + b"WAVEfmt "
            + struct.pack("<IHHIIHH", 16, 1, 2, 48000, 192000, 4, 16) + b"data" + struct.pack("<I", data_bytes)
        )
        f.truncate(44 + data_bytes)
    return path


def yes_to_every_question(monkeypatch) -> None:
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes))


def merge_task(files: tuple[Path, ...], output: Path) -> TaskItem:
    return TaskItem("t1", TaskType.MERGE, f"[{len(files)}]", output.name, merge_config=MergeTaskConfig(files, output))


@pytest.mark.slow
@pytest.mark.parametrize("count", [2, 5], ids=["result_8_gib", "result_19_gib"])
def test_a_real_big_result_closes_at_once_and_leaves_nothing(tmp_path, monkeypatch, count):
    yes_to_every_question(monkeypatch)
    files = tuple(big_wav(tmp_path / f"{i}.wav", 3.9) for i in range(count))
    output = tmp_path / "wynik.wav"
    users_file = tmp_path / "wynik_2.wav"
    users_file.write_bytes(b"plik uzytkownika")
    window = MainWindow(config_dir=tmp_path / "cfg")
    window.show()
    qm = window.queue_manager
    try:
        qm.add_task(merge_task(files, output))
        qm.start_queue()
        runner = qm._process_runner
        assert pump_until(lambda: runner.is_validating, 600), qm.get_task("t1").error_message
        time.sleep(1.0)  # the comparison is under way

        start = time.perf_counter()
        assert window.close()
        elapsed = time.perf_counter() - start

        assert elapsed < 5.0, f"closing took {elapsed:.1f} s"
        assert not list(tmp_path.glob(".tmp_*")), "a temporary file stayed"
        assert not output.exists()
        assert users_file.read_bytes() == b"plik uzytkownika"
        assert qm.get_task("t1").status is TaskStatus.CANCELLED
    finally:
        for leftover in (*files, *tmp_path.glob(".tmp_*")):
            leftover.unlink(missing_ok=True)


@pytest.mark.timing
def test_a_check_that_cannot_be_stopped_does_not_hold_the_closing_and_the_next_start_cleans_up(tmp_path, monkeypatch):
    """A disk that hangs is simulated: the real validator holds the file open until told to go on."""
    yes_to_every_question(monkeypatch)
    release = threading.Event()
    holding = threading.Event()
    real_validator = process_runner_module.validate_merge_result

    def hold_the_file_open(path, *args, **kwargs):
        with open(path, "rb"):
            holding.set()
            release.wait(60)
        return real_validator(path, *args, **kwargs)

    monkeypatch.setattr(process_runner_module, "validate_merge_result", hold_the_file_open)
    a, b = write_wav(tmp_path / "a.wav", seconds=0.2), write_wav(tmp_path / "b.wav", seconds=0.2)
    config = tmp_path / "cfg"
    window = MainWindow(config_dir=config)
    window.show()
    qm = window.queue_manager
    qm.add_task(merge_task((a, b), tmp_path / "wynik.wav"))
    qm.start_queue()
    try:
        assert pump_until(holding.is_set, 30)

        start = time.perf_counter()
        assert window.close()
        assert time.perf_counter() - start < 12.0, "the wait has a limit"

        temp = next(tmp_path.glob(".tmp_*"))
        saved = json.loads((config / "queue_state.json").read_text(encoding="utf-8"))
        assert str(temp) in saved[0]["temp_files"], "the next start has to know about it"
    finally:
        release.set()
    assert pump_until(lambda: not qm._process_runner._pending_jobs, 30)

    # Whatever the worker did on its way out, after the next start nothing is left.
    QueueManager(config_dir=config)
    assert not list(tmp_path.glob(".tmp_*"))


def test_cancelling_in_the_tab_during_validation_still_leaves_nothing(tmp_path, monkeypatch):
    a, b = write_wav(tmp_path / "a.wav", seconds=0.2), write_wav(tmp_path / "b.wav", seconds=0.2)
    qm = QueueManager(config_dir=tmp_path / "cfg")
    qm.add_task(merge_task((a, b), tmp_path / "wynik.wav"))
    release = threading.Event()
    real_validator = process_runner_module.validate_merge_result

    def wait_a_moment(path, *args, **kwargs):
        release.wait(30)
        return real_validator(path, *args, **kwargs)

    monkeypatch.setattr(process_runner_module, "validate_merge_result", wait_a_moment)
    qm.start_queue()
    assert pump_until(lambda: qm._process_runner.is_validating, 30)
    qm.cancel_current_task()
    release.set()
    assert pump_until(lambda: not qm._process_runner._pending_jobs, 30)
    assert not list(tmp_path.glob(".tmp_*"))
    assert not (tmp_path / "wynik.wav").exists()


@pytest.mark.timing
def test_the_token_ends_a_running_process_at_once():
    token = CancelToken()
    started = threading.Event()
    outcome: list[object] = []

    def work() -> None:
        started.set()
        try:
            run_with_cancel_token(
                token, lambda: run_process([FFMPEG, "-v", "error", "-re", "-f", "lavfi", "-i", "sine=d=600", "-f", "null", "-"])
            )
        except OperationCancelled as e:
            outcome.append(e)

    thread = threading.Thread(target=work)
    thread.start()
    started.wait(5)
    time.sleep(0.5)
    start = time.perf_counter()
    token.cancel()
    thread.join(10)
    assert not thread.is_alive()
    assert time.perf_counter() - start < 3.0
    assert isinstance(outcome[0], OperationCancelled)


def test_the_token_ends_a_process_being_read_from():
    token = CancelToken()
    collected: list[bytes] = []

    def work() -> None:
        def read_all() -> None:
            process = popen_process(
                [FFMPEG, "-v", "error", "-re", "-f", "lavfi", "-i", "sine=d=600", "-f", "s16le", "-"],
                stdout=-1, stderr=-3,
            )
            while True:
                chunk = process.stdout.read(4096)
                if not chunk:
                    break
                collected.append(chunk)
            process.stdout.close()
            process.wait()

        run_with_cancel_token(token, read_all)

    thread = threading.Thread(target=work)
    thread.start()
    assert pump_until(lambda: bool(collected), 15)
    token.cancel()
    thread.join(10)
    assert not thread.is_alive()


def test_a_cancelled_token_stops_the_comparison_of_big_files(tmp_path):
    a = open_wav_samples(write_wav(tmp_path / "a.wav", seconds=1.0))
    token = CancelToken()
    token.cancel()
    with pytest.raises(OperationCancelled):
        run_with_cancel_token(token, lambda: frames_are_equal(a, 0, a, 0, a.frame_count))


def test_without_a_token_nothing_changes(tmp_path):
    raise_if_cancelled()
    done = run_process([FFMPEG, "-version"], capture_output=True, text=True, timeout=30, check=True)
    assert "ffmpeg" in done.stdout
    a = open_wav_samples(write_wav(tmp_path / "a.wav", seconds=0.1))
    assert frames_are_equal(a, 0, a, 0, a.frame_count)
