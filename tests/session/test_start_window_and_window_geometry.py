"""The welcome window at start, restoring the session and the window geometry."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import (
    QDialog,
)

from stitchcut.services.workspace import AppSettings, WorkspaceService, WorkspaceState
from stitchcut.ui.main_window import MainWindow
from stitchcut.ui.welcome_dialog import WelcomeDialog


class TestStartWindow:
    """E7: Startup modes, welcome dialog cancelation, and state restoration order."""

    def test_cancelling_the_welcome_window_does_not_restore_the_session(
        self, tmp_path: Path, make_custom_audio, monkeypatch
    ) -> None:
        """Cancelling the welcome window does not restore the session.

        Earlier: MainWindow._init_ui calls _restore_session_state() BEFORE presenting"""
        cfg_dir = tmp_path / "cfg_e7"
        ws = WorkspaceService(config_dir=cfg_dir)
        f1 = make_custom_audio("saved_session_file.wav", duration=1.0)

        # Save existing workspace state with ask_welcome
        saved_state = WorkspaceState(
            settings=AppSettings(startup_mode="ask_welcome"),
            cut_view=WorkspaceState().cut_view,
        )
        saved_state.cut_view.source_path = f1
        ws.save(saved_state)

        # Simulate user rejecting WelcomeDialog (clicking Cancel or pressing Esc)
        monkeypatch.setattr(WelcomeDialog, "exec", lambda self: QDialog.DialogCode.Rejected)

        window = MainWindow(config_dir=cfg_dir)
        QCoreApplication.processEvents()

        # Check CutView source path: if user cancelled the welcome dialog, session must not be active
        loaded_source = window.cut_view.get_source()
        assert loaded_source is None, (
            f"MainWindow restored session before WelcomeDialog; cancelling the dialog left "
            f"restored file active: '{loaded_source}'"
        )

    def test_a_clean_start_leaves_the_tabs_empty(
        self, tmp_path: Path, make_custom_audio
    ) -> None:
        """startup_mode='clean_start' cleanly leaves views empty."""
        cfg_dir = tmp_path / "cfg_clean"
        ws = WorkspaceService(config_dir=cfg_dir)
        f1 = make_custom_audio("clean_test.wav", duration=1.0)
        saved = WorkspaceState(
            settings=AppSettings(startup_mode="clean_start"),
        )
        saved.cut_view.source_path = f1
        ws.save(saved)

        window = MainWindow(config_dir=cfg_dir)
        QCoreApplication.processEvents()

        assert window.cut_view.get_source() is None
        assert len(window.merge_view.get_files()) == 0

    def test_the_remembered_welcome_choice_is_the_chosen_one(
        self, tmp_path: Path, monkeypatch
    ) -> None:
        """The remembered welcome choice is the chosen one.

        Earlier: In WelcomeDialog, checking 'Do not show this dialog again' always forces"""
        cfg_dir = tmp_path / "cfg_e7_remember"
        ws = WorkspaceService(config_dir=cfg_dir)
        ws.save(WorkspaceState(settings=AppSettings(startup_mode="ask_welcome")))

        def mock_welcome_exec(dlg_self):
            dlg_self.selected_action = "merge"
            dlg_self.remember_choice = True
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(WelcomeDialog, "exec", mock_welcome_exec)

        window = MainWindow(config_dir=cfg_dir)
        QCoreApplication.processEvents()

        persisted_mode = window.workspace_state.settings.startup_mode
        # If user selected "Start by Merging files" and checked remember, startup_mode should record that action
        assert persisted_mode != "restore_session", (
            f"WelcomeDialog unconditionally forced startup_mode to 'restore_session' "
            f"when user chose action 'merge'! Mode={persisted_mode}"
        )


class TestWindowGeometry:
    """E9: Window geometry preservation, maximized state, and offscreen bounds checking."""

    def test_a_maximized_window_comes_back_maximized(
        self, tmp_path: Path
    ) -> None:
        """A maximized window comes back maximized.

        Earlier: When user maximizes MainWindow, closes it, and restarts,"""
        cfg_dir = tmp_path / "cfg_max"
        window = MainWindow(config_dir=cfg_dir)
        window.showMaximized()
        QCoreApplication.processEvents()

        # Capture state
        state = window._collect_current_state()

        # Check if maximized flag is recorded
        is_maximized_recorded = state.settings.window_geometry.get("is_maximized", False) if state.settings.window_geometry else False

        assert is_maximized_recorded, (
            f"MainWindow does not record is_maximized state in window_geometry! "
            f"Recorded geometry: {state.settings.window_geometry}"
        )

    def test_a_window_mostly_off_screen_comes_back_on_screen(
        self, tmp_path: Path
    ) -> None:
        """A window mostly off screen comes back on screen.

        Earlier: In _restore_session_state, intersection check uses 100x100 px."""
        cfg_dir = tmp_path / "cfg_offscreen"
        ws = WorkspaceService(config_dir=cfg_dir)

        # Candidate window positioned 105px on screen and 1015px off-screen
        offscreen_geom = {"x": 1815, "y": 100, "width": 1120, "height": 760}
        saved = WorkspaceState(
            settings=AppSettings(window_geometry=offscreen_geom, startup_mode="restore_session")
        )
        ws.save(saved)

        window = MainWindow(config_dir=cfg_dir)
        QCoreApplication.processEvents()

        geom = window.geometry()
        # If the window is placed at x >= 1800, right controls are cut off
        assert geom.x() < 1200, (
            f"MainWindow restored partial off-screen geometry at x={geom.x()}, "
            f"leaving over 1000 pixels inaccessible off the screen edge!"
        )

    def test_a_normal_window_comes_back_where_it_was(
        self, tmp_path: Path
    ) -> None:
        """Normal on-screen geometry is accurately restored."""
        cfg_dir = tmp_path / "cfg_normal_geom"
        ws = WorkspaceService(config_dir=cfg_dir)
        normal_geom = {"x": 120, "y": 120, "width": 900, "height": 620}
        ws.save(WorkspaceState(settings=AppSettings(window_geometry=normal_geom, startup_mode="restore_session")))

        window = MainWindow(config_dir=cfg_dir)
        QCoreApplication.processEvents()

        geom = window.geometry()
        assert geom.width() == 900
        assert geom.height() == 620
