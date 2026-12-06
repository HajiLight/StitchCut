"""A cut to OGG or Opus keeps the cover of its source, as a METADATA_BLOCK_PICTURE comment.

FFmpeg writes no picture stream to an Ogg file ("Unsupported codec id"), so before every cut to OGG
or OPUS was without a cover, also "Original" of an OGG or Opus that had one.  Now the cover goes in
as the comment Vorbis and Opus players read: a FLAC PICTURE block in base64, given to FFmpeg in an
ffmetadata file in the program's data folder (far too long for a command line).

The result is read here without FFmpeg as well: its Ogg pages, its comment packet, the PICTURE
block in it.  The image in it must be the image of the source, byte for byte.  A cover too large
for a PICTURE block (16 MiB) is left out: the cut is made, with a line in the log.
"""

from __future__ import annotations

import base64
import json
import logging
from pathlib import Path
import shutil
import struct
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import (
    AudioOutputConfig, AudioOutputFormat, CutMode, CutTaskConfig, TaskItem, TaskStatus, TaskType, TimeRange,
)
from stitchcut.services.audio_validator import validate_cut_result
from stitchcut.services.ffmpeg_builder import build_cut_command
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from tests.qt_wait import pump_until, wait_for_cut_source

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="ffmpeg not available")

SINE = ["-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=6"]
TITLE = "Tytuł Ąę"
FORMATS = {".ogg": AudioOutputFormat.OGG, ".opus": AudioOutputFormat.OPUS}


def make_image(path: Path, side: int, noise: bool = False) -> bytes:
    """A JPEG or PNG; noise does not compress, so a PNG of noise is about 3 bytes a pixel."""
    source = f"color=c=gray:s={side}x{side},noise=alls=100:allf=u" if noise else f"testsrc=size={side}x{side}:rate=1"
    extra = ["-pix_fmt", "rgb24"] if path.suffix == ".png" else []
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", source, "-frames:v", "1", *extra, str(path)],
                   check=True, timeout=120)
    return path.read_bytes()


def with_cover(picture: Path, out: Path, codec: list[str]) -> Path:
    """A file with a title and ``picture`` as its cover (attached picture), made by FFmpeg."""
    subprocess.run([FFMPEG, "-y", "-v", "error", *SINE, "-i", str(picture), "-map", "0:a", "-map", "1:v",
                    "-c:v", "copy", "-disposition:v", "attached_pic", *codec, "-metadata", f"title={TITLE}", str(out)],
                   check=True, timeout=120)
    return out


def ogg_with_cover(picture: bytes, out: Path, codec: list[str]) -> Path:
    """An OGG or Opus with a title and a front cover in its comments, as taggers store it."""
    mime = b"image/jpeg"
    block = (struct.pack(">II", 3, len(mime)) + mime + struct.pack(">I", 0)
             + struct.pack(">IIIII", 64, 64, 24, 0, len(picture)) + picture)
    meta = out.with_suffix(".txt")
    value = base64.b64encode(block).decode("ascii").replace("=", "\\=")
    meta.write_text(f";FFMETADATA1\ntitle={TITLE}\nMETADATA_BLOCK_PICTURE={value}\n", encoding="utf-8")
    subprocess.run([FFMPEG, "-y", "-v", "error", *SINE, "-f", "ffmetadata", "-i", str(meta), "-map", "0:a",
                    "-map_metadata", "1", *codec, str(out)], check=True, timeout=60)
    return out


@pytest.fixture(scope="module")
def media(tmp_path_factory) -> dict[str, object]:
    folder = tmp_path_factory.mktemp("covers")
    jpeg = make_image(folder / "cover.jpg", 64)
    png = make_image(folder / "cover.png", 48)
    return {
        "jpeg": jpeg,
        "png": png,
        ".flac": with_cover(folder / "cover.jpg", folder / "song.flac", ["-c:a", "flac"]),
        ".mp3": with_cover(folder / "cover.jpg", folder / "song.mp3", ["-c:a", "libmp3lame", "-id3v2_version", "3"]),
        ".m4a": with_cover(folder / "cover.jpg", folder / "song.m4a", ["-c:a", "aac"]),
        "png.flac": with_cover(folder / "cover.png", folder / "png_song.flac", ["-c:a", "flac"]),
        ".ogg": ogg_with_cover(jpeg, folder / "song.ogg", ["-c:a", "libvorbis"]),
        ".opus": ogg_with_cover(jpeg, folder / "song.opus", ["-c:a", "libopus"]),
    }


