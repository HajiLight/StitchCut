"""End-to-end integration and user journey tests for StitchCut GUI (Qt6).

Validates:
- Full GUI lifecycle with headless/offscreen Qt execution.
- Widget inspection: every interactive element accessible as self.<name>.
- End-to-end user workflow:
  * Adding .flac files to MergeView
  * Merging via 'Merge Now'
  * Passing merged result directly to CutView via 'Send to Cut View'
  * Batch slicing via PasteRangesDialog with labels and warnings check
  * Slicing via 'Cut Now' and verifying outputs in HistoryView
- Video source support (.mp4) and audio extraction options.
- Dynamic zero-restart language switching (English <-> Polish) via Qt LanguageChange event.
- Dynamic zero-restart theme switching (Dark <-> Light).
- Complete session state persistence upon closeEvent and restore.
- About and Welcome dialogs.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Callable

import pytest
from PySide6.QtWidgets import QApplication

from stitchcut.ui.about_dialog import AboutDialog
from stitchcut.ui.main_window import MainWindow
from stitchcut.ui.paste_ranges_dialog import PasteRangesDialog
from stitchcut.ui.welcome_dialog import WelcomeDialog
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files, wait_for_queue

AudioFactory = Callable[..., Path]


@pytest.fixture(scope="session", autouse=True)
def qapp() -> QApplication:
    """Ensure a singleton QApplication exists in offscreen mode."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    app = QApplication.instance()
    if app is None:
        app = QApplication(["stitchcut", "-platform", "offscreen"])
    return app


def test_end_to_end_user_journey(make_synthetic_audio: AudioFactory, tmp_path: Path) -> None:
    """Full journey: Merge .flac files -> Send to CutView -> Paste ranges dialog -> Cut Now -> Verify in HistoryView."""
    # 1. Create test audio files
    f1 = make_synthetic_audio("track_01.flac", duration_sec=2.0)
    f2 = make_synthetic_audio("track_02.flac", duration_sec=3.0)

    window = MainWindow(config_dir=tmp_path)
    window.show()
    QApplication.processEvents()

    # Step A: Load files into MergeView
    window.merge_view.set_files([f1, f2])
    wait_for_merge_files(window.merge_view)
    QApplication.processEvents()

    assert window.merge_view.table_files.rowCount() == 2
    assert "Compatible" in window.merge_view.lbl_compatibility.text()
    assert window.merge_view.btn_merge_now.isEnabled() is True

    # Step B: Click 'Merge Now'
    merge_out_dir = tmp_path / "merged_output_dir"
    window.merge_view.txt_output_dir.setText(str(merge_out_dir))
    window.merge_view.btn_merge_now.click()

    # Wait for queue execution
    finished = wait_for_queue(window.queue_manager, timeout_ms=15000)
    assert finished is True
    QApplication.processEvents()

    # Verify merge completion banner is shown
    assert window.merge_view.widget_success.isVisible() is True
    merged_file = window.merge_view._last_output_path
    assert merged_file is not None
    assert merged_file.exists()
    assert merged_file.suffix == ".flac"

    # Step C: Click 'Send to Cut View'
    window.merge_view.btn_send_to_cut.click()
    QApplication.processEvents()

    # Verify tab switched to CutView and source loaded
    assert window.tabs.currentIndex() == 1
    assert window.cut_view.get_source() == merged_file.resolve()
    assert merged_file.name in window.cut_view.lbl_source_name.text()

    # Step D: Test PasteRangesDialog with Polish labels and EOF tokens
    raw_ranges_text = "00:00:01 - 00:00:02 Wprowadzenie\n00:00:03 do końca Konkluzja"
    paste_dlg = PasteRangesDialog(
        source_path=merged_file,
        total_duration=5.0,
        initial_text=raw_ranges_text,
        parent=window,
    )
    QApplication.processEvents()

    assert len(paste_dlg.parsed_ranges) == 2
    assert paste_dlg.table_preview.rowCount() == 2
    assert paste_dlg.table_preview.item(0, 4).text() == "Wprowadzenie"
    assert paste_dlg.table_preview.item(1, 4).text() == "Konkluzja"

    # Simulate accepting with 'Add & Cut Now'
    cut_out_dir = tmp_path / "cut_output_dir"
    window.cut_view.txt_output_dir.setText(str(cut_out_dir))
    window.cut_view._enqueue_range_list(paste_dlg.parsed_ranges, run_now=True)

    # Wait for slicing tasks to complete
    cut_finished = wait_for_queue(window.queue_manager, timeout_ms=15000)
    assert cut_finished is True
    QApplication.processEvents()

    # Step E: Inspect HistoryView
    window.tabs.setCurrentIndex(3)
    window.history_view.refresh_history()
    QApplication.processEvents()

    entries = window.history_service.get_entries()
    # 1 merge + 2 cuts = 3 completed tasks
    assert len(entries) >= 3

    # Check search filter in HistoryView
    window.history_view.txt_search.setText("Wprowadzenie")
    QApplication.processEvents()
    assert window.history_view.table_history.rowCount() == 1
    assert "Wprowadzenie" in window.history_view.table_history.item(0, 4).text()

    # Clear search
    window.history_view.txt_search.clear()
    QApplication.processEvents()
    assert window.history_view.table_history.rowCount() >= 3

    window.close()


