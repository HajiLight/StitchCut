"""Ranges where one ends and the next begins give pieces that join into the source, sample for sample."""

from __future__ import annotations

from array import array
from pathlib import Path
import shutil
import subprocess
import wave

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import AudioOutputConfig, AudioOutputFormat, CutMode, CutTaskConfig, TimeRange
from stitchcut.services.ffmpeg_builder import build_cut_command

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")

RATE = 44100
SECONDS = 4


def numbered_wav(path: Path) -> Path:
    """Stereo 16 bit, every sample tells its own number: left n mod 65536, right n div 65536."""
    samples = array("h")
    for n in range(RATE * SECONDS):
        samples.append(n % 65536 - 32768)
        samples.append(n // 65536)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(samples.tobytes())
    return path


def numbers_in(path: Path) -> list[int]:
    raw = subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(path), "-f", "s16le", "-c:a", "pcm_s16le", "-"],
        check=True, capture_output=True, timeout=60,
    ).stdout
    a = array("h")
    a.frombytes(raw)
    return [(a[i] + 32768) + 65536 * a[i + 1] for i in range(0, len(a), 2)]


def source(tmp_path: Path, ext: str) -> Path:
    wav = numbered_wav(tmp_path / "numbered.wav")
    if ext == ".wav":
        return wav
    out = tmp_path / f"numbered{ext}"
    codec = {".flac": "flac", ".wv": "wavpack"}[ext]
    subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(wav), "-c:a", codec, str(out)], check=True, timeout=60)
    return out


# Ends that are not on a sample at 44.1 kHz: rounded one by one, a length of ``end - start``
# ended some pieces a sample early (a gap) and others a sample late (a repeated sample).
BOUNDARIES = [
    [0.0, 1.333, 2.667, 3.001, None],
    [0.0, 1.006, 2.504, 3.517, None],
]


@pytest.mark.parametrize("boundaries", BOUNDARIES, ids=["gap", "repeat"])
@pytest.mark.parametrize("fmt", [AudioOutputFormat.ORIGINAL, AudioOutputFormat.WAV], ids=["original", "wav"])
@pytest.mark.parametrize("ext", [".wav", ".flac", ".wv"])
def test_pieces_of_ranges_that_meet_are_the_source(tmp_path, ext, fmt, boundaries):
    src = source(tmp_path, ext)
    meta = probe_media_file(src)
    out_ext = ext if fmt == AudioOutputFormat.ORIGINAL else ".wav"
    joined: list[int] = []
    for i, (start, end) in enumerate(zip(boundaries, boundaries[1:])):
        out = tmp_path / f"piece{i}{out_ext}"
        time_range = TimeRange(start, end) if end is not None else TimeRange(start, is_to_end=True)
        cmd = build_cut_command(
            CutTaskConfig(
                source_path=src,
                time_range=time_range,
                output_path=out,
                cut_mode=CutMode.ORIGINAL,
                output_config=AudioOutputConfig(format=fmt),
            ),
            source_metadata=meta,
        )
        subprocess.run(cmd.args, check=True, capture_output=True, timeout=60)
        piece = numbers_in(out)
        first = (round(start * 1_000_000) * RATE + 500_000) // 1_000_000
        assert piece[:1] == [first], f"piece {i} ({start}-{end}) starts at {piece[:1]}, not {first}"
        joined.extend(piece)

    assert len(joined) == RATE * SECONDS
    assert joined == list(range(RATE * SECONDS))