# --- reading the result without FFmpeg ---------------------------------------------------------

def ogg_packets(path: Path, count: int) -> list[bytes]:
    """The first ``count`` packets of the (only) stream of an Ogg file."""
    data = path.read_bytes()
    packets: list[bytes] = []
    current = bytearray()
    pos = 0
    while pos < len(data) and len(packets) < count:
        assert data[pos:pos + 4] == b"OggS", f"no Ogg page at {pos}"
        segments = data[pos + 26]
        table = data[pos + 27:pos + 27 + segments]
        body = pos + 27 + segments
        for size in table:
            current += data[body:body + size]
            body += size
            if size < 255:
                packets.append(bytes(current))
                current = bytearray()
        pos = body
    return packets


def comments(path: Path) -> dict[str, list[str]]:
    """The Vorbis comments of an OGG (Vorbis) or Opus file, read from its second packet."""
    packet = ogg_packets(path, 2)[1]
    if packet.startswith(b"\x03vorbis"):
        pos = 7
    else:
        assert packet.startswith(b"OpusTags"), packet[:8]
        pos = 8
    vendor = struct.unpack_from("<I", packet, pos)[0]
    pos += 4 + vendor
    found: dict[str, list[str]] = {}
    for _ in range(struct.unpack_from("<I", packet, pos)[0]):
        length = struct.unpack_from("<I", packet, pos + 4)[0]
        key, _, value = packet[pos + 8:pos + 8 + length].decode("utf-8").partition("=")
        found.setdefault(key.upper(), []).append(value)
        pos += 4 + length
    return found


def picture_of(path: Path) -> tuple[int, str, int, int, bytes]:
    """Type, MIME type, width, height and image of the METADATA_BLOCK_PICTURE of ``path``."""
    pictures = comments(path).get("METADATA_BLOCK_PICTURE", [])
    assert len(pictures) == 1, f"{path.name}: {len(pictures)} pictures"
    block = base64.b64decode(pictures[0])
    kind, mime_length = struct.unpack_from(">II", block, 0)
    mime = block[8:8 + mime_length].decode("ascii")
    pos = 8 + mime_length
    pos += 4 + struct.unpack_from(">I", block, pos)[0]  # the description
    width, height, _, _, length = struct.unpack_from(">IIIII", block, pos)
    image = block[pos + 20:pos + 20 + length]
    assert len(image) == length and pos + 20 + length == len(block)
    return kind, mime, width, height, image


def ffprobe_streams(path: Path) -> list[tuple[str, str, int]]:
    info = json.loads(subprocess.run([FFPROBE, "-v", "error", "-show_streams", "-of", "json", str(path)],
                                     check=True, capture_output=True, timeout=60, encoding="utf-8").stdout)
    return [(s["codec_type"], s["codec_name"], s.get("disposition", {}).get("attached_pic", 0)) for s in info["streams"]]


def cut(src: Path, out: Path, fmt: AudioOutputFormat, start: float, temp_dir: Path):
    cmd = build_cut_command(
        CutTaskConfig(source_path=src, time_range=TimeRange(start, start + 2.0), output_path=out,
                      cut_mode=CutMode.ORIGINAL, output_config=AudioOutputConfig(format=fmt)),
        source_metadata=probe_media_file(src),
        temp_dir=temp_dir,
    )
    ran = subprocess.run(cmd.args, capture_output=True, timeout=120, encoding="utf-8", errors="replace")
    assert ran.returncode == 0, ran.stderr[-500:]
    # The log of the task (kept in the history) does not hold the whole cover in base64.
    assert len(ran.stderr) < 20_000, ran.stderr[:300]
    return cmd


# --- the tests ---------------------------------------------------------------------------------

