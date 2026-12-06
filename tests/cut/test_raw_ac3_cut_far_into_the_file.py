"""A cut minutes into a raw AC-3 file at 44.1 kHz starts at its range, copied or converted.

FFmpeg times such a file in 1/90 000 s, 3134 instead of 3134.69 ticks a frame, so its packet
times run 0.22 ms a second behind the sound: a cut at 200 s began 44 ms (more than a frame) late.
"""

from __future__ import annotations

from array import array
from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import AudioOutputConfig, AudioOutputFormat, CutMode, CutTaskConfig, TimeRange
from stitchcut.services.audio_validator import validate_cut_result
from stitchcut.services.ffmpeg_builder import build_cut_command

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")

RATE = 44100
FRAME = 1536
START = 200.0
LENGTH = 3.0


def decoded(path: Path) -> array:
    raw = subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(path), "-f", "s16le", "-ac", "1", "-c:a", "pcm_s16le", "-"],
        check=True, capture_output=True, timeout=120,
    ).stdout
    samples = array("h")
    samples.frombytes(raw)
    return samples


@pytest.fixture(scope="module")
def ac3(tmp_path_factory) -> Path:
    path = tmp_path_factory.mktemp("ac3") / "long.ac3"
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"aevalsrc=0.3*sin(2*PI*(200*t+0.9*t*t)):s={RATE}:d=240",
         "-c:a", "ac3", "-b:a", "32k", str(path)],
        check=True, timeout=120,
    )
    return path


def cut(src: Path, out: Path, fmt: AudioOutputFormat):
    meta = probe_media_file(src)
    cmd = build_cut_command(
        CutTaskConfig(
            source_path=src,
            time_range=TimeRange(START, START + LENGTH),
            output_path=out,
            cut_mode=CutMode.ORIGINAL,
            output_config=AudioOutputConfig(format=fmt),
        ),
        source_metadata=meta,
    )
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    return cmd


def place_in(whole: array, piece: array, near: int, search: int, at: int = 8192, window: int = 2048) -> int:
    """Offset of ``piece`` from sample ``near`` of ``whole`` where its samples fit best."""
    best = None
    for k in range(-search, search + 1):
        err = 0
        for i in range(0, window, 16):
            d = piece[at + i] - whole[near + k + at + i]
            err += d * d
            if best is not None and err >= best[1]:
                break
        if best is None or err < best[1]:
            best = (k, err)
    return best[0]


def test_converted_cut_is_the_range_of_the_decoded_file(tmp_path, ac3):
    out = tmp_path / "piece.wav"
    cut(ac3, out, AudioOutputFormat.WAV)
    whole = decoded(ac3)
    first = round(START * RATE)
    assert decoded(out) == whole[first:first + round(LENGTH * RATE)]


def test_copied_cut_starts_in_the_frame_of_the_range(tmp_path, ac3):
    out = tmp_path / "piece.ac3"
    cmd = cut(ac3, out, AudioOutputFormat.ORIGINAL)
    assert cmd.stream_copied
    offset = place_in(decoded(ac3), decoded(out), round(START * RATE), search=4 * FRAME)
    # A copy starts on the frame the range begins in: up to one frame before it, never after.
    assert -FRAME <= offset <= 0, f"copied cut starts {offset / RATE * 1000:.1f} ms from its range"
    result = validate_cut_result(
        out, ac3, cmd.cut_start_seconds, expected_duration=cmd.expected_duration,
        stream_copied=True, ffmpeg_bin=FFMPEG, language="en",
    )
    assert result.is_valid, result.error_message
