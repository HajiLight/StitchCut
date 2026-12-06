"""A file stored as floats with NaN, infinite or far too large samples is not taken, wherever it comes in.

Measured before (real FFmpeg, real tabs and queue, a float WAV with 1 to 128 such values):
the MP3 encoder crashed FFmpeg (0xC0000409), AAC and WMA stopped with an error, and the
others "succeeded" and passed the check: WAV, FLAC, AIFF and MKA with a click of full scale
for each bad value, a cut to WAV with the NaN kept in the file, OPUS with about 40 ms broken,
OGG with a burst of noise up to 1175 times louder than full scale.

Such a file is found when it comes into the program (added,
dropped, restored from the session) and the buttons stay blocked with a sentence naming it;
a task whose file was damaged after it was added ends with the same sentence, not a result.
Decision C1: a finite value of 1000 times full scale or more is damage too.  Measured: from 100
WMA stops with an error and MP3, OGG and OPUS get peaks 70-90 times full scale, from 1e10 MP3
crashes, from 1e20 AAC stops; float files of real sound stay around full scale.
"""

from __future__ import annotations

from array import array
import math
from pathlib import Path
import shutil
import struct
import subprocess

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
from stitchcut.services.queue_manager import QueueManager
from stitchcut.services.workspace import WorkspaceService
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.main_window import MainWindow
from stitchcut.ui.merge_view import MergeView
from tests.media_files import write_wav
from tests.qt_wait import pump_until, wait_for_cut_source, wait_for_merge_files
from tests.input_files.test_drop_and_file_lists_agree import _drop

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")

RATE, CHANNELS, FRAMES = 44100, 2, 44100


def float_wav(path: Path, bad: dict[int, float] | None = None, width: int = 4) -> Path:
    """A float WAV (32 or 64 bit) with the given values at the given sample positions."""
    samples = array("f" if width == 4 else "d",
                    (0.3 * math.sin(2 * math.pi * 440 * i / RATE) for i in range(FRAMES) for _ in range(CHANNELS)))
    for index, value in (bad or {}).items():
        samples[index] = value
    data = samples.tobytes()
    fmt = struct.pack("<HHIIHH", 3, CHANNELS, RATE, RATE * width * CHANNELS, width * CHANNELS, width * 8)
    path.write_bytes(
        b"RIFF" + struct.pack("<I", 4 + 8 + len(fmt) + 8 + len(data)) + b"WAVE"
        + b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(data)) + data
    )
    return path


MIDDLE = FRAMES // 2 * CHANNELS
DAMAGES = {
    "64 NaN": {i: float("nan") for i in range(MIDDLE, MIDDLE + 64 * CHANNELS)},
    "one NaN": {MIDDLE: float("nan")},
    "+Inf": {MIDDLE: float("inf")},
    "-Inf": {MIDDLE + 1: float("-inf")},
    "NaN first": {0: float("nan"), 1: float("nan")},
    "1e30": {MIDDLE: 1e30},
    "exactly 1000": {MIDDLE: 1000.0},
    "-5000": {MIDDLE + 1: -5000.0},
    "mixed": {MIDDLE: float("nan"), MIDDLE + 2: 1e6, MIDDLE + 4: float("-inf"), 3: -1e4},
}
WORDS = {"pl": ("uszkodzone próbki", "ponad 1000 razy pełna skala"), "en": ("damaged samples", "over 1000 times full scale")}


def merge_view(tmp_path: Path) -> MergeView:
    return MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))


def cut_view(tmp_path: Path) -> CutView:
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg_cut"))
    (tmp_path / "out").mkdir(exist_ok=True)
    view.txt_output_dir.setText(str(tmp_path / "out"))
    return view


def assert_merge_refuses(view: MergeView, name: str, count: int, language: str) -> None:
    text = view.lbl_compatibility.text()
    assert all(w in text for w in WORDS[language]) and f"{name}: {count}" in text, text
    assert not view.btn_merge_now.isEnabled() and not view.btn_add_to_queue.isEnabled()


def assert_cut_refuses(view: CutView, count: int, language: str) -> None:
    for text in (view.lbl_source_meta.text(), view.lbl_range_validation.text()):
        assert all(w in text for w in WORDS[language]) and str(count) in text, text
    assert not view.btn_cut_now.isEnabled()


# ---- counting ----------------------------------------------------------------------------- #

