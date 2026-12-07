"""The check of a cut from a WAV file reads the source from the cut on, not from its beginning.

Ten seconds from the end of a 200 GB WAV took 17 minutes to check: FFmpeg decoded everything
before them.  The check must stay exact to the sample, for every kind of WAV header.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import struct
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.wav_samples import open_wav_samples
from stitchcut.services import content_check
from stitchcut.services.content_check import compare_cut_samples

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")

START = 1.25


def make(path: Path, *args: str, channels: int = 2, rate: int = 44100) -> Path:
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"anoisesrc=d=3:r={rate}:a=0.4:s=7",
         "-ac", str(channels), *args, str(path)], check=True, timeout=120)
    return path


def cut(source: Path, out: Path, *args: str, first: int | None = None) -> Path:
    """One second from ``first`` on, counted in samples by a filter that does not seek."""
    first = round(START * probe_media_file(source).primary_audio.sample_rate) if first is None else first
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-i", str(source), "-af", f"atrim=start_sample={first}:end_sample={first + 20000}",
         *args, str(out)], check=True, timeout=120)
    return out


@pytest.fixture
def readers(monkeypatch):
    """The names of the files whose samples were read from the beginning."""
    read: list[str] = []
    real = content_check._Decoder.__init__

    def spy(self, ffmpeg_bin, meta, sample_format):
        read.append(meta.path.name)
        real(self, ffmpeg_bin, meta, sample_format)

    monkeypatch.setattr(content_check._Decoder, "__init__", spy)
    return read


def check(out: Path, source: Path, start: float = START):
    return compare_cut_samples(probe_media_file(out), probe_media_file(source), start, FFMPEG)


@pytest.mark.parametrize("codec, channels, extra, ext", [
    ("pcm_u8", 1, [], "wav"), ("pcm_s16le", 1, [], "wav"), ("pcm_s16le", 2, [], "wav"),
    ("pcm_s16le", 2, ["-rf64", "always"], "wav"), ("pcm_s16le", 16, [], "wav"), ("pcm_s24le", 2, [], "wav"),
    ("pcm_s24le", 6, [], "wav"), ("pcm_s32le", 2, [], "wav"), ("pcm_f32le", 2, [], "wav"), ("pcm_f64le", 1, [], "wav"),
    ("pcm_u8", 1, [], "flac"), ("pcm_s16le", 2, ["-rf64", "always"], "flac"), ("pcm_s24le", 6, [], "flac"),
])
def test_a_cut_is_checked_without_reading_the_source_from_its_beginning(tmp_path, readers, codec, channels, extra, ext):
    source = make(tmp_path / "source.wav", "-c:a", codec, *extra, channels=channels)
    out = cut(source, tmp_path / f"out.{ext}", "-c:a", codec if ext == "wav" else "flac")
    assert check(out, source).every_source_compared
    assert readers == [out.name]


@pytest.mark.parametrize("shift", [-1, 1, 5000])
def test_a_cut_from_another_place_is_still_rejected(tmp_path, readers, shift):
    source = make(tmp_path / "source.wav")
    out = cut(source, tmp_path / "out.wav", first=round(START * 44100) + shift)
    assert check(out, source).different == "source.wav"
    assert "source.wav" in readers  # only the full reading says that a result is wrong


def test_bytes_after_the_samples_are_not_sound(tmp_path):
    """A cut longer than the rest of the source does not match, whatever follows the samples."""
    source = make(tmp_path / "source.wav", channels=1)
    wav = open_wav_samples(source)
    tail = bytes(range(1, 201)) * 10
    with open(source, "ab") as f:
        f.write(b"junk" + struct.pack("<I", len(tail)) + tail)
    first = wav.frame_count - 1000
    sound = wav.read_frames(first, 1000)
    out = tmp_path / "out.wav"
    for extra, right in ((b"", True), (b"junk" + struct.pack("<I", len(tail)) + tail, False)):
        data = sound + extra
        out.write_bytes(b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt "
                        + struct.pack("<IHHIIHH", 16, 1, 1, 44100, 88200, 2, 16) + b"data" + struct.pack("<I", len(data)) + data)
        assert check(out, source, first / 44100).every_source_compared is right


def test_a_wav_whose_place_is_not_certain_is_read_from_its_beginning(tmp_path, readers, monkeypatch):
    """A wrong place never rejects a right cut."""
    source = make(tmp_path / "source.wav")
    out = cut(source, tmp_path / "out.wav")
    real = content_check.open_wav_samples

    def shifted(path):
        from dataclasses import replace
        wav = real(path)
        return replace(wav, data_offset=wav.data_offset + 4)

    monkeypatch.setattr(content_check, "open_wav_samples", shifted)
    assert check(out, source).every_source_compared
    assert "source.wav" in readers


def test_other_sources_are_read_from_their_beginning(tmp_path, readers):
    source = make(tmp_path / "source.flac", "-sample_fmt", "s16")
    out = cut(source, tmp_path / "out.wav")
    assert check(out, source).every_source_compared
    assert "source.flac" in readers
