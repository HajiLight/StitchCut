"""The label of the Cut tab comes back as it was, whatever is written in it.

Before, "end" anywhere in the label switched "To End of File" on, so the next cut was too long;
a label with a time ("wywiad 10:30") lost both the range and the label.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil

import pytest

from stitchcut.core import paths
from stitchcut.ui import cut_view, main_window
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import wait_for_cut_source

pytestmark = pytest.mark.skipif(shutil.which("ffprobe") is None, reason="needs ffprobe")


@pytest.mark.parametrize("to_end", [False, True], ids=["range", "to-end"])
@pytest.mark.parametrize(
    "label",
    ["", "the end", "end", "wywiad 10:30", "10:30 - 11:00 wywiad", "do końca", "#4", "- 5", "rok 2024 - 2025", "(a) b"],
)
def test_the_range_and_the_label_come_back(tmp_path, label, to_end):
    source = write_wav(tmp_path / "a.wav", seconds=8.0)
    window = MainWindow(config_dir=tmp_path / "cfg")
    window.cut_view.set_source(source)
    wait_for_cut_source(window.cut_view)
    window.cut_view.txt_start_time.setText("00:00:02")
    window.cut_view.txt_end_time.setText("00:00:05")
    window.cut_view.txt_label.setText(label)
    window.cut_view.chk_to_end.setChecked(to_end)
    window.close()

    again = MainWindow(config_dir=tmp_path / "cfg")
    view = again.cut_view
    wait_for_cut_source(view)
    assert view.txt_start_time.text() == "00:00:02"
    assert view.txt_label.text() == label
    assert view.chk_to_end.isChecked() is to_end
    if not to_end:
        assert view.txt_end_time.text() == "00:00:05"
    again.close()


def _reopened(tmp_path, change_file=None, **fields):
    """Types the fields for a 90 s recording, closes the program and opens it again."""
    source = write_wav(tmp_path / "a.wav", seconds=90.0)
    window = MainWindow(config_dir=tmp_path / "cfg")
    window.cut_view.set_source(source)
    wait_for_cut_source(window.cut_view)
    for name, text in fields.items():
        getattr(window.cut_view, f"txt_{name}").setText(text)
    window.close()
    if change_file:
        path = tmp_path / "cfg" / "workspace.json"
        data = json.loads(path.read_text("utf-8"))
        change_file(data["cut_view"])
        path.write_text(json.dumps(data), "utf-8")
    again = MainWindow(config_dir=tmp_path / "cfg")
    wait_for_cut_source(again.cut_view)
    return again.cut_view


def _as_0_1_2_wrote_it(cut: dict) -> None:
    del cut["range_fields"]


@pytest.mark.parametrize("change_file", [None, _as_0_1_2_wrote_it], ids=["new", "0.1.2"])
def test_an_end_of_exactly_one_minute_stays(tmp_path, change_file):
    """00:01:00 is what the empty window shows, so it was taken for no choice: one minute became the whole file."""
    view = _reopened(tmp_path, change_file, start_time="00:00:02", end_time="00:01:00", label="x")
    assert (view.txt_start_time.text(), view.txt_end_time.text(), view.txt_label.text()) == ("00:00:02", "00:01:00", "x")


@pytest.mark.parametrize(("start", "end"), [("abc", "00:00:05"), ("00:00:07", "00:00:05"), ("", "00:00:05")])
def test_a_range_that_cannot_be_cut_does_not_turn_into_the_whole_recording(tmp_path, start, end):
    view = _reopened(tmp_path, start_time=start, end_time=end, label="wywiad")
    assert (view.txt_start_time.text(), view.txt_end_time.text(), view.txt_label.text()) == (start, end, "wywiad")
    assert not view.btn_cut_now.isEnabled()


def test_a_label_of_a_session_of_0_1_2_is_not_a_range_either(tmp_path):
    view = _reopened(tmp_path, _as_0_1_2_wrote_it, start_time="00:00:02", end_time="00:00:05", label="the end 10:30")
    assert (view.txt_end_time.text(), view.txt_label.text(), view.chk_to_end.isChecked()) == ("00:00:05", "the end 10:30", False)


def test_the_first_recording_still_gets_its_own_length(tmp_path):
    MainWindow(config_dir=tmp_path / "cfg").close()
    window = MainWindow(config_dir=tmp_path / "cfg")
    window.cut_view.set_source(write_wav(tmp_path / "a.wav", seconds=90.0))
    wait_for_cut_source(window.cut_view)
    assert window.cut_view.txt_end_time.text() == "00:01:30"


def test_the_range_of_a_deleted_recording_does_not_pass_to_the_next_one(tmp_path):
    (tmp_path / "old").mkdir()
    (tmp_path / "new").mkdir()
    old = write_wav(tmp_path / "old" / "a.wav", seconds=20.0)
    window = MainWindow(config_dir=tmp_path / "cfg")
    window.cut_view.set_source(old)
    wait_for_cut_source(window.cut_view)
    window.cut_view.txt_label.setText("wywiad")
    window.close()
    old.unlink()

    again = MainWindow(config_dir=tmp_path / "cfg")
    view = again.cut_view
    view.set_source(write_wav(tmp_path / "new" / "b.wav", seconds=90.0))
    wait_for_cut_source(view)
    assert (view.txt_start_time.text(), view.txt_end_time.text(), view.txt_label.text()) == ("00:00:00", "00:01:30", "")
    assert view.txt_output_dir.text() == str(tmp_path / "new")
    again.close()


def test_a_chosen_folder_stays_also_when_the_recording_is_gone(tmp_path):
    source = write_wav(tmp_path / "a.wav", seconds=4.0)
    chosen = tmp_path / "wyniki"
    chosen.mkdir()
    window = MainWindow(config_dir=tmp_path / "cfg")
    window.cut_view.set_source(source)
    wait_for_cut_source(window.cut_view)
    window.cut_view.txt_output_dir.setText(str(chosen))
    window.close()
    source.unlink()
    assert MainWindow(config_dir=tmp_path / "cfg").cut_view.txt_output_dir.text() == str(chosen)


def _close_with_range(tmp_path, source):
    window = MainWindow(config_dir=tmp_path / "cfg")
    view = window.cut_view
    view.set_source(source)
    wait_for_cut_source(view)
    view.restore_range("00:00:03", "00:00:07", "wywiad")
    window.close()


def _texts(view):
    return view.txt_start_time.text(), view.txt_end_time.text(), view.txt_label.text()


@pytest.fixture
def unplugged(monkeypatch, tmp_path):
    """The disk with the folder "disk" is there only while the returned list is empty."""
    away, real = [], paths.quick_exists
    disk = tmp_path / "disk"
    disk.mkdir()

    def exists(path, if_unknown):
        return not (away and (Path(path) == Path(path).anchor or disk in (Path(path), *Path(path).parents))) and real(path, if_unknown)

    def is_gone(path):
        return not exists(path, True) and not away

    monkeypatch.setattr(main_window, "quick_exists", exists)
    monkeypatch.setattr(main_window, "is_gone", is_gone)
    return away


def test_the_range_waits_for_a_recording_on_an_unplugged_disk(tmp_path, unplugged):
    """It was cleared and saved empty: plugging the disk in again did not bring it back."""
    source = write_wav(tmp_path / "disk" / "a.wav", seconds=20.0)
    _close_with_range(tmp_path, source)

    unplugged.append(True)
    for _ in range(2):  # the second start reads what the first one saved without the disk
        window = MainWindow(config_dir=tmp_path / "cfg")
        assert window.cut_view.get_source() is None
        assert _texts(window.cut_view) == ("00:00:03", "00:00:07", "wywiad")
        window.close()

    unplugged.clear()
    window = MainWindow(config_dir=tmp_path / "cfg")
    wait_for_cut_source(window.cut_view)
    assert window.cut_view.get_source() == source
    assert _texts(window.cut_view) == ("00:00:03", "00:00:07", "wywiad")
    assert window.cut_view.txt_output_dir.text() == str(source.parent)
    window.close()


def test_the_waiting_range_is_kept_for_its_recording_and_not_given_to_another(tmp_path, unplugged):
    source = write_wav(tmp_path / "disk" / "a.wav", seconds=20.0)
    other = write_wav(tmp_path / "b.wav", seconds=90.0)
    _close_with_range(tmp_path, source)
    unplugged.append(True)
    for chosen, expected in ((source, ("00:00:03", "00:00:07", "wywiad")), (other, ("00:00:00", "00:01:30", ""))):
        window = MainWindow(config_dir=tmp_path / "cfg")
        window.cut_view.set_source(chosen)
        wait_for_cut_source(window.cut_view)
        assert _texts(window.cut_view) == expected
        # not closed: the next turn starts from the same saved session


def test_the_recording_comes_back_by_itself_and_its_folder_waits_too(tmp_path, unplugged, monkeypatch):
    """Cut and Merge took the folder of the source for the results once the disk was back."""
    monkeypatch.setattr(cut_view, "quick_exists", lambda *a, **k: main_window.quick_exists(*a, **k))
    source = write_wav(tmp_path / "disk" / "a.wav", seconds=20.0)
    results = tmp_path / "disk" / "wyniki"
    results.mkdir()
    window = MainWindow(config_dir=tmp_path / "cfg")
    window.merge_view.add_files([source])
    for view in (window.cut_view, window.merge_view):
        view.txt_output_dir.setText(str(results))
    window.close()
    _close_with_range(tmp_path, source)

    unplugged.append(True)
    window = MainWindow(config_dir=tmp_path / "cfg")
    view = window.cut_view
    assert "a.wav" in view.lbl_source_name.text() and view.get_source() is None
    view.recheck_unreadable_source()
    assert view.get_source() is None
    window.close()

    window = MainWindow(config_dir=tmp_path / "cfg")
    view = window.cut_view
    unplugged.clear()
    view.recheck_unreadable_source()  # what coming back to the window does
    wait_for_cut_source(view)
    assert (view.get_source(), view.lbl_source_name.text()) == (source, "a.wav")
    assert _texts(view) == ("00:00:03", "00:00:07", "wywiad")
    assert view.txt_output_dir.text() == window.merge_view.txt_output_dir.text() == str(results)
    assert window.merge_view.get_files() == [source]
    window.close()


def test_gone_means_the_disk_answers_and_the_file_is_not_there(tmp_path, monkeypatch):
    there = write_wav(tmp_path / "a.wav", seconds=1.0)
    assert not paths.is_gone(there)
    assert paths.is_gone(tmp_path / "b.wav")
    assert paths.is_gone(tmp_path / "deleted folder" / "b.wav")
    letters = [c for c in "QRSTUVWXYZ" if not Path(f"{c}:\\").exists()]
    assert not paths.is_gone(Path(f"{letters[0]}:\\nagrania\\a.wav"))
    monkeypatch.setattr(paths, "quick_exists", lambda path, if_unknown: False)  # a server known to be off
    assert not paths.is_gone(r"\\server\share\a.wav")
