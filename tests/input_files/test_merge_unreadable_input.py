"""A merge input that ffprobe cannot read must stop the merge with a clear error.

Before the fix ``build_merge_command`` caught the probe failure and carried on:
- with mixed formats the unreadable file got a synthetic silent track (``anullsrc``)
  in the filtergraph, FFmpeg was started anyway and the user saw only FFmpeg's raw
  exit code;
- with identical extensions the file was silently left out of the compatibility
  check and written to the concat list, FFmpeg produced a file without it and only
  the post-merge validation rejected the result.

Silence is correct only for a file that was read successfully and really has no
audio stream; that case must keep working.

All tests use real FFmpeg/ffprobe and a real corrupt file (random bytes).
"""

from __future__ import annotations

import random
import shutil
import subprocess
from pathlib import Path

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import MergeTaskConfig, TaskItem, TaskStatus, TaskType
from stitchcut.services.ffmpeg_builder import build_merge_command
from stitchcut.services.queue_manager import QueueManager
from tests.qt_wait import pump_until, run_now

FFMPEG = shutil.which("ffmpeg")
requires_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")

# FFmpeg's text for AVERROR_INVALIDDATA, printed by ffprobe for the corrupt file.
FFPROBE_REASON = "Invalid data found when processing input"


def _ffmpeg(args: list[str]) -> None:
    subprocess.run([FFMPEG, "-y", "-v", "error", *args], check=True, timeout=120)


def _tone(path: Path, seconds: float = 1.0) -> Path:
    _ffmpeg(["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:duration={seconds}", str(path)])
    return path


def _corrupt(path: Path, first_byte: bytes = b"\0") -> Path:
    """A file with a media extension whose content no demuxer recognises."""
    path.write_bytes(first_byte + random.Random(1).randbytes(8191))
    return path


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


@requires_ffmpeg
@pytest.mark.parametrize(
    "good_name, out_name",
    [
        ("good.wav", "merged.flac"),  # mixed formats -> filter_complex branch
        ("good.mp3", "merged.mp3"),   # same extension -> concat demuxer branch
    ],
)
def test_unreadable_input_aborts_command_build_with_file_name_and_reason(tmp_path, good_name, out_name):
    good = _tone(tmp_path / good_name)
    broken = _corrupt(tmp_path / "broken.mp3")

    cfg = MergeTaskConfig(input_paths=(good, broken), output_path=tmp_path / out_name)
    try:
        cmd = build_merge_command(cfg, temp_dir=tmp_path)
    except RuntimeError as e:
        message = str(e)
    else:
        pytest.fail(
            "build_merge_command built a command for an input ffprobe cannot read:\n"
            + " ".join(cmd.args)
        )

    assert "broken.mp3" in message, message
    assert FFPROBE_REASON in message, message
    # Nothing was left behind for a command that will never run.
    assert not list(tmp_path.glob("concat_*.txt"))


@requires_ffmpeg
def test_damage_that_looks_like_a_song_text_is_not_one_second_of_silence(tmp_path):
    """FFmpeg takes a damaged file that begins with "[" for lyrics: no sound, no picture, no error."""
    broken = _corrupt(tmp_path / "broken.mp3", first_byte=b"[")
    with pytest.raises(RuntimeError, match=FFPROBE_REASON):
        probe_media_file(broken)
    with pytest.raises(RuntimeError, match="broken.mp3"):
        build_merge_command(MergeTaskConfig(input_paths=(_tone(tmp_path / "good.wav"), broken), output_path=tmp_path / "m.flac"), temp_dir=tmp_path)


@requires_ffmpeg
def test_queue_merge_with_unreadable_input_fails_before_ffmpeg_starts(tmp_path, qapp):
    good = _tone(tmp_path / "good.wav")
    broken = _corrupt(tmp_path / "broken.mp3")
    out = tmp_path / "merged.flac"

    qm = QueueManager(config_dir=tmp_path / "cfg")
    started: list[tuple] = []
    real_start = qm._process_runner.start

    def recording_start(*args, **kwargs):
        started.append(args)
        return real_start(*args, **kwargs)

    qm._process_runner.start = recording_start

    errors: list[tuple[str, str]] = []
    finished: list[TaskStatus] = []
    qm.task_error.connect(lambda tid, msg: errors.append((tid, msg)))
    qm.task_finished.connect(lambda t: finished.append(t.status))

    task = TaskItem(
        task_id="unreadable_merge",
        task_type=TaskType.MERGE,
        source_description="good.wav + broken.mp3",
        target_description=str(out),
        merge_config=MergeTaskConfig(input_paths=(good, broken), output_path=out, target_format="flac"),
    )
    task_id = run_now(qm, task)
    task = qm.get_task(task_id)  # the queue runs its own snapshot of the task
    assert pump_until(lambda: bool(finished), 60), f"task never finished, status={task.status}"
    # Let any (wrongly) started FFmpeg run report before inspecting the outcome.
    pump_until(lambda: not qm._process_runner.is_running, 30)

    assert finished == [TaskStatus.FAILED]
    assert task.status == TaskStatus.FAILED
    assert not started, "FFmpeg was started for a merge with an unreadable input"
    assert task.ffmpeg_command == []
    assert not out.exists()
    assert not list(tmp_path.glob("BLAD_WALIDACJI_*")), "a merge result was produced and rejected later"

    assert errors and errors[0][0] == "unreadable_merge"
    for msg in (task.error_message or "", errors[0][1]):
        assert "broken.mp3" in msg, msg
        assert FFPROBE_REASON in msg, msg


@requires_ffmpeg
def test_readable_video_without_audio_still_gets_silence(tmp_path):
    """Case (b): probe succeeds, the file just has no audio -> anullsrc, merge works."""
    video_only = tmp_path / "noaudio.mp4"
    _ffmpeg([
        "-f", "lavfi", "-i", "testsrc=size=64x64:rate=10:duration=0.5",
        "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video_only),
    ])
    with_audio = tmp_path / "tone.mp4"
    _ffmpeg([
        "-f", "lavfi", "-i", "testsrc=size=64x64:rate=10:duration=1.0",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.0",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(with_audio),
    ])

    cmd = build_merge_command(MergeTaskConfig(
        input_paths=(video_only, with_audio), output_path=tmp_path / "merged.mp4",
        target_format="mp4", use_filter_complex=True))

    filter_arg = cmd.args[cmd.args.index("-filter_complex") + 1]
    assert "[0:a]" not in filter_arg, filter_arg
    assert "anullsrc" in filter_arg, filter_arg

    proc = subprocess.run(cmd.args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding="utf-8", errors="replace", timeout=180)
    assert proc.returncode == 0, proc.stderr[-800:]
