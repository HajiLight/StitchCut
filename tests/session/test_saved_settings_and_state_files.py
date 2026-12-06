"""Persistence and data (G1 - G4).

Covers:
G1: Application settings and session persistence and restoration.
G2: Resilience against corrupted configuration files (workspace.json, history.json).
G3: Atomicity of file writes and temporary file cleanup.
G4: History service bounds, performance, search, filtering, and nonexistent file handling.
G5: Session recovery and restart behavior (interrupted tasks, queue persistence).
G6: Read-only APPDATA permissions and execution directory isolation.
"""

from __future__ import annotations

import json
from pathlib import Path
import stat

import pytest

from stitchcut.core.models import (
    AudioOutputFormat,
    TaskItem,
    TaskStatus,
    TaskType,
)
from stitchcut.services.history_service import HistoryService
from stitchcut.services.queue_manager import QueueManager
from stitchcut.services.workspace import (
    WorkspaceService,
    WorkspaceState,
)
from stitchcut.ui.main_window import MainWindow


# ============================================================================
# G1: SETTINGS PERSISTENCE & RESTORATION
# ============================================================================

def test_the_settings_come_back_after_a_restart(tmp_path: Path) -> None:
    """Global app settings (language, theme, startup_mode, tabs, geometry)."""
    ws = WorkspaceService(config_dir=tmp_path)
    state = WorkspaceState()
    state.settings.language = "pl"
    state.settings.theme = "light"
    state.settings.startup_mode = "clean_start"
    state.settings.custom_ffmpeg_path = tmp_path / "custom_ffmpeg.exe"
    state.settings.custom_ffprobe_path = tmp_path / "custom_ffprobe.exe"
    state.settings.active_tab_index = 2
    state.settings.window_geometry = {"x": 150, "y": 200, "width": 1200, "height": 800}

    ws.save(state)

    reloaded = ws.load()
    assert reloaded.settings.language == "pl"
    assert reloaded.settings.theme == "light"
    assert reloaded.settings.startup_mode == "clean_start"
    assert reloaded.settings.custom_ffmpeg_path == tmp_path / "custom_ffmpeg.exe"
    assert reloaded.settings.custom_ffprobe_path == tmp_path / "custom_ffprobe.exe"
    assert reloaded.settings.active_tab_index == 2
    assert reloaded.settings.window_geometry == {"x": 150, "y": 200, "width": 1200, "height": 800}


def test_the_merge_tab_comes_back_after_a_restart(tmp_path: Path) -> None:
    """MergeView configuration persistence."""
    ws = WorkspaceService(config_dir=tmp_path)
    f1 = tmp_path / "file1.wav"
    f2 = tmp_path / "file2.wav"
    f1.write_bytes(b"data1")
    f2.write_bytes(b"data2")

    state = WorkspaceState()
    state.merge_view.file_paths = [f1, f2]
    state.merge_view.selected_template = "{first_stem}_merged"
    state.merge_view.custom_name = "my_custom_merged"
    state.merge_view.output_dir = tmp_path / "out_merge"
    state.merge_view.target_format = "flac"

    ws.save(state)

    reloaded = ws.load()
    assert reloaded.merge_view.file_paths == [f1, f2]
    assert reloaded.merge_view.selected_template == "{first_stem}_merged"
    assert reloaded.merge_view.custom_name == "my_custom_merged"
    assert reloaded.merge_view.output_dir == tmp_path / "out_merge"
    assert reloaded.merge_view.target_format == "flac"


