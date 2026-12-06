"""An AIFF cut keeps the cover of its source, byte for byte.

AIFF holds a cover in an ID3 tag (an "ID3 " chunk), which FFmpeg writes only with
``-write_id3v2 1``; without it FFmpeg dropped the picture stream without a word, so every
"Original" cut of an AIFF with a cover came out without it.  The cover is read from the result
both by ffprobe and by the ID3 tag itself, without FFmpeg.
"""

from __future__ import annotations

from array import array
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import AudioOutputConfig, AudioOutputFormat, CutMode, CutTaskConfig, TaskStatus, TimeRange
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.audio_validator import validate_cut_result
from stitchcut.services.ffmpeg_builder import build_cut_command
from tests.cut.test_cut_video_audio_and_unknown_files import cut_now, open_in_cut_view

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="ffmpeg not available")

RATE = 44100
TITLE = "Tytuł Ąę"
EXACT = "weryfikacja: dokładna"


@pytest.fixture(scope="module")
def covers(tmp_path_factory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("covers")
    made = {}
    for ext, source in ((".jpg", "testsrc=size=96x96:rate=1"), (".png", "testsrc2=size=80x80:rate=1")):
        made[ext] = folder / f"cover{ext}"
        subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", source, "-frames:v", "1", str(made[ext])],
                       check=True, timeout=60)
    return made


def aiff_with_cover(path: Path, cover: Path | None, codec: str = "pcm_s16be") -> Path:
    picture = [] if cover is None else ["-i", str(cover), "-map", "0:a", "-map", "1:v", "-c:v", "copy",
                                        "-disposition:v", "attached_pic", "-write_id3v2", "1"]
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"anoisesrc=d=5:c=pink:r={RATE}:a=0.4:s=5",
         *picture, "-c:a", codec, "-metadata", f"title={TITLE}", str(path)],
        check=True, timeout=60,
    )
    return path


def id3_pictures(path: Path) -> list[tuple[str, bytes]]:
    """(MIME type, image) of every APIC frame in the "ID3 " chunk of an AIFF, read without FFmpeg."""
    data = path.read_bytes()
    assert data[:4] == b"FORM" and data[8:12] in (b"AIFF", b"AIFC")
    pos, tag = 12, None
    while pos + 8 <= len(data):
        chunk, size = data[pos:pos + 4], int.from_bytes(data[pos + 4:pos + 8], "big")
        if chunk == b"ID3 ":
            tag = data[pos + 8:pos + 8 + size]
        pos += 8 + size + (size & 1)
    if tag is None:
        return []
    assert tag[:3] == b"ID3"
    version = tag[3]

    def number(raw: bytes) -> int:  # ID3v2.4 sizes are "syncsafe": 7 bits a byte
        return sum(b << (7 * (3 - i)) for i, b in enumerate(raw)) if version >= 4 else int.from_bytes(raw, "big")

    end = 10 + sum(b << (7 * (3 - i)) for i, b in enumerate(tag[6:10]))
    pos, found = 10, []
    while pos + 10 <= end and tag[pos:pos + 4] != b"\0\0\0\0":
        frame, size = tag[pos:pos + 4], number(tag[pos + 4:pos + 8])
        body = tag[pos + 10:pos + 10 + size]
        if frame == b"APIC":
            encoding = body[0]
            mime_end = body.index(b"\0", 1)
            mime = body[1:mime_end].decode("latin-1")
            rest = body[mime_end + 2:]  # after the picture type
            terminator = b"\0\0" if encoding in (1, 2) else b"\0"
            at = rest.index(terminator)
            if len(terminator) == 2:
                while at % 2:  # a UTF-16 terminator starts on a whole character
                    at = rest.index(terminator, at + 1)
            found.append((mime, rest[at + len(terminator):]))
        pos += 10 + size
    return found


def attached_pictures(path: Path) -> list[str]:
    info = json.loads(subprocess.run([FFPROBE, "-v", "error", "-show_streams", "-of", "json", str(path)],
                                     check=True, capture_output=True, timeout=60).stdout)
    return [s["codec_name"] for s in info["streams"] if s.get("disposition", {}).get("attached_pic")]


