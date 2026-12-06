"""A range shorter than a millisecond does not get the same start and end in its name.

Redteam 3, B-12: the name gives times in milliseconds, so 00:00:01.0001-00:00:01.0003 became
"idx48000_00h00m01s-00h00m01s.wav": a range that seems to last nothing.  Such a range now has
both times in microseconds; every other name is as it was.  Real cut through the Cut tab.
"""

from __future__ import annotations

from pathlib import Path
import shutil

import pytest
from PySide6.QtWidgets import QMessageBox

from stitchcut.core.filename_utils import render_cut_filename_template
from stitchcut.core.models import TaskStatus, TimeRange
from stitchcut.core.time_utils import format_seconds_for_filename
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")


@pytest.mark.parametrize(
    "start, end, name",
    [
        (1.0001, 1.0003, "x_00h00m01.000100s-00h00m01.000300s.wav"),
        (11.9999, 12.0, "x_00h00m11.999900s-00h00m12s.wav"),
        (1.0, 1.0004, "x_00h00m01s-00h00m01.000400s.wav"),
        (0.5, 1.5, "x_00h00m00.500s-00h00m01.500s.wav"),
        (1.0, 2.0, "x_00h00m01s-00h00m02s.wav"),
        (1.0001, 1.0016, "x_00h00m01s-00h00m01.002s.wav"),
    ],
)
def test_names(start, end, name):
    assert render_cut_filename_template(None, Path("x.wav"), 1, TimeRange(start, end), "wav") == name


def test_to_the_end_is_unchanged():
    assert render_cut_filename_template(None, Path("x.wav"), 1, TimeRange(5.0, None, is_to_end=True), "wav") == "x_00h00m05s-end.wav"


@pytest.mark.parametrize("seconds, digits, text", [(1.0001, 6, "00h00m01.000100s"), (1.0001, 3, "00h00m01s"), (3600.5, 6, "01h00m00.500000s")])
def test_the_time(seconds, digits, text):
    assert format_seconds_for_filename(seconds, fraction_digits=digits) == text


def test_a_real_cut_under_a_millisecond(tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = CutView(queue_manager=qm)
    view.set_source(write_wav(tmp_path / "idx48000.wav", seconds=2.0, rate=48000))
    wait_for_cut_source(view)
    out = tmp_path / "out"
    view.txt_output_dir.setText(str(out))
    view.txt_start_time.setText("00:00:01.0001")
    view.txt_end_time.setText("00:00:01.0003")
    view.btn_cut_now.click()
    [task] = qm.get_tasks()
    assert pump_until(lambda: task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) and not qm.has_live_process, 60)
    assert task.status is TaskStatus.COMPLETED, task.error_message
    assert [p.name for p in out.iterdir()] == ["idx48000_00h00m01.000100s-00h00m01.000300s.wav"]
