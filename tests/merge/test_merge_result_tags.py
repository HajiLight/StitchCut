"""The result of a merge does not carry tags that describe only the first file.

FFmpeg gives a merge the tags of the first file.  Its ReplayGain or R128 gain then stood for
the whole result, so a player that levels loudness turned every other file down by the gain
of the first (measured: -9.9 dB), and TLEN gave the length of the first file.  Other tags,
such as the title, stay.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from tests.merge.test_merge_mixed_params_content import AMP, merge_through_ui

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="ffmpeg not available")

ONE_FILE_TAGS = {"replaygain_track_gain", "replaygain_track_peak", "replaygain_album_gain", "r128_track_gain", "tlen"}


def audio(path: Path, freq: float, codec: str, tags: dict[str, str]) -> Path:
    tag_args = [arg for key, value in tags.items() for arg in ("-metadata", f"{key}={value}")]
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
         "-i", f"aevalsrc={AMP}*sin(2*PI*{freq}*t)|{AMP}*sin(2*PI*{freq}*t):s=48000:c=stereo:d=1",
         *tag_args, "-c:a", codec, str(path)],
        check=True, timeout=120,
    )
    return path


def tags(path: Path) -> dict[str, str]:
    """Tags of the file and of its streams, keys in small letters."""
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-show_entries", "format_tags:stream_tags", "-of", "json", str(path)],
        check=True, capture_output=True, text=True, timeout=60,
    ).stdout
    data = json.loads(out)
    found = {k.lower(): v for k, v in (data.get("format", {}).get("tags") or {}).items()}
    for stream in data.get("streams", []):
        found.update({k.lower(): v for k, v in (stream.get("tags") or {}).items()})
    return found


FIRST_TAGS = {
    "title": "Rozdzial 1",
    "REPLAYGAIN_TRACK_GAIN": "-9.50 dB",
    "REPLAYGAIN_TRACK_PEAK": "0.125",
    "REPLAYGAIN_ALBUM_GAIN": "-8.00 dB",
    "TLEN": "1000",
}


@pytest.mark.parametrize(("first_name", "first_codec", "second_name", "second_codec", "target", "title_kept"), [
    ("a.mp3", "libmp3lame", "b.mp3", "libmp3lame", "flac", True),  # converted
    ("a.mp3", "libmp3lame", "b.wav", "pcm_s16le", "auto", True),  # converted to MP3
    ("a.flac", "flac", "b.wav", "pcm_s24le", "auto", True),  # converted to FLAC
    # FLAC encoded again from the concat list, which gives the result no tags of the files.
    ("a.flac", "flac", "b.flac", "flac", "auto", False),
])
def test_loudness_and_length_of_the_first_file_do_not_reach_the_result(
    tmp_path, first_name, first_codec, second_name, second_codec, target, title_kept,
):
    first = audio(tmp_path / first_name, 440.0, first_codec, FIRST_TAGS)
    second = audio(tmp_path / second_name, 1000.0, second_codec, {"title": "Inny plik"})
    assert ONE_FILE_TAGS & set(tags(first)), tags(first)

    done = merge_through_ui([first, second], tmp_path / "out", target)

    result = tags(done.output)
    assert not ONE_FILE_TAGS & set(result), result
    if title_kept:
        assert result.get("title") == "Rozdzial 1", result


def test_opus_copy_loses_the_r128_gain_of_the_first_file(tmp_path):
    first = audio(tmp_path / "a.opus", 440.0, "libopus", {"title": "Rozdzial 1", "R128_TRACK_GAIN": "-2432"})
    second = audio(tmp_path / "b.opus", 1000.0, "libopus", {"title": "Inny plik"})
    assert tags(first).get("r128_track_gain") == "-2432"

    done = merge_through_ui([first, second], tmp_path / "out")

    assert "Compatible" in done.view.lbl_compatibility.text()
    result = tags(done.output)
    assert "r128_track_gain" not in result, result
    assert result.get("title") == "Rozdzial 1", result
