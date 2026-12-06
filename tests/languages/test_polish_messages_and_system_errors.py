"""Messages in the language of the program and readable system errors.

The folders are really without write access (icacls) and the drive really does not exist.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import string
import subprocess
import sys

import pytest
from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox

from stitchcut.core.error_text import describe_os_error
from stitchcut.core.models import TaskStatus, TaskType
from stitchcut.i18n.catalog import set_application_language
from stitchcut.main import crash_dialog_texts
from stitchcut.services.conversion_plan import build_conversion_plan
from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.services.history_service import HistoryEntry, HistoryService
from stitchcut.ui.conversion_plan_dialog import ConversionPlanDialog
from stitchcut.ui.history_view import HistoryView
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source, wait_for_merge_files

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
    reason="needs Windows permissions, ffmpeg and ffprobe",
)


def _window(tmp_path: Path, language: str) -> MainWindow:
    window = MainWindow(config_dir=tmp_path / "cfg")
    set_application_language(language)
    window.retranslate_ui()
    window.show()
    QCoreApplication.processEvents()
    return window


def _merge_to(window: MainWindow, tmp_path: Path, folder: str):
    view = window.merge_view
    view.add_files([write_wav(tmp_path / "a.wav"), write_wav(tmp_path / "b.wav")])
    wait_for_merge_files(view)
    view.txt_output_dir.setText(folder)
    view.btn_merge_now.click()
    assert pump_until(lambda: not window.queue_manager.is_running, 60)
    task = window.queue_manager.get_tasks()[-1]
    assert task.status is TaskStatus.FAILED
    return view, task


@pytest.fixture
def folder_without_write_access(tmp_path):
    folder = tmp_path / "no_write"
    folder.mkdir()
    deny = ["icacls", str(folder), "/deny", "*S-1-1-0:(W,D,DC)"]
    subprocess.run(deny, check=True, capture_output=True, timeout=30)
    yield folder
    subprocess.run(["icacls", str(folder), "/remove:d", "*S-1-1-0"], check=True, capture_output=True, timeout=30)


def _free_drive_letter() -> str:
    for letter in reversed(string.ascii_uppercase):
        if not Path(f"{letter}:\\").exists():
            return letter
    pytest.skip("no free drive letter")


@pytest.mark.parametrize(
    ("language", "expected"),
    [("pl", "Brak uprawnień do zapisu"), ("en", "No permission to write")],
)
@pytest.mark.parametrize("sub", ["", "sub"])
def test_folder_without_write_access(tmp_path, folder_without_write_access, language, expected, sub):
    target = folder_without_write_access / sub if sub else folder_without_write_access
    view, _ = _merge_to(_window(tmp_path, language), tmp_path, str(target))

    shown = view.lbl_status.text()
    assert expected in shown
    assert "no_write" in shown, "the sentence says which folder"
    assert "WinError" not in shown and "Errno" not in shown
    assert "\n" not in shown
    assert view.btn_error_details.isVisible()
    assert "WinError 5" in view._error_details or "Errno 13" in view._error_details


@pytest.mark.parametrize(
    ("language", "expected"), [("pl", "jest niedostępny"), ("en", "is not available")],
)
def test_output_on_a_drive_that_does_not_exist(tmp_path, language, expected):
    folder = f"{_free_drive_letter()}:\\nie\\ma"
    view, _ = _merge_to(_window(tmp_path, language), tmp_path, folder)

    shown = view.lbl_status.text()
    assert expected in shown
    assert folder[:2] in shown
    assert "WinError" not in shown
    assert "WinError" in view._error_details


@pytest.mark.parametrize(
    ("winerror", "text_pl", "text_en"),
    [
        (5, "Brak uprawnień", "No permission"),
        (53, "jest niedostępny", "is not available"),
        (3, "jest niedostępny", "is not available"),
        (112, "Za mało miejsca", "Not enough"),
        (206, "za długa", "too long"),
        (123, "niedozwolone znaki", "not allowed"),
        (1, "System nie pozwolił", "The system did not allow"),
    ],
)
def test_system_error_sentences(winerror, text_pl, text_en):
    error = OSError(0, "system text", None, winerror)
    folder = Path(r"C:\folder")
    assert text_pl in describe_os_error(error, folder, language="pl")
    assert text_en in describe_os_error(error, folder, language="en")
    assert "system text" not in describe_os_error(error, folder, language="pl")


def test_output_folder_that_is_a_file(tmp_path):
    a_file = write_wav(tmp_path / "plik.wav")
    view, _ = _merge_to(_window(tmp_path, "pl"), tmp_path, str(a_file))
    assert "jest plikiem" in view.lbl_status.text()
    assert "Destination" not in view.lbl_status.text()


def test_damaged_cut_source_speaks_polish(tmp_path):
    window = _window(tmp_path, "pl")
    bad = tmp_path / "zepsuty.mp3"
    bad.write_bytes(b"to nie jest dzwiek")
    window.cut_view.set_source(bad)
    wait_for_cut_source(window.cut_view)

    shown = window.cut_view.lbl_source_meta.text()
    assert "Nie można odczytać tego pliku" in shown
    assert "ffprobe" not in shown


def test_history_details_speak_polish(tmp_path):
    set_application_language("pl")
    history = HistoryService(config_dir=tmp_path)
    history.add_entry(HistoryEntry(
        id="a", timestamp="2026-11-06T10:00:00", task_type=TaskType.MERGE, input_paths=[], output_path=None,
        output_format="wav", status=TaskStatus.COMPLETED, execution_time_sec=1.0, command=[],
        validation_details={"is_valid": True, "duration": 1.5, "sample_count": 66150, "size_bytes": 2048},
    ))
    view = HistoryView(history_service=history)
    view.refresh_history()
    view.table_history.selectRow(0)
    seen: list[str] = []

    def read_and_close() -> None:
        dialog = QApplication.activeModalWidget()
        seen.extend(label.text() for label in dialog.findChildren(QLabel))
        dialog.accept()

    QTimer.singleShot(0, read_and_close)
    view._on_show_details_clicked()

    text = "\n".join(seen)
    assert "Poprawny: tak" in text and "Próbki: 66150" in text
    assert "Valid:" not in text and "bytes" not in text


def test_plan_dialog_quality_line_speaks_polish(tmp_path):
    set_application_language("pl")
    files = [probe_media_file(write_wav(tmp_path / "a.wav")), probe_media_file(write_wav(tmp_path / "b.wav"))]
    dialog = ConversionPlanDialog(plan=build_conversion_plan(files, "flac"))
    text = dialog.txt_plan.toPlainText()
    assert "Lossless" not in text
    assert "Bezstratnie" in text


def test_queue_description_of_a_cut_to_the_end_speaks_polish(tmp_path):
    window = _window(tmp_path, "pl")
    view = window.cut_view
    view.set_source(write_wav(tmp_path / "a.wav", seconds=2.0))
    wait_for_cut_source(view)
    view.txt_output_dir.setText(str(tmp_path))
    view.chk_to_end.setChecked(True)
    task = view._create_cut_task_items(view._get_current_time_range())[0]
    assert "end" not in task.source_description.replace("a.wav", "")
    assert "koniec" in task.source_description


@pytest.mark.parametrize(
    ("language", "files_text", "all_text"),
    [("pl", "Pliki audio", "Wszystkie pliki"), ("en", "Audio and Video Files", "All Files")],
)
def test_file_dialog_filters_follow_the_language(tmp_path, language, files_text, all_text):
    window = _window(tmp_path, language)
    for view in (window.merge_view, window.cut_view):
        assert files_text in view._media_file_filter()
        assert all_text in view._media_file_filter()


def test_standard_dialog_buttons_speak_polish(tmp_path):
    _window(tmp_path, "pl")
    box = QMessageBox(QMessageBox.Icon.Question, "t", "x", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
    assert "Tak" in box.button(QMessageBox.StandardButton.Yes).text()
    assert "Nie" in box.button(QMessageBox.StandardButton.No).text()


def test_standard_dialog_buttons_stay_english_in_english(tmp_path):
    _window(tmp_path, "en")
    box = QMessageBox(QMessageBox.Icon.Question, "t", "x", QMessageBox.StandardButton.Yes)
    assert "Yes" in box.button(QMessageBox.StandardButton.Yes).text()


@pytest.mark.parametrize(
    ("language", "title", "sentence"),
    [("pl", "Błąd programu", "Wystąpił nieoczekiwany błąd"), ("en", "Application Error", "An unexpected error occurred")],
)
def test_crash_dialog_follows_the_language(language, title, sentence):
    set_application_language(language)
    shown_title, shown = crash_dialog_texts(ValueError, ValueError("boom"), r"C:\log\crash.log")
    assert shown_title == title
    assert sentence in shown
    assert "ValueError: boom" in shown and r"C:\log\crash.log" in shown
