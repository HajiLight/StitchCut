"""The default end of a cut is the real end of the sound, fractions of a second included.

The end field dropped the fraction: a 61.6 s file got 00:01:01, so the cut was 0.6 s short
without a word, and a 0.6 s file got 00:00:00 with "the end must be after the start".
Checked through the real Cut tab and queue, sample by sample on WAV.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import wave

import pytest

from stitchcut.core.models import TaskStatus
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")

RATE = 8000


def _frames(path: Path) -> int:
    with wave.open(str(path), "rb") as w:
        return w.getnframes()


def _cut_whole_default_range(tmp_path: Path, seconds: float) -> tuple[CutView, Path | None]:
    source = write_wav(tmp_path / "src.wav", seconds=seconds, rate=RATE)
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = CutView(queue_manager=qm)
    view.set_source(source)
    wait_for_cut_source(view)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    if not view.btn_cut_now.isEnabled():
        return view, None
    view.btn_cut_now.click()
    assert pump_until(lambda: not qm.is_running and all(t.status != TaskStatus.PENDING for t in qm.get_tasks()), 60)
    task = qm.get_tasks()[-1]
    assert task.status is TaskStatus.COMPLETED, task.error_message
    return view, task.output_path


@pytest.mark.parametrize(("seconds", "shown"), [(61.6, "00:01:01.600"), (0.6, "00:00:00.600"), (2.125, "00:00:02.125")])
def test_the_default_end_keeps_the_fraction_and_the_cut_is_the_whole_sound(tmp_path, seconds, shown):
    view, output = _cut_whole_default_range(tmp_path, seconds)
    assert view.txt_end_time.text() == shown
    assert output is not None, view.lbl_range_validation.text()
    assert _frames(output) == round(seconds * RATE)


def test_a_whole_second_still_shows_without_a_fraction(tmp_path):
    view, output = _cut_whole_default_range(tmp_path, 3.0)
    assert view.txt_end_time.text() == "00:00:03"
    assert output is not None and _frames(output) == 3 * RATE


def test_the_file_details_show_the_fraction_too(tmp_path):
    view, _ = _cut_whole_default_range(tmp_path, 61.6)
    assert "00:01:01.600" in view.lbl_source_meta.text()
