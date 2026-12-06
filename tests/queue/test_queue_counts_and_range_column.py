"""The queue says how many tasks were added and shows the range of each cut.

Before, two ranges in two formats said "Added tasks to queue: 2" while 4 were added; one range
in two formats said it added one task.  And the column "Range / Description" showed the name
of the output file (the next column shows it too), and after a name collision the old name.
"""

from __future__ import annotations

from pathlib import Path
import shutil

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from stitchcut.core.models import TaskStatus
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.merge_view import MergeView
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog
from stitchcut.ui.queue_view import QueueView
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source, wait_for_merge_files

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")


def _cut_view(tmp_path: Path, formats: tuple[str, ...]) -> tuple[CutView, QueueManager]:
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = CutView(queue_manager=qm)
    view.set_source(write_wav(tmp_path / "src.wav", seconds=5.0))
    wait_for_cut_source(view)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    view.chk_fmt_original.setChecked("original" in formats)
    view.chk_fmt_wav.setChecked("wav" in formats)
    view.chk_fmt_flac.setChecked("flac" in formats)
    return view, qm


def _messages(monkeypatch) -> list[str]:
    shown: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda _p, _t, text, *a, **k: shown.append(text) or QMessageBox.StandardButton.Ok))
    return shown


@pytest.mark.parametrize(("language", "word"), [("pl", "4"), ("en", "4")])
def test_pasted_ranges_in_two_formats_count_every_task(tmp_path, monkeypatch, language, word):
    set_application_language(language)
    view, qm = _cut_view(tmp_path, ("wav", "flac"))
    shown = _messages(monkeypatch)

    def in_dialog() -> None:
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, PasteRangesDialog)
        dialog.txt_ranges_input.setPlainText("00:00:01 - 00:00:02\n00:00:02 - 00:00:03")
        assert pump_until(lambda: dialog.btn_add_to_queue.isEnabled(), 10)
        dialog.btn_add_to_queue.click()

    QTimer.singleShot(0, in_dialog)
    view.btn_paste_ranges.click()
    assert len(qm.get_tasks()) == 4
    assert len(shown) == 1 and word in shown[0] and "2" not in shown[0], shown


@pytest.mark.parametrize("language", ["pl", "en"])
def test_one_range_in_two_formats_says_two_tasks(tmp_path, monkeypatch, language):
    set_application_language(language)
    view, qm = _cut_view(tmp_path, ("wav", "flac"))
    shown = _messages(monkeypatch)
    view.txt_start_time.setText("00:00:01")
    view.txt_end_time.setText("00:00:02")
    assert view.btn_add_to_queue.isEnabled()
    view.btn_add_to_queue.click()
    assert len(qm.get_tasks()) == 2
    names = [t.cut_config.output_path.name for t in qm.get_tasks()]
    assert len(shown) == 1 and "2" in shown[0] and all(n in shown[0] for n in names), shown


def test_one_task_still_names_its_file(tmp_path, monkeypatch):
    view, qm = _cut_view(tmp_path, ("wav",))
    shown = _messages(monkeypatch)
    view.txt_start_time.setText("00:00:01")
    view.txt_end_time.setText("00:00:02")
    view.btn_add_to_queue.click()
    assert len(qm.get_tasks()) == 1
    assert qm.get_tasks()[0].cut_config.output_path.name in shown[0]


def test_the_range_column_shows_the_range_and_the_label(tmp_path, monkeypatch):
    view, qm = _cut_view(tmp_path, ("wav",))
    _messages(monkeypatch)
    view.txt_start_time.setText("00:00:01")
    view.txt_end_time.setText("00:00:02.500")
    view.txt_label.setText("Intro")
    view.btn_add_to_queue.click()
    queue = QueueView(queue_manager=qm)
    text = queue.table_queue.item(0, 3).text()
    assert "00:00:01" in text and "00:00:02.500" in text and "Intro" in text, text
    assert not text.endswith(".wav")
    assert queue.table_queue.item(0, 2).text() == "src.wav"


def test_a_merge_shows_its_files_in_that_column(tmp_path, monkeypatch):
    qm = QueueManager(config_dir=tmp_path / "cfg")
    merge = MergeView(queue_manager=qm)
    merge.set_files([write_wav(tmp_path / "pierwszy.wav"), write_wav(tmp_path / "drugi.wav")])
    wait_for_merge_files(merge)
    merge.txt_output_dir.setText(str(tmp_path / "out"))
    _messages(monkeypatch)
    merge.btn_add_to_queue.click()
    queue = QueueView(queue_manager=qm)
    text = queue.table_queue.item(0, 3).text()
    assert "pierwszy.wav" in text and "drugi.wav" in text, text


def test_after_a_name_collision_the_queue_shows_the_real_file(tmp_path, monkeypatch):
    view, qm = _cut_view(tmp_path, ("wav",))
    _messages(monkeypatch)
    view.txt_start_time.setText("00:00:01")
    view.txt_end_time.setText("00:00:02")
    view.btn_add_to_queue.click()
    task = qm.get_tasks()[0]
    planned = task.cut_config.output_path
    planned.parent.mkdir(parents=True, exist_ok=True)
    planned.write_bytes(b"someone else's file")  # appears after the task was queued
    queue = QueueView(queue_manager=qm)
    qm.start_queue()
    assert pump_until(lambda: task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) and not qm.is_running, 60)
    assert task.status is TaskStatus.COMPLETED, task.error_message
    shown = [queue.table_queue.item(0, c).text() for c in range(queue.table_queue.columnCount())]
    assert task.output_path.name != planned.name
    assert task.output_path.name in shown
    assert planned.name not in shown, shown
    assert planned.read_bytes() == b"someone else's file"