@pytest.mark.parametrize("start", [0.5, 2.5], ids=["from_the_start", "after_a_seek"])
@pytest.mark.parametrize("out_ext", [".ogg", ".opus"])
@pytest.mark.parametrize("src", [".flac", ".mp3", ".m4a", ".ogg", ".opus", "png.flac"])
def test_a_cut_to_ogg_or_opus_has_the_cover_of_its_source(tmp_path, media, src, out_ext, start):
    out = tmp_path / "out" / f"piece{out_ext}"
    out.parent.mkdir()
    cmd = cut(media[src], out, FORMATS[out_ext], start, tmp_path / "cfg")

    png = src.startswith("png")
    kind, mime, width, height, image = picture_of(out)
    assert image == media["png" if png else "jpeg"], "the image is not the one of the source"
    assert mime == ("image/png" if png else "image/jpeg")
    assert (width, height) == ((48, 48) if png else (64, 64))
    assert ("video", "png" if png else "mjpeg", 1) in ffprobe_streams(out)
    assert comments(out).get("TITLE") == [TITLE]
    # The type of the picture stays: the OGG and Opus sources have a front cover (3).
    assert kind == 3 if src in (".ogg", ".opus") else 0 <= kind <= 20
    # The helper file is in the folder given for it, never next to the result.
    assert cmd.concat_file_path is not None and cmd.concat_file_path.parent == tmp_path / "cfg"
    assert cmd.concat_file_path.name.startswith("ffmetadata_")
    assert sorted(p.name for p in out.parent.iterdir()) == [out.name]


@pytest.mark.parametrize("src", [".ogg", ".opus"])
def test_original_of_an_ogg_or_opus_keeps_its_cover(tmp_path, media, src):
    out = tmp_path / f"piece{src}"
    cmd = cut(media[src], out, AudioOutputFormat.ORIGINAL, 2.5, tmp_path / "cfg")
    assert cmd.stream_copied
    kind, mime, _, _, image = picture_of(out)
    assert (kind, mime, image) == (3, "image/jpeg", media["jpeg"])
    assert comments(out).get("TITLE") == [TITLE]
    assert [s[0] for s in ffprobe_streams(out)] == ["audio", "video"]
    verdict = validate_cut_result(out, media[src], cmd.cut_start_seconds, expected_duration=cmd.expected_duration,
                                  stream_copied=True, language="en")
    assert verdict.is_valid, verdict.error_message


def test_of_several_pictures_the_front_cover_is_kept(tmp_path, media):
    """Ogg comments get one picture (FFmpeg keeps one value per tag): the front one, wherever it is."""
    back = tmp_path / "back.png"
    make_image(back, 32)
    front = tmp_path / "front.jpg"
    front.write_bytes(media["jpeg"])
    src = tmp_path / "two.flac"
    subprocess.run([FFMPEG, "-y", "-v", "error", *SINE, "-i", str(back), "-i", str(front),
                    "-map", "0:a", "-map", "1:v", "-map", "2:v", "-c:v", "copy", "-disposition:v", "attached_pic",
                    "-metadata:s:v:0", "comment=Cover (back)", "-metadata:s:v:1", "comment=Cover (front)",
                    "-c:a", "flac", str(src)], check=True, timeout=60)
    assert len(probe_media_file(src).cover_streams) == 2
    out = tmp_path / "piece.opus"
    cut(src, out, AudioOutputFormat.OPUS, 2.5, tmp_path / "cfg")
    assert picture_of(out)[:2] == (3, "image/jpeg")
    assert picture_of(out)[4] == media["jpeg"]


def test_a_large_cover_stays_byte_for_byte(tmp_path):
    picture = tmp_path / "large.png"
    image = make_image(picture, 1400, noise=True)
    assert len(image) > 5_000_000
    src = with_cover(picture, tmp_path / "large.flac", ["-c:a", "flac"])
    for ext in (".ogg", ".opus"):
        out = tmp_path / f"piece{ext}"
        cut(src, out, FORMATS[ext], 2.5, tmp_path / "cfg")
        assert picture_of(out)[4] == image
        assert ("video", "png", 1) in ffprobe_streams(out)


