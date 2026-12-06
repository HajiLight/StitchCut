"""Integration test for merging large audio files exceeding 2 GiB.

Technical note on RF64 vs 2 GiB vs 4 GiB:
- Standard RIFF WAV format uses 32-bit unsigned integers for chunk sizes, meaning
  the absolute physical limit of standard WAV files is 4 GiB (4,294,967,295 bytes).
- RF64 (ITU-R BS.2074 / EBU Tech 3306) replaces the 32-bit RIFF chunks with 64-bit sizes
  when output exceeds 4 GiB. Passing `-rf64 auto` to FFmpeg ensures automatic RF64
  promotion when output exceeds 4 GiB while retaining standard RIFF WAV headers below 4 GiB.
- The 2 GiB (2,147,483,648 bytes) threshold tests 32-bit SIGNED integer limits (preventing
  signed overflow in seek offsets, byte counters, and UI progress/metadata calculations).

This test writes >2 GiB to disk, so it is marked `@pytest.mark.slow` and excluded
from standard test runs.
"""

from __future__ import annotations

import logging
from pathlib import Path
import subprocess

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.core.models import MergeTaskConfig
from stitchcut.services.audio_validator import validate_merged_file
from stitchcut.services.ffmpeg_builder import build_merge_command
from stitchcut.services.process_runner import FFmpegProcessRunner

logger = logging.getLogger(__name__)


@pytest.mark.slow
def test_merge_large_wav_output_exceeding_2gib(tmp_path: Path) -> None:
    """Stress test: Merging files resulting in > 2 GiB output to test 32-bit signed overflow."""
    f1 = tmp_path / "part1_large.wav"
    f2 = tmp_path / "part2_large.wav"
    final_output = tmp_path / "merged_over_2gib.wav"

    # 48000 Hz, stereo, 16-bit PCM = 192,000 bytes per second.
    # 5800 seconds per file = 1,113,600,000 bytes (~1.037 GiB).
    # Combined expected duration: 11,600 seconds (~2.075 GiB).
    # Expected samples per file: 5800 * 48000 = 278,400,000 samples.
    # Total expected samples: 556,800,000 samples.
    dur_sec = 5800
    expected_samples_per_file = dur_sec * 48000
    total_expected_samples = expected_samples_per_file * 2

    try:
        # 1. Stream-generate two files rapidly via lavfi anullsrc
        for target_file in (f1, f2):
            cmd_gen = [
                "ffmpeg", "-y",
                "-f", "lavfi",
                "-i", "anullsrc=r=48000:cl=stereo",
                "-t", str(dur_sec),
                "-c:a", "pcm_s16le",
                "-rf64", "auto",
                str(target_file),
            ]
            res = subprocess.run(cmd_gen, capture_output=True)
            assert res.returncode == 0, f"Failed generating test file: {res.stderr.decode('utf-8', errors='replace')}"
            assert target_file.exists() and target_file.stat().st_size > 1024 * 1024 * 1024

        # 2. Build merge command
        config = MergeTaskConfig(
            input_paths=(f1, f2),
            output_path=final_output,
            target_format="wav",
        )
        ffmpeg_cmd = build_merge_command(config, temp_dir=tmp_path)
        assert "-rf64" in ffmpeg_cmd.args
        assert "auto" in ffmpeg_cmd.args

        # 3. Execute through FFmpegProcessRunner
        runner = FFmpegProcessRunner()
        completed_paths: list[str] = []
        failed_errors: list[str] = []

        runner.task_completed.connect(completed_paths.append)
        runner.task_failed.connect(failed_errors.append)

        runner.start(ffmpeg_cmd, final_output)
        is_finished = runner.wait_for_finished(60000)
        assert is_finished, "Process runner timed out merging 2 GiB file"
        QCoreApplication.processEvents()

        # 4. Verify completion and no failure
        assert not failed_errors, f"Process runner failed: {failed_errors}"
        assert len(completed_paths) == 1, "Expected task_completed to be emitted"
        committed_file = Path(completed_paths[0])
        assert committed_file.exists(), "Merged output file was not committed"

        # 5. Verify file size exceeds 2 GiB
        final_size = committed_file.stat().st_size
        two_gib = 2 * 1024 * 1024 * 1024
        assert final_size > two_gib, (
            f"Expected file size > 2 GiB ({two_gib} bytes), but got {final_size} bytes ({final_size / (1024**3):.2f} GiB)"
        )

        # 6. Verify sample count accuracy via validator
        val_res = validate_merged_file(committed_file, [f1, f2])
        assert val_res.is_valid, f"Validation failed on merged file > 2 GiB: {val_res.error_message}"
        assert val_res.sample_count == total_expected_samples, (
            f"Expected exact sample count {total_expected_samples}, got {val_res.sample_count}"
        )

        # 7. Verify no lingering temporary files
        leftover_tmps = list(tmp_path.glob(".tmp_*"))
        assert len(leftover_tmps) == 0, f"Found leftover .tmp_* files: {leftover_tmps}"

    finally:
        # Clean up large files immediately to free disk space
        for p in (f1, f2, final_output):
            if p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass
        for stray in tmp_path.glob("*.wav"):
            try:
                stray.unlink()
            except OSError:
                pass
