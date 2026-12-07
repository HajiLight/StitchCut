"""What the user sees after a failure and when FFmpeg is missing, on real FFmpeg and Qt.

Missing FFmpeg is real as well: PATH points at an empty folder for the whole test.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import math
import struct
from array import array

import pytest
from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtWidgets import QApplication

from stitchcut.core.audio_metadata import clear_probe_cache, set_configured_ffprobe_path
from stitchcut.core.models import TaskStatus
from stitchcut.i18n.catalog import set_application_language
from stitchcut.ui.error_display import ErrorDetailsDialog
from stitchcut.ui.main_window import MainWindow
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source, wait_for_merge_files

REAL_FFMPEG = shutil.which("ffmpeg")
REAL_FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(not (REAL_FFMPEG and REAL_FFPROBE), reason="needs ffmpeg and ffprobe")


def _make_wav(path: Path, channels: int = 2, seconds: float = 1.0) -> Path:
    layout = {1: "mono", 2: "stereo", 3: "2.1"}[channels]
    subprocess.run(
        [REAL_FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
         "-af", f"aformat=channel_layouts={layout}", str(path)],
        check=True, timeout=60,
    )
    return path


def _make_mp3(path: Path) -> Path:
    subprocess.run(
        [REAL_FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=0.5", str(path)],
        check=True, timeout=60,
    )
    return path


def _window(tmp_path: Path, language: str) -> MainWindow:
    window = MainWindow(config_dir=tmp_path / "cfg")
    set_application_language(language)
    window.retranslate_ui()
    window.resize(1280, 800)
    window.show()
    QCoreApplication.processEvents()
    return window


def _make_float_wav_with_loud_samples(path: Path) -> Path:
    """A float WAV that reads normally, with samples 500 times full scale in the middle of its data.

    Below the limit of damaged samples (1000), so the program takes it, but FFmpeg's WMA encoder refuses it.
    """
    rate, channels, count = 44100, 2, 44100
    samples = array("f", (0.3 * math.sin(2 * math.pi * 440 * i / rate) for i in range(count) for _ in range(channels)))
    for i in range(count // 2 * channels, (count // 2 + 64) * channels):
        samples[i] = 500.0
    data = samples.tobytes()
    fmt = struct.pack("<HHIIHH", 3, channels, rate, rate * 4 * channels, 4 * channels, 32)
    path.write_bytes(
        b"RIFF" + struct.pack("<I", 4 + 8 + len(fmt) + 8 + len(data)) + b"WAVE"
        + b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(data)) + data
    )
    return path


def _make_wma(path: Path) -> Path:
    subprocess.run(
        [REAL_FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=330:duration=0.5", "-ac", "2", "-c:a", "wmav2", str(path)],
        check=True, timeout=60,
    )
    return path


def _fail_a_real_merge(window: MainWindow, tmp_path: Path) -> None:
    """A WMA first and a very loud float WAV, "Auto" (so WMA): FFmpeg's WMA encoder itself stops on them.

    No plan can see this before FFmpeg runs, so the test does not depend on what the plan refuses.
    """
    view = window.merge_view
    view.add_files([_make_wma(tmp_path / "a.wma"), _make_float_wav_with_loud_samples(tmp_path / "glosny.wav")])
    wait_for_merge_files(view)
    view.txt_output_dir.setText(str(tmp_path))
    view.combo_target_format.setCurrentIndex(view.combo_target_format.findData("auto"))
    view.btn_merge_now.click()
    assert pump_until(lambda: not window.queue_manager.is_running, 60)
    assert window.queue_manager.get_tasks()[-1].status is TaskStatus.FAILED


@pytest.mark.parametrize(
    ("language", "expected", "foreign"),
    [
        ("pl", "FFmpeg nie mógł przetworzyć", "could not"),
        ("en", "FFmpeg could not process", "nie mógł"),
    ],
)
def test_ffmpeg_failure_is_one_sentence_with_details_behind_a_button(tmp_path, language, expected, foreign):
    window = _window(tmp_path, language)
    view = window.merge_view
    height_before = window.minimumSizeHint().height()

    _fail_a_real_merge(window, tmp_path)
    QCoreApplication.processEvents()

    shown = view.lbl_status.text()
    assert expected in shown
    assert foreign not in shown
    assert "\n" not in shown
    for technical in ("exit code", "Stream #", "Input #", ".wav", str(tmp_path)):
        assert technical not in shown, shown
    assert view.btn_error_details.isVisible()

    # The details stay available, with the whole log of FFmpeg.
    dialog = ErrorDetailsDialog(view._error_details, parent=window)
    details = dialog.txt_details.toPlainText()
    assert "exit code" in details
    assert "ffmpeg version" in details.lower() or "Stream #" in details or "Input #" in details
    dialog.reject()

    # The window does not grow and the table stays usable.
    assert window.minimumSizeHint().height() <= height_before + 60
    assert view.table_files.height() >= 120


def test_details_button_opens_the_window_and_a_new_merge_clears_the_error(tmp_path):
    window = _window(tmp_path, "pl")
    view = window.merge_view
    _fail_a_real_merge(window, tmp_path)

    seen: list[str] = []

    def read_and_close() -> None:
        dialog = QApplication.activeModalWidget()
        assert isinstance(dialog, ErrorDetailsDialog)
        seen.append(dialog.txt_details.toPlainText())
        dialog.accept()

    QTimer.singleShot(0, read_and_close)
    view.btn_error_details.click()
    assert seen and "exit code" in seen[0]

    view.combo_target_format.setCurrentIndex(view.combo_target_format.findData("wav"))
    view.btn_merge_now.click()
    assert not view.btn_error_details.isVisible()
    assert pump_until(lambda: not window.queue_manager.is_running, 60)


def test_cut_failure_shows_one_sentence(tmp_path):
    window = _window(tmp_path, "pl")
    view = window.cut_view
    window.tabs.setCurrentWidget(view)
    source = _make_wav(tmp_path / "gone.wav")
    view.set_source(source)
    wait_for_cut_source(view)
    view.txt_output_dir.setText(str(tmp_path))
    view.txt_start_time.setText("00:00:00")
    view.txt_end_time.setText("00:00:00.500")
    source.unlink()  # FFmpeg now really fails on this input

    view.btn_cut_now.click()
    assert pump_until(lambda: not window.queue_manager.is_running, 60)

    shown = view.lbl_status.text()
    assert "FFmpeg nie mógł przetworzyć" in shown
    assert "\n" not in shown and str(tmp_path) not in shown and "exit code" not in shown
    assert view.btn_error_details.isVisible()
    assert "gone.wav" in view._error_details


@pytest.fixture
def no_ffmpeg(tmp_path, monkeypatch):
    empty = tmp_path / "empty_path"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    set_configured_ffprobe_path(None)
    clear_probe_cache()
    yield
    set_configured_ffprobe_path(None)
    clear_probe_cache()


def test_no_warning_when_ffmpeg_is_installed(tmp_path):
    window = _window(tmp_path, "pl")
    assert not window.banner_tools_missing.isVisible()


def test_start_without_ffmpeg_shows_instructions_and_a_way_to_settings(tmp_path, no_ffmpeg):
    window = _window(tmp_path, "pl")

    assert window.banner_tools_missing.isVisible()
    assert "winget install Gyan.FFmpeg --source winget" in window.lbl_tools_missing.text()
    assert "Nie znaleziono FFmpeg" in window.lbl_tools_missing.text()

    window.btn_open_settings.click()
    assert window.tabs.currentWidget() is window.settings_view


def test_english_start_without_ffmpeg_speaks_english(tmp_path, no_ffmpeg):
    window = _window(tmp_path, "en")
    assert window.lbl_tools_missing.text().startswith("FFmpeg was not found")
    assert window.btn_open_settings.text() == "Open Settings"


def test_merge_without_ffmpeg_says_what_to_do(tmp_path, no_ffmpeg):
    window = _window(tmp_path, "pl")
    view = window.merge_view
    view.add_files([write_wav(tmp_path / "a.wav"), write_wav(tmp_path / "b.wav")])
    wait_for_merge_files(view)
    view.txt_output_dir.setText(str(tmp_path))

    view.btn_merge_now.click()
    assert pump_until(lambda: not window.queue_manager.is_running, 30)

    shown = view.lbl_status.text()
    assert "ProcessError" not in shown and "FailedToStart" not in shown
    assert "Nie można uruchomić FFmpeg" in shown
    assert "Ustawienia" in shown


@pytest.fixture
def mp3_files(tmp_path):
    return [_make_mp3(tmp_path / "a.mp3"), _make_mp3(tmp_path / "b.mp3")]


def test_mp3_without_ffprobe_names_ffmpeg_and_works_once_paths_are_set(tmp_path, mp3_files, no_ffmpeg):
    window = _window(tmp_path, "pl")
    view = window.merge_view
    view.add_files(mp3_files)
    wait_for_merge_files(view)

    assert "Nie znaleziono FFmpeg" in view.lbl_compatibility.text()
    assert not view.btn_merge_now.isEnabled()

    window.settings_view.txt_ffmpeg_path.setText(REAL_FFMPEG)
    window.settings_view.txt_ffprobe_path.setText(REAL_FFPROBE)
    QCoreApplication.processEvents()
    wait_for_merge_files(view)

    assert not window.banner_tools_missing.isVisible()
    assert view.btn_merge_now.isEnabled(), view.lbl_compatibility.text()


def test_cut_without_ffprobe_speaks_one_language_and_recovers(tmp_path, mp3_files, no_ffmpeg):
    window = _window(tmp_path, "pl")
    view = window.cut_view
    view.set_source(mp3_files[0])
    wait_for_cut_source(view)

    shown = view.lbl_source_meta.text()
    assert "Nie znaleziono FFmpeg" in shown
    assert "executable" not in shown and "system PATH" not in shown

    window.settings_view.txt_ffmpeg_path.setText(REAL_FFMPEG)
    window.settings_view.txt_ffprobe_path.setText(REAL_FFPROBE)
    wait_for_cut_source(view)
    assert view._source_metadata is not None


def test_settings_test_button_has_no_raw_system_error(tmp_path, no_ffmpeg):
    window = _window(tmp_path, "pl")
    window.settings_view._on_test_tools_clicked()

    shown = window.settings_view.lbl_tools_status.text()
    assert "WinError" not in shown
    assert "nie można uruchomić FFmpeg" in shown
