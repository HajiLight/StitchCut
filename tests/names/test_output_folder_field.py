"""What the output folder field accepts.

Blank spaces and a relative path used to mean "the folder this program was started from", which
the user cannot see, and C:/con or C:/aux became real folders that Explorer cannot delete.
The reserved names are tried inside the test's temporary folder, never at the root of a disk.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil

import pytest

from stitchcut.core.models import AudioOutputConfig, AudioOutputFormat, CutMode, CutTaskConfig, TaskItem, TaskStatus, TaskType, TimeRange
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.merge_view import MergeView
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source, wait_for_merge_files

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")

RESERVED = ["con", "aux", "NUL", "com1", "lpt9", "con.txt", "Aux.tar.gz"]


@pytest.fixture
def started_elsewhere(tmp_path, monkeypatch):
    """The folder the program was started from: nothing may ever land here."""
    folder = tmp_path / "start_folder"
    folder.mkdir()
    monkeypatch.chdir(folder)
    yield folder
    assert os.listdir(folder) == []


@pytest.fixture
def source_dir(tmp_path):
    folder = tmp_path / "zrodla"
    folder.mkdir()
    return folder


def merge_view(tmp_path: Path, source_dir: Path) -> MergeView:
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.set_files([write_wav(source_dir / "a.wav", seconds=0.2), write_wav(source_dir / "b.wav", seconds=0.2)])
    wait_for_merge_files(view)
    return view


def cut_view(tmp_path: Path, source_dir: Path) -> CutView:
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.set_source(write_wav(source_dir / "a.wav", seconds=2.0))
    wait_for_cut_source(view)
    view.txt_start_time.setText("00:00:00")
    view.txt_end_time.setText("00:00:01")
    return view


def wait_finished(view) -> TaskItem:
    qm = view.queue_manager
    task = qm.get_tasks()[-1]
    assert pump_until(lambda: task.status not in (TaskStatus.PENDING, TaskStatus.RUNNING) and not qm.has_live_process, 30)
    return task


@pytest.mark.parametrize("blank", ["   ", "\t", " \u00a0 "])
def test_blank_field_means_the_folder_of_the_source_when_merging(tmp_path, source_dir, started_elsewhere, blank):
    view = merge_view(tmp_path, source_dir)
    view.txt_output_dir.setText(blank)
    view.btn_merge_now.click()
    task = wait_finished(view)
    assert task.status is TaskStatus.COMPLETED, task.error_message
    assert task.output_path.parent == source_dir.resolve()


def test_blank_field_means_the_folder_of_the_source_when_cutting(tmp_path, source_dir, started_elsewhere):
    view = cut_view(tmp_path, source_dir)
    view.txt_output_dir.setText("   ")
    view.btn_cut_now.click()
    task = wait_finished(view)
    assert task.status is TaskStatus.COMPLETED, task.error_message
    assert task.output_path.parent == source_dir.resolve()


@pytest.mark.parametrize("relative", ["relatywny_folder", r"a\b", r"..\gora", "C:bez_ukosnika", r"\od_korzenia"])
@pytest.mark.parametrize("button", ["btn_merge_now", "btn_add_to_queue"])
def test_a_relative_path_is_refused_when_merging(tmp_path, source_dir, started_elsewhere, relative, button):
    view = merge_view(tmp_path, source_dir)
    view.txt_output_dir.setText(relative)
    getattr(view, button).click()
    assert view.queue_manager.get_tasks() == []
    assert view.lbl_status.isVisibleTo(view) and "C:/" in view.lbl_status.text()


@pytest.mark.parametrize("button", ["btn_cut_now", "btn_add_to_queue"])
def test_a_relative_path_is_refused_when_cutting(tmp_path, source_dir, started_elsewhere, button):
    view = cut_view(tmp_path, source_dir)
    view.txt_output_dir.setText("relatywny_folder")
    getattr(view, button).click()
    assert view.queue_manager.get_tasks() == []
    assert view.lbl_status.isVisibleTo(view) and "C:/" in view.lbl_status.text()


@pytest.mark.parametrize("name", RESERVED)
def test_a_reserved_name_is_refused_and_nothing_is_created(tmp_path, source_dir, name):
    target = tmp_path / "wyniki"
    target.mkdir()
    for view, button in ((merge_view(tmp_path, source_dir), "btn_merge_now"), (cut_view(tmp_path, source_dir), "btn_cut_now")):
        view.txt_output_dir.setText(str(target / name / "x"))
        getattr(view, button).click()
        assert view.queue_manager.get_tasks() == []
        assert name in view.lbl_status.text()
    assert os.listdir(target) == []


def test_a_task_from_an_earlier_session_cannot_create_such_a_folder(tmp_path, source_dir):
    """A saved queue does not pass through the field."""
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    target = tmp_path / "wyniki"
    target.mkdir()
    qm = QueueManager(config_dir=cfg)
    qm.add_task(
        TaskItem(
            "t1", TaskType.CUT, "a.wav", "x.wav",
            cut_config=CutTaskConfig(
                source_path=write_wav(source_dir / "a.wav", seconds=2.0),
                time_range=TimeRange(0.0, 1.0),
                output_path=target / "con" / "x.wav",
                cut_mode=CutMode.ORIGINAL,
                output_config=AudioOutputConfig(format=AudioOutputFormat.ORIGINAL),
            ),
        )
    )
    qm.start_queue()
    task = qm.get_task("t1")
    assert pump_until(lambda: task.status is TaskStatus.FAILED, 15), task.status
    assert "con" in task.error_message
    assert os.listdir(target) == []


def test_a_new_absolute_folder_still_works(tmp_path, source_dir):
    view = merge_view(tmp_path, source_dir)
    target = tmp_path / "nowy" / "folder"
    view.txt_output_dir.setText(str(target))
    view.btn_merge_now.click()
    task = wait_finished(view)
    assert task.status is TaskStatus.COMPLETED, task.error_message
    assert task.output_path.parent == target.resolve()


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (r"C:\muzyka\con", "con"),
        (r"C:\con\x", "con"),
        (r"C:\muzyka\console", None),
        (r"C:\muzyka\com10", None),
        (r"\serwer\udzial\aux.txt", "aux.txt"),
        (r"D:\ ", None),
        (r"C:\muzyka\aux .txt", "aux .txt"),
    ],
)
def test_which_names_count_as_reserved(path, expected):
    from stitchcut.core.filename_utils import reserved_folder_name

    assert reserved_folder_name(path) == expected


def test_the_sentence_is_polish_in_the_polish_interface(tmp_path, source_dir):
    set_application_language("pl")
    view = merge_view(tmp_path, source_dir)
    view.txt_output_dir.setText("relatywny_folder")
    view.btn_merge_now.click()
    assert "pełną ścieżką" in view.lbl_status.text()
    view.txt_output_dir.setText(str(tmp_path / "aux"))
    view.btn_merge_now.click()
    assert "rezerwuje" in view.lbl_status.text()
