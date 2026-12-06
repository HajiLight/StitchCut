"""A very short "Original" cut either has the samples of its range or does not pass as done.

A copy keeps the packets a range touches; a range inside one packet came out as that packet,
marked to be skipped whole: 0 samples, and the cut was "Completed".
"""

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


def original_cut(src, out, start, end):
    cmd = build_cut_command(
        CutTaskConfig(
            source_path=src,
            time_range=TimeRange(start, end),
            output_path=out,
            cut_mode=CutMode.ORIGINAL,
            output_config=AudioOutputConfig(format=AudioOutputFormat.ORIGINAL),
        ),
        source_metadata=probe_media_file(src),
    )
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=60)
    return cmd, validate_cut_result(
        out, src, cmd.cut_start_seconds, expected_duration=cmd.expected_duration,
        stream_copied=cmd.stream_copied, ffmpeg_bin=FFMPEG, language="en",
    )


@pytest.mark.parametrize("bits", [16, 24])
@pytest.mark.parametrize(
    "start, end",
    [(1.0001, 1.0003), (SECONDS - 0.0001, SECONDS), (1.0, 1.0 + 100 / RATE), (2.5, 2.5 + 4095 / RATE)],
)
def test_short_alac_cut_has_the_samples_of_its_range(tmp_path, bits, start, end):
    src = tmp_path / "numbered.m4a"
    fmt = ["-sample_fmt", "s32p"] if bits == 24 else []
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-i", str(numbered_wav(tmp_path / "n.wav")), "-c:a", "alac", *fmt, str(src)],
        check=True, timeout=60,
    )
    out = tmp_path / "piece.m4a"
    _, result = original_cut(src, out, start, end)
    first = (round(start * 1_000_000) * RATE + 500_000) // 1_000_000
    last = (round(end * 1_000_000) * RATE + 500_000) // 1_000_000
    assert numbers_in(out) == list(range(first, last))
    assert probe_media_file(out).primary_audio.codec_name == "alac"
    assert result.is_valid, result.error_message


def test_a_copy_without_sound_does_not_pass(tmp_path):
    src = tmp_path / "tone.m4a"
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate={RATE}:duration=4",
         "-c:a", "aac", str(src)],
        check=True, timeout=60,
    )
    out = tmp_path / "piece.m4a"
    # 9 samples inside one AAC packet: the copy keeps only that packet, skipped whole.
    cmd, result = original_cut(src, out, 1.0101, 1.0101 + 9 / RATE)
    assert cmd.stream_copied
    decoded = subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(out), "-f", "s16le", "-"], capture_output=True, timeout=60,
    ).stdout
    assert decoded == b"", "the copy has sound now; pick a range that gives none to test the check"
    assert not result.is_valid
    assert result.user_message.startswith("The output file contains no sound")


@pytest.mark.parametrize(("ext", "codec"), [(".ogg", "libvorbis"), (".opus", "libopus"), (".mp3", "libmp3lame")])
def test_a_copy_shorter_than_a_frame_says_why_it_does_not_pass(tmp_path, ext, codec):
    """9 samples of OGG, Opus or MP3 copied give a file no program can read; the message said
    "corrupted or cannot be played" instead of naming the range (redteam 3, F1)."""
    src = tmp_path / f"tone{ext}"
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
         "-c:a", codec, str(src)],
        check=True, timeout=60,
    )
    cmd, result = original_cut(src, tmp_path / f"piece{ext}", 1.0101, 1.0101 + 9 / 48000)
    assert cmd.stream_copied
    assert not result.is_valid
    assert result.user_message.startswith("The output file contains no sound: the range is shorter than a frame")


def test_a_damaged_short_cut_longer_than_a_frame_keeps_the_damage_message(tmp_path, monkeypatch):
    from stitchcut.services import audio_validator

    src = tmp_path / "tone.mp3"
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=4",
         "-c:a", "libmp3lame", str(src)],
        check=True, timeout=60,
    )
    broken = tmp_path / "piece.mp3"
    broken.write_bytes(b"\0" * 4000)
    result = audio_validator.validate_cut_length(broken, src, expected_duration=0.5, language="en")
    assert not result.is_valid
    assert "range is shorter than a frame" not in result.user_message
