"""A file cut off in the middle (its header promises more sound than it holds) is refused before work.

Measured before (real FFmpeg, a 10 s file cut to half its bytes next to a normal 3 s file):
an M4A first in a merge gave "Completed" and "same packets" with a gap of 5.15 s in the times
of the result (header 13.02 s, sound 7.88 s); MP3 and FLAC failed the check of the result with
"differs by 4.98 s" / "5.29 s" without naming the file.  Now the task stops before FFmpeg with
a sentence that names the file and both lengths.  Complete files of 21 formats end their audio
data at most 0.023 s before their header says, far within the 0.25 s margin.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import check_for_incomplete_file, IncompleteFileError
from stitchcut.core.models import (
    AudioOutputConfig,
    AudioOutputFormat,
    CutMode,
    CutTaskConfig,
    MergeTaskConfig,
    TaskItem,
    TaskStatus,
    TaskType,
    TimeRange,
)
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.queue_manager import QueueManager
from tests.qt_wait import pump_until

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")

FORMATS = {
    "m4a": ["-c:a", "aac", "-movflags", "+faststart"],
    "mp3": ["-c:a", "libmp3lame", "-b:a", "128k"],
    "flac": ["-c:a", "flac"],
}
COMPLETE = {
    **FORMATS,
    "opus": ["-c:a", "libopus"],
    "ogg": ["-c:a", "libvorbis"],
    "wma": ["-c:a", "wmav2"],
    "wv": ["-c:a", "wavpack"],
    "mka": ["-c:a", "aac"],
    "wav": ["-c:a", "pcm_s16le"],
}


def tone(path: Path, seconds: float, args: list[str], freq: int = 440) -> Path:
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=f={freq}:d={seconds}:r=44100", "-ac", "1",
                    *args, str(path)], check=True, timeout=120)
    return path


def cut_off(path: Path) -> Path:
    data = path.read_bytes()
    path.write_bytes(data[: len(data) // 2])
    return path


def _run(qm: QueueManager, task: TaskItem) -> TaskItem:
    task = qm.get_task(qm.add_task(task))
    qm.start_queue()
    assert pump_until(lambda: task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) and not qm.is_running, 60)
    return task


@pytest.mark.parametrize("ext", sorted(COMPLETE))
@pytest.mark.parametrize("seconds", [0.05, 7.3])
def test_complete_files_are_taken(tmp_path, ext, seconds):
    check_for_incomplete_file(tone(tmp_path / f"a.{ext}", seconds, COMPLETE[ext]))


@pytest.mark.parametrize("ext", sorted(FORMATS))
def test_a_file_cut_in_half_is_found(tmp_path, ext):
    path = cut_off(tone(tmp_path / f"a.{ext}", 10, FORMATS[ext]))
    with pytest.raises(IncompleteFileError) as caught:
        check_for_incomplete_file(path)
    assert caught.value.header_seconds == pytest.approx(10.0, abs=0.05)
    assert 4.0 < caught.value.data_seconds < 6.0


@pytest.mark.parametrize("language, words", [("en", ("incomplete", "10.0 s")), ("pl", ("niepełny", "10,0 s"))])
@pytest.mark.parametrize("ext", sorted(FORMATS))
@pytest.mark.parametrize("first", [True, False])
def test_a_merge_with_a_file_cut_in_half_stops_before_work_and_names_it(tmp_path, ext, first, language, words):
    set_application_language(language)
    cut = cut_off(tone(tmp_path / f"uciety.{ext}", 10, FORMATS[ext]))
    other = tone(tmp_path / f"drugi.{ext}", 3, FORMATS[ext], freq=1000)
    out = tmp_path / "out" / f"wynik.{ext}"
    out.parent.mkdir()
    files = (cut, other) if first else (other, cut)
    task = TaskItem(task_id="", task_type=TaskType.MERGE, source_description="[2]", target_description=out.name, output_path=out,
                    merge_config=MergeTaskConfig(input_paths=files, output_path=out, target_format="auto"))
    done = _run(QueueManager(config_dir=tmp_path / "cfg"), task)
    assert done.status is TaskStatus.FAILED
    first_line = done.error_message.splitlines()[0]
    assert cut.name in first_line and all(w in first_line for w in words), first_line
    assert list(out.parent.iterdir()) == []  # no result, no leftover


def test_a_cut_of_a_file_cut_in_half_stops_before_work(tmp_path):
    set_application_language("en")
    source = cut_off(tone(tmp_path / "uciety.mp3", 10, FORMATS["mp3"]))
    out = tmp_path / "out" / "kawalek.wav"
    out.parent.mkdir()
    config = CutTaskConfig(source_path=source, time_range=TimeRange(1.0, 2.0), output_path=out,
                           cut_mode=CutMode.AUDIO_EXTRACT, output_config=AudioOutputConfig(format=AudioOutputFormat.WAV))
    task = TaskItem(task_id="", task_type=TaskType.CUT, source_description=source.name, target_description=out.name,
                    output_path=out, cut_config=config)
    done = _run(QueueManager(config_dir=tmp_path / "cfg"), task)
    assert done.status is TaskStatus.FAILED
    assert "uciety.mp3" in done.error_message.splitlines()[0] and "incomplete" in done.error_message
