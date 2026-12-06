"""History keeps every field and survives a temporary read lock.

The lock is a real Windows file handle opened without read sharing (what antivirus
scanners, backup and sync tools do); no I/O function is replaced by a fake.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from datetime import datetime
import sys
from pathlib import Path

import pytest

from stitchcut.core.models import TaskStatus, TaskType
from stitchcut.services.history_service import HistoryEntry, HistoryService

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows file sharing semantics")

_GENERIC_READ = 0x80000000
_FILE_SHARE_DELETE = 0x00000004
_OPEN_EXISTING = 3
_INVALID_HANDLE = ctypes.c_void_p(-1).value


def _lock_against_reading(path: Path) -> int:
    """Opens ``path`` sharing only DELETE: others cannot read it, but may replace it."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    h = kernel32.CreateFileW(str(path), _GENERIC_READ, _FILE_SHARE_DELETE, None, _OPEN_EXISTING, 0, None)
    assert h and h != _INVALID_HANDLE, ctypes.get_last_error()
    return h


def _unlock(handle: int) -> None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle(handle)


def _entry(i: int, **kw) -> HistoryEntry:
    return HistoryEntry(
        id=f"e{i}",
        timestamp=datetime.now().isoformat(),
        task_type=TaskType.MERGE,
        input_paths=[Path(f"C:/in/{i}.wav")],
        output_path=Path(f"C:/out/{i}.wav"),
        output_format="wav",
        status=TaskStatus.COMPLETED,
        execution_time_sec=1.0,
        command=["ffmpeg"],
        **kw,
    )


def test_conversion_plan_and_verification_level_are_saved(tmp_path):
    svc = HistoryService(config_dir=tmp_path)
    svc.add_entry(_entry(1, conversion_plan_text="FLAC -> WAV 24-bit", verification_level="weryfikacja: dokładna"))

    reloaded = HistoryService(config_dir=tmp_path).get_entries()
    assert reloaded[0].conversion_plan_text == "FLAC -> WAV 24-bit"
    assert reloaded[0].verification_level == "weryfikacja: dokładna"


def test_temporary_read_lock_does_not_erase_history(tmp_path):
    """On real Windows a handle that denies reading also denies replacing the file, so
    before the fix the observed failure was add_entry() raising (and QueueManager then
    marking a correctly finished task FAILED).  Erasure needs the lock to vanish between
    the failed read and the write - a race the fix closes by never writing after a
    failed read; it is not reproduced here deterministically."""
    svc = HistoryService(config_dir=tmp_path)
    for i in range(3):
        svc.add_entry(_entry(i))
    history_file = svc.history_file

    handle = _lock_against_reading(history_file)
    try:
        with pytest.raises(OSError):
            history_file.read_text(encoding="utf-8")  # the lock really blocks reading
        svc.add_entry(_entry(3))  # a task finishes while the file is locked
    finally:
        _unlock(handle)

    on_disk = {e.id for e in HistoryService(config_dir=tmp_path).get_entries()}
    assert {"e0", "e1", "e2"} <= on_disk, f"history was overwritten during a read lock: {on_disk}"

    svc.add_entry(_entry(4))  # next write after the lock is gone
    on_disk = {e.id for e in HistoryService(config_dir=tmp_path).get_entries()}
    assert on_disk == {"e0", "e1", "e2", "e3", "e4"}, on_disk


def test_service_created_during_lock_does_not_erase_history(tmp_path):
    svc = HistoryService(config_dir=tmp_path)
    for i in range(3):
        svc.add_entry(_entry(i))
    history_file = svc.history_file

    handle = _lock_against_reading(history_file)
    try:
        started_during_lock = HistoryService(config_dir=tmp_path)  # e.g. app start
        started_during_lock.add_entry(_entry(3))  # must not write an incomplete list
    finally:
        _unlock(handle)

    on_disk = {e.id for e in HistoryService(config_dir=tmp_path).get_entries()}
    assert {"e0", "e1", "e2"} <= on_disk, on_disk
