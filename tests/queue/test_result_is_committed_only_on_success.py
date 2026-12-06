"""The result is put in place only after success."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from stitchcut.core.models import (
    CutTaskConfig,
    TimeRange,
)
from stitchcut.services.ffmpeg_builder import build_cut_command
from tests.merge.test_real_merges_flac_mp3_and_mp4 import _execute_runner

AudioFactory = Callable[..., Path]


class TestTransactionalIntegrityAndCleanup:
    """The .tmp_* transactional output, atomic os.replace, and cleanup on cancellation."""


    def test_atomic_replacement_commits_file_only_on_success(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """Output file only appears under final path if FFmpeg succeeds and validation passes."""
        src = make_synthetic_audio("valid_src.wav", duration_sec=3.0)
        out = tmp_path / "committed_result.wav"

        tr = TimeRange(start_seconds=0.5, end_seconds=2.5)
        cmd = build_cut_command(CutTaskConfig(source_path=src, time_range=tr, output_path=out))
        res = _execute_runner(cmd, out)
        assert res.exists()
        assert res.stat().st_size > 0
        assert len(list(tmp_path.glob(".tmp_*"))) == 0
