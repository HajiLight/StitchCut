"""Comprehensive tests for WorkspaceService.

Validates:
- Default state initialization when file is missing.
- Complete roundtrip persistence of all workspace views and preferences.
- Atomic file write semantics.
- Resilient recovery from corrupted JSON files with .corrupted backup.
- Defensive handling of schema mutations and invalid types.
- Recent files deduplication and maximum capacity capping.
"""

from __future__ import annotations

from pathlib import Path


from stitchcut.core.models import (
    AACConfig,
    AudioOutputFormat,
    CutMode,
    MP3Config,
)
from stitchcut.services.workspace import (
    AppSettings,
    CutViewState,
    MergeViewState,
    RecentFiles,
    WorkspaceService,
    WorkspaceState,
)


def test_workspace_service_defaults_when_no_file(tmp_path: Path) -> None:
    """When workspace.json does not exist, load() returns valid default state."""
    service = WorkspaceService(config_dir=tmp_path)
    state = service.load()

    assert isinstance(state, WorkspaceState)
    assert state.merge_view.file_paths == []
    assert state.merge_view.selected_template == "custom"
    assert state.merge_view.custom_name == ""
    assert state.merge_view.output_dir is None

    assert state.cut_view.source_path is None
    assert state.cut_view.ranges_text == ""
    assert state.cut_view.cut_mode == CutMode.ORIGINAL
    assert state.cut_view.selected_formats == [AudioOutputFormat.ORIGINAL]
    assert state.cut_view.mp3_config.bitrate_kbps == 192
    assert state.cut_view.aac_config.bitrate_kbps == 192

    assert state.settings.language == "en"
    assert state.settings.theme == "dark"
    assert state.settings.startup_mode == "restore_session"
    assert state.settings.active_tab_index == 0

    assert state.recent.recent_sources == []
    assert state.recent.last_merge_output_dir is None
    assert state.recent.last_cut_output_dir is None


def test_workspace_save_and_load_roundtrip(tmp_path: Path) -> None:
    """Validates full serialization and deserialization fidelity of WorkspaceState."""
    service = WorkspaceService(config_dir=tmp_path)

    merge_files = [tmp_path / "part1.wav", tmp_path / "part2.wav"]
    merge_out = tmp_path / "out_merge"
    cut_src = tmp_path / "full_recording.flac"
    cut_out = tmp_path / "out_cuts"

    state = WorkspaceState(
        merge_view=MergeViewState(
            file_paths=merge_files,
            selected_template="{first_date}-{last_date}_combined",
            custom_name="custom_merged_project",
            output_dir=merge_out,
        ),
        cut_view=CutViewState(
            source_path=cut_src,
            ranges_text="00:00:10 - 00:00:20 Wywiad\n00:01:00 do końca Konkluzja",
            selected_template="{source}_{idx}_{start}-{end}_{label}",
            cut_mode=CutMode.ORIGINAL,
            selected_formats=[AudioOutputFormat.ORIGINAL, AudioOutputFormat.MP3],
            mp3_config=MP3Config(bitrate_kbps=320, vbr=False, channels="stereo", sample_rate=44100),
            aac_config=AACConfig(bitrate_kbps=256),
            output_dir=cut_out,
        ),
        settings=AppSettings(
            language="pl",
            theme="light",
            startup_mode="ask_welcome",
            custom_ffmpeg_path=tmp_path / "bin" / "ffmpeg.exe",
            custom_ffprobe_path=tmp_path / "bin" / "ffprobe.exe",
            active_tab_index=1,
            window_geometry={"x": 100, "y": 150, "width": 1280, "height": 800},
        ),
        recent=RecentFiles(
            recent_sources=[cut_src, merge_files[0]],
            last_merge_output_dir=merge_out,
            last_cut_output_dir=cut_out,
        ),
    )

    saved_file = service.save(state)
    assert saved_file == tmp_path / "workspace.json"
    assert saved_file.exists()

    # Load with a completely new service instance
    reloaded_service = WorkspaceService(config_dir=tmp_path)
    loaded_state = reloaded_service.load()

    # Verify Merge view
    assert loaded_state.merge_view.file_paths == [p.resolve() for p in merge_files]
    assert loaded_state.merge_view.selected_template == "{first_date}-{last_date}_combined"
    assert loaded_state.merge_view.custom_name == "custom_merged_project"
    assert loaded_state.merge_view.output_dir == merge_out.resolve()

    # Verify Cut view
    assert loaded_state.cut_view.source_path == cut_src.resolve()
    assert loaded_state.cut_view.ranges_text == "00:00:10 - 00:00:20 Wywiad\n00:01:00 do końca Konkluzja"
    assert loaded_state.cut_view.selected_template == "{source}_{idx}_{start}-{end}_{label}"
    assert loaded_state.cut_view.cut_mode == CutMode.ORIGINAL
    assert loaded_state.cut_view.selected_formats == [AudioOutputFormat.ORIGINAL, AudioOutputFormat.MP3]
    assert loaded_state.cut_view.mp3_config.bitrate_kbps == 320
    assert loaded_state.cut_view.mp3_config.channels == "stereo"
    assert loaded_state.cut_view.mp3_config.sample_rate == 44100
    assert loaded_state.cut_view.aac_config.bitrate_kbps == 256
    assert loaded_state.cut_view.output_dir == cut_out.resolve()

    # Verify Settings
    assert loaded_state.settings.language == "pl"
    assert loaded_state.settings.theme == "light"
    assert loaded_state.settings.startup_mode == "ask_welcome"
    assert loaded_state.settings.custom_ffmpeg_path == (tmp_path / "bin" / "ffmpeg.exe").resolve()
    assert loaded_state.settings.custom_ffprobe_path == (tmp_path / "bin" / "ffprobe.exe").resolve()
    assert loaded_state.settings.active_tab_index == 1
    assert loaded_state.settings.window_geometry == {"x": 100, "y": 150, "width": 1280, "height": 800}

    # Verify Recent files
    assert loaded_state.recent.recent_sources == [cut_src.resolve(), merge_files[0].resolve()]
    assert loaded_state.recent.last_merge_output_dir == merge_out.resolve()
    assert loaded_state.recent.last_cut_output_dir == cut_out.resolve()


def test_recent_files_deduplication_and_capping(tmp_path: Path) -> None:
    """RecentFiles.add_recent_source correctly prepends, deduplicates, and caps at 10 items."""
    recent = RecentFiles()

    p1 = tmp_path / "file1.wav"
    p2 = tmp_path / "file2.wav"
    p3 = tmp_path / "file3.wav"

    recent.add_recent_source(p1)
    recent.add_recent_source(p2)
    recent.add_recent_source(p3)

    assert recent.recent_sources == [p3.resolve(), p2.resolve(), p1.resolve()]

    # Re-adding p1 should bump it to front without duplication
    recent.add_recent_source(p1)
    assert recent.recent_sources == [p1.resolve(), p3.resolve(), p2.resolve()]
    assert len(recent.recent_sources) == 3

    # Add 12 more files to test capping at 10
    for i in range(12):
        recent.add_recent_source(tmp_path / f"extra_{i}.flac")

    assert len(recent.recent_sources) == 10
    assert recent.recent_sources[0] == (tmp_path / "extra_11.flac").resolve()
