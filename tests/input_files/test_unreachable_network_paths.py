"""A network path nobody answers on must not freeze the window (H2).

Windows waits about 21 s on the first access to an unreachable server.  Done on the window's thread
it froze everything: typing a folder, starting the program with such paths in the session, clicking.

The paths are real and really unreachable (TEST-NET addresses that nothing answers on).  Windows
remembers a failed server for a while, so every test takes another address.  The window's thread
is measured with a timer: the longest pause between its ticks is how long the window was frozen.
Garbage collection of the test process is left out of every time measured: tests/conftest.py
runs it on the window's thread, and late in a full run (with thousands of windows left behind by
other tests) one collection takes seconds.  That is the test process, not the program.

A drive letter whose server died (a mapped network drive) is tried too: the letter is made for
this logon session only (like ``subst``), points at such an address through the network
redirector, and is removed after the test.  Windows says at once that it is a network drive,
and the first access waits even longer than on the bare path (42 s on the computer of the author).
"""

from __future__ import annotations

import ctypes
import gc
import json
import random
import shutil
import string
import sys
import time

import pytest
from PySide6.QtCore import QCoreApplication, QTimer

from stitchcut.core.models import TaskStatus
from stitchcut.core.paths import is_network_path, quick_exists, quick_resolve
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.main_window import MainWindow
from stitchcut.ui.merge_view import MergeView
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source, wait_for_merge_files

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")

FROZEN_SEC = 1.5


class _GarbageCollectionTime:
    """Total time spent in garbage collection since the test process started."""

    def __init__(self) -> None:
        self.total = 0.0
        self._started = 0.0
        gc.callbacks.append(self._on_collection)

    def _on_collection(self, phase: str, _info: dict) -> None:
        if phase == "start":
            self._started = time.perf_counter()
        else:
            self.total += time.perf_counter() - self._started


_GC = _GarbageCollectionTime()


def program_time(since: float, gc_since: float) -> float:
    return time.perf_counter() - since - (_GC.total - gc_since)


def unreachable_server() -> str:
    network = random.choice(["192.0.2", "198.51.100", "203.0.113"])
    return f"{network}.{random.randint(1, 254)}"


def unreachable_folder() -> str:
    return rf"\\{unreachable_server()}\udzial\folder"


_DDD_RAW_TARGET_PATH = 0x1
_DDD_REMOVE_DEFINITION = 0x2
_DDD_EXACT_MATCH_ON_REMOVE = 0x4


@pytest.fixture
def dead_drive_letter():
    """A folder on a drive letter whose server does not answer, like a mapped drive after the server died."""
    if sys.platform != "win32":
        pytest.skip("drive letters are Windows")
    kernel32 = ctypes.windll.kernel32
    taken = kernel32.GetLogicalDrives()
    free = [c for i, c in enumerate(string.ascii_uppercase) if c >= "M" and not taken & (1 << i)]
    if not free:
        pytest.skip("no free drive letter")
    letter = free[-1] + ":"
    target = rf"\Device\Mup\{unreachable_server()}\udzial"
    assert kernel32.DefineDosDeviceW(_DDD_RAW_TARGET_PATH, letter, target)
    try:
        yield rf"{letter}\folder"
    finally:
        flags = _DDD_RAW_TARGET_PATH | _DDD_REMOVE_DEFINITION | _DDD_EXACT_MATCH_ON_REMOVE
        assert kernel32.DefineDosDeviceW(flags, letter, target)


class Heartbeat:
    """The longest time the event loop of this thread did not run, between start and stop."""

    def __init__(self) -> None:
        self.longest = 0.0
        self._last = time.perf_counter()
        self._gc_at_last = _GC.total
        self._timer = QTimer()
        self._timer.setInterval(20)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _tick(self) -> None:
        now, gc_now = time.perf_counter(), _GC.total
        self.longest = max(self.longest, now - self._last - (gc_now - self._gc_at_last))
        self._last, self._gc_at_last = now, gc_now

    def stop(self) -> float:
        QCoreApplication.processEvents()
        self._tick()
        self._timer.stop()
        return self.longest


def timed(action) -> float:
    start, gc_start = time.perf_counter(), _GC.total
    action()
    return program_time(start, gc_start)


def test_recognising_network_paths(tmp_path):
    assert is_network_path(r"\\serwer\udzial\a.wav")
    assert is_network_path("//serwer/udzial/a.wav")
    assert not is_network_path(tmp_path / "a.wav")
    assert not is_network_path("a.wav")


def test_quick_checks_on_a_local_path_give_the_real_answer(tmp_path):
    present = write_wav(tmp_path / "a.wav")
    assert quick_exists(present, if_unknown=False)
    assert not quick_exists(tmp_path / "b.wav", if_unknown=True)
    assert quick_resolve(present) == present.resolve()


@pytest.mark.timing
def test_quick_checks_on_a_dead_server_answer_at_once_with_what_the_caller_chose():
    path = unreachable_folder() + r"\a.wav"
    assert timed(lambda: quick_exists(path, if_unknown=False)) < FROZEN_SEC
    assert quick_exists(path, if_unknown=False) is False
    assert quick_exists(path, if_unknown=True) is True
    assert timed(lambda: quick_resolve(path)) < FROZEN_SEC
    assert str(quick_resolve(path)) == path


@pytest.mark.timing
def test_typing_such_a_folder_in_the_cut_tab(tmp_path):
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.set_source(write_wav(tmp_path / "a.wav", seconds=2.0))
    wait_for_cut_source(view)
    folder = unreachable_folder()
    assert timed(lambda: view.txt_output_dir.setText(folder)) < FROZEN_SEC
    assert view.lbl_filename_preview.text()


