"""Audio taken out of a video and M4A files with cover art, on real FFmpeg through the views.

The videos have one keyframe in 10 s on purpose: FFmpeg can seek only to a keyframe there,
and a copied audio track then started seconds too early.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.models import TaskStatus
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import pump_until, wait_for_cut_source, wait_for_merge_files

requires_ffmpeg = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
    reason="needs ffmpeg and ffprobe",
)
pytestmark = requires_ffmpeg

_RATE = 48000


def _ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-y", "-v", "error", *args], check=True, timeout=120)


def _make_video(path: Path, audio_codec: str) -> Path:
    _ffmpeg(
        "-f", "lavfi", "-i", "testsrc=size=64x64:rate=25:duration=10",
        "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate={_RATE}:duration=10",
        "-c:v", "libx264", "-g", "250", "-pix_fmt", "yuv420p",
        "-c:a", audio_codec,
        str(path),
    )
    return path


def _streams(path: Path) -> list[dict]:
    res = subprocess.run(
        [
            "ffprobe", "-v", "error", "-count_packets",
            "-show_entries", "stream=codec_name,codec_type,sample_rate,nb_read_packets",
            "-of", "json", str(path),
        ],
        check=True, capture_output=True, text=True, encoding="utf-8", timeout=60,
    )
    return json.loads(res.stdout)["streams"]


def _decoded_pcm(path: Path, *input_args: str) -> bytes:
    res = subprocess.run(
        ["ffmpeg", "-v", "error", *input_args, "-i", str(path), "-vn", "-f", "s16le", "-ac", "1", "-"],
        check=True, capture_output=True, timeout=120,
    )
    return res.stdout


def _cut_with_original_format(tmp_path: Path, source: Path, start: str, end: str):
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = CutView(queue_manager=qm)
    view.set_source(source)
    wait_for_cut_source(view)
    view.txt_output_dir.setText(str(tmp_path))
    view.txt_start_time.setText(start)
    view.txt_end_time.setText(end)
    assert view.chk_fmt_original.isChecked()
    assert view.btn_cut_now.isEnabled(), view.lbl_range_validation.text()
    view.btn_cut_now.click()
    assert pump_until(lambda: not qm.is_running and not view._batch_active(), 60)
    task = qm.get_tasks()[-1]
    return view, task


@pytest.mark.parametrize(
    ("name", "codec", "expected_ext", "expected_codec"),
    [
        ("ac3.mkv", "ac3", ".ac3", "ac3"),
        ("ac3.mp4", "ac3", ".ac3", "ac3"),
        ("eac3.mkv", "eac3", ".eac3", "eac3"),
        ("mp2.mkv", "mp2", ".mka", "mp2"),
        ("aac.mp4", "aac", ".m4a", "aac"),
        ("flac.mkv", "flac", ".flac", "flac"),
    ],
)
def test_cut_from_video_keeps_the_codec_in_a_matching_file(tmp_path, name, codec, expected_ext, expected_codec):
    source = _make_video(tmp_path / name, codec)

    view, task = _cut_with_original_format(tmp_path, source, "00:00:03", "00:00:05")

    assert task.status is TaskStatus.COMPLETED, task.error_message
    assert task.output_path.suffix == expected_ext
    assert view.lbl_filename_preview.text().endswith(expected_ext)
    streams = _streams(task.output_path)
    assert [s["codec_name"] for s in streams] == [expected_codec]
    decoded_seconds = len(_decoded_pcm(task.output_path)) / 2 / _RATE
    assert decoded_seconds == pytest.approx(2.0, abs=0.1)


@pytest.mark.parametrize(
    ("name", "codec"),
    [("be.mov", "pcm_s16be"), ("le.mov", "pcm_s16le"), ("le.mkv", "pcm_s16le"), ("s24.mov", "pcm_s24le")],
)
def test_cut_pcm_from_video_is_exact_to_the_sample(tmp_path, name, codec):
    source = _make_video(tmp_path / name, codec)

    _, task = _cut_with_original_format(tmp_path, source, "00:00:03", "00:00:05")

    assert task.status is TaskStatus.COMPLETED, task.error_message
    assert task.output_path.suffix == ".wav"
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,bits_per_sample,duration_ts", "-of", "json",
         str(task.output_path)],
        check=True, capture_output=True, text=True, timeout=60,
    )
    stream = json.loads(res.stdout)["streams"][0]
    assert stream["codec_name"] == ("pcm_s24le" if "24" in codec else "pcm_s16le")
    assert stream["duration_ts"] == 2 * _RATE
    expected = _decoded_pcm(source)[3 * _RATE * 2:5 * _RATE * 2]
    assert _decoded_pcm(task.output_path) == expected


def _merge_through_view(tmp_path: Path, files: list[Path]):
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = MergeView(queue_manager=qm)
    view.add_files(files)
    wait_for_merge_files(view)
    view.txt_output_dir.setText(str(tmp_path))
    view.txt_custom_name.setText("merged")
    assert view.btn_merge_now.isEnabled(), view.lbl_compatibility.text()
    view.btn_merge_now.click()
    assert pump_until(lambda: not qm.is_running and not view._is_merge_running(), 60)
    return view, qm.get_tasks()[-1]


@pytest.fixture
def cover_files(tmp_path):
    """Files with the same audio parameters, with and without cover art."""
    _ffmpeg("-f", "lavfi", "-i", "color=red:size=64x64:duration=1", "-frames:v", "1", str(tmp_path / "cover.jpg"))
    made: dict[str, Path] = {}
    for suffix, encoder in ((".m4a", "aac"), (".mp3", "libmp3lame")):
        for i, freq in enumerate((330, 550), start=1):
            plain = tmp_path / f"plain{i}{suffix}"
            covered = tmp_path / f"cover{i}{suffix}"
            _ffmpeg("-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=44100:duration=1", "-c:a", encoder, str(plain))
            _ffmpeg(
                "-i", str(plain), "-i", str(tmp_path / "cover.jpg"), "-map", "0", "-map", "1",
                "-c", "copy", "-disposition:v", "attached_pic", str(covered),
            )
            made[f"plain{i}{suffix}"] = plain
            made[f"cover{i}{suffix}"] = covered
    return made


@pytest.mark.parametrize(
    "names",
    [
        ("cover1.m4a", "plain2.m4a"),
        ("plain1.m4a", "cover2.m4a"),
        ("cover1.m4a", "cover2.m4a"),
        ("cover1.mp3", "plain2.mp3"),
    ],
)
def test_merge_with_cover_art_gives_one_audio_stream(tmp_path, cover_files, names):
    files = [cover_files[n] for n in names]
    expected_packets = sum(int(_streams(f)[0]["nb_read_packets"]) for f in files)
    expected_samples = sum(len(_decoded_pcm(f)) // 2 for f in files)

    _, task = _merge_through_view(tmp_path, files)

    assert task.status is TaskStatus.COMPLETED, task.error_message
    streams = _streams(task.output_path)
    assert [s["codec_type"] for s in streams] == ["audio"], streams
    if names[0].endswith(".mp3"):
        # Packets copied, not re-encoded: the concatenated file has every packet of both inputs.
        assert int(streams[0]["nb_read_packets"]) == expected_packets
    else:
        # AAC of several files is encoded again (redteam 3, A-01): a copy left a silence at the
        # joint and a wrong length in the header.  Every file is in it, to a frame of AAC.
        assert abs(len(_decoded_pcm(task.output_path)) // 2 - expected_samples) <= 1024
