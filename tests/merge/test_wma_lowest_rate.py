"""WMA below 8000 Hz is refused at once, as a result and as a file, in both tabs and in the queue.

Measured on the FFmpeg the tests run with (100 Hz to 48 kHz): FFmpeg's WMA decoder leaves out the
first frame of a file, 512 samples up to 16 kHz.  At 8 kHz that is 64 ms, about as much as at
44.1 kHz (2048 samples, 46 ms); at 4 kHz 128 ms, at 1 kHz half a second, and under 500 Hz a file
shorter than a second decoded to nothing, so a merge of such files ended in an empty result.
The plan refuses below 8000 Hz (a result: with the hint WAV, as for
the other limits); WMA from 8 to 48 kHz works as before.
"""

from __future__ import annotations

import math
from pathlib import Path
import shutil
import subprocess
import wave

import pytest

from stitchcut.core.audio_metadata import probe_media_file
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
from stitchcut.services.audio_validator import validate_merge_result
from stitchcut.services.conversion_plan import build_conversion_plan
from stitchcut.services.ffmpeg_builder import build_cut_command, build_merge_command
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import pump_until, wait_for_cut_source, wait_for_merge_files

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")


def tone(path: Path, rate: int, channels: int = 1, seconds: float = 1.0) -> Path:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(int(8000 * math.sin(2 * math.pi * 300 * i / rate)).to_bytes(2, "little", signed=True) * channels
                               for i in range(int(rate * seconds))))
    return path


def wma(path: Path, rate: int, channels: int = 1, seconds: float = 1.0) -> Path:
    src = tone(path.with_suffix(".src.wav"), rate, channels, seconds)
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(src), "-c:a", "wmav2", str(path)], check=True, timeout=60)
    src.unlink()
    return path


# ---- the plan ------------------------------------------------------------------------------ #

@pytest.mark.parametrize("rate", [100, 1000, 4000, 7999])
@pytest.mark.parametrize("language", ["pl", "en"])
def test_a_wma_result_below_8000_hz_is_refused_with_the_hint_wav(tmp_path, rate, language):
    files = [tone(tmp_path / "a.wav", rate), tone(tmp_path / "b.wav", rate, 2)]
    plan = build_conversion_plan([probe_media_file(f) for f in files], "wma", tmp_path / "o.wma")
    text = plan.unsupported_rate_text(language)
    assert f"{rate} Hz" in text and "8000 Hz" in text and "WMA" in text and "WAV" in text, text
    with pytest.raises(ValueError):
        build_merge_command(MergeTaskConfig(input_paths=tuple(files), output_path=tmp_path / "o.wma", target_format="wma"),
                            temp_dir=tmp_path)


@pytest.mark.parametrize("rate", [100, 4000, 7999])
@pytest.mark.parametrize("target", ["wav", "flac", "mp3", "auto"])
def test_a_wma_file_below_8000_hz_is_refused_whatever_the_target(tmp_path, rate, target):
    low = wma(tmp_path / "niski.wma", rate)
    files = [tone(tmp_path / "a.wav", rate), low] if target != "auto" else [low, tone(tmp_path / "a.wav", rate)]
    plan = build_conversion_plan([probe_media_file(f) for f in files], target)
    for language in ("pl", "en"):
        text = plan.unsupported_rate_text(language)
        assert "niski.wma" in text and f"{rate} Hz" in text and "8000 Hz" in text, text
    assert f"{round(512 / rate * 1000)} ms" in plan.unsupported_rate_text("en")


@pytest.mark.parametrize("rate", [8000, 11025, 16000, 22050, 32000, 44100, 48000])
def test_wma_at_usual_rates_still_merges_and_passes_the_check(tmp_path, rate):
    first = wma(tmp_path / "a.wma", rate, 2, 1.3)
    files = [first, tone(tmp_path / "b.wav", rate, 1, 0.9)]
    out = tmp_path / "out.wma"
    cmd = build_merge_command(MergeTaskConfig(input_paths=tuple(files), output_path=out, target_format="auto"), temp_dir=tmp_path)
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    result = validate_merge_result(out, files, stream_copied=cmd.stream_copied, language="en")
    assert result.is_valid, result.error_message
    assert probe_media_file(out).primary_audio.sample_rate == rate


@pytest.mark.parametrize("rate", [8000, 44100])
def test_wma_at_usual_rates_still_cuts(tmp_path, rate):
    source = wma(tmp_path / "s.wma", rate, 2, 3.0)
    for fmt, ext in ((AudioOutputFormat.ORIGINAL, "wma"), (AudioOutputFormat.WAV, "wav"), (AudioOutputFormat.MP3, "mp3")):
        out = tmp_path / f"o.{ext}"
        config = CutTaskConfig(source_path=source, time_range=TimeRange(0.5, 2.0), output_path=out,
                               cut_mode=CutMode.ORIGINAL if fmt is AudioOutputFormat.ORIGINAL else CutMode.AUDIO_EXTRACT,
                               output_config=AudioOutputConfig(format=fmt))
        subprocess.run(build_cut_command(config, source_metadata=probe_media_file(source)).args, check=True, capture_output=True, timeout=120)
        assert out.stat().st_size > 0


