"""Correctness of the produced files.

Real FFmpeg / ffprobe, real QueueManager and runner, real Qt event loop.
"""

from __future__ import annotations

from pathlib import Path
import subprocess
import time

from PySide6.QtCore import QCoreApplication

from stitchcut.core.models import MergeTaskConfig, TaskItem, TaskStatus, TaskType
from stitchcut.services.queue_manager import QueueManager
from tests.qt_wait import run_now


def _pump_until(predicate, timeout_s: float = 120.0) -> bool:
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


def _run_merge(tmp_path: Path, inputs: list[Path], output: Path, target_format: str,
               use_filter_complex: bool = False) -> TaskItem:
    qm = QueueManager(config_dir=tmp_path / "cfg")
    task = TaskItem(
        task_id="merge",
        task_type=TaskType.MERGE,
        source_description="inputs",
        target_description=output.name,
        output_path=output,
        merge_config=MergeTaskConfig(
            input_paths=tuple(inputs),
            output_path=output,
            target_format=target_format,
            use_filter_complex=use_filter_complex,
        ),
    )
    run_now(qm, task)
    t = qm.get_task("merge")
    assert _pump_until(lambda: t.status not in (TaskStatus.PENDING, TaskStatus.RUNNING)), t.status
    return t


# --------------------------------------------------------------------------- #
# Validation tolerance
# --------------------------------------------------------------------------- #

def test_merge_50_mp3_to_wav_passes_validation(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    inputs = []
    for i in range(50):
        p = src / f"part_{i:02d}.mp3"
        # VBR MP3 without a Xing/LAME header (common for files from recorders and
        # streams): ffprobe can only estimate its duration from the bitrate.
        _ffmpeg("-f", "lavfi", "-i", f"sine=frequency={300 + 10 * i}:sample_rate=44100:duration={4.0 + (i % 7) * 0.25:.2f}",
                "-ac", "2", "-c:a", "libmp3lame", "-q:a", "4", "-write_xing", "0", str(p))
        inputs.append(p)

    out = tmp_path / "merged.wav"
    task = _run_merge(tmp_path, inputs, out, "wav")
    assert task.status == TaskStatus.COMPLETED, f"correct 50 x MP3 -> WAV merge rejected: {task.error_message}"
    assert out.exists()


def test_merge_6_mp4_to_m4a_passes_validation(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    inputs = []
    for i in range(6):
        p = src / f"clip_{i}.mp4"
        # Video slightly longer than audio (0.1 s), as in real camera/phone recordings.
        _ffmpeg("-f", "lavfi", "-i", "testsrc=size=160x120:rate=25:duration=2.1",
                "-f", "lavfi", "-i", f"sine=frequency={400 + 50 * i}:sample_rate=48000:duration=2.0",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", str(p))
        inputs.append(p)

    out = tmp_path / "merged.m4a"
    task = _run_merge(tmp_path, inputs, out, "m4a", use_filter_complex=True)
    assert task.status == TaskStatus.COMPLETED, f"correct 6 x MP4 -> M4A merge rejected: {task.error_message}"
    assert out.exists()


def test_tolerance_still_rejects_truncated_merge(tmp_path):
    """A wider, per-file tolerance must still catch a clearly short result."""
    from stitchcut.services.audio_validator import validate_merged_file

    inputs = []
    for i in range(3):
        p = tmp_path / f"in_{i}.mp3"
        _ffmpeg("-f", "lavfi", "-i", "sine=duration=2", "-c:a", "libmp3lame", str(p))
        inputs.append(p)
    short = tmp_path / "short.wav"
    _ffmpeg("-f", "lavfi", "-i", "sine=duration=5", "-c:a", "pcm_s16le", str(short))  # 6 s expected

    res = validate_merged_file(short, inputs, language="en")
    assert not res.is_valid, "a 1 s shortfall on a 3-file merge was accepted"
