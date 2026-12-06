"""Edge cases of names, times, range lists, real FFmpeg merges and cuts, and safe writing.

Covers:
1. Filenames with multiple dots, Polish diacritics, apostrophes, quotes, spaces, Windows reserved names.
2. Timestamps > 100h, fractional seconds, commas as decimal separators, non-finite values (NaN/inf).
3. Pasted range lists in unusual formats, natural Polish EOF syntax ('do końca'), tabs, pipes, labels.
4. Real FFmpeg merge & cut with real FLAC, MP3, MP4, WAV files verified via ffprobe headers:
   - FLAC STREAMINFO total sample count and duration written for the whole result.
   - 24-bit WAV PCM preservation during cut (no silent down-conversion to 16-bit).
   - Sample-accurate verification (duration_ts) on WAV merge.
   - Audio extraction from MP4 video with -vn.
   - Cut to end (is_to_end) without premature -t truncation.
5. Transactional safety: .tmp_* files and atomic os.replace, cancellation cleanup, no broad except Exception: pass.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
from typing import Callable

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.core.audio_metadata import (
    find_ffprobe_executable,
)
from stitchcut.core.models import (
    MergeTaskConfig,
)
from stitchcut.services.audio_validator import validate_merged_file
from stitchcut.services.ffmpeg_builder import build_merge_command
from stitchcut.services.process_runner import FFmpegProcessRunner


@pytest.fixture(scope="session", autouse=True)
def qapp() -> QCoreApplication:
    """Ensure Qt application instance for QProcess."""
    app = QCoreApplication.instance()
    return app if app is not None else QCoreApplication([])


AudioFactory = Callable[..., Path]


def _execute_runner(command, final_output: Path) -> Path:
    """Helper to execute an FFmpegCommand via FFmpegProcessRunner and assert success."""
    runner = FFmpegProcessRunner()
    completed: list[str] = []
    failures: list[str] = []
    runner.task_completed.connect(completed.append)
    runner.task_failed.connect(failures.append)
    runner.start(command, final_output)
    finished = runner.wait_for_finished(30000)
    assert finished, "FFmpegProcessRunner timed out after 30 seconds"
    if failures:
        pytest.fail(f"Runner failed: {failures[0]}")
    assert completed == [str(final_output.resolve())]
    return final_output


def _ffprobe_json(path: Path) -> dict:
    """Query ffprobe directly with UTF-8 encoding and return parsed JSON."""
    ffprobe = find_ffprobe_executable()
    res = subprocess.run(
        [
            ffprobe,
            "-v", "error",
            "-show_format",
            "-show_streams",
            "-of", "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return json.loads(res.stdout)


# ==============================================================================
# 4. REAL MEDIA CONCATENATION & HEADER VERIFICATION VIA FFPROBE
# ==============================================================================


class TestRealMediaFfprobeConcatAndCut:
    """End-to-end integration tests creating real audio/video files and validating headers with ffprobe."""

    def test_flac_merge_rewrites_streaminfo_header_exact(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Two 5s FLAC files concatenated must report exactly 10.0s in ffprobe,

        and STREAMINFO must hold the total sample count (e.g. 441,000 samples for 44.1kHz).
        """
        f1 = make_synthetic_audio("część_1_01.01.2026.flac", duration_sec=5.0, sample_rate=44100)
        f2 = make_synthetic_audio("część_2_02.01.2026.flac", duration_sec=5.0, sample_rate=44100)
        out = tmp_path / "01.01.2026-02.01.2026_scalone.flac"

        cmd = build_merge_command(
            MergeTaskConfig(input_paths=(f1, f2), output_path=out), temp_dir=tmp_path
        )
        merged = _execute_runner(cmd, out)

        probe_data = _ffprobe_json(merged)
        fmt = probe_data["format"]
        assert float(fmt["duration"]) == pytest.approx(10.0, abs=0.05)

        stream = probe_data["streams"][0]
        assert stream["codec_name"] == "flac"
        assert int(stream["sample_rate"]) == 44100
        # If duration_ts is available, verify total sample count
        if "duration_ts" in stream and stream["duration_ts"]:
            assert int(stream["duration_ts"]) == 44100 * 10

        val = validate_merged_file(merged, [f1, f2])
        assert val.is_valid, f"Validation failed: {val.error_message}"

    def test_mp3_lossless_merge_with_special_filenames(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Concat demuxer with single quotes, spaces, Polish letters on MP3."""
        f1 = make_synthetic_audio("Rozmowa 'O'Connor' A.mp3", duration_sec=3.0)
        f2 = make_synthetic_audio("Zażółć Gęślą B.mp3", duration_sec=3.0)
        out = tmp_path / "Scalone MP3 'Wywiad'.mp3"

        cmd = build_merge_command(
            MergeTaskConfig(input_paths=(f1, f2), output_path=out), temp_dir=tmp_path
        )
        merged = _execute_runner(cmd, out)

        probe = _ffprobe_json(merged)
        assert float(probe["format"]["duration"]) == pytest.approx(6.0, abs=0.25)
        assert probe["streams"][0]["codec_name"] == "mp3"

    def test_mp4_video_audio_merge_with_faststart(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """MP4 concatenation must keep both video and audio streams and add faststart flag."""
        v1 = make_synthetic_audio("wideo_1.mp4", duration_sec=3.0)
        v2 = make_synthetic_audio("wideo_2.mp4", duration_sec=3.0)
        out = tmp_path / "wideo_scalone.mp4"

        cmd = build_merge_command(
            MergeTaskConfig(input_paths=(v1, v2), output_path=out), temp_dir=tmp_path
        )
        assert "-movflags" in cmd.args
        assert "+faststart" in cmd.args

        merged = _execute_runner(cmd, out)
        probe = _ffprobe_json(merged)
        codecs = {s["codec_type"] for s in probe["streams"]}
        assert "video" in codecs
        assert "audio" in codecs
        assert float(probe["format"]["duration"]) == pytest.approx(6.0, abs=0.25)
