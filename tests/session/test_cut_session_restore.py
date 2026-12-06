"""What the Cut tab shows comes back after the program is closed and opened again.

Before: "To end of file" and the MP3 channels were not restored, a start typed in seconds came
back as 00:00:00, and after the first restore later changes of the range were never saved
(the file kept the first range).  Real windows, closed the way the user closes them.
"""

from __future__ import annotations

from pathlib import Path
import shutil

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import wait_for_cut_source

pytestmark = pytest.mark.skipif(shutil.which("ffprobe") is None, reason="needs ffprobe")


def _open(config: Path, source: Path | None = None) -> MainWindow:
    window = MainWindow(config_dir=config)
    window.show()
    if source is not None:
        window.cut_view.set_source(source)
    if window.cut_view.get_source() is not None:
        wait_for_cut_source(window.cut_view)
    QCoreApplication.processEvents()
    return window


def _close(window: MainWindow) -> None:
    window.close()
    QCoreApplication.processEvents()


def test_every_field_of_the_cut_tab_comes_back_and_later_changes_too(tmp_path):
    config = tmp_path / "cfg"
    source = write_wav(tmp_path / "rec.wav", seconds=20.0)

    first = _open(config, source)
    view = first.cut_view
    view.txt_start_time.setText("1")  # seconds, as the user may type it
    view.txt_end_time.setText("00:00:03.500")
    view.txt_label.setText("Wstęp")
    view.combo_mp3_channels.setCurrentIndex(view.combo_mp3_channels.findData("mono"))
    _close(first)

    second = _open(config)
    view = second.cut_view
    assert view.get_source() == source
    assert view.txt_start_time.text() == "00:00:01"
    assert view.txt_end_time.text() == "00:00:03.500"
    assert view.txt_label.text() == "Wstęp"
    assert view.combo_mp3_channels.currentData() == "mono"
    assert not view.chk_to_end.isChecked()

    # Changed after a restore: these must be what the next start shows.
    view.txt_start_time.setText("00:00:05")
    view.chk_to_end.setChecked(True)
    view.txt_label.setText("")
    _close(second)

    third = _open(config)
    view = third.cut_view
    assert view.txt_start_time.text() == "00:00:05"
    assert view.chk_to_end.isChecked()
    assert view.txt_label.text() == ""
    assert view.btn_cut_now.isEnabled(), view.lbl_range_validation.text()
    _close(third)
