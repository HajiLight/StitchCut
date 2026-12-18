"""Another recording in the Cut tab does not keep the range, label and folder of the previous one.

Before, the start, the label and the output folder stayed: the first cut of the new recording
could get the name of the old one and land in its folder.
"""

from __future__ import annotations

from pathlib import Path
import shutil

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import wait_for_cut_source

pytestmark = pytest.mark.skipif(shutil.which("ffprobe") is None, reason="needs ffprobe")


def _recording(tmp_path: Path, folder: str, seconds: float) -> Path:
    (tmp_path / folder).mkdir()
    return write_wav(tmp_path / folder / f"{folder}.wav", seconds=seconds)


def _load(view: CutView, source: Path) -> None:
    view.set_source(source)
    wait_for_cut_source(view)


def _fill_range(view: CutView) -> None:
    view.txt_start_time.setText("00:00:01")
    view.txt_end_time.setText("00:00:02")
    view.txt_label.setText("wywiad")


@pytest.fixture
def recordings(tmp_path):
    return _recording(tmp_path, "pierwsze", 4.0), _recording(tmp_path, "drugie", 6.0)


@pytest.fixture
def view(tmp_path, recordings):
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    _load(view, recordings[0])
    _fill_range(view)
    return view


def test_the_range_the_label_and_the_folder_are_those_of_the_new_recording(view, recordings):
    _load(view, recordings[1])
    assert view.txt_label.text() == ""
    assert view.txt_start_time.text() == "00:00:00"
    assert view.txt_end_time.text() == "00:00:06"
    assert Path(view.txt_output_dir.text()) == recordings[1].parent
    assert view.lbl_filename_preview.text() == "drugie_00h00m00s-00h00m06s.wav"
    assert view.btn_cut_now.isEnabled()


def test_a_folder_chosen_by_the_user_stays(view, recordings, tmp_path):
    chosen = tmp_path / "wyniki"
    chosen.mkdir()
    view.txt_output_dir.setText(str(chosen))
    _load(view, recordings[1])
    assert Path(view.txt_output_dir.text()) == chosen


def test_the_same_recording_again_keeps_everything(view, recordings):
    _load(view, recordings[0])
    assert (view.txt_start_time.text(), view.txt_end_time.text(), view.txt_label.text()) == ("00:00:01", "00:00:02", "wywiad")


def test_times_typed_before_the_first_recording_stay(tmp_path, recordings):
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    _fill_range(view)
    _load(view, recordings[0])
    assert (view.txt_start_time.text(), view.txt_end_time.text(), view.txt_label.text()) == ("00:00:01", "00:00:02", "wywiad")


@pytest.mark.parametrize("chosen_by_user", [False, True])
def test_it_is_the_same_after_a_restart(tmp_path, recordings, chosen_by_user):
    first = MainWindow(config_dir=tmp_path / "cfg")
    _load(first.cut_view, recordings[0])
    _fill_range(first.cut_view)
    chosen = tmp_path / "wyniki"
    chosen.mkdir()
    if chosen_by_user:
        first.cut_view.txt_output_dir.setText(str(chosen))
    first.close()
    QCoreApplication.processEvents()

    second = MainWindow(config_dir=tmp_path / "cfg")
    view = second.cut_view
    wait_for_cut_source(view)
    assert view.txt_label.text() == "wywiad"  # the session itself comes back whole
    _load(view, recordings[1])
    assert view.txt_label.text() == ""
    assert Path(view.txt_output_dir.text()) == (chosen if chosen_by_user else recordings[1].parent)
    second.close()


def test_the_end_is_that_of_the_new_recording_also_with_to_end_of_file(view, recordings):
    """The end of the previous one stayed behind the ticked box and came back, "valid", after unticking it."""
    view.txt_end_time.setText("00:00:04")
    view.chk_to_end.setChecked(True)
    _load(view, recordings[1])
    view.chk_to_end.setChecked(False)
    assert view.txt_end_time.text() == "00:00:06"
