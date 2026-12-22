"""History shows ranges as hours and puts an earlier cut back into the Cut tab."""

from __future__ import annotations

from pathlib import Path
import shutil

import pytest
from PySide6.QtWidgets import QMessageBox

from stitchcut.core.models import TaskStatus, TaskType, TimeRange
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.history_service import HistoryEntry
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import wait_for_cut_source

pytestmark = pytest.mark.skipif(shutil.which("ffprobe") is None, reason="needs ffprobe")


def _entry(source: Path, time_range: TimeRange | None, name: str = "x") -> HistoryEntry:
    return HistoryEntry(
        id=name,
        timestamp="2026-12-16T10:00:00",
        task_type=TaskType.CUT if time_range else TaskType.MERGE,
        input_paths=[source],
        output_path=source.with_name(f"{name}.wav"),
        output_format="wav",
        status=TaskStatus.COMPLETED,
        execution_time_sec=1.0,
        command=["ffmpeg"],
        time_range=time_range,
        label=time_range.label if time_range else None,
    )


@pytest.fixture
def window(tmp_path):
    window = MainWindow(config_dir=tmp_path / "cfg")
    yield window
    window.close()


def _show(window: MainWindow, entry: HistoryEntry) -> None:
    window.history_service.add_entry(entry)
    window.history_view.refresh_history()
    window.history_view.table_history.selectRow(0)


@pytest.mark.parametrize(
    ("time_range", "text"),
    [
        (TimeRange(60031.0, 60129.0, label="Wstęp"), "16:40:31 – 16:42:09 Wstęp"),
        (TimeRange(0.0, 0.5), "00:00:00 – 00:00:00.500"),
        (TimeRange(5.0, None, is_to_end=True), "00:00:05 – koniec pliku"),
    ],
)
def test_the_range_is_shown_like_in_the_queue(window, tmp_path, time_range, text):
    set_application_language("pl")
    _show(window, _entry(tmp_path / "a.wav", time_range))
    assert window.history_view.table_history.item(0, 4).text() == text


def _fields(window: MainWindow) -> tuple[str, str, str, bool]:
    view = window.cut_view
    return view.txt_start_time.text(), view.txt_end_time.text(), view.txt_label.text(), view.chk_to_end.isChecked()


def test_the_recording_the_range_and_the_label_come_back(window, tmp_path):
    (tmp_path / "other").mkdir()
    window.cut_view.set_source(write_wav(tmp_path / "other" / "b.wav", seconds=3.0))
    wait_for_cut_source(window.cut_view)
    source = write_wav(tmp_path / "a.wav", seconds=70.0)
    _show(window, _entry(source, TimeRange(2.0, 60.0, label="the end 10:30")))
    window.history_view.btn_load_into_cut.click()
    wait_for_cut_source(window.cut_view)
    assert window.cut_view.get_source() == source
    assert window.tabs.currentWidget() is window.cut_view
    assert _fields(window) == ("00:00:02", "00:01:00", "the end 10:30", False)
    assert window.cut_view.txt_output_dir.text() == str(tmp_path)
    assert window.cut_view.btn_cut_now.isEnabled()


def test_a_cut_to_the_end_and_then_a_usual_one_of_the_same_recording(window, tmp_path):
    source = write_wav(tmp_path / "a.wav", seconds=8.0)
    _show(window, _entry(source, TimeRange(2.0, None, is_to_end=True), "to_end"))
    window.history_view.btn_load_into_cut.click()
    wait_for_cut_source(window.cut_view)
    assert _fields(window) == ("00:00:02", "00:00:08", "", True)
    _show(window, _entry(source, TimeRange(1.0, 3.0, label="b"), "usual"))
    window.history_view.btn_load_into_cut.click()
    wait_for_cut_source(window.cut_view)
    assert _fields(window) == ("00:00:01", "00:00:03", "b", False)


def test_a_merge_has_nothing_to_load(window, tmp_path):
    _show(window, _entry(tmp_path / "a.wav", None))
    assert not window.history_view.btn_load_into_cut.isEnabled()


def test_a_recording_that_is_gone_is_told(window, tmp_path, monkeypatch):
    told = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: told.append(a[2])))
    _show(window, _entry(tmp_path / "gone.wav", TimeRange(1.0, 2.0)))
    before = _fields(window)
    window.history_view.btn_load_into_cut.click()
    assert "gone.wav" in told[0]
    assert _fields(window) == before


def test_a_running_cut_is_not_disturbed(window, tmp_path, monkeypatch):
    told = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: told.append(a[2])))
    monkeypatch.setattr(window.cut_view, "_batch_active", lambda: True)
    before = _fields(window)
    _show(window, _entry(write_wav(tmp_path / "a.wav", seconds=4.0), TimeRange(1.0, 2.0)))
    window.history_view.btn_load_into_cut.click()
    assert len(told) == 1
    assert (_fields(window), window.cut_view.get_source()) == (before, None)


@pytest.mark.parametrize("typed", ["00:00:02", "end of file", "00:00:02 – end", "00:00:02 - end", "wywiad"])
def test_what_the_range_column_shows_can_be_searched(window, tmp_path, typed):
    _show(window, _entry(tmp_path / "a.wav", TimeRange(2.0, None, is_to_end=True, label="wywiad")))
    window.history_view.txt_search.setText(typed)
    assert window.history_view.table_history.rowCount() == 1
    window.history_view.txt_search.setText("00:00:07")
    assert window.history_view.table_history.rowCount() == 0