@pytest.mark.parametrize("damage", list(DAMAGES))
def test_every_kind_of_damage_is_counted(tmp_path, damage):
    from stitchcut.core.audio_metadata import count_damaged_samples

    path = float_wav(tmp_path / "x.wav", DAMAGES[damage])
    assert count_damaged_samples(probe_media_file(path)) == len(DAMAGES[damage])


def test_other_float_files_are_counted_too(tmp_path):
    from stitchcut.core.audio_metadata import count_damaged_samples

    """64-bit float WAV, float AIFF and float WavPack."""
    f64 = float_wav(tmp_path / "x64.wav", {MIDDLE: float("nan")}, width=8)
    assert count_damaged_samples(probe_media_file(f64)) == 1
    for ext, codec in (("aiff", "pcm_f32be"), ("wv", "wavpack")):
        out = tmp_path / f"x.{ext}"
        subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(f64), "-c:a", codec, "-sample_fmt", "flt" if ext == "aiff" else "fltp", str(out)],
                       check=True, timeout=60)
        assert count_damaged_samples(probe_media_file(out)) == 1, ext


def test_a_good_float_file_and_integer_files_have_none(tmp_path):
    from stitchcut.core.audio_metadata import count_damaged_samples

    assert count_damaged_samples(probe_media_file(float_wav(tmp_path / "ok.wav"))) == 0
    # Loud, but sound: up to just below 1000 times full scale.
    loud = float_wav(tmp_path / "loud.wav", {MIDDLE: 999.9, MIDDLE + 1: -999.9, 5: 4.0})
    assert count_damaged_samples(probe_media_file(loud)) == 0
    # Integer sound cannot hold such values: not even FFmpeg is asked.
    assert count_damaged_samples(probe_media_file(write_wav(tmp_path / "int.wav")), ffmpeg_bin="no_such_ffmpeg") == 0


# ---- the Merge tab ------------------------------------------------------------------------ #

@pytest.mark.parametrize("language", ["pl", "en"])
@pytest.mark.parametrize("damage", ["64 NaN", "+Inf", "1e30"])
def test_merge_tab_names_the_file_and_blocks(tmp_path, language, damage):
    set_application_language(language)
    view = merge_view(tmp_path)
    view.set_files([float_wav(tmp_path / "zly.wav", DAMAGES[damage]), write_wav(tmp_path / "b.wav", channels=2)])
    wait_for_merge_files(view)
    assert_merge_refuses(view, "zly.wav", len(DAMAGES[damage]), language)
    assert all(w in view.table_files.item(0, 1).toolTip() for w in WORDS[language])


def test_merge_tab_blocks_a_dropped_file(tmp_path):
    set_application_language("en")
    view = merge_view(tmp_path)
    _drop(view, [write_wav(tmp_path / "a.wav", channels=2), float_wav(tmp_path / "zly.wav", DAMAGES["one NaN"])])
    wait_for_merge_files(view)
    assert_merge_refuses(view, "zly.wav", 1, "en")


def test_a_good_float_file_still_merges(tmp_path):
    view = merge_view(tmp_path)
    view.set_files([float_wav(tmp_path / "ok.wav"), write_wav(tmp_path / "b.wav", channels=2)])
    wait_for_merge_files(view)
    assert view.btn_merge_now.isEnabled(), view.lbl_compatibility.text()


def test_a_repaired_file_is_taken_when_the_window_comes_back(tmp_path):
    view = merge_view(tmp_path)
    bad = float_wav(tmp_path / "zly.wav", DAMAGES["one NaN"])
    view.set_files([bad, write_wav(tmp_path / "b.wav", channels=2)])
    wait_for_merge_files(view)
    assert not view.btn_merge_now.isEnabled()
    float_wav(bad)  # repaired in place
    view.recheck_unreadable_files()
    wait_for_merge_files(view)
    assert view.btn_merge_now.isEnabled(), view.lbl_compatibility.text()


# ---- the Cut tab -------------------------------------------------------------------------- #

@pytest.mark.parametrize("language", ["pl", "en"])
def test_cut_tab_blocks_also_a_cut_to_wav(tmp_path, language):
    """A cut to WAV kept the NaN in the result."""
    set_application_language(language)
    view = cut_view(tmp_path)
    view.set_source(float_wav(tmp_path / "zly.wav", DAMAGES["64 NaN"]))
    wait_for_cut_source(view)
    view.chk_fmt_wav.setChecked(True)
    assert_cut_refuses(view, 128, language)


