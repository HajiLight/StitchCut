"""Unusual but legal user input: names, times, ranges and merges.

The tests check what the user gets, not implementation details.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
from typing import Callable

import pytest
from PySide6.QtCore import QCoreApplication

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.filename_utils import (
    ensure_media_extension,
    render_cut_filename_template,
)
from stitchcut.core.models import MergeTaskConfig, TimeRange
from stitchcut.services.ffmpeg_builder import FFmpegCommand, build_merge_command
from stitchcut.services.process_runner import FFmpegProcessRunner


@pytest.fixture(scope="session", autouse=True)
def qapp() -> QCoreApplication:
    """Provide the event-loop owner needed by QProcess."""
    app = QCoreApplication.instance()
    return app if app is not None else QCoreApplication([])


AudioFactory = Callable[..., Path]


def _run_with_runner(command: FFmpegCommand, final_output: Path) -> Path:
    """Run one FFmpegCommand and surface an asynchronous failure to pytest."""
    runner = FFmpegProcessRunner()
    completed: list[str] = []
    failures: list[str] = []
    runner.task_completed.connect(completed.append)
    runner.task_failed.connect(failures.append)
    runner.start(command, final_output)
    assert runner.wait_for_finished(30_000), "FFmpeg did not finish within 30 seconds"
    assert not failures, failures[0] if failures else ""
    assert completed == [str(final_output.resolve())]
    return final_output


def _ffprobe_duration(path: Path) -> float:
    """Read the container duration independently of StitchCut metadata parsing."""
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return float(result.stdout.strip())


def test_dotted_unicode_spaced_apostrophe_filename_is_preserved() -> None:
    """Dotted dates must remain intact with Polish characters and apostrophes."""
    name = "  01.01.2026-02.01.2026 Zażółć 'gęślą'  "
    assert ensure_media_extension(name, "FLAC") == "01.01.2026-02.01.2026 Zażółć 'gęślą'.flac"

    rendered = render_cut_filename_template(
        None,
        "źródło.01.01.2026.rozmowa.wav",
        7,
        TimeRange(378_000.5, 378_001.75, label="O'Connor i Łódź"),
        ".wav",
    )
    assert rendered == "źródło.01.01.2026.rozmowa_105h00m00.500s-105h00m01.750s_O'Connor_i_Łódź.wav"


@pytest.mark.parametrize("extension", [".flac", ".mp3", ".mp4"])
def test_merge_special_filenames_is_ffprobe_readable(
    make_synthetic_audio: AudioFactory, tmp_path: Path, extension: str
) -> None:
    """Concat quoting must survive spaces, apostrophes, Unicode, and dotted names."""
    first = make_synthetic_audio(f"01.01.2026 Zażółć O'Connor A{extension}", duration_sec=2.0)
    second = make_synthetic_audio(f"02.01.2026 Łódź B z odstępem{extension}", duration_sec=2.0)
    output = tmp_path / f"scalone 01.01.2026-02.01.2026 O'Connor{extension}"

    command = build_merge_command(
        MergeTaskConfig(input_paths=(first, second), output_path=output), temp_dir=tmp_path
    )
    merged = _run_with_runner(command, output)

    assert _ffprobe_duration(merged) == pytest.approx(4.0, abs=0.15)
    metadata = probe_media_file(merged)
    assert metadata.has_audio
    if extension == ".mp4":
        assert metadata.has_video