def test_the_chosen_cut_formats_come_back_after_a_restart(tmp_path: Path) -> None:
    """The chosen cut formats come back after a restart.

    Earlier: MainWindow._restore_session_state does not restore cut_view.selected_formats."""
    cfg_dir = tmp_path / "cfg"
    src_file = tmp_path / "source.wav"
    src_file.write_bytes(b"dummy_wav_data")

    # Setup initial saved state with FLAC and MP3 formats selected
    ws = WorkspaceService(config_dir=cfg_dir)
    state = WorkspaceState()
    state.cut_view.source_path = src_file
    state.cut_view.selected_formats = [AudioOutputFormat.FLAC, AudioOutputFormat.MP3]
    ws.save(state)

    # Launch MainWindow with this configuration
    win = MainWindow(config_dir=cfg_dir)
    try:
        active_formats = win.cut_view._get_selected_formats()
        expected = [AudioOutputFormat.FLAC, AudioOutputFormat.MP3]
        assert active_formats == expected, f"Expected {expected}, but got {active_formats}"
    finally:
        win.close()


def test_the_mp3_and_aac_settings_of_the_cut_tab_are_saved(tmp_path: Path) -> None:
    """The MP3 and AAC settings of the cut tab are saved.

    Earlier: MainWindow._collect_current_state does not collect MP3Config and AACConfig."""
    cfg_dir = tmp_path / "cfg"
    win = MainWindow(config_dir=cfg_dir)
    try:
        # User configures MP3 to 320 kbps and VBR
        idx_320 = win.cut_view.combo_mp3_bitrate.findData(320)
        win.cut_view.combo_mp3_bitrate.setCurrentIndex(idx_320)
        win.cut_view.chk_mp3_vbr.setChecked(True)

        # Collect state
        collected = win._collect_current_state()

        assert collected.cut_view.mp3_config.bitrate_kbps == 320, (
            f"Expected 320 kbps, but got {collected.cut_view.mp3_config.bitrate_kbps}"
        )
        assert collected.cut_view.mp3_config.vbr is True, (
            f"Expected VBR=True, but got {collected.cut_view.mp3_config.vbr}"
        )
    finally:
        win.close()


def test_the_pasted_ranges_of_the_cut_tab_are_saved(tmp_path: Path) -> None:
    """The pasted ranges of the cut tab are saved.

    Earlier: MainWindow._collect_current_state hardcodes ranges_text='', dropping work in progress."""
    cfg_dir = tmp_path / "cfg"
    win = MainWindow(config_dir=cfg_dir)
    try:
        win.cut_view.txt_start_time.setText("00:05:00")
        win.cut_view.txt_end_time.setText("00:10:00")
        win.cut_view.txt_label.setText("Interview Part 1")

        collected = win._collect_current_state()

        # Check if working inputs or ranges are preserved
        assert "Interview Part 1" in collected.cut_view.ranges_text, (
            f"Expected 'Interview Part 1' in ranges_text, but got {collected.cut_view.ranges_text!r}"
        )
    finally:
        win.close()


# ============================================================================
# G2: RESILIENCE TO CORRUPTED CONFIGURATION FILES
# ============================================================================


def test_unknown_keys_in_the_workspace_file_are_ignored(tmp_path: Path) -> None:
    """Workspace safely ignores unknown or future schema keys."""
    ws = WorkspaceService(config_dir=tmp_path)
    raw_data = {
        "version": 999,
        "future_feature_flag": True,
        "settings": {"language": "pl", "unknown_setting": "ignored"},
    }
    ws.workspace_file.write_text(json.dumps(raw_data), encoding="utf-8")

    state = ws.load()
    assert state.settings.language == "pl"


def test_a_second_damaged_file_does_not_overwrite_the_first_copy(tmp_path: Path) -> None:
    """A second damaged file does not overwrite the first copy.

    Earlier: _preserve_corrupted_file overwrites workspace.json.corrupted if it exists."""
    ws = WorkspaceService(config_dir=tmp_path)
    corrupted_dest = tmp_path / "workspace.json.corrupted"
    corrupted_dest.write_text("FIRST_CORRUPTION_DATA", encoding="utf-8")

    # Second corruption occurs
    ws.workspace_file.write_text("SECOND_CORRUPTION_DATA", encoding="utf-8")
    ws.load()

    # The original first corruption data was destroyed
    assert corrupted_dest.read_text("utf-8") == "FIRST_CORRUPTION_DATA", (
        f"Expected previous corrupted backup to be preserved, but it was overwritten by: {corrupted_dest.read_text('utf-8')}"
    )


