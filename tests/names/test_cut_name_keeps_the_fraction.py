"""A cut of 0.5-1.5 s is named with its fractions, and the preview shows exactly that name.

Before, the start was rounded down and the end up: 0.5-1.5 s gave 00h00m00s-00h00m02s.
The fraction appears only when the range has one.  Real Cut tab and queue.
"""

from __future__ import annotations

import shutil

import pytest

from stitchcut.core.models import TaskStatus
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")


@pytest.mark.parametrize(
    ("start", "end", "name"),
    [
        ("00:00:00.500", "00:00:01.500", "src_00h00m00.500s-00h00m01.500s.wav"),
        ("00:00:01", "00:00:02", "src_00h00m01s-00h00m02s.wav"),
    ],
)
def test_the_preview_and_the_file_have_the_same_exact_name(tmp_path, start, end, name):
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = CutView(queue_manager=qm)
    view.set_source(write_wav(tmp_path / "src.wav", seconds=3.0))
    wait_for_cut_source(view)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    view.txt_start_time.setText(start)
    view.txt_end_time.setText(end)
    assert view.lbl_filename_preview.text() == name
    view.btn_cut_now.click()
    assert pump_until(lambda: not qm.is_running and not view._batch_active(), 60)
    task = qm.get_tasks()[-1]
    assert task.status is TaskStatus.COMPLETED, task.error_message
    assert task.output_path.name == name