def test_video_source_and_audio_extraction(make_synthetic_audio: AudioFactory, tmp_path: Path) -> None:
    """CutView handles video sources (.mp4) and allows extracting audio as MP3/WAV."""
    video_file = make_synthetic_audio("sample_video.mp4", duration_sec=3.0)

    window = MainWindow(config_dir=tmp_path)
    window.show()
    window.tabs.setCurrentIndex(1)
    window.cut_view.set_source(video_file)
    wait_for_cut_source(window.cut_view)
    QApplication.processEvents()

    assert window.cut_view.get_source() == video_file.resolve()
    assert "sample_video.mp4" in window.cut_view.lbl_source_name.text()
    assert "Video:" in window.cut_view.lbl_source_meta.text()

    # Choose extraction to MP3
    window.cut_view.chk_fmt_original.setChecked(False)
    window.cut_view.chk_fmt_mp3.setChecked(True)
    window.cut_view.txt_start_time.setText("00:00:00")
    window.cut_view.txt_end_time.setText("00:00:02")
    window.cut_view.chk_to_end.setChecked(False)

    out_dir = tmp_path / "video_extract_out"
    window.cut_view.txt_output_dir.setText(str(out_dir))

    window.cut_view.btn_cut_now.click()
    assert wait_for_queue(window.queue_manager, timeout_ms=15000)
    QApplication.processEvents()

    assert window.cut_view.widget_success.isVisible() is True
    last_out = window.cut_view._last_output_path
    assert last_out is not None
    assert last_out.exists()
    assert last_out.suffix == ".mp3"

    window.close()


def test_dynamic_zero_restart_language_switching(tmp_path: Path) -> None:
    """Switching language in Settings instantly updates tab titles, buttons, and headers without restart."""
    window = MainWindow(config_dir=tmp_path)
    window.show()
    QApplication.processEvents()

    # Verify initial English labels
    assert window.tabs.tabText(0) == "Merge"
    assert window.tabs.tabText(1) == "Cut"
    assert window.tabs.tabText(2) == "Queue"
    assert window.tabs.tabText(3) == "History"
    assert window.tabs.tabText(4) == "Settings"
    assert window.merge_view.btn_merge_now.text() == "Merge Now"
    assert window.cut_view.btn_cut_now.text() == "Cut Now"

    # Switch to Polish
    idx_pl = window.settings_view.combo_language.findData("pl")
    assert idx_pl >= 0
    window.settings_view.combo_language.setCurrentIndex(idx_pl)
    QApplication.processEvents()

    # Verify immediate Polish labels
    assert window.tabs.tabText(0) == "Scalanie"
    assert window.tabs.tabText(1) == "Wycinanie"
    assert window.tabs.tabText(2) == "Kolejka"
    assert window.tabs.tabText(3) == "Historia"
    assert window.tabs.tabText(4) == "Ustawienia"
    assert window.merge_view.btn_merge_now.text() == "Scal teraz"
    assert window.cut_view.btn_cut_now.text() == "Wytnij teraz"
    assert window.merge_view.btn_add_to_queue.text() == "Dodaj do kolejki"
    assert window.history_view.btn_clear_history.text() == "Wyczyść historię"

    # Switch back to English
    idx_en = window.settings_view.combo_language.findData("en")
    window.settings_view.combo_language.setCurrentIndex(idx_en)
    QApplication.processEvents()

    assert window.tabs.tabText(0) == "Merge"
    assert window.tabs.tabText(1) == "Cut"
    assert window.merge_view.btn_merge_now.text() == "Merge Now"
    assert window.cut_view.btn_cut_now.text() == "Cut Now"

    window.close()