def test_a_cover_too_large_for_a_picture_block_is_left_out(tmp_path, caplog):
    picture = tmp_path / "huge.png"
    assert len(make_image(picture, 2500, noise=True)) > 1 << 24
    src = with_cover(picture, tmp_path / "huge.mp3", ["-c:a", "libmp3lame"])  # ID3 holds it, FLAC would not
    out = tmp_path / "piece.ogg"
    with caplog.at_level(logging.WARNING, logger="stitchcut.services.ffmpeg_builder"):
        cmd = cut(src, out, AudioOutputFormat.OGG, 2.5, tmp_path / "cfg")
    assert cmd.concat_file_path is None
    assert not (tmp_path / "cfg").exists() or not list((tmp_path / "cfg").iterdir())
    assert "METADATA_BLOCK_PICTURE" not in comments(out)
    assert comments(out).get("TITLE") == [TITLE]
    assert [s[0] for s in ffprobe_streams(out)] == ["audio"]
    assert any("huge.mp3" in r.getMessage() and "too large" in r.getMessage() for r in caplog.records), caplog.text


def test_the_cut_tab_and_queue_keep_the_cover_and_remove_the_helper_file(tmp_path, media):
    config = tmp_path / "cfg"
    qm = QueueManager(config_dir=config)
    view = CutView(queue_manager=qm)
    view.set_source(media[".flac"])
    wait_for_cut_source(view)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    view.txt_start_time.setText("00:00:02.500")
    view.txt_end_time.setText("00:00:04.500")
    for name in ("original", "wav", "flac", "mp3", "m4a", "opus"):
        getattr(view, f"chk_fmt_{name}").setChecked(False)
    view.chk_fmt_ogg.setChecked(True)
    assert view.btn_cut_now.isEnabled(), view.lbl_range_validation.text()
    view.btn_cut_now.click()
    assert pump_until(lambda: not qm.is_running and not view._batch_active(), 120)

    task = qm.get_tasks()[-1]
    assert task.status is TaskStatus.COMPLETED, task.error_message
    assert picture_of(task.output_path)[4] == media["jpeg"]
    assert not list(config.glob("ffmetadata_*")), "the helper file stayed after the task"
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == [task.output_path.name]


def test_the_queue_writes_the_helper_file_to_its_data_folder(tmp_path, media):
    out = tmp_path / "out" / "piece.opus"
    out.parent.mkdir()
    task = TaskItem("t1", TaskType.CUT, cut_config=CutTaskConfig(
        source_path=media[".mp3"], time_range=TimeRange(1.0, 3.0), output_path=out,
        cut_mode=CutMode.ORIGINAL, output_config=AudioOutputConfig(format=AudioOutputFormat.OPUS)))
    cmd, _ = QueueManager._build_command(task, FFMPEG, tmp_path / "cfg")
    try:
        assert cmd.concat_file_path is not None and cmd.concat_file_path.parent == tmp_path / "cfg"
        assert str(cmd.concat_file_path) in cmd.args
    finally:
        cmd.concat_file_path.unlink(missing_ok=True)


def test_a_helper_file_left_by_a_killed_program_is_removed_at_the_next_start(tmp_path):
    config = tmp_path / "cfg"
    config.mkdir()
    left = config / "ffmetadata_0123abcd.txt"
    left.write_text(";FFMETADATA1\n", encoding="utf-8")
    users_own = config / "ffmetadata_moj.txt"
    users_own.write_text("x", encoding="utf-8")
    out = tmp_path / "piece.ogg"
    task = TaskItem("t1", TaskType.CUT, cut_config=CutTaskConfig(
        source_path=tmp_path / "song.flac", time_range=TimeRange(1.0, 3.0), output_path=out))
    data = QueueManager(config_dir=config)._task_to_dict(task)
    data["status"] = "running"
    data["temp_files"] = [str(left), str(users_own)]
    (config / "queue_state.json").write_text(json.dumps([data]), encoding="utf-8")

    QueueManager(config_dir=config)

    assert not left.exists()
    assert users_own.exists()
