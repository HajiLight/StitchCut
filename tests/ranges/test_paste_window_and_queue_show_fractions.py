"""The paste window and the task in the Queue show the fraction of a second when there is one.

Redteam 3, B-07: the file name already had it (00h00m00.900s), but the "From", "To" and
"Duration" columns showed whole seconds: 0.9 - 1.0 read as 00:00:00 - 00:00:01 lasting
00:00:00, and 1,25 - 2,75 as lasting 00:00:01.  The task in the Queue read
[00:00:00-00:00:01].  Whole seconds are still shown without a fraction.
"""

from __future__ import annotations

import shutil

import pytest

from stitchcut.core.models import TimeRange
from stitchcut.core.time_utils import format_seconds_with_fraction
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog
from tests.media_files import write_wav
from tests.qt_wait import wait_for_cut_source

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")


def test_the_columns_of_the_paste_window(tmp_path):
    source = write_wav(tmp_path / "nagranie.wav", seconds=3.0)
    dlg = PasteRangesDialog(source_path=source, total_duration=3.0, template="auto", target_ext="wav",
                            initial_text="0.5 - 1.5 A\n0.9 - 1.0 B\n1,25 - 2,75 D\n1 - 2 E")
    rows = [[dlg.table_preview.item(r, c).text() for c in (1, 2, 3)] for r in range(dlg.table_preview.rowCount())]
    assert rows == [
        ["00:00:00.500", "00:00:01.500", "00:00:01"],
        ["00:00:00.900", "00:00:01", "00:00:00.100"],
        ["00:00:01.250", "00:00:02.750", "00:00:01.500"],
        ["00:00:01", "00:00:02", "00:00:01"],
    ]


def test_the_task_in_the_queue(tmp_path):
    source = write_wav(tmp_path / "nagranie.wav", seconds=3.0)
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.set_source(source)
    wait_for_cut_source(view)
    [task] = view._create_cut_task_items(TimeRange(0.9, 1.0, label="B"), index=2)
    assert task.source_description == "nagranie.wav [00:00:00.900-00:00:01]"
    [task] = view._create_cut_task_items(TimeRange(2.0, None, is_to_end=True), index=3)
    assert task.source_description.startswith("nagranie.wav [00:00:02-")


@pytest.mark.parametrize(
    "seconds, text",
    [(0.0, "00:00:00"), (0.9, "00:00:00.900"), (59.9996, "00:01:00"), (1.9994, "00:00:01.999"), (3600.25, "01:00:00.250"), (0.0004, "00:00:00")],
)
def test_the_format(seconds, text):
    assert format_seconds_with_fraction(seconds) == text
