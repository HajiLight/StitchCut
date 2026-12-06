"""One running copy per data folder, on real separate processes.

Two windows used to share queue_state.json: opening the second one marked the running task of the
first as interrupted, and the last save won.  Every process here gets its own temporary data folder,
so no test can run into the lock of the program the author has open.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest
from PySide6.QtCore import QLockFile

from stitchcut.services.single_instance import LOCK_FILE_NAME, SingleInstance, server_name_for

REPO_ROOT = Path(__file__).resolve().parents[2]
READY_LINE = "Single-instance lock taken"
TIMEOUT = 60


def _env(base: Path) -> dict[str, str]:
    return dict(os.environ, QT_QPA_PLATFORM="offscreen", WIN_PD_OVERRIDE_LOCAL_APPDATA=str(base), PYTHONPATH=str(REPO_ROOT))


def _data_dir(base: Path) -> Path:
    found = subprocess.run(
        [sys.executable, "-c", "from stitchcut.core.paths import get_app_data_dir; print(get_app_data_dir())"],
        env=_env(base), capture_output=True, text=True, check=True, timeout=TIMEOUT,
    ).stdout.strip()
    return Path(found)


def _log(base: Path) -> str:
    logs = list(base.rglob("stitchcut.log"))
    return logs[0].read_text(encoding="utf-8", errors="replace") if logs else ""


def _start(base: Path, *args: str) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, "-m", "stitchcut", *args], cwd=base, env=_env(base),
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def _wait_for_log(base: Path, text: str, count: int = 1) -> None:
    deadline = time.monotonic() + TIMEOUT
    while time.monotonic() < deadline:
        if _log(base).count(text) >= count:
            return
        time.sleep(0.1)
    raise AssertionError(f"{text!r} did not appear {count} time(s) in the log:\n{_log(base)[-1500:]}")


@pytest.fixture
def first_copy(tmp_path):
    process = _start(tmp_path)
    _wait_for_log(tmp_path, READY_LINE)
    yield process
    if process.poll() is None:
        process.kill()  # only the process this test started
        process.wait(TIMEOUT)


def test_a_second_start_shows_the_first_window_and_ends(tmp_path, first_copy):
    data = _data_dir(tmp_path)
    queue_file = data / "queue_state.json"
    queue_file.write_text("[]", encoding="utf-8")
    before = queue_file.read_bytes()

    second = _start(tmp_path)
    assert second.wait(TIMEOUT) == 0

    _wait_for_log(tmp_path, "Another start of the program asked to show this window")
    assert first_copy.poll() is None, "the first copy keeps running"
    assert queue_file.read_bytes() == before, "the second copy never touched the queue"
    assert _log(tmp_path).count(READY_LINE) == 1


def test_the_second_start_does_not_mark_a_running_task_as_interrupted(tmp_path, first_copy):
    """The very symptom of the report: the task on disk stays what the first copy wrote."""
    data = _data_dir(tmp_path)
    task = {
        "task_id": "t1", "task_type": "merge", "source_description": "", "target_description": "",
        "status": "running", "created_at": "2026-11-07T10:00:00",
    }
    queue_file = data / "queue_state.json"
    queue_file.write_text(json.dumps([task]), encoding="utf-8")

    second = _start(tmp_path)
    assert second.wait(TIMEOUT) == 0

    assert json.loads(queue_file.read_text(encoding="utf-8"))[0]["status"] == "running"


def test_the_program_starts_again_after_the_first_copy_was_killed(tmp_path, first_copy):
    data = _data_dir(tmp_path)
    assert (data / LOCK_FILE_NAME).exists()
    first_copy.kill()  # TerminateProcess: nothing gets a chance to clean up
    first_copy.wait(TIMEOUT)
    assert (data / LOCK_FILE_NAME).exists(), "the lock is left behind, as after a crash"

    again = _start(tmp_path)
    try:
        _wait_for_log(tmp_path, READY_LINE, count=2)
        assert again.poll() is None
    finally:
        again.kill()
        again.wait(TIMEOUT)


def test_a_normal_exit_frees_the_lock(tmp_path):
    first = _start(tmp_path, "--smoke-test")
    assert first.wait(TIMEOUT) == 0
    assert not (_data_dir(tmp_path) / LOCK_FILE_NAME).exists()
    second = _start(tmp_path, "--smoke-test")
    assert second.wait(TIMEOUT) == 0
    assert _log(tmp_path).count(READY_LINE) == 2


def test_another_data_folder_is_another_program(tmp_path, first_copy):
    """So a test never runs into the lock of the program the author has open."""
    other = tmp_path / "inny"
    other.mkdir()
    process = _start(other, "--smoke-test")
    assert process.wait(TIMEOUT) == 0
    assert READY_LINE in _log(other)
    assert first_copy.poll() is None


def test_tests_do_not_touch_the_real_lock(tmp_path):
    """Different folders have different locks and different names to talk to."""
    assert server_name_for(tmp_path / "a") != server_name_for(tmp_path / "b")
    assert server_name_for(tmp_path / "A") == server_name_for(tmp_path / "a"), "Windows paths ignore case"


def test_inside_one_process_the_lock_works_too(tmp_path):
    first = SingleInstance(tmp_path)
    assert first.acquire()
    second = SingleInstance(tmp_path)
    assert second.acquire() is False
    assert QLockFile(str(tmp_path / LOCK_FILE_NAME)).getLockInfo()[0]
    first.release()
    third = SingleInstance(tmp_path)
    assert third.acquire()
    third.release()


def test_a_data_folder_that_cannot_be_created_does_not_stop_the_program(tmp_path):
    blocker = tmp_path / "plik"
    blocker.write_text("x", encoding="utf-8")
    assert SingleInstance(blocker / "podfolder").acquire() is True
