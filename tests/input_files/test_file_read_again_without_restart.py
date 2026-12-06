"""A file that could not be read works again without a restart, with a really locked file."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import sys

import pytest
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from stitchcut.core.audio_metadata import clear_probe_cache
from stitchcut.ui.main_window import MainWindow
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
    reason="needs Windows file locks, ffmpeg and ffprobe",
)


def _mp3(path: Path) -> Path:
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=3", str(path)],
        check=True, timeout=60,
    )
    return path


class ExclusiveLock:
    """Holds a file open with no sharing, the way another program can."""

    def __init__(self, path: Path) -> None:
        import ctypes
        from ctypes import wintypes

        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.CreateFileW.restype = wintypes.HANDLE
        self._kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        self._kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        generic_read, no_sharing, open_existing = 0x80000000, 0, 3
        self._handle = self._kernel32.CreateFileW(str(path), generic_read, no_sharing, None, open_existing, 0, None)
        assert self._handle != wintypes.HANDLE(-1).value, ctypes.get_last_error()

    def release(self) -> None:
        if self._handle is not None:
            self._kernel32.CloseHandle(self._handle)
            self._handle = None


@pytest.fixture
def locked(tmp_path):
    clear_probe_cache()
    files = [_mp3(tmp_path / "a.mp3"), _mp3(tmp_path / "b.mp3")]
    lock = ExclusiveLock(files[0])
    yield files, lock
    lock.release()


def _window(tmp_path: Path) -> MainWindow:
    window = MainWindow(config_dir=tmp_path / "cfg")
    window.show()
    QCoreApplication.processEvents()
    return window


def _return_to_window(window: MainWindow) -> None:
    window.activateWindow()
    QApplication.sendEvent(window, QEvent(QEvent.Type.ActivationChange))


def _add_locked_files(window: MainWindow, files: list[Path]):
    view = window.merge_view
    view.add_files(files)
    wait_for_merge_files(view)
    assert not view.btn_merge_now.isEnabled(), "the locked file must not pass as read"
    assert files[0] not in view._metadata_cache, "a failed read must not stay in the cache"
    return view


def test_unlocked_file_is_read_when_the_user_returns_to_the_window(tmp_path, locked):
    files, lock = locked
    window = _window(tmp_path)
    view = _add_locked_files(window, files)

    lock.release()
    _return_to_window(window)
    wait_for_merge_files(view)

    assert view.btn_merge_now.isEnabled(), view.lbl_compatibility.text()
    assert view.table_files.item(0, 3).text() == "mp3"


def test_removing_and_adding_the_file_again_reads_it(tmp_path, locked):
    files, lock = locked
    window = _window(tmp_path)
    view = _add_locked_files(window, files)

    view.set_files([files[1]])
    lock.release()
    view.add_files([files[0]])
    wait_for_merge_files(view)

    assert view.btn_merge_now.isEnabled(), view.lbl_compatibility.text()


def test_any_change_of_the_list_tries_again(tmp_path, locked):
    files, lock = locked
    window = _window(tmp_path)
    view = _add_locked_files(window, files)

    lock.release()
    view.combo_sort.setCurrentIndex(view.combo_sort.findData("alpha"))
    wait_for_merge_files(view)

    assert view.btn_merge_now.isEnabled(), view.lbl_compatibility.text()


def test_cut_source_is_read_when_the_user_returns_to_the_window(tmp_path, locked):
    files, lock = locked
    window = _window(tmp_path)
    view = window.cut_view
    view.set_source(files[0])
    wait_for_cut_source(view)
    assert not view.btn_cut_now.isEnabled()

    lock.release()
    _return_to_window(window)
    wait_for_cut_source(view)

    assert view._source_metadata is not None
    assert view.btn_cut_now.isEnabled()


def test_returning_to_the_window_does_not_read_good_files_again(tmp_path):
    clear_probe_cache()
    window = _window(tmp_path)
    view = window.merge_view
    view.add_files([_mp3(tmp_path / "a.mp3"), _mp3(tmp_path / "b.mp3")])
    wait_for_merge_files(view)

    _return_to_window(window)

    assert not view.is_probing