# ---- the tabs ------------------------------------------------------------------------------ #

@pytest.mark.parametrize("language", ["pl", "en"])
def test_the_merge_tab_refuses_at_once(tmp_path, language):
    set_application_language(language)
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.set_files([wma(tmp_path / "niski.wma", 4000), tone(tmp_path / "b.wav", 4000, 2)])
    wait_for_merge_files(view)
    text = view.lbl_compatibility.text()
    assert "niski.wma" in text and "4000 Hz" in text and "8000 Hz" in text and "128 ms" in text, text
    assert not view.btn_merge_now.isEnabled() and not view.btn_add_to_queue.isEnabled()


def test_the_merge_tab_takes_wma_at_8000_hz(tmp_path):
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.set_files([wma(tmp_path / "a.wma", 8000), tone(tmp_path / "b.wav", 8000, 2)])
    wait_for_merge_files(view)
    assert view.btn_merge_now.isEnabled(), view.lbl_compatibility.text()


@pytest.mark.parametrize("language", ["pl", "en"])
@pytest.mark.parametrize("fmt", ["original", "wav", "mp3"])
def test_the_cut_tab_refuses_at_once(tmp_path, language, fmt):
    set_application_language(language)
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    (tmp_path / "out").mkdir()
    view.txt_output_dir.setText(str(tmp_path / "out"))
    view.set_source(wma(tmp_path / "niski.wma", 2000, 1, 3.0))
    wait_for_cut_source(view)
    for name in ("original", "wav", "flac", "mp3", "m4a", "opus"):
        getattr(view, f"chk_fmt_{name}").setChecked(name == fmt)
    text = view.lbl_range_validation.text()
    assert "niski.wma" in text and "2000 Hz" in text and "8000 Hz" in text, text
    assert not view.btn_cut_now.isEnabled()


def test_the_cut_tab_takes_wma_at_8000_hz(tmp_path):
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    (tmp_path / "out").mkdir()
    view.txt_output_dir.setText(str(tmp_path / "out"))
    view.set_source(wma(tmp_path / "a.wma", 8000, 1, 3.0))
    wait_for_cut_source(view)
    assert view.btn_cut_now.isEnabled(), view.lbl_range_validation.text()


# ---- a task from the saved queue ----------------------------------------------------------- #

def _run(qm: QueueManager, task: TaskItem) -> TaskItem:
    task = qm.get_task(qm.add_task(task))
    qm.start_queue()
    assert pump_until(lambda: task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) and not qm.is_running, 60)
    return task


def test_a_queued_merge_with_such_a_file_fails_with_the_sentence(tmp_path):
    set_application_language("en")
    out = tmp_path / "out" / "wynik.wav"
    out.parent.mkdir()
    files = (wma(tmp_path / "niski.wma", 4000), tone(tmp_path / "b.wav", 4000))
    task = _run(QueueManager(config_dir=tmp_path / "cfg"), TaskItem(
        task_id="", task_type=TaskType.MERGE, source_description="[2]", target_description=out.name, output_path=out,
        merge_config=MergeTaskConfig(input_paths=files, output_path=out, target_format="wav")))
    assert task.status is TaskStatus.FAILED
    first = task.error_message.splitlines()[0]
    assert "niski.wma" in first and "8000 Hz" in first, first
    assert list(out.parent.iterdir()) == []


def test_a_queued_merge_to_wma_below_8000_hz_fails_with_the_sentence(tmp_path):
    set_application_language("pl")
    out = tmp_path / "out" / "wynik.wma"
    out.parent.mkdir()
    files = (tone(tmp_path / "a.wav", 4000), tone(tmp_path / "b.wav", 4000, 2))
    task = _run(QueueManager(config_dir=tmp_path / "cfg"), TaskItem(
        task_id="", task_type=TaskType.MERGE, source_description="[2]", target_description=out.name, output_path=out,
        merge_config=MergeTaskConfig(input_paths=files, output_path=out, target_format="wma")))
    assert task.status is TaskStatus.FAILED
    first = task.error_message.splitlines()[0]
    assert "4000 Hz" in first and "8000 Hz" in first and "WAV" in first, first
    assert list(out.parent.iterdir()) == []


def test_a_queued_cut_of_such_a_file_fails_with_the_sentence(tmp_path):
    set_application_language("en")
    source = wma(tmp_path / "niski.wma", 4000, 1, 3.0)
    out = tmp_path / "out" / "cut.wma"
    out.parent.mkdir()
    config = CutTaskConfig(source_path=source, time_range=TimeRange(0.5, 2.0), output_path=out,
                           cut_mode=CutMode.ORIGINAL, output_config=AudioOutputConfig(format=AudioOutputFormat.ORIGINAL))
    task = _run(QueueManager(config_dir=tmp_path / "cfg"), TaskItem(
        task_id="", task_type=TaskType.CUT, source_description=source.name, target_description=out.name,
        output_path=out, cut_config=config))
    assert task.status is TaskStatus.FAILED
    assert "niski.wma" in task.error_message.splitlines()[0] and "8000 Hz" in task.error_message
    assert list(out.parent.iterdir()) == []
