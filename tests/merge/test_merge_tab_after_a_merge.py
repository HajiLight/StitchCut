"""The Merge tab after a merge."""

from __future__ import annotations

import time
from pathlib import Path

from PySide6.QtCore import QElapsedTimer
from PySide6.QtWidgets import QApplication

from stitchcut.ui.main_window import MainWindow
from tests.window.test_merge_tab_banner_and_toolbar import (
    _wait_for_merge_completion,
)


def test_after_a_merge_the_list_is_unlocked_and_the_banner_goes_away_on_edit(tmp_path: Path, make_synthetic_audio) -> None:
    """1: the controls are unlocked after Merge Now and the green banner goes away on the next edit."""
    f1 = make_synthetic_audio("v1_1.wav", duration_sec=0.5)
    f2 = make_synthetic_audio("v1_2.wav", duration_sec=0.5)
    f3 = make_synthetic_audio("v1_3.wav", duration_sec=0.5)

    win = MainWindow(config_dir=tmp_path)
    win.show()
    QApplication.processEvents()

    mv = win.merge_view
    mv.add_files([f1, f2])
    QApplication.processEvents()
    # Metadata probing runs in the background; wait for it (test-side only).
    probe_timer = QElapsedTimer()
    probe_timer.start()
    while mv._probing_paths and probe_timer.elapsed() < 15000:
        QApplication.processEvents()
        time.sleep(0.01)
    QApplication.processEvents()

    assert mv.table_files.rowCount() == 2
    mv.btn_merge_now.click()
    _wait_for_merge_completion(mv)

    # 1A: Success frame is visible immediately upon merge finish
    assert mv.success_frame.isVisible() is True, "success_frame must be visible after merge"

    # 1B: All editing controls are enabled while success banner is visible
    assert mv.btn_add_files.isEnabled() is True, "btn_add_files must be enabled"
    assert mv.btn_add_folder.isEnabled() is True, "btn_add_folder must be enabled"
    assert mv.btn_move_top.isEnabled() is True, "btn_move_top must be enabled"
    assert mv.btn_move_up.isEnabled() is True, "btn_move_up must be enabled"
    assert mv.btn_move_down.isEnabled() is True, "btn_move_down must be enabled"
    assert mv.btn_move_bottom.isEnabled() is True, "btn_move_bottom must be enabled"
    assert mv.btn_remove.isEnabled() is True, "btn_remove must be enabled"
    assert mv.btn_clear.isEnabled() is True, "btn_clear must be enabled"
    assert mv.combo_sort.isEnabled() is True, "combo_sort must be enabled"

    # 1C: User editing action (adding 3rd file) immediately auto-dismisses banner
    mv.add_files([f3])
    QApplication.processEvents()
    assert mv.success_frame.isVisible() is False, "success_frame must auto-dismiss on list edit"
    assert mv.table_files.rowCount() == 3, "User can immediately merge 3 files now"
