"""A cut in several formats tells about every file it made and every one it could not.

Before, the banner showed only the last file although three were made, and a batch in which
one format failed showed only the last error, with nothing about what had worked.
Real FFmpeg, the real Cut tab and queue.  The failure is real too: once the WAV is made, another
program opens the source without sharing it, so FFmpeg itself cannot open it for the M4A.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import sys

import pytest

from stitchcut.core.models import TaskStatus
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source
from tests.history.test_history_keeps_the_plan_and_survives_a_lock import _lock_against_reading, _unlock

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")


def _cut(tmp_path: Path, source: Path, formats: tuple[str, ...], lock_after_first: bool = False) -> tuple[CutView, list]:
    qm = QueueManager(config_dir=tmp_path / "cfg")
    locks: list[int] = []
    if lock_after_first:
        # Another program opens the source without sharing it once the first file is made:
        # FFmpeg itself then cannot read it for the next format.
        qm.task_finished.connect(lambda task: locks or locks.append(_lock_against_reading(source)))
    view = CutView(queue_manager=qm)
    view.set_source(source)
    wait_for_cut_source(view)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    view.chk_to_end.setChecked(True)
    view.chk_fmt_original.setChecked(False)
    for name in formats:
        getattr(view, f"chk_fmt_{name}").setChecked(True)
    assert view.btn_cut_now.isEnabled(), view.lbl_range_validation.text()
    view.btn_cut_now.click()
    assert pump_until(lambda: not qm.is_running and not view._batch_active(), 120)
    for handle in locks:
        _unlock(handle)
    return view, qm.get_tasks()


@pytest.mark.parametrize(("language", "word"), [("pl", "3 pliki"), ("en", "3 files")])
def test_three_formats_name_all_three_files(tmp_path, language, word):
    set_application_language(language)
    view, tasks = _cut(tmp_path, write_wav(tmp_path / "src.wav", seconds=2.0), ("wav", "flac", "mp3"))
    assert [t.status for t in tasks] == [TaskStatus.COMPLETED] * 3
    banner = view.lbl_success_message.text()
    assert view.widget_success.isVisibleTo(view)
    assert word in banner, banner
    for task in tasks:
        assert task.output_path.name in banner, banner


@pytest.mark.skipif(sys.platform != "win32", reason="the lock uses Windows file sharing")
@pytest.mark.parametrize(("language", "made", "failed"), [("pl", "Utworzono", "Nie utworzono"), ("en", "Created", "Not created")])
def test_a_partly_failed_batch_says_what_worked_and_what_did_not(tmp_path, language, made, failed):
    set_application_language(language)
    view, tasks = _cut(tmp_path, write_wav(tmp_path / "src.wav", seconds=2.0), ("wav", "m4a"), lock_after_first=True)
    by_format = {t.cut_config.output_path.suffix: t for t in tasks}
    assert by_format[".wav"].status is TaskStatus.COMPLETED
    assert by_format[".m4a"].status is TaskStatus.FAILED
    text = view.lbl_status.text()
    assert view.lbl_status.isVisibleTo(view)
    assert made in text and by_format[".wav"].output_path.name in text, text
    assert failed in text and by_format[".m4a"].cut_config.output_path.name in text, text
    assert not view.widget_success.isVisibleTo(view)
    assert view.btn_error_details.isVisibleTo(view)
