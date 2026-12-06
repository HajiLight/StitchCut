"""A piece of a lossy file turned into another format is the range of the whole decoded file.

Started at the range itself, the decoder had nothing before it: an MP3 rose from silence, an
Opus was too quiet for its first 100 ms, an AAC began up to a frame late (also from 0 s), and an
Ogg Vorbis began a few ms early where FFmpeg times its packets wrongly.
"""

from __future__ import annotations

from array import array
from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import AudioOutputConfig, AudioOutputFormat, CutMode, CutTaskConfig, TimeRange
from stitchcut.services.ffmpeg_builder import build_cut_command

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")

# A tone with clicks: the clicks make Vorbis switch between long and short blocks.
SIGNAL = "aevalsrc=0.3*sin(2*PI*997*t)+0.6*lt(mod(t\\,0.37)\\,0.0005):s=44100:d=6"

ENCODERS = {
    ".mp3": ["-c:a", "libmp3lame", "-b:a", "320k"],
    ".m4a": ["-c:a", "aac", "-b:a", "256k"],
    ".opus": ["-c:a", "libopus", "-b:a", "256k"],
    ".ogg": ["-c:a", "libvorbis", "-q:a", "8"],
}

STARTS = [0.0, 0.5, 1.0, 1.013, 1.8234, 2.3456, 2.9377, 3.0, 3.3333, 4.0101, 4.052]
LENGTH = 1.0


def decoded(*args: str) -> array:
    raw = subprocess.run(
        [FFMPEG, "-v", "error", *args, "-f", "s16le", "-c:a", "pcm_s16le", "-"],
        check=True, capture_output=True, timeout=60,
    ).stdout
    samples = array("h")
    samples.frombytes(raw)
    return samples


@pytest.fixture(scope="module")
def sources(tmp_path_factory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("lossy")
    made = {}
    for ext, codec in ENCODERS.items():
        path = folder / f"source{ext}"
        subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", SIGNAL, *codec, str(path)], check=True, timeout=120)
        made[ext] = path
    return made


@pytest.mark.parametrize("ext", list(ENCODERS))
def test_pieces_to_wav_are_the_samples_of_the_decoded_file(tmp_path, sources, ext):
    src = sources[ext]
    meta = probe_media_file(src)
    rate = meta.primary_audio.sample_rate
    whole = decoded("-i", str(src))
    wrong = []
    for start in STARTS:
        out = tmp_path / f"piece_{start}.wav"
        cmd = build_cut_command(
            CutTaskConfig(
                source_path=src,
                time_range=TimeRange(start, start + LENGTH),
                output_path=out,
                cut_mode=CutMode.AUDIO_EXTRACT,
                output_config=AudioOutputConfig(format=AudioOutputFormat.WAV),
            ),
            source_metadata=meta,
        )
        subprocess.run(cmd.args, check=True, capture_output=True, timeout=60)
        piece = decoded("-i", str(out))
        first, last = round(start * rate), round((start + LENGTH) * rate)
        expected = whole[first:last]
        differing = sum(1 for a, b in zip(piece, expected) if abs(a - b) > 1)
        if len(piece) != len(expected) or differing:
            wrong.append(f"{start} s: {len(piece) - len(expected):+d} samples, {differing} different")
    assert not wrong, f"{src.name}: " + "; ".join(wrong)
