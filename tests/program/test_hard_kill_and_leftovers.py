"""After a hard kill nothing keeps running and nothing the program made stays on disk.

The kill is real (TerminateProcess on a process of its own), and so are FFmpeg and the files.
What may be removed afterwards is strict: only what the queue itself recorded before FFmpeg started.
A file the program did not create is never touched, even when its name looks like a temporary one.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import textwrap
import time

import pytest

from stitchcut.core.models import MergeTaskConfig, TaskItem, TaskStatus, TaskType
from stitchcut.services.history_service import HistoryService
from stitchcut.services.queue_manager import QueueManager
from tests.media_files import write_wav
from tests.qt_wait import pump_until

REPO_ROOT = Path(__file__).resolve().parents[2]
FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None or sys.platform != "win32", reason="needs FFmpeg on Windows")

GONE_WITHIN_SEC = 5.0

_RUN_A_LONG_MERGE = textwrap.dedent(
    """
    import json, sys
    from pathlib import Path
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    app = QApplication(["x", "-platform", "offscreen"])
    from stitchcut.core.models import MergeTaskConfig, TaskItem, TaskType
    from stitchcut.services.queue_manager import QueueManager
    config, first, second, output = (Path(a) for a in sys.argv[1:5])
    qm = QueueManager(config_dir=config)
    qm.add_task(TaskItem("t1", TaskType.MERGE, "[2]", output.name,
                         merge_config=MergeTaskConfig(input_paths=(first, second), output_path=output, target_format="mp3")))
    qm.start_queue()
    def report():
        runner = qm._process_runner
        pid = runner._process.processId()
        if pid and runner._temp_output_path and runner._temp_output_path.exists():
            print(json.dumps({"pid": pid, "temp": str(runner._temp_output_path)}), flush=True)
            return
        QTimer.singleShot(50, report)
    report()
    app.exec()
    """
)

_RUN_HELPERS = textwrap.dedent(
    """
    import json, sys, threading
    from stitchcut.core.process_utils import popen_process, run_process
    code = "import os,time; print(os.getpid(), flush=True); open(%r, 'w').write(str(os.getpid())); time.sleep(300)"
    popen_process([sys.executable, "-c", code % sys.argv[1]])
    threading.Thread(target=lambda: run_process([sys.executable, "-c", code % sys.argv[2]]), daemon=True).start()
    print("started", flush=True)
    threading.Event().wait()
    """
)


def is_alive(pid: int) -> bool:
    listing = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, errors="replace", timeout=30,
    ).stdout
    return str(pid) in listing


def wait_until_gone(pid: int, seconds: float = GONE_WITHIN_SEC) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not is_alive(pid):
            return True
        time.sleep(0.1)
    return False


def end_my_process(pid: int) -> None:
    """Only for a process this test started, when the program failed to end it."""
    subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, timeout=30)


def big_silent_wav(path: Path, gigabytes: float) -> Path:
    """A long WAV of zeros, made without writing it: FFmpeg needs minutes to encode it."""
    data_bytes = int(gigabytes * 1024**3)
    header = (
        b"RIFF" + struct.pack("<I", 36 + data_bytes) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 2, 48000, 192000, 4, 16)
        + b"data" + struct.pack("<I", data_bytes)
    )
    with open(path, "wb") as f:
        f.write(header)
        f.truncate(len(header) + data_bytes)
    return path


@pytest.fixture
def big_files(tmp_path):
    files = [big_silent_wav(tmp_path / "a.wav", 1), big_silent_wav(tmp_path / "b.wav", 1)]
    yield files
    for file in files:
        file.unlink(missing_ok=True)


def env() -> dict[str, str]:
    return dict(os.environ, PYTHONPATH=str(REPO_ROOT), QT_QPA_PLATFORM="offscreen")


def start_and_kill_a_merge(tmp_path: Path, files: list[Path], output: Path, config: Path) -> tuple[int, Path]:
    program = subprocess.Popen(
        [sys.executable, "-c", _RUN_A_LONG_MERGE, str(config), str(files[0]), str(files[1]), str(output)],
        env=env(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )
    line = program.stdout.readline()
    assert line, "the merge did not start"
    report = json.loads(line)
    assert is_alive(report["pid"])
    program.kill()  # TerminateProcess
    program.wait(30)
    program.stdout.close()
    return report["pid"], Path(report["temp"])


def test_ffmpeg_dies_with_the_program_and_the_next_start_cleans_up(tmp_path, big_files):
    config = tmp_path / "cfg"
    output = tmp_path / "wynik.mp3"
    ffmpeg_pid, temp = start_and_kill_a_merge(tmp_path, big_files, output, config)
    try:
        assert wait_until_gone(ffmpeg_pid), "FFmpeg kept running after the program was killed"
    finally:
        if is_alive(ffmpeg_pid):
            end_my_process(ffmpeg_pid)

    assert temp.exists(), "nothing has had a chance to clean up yet"
    someone_elses = tmp_path / ".tmp_12345678_cudzy.mp3"
    someone_elses.write_bytes(b"not made by this task")
    users_own = tmp_path / ".tmp_moj_plik.wav"
    users_own.write_bytes(b"x")

    history = HistoryService(config_dir=config)
    qm = QueueManager(config_dir=config, history_service=history)

    task = qm.get_task("t1")
    assert task.status is TaskStatus.INTERRUPTED
    assert not temp.exists()
    assert someone_elses.exists() and users_own.exists()
    assert not list(config.glob("concat_*")) and not list(config.glob("filter_*"))
    assert [e.status for e in history.get_entries() if e.id == "t1"] == [TaskStatus.INTERRUPTED]

    # A second start finds nothing more to do and adds no second history entry.
    again = QueueManager(config_dir=config, history_service=HistoryService(config_dir=config))
    assert again.get_task("t1").status is TaskStatus.INTERRUPTED
    assert [e.id for e in HistoryService(config_dir=config).get_entries()].count("t1") == 1
    assert someone_elses.exists() and users_own.exists()


def test_helper_processes_die_with_the_program_too(tmp_path):
    popen_pid, run_pid = tmp_path / "popen.pid", tmp_path / "run.pid"
    program = subprocess.Popen(
        [sys.executable, "-c", _RUN_HELPERS, str(popen_pid), str(run_pid)],
        env=env(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )
    assert program.stdout.readline().strip() == "started"
    assert pump_until(lambda: popen_pid.exists() and run_pid.exists() and popen_pid.read_text() and run_pid.read_text(), 30)
    pids = [int(popen_pid.read_text()), int(run_pid.read_text())]
    assert all(is_alive(pid) for pid in pids)

    program.kill()
    program.wait(30)
    program.stdout.close()
    try:
        assert all(wait_until_gone(pid) for pid in pids), "a helper kept running"
    finally:
        for pid in pids:
            if is_alive(pid):
                end_my_process(pid)


def saved_queue_with(tmp_path: Path, temp_files: list[str], output: Path, status: str = "running") -> Path:
    config = tmp_path / "cfg"
    config.mkdir(exist_ok=True)
    source = write_wav(tmp_path / "zrodlo.wav")
    task = TaskItem("t1", TaskType.MERGE, "[1]", output.name, merge_config=MergeTaskConfig((source,), output))
    data = QueueManager(config_dir=config)._task_to_dict(task)
    data["status"] = status
    data["temp_files"] = temp_files
    (config / "queue_state.json").write_text(json.dumps([data]), encoding="utf-8")
    return config


@pytest.mark.parametrize(
    "name",
    ["wazny.wav", ".tmp_wazny.wav", ".tmp_nothex00_x.wav", "concat_12345678.txt", "..\\.tmp_12345678_x.wav"],
)
def test_a_record_pointing_at_anything_else_removes_nothing(tmp_path, name):
    """queue_state.json can be damaged or edited: the record alone is never enough."""
    out_dir = tmp_path / "wyniki"
    out_dir.mkdir()
    target = out_dir / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"cenne dane")
    config = saved_queue_with(tmp_path, [str(target)], out_dir / "wynik.wav")

    QueueManager(config_dir=config)

    assert target.read_bytes() == b"cenne dane"


def test_a_record_of_a_file_in_another_folder_removes_nothing(tmp_path):
    elsewhere = tmp_path / "inny"
    elsewhere.mkdir()
    target = elsewhere / ".tmp_12345678_wynik.wav"
    target.write_bytes(b"cenne dane")
    out_dir = tmp_path / "wyniki"
    out_dir.mkdir()
    config = saved_queue_with(tmp_path, [str(target)], out_dir / "wynik.wav")

    QueueManager(config_dir=config)

    assert target.exists()


def test_the_finished_result_is_never_removed(tmp_path):
    out_dir = tmp_path / "wyniki"
    out_dir.mkdir()
    result = out_dir / "wynik.wav"
    result.write_bytes(b"gotowy plik")
    config = saved_queue_with(tmp_path, [str(result)], result)
    QueueManager(config_dir=config)
    assert result.read_bytes() == b"gotowy plik"


def test_a_folder_with_such_a_name_is_left_alone(tmp_path):
    out_dir = tmp_path / "wyniki"
    out_dir.mkdir()
    folder = out_dir / ".tmp_12345678_wynik.wav"
    folder.mkdir()
    config = saved_queue_with(tmp_path, [str(folder)], out_dir / "wynik.wav")
    QueueManager(config_dir=config)
    assert folder.is_dir()


def test_a_recorded_file_is_removed_also_for_a_task_that_ended_otherwise(tmp_path):
    """Closing during validation that outlasted its time limit leaves the task cancelled."""
    out_dir = tmp_path / "wyniki"
    out_dir.mkdir()
    left = out_dir / ".tmp_12345678_wynik.wav"
    left.write_bytes(b"x" * 100)
    config = saved_queue_with(tmp_path, [str(left)], out_dir / "wynik.wav", status="cancelled")
    qm = QueueManager(config_dir=config)
    assert not left.exists()
    assert qm.get_task("t1").temp_files == []


def test_a_normal_task_leaves_no_record_behind(tmp_path):
    a, b = write_wav(tmp_path / "a.wav", seconds=0.2), write_wav(tmp_path / "b.wav", seconds=0.2)
    qm = QueueManager(config_dir=tmp_path / "cfg")
    qm.add_task(TaskItem("t1", TaskType.MERGE, "[2]", "w.wav", merge_config=MergeTaskConfig((a, b), tmp_path / "w.wav")))
    seen_while_running: list[list[str]] = []
    qm.task_progress.connect(lambda *_: seen_while_running.append(list(qm.get_task("t1").temp_files)))
    qm.start_queue()
    task = qm.get_task("t1")
    assert pump_until(lambda: task.status is TaskStatus.COMPLETED and not qm.has_live_process, 30), task.error_message
    assert task.temp_files == []
    assert json.loads(qm.queue_file.read_text(encoding="utf-8"))[0]["temp_files"] == []
    assert (tmp_path / "w.wav").exists()


def test_the_record_is_on_disk_before_ffmpeg_starts(tmp_path):
    a, b = write_wav(tmp_path / "a.wav", seconds=0.2), write_wav(tmp_path / "b.wav", seconds=0.2)
    qm = QueueManager(config_dir=tmp_path / "cfg")
    qm.add_task(TaskItem("t1", TaskType.MERGE, "[2]", "w.wav", merge_config=MergeTaskConfig((a, b), tmp_path / "w.wav")))
    on_disk_when_started: list[list[str]] = []
    qm._process_runner._process.started.connect(
        lambda: on_disk_when_started.append(json.loads(qm.queue_file.read_text(encoding="utf-8"))[0]["temp_files"])
    )
    qm.start_queue()
    task = qm.get_task("t1")
    assert pump_until(lambda: task.status is TaskStatus.COMPLETED and not qm.has_live_process, 30), task.error_message
    assert on_disk_when_started and any(".tmp_" in p for p in on_disk_when_started[0])
