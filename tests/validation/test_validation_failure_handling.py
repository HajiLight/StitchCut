"""Tests verifying diagnostic logging, failure file preservation, and user-facing error messages."""

from __future__ import annotations

import dataclasses
import logging
from pathlib import Path
import subprocess

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.core.models import MergeTaskConfig
from stitchcut.services.ffmpeg_builder import build_merge_command
from stitchcut.services.process_runner import FFmpegProcessRunner


def test_validation_failure_preserves_corrupted_file_and_emits_friendly_polish_message(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Validation failure preserves corrupted file and emits friendly Polish message.
    - Diagnostic logging contains exit code, timestamp, temp size, full ffmpeg command.
    - When validation fails, corrupted temp file is renamed to BLAD_WALIDACJI_* and preserved.
    - User message is in Polish, without raw sample count numbers, containing preserved location."""
    f1 = tmp_path / "part1.wav"
    f2 = tmp_path / "part2.wav"
    final_output = tmp_path / "merged_failed.wav"

    # Create 2 valid 1-second wav files (48000 Hz, stereo = 48000 samples each, total expected 96000)
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=f=440:r=48000:d=1", "-ac", "2", str(f1)], check=True, capture_output=True)
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=f=880:r=48000:d=1", "-ac", "2", str(f2)], check=True, capture_output=True)

    config = MergeTaskConfig(input_paths=(f1, f2), output_path=final_output)
    ffmpeg_cmd = build_merge_command(config, temp_dir=tmp_path)

    # We simulate a partial/corrupted output by writing only half the expected data to the output
    runner = FFmpegProcessRunner()
    failed_messages: list[str] = []
    runner.task_failed.connect(failed_messages.append)

    # Replace the execution with a script or run ffmpeg with an intentional truncation (-t 0.5)
    # to simulate FFmpeg exiting with code 0 but writing fewer samples (exactly like the screenshot)
    corrupted_args = list(ffmpeg_cmd.args)
    # Insert -t 0.5 before the output argument to force truncation
    corrupted_args.insert(-1, "-t")
    corrupted_args.insert(-1, "0.5")

    ffmpeg_cmd = dataclasses.replace(ffmpeg_cmd, args=corrupted_args)

    with caplog.at_level(logging.INFO):
        runner.start(ffmpeg_cmd, final_output)
        assert runner.wait_for_finished(10000), "Process timed out"
        QCoreApplication.processEvents()

    # 1. Check failure was emitted
    assert len(failed_messages) == 1, "task_failed must be emitted when validation fails"
    user_err = failed_messages[0]

    # 2. User message is in Polish and does NOT contain raw sample counts
    assert "Błąd walidacji" in user_err, f"Expected Polish validation prefix: {user_err}"
    assert ("niekompletny" in user_err or "różni się" in user_err), f"Expected understandable Polish description: {user_err}"
    assert "samples" not in user_err.lower(), f"User message must NOT contain raw 'samples' count: {user_err}"
    assert "delta" not in user_err.lower(), f"User message must NOT contain raw 'delta': {user_err}"

    # 3. Corrupted file is preserved with BLAD_WALIDACJI_*
    preserved_files = list(tmp_path.glob("BLAD_WALIDACJI_*"))
    assert len(preserved_files) == 1, f"Expected 1 preserved corrupted file, found: {preserved_files}"
    preserved_file = preserved_files[0]
    assert preserved_file.exists() and preserved_file.stat().st_size > 0
    assert preserved_file.name in user_err, f"User error must mention preserved file location: {user_err}"

    # Verify no .tmp_* leftover files exist
    assert len(list(tmp_path.glob(".tmp_*"))) == 0

    # 4. Log contents
    log_text = caplog.text
    assert "Exit code: 0" in log_text, "Exit code must be logged"
    assert "Starting output validation" in log_text, "Validation start must be logged"
    assert "Temporary file size:" in log_text, "Temp file size must be logged"
    assert "Full FFmpeg command:" in log_text, "Full command must be logged"
