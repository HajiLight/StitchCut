"""Settings of the tabs after a restart."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import QApplication

from stitchcut.ui.main_window import MainWindow
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files

AudioFactory = Callable[..., Path]


class TestTabsAfterARestart:
    """Attacks on session state persistence and restoration across application restarts."""

    def test_templates_and_the_custom_name_come_back_after_a_restart(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Templates and the custom name come back after a restart.

        Earlier: Restarting MainWindow loses selected templates and overwrites custom name 'fragment'."""
        f1 = make_synthetic_audio("w1.wav", duration_sec=2.0)
        f2 = make_synthetic_audio("w2.wav", duration_sec=3.0)

        # Session 1: User sets up merge files, custom template, and custom name 'fragment'
        win1 = MainWindow(config_dir=tmp_path)
        win1.show()
        QApplication.processEvents()

        win1.merge_view.set_files([f1, f2])
        wait_for_merge_files(win1.merge_view)

        # Set custom template and name
        custom_idx = win1.merge_view.combo_template.findData("custom")
        win1.merge_view.combo_template.setCurrentIndex(custom_idx)
        win1.merge_view.txt_custom_name.setText("fragment")

        # Set CutView source and template
        win1.cut_view.set_source(f1)
        wait_for_cut_source(win1.cut_view)
        cut_tmpl_idx = win1.cut_view.combo_cut_template.findData("{label}_{start}-{end}")
        win1.cut_view.combo_cut_template.setCurrentIndex(cut_tmpl_idx)

        # Switch to tab 1 (Cut)
        win1.tabs.setCurrentIndex(1)

        # Close session 1
        win1.close()
        QApplication.processEvents()

        # Verify workspace.json on disk contains saved states
        ws_file = tmp_path / "workspace.json"
        assert ws_file.exists(), "workspace.json was not created on close!"
        data = json.loads(ws_file.read_text(encoding="utf-8"))
        assert data["merge_view"]["selected_template"] == "custom"
        assert data["cut_view"]["selected_template"] == "{label}_{start}-{end}"
        assert data["settings"]["active_tab_index"] == 1

        # Session 2: Launch fresh MainWindow
        win2 = MainWindow(config_dir=tmp_path)
        win2.show()
        QApplication.processEvents()

        # Check basic restoration
        assert win2.tabs.currentIndex() == 1, "Active tab index was not restored!"
        assert len(win2.merge_view.get_files()) == 2, "Merge files list was not restored!"
        assert win2.cut_view.get_source() == f1, "Cut active source was not restored!"

        # Earlier: MainWindow._restore_session_state() in main_window.py-208 NEVER restores:
        # 1. merge_view.combo_template -> resets to {first_date}-{last_date}, overwriting 'fragment'!
        # 2. cut_view.combo_cut_template -> resets to {source}_{start}-{end}!
        assert win2.merge_view.combo_template.currentData() == "custom", (
            f"MergeView template was not restored! "
            f"Got '{win2.merge_view.combo_template.currentData()}' instead of 'custom'! "
            f"This caused custom name 'fragment' to be ignored and overwritten by date template!"
        )

        assert win2.cut_view.combo_cut_template.currentData() == "{label}_{start}-{end}", (
            f"CutView template was not restored! "
            f"Got '{win2.cut_view.combo_cut_template.currentData()}' instead of '{{label}}_{{start}}-{{end}}'!"
        )

        win2.close()


class TestSavedTargetFormat:
    """Attacks session persistence: target format selected in MergeView is dropped on restart."""

    def test_the_chosen_target_format_comes_back_after_a_restart(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """The chosen target format comes back after a restart.

        Earlier: Selecting MP3 target format in MergeView is lost upon restart; resets to 'auto'."""
        f1 = make_synthetic_audio("f1.wav", duration_sec=1.0)
        f2 = make_synthetic_audio("f2.wav", duration_sec=1.0)

        # Session 1: User chooses MP3 format in MergeView
        win1 = MainWindow(config_dir=tmp_path)
        win1.show()
        QApplication.processEvents()

        win1.merge_view.set_files([f1, f2])
        wait_for_merge_files(win1.merge_view)

        idx_mp3 = win1.merge_view.combo_target_format.findData("mp3")
        assert idx_mp3 >= 0
        win1.merge_view.combo_target_format.setCurrentIndex(idx_mp3)

        # Close session
        win1.close()
        QApplication.processEvents()

        # Check saved workspace.json
        ws_file = tmp_path / "workspace.json"
        assert ws_file.exists()
        data = json.loads(ws_file.read_text(encoding="utf-8"))

        # Earlier: MergeViewState in workspace.py has no target_format field, and MainWindow doesn't save it!
        assert "target_format" in data["merge_view"], (
            ""
            "MergeViewState lacks a 'target_format' field! workspace.json does not save the target format!"
        )

        # Session 2: Launch fresh MainWindow
        win2 = MainWindow(config_dir=tmp_path)
        win2.show()
        QApplication.processEvents()

        # Earlier: combo_target_format resets to 'auto' upon session restore!
        restored_format = win2.merge_view.combo_target_format.currentData()
        assert restored_format == "mp3", (
            f"MergeView target format was not restored! "
            f"Expected 'mp3', got '{restored_format}'! Reset to default 'auto'!"
        )

        win2.close()
