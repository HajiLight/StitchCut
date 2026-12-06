"""The Merge tab names the file it cannot read and says why, and reads a replaced file again.

Before, an empty, damaged, missing or locked file all gave the same "Metadata probing incomplete
for one or more files"; with 50 files the user had to look for a dash in the table, and
"incomplete" suggests waiting.  And a file replaced by another one with the same name kept
the old parameters in the table until the program was restarted.
Real files, a real exclusive lock held by Windows, real ffprobe.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import shutil
import sys
import time

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_merge_files

pytestmark = pytest.mark.skipif(shutil.which("ffprobe") is None, reason="needs ffprobe")

REASONS = {
    "pl": {"empty": "pusty", "damaged": "uszkodzony", "missing": "nie istnieje", "locked": "zablokowany"},
    "en": {"empty": "empty", "damaged": "damaged", "missing": "does not exist", "locked": "locked"},
}


def _bad_file(tmp_path: Path, kind: str) -> Path:
    path = tmp_path / f"zly_{kind}.wav"
    if kind == "empty":
        path.write_bytes(b"")
    elif kind == "damaged":
        path.write_bytes(b"RIFF\x10\x00\x00\x00WAVEnot really audio at all" * 20)
    elif kind == "locked":
        write_wav(path)
    return path


class _ExclusiveLock:
    """Holds a file open with no sharing, like an antivirus or OneDrive does."""

    def __init__(self, path: Path) -> None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.restype = wintypes.HANDLE
        self._kernel32 = kernel32
        self.handle = kernel32.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x80, None)
        assert self.handle not in (None, wintypes.HANDLE(-1).value), ctypes.get_last_error()

    def release(self) -> None:
        self._kernel32.CloseHandle(self.handle)


def _view(tmp_path: Path) -> MergeView:
    return MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))


@pytest.mark.skipif(sys.platform != "win32", reason="the lock is a Windows one")
@pytest.mark.parametrize("language", ["pl", "en"])
@pytest.mark.parametrize("kind", ["empty", "damaged", "missing", "locked"])
def test_the_label_names_the_bad_file_and_the_reason(tmp_path, language, kind):
    set_application_language(language)
    good = write_wav(tmp_path / "dobry.wav")
    bad = _bad_file(tmp_path, kind)
    lock = _ExclusiveLock(bad) if kind == "locked" else None
    try:
        view = _view(tmp_path)
        view.set_files([good, bad])
        wait_for_merge_files(view)
        label = view.lbl_compatibility.text()
        assert bad.name in label, label
        assert REASONS[language][kind] in label, label
        assert good.name not in label
        assert not view.btn_merge_now.isEnabled()
        # The row of the file says the same when pointed at.
        row = view._files.index(bad)
        assert REASONS[language][kind] in view.table_files.item(row, 1).toolTip()
    finally:
        if lock:
            lock.release()


def test_many_bad_files_are_counted_and_the_first_named(tmp_path):
    set_application_language("en")
    files = [write_wav(tmp_path / "ok.wav")]
    for i in range(5):
        (tmp_path / str(i)).mkdir()
        files.append(_bad_file(tmp_path / str(i), "empty"))
    view = _view(tmp_path)
    view.set_files(files)
    wait_for_merge_files(view)
    label = view.lbl_compatibility.text()
    assert "5" in label and "zly_empty.wav" in label, label
    assert len(label) < 400


def test_while_files_are_read_the_label_does_not_blame_them(tmp_path):
    set_application_language("en")
    view = _view(tmp_path)
    view.set_files([write_wav(tmp_path / f"f{i}.wav", seconds=0.2) for i in range(3)])
    text = view.lbl_compatibility.text()
    assert "incomplete" not in text.lower()
    wait_for_merge_files(view)


def test_a_replaced_file_is_read_again_without_a_restart(tmp_path):
    first = write_wav(tmp_path / "a.wav", channels=1)
    second = write_wav(tmp_path / "b.wav", channels=1)
    view = _view(tmp_path)
    view.set_files([first, second])
    wait_for_merge_files(view)
    assert view.table_files.item(0, 5).text() == "1"

    time.sleep(0.05)
    write_wav(first, channels=2, seconds=0.2)  # another file under the same name
    os.utime(first)
    view.recheck_unreadable_files()  # what the window does when it is activated again
    assert pump_until(lambda: view.table_files.item(0, 5).text() == "2", 15), view.table_files.item(0, 5).text()
    assert "2, 1" in view.lbl_compatibility.text()  # the first file is stereo now
    QCoreApplication.processEvents()
