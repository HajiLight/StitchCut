"""Real cuts to the end of a file and of the sound of a video."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import pytest

from stitchcut.core.audio_metadata import (
    probe_media_file,
)
from stitchcut.core.models import (
    AudioOutputConfig,
    AudioOutputFormat,
    CutMode,
    CutTaskConfig,
    MP3Config,
    TimeRange,
)
from stitchcut.services.ffmpeg_builder import build_cut_command
from tests.merge.test_real_merges_flac_mp3_and_mp4 import (
    _execute_runner,
    _ffprobe_json,
)

AudioFactory = Callable[..., Path]


class TestRealMediaFfprobeConcatAndCut:
    """End-to-end integration tests creating real audio/video files and validating headers with ffprobe."""

    def test_cut_to_end_has_no_duration_t_flag(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """When slicing to the end of file (is_to_end=True), FFmpeg must NOT receive -t flag."""
        src = make_synthetic_audio("full_talk.wav", duration_sec=10.0)
        meta = probe_media_file(src)
        out = tmp_path / "tail.wav"

        tr = TimeRange(start_seconds=7.0, end_seconds=None, is_to_end=True)
        cmd = build_cut_command(
            CutTaskConfig(source_path=src, time_range=tr, output_path=out),
            source_metadata=meta,
        )
        # Even when source_metadata is provided, -t must NOT be added for is_to_end!
        assert "-t" not in cmd.args, f"Unexpected -t flag in cut to end command: {cmd.args}"

        cut = _execute_runner(cmd, out)
        probe = _ffprobe_json(cut)
        assert float(probe["format"]["duration"]) == pytest.approx(3.0, abs=0.1)

    def test_extract_audio_from_mp4_video_to_mp3_and_m4a(
        self, make_synthetic_audio: AudioFactory, tmp_path: Path
    ) -> None:
        """CutMode.AUDIO_EXTRACT must strip video (-vn) and transcode to specified format."""
        vid = make_synthetic_audio("wyklad_wideo.mp4", duration_sec=6.0)

        # 1. Extract to MP3
        out_mp3 = tmp_path / "audio.mp3"
        tr = TimeRange(start_seconds=1.0, end_seconds=4.0)
        mp3_cfg = MP3Config(bitrate_kbps=320, channels="stereo")
        cfg_mp3 = CutTaskConfig(
            source_path=vid,
            time_range=tr,
            output_path=out_mp3,
            cut_mode=CutMode.AUDIO_EXTRACT,
            output_config=AudioOutputConfig(format=AudioOutputFormat.MP3, mp3_config=mp3_cfg),
        )
        cmd_mp3 = build_cut_command(cfg_mp3)
        assert "-vn" in cmd_mp3.args
        assert "libmp3lame" in cmd_mp3.args
        res_mp3 = _execute_runner(cmd_mp3, out_mp3)
        probe_mp3 = _ffprobe_json(res_mp3)
        assert len(probe_mp3["streams"]) == 1
        assert probe_mp3["streams"][0]["codec_type"] == "audio"
        assert probe_mp3["streams"][0]["codec_name"] == "mp3"
