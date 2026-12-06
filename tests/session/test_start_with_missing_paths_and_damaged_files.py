"""Starting with missing paths and damaged files."""

from __future__ import annotations

from pathlib import Path

from stitchcut.core.models import (
    TaskStatus,
    TaskType,
)
from stitchcut.services.history_service import HistoryEntry, HistoryService
from stitchcut.services.workspace import (
    AppSettings,
    CutViewState,
    MergeViewState,
    RecentFiles,
    WorkspaceService,
    WorkspaceState,
)
from stitchcut.ui.main_window import MainWindow


def test_the_program_starts_with_missing_paths_in_its_files(tmp_path: Path):
    """Application launches cleanly when workspace and history contain ghost/unicode paths."""
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()

    ws = WorkspaceService(config_dir=cfg_dir)
    ws.save(
        WorkspaceState(
            merge_view=MergeViewState(
                file_paths=[
                    tmp_path / "ghost_file_1.wav",
                    tmp_path / "\u65e5\u672c\u8a9e_\u0635\u0648\u062a_\U0001f3b5.wav",
                ],
                output_dir=tmp_path / "missing_folder",
            ),
            cut_view=CutViewState(
                source_path=tmp_path / "deleted_source.wav",
                output_dir=tmp_path / "missing_cut_folder",
            ),
            settings=AppSettings(
                custom_ffmpeg_path=tmp_path / "missing_ffmpeg.exe",
                custom_ffprobe_path=tmp_path / "missing_ffprobe.exe",
            ),
            recent=RecentFiles(
                recent_sources=[tmp_path / "old_deleted.wav"]
            ),
        )
    )

    hs = HistoryService(config_dir=cfg_dir)
    hs.add_entry(
        HistoryEntry(
            id="hist-1",
            timestamp="2026-10-28T12:00:00",
            task_type=TaskType.MERGE,
            input_paths=[tmp_path / "deleted1.wav"],
            output_path=tmp_path / "deleted_out.wav",
            output_format="wav",
            status=TaskStatus.COMPLETED,
            execution_time_sec=1.0,
            command=["ffmpeg", "-i", "deleted1.wav"],
        )
    )

    win = MainWindow(config_dir=cfg_dir)
    assert win.tabs.count() == 5
    assert win.merge_view.table_files.rowCount() == 0  # Missing files safely filtered
    assert win.history_view.table_history.rowCount() == 1  # History preserved
    win.close()


def test_the_program_starts_with_damaged_files_and_keeps_copies(tmp_path: Path):
    """Corrupted workspace and history JSON files are backed up and reset cleanly."""
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()

    (cfg_dir / "workspace.json").write_text("{ corrupt json truncated...", encoding="utf-8")
    (cfg_dir / "history.json").write_text("INVALID JSON NOT A DICT", encoding="utf-8")

    win = MainWindow(config_dir=cfg_dir)
    assert win.tabs.count() == 5
    assert (cfg_dir / "workspace.json.corrupted").is_file()
    assert (cfg_dir / "history.json.corrupted").is_file()
    win.close()
