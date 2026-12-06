"""Saving the result: a taken name, a locked file and an output folder without write access."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from stitchcut.core.models import (
    MergeTaskConfig,
    TimeRange,
)
from stitchcut.services.process_runner import FFmpegProcessRunner


def test_a_file_appearing_under_the_result_name_is_not_overwritten(tmp_path: Path, make_content_marked_audio, monkeypatch: pytest.MonkeyPatch):
    """A file appearing under the result name is not overwritten.

    Earlier: Race condition between collision check and atomic rename."""
    inputs = make_content_marked_audio([440, 880], durations=1.0, ext=".wav")
    final_output = tmp_path / "important_user_recording.wav"

    config = MergeTaskConfig(
        input_paths=tuple(inputs),
        output_path=final_output,
    )
    from stitchcut.services.ffmpeg_builder import build_merge_command
    cmd = build_merge_command(config, temp_dir=tmp_path)

    runner = FFmpegProcessRunner()

    import stitchcut.services.process_runner as pr_module
    orig_resolve = pr_module.resolve_filename_collision

    def race_injecting_resolve(target_path: Path) -> Path:
        resolved = orig_resolve(target_path)
        # Simulate race: right after collision check deemed destination free,
        # another process/user writes critical data to that exact location!
        resolved.write_bytes(b"CRITICAL_USER_FILE_CONTENT_DO_NOT_OVERWRITE")
        return resolved

    monkeypatch.setattr(pr_module, "resolve_filename_collision", race_injecting_resolve)

    runner.start(cmd, final_output)
    runner.wait_for_finished(15000)

    # Read content of final_output
    file_bytes = final_output.read_bytes()
    # If os.replace silently overwritten the user file, the critical content is lost!
    assert file_bytes == b"CRITICAL_USER_FILE_CONTENT_DO_NOT_OVERWRITE", (
        "os.replace() silently overwrote user file created during TOCTOU collision check window!"
    )


def test_an_existing_file_makes_the_result_get_the_next_name(tmp_path: Path, make_content_marked_audio):
    """When file exists before runner starts, collision resolution creates _2."""
    existing = tmp_path / "output.wav"
    existing.write_bytes(b"pre_existing_data")

    inputs = make_content_marked_audio([440, 880], durations=1.0, ext=".wav")
    config = MergeTaskConfig(input_paths=tuple(inputs), output_path=existing)
    from stitchcut.services.ffmpeg_builder import build_merge_command
    cmd = build_merge_command(config, temp_dir=tmp_path)

    runner = FFmpegProcessRunner()
    completed_path: list[str] = []
    runner.task_completed.connect(completed_path.append)

    runner.start(cmd, existing)
    runner.wait_for_finished(15000)

    assert len(completed_path) == 1
    assert completed_path[0].endswith("output_2.wav")
    assert existing.read_bytes() == b"pre_existing_data", "Existing file was corrupted!"


def test_a_locked_destination_fails_the_task_and_leaves_no_temp_file(tmp_path: Path, make_custom_audio):
    """Target destination file is locked by another process during commit."""
    src = make_custom_audio("b9_source.wav", duration=1.0)
    out_target = tmp_path / "locked_output.wav"
    out_target.write_bytes(b"initial_bytes")

    runner = FFmpegProcessRunner()
    from stitchcut.services.ffmpeg_builder import CutTaskConfig, build_cut_command
    cfg = CutTaskConfig(
        source_path=src,
        time_range=TimeRange(0.0, 0.5),
        output_path=out_target,
    )
    cmd = build_cut_command(cfg)

    import stitchcut.services.process_runner as pr_module
    orig_replace = os.replace

    errors: list[str] = []
    runner.task_failed.connect(errors.append)

    def failing_replace(src_p, dst_p):
        raise PermissionError(f"[WinError 32] The process cannot access the file: '{dst_p}'")

    pr_module.os.replace = failing_replace
    try:
        runner.start(cmd, out_target)
        runner.wait_for_finished(30000)
    finally:
        pr_module.os.replace = orig_replace

    assert len(errors) == 1, "Expected task_failed when destination is locked"
    assert "failed to commit" in errors[0].lower()
    assert len(list(tmp_path.glob(".tmp_*"))) == 0


def test_an_unwritable_output_folder_fails_the_task_and_leaves_no_temp_file(tmp_path: Path, fake_ffmpeg_factory):
    """Output directory is unwriteable or fails to write."""
    fake_ffmpeg = fake_ffmpeg_factory("code_nonzero_partial")
    out = tmp_path / "read_only_dir" / "out.wav"

    runner = FFmpegProcessRunner()
    from stitchcut.services.ffmpeg_builder import FFmpegCommand
    cmd = FFmpegCommand(
        args=[str(fake_ffmpeg), "-i", "dummy", str(out)],
        expected_duration=1.0,
    )
    errors: list[str] = []
    runner.task_failed.connect(errors.append)

    runner.start(cmd, out)
    runner.wait_for_finished(30000)

    assert len(errors) == 1
    assert "failed with exit code 1" in errors[0]
    assert len(list(tmp_path.glob(".tmp_*"))) == 0
