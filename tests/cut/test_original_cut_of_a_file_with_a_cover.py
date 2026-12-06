"""An "Original" cut of a file with cover art works also where the result cannot hold the picture.

"Original" maps every stream of the source.  The files of WAV, WavPack, Ogg and Opus take no
picture stream, so the cut of a WAV with an ID3 cover, of a WavPack with an APE cover and of an
OGG or Opus with a METADATA_BLOCK_PICTURE comment stopped with an FFmpeg error ("Encoder not
found", "Unsupported codec id in stream 1") and nothing was written.  Real files, made with FFmpeg;
the covers are added the way taggers store them.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
import shutil
import struct
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import AudioOutputConfig, AudioOutputFormat, CutMode, CutTaskConfig, TimeRange
from stitchcut.services.audio_validator import validate_cut_result
from stitchcut.services.ffmpeg_builder import build_cut_command

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="ffmpeg not available")

RATE = 44100
SINE = ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate={RATE}:duration=6"]


def _syncsafe(n: int) -> bytes:
    return bytes([(n >> 21) & 0x7F, (n >> 14) & 0x7F, (n >> 7) & 0x7F, n & 0x7F])


def wav_with_id3_cover(plain: Path, picture: bytes, out: Path) -> Path:
    """A WAV with an "id3 " chunk holding a title and a JPEG (APIC, ID3v2.3), as Mp3tag writes it."""
    title = b"\x00Tytul"
    apic = b"\x00image/jpeg\x00\x03\x00" + picture
    frames = (b"TIT2" + struct.pack(">I", len(title)) + b"\x00\x00" + title
              + b"APIC" + struct.pack(">I", len(apic)) + b"\x00\x00" + apic)
    tag = b"ID3\x03\x00\x00" + _syncsafe(len(frames)) + frames
    data = bytearray(plain.read_bytes())
    data += b"id3 " + struct.pack("<I", len(tag)) + tag + (b"\x00" if len(tag) % 2 else b"")
    data[4:8] = struct.pack("<I", len(data) - 8)
    out.write_bytes(bytes(data))
    return out


def wavpack_with_ape_cover(plain: Path, picture: bytes, out: Path) -> Path:
    """A WavPack with an APEv2 tag holding a binary "Cover Art (Front)" item."""
    value = b"cover.jpg\x00" + picture
    item = struct.pack("<II", len(value), 1 << 1) + b"Cover Art (Front)\x00" + value
    size = len(item) + 32
    header = b"APETAGEX" + struct.pack("<IIII", 2000, size, 1, 0xA0000000) + b"\x00" * 8
    footer = b"APETAGEX" + struct.pack("<IIII", 2000, size, 1, 0x80000000) + b"\x00" * 8
    out.write_bytes(plain.read_bytes() + header + item + footer)
    return out


def picture_block(picture: bytes, mime: str, width: int, height: int) -> bytes:
    """A FLAC PICTURE block (front cover), the content of METADATA_BLOCK_PICTURE."""
    m = mime.encode("ascii")
    return (struct.pack(">II", 3, len(m)) + m + struct.pack(">I", 0)
            + struct.pack(">IIIII", width, height, 24, 0, len(picture)) + picture)


def ogg_with_cover(folder: Path, picture: bytes, codec: list[str], out: Path) -> Path:
    """An OGG or Opus with a title and a cover in its comments, as taggers store it."""
    meta = folder / f"{out.stem}_meta.txt"
    value = base64.b64encode(picture_block(picture, "image/jpeg", 64, 64)).decode("ascii").replace("=", "\\=")
    meta.write_text(f";FFMETADATA1\ntitle=Tytul\nMETADATA_BLOCK_PICTURE={value}\n", encoding="ascii")
    subprocess.run([FFMPEG, "-y", "-v", "error", *SINE, "-f", "ffmetadata", "-i", str(meta),
                    "-map", "0:a", "-map_metadata", "1", *codec, str(out)], check=True, timeout=60)
    return out


@pytest.fixture(scope="module")
def sources(tmp_path_factory) -> dict[str, Path]:
    folder = tmp_path_factory.mktemp("covered")
    cover = folder / "cover.jpg"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=1", "-frames:v", "1",
                    str(cover)], check=True, timeout=60)
    picture = cover.read_bytes()
    plain = {}
    for ext, codec in ((".wav", "pcm_s16le"), (".wv", "wavpack")):
        plain[ext] = folder / f"plain{ext}"
        subprocess.run([FFMPEG, "-y", "-v", "error", *SINE, "-c:a", codec, str(plain[ext])], check=True, timeout=60)
    return {
        ".wav": wav_with_id3_cover(plain[".wav"], picture, folder / "song.wav"),
        ".wv": wavpack_with_ape_cover(plain[".wv"], picture, folder / "song.wv"),
        ".ogg": ogg_with_cover(folder, picture, ["-c:a", "libvorbis"], folder / "song.ogg"),
        ".opus": ogg_with_cover(folder, picture, ["-c:a", "libopus"], folder / "song.opus"),
    }


def stream_types(path: Path) -> list[str]:
    info = json.loads(subprocess.run([FFPROBE, "-v", "error", "-show_streams", "-of", "json", str(path)],
                                     check=True, capture_output=True, timeout=60, encoding="utf-8").stdout)
    return [s["codec_type"] for s in info["streams"]]


def test_the_sources_really_have_a_cover(sources):
    for path in sources.values():
        assert probe_media_file(path).cover_streams, path.name


@pytest.mark.parametrize("start", [0.5, 2.5], ids=["from_the_start", "after_a_seek"])
@pytest.mark.parametrize("ext", [".wav", ".wv", ".ogg", ".opus"])
def test_an_original_cut_of_a_file_with_a_cover_is_made(tmp_path, sources, ext, start):
    src = sources[ext]
    out = tmp_path / f"piece{ext}"
    cmd = build_cut_command(
        CutTaskConfig(source_path=src, time_range=TimeRange(start, start + 2.0), output_path=out,
                      cut_mode=CutMode.ORIGINAL, output_config=AudioOutputConfig(format=AudioOutputFormat.ORIGINAL)),
        source_metadata=probe_media_file(src),
    )
    ran = subprocess.run(cmd.args, capture_output=True, timeout=60, encoding="utf-8", errors="replace")
    assert ran.returncode == 0, ran.stderr[-500:]
    assert stream_types(out)[0] == "audio" and stream_types(out).count("audio") == 1
    verdict = validate_cut_result(out, src, cmd.cut_start_seconds, expected_duration=cmd.expected_duration,
                                  stream_copied=cmd.stream_copied, language="en")
    assert verdict.is_valid, verdict.error_message
