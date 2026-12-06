"""A cut keeps the cover art and the tags where the result file can hold them.

Before: a FLAC lost its cover also with "Original" (encoded again as PNG, the seek dropped it),
every converted cut lost it (-vn), and an OGG or Opus converted to WAV, FLAC, MP3 or M4A lost its
title and artist (Ogg keeps tags with the stream, not with the file).
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import AudioOutputConfig, AudioOutputFormat, CutMode, CutTaskConfig, TimeRange
from stitchcut.services.ffmpeg_builder import build_cut_command

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="ffmpeg not available")

TAGS = ["-metadata", "title=Tytuł Ąę", "-metadata", "artist=Wykonawca"]
CODECS = {
    ".flac": ["-c:a", "flac"],
    ".mp3": ["-c:a", "libmp3lame", "-id3v2_version", "3"],
    ".m4a": ["-c:a", "aac"],
    ".ogg": ["-c:a", "libvorbis"],
    ".opus": ["-c:a", "libopus"],
}
FORMATS = {
    ".wav": AudioOutputFormat.WAV, ".flac": AudioOutputFormat.FLAC, ".mp3": AudioOutputFormat.MP3,
    ".m4a": AudioOutputFormat.M4A, ".opus": AudioOutputFormat.OPUS, ".ogg": AudioOutputFormat.OGG,
}


@pytest.fixture(scope="module")
def sources(tmp_path_factory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("tagged")
    cover = folder / "cover.jpg"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=1", "-frames:v", "1", str(cover)],
                   check=True, timeout=60)
    made = {}
    for ext, codec in CODECS.items():
        path = folder / f"song{ext}"
        picture = [] if ext in (".ogg", ".opus") else [
            "-i", str(cover), "-map", "0:a", "-map", "1:v", "-c:v", "mjpeg", "-disposition:v", "attached_pic"]
        subprocess.run(
            [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=6",
             *picture, *codec, *TAGS, str(path)],
            check=True, timeout=60,
        )
        made[ext] = path
    return made


def cut(src: Path, out: Path, fmt: AudioOutputFormat, start: float) -> None:
    cmd = build_cut_command(
        CutTaskConfig(
            source_path=src,
            time_range=TimeRange(start, start + 2.0),
            output_path=out,
            cut_mode=CutMode.ORIGINAL,
            output_config=AudioOutputConfig(format=fmt),
        ),
        source_metadata=probe_media_file(src),
    )
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=60)


def streams_and_tags(path: Path) -> tuple[list[tuple[str, int]], dict[str, str]]:
    info = json.loads(subprocess.run(
        [FFPROBE, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        check=True, capture_output=True, timeout=60, encoding="utf-8",
    ).stdout)
    tags = {k.lower(): v for k, v in info["format"].get("tags", {}).items()}
    for s in info["streams"]:
        for k, v in s.get("tags", {}).items():
            tags.setdefault(k.lower(), v)
    return [(s["codec_type"], s.get("disposition", {}).get("attached_pic", 0)) for s in info["streams"]], tags


@pytest.mark.parametrize("start", [0.5, 2.5], ids=["from_the_start", "after_a_seek"])
@pytest.mark.parametrize(
    "src_ext, out_ext",
    [(".flac", None), (".flac", ".mp3"), (".flac", ".m4a"), (".mp3", ".mp3"), (".mp3", ".flac"), (".m4a", ".flac"),
     (".m4a", ".m4a")],
)
def test_the_cover_stays_in_flac_mp3_and_m4a(tmp_path, sources, src_ext, out_ext, start):
    out = tmp_path / f"piece{out_ext or src_ext}"
    cut(sources[src_ext], out, FORMATS[out_ext] if out_ext else AudioOutputFormat.ORIGINAL, start)
    streams, tags = streams_and_tags(out)
    assert ("video", 1) in streams, f"no cover in {out.name}: {streams}"
    assert [s for s in streams if s[0] == "audio"] == [("audio", 0)]
    assert tags.get("title") == "Tytuł Ąę"


# OGG and OPUS hold it as a comment: tests/cut/test_cut_keeps_the_cover_in_ogg_and_opus.py
@pytest.mark.parametrize("out_ext", [".wav"])
def test_a_file_that_cannot_hold_a_cover_is_cut_without_it(tmp_path, sources, out_ext):
    out = tmp_path / f"piece{out_ext}"
    cut(sources[".flac"], out, FORMATS[out_ext], 2.5)
    streams, tags = streams_and_tags(out)
    assert streams == [("audio", 0)]
    assert tags.get("title") == "Tytuł Ąę"


@pytest.mark.parametrize("out_ext", [".wav", ".flac", ".mp3", ".m4a", ".ogg", ".opus"])
@pytest.mark.parametrize("src_ext", [".ogg", ".opus"])
def test_tags_of_ogg_and_opus_stay_in_every_result(tmp_path, sources, src_ext, out_ext):
    out = tmp_path / f"piece{out_ext}"
    cut(sources[src_ext], out, FORMATS[out_ext], 2.5)
    _, tags = streams_and_tags(out)
    assert tags.get("title") == "Tytuł Ąę"
    assert tags.get("artist") == "Wykonawca"
