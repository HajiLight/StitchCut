"""A cut to the end of the recording is named with the time of that end, not with the word "end".

"end" is only a quicker way of typing it: the file is the same as with the time typed, and so is its name.
"""

from __future__ import annotations

from pathlib import Path
import shutil

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from stitchcut.core.filename_utils import render_cut_filename_template
from stitchcut.core.models import TimeRange
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from tests.media_files import write_wav
from tests.qt_wait import wait_for_cut_source

TO_END = TimeRange(39131.0, None, is_to_end=True, label="Outro")


@pytest.mark.parametrize(
    ("sound_end", "name"),
    [
        (91351.0, "a_10h52m11s-25h22m31s_Outro.wav"),
        (91351.064, "a_10h52m11s-25h22m31.064s_Outro.wav"),
        (363600.0, "a_010h52m11s-101h00m00s_Outro.wav"),
        (None, "a_10h52m11s-end_Outro.wav"),  # the length is not known
        (39131.0, "a_10h52m11s-end_Outro.wav"),  # nothing is left to cut
    ],
)
def test_the_name_has_the_time_of_the_end(sound_end, name):
    assert render_cut_filename_template(None, Path("a.wav"), 1, TO_END, "wav", sound_end=sound_end) == name


def test_the_name_is_that_of_the_typed_time():
    typed = TimeRange(39131.0, 91351.0, label="Outro")
    names = {render_cut_filename_template(None, Path("a.wav"), 1, r, "wav", sound_end=91351.0) for r in (TO_END, typed)}
    assert len(names) == 1


@pytest.mark.skipif(shutil.which("ffprobe") is None, reason="needs ffprobe")
def test_in_the_tab_and_in_the_window(tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.set_source(write_wav(tmp_path / "a.wav", seconds=9.0))
    wait_for_cut_source(view)
    view.txt_start_time.setText("00:00:05")
    view.chk_to_end.setChecked(True)
    assert view.lbl_filename_preview.text() == "a_00h00m05s-00h00m09s.wav"
    assert view._create_cut_task_items(view._get_current_time_range())[0].output_path.name == "a_00h00m05s-00h00m09s.wav"

    seen = []

    def in_window():
        dialog = QApplication.activeModalWidget()
        dialog.txt_ranges_input.setPlainText("00:00:05 - end Outro")
        seen.extend(dialog.table_preview.item(0, column).text() for column in (2, 3, 5))
        dialog.btn_add_to_queue.click()

    QTimer.singleShot(0, in_window)
    view.btn_paste_ranges.click()
    assert seen == ["00:00:09", "00:00:04", "a_00h00m05s-00h00m09s_Outro.wav"]
    assert view.queue_manager.get_tasks()[0].output_path.name == "a_00h00m05s-00h00m09s_Outro.wav"
