"""The program writes only to its data folder, wherever it is started from."""

from __future__ import annotations

from pathlib import Path

import pytest

from stitchcut.ui.main_window import MainWindow
from tests.tools.test_tool_check_mp3_encoder_and_ffprobe_path import _drain_events


def test_nothing_is_written_to_the_current_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """StitchCut does not create any files in its current working directory."""
    cwd = tmp_path / "app_cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)

    cfg_dir = tmp_path / "user_config"
    win = MainWindow(config_dir=cfg_dir)
    try:
        # Perform UI action
        win.tabs.setCurrentIndex(1)
        win._save_session_state()
    finally:
        win.close()

    # Verify no files were dropped into CWD
    cwd_files = list(cwd.iterdir())
    assert cwd_files == [], f"StitchCut dropped files in current working directory: {cwd_files}"


class TestStartFromAnotherFolder:
    """J1: Packaging verification and working directory isolation."""


    def test_the_program_started_from_another_folder_writes_only_its_data_folder(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Launching MainWindow from an arbitrary foreign CWD loads translations and isolates data."""
        foreign_cwd = tmp_path / "foreign_working_dir"
        foreign_cwd.mkdir(parents=True, exist_ok=True)
        monkeypatch.chdir(foreign_cwd)

        # Config directory explicitly in tmp_path
        app_config_dir = tmp_path / "test_app_config"
        window = MainWindow(config_dir=app_config_dir)
        window.show()
        _drain_events(5)

        # Switch to Polish
        window.settings_view.combo_language.setCurrentIndex(1)
        _drain_events(5)

        # Translation should work regardless of CWD
        assert window.tabs.tabText(0) == "Scalanie"

        window.close()
        _drain_events(3)

        # Verify CWD was NOT polluted with workspace.json or history.json
        cwd_files = list(foreign_cwd.iterdir())
        assert not cwd_files, f"CWD was polluted with unexpected files: {cwd_files}"

        # Verify workspace.json was written to designated config_dir
        assert (app_config_dir / "workspace.json").exists()