def samples(path: Path) -> array:
    raw = subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-map", "0:a:0", "-f", "s32le", "-"],
                         check=True, capture_output=True, timeout=60).stdout
    values = array("i")
    values.frombytes(raw)
    return values


def original_cut(src: Path, out: Path, start: float = 1.0, end: float = 3.0):
    cmd = build_cut_command(
        CutTaskConfig(source_path=src, time_range=TimeRange(start, end), output_path=out, cut_mode=CutMode.ORIGINAL,
                      output_config=AudioOutputConfig(format=AudioOutputFormat.ORIGINAL)),
        source_metadata=probe_media_file(src),
    )
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=60)
    return cmd


@pytest.mark.parametrize("cover_ext, codec_name, mime", [(".jpg", "mjpeg", "image/jpeg"), (".png", "png", "image/png")])
@pytest.mark.parametrize("codec", ["pcm_s16be", "pcm_s24be"])
@pytest.mark.parametrize("ext", [".aiff", ".aif"])
def test_original_aiff_cut_keeps_the_cover_byte_for_byte(tmp_path, covers, ext, codec, cover_ext, codec_name, mime):
    cover = covers[cover_ext]
    src = aiff_with_cover(tmp_path / f"song{ext}", cover, codec)
    assert id3_pictures(src) == [(mime, cover.read_bytes())]  # the source as the test means it

    out = tmp_path / f"piece{ext}"
    cmd = original_cut(src, out)

    assert id3_pictures(out) == [(mime, cover.read_bytes())]
    assert attached_pictures(out) == [codec_name]
    assert probe_media_file(out).primary_audio.codec_name == codec
    assert samples(out) == samples(src)[RATE:3 * RATE]  # still exact to the sample
    result = validate_cut_result(out, src, 1.0, expected_duration=cmd.expected_duration,
                                 stream_copied=cmd.stream_copied, language="en")
    assert result.is_valid, result.error_message
    assert result.verification_level.startswith(EXACT), result.verification_level
    tags = json.loads(subprocess.run([FFPROBE, "-v", "error", "-show_format", "-of", "json", str(out)],
                                     check=True, capture_output=True, timeout=60, encoding="utf-8").stdout)
    assert tags["format"]["tags"]["title"] == TITLE


def test_copied_aiff_c_keeps_the_cover(tmp_path, covers):
    """AIFF-C with IMA ADPCM is copied in packets, not stored again: it keeps the cover too."""
    cover = covers[".jpg"]
    src = aiff_with_cover(tmp_path / "song.aifc", cover, "adpcm_ima_qt")
    out = tmp_path / "piece.aifc"
    cmd = original_cut(src, out)
    assert cmd.stream_copied
    assert id3_pictures(out) == [("image/jpeg", cover.read_bytes())]
    assert probe_media_file(out).primary_audio.codec_name == "adpcm_ima_qt"


def test_aiff_without_a_cover_is_cut_without_one(tmp_path):
    src = aiff_with_cover(tmp_path / "plain.aiff", None)
    out = tmp_path / "piece.aiff"
    cmd = original_cut(src, out)
    assert "-write_id3v2" not in cmd.args
    assert id3_pictures(out) == [] and attached_pictures(out) == []
    assert samples(out) == samples(src)[RATE:3 * RATE]


def test_cut_tab_keeps_the_cover_of_an_aiff(tmp_path, covers):
    set_application_language("en")
    cover = covers[".png"]
    view = open_in_cut_view(tmp_path, aiff_with_cover(tmp_path / "song.aiff", cover))
    view.chk_to_end.setChecked(False)
    view.txt_start_time.setText("00:00:01")
    view.txt_end_time.setText("00:00:03")
    result = cut_now(view)
    task = view.queue_manager.get_tasks()[-1]
    assert task.status == TaskStatus.COMPLETED
    assert task.verification_level.startswith(EXACT), task.verification_level
    assert result.suffix == ".aiff"
    assert id3_pictures(result) == [("image/png", cover.read_bytes())]
