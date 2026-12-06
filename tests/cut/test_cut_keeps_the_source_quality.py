"""Cut output keeps the source quality.

- FLAC 24-bit -> WAV must stay 24-bit (not drop to 16-bit).
- "Original" for a video source must copy the audio stream (-c:a copy), not re-encode it.

Real CutView builds the tasks, real QueueManager + runner + FFmpeg produce the files.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import time

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

from stitchcut.core.models import AudioOutputFormat, TaskStatus, TimeRange
from stitchcut.services.ffmpeg_builder import build_cut_command
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from tests.qt_wait import run_now, wait_for_cut_source


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(["stitchcut_test", "-platform", "offscreen"])


def _pump_until(predicate, timeout_s: float = 60.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())


def _ffmpeg(*args: str) -> None:
    res = subprocess.run(["ffmpeg", "-y", "-v", "error", *args], capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


def _audio_stream(path: Path) -> dict:
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
         "stream=codec_name,sample_fmt,bits_per_raw_sample,bits_per_sample", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    )
    return json.loads(res.stdout)["streams"][0]


def _audio_packet_hashes(path: Path, limit: int = 20) -> list[str]:
    """MD5 of each audio packet payload: identical only if packets were copied, not re-encoded."""
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_packets", "-show_data_hash", "MD5",
         "-show_entries", "packet=data_hash", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    )
    # A line may carry packet side data after the hash (e.g. Opus "Skip Samples"); keep the hash only.
    return [ln.split(",")[0].strip() for ln in res.stdout.splitlines() if ln.startswith("MD5:")][:limit]


def _cut_via_view(tmp_path: Path, source: Path, fmt: AudioOutputFormat, time_range: TimeRange):
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = CutView(queue_manager=qm)
    try:
        view.set_source(source)
        wait_for_cut_source(view)
        view.txt_output_dir.setText(str(tmp_path / "out"))
        (tmp_path / "out").mkdir(exist_ok=True)
        view._restore_selected_formats([fmt])
        tasks = view._create_cut_task_items(time_range)
        assert len(tasks) == 1
        task = tasks[0]
        cmd = build_cut_command(task.cut_config)
        run_now(qm, task)
        t = qm.get_task(task.task_id)
        assert _pump_until(lambda: t.status not in (TaskStatus.PENDING, TaskStatus.RUNNING)), t.status
        return t, cmd
    finally:
        view.deleteLater()


def test_flac_24bit_cut_to_wav_stays_24bit(tmp_path, qapp):
    src = tmp_path / "hires.flac"
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:sample_rate=96000:duration=3",
            "-af", "aformat=sample_fmts=s32", "-c:a", "flac", "-bits_per_raw_sample", "24", str(src))
    assert _audio_stream(src).get("bits_per_raw_sample") == "24"

    task, _ = _cut_via_view(tmp_path, src, AudioOutputFormat.WAV, TimeRange(start_seconds=0.5, end_seconds=2.0))
    assert task.status == TaskStatus.COMPLETED, task.error_message
    out = _audio_stream(task.output_path)
    assert out["codec_name"] == "pcm_s24le", f"24-bit FLAC was cut to {out['codec_name']}"


@pytest.mark.parametrize(("codec", "expected"), [("pcm_f32be", "pcm_f32le"), ("pcm_f64be", "pcm_f64le"), ("pcm_s24be", "pcm_s24le")])
def test_big_endian_aiff_cut_to_wav_keeps_its_samples(tmp_path, qapp, codec, expected):
    """WAV holds only little endian: the samples of a big endian AIFF are turned round, not converted.

    Float samples must stay float; before the turn-round the WAV got 32-bit integers instead.
    """
    src = tmp_path / "zrodlo.aiff"
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2", "-c:a", codec, "-f", "aiff", str(src))
    assert _audio_stream(src)["codec_name"] == codec

    task, _ = _cut_via_view(tmp_path, src, AudioOutputFormat.WAV, TimeRange(start_seconds=0.5, end_seconds=1.5))
    assert task.status == TaskStatus.COMPLETED, task.error_message
    assert _audio_stream(task.output_path)["codec_name"] == expected

    raw_format = expected.replace("pcm_", "")
    def samples(path: Path, *seek: str) -> bytes:
        return subprocess.run(["ffmpeg", "-v", "error", *seek, "-i", str(path), "-f", raw_format, "-"],
                              capture_output=True, check=True).stdout
    cut = samples(task.output_path)
    source = samples(src)
    first = 24000 * (len(source) // (2 * 48000))  # 0.5 s, in bytes per second / 2
    assert cut == source[first:first + len(cut)] and len(cut) == len(source) // 2, "the cut is not the source's samples"


@pytest.mark.parametrize(
    "container, audio_args, expected_codec",
    [
        ("mp4", ["-c:a", "aac", "-b:a", "96k"], "aac"),
        ("mkv", ["-c:a", "aac", "-b:a", "96k"], "aac"),
        ("webm", ["-c:a", "libopus", "-b:a", "64k"], "opus"),
    ],
)
def test_original_mode_for_video_copies_audio(tmp_path, qapp, container, audio_args, expected_codec):
    src = tmp_path / f"clip.{container}"
    vcodec = ["-c:v", "libvpx-vp9", "-b:v", "50k"] if container == "webm" else ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    _ffmpeg("-f", "lavfi", "-i", "testsrc=size=160x120:rate=25:duration=4",
            "-f", "lavfi", "-i", "sine=frequency=500:sample_rate=48000:duration=4",
            *vcodec, *audio_args, "-shortest", str(src))

    task, cmd = _cut_via_view(tmp_path, src, AudioOutputFormat.ORIGINAL, TimeRange(start_seconds=0.0, end_seconds=2.0))
    args = cmd.args
    assert "-c:a" in args and args[args.index("-c:a") + 1] == "copy", f"audio re-encoded: {args}"
    assert task.status == TaskStatus.COMPLETED, task.error_message
    assert _audio_stream(task.output_path)["codec_name"] == expected_codec
    out_hashes = _audio_packet_hashes(task.output_path, limit=10)
    src_hashes = _audio_packet_hashes(src, limit=60)
    assert out_hashes and all(h in src_hashes for h in out_hashes), "output audio packets differ from source packets"
