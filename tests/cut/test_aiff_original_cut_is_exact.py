"""An AIFF cut with "Original" is exact to the sample, like a WAV (it was copied in packets of 1024)."""

from __future__ import annotations

import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import AudioOutputConfig, AudioOutputFormat, CutMode, CutTaskConfig, TimeRange
from stitchcut.services.audio_validator import validate_cut_result
from stitchcut.services.ffmpeg_builder import build_cut_command
from tests.cut.test_cuts_that_meet_join_into_the_source import RATE, SECONDS, numbered_wav, numbers_in

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")

RANGES = [(1.0, 2.0), (1.23456789, 3.98765432), (1.0, 1.0 + 2 / RATE), (0.333333, None)]


@pytest.mark.parametrize("codec", ["pcm_s16be", "pcm_s24be"])
@pytest.mark.parametrize("ext", [".aiff", ".aif"])
def test_original_aiff_cut_has_the_samples_of_its_range(tmp_path, codec, ext):
    src = tmp_path / f"numbered{ext}"
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-i", str(numbered_wav(tmp_path / "n.wav")), "-c:a", codec, str(src)],
        check=True, timeout=60,
    )
    meta = probe_media_file(src)
    for i, (start, end) in enumerate(RANGES):
        out = tmp_path / f"piece{i}{ext}"
        time_range = TimeRange(start, end) if end is not None else TimeRange(start, is_to_end=True)
        cmd = build_cut_command(
            CutTaskConfig(
                source_path=src,
                time_range=time_range,
                output_path=out,
                cut_mode=CutMode.ORIGINAL,
                output_config=AudioOutputConfig(format=AudioOutputFormat.ORIGINAL),
            ),
            source_metadata=meta,
        )
        subprocess.run(cmd.args, check=True, capture_output=True, timeout=60)
        first = round(start * RATE)
        last = round(end * RATE) if end is not None else RATE * SECONDS
        assert numbers_in(out) == list(range(first, last)), f"{start}-{end}"
        assert probe_media_file(out).primary_audio.codec_name == codec
        result = validate_cut_result(
            out, src, cmd.cut_start_seconds, expected_duration=cmd.expected_duration,
            stream_copied=cmd.stream_copied, ffmpeg_bin=FFMPEG, language="en",
        )
        assert result.is_valid, result.error_message