def test_cut_tab_blocks_a_dropped_file(tmp_path):
    set_application_language("en")
    view = cut_view(tmp_path)
    _drop(view, [float_wav(tmp_path / "zly.wav", DAMAGES["-5000"])])
    wait_for_cut_source(view)
    assert_cut_refuses(view, 1, "en")


def test_a_good_float_file_still_cuts(tmp_path):
    view = cut_view(tmp_path)
    view.set_source(float_wav(tmp_path / "ok.wav"))
    wait_for_cut_source(view)
    assert view.btn_cut_now.isEnabled(), view.lbl_range_validation.text()


# ---- the restored session ----------------------------------------------------------------- #

def test_a_restored_session_blocks_both_tabs(tmp_path):
    set_application_language("en")
    bad = float_wav(tmp_path / "zly.wav", DAMAGES["64 NaN"])
    ws = WorkspaceService(config_dir=tmp_path / "data")
    state = ws.load()
    state.settings.startup_mode = "restore_session"
    state.merge_view.file_paths = [bad, write_wav(tmp_path / "b.wav", channels=2)]
    state.cut_view.source_path = bad
    ws.save(state)
    win = MainWindow(config_dir=tmp_path / "data")
    try:
        wait_for_merge_files(win.merge_view)
        wait_for_cut_source(win.cut_view)
        assert_merge_refuses(win.merge_view, "zly.wav", 128, "en")
        assert_cut_refuses(win.cut_view, 128, "en")
    finally:
        win.queue_manager.shutdown()
        win.deleteLater()


# ---- a task whose file was damaged after it was added ------------------------------------- #

def _run(qm: QueueManager, task: TaskItem) -> TaskItem:
    task = qm.get_task(qm.add_task(task))
    qm.start_queue()
    assert pump_until(lambda: task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) and not qm.is_running, 60)
    return task


@pytest.mark.parametrize("language", ["pl", "en"])
@pytest.mark.parametrize("target", ["wav", "flac", "ogg"])
def test_a_merge_task_whose_file_was_damaged_later_fails_with_the_sentence(tmp_path, language, target):
    set_application_language(language)
    later = float_wav(tmp_path / "pozniej.wav")
    other = write_wav(tmp_path / "b.wav", channels=2)
    out = tmp_path / "out" / f"wynik.{target}"
    out.parent.mkdir()
    qm = QueueManager(config_dir=tmp_path / "cfg")
    task = TaskItem(task_id="", task_type=TaskType.MERGE, source_description="[2]", target_description=out.name, output_path=out,
                    merge_config=MergeTaskConfig(input_paths=(later, other), output_path=out, target_format=target))
    float_wav(later, DAMAGES["64 NaN"])
    done = _run(qm, task)
    assert done.status is TaskStatus.FAILED
    first_line = done.error_message.splitlines()[0]
    assert "pozniej.wav" in first_line and all(w in first_line for w in WORDS[language]), first_line
    assert list(out.parent.iterdir()) == []  # no result, no leftover


@pytest.mark.parametrize("fmt", [AudioOutputFormat.WAV, AudioOutputFormat.ORIGINAL, AudioOutputFormat.FLAC])
def test_a_cut_task_whose_file_was_damaged_later_fails_with_the_sentence(tmp_path, fmt):
    set_application_language("en")
    source = float_wav(tmp_path / "pozniej.wav")
    out = tmp_path / "out" / f"cut.{'wav' if fmt is AudioOutputFormat.ORIGINAL else fmt.value}"
    out.parent.mkdir()
    qm = QueueManager(config_dir=tmp_path / "cfg")
    config = CutTaskConfig(source_path=source, time_range=TimeRange(0.2, 0.8), output_path=out,
                           cut_mode=CutMode.ORIGINAL if fmt is AudioOutputFormat.ORIGINAL else CutMode.AUDIO_EXTRACT,
                           output_config=AudioOutputConfig(format=fmt))
    task = TaskItem(task_id="", task_type=TaskType.CUT, source_description=source.name, target_description=out.name,
                    output_path=out, cut_config=config)
    float_wav(source, DAMAGES["exactly 1000"])
    done = _run(qm, task)
    assert done.status is TaskStatus.FAILED
    assert "pozniej.wav" in done.error_message.splitlines()[0] and "damaged samples" in done.error_message
    assert list(out.parent.iterdir()) == []