# ============================================================================
# G3: ATOMICITY OF WRITES & STALE TEMP FILES
# ============================================================================


def test_temp_files_of_a_killed_session_are_removed_at_start(tmp_path: Path) -> None:
    """Temp files of a killed session are removed at start.

    Earlier: Stale .tmp_* files left by killed or crashed sessions are never cleaned up."""
    # Simulate abandoned temp files from a previously crashed session
    stale_ws = tmp_path / ".tmp_12345678_workspace.json"
    stale_ws.write_text('{"unfinished": true}', encoding="utf-8")
    stale_hist = tmp_path / ".tmp_87654321_history.json"
    stale_hist.write_text('[]', encoding="utf-8")

    # Start services (as during application launch)
    ws = WorkspaceService(config_dir=tmp_path)
    hs = HistoryService(config_dir=tmp_path)
    qm = QueueManager(config_dir=tmp_path, history_service=hs)

    # Stale files should have been detected and cleaned up on startup
    assert not stale_ws.exists(), "Stale .tmp_* workspace file was not cleaned up on startup"
    assert not stale_hist.exists(), "Stale .tmp_* history file was not cleaned up on startup"


# ============================================================================
# G5: SESSION AND RESTART BEHAVIOR
# ============================================================================

def test_the_queue_does_not_start_by_itself_at_start(tmp_path: Path) -> None:
    """Application does NOT automatically start queue tasks on launch."""
    qm = QueueManager(config_dir=tmp_path)
    task = TaskItem(
        task_id="t1",
        task_type=TaskType.CUT,
        source_description="src",
        target_description="out",
        status=TaskStatus.PENDING,
    )
    qm.add_task(task, run_now=False)

    # Re-initialize QueueManager as if starting application
    qm2 = QueueManager(config_dir=tmp_path)
    assert not qm2.is_running
    assert qm2.get_task("t1").status == TaskStatus.PENDING


def test_files_removed_since_the_last_session_stay_on_the_merge_list(tmp_path: Path) -> None:
    """Files removed since the last session stay on the merge list.

    Earlier: Deleted merge source files are silently dropped without notification."""
    f1 = tmp_path / "exist1.wav"
    f2 = tmp_path / "exist2.wav"
    f3 = tmp_path / "deleted.wav"
    f1.write_bytes(b"data1")
    f2.write_bytes(b"data2")
    # f3 does NOT exist

    ws = WorkspaceService(config_dir=tmp_path)
    state = WorkspaceState()
    state.merge_view.file_paths = [f1, f2, f3]
    ws.save(state)

    win = MainWindow(config_dir=tmp_path)
    try:
        current_files = win.merge_view.get_files()
        # Ideal behavior: all files in session list are tracked, with missing ones flagged in UI
        assert len(current_files) == 3, (
            f"Expected 3 files retained in merge list (with missing ones flagged), but missing file was silently removed: {current_files}"
        )
    finally:
        win.close()


# ============================================================================
# G6: READ-ONLY APPDATA AND EXECUTION DIRECTORY ISOLATION
# ============================================================================

def test_a_data_folder_without_write_access_raises_on_save(tmp_path: Path) -> None:
    """Tests application response when config directory cannot be written to."""
    read_only_cfg = tmp_path / "ro_appdata"
    read_only_cfg.mkdir(parents=True, exist_ok=True)

    ws = WorkspaceService(config_dir=read_only_cfg)
    # Save initial state
    ws.save(WorkspaceState())

    # Make the workspace file read-only on disk
    ws.workspace_file.chmod(stat.S_IREAD)
    try:
        # Attempting to save should raise PermissionError or OSError
        with pytest.raises(OSError):
            ws.save(WorkspaceState())
    finally:
        # Restore write permissions for cleanup
        ws.workspace_file.chmod(stat.S_IWRITE | stat.S_IREAD)
