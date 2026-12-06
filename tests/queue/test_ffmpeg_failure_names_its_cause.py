"""A failed FFmpeg run: the sentence names FFmpeg's cause, and the details start at a whole line.

Redteam 3, B-12 (with B-02 and B-04): the details were the last 1000 characters of FFmpeg's
output, cut in the middle of a line ("?] for help", the middle of a path), and the sentence for
the user only said "the cause is in the details" while the cause ("[wavpack] invalid block
size", "Error opening output") was further down.  Real FFmpeg, real failures.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.models import CutTaskConfig, TaskItem, TaskStatus, TaskType, TimeRange
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.process_runner import ffmpeg_cause, log_tail
from stitchcut.services import queue_manager
from stitchcut.services.queue_manager import QueueManager
from tests.qt_wait import pump_until

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")


def wavpack_source(path: Path) -> Path:
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=duration=2", "-c:a", "wavpack", str(path)], check=True)
    return path


def test_a_cut_ffmpeg_refuses_says_why_in_the_sentence(tmp_path, monkeypatch):
    set_application_language("en")
    source = wavpack_source(tmp_path / "idx.wv")
    qm = QueueManager(config_dir=tmp_path / "cfg")
    # FFmpeg's wavpack encoder refuses blocks under 128 samples.  Short "Original" WavPack cuts
    # work since redteam 3, B-02 (51d761d), so the same refusal is asked for here by a block size
    # of 2 samples before the output: a real FFmpeg failure with a long log.
    real_build = queue_manager.build_cut_command

    def with_a_refused_block_size(*args, **kwargs):
        cmd = real_build(*args, **kwargs)
        return dataclasses.replace(cmd, args=[*cmd.args[:-1], "-frame_size", "2", cmd.args[-1]])

    monkeypatch.setattr(queue_manager, "build_cut_command", with_a_refused_block_size)
    qm.add_task(TaskItem("t1", TaskType.CUT, "idx", "x.wv", cut_config=CutTaskConfig(
        source_path=source, time_range=TimeRange(0.5, 1.5), output_path=tmp_path / "out" / "x.wv")))
    qm.start_queue()
    task = qm.get_task("t1")
    assert pump_until(lambda: task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) and not qm.has_live_process, 60)
    assert task.status is TaskStatus.FAILED
    sentence, _, rest = task.error_message.partition("\n")
    assert sentence.startswith("FFmpeg could not process the files and nothing was saved.")
    assert "FFmpeg: [wavpack] invalid block size" in sentence, sentence
    assert " @ 0" not in sentence, "no object addresses in the sentence"
    details = rest.split("Details: ", 1)[1].rstrip()
    stderr = task.stderr_log.rstrip()
    assert len(stderr) > 1000, "a log long enough to be cut"
    assert stderr.endswith(details)
    start = len(stderr) - len(details)
    assert start == 0 or stderr[start - 1] == "\n", f"cut inside a line: {details[:60]!r}"


def test_a_folder_that_cannot_be_opened(tmp_path):
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-f", "lavfi", "-i", "sine=d=0.1", "-y", str(tmp_path / "nie_ma" / "x.wav")],
        capture_output=True, text=True,
    )
    cause = ffmpeg_cause(result.stderr)
    assert cause.startswith("[out#0/wav] Error opening output"), cause


@pytest.mark.parametrize(
    "stderr, cause",
    [
        ("Press [q] to stop, [?] for help\n[wavpack @ 000001f2a3b4c5d6] invalid block size: 4\n"
         "[af#0:0 @ 000001f2a3b4c5d7] Error sending frames to consumers: Invalid argument\nConversion failed!\n",
         "[wavpack] invalid block size: 4"),
        ("Input #0, wav\n[wav @ 0x55d0aa] Invalid data found before the start\nPress [q] to stop\n"
         "[out#0/mp3 @ 0x55d0bb] Error opening output out.mp3: Permission denied\n",
         "[out#0/mp3] Error opening output out.mp3: Permission denied"),
        ("Press [q] to stop\nTask finished with error code: -22\nConversion failed!\n", None),
        ("", None),
    ],
)
def test_the_cause(stderr, cause):
    assert ffmpeg_cause(stderr) == cause


def test_a_long_cause_is_shortened():
    cause = ffmpeg_cause("[out#0/wav @ 0x1234567] Error opening output " + "x" * 300 + ".wav: Invalid argument")
    assert len(cause) <= 110 and cause.endswith("…")


@pytest.mark.parametrize("limit", [5, 30, 1000])
def test_the_tail_starts_at_a_line(limit):
    text = "".join(f"line {i:03d} {'y' * 20}\n" for i in range(100))
    tail = log_tail(text, limit)
    assert text.endswith(tail)
    assert tail.startswith("line ")
    assert len(tail) <= max(limit, len(text.splitlines()[-1]) + 1)


def test_a_short_log_is_whole_and_one_long_line_is_whole():
    assert log_tail("abc\ndef\n", 1000) == "abc\ndef\n"
    long_line = "z" * 3000
    assert log_tail("start\n" + long_line, 1000) == long_line
