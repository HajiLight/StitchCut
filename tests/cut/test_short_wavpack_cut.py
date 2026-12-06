"""A WavPack cut of fewer than 128 samples works ("invalid block size" from FFmpeg before)."""

from __future__ import annotations

import pytest

from stitchcut.core.models import AudioOutputConfig, AudioOutputFormat, CutMode, CutTaskConfig, TimeRange
from stitchcut.services.audio_validator import validate_cut_result
from stitchcut.services.ffmpeg_builder import build_cut_command
from tests.cut.test_short_flac_cut_and_time_field import FFMPEG, RATE, samples_of, source

import subprocess

pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")


@pytest.mark.parametrize("count", [1, 2, 9, 100, 127, 128, 129, 500])
def test_few_samples_of_a_wavpack_are_cut_exactly(tmp_path, count):
    wv = source(tmp_path / "a.wv", "wavpack")
    out = tmp_path / "out.wv"
    start = 4410
    cmd = build_cut_command(
        CutTaskConfig(
            source_path=wv,
            time_range=TimeRange(start_seconds=start / RATE, end_seconds=(start + count) / RATE),
            output_path=out,
            cut_mode=CutMode.ORIGINAL,
            output_config=AudioOutputConfig(format=AudioOutputFormat.ORIGINAL),
        )
    )

    subprocess.run(cmd.args, check=True, capture_output=True, timeout=60)

    assert samples_of(out) == samples_of(wv)[start * 2 : (start + count) * 2]
    result = validate_cut_result(
        out, wv, cmd.cut_start_seconds, expected_duration=cmd.expected_duration,
        stream_copied=cmd.stream_copied, ffmpeg_bin=FFMPEG, language="en",
    )
    assert result.is_valid, result.error_message


def test_the_last_few_samples_of_a_wavpack_to_its_end(tmp_path):
    wv = source(tmp_path / "a.wv", "wavpack")
    out = tmp_path / "out.wv"
    cmd = build_cut_command(
        CutTaskConfig(
            source_path=wv,
            time_range=TimeRange(start_seconds=1 - 5 / RATE, is_to_end=True),
            output_path=out,
            cut_mode=CutMode.ORIGINAL,
        )
    )
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=60)
    assert samples_of(out) == samples_of(wv)[-10:]