@pytest.mark.timing
def test_such_files_in_the_merge_list(tmp_path):
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    folder = unreachable_folder()
    beat = Heartbeat()
    view.add_files([write_wav(tmp_path / "a.wav"), rf"{folder}\b.wav"])
    assert pump_until(lambda: not view.is_probing, 60)
    assert beat.stop() < FROZEN_SEC
    assert view.table_files.item(1, 3).text() == "-"
    assert not view.btn_merge_now.isEnabled()


@pytest.mark.timing
def test_merge_now_to_such_a_folder_keeps_the_window_alive_and_ends_with_a_reason(tmp_path):
    window = MainWindow(config_dir=tmp_path / "cfg")
    window.show()
    view = window.merge_view
    view.add_files([write_wav(tmp_path / "a.wav", seconds=0.2), write_wav(tmp_path / "b.wav", seconds=0.2)])
    wait_for_merge_files(view)
    view.txt_output_dir.setText(unreachable_folder())

    beat = Heartbeat()
    view.btn_merge_now.click()
    task = window.queue_manager.get_tasks()[-1]
    assert pump_until(lambda: task.status is TaskStatus.FAILED and not window.queue_manager.has_live_process, 60), task.status
    assert beat.stop() < FROZEN_SEC
    assert task.error_message
    window.close()


@pytest.mark.timing
def test_starting_with_such_paths_in_the_session_and_closing(tmp_path):
    folder = unreachable_folder()
    config = tmp_path / "cfg"
    config.mkdir()
    (config / "workspace.json").write_text(
        json.dumps(
            {
                "merge_view": {"file_paths": [rf"{folder}\a.wav", rf"{folder}\b.wav"], "output_dir": folder},
                "cut_view": {"source_path": rf"{folder}\c.wav", "output_dir": folder},
                "settings": {"startup_mode": "restore_session"},
            }
        ),
        encoding="utf-8",
    )
    # The paths are checked while the window is built: that took 21 s.  Showing it is left out,
    # as it also paints every window other tests left behind in this process (3.5 s with 60).
    start, gc_start = time.perf_counter(), _GC.total
    window = MainWindow(config_dir=config)
    assert program_time(start, gc_start) < 5.0, "the window has to appear"
    window.show()
    QCoreApplication.processEvents()

    beat = Heartbeat()
    assert pump_until(lambda: not window.merge_view.is_probing and not window.cut_view.is_probing_source, 60)
    assert beat.stop() < FROZEN_SEC
    assert timed(window.close) < FROZEN_SEC


@pytest.mark.timing
def test_a_dead_drive_letter_is_a_network_path_and_quick_checks_answer_at_once(dead_drive_letter):
    path = dead_drive_letter + r"\a.wav"
    assert timed(lambda: is_network_path(path)) < FROZEN_SEC
    assert is_network_path(path)
    assert timed(lambda: quick_exists(path, if_unknown=False)) < FROZEN_SEC
    assert quick_exists(path, if_unknown=True) is True
    assert timed(lambda: quick_resolve(path)) < FROZEN_SEC
    assert str(quick_resolve(path)) == path


@pytest.mark.timing
def test_files_on_a_dead_drive_letter_in_the_merge_list(tmp_path, dead_drive_letter):
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    beat = Heartbeat()
    view.add_files([write_wav(tmp_path / "a.wav"), rf"{dead_drive_letter}\b.wav"])
    assert pump_until(lambda: not view.is_probing, 90)
    assert beat.stop() < FROZEN_SEC
    assert view.table_files.item(1, 3).text() == "-"
    assert not view.btn_merge_now.isEnabled()


@pytest.mark.timing
def test_merge_now_to_a_dead_drive_letter_keeps_the_window_alive_and_ends_with_a_reason(tmp_path, dead_drive_letter):
    window = MainWindow(config_dir=tmp_path / "cfg")
    window.show()
    view = window.merge_view
    view.add_files([write_wav(tmp_path / "a.wav", seconds=0.2), write_wav(tmp_path / "b.wav", seconds=0.2)])
    wait_for_merge_files(view)
    assert timed(lambda: view.txt_output_dir.setText(dead_drive_letter)) < FROZEN_SEC

    beat = Heartbeat()
    view.btn_merge_now.click()
    task = window.queue_manager.get_tasks()[-1]
    assert pump_until(lambda: task.status is TaskStatus.FAILED and not window.queue_manager.has_live_process, 90), task.status
    assert beat.stop() < FROZEN_SEC
    assert task.error_message
    window.close()


@pytest.mark.timing
def test_starting_with_paths_on_a_dead_drive_letter_in_the_session_and_closing(tmp_path, dead_drive_letter):
    folder = dead_drive_letter
    config = tmp_path / "cfg"
    config.mkdir()
    (config / "workspace.json").write_text(
        json.dumps(
            {
                "merge_view": {"file_paths": [rf"{folder}\a.wav", rf"{folder}\b.wav"], "output_dir": folder},
                "cut_view": {"source_path": rf"{folder}\c.wav", "output_dir": folder},
                "settings": {"startup_mode": "restore_session"},
            }
        ),
        encoding="utf-8",
    )
    start, gc_start = time.perf_counter(), _GC.total
    window = MainWindow(config_dir=config)
    assert program_time(start, gc_start) < 5.0, "the window has to appear"
    window.show()
    QCoreApplication.processEvents()

    beat = Heartbeat()
    assert pump_until(lambda: not window.merge_view.is_probing and not window.cut_view.is_probing_source, 90)
    assert beat.stop() < FROZEN_SEC
    assert timed(window.close) < FROZEN_SEC