def test_dynamic_zero_restart_theme_switching(tmp_path: Path) -> None:
    """Switching theme in Settings immediately applies the corresponding QSS stylesheet."""
    window = MainWindow(config_dir=tmp_path)
    window.show()
    QApplication.processEvents()

    # Initial theme is Dark
    assert "Dark Theme" in window.styleSheet()

    # Switch to Light
    idx_light = window.settings_view.combo_theme.findData("light")
    window.settings_view.combo_theme.setCurrentIndex(idx_light)
    QApplication.processEvents()

    assert "Light Theme" in window.styleSheet()

    # Switch back to Dark
    idx_dark = window.settings_view.combo_theme.findData("dark")
    window.settings_view.combo_theme.setCurrentIndex(idx_dark)
    QApplication.processEvents()

    assert "Dark Theme" in window.styleSheet()

    window.close()


def test_session_state_persistence_on_close_and_restore(tmp_path: Path) -> None:
    """Closing MainWindow saves workspace.json, which is faithfully restored upon next startup."""
    window1 = MainWindow(config_dir=tmp_path)
    QApplication.processEvents()

    # Customize state
    window1.merge_view.txt_custom_name.setText("my_podcast_merge")
    window1.tabs.setCurrentIndex(2)  # Active tab: Queue View
    window1.settings_view.combo_language.setCurrentIndex(window1.settings_view.combo_language.findData("pl"))

    # Close window (triggers closeEvent -> save)
    window1.close()
    QApplication.processEvents()

    # Verify workspace.json on disk
    ws_file = tmp_path / "workspace.json"
    assert ws_file.exists()
    saved_data = json.loads(ws_file.read_text(encoding="utf-8"))
    assert saved_data["merge_view"]["custom_name"] == "my_podcast_merge"
    assert saved_data["settings"]["active_tab_index"] == 2
    assert saved_data["settings"]["language"] == "pl"

    # Launch second instance
    window2 = MainWindow(config_dir=tmp_path)
    QApplication.processEvents()

    # Verify restored state
    assert window2.merge_view.txt_custom_name.text() == "my_podcast_merge"
    assert window2.tabs.currentIndex() == 2
    assert window2.tabs.tabText(0) == "Scalanie"

    window2.close()


def test_dialogs_about_and_welcome(tmp_path: Path) -> None:
    """AboutDialog and WelcomeDialog display metadata and choices cleanly."""
    # Test AboutDialog
    about_dlg = AboutDialog()
    assert "StitchCut" in about_dlg.lbl_title.text()
    assert "0.1.2" in about_dlg.lbl_version.text()
    assert hasattr(about_dlg, "btn_close")
    about_dlg.close()

    # Test WelcomeDialog
    welcome_dlg = WelcomeDialog()
    assert hasattr(welcome_dlg, "radio_continue")
    assert hasattr(welcome_dlg, "radio_merge")
    assert hasattr(welcome_dlg, "radio_cut")
    assert hasattr(welcome_dlg, "chk_remember")
    assert hasattr(welcome_dlg, "btn_continue")
    assert hasattr(welcome_dlg, "btn_cancel")

    welcome_dlg.radio_cut.setChecked(True)
    welcome_dlg.chk_remember.setChecked(True)
    welcome_dlg._on_continue_clicked()

    assert welcome_dlg.selected_action == "cut"
    assert welcome_dlg.remember_choice is True
    welcome_dlg.close()
