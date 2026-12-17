"""A range that ends a little after the sound: the name says where the file really ends.

Redteam 3, B-12: the time fields allow a range to end up to 0.05 s after the end of the sound
(a rounded end typed by hand).  In a 12 s file the range 11-12.04 s made
"nagranie_00h00m11s-00h00m12.040s.wav", while the file holds 11-12 s (8000 samples).  Now the
end in the name is the end of the sound.  Real cut through the Cut tab, real FFmpeg.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import wave

import pytest
from PySide6.QtWidgets import QMessageBox

from stitchcut.core.filename_utils import render_cut_filename_template
from stitchcut.core.models import TaskStatus, TimeRange
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")


def test_a_cut_past_the_end_is_named_by_the_end_of_the_sound(tmp_path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = CutView(queue_manager=qm)
    view.set_source(write_wav(tmp_path / "nagranie.wav", seconds=12.0))
    wait_for_cut_source(view)
    out = tmp_path / "out"
    view.txt_output_dir.setText(str(out))
    view.txt_start_time.setText("11")
    view.txt_end_time.setText("12.04")
    view.btn_cut_now.click()
    [task] = qm.get_tasks()
    assert pump_until(lambda: task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) and not qm.has_live_process, 60)
    assert task.status is TaskStatus.COMPLETED, task.error_message
    [result] = list(out.iterdir())
    assert result.name == "nagranie_00h00m11s-00h00m12s.wav"
    with wave.open(str(result)) as w:
        assert w.getnframes() == 8000, "the file holds 11-12 s"


def test_the_paste_window_names_it_the_same(tmp_path):
    source = write_wav(tmp_path / "nagranie.wav", seconds=12.0)
    dlg = PasteRangesDialog(source_path=source, total_duration=12.0, template="auto", target_ext="wav",
                            initial_text="11 - 12.04 A\n11 - 11.5 B")
    assert [dlg.table_preview.item(r, 5).text() for r in range(2)] == [
        "nagranie_00h00m11s-00h00m12s_A.wav", "nagranie_00h00m11s-00h00m11.500s_B.wav"]


@pytest.mark.parametrize(
    "end, sound_end, shown",
    [(12.04, 12.0, "12s"), (12.0, 12.0, "12s"), (11.5, 12.0, "11.500s"), (12.04, None, "12.040s"), (12.04, 0.0, "12.040s")],
)
def test_the_end_in_the_name(end, sound_end, shown):
    name = render_cut_filename_template("{start}-{end}", Path("a.wav"), 1, TimeRange(11.0, end), "wav", sound_end=sound_end)
    assert name == f"00h00m11s-00h00m{shown}.wav"
