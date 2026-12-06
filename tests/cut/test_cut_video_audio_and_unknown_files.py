"""Cutting: only what can really be cut is offered, and what is offered works.

- A film whose sound is shorter than its picture.  A cut keeps the time of the film, up to its
  end: where the film has no sound, the cut has silence (before, a range past the sound was
  refused and "to the end" ended with the sound).
- A video without sound: there is nothing to cut.
- A file with no extension, or one FFmpeg cannot write: the result takes its extension
  from the codec, instead of FFmpeg failing on the name.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import TaskStatus
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from tests.qt_wait import pump_until, wait_for_cut_source
from tests.merge.test_merge_mixed_params_content import AMP, decode, fragment_tone, video_without_audio

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="ffmpeg not available")

TONE_16BIT = AMP * 32768


def film(path: Path, picture_seconds: float = 10.0, sound_seconds: float = 4.0, audio_args: tuple[str, ...] = ("-c:a", "aac")) -> Path:
    """Picture and a 440 Hz sound that really is shorter than the picture."""
    subprocess.run(
        [FFMPEG, "-y", "-v", "error",
         "-f", "lavfi", "-i", f"testsrc=size=64x64:rate=10:duration={picture_seconds}",
         "-f", "lavfi", "-i", f"aevalsrc={AMP}*sin(2*PI*440*t):s=48000:c=mono:d={sound_seconds}",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", *audio_args, str(path)],
        check=True, timeout=120,
    )
    return path


def open_in_cut_view(tmp_path: Path, source: Path) -> CutView:
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.txt_output_dir.setText(str(tmp_path / "out"))
    (tmp_path / "out").mkdir(exist_ok=True)
    view.set_source(source)
    wait_for_cut_source(view)
    return view


def cut_now(view: CutView) -> Path:
    assert view.btn_cut_now.isEnabled(), view.lbl_range_validation.text()
    view.btn_cut_now.click()
    tasks = view.queue_manager.get_tasks()
    assert pump_until(
        lambda: all(t.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) for t in tasks)
        and not view.queue_manager._process_runner.is_running,
        120,
    )
    task = tasks[-1]
    assert task.status == TaskStatus.COMPLETED, task.error_message
    return task.cut_config.output_path


# ---- Sound shorter than the picture ------------------------------------------------- #

@pytest.mark.parametrize("ext", ["mp4", "mkv", "mov"])
def test_range_behind_the_end_of_the_sound_is_silence_of_the_film(tmp_path, ext):
    set_application_language("en")
    view = open_in_cut_view(tmp_path, film(tmp_path / f"film.{ext}"))
    view.chk_to_end.setChecked(False)
    view.txt_start_time.setText("00:00:06")
    view.txt_end_time.setText("00:00:09")

    assert "ends at 00:00:04" in view.lbl_range_validation.text()
    assert "silence" in view.lbl_range_validation.text()
    dec = decode(cut_now(view))
    assert abs(dec.frames / dec.rate - 3.0) < 0.001
    assert not any(dec.samples)


@pytest.mark.parametrize("ext", ["mp4", "mkv", "mov"])
def test_cut_to_the_end_reaches_the_end_of_the_film(tmp_path, ext):
    view = open_in_cut_view(tmp_path, film(tmp_path / f"film.{ext}"))
    view.txt_start_time.setText("00:00:02")
    view.chk_to_end.setChecked(True)

    dec = decode(cut_now(view))  # fails when validation compares it with the sound alone

    assert abs(dec.frames / dec.rate - 8.0) < 0.1
    assert abs(fragment_tone(dec, 0, 440.0, 0.0, 1.8) - TONE_16BIT) < TONE_16BIT * 0.1
    assert not any(dec.channel(0, 2.1))  # the film has no sound there


def test_range_inside_the_sound_is_cut(tmp_path):
    view = open_in_cut_view(tmp_path, film(tmp_path / "film.mp4"))
    view.chk_to_end.setChecked(False)
    view.txt_start_time.setText("00:00:01")
    view.txt_end_time.setText("00:00:03")

    dec = decode(cut_now(view))

    assert abs(dec.frames / dec.rate - 2.0) < 0.1


def test_length_shown_and_offered_is_the_length_of_the_film(tmp_path):
    set_application_language("en")
    view = open_in_cut_view(tmp_path, film(tmp_path / "film.mp4"))
    assert view.txt_end_time.text().startswith("00:00:10")
    assert "Duration: 00:00:10" in view.lbl_source_meta.text()


def test_probe_knows_the_length_of_the_sound_in_matroska(tmp_path):
    meta = probe_media_file(film(tmp_path / "film.mkv"))
    assert abs(meta.duration - 10.0) < 0.2
    assert abs(meta.sound_duration - 4.0) < 0.1


def test_file_without_picture_keeps_its_own_length(tmp_path):
    source = tmp_path / "a.wav"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=3", str(source)], check=True, timeout=60)
    meta = probe_media_file(source)
    assert meta.sound_duration == meta.duration


# ---- A video without sound ---------------------------------------------------------- #

@pytest.mark.parametrize("language, expected", [("en", "no audio"), ("pl", "nie ma dźwięku")])
def test_video_without_sound_cannot_be_cut(tmp_path, language, expected):
    set_application_language(language)
    view = open_in_cut_view(tmp_path, video_without_audio(tmp_path / "v.mp4", seconds=2.0))

    assert not view.btn_cut_now.isEnabled()
    assert not view.btn_add_to_queue.isEnabled()
    assert not view.btn_paste_ranges.isEnabled()
    assert expected in view.lbl_range_validation.text().lower(), view.lbl_range_validation.text()


# ---- No extension, or one FFmpeg cannot write --------------------------------------- #

@pytest.mark.parametrize(
    "name, codec_args, source_format, result_ext",
    [
        ("noext", ["-c:a", "pcm_s16le"], "wav", ".wav"),
        ("sound.xyz", ["-c:a", "pcm_s16le"], "wav", ".wav"),
        ("flacdata", ["-c:a", "flac"], "flac", ".flac"),
        ("sound.xyz", ["-c:a", "libmp3lame"], "mp3", ".mp3"),
        ("noext", ["-c:a", "aac"], "ipod", ".m4a"),
    ],
)
def test_unknown_extension_gets_one_from_the_codec(tmp_path, name, codec_args, source_format, result_ext):
    source = tmp_path / name
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"aevalsrc={AMP}*sin(2*PI*440*t):s=44100:c=mono:d=3",
         *codec_args, "-f", source_format, str(source)],
        check=True, timeout=60,
    )
    view = open_in_cut_view(tmp_path, source)
    view.chk_to_end.setChecked(False)
    view.txt_start_time.setText("00:00:01")
    view.txt_end_time.setText("00:00:02")
    assert result_ext in view.lbl_filename_preview.text()

    result = cut_now(view)

    assert result.suffix == result_ext
    dec = decode(result)
    assert abs(fragment_tone(dec, 0, 440.0, 0.1, 0.9) - TONE_16BIT) < TONE_16BIT * 0.1
    assert abs(dec.frames / dec.rate - 1.0) < 0.1


def test_wav_without_extension_is_still_cut_to_the_sample(tmp_path):
    source = tmp_path / "noext"
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"aevalsrc={AMP}*sin(2*PI*440*t):s=44100:c=mono:d=3",
         "-c:a", "pcm_s16le", "-f", "wav", str(source)],
        check=True, timeout=60,
    )
    view = open_in_cut_view(tmp_path, source)
    view.chk_to_end.setChecked(False)
    view.txt_start_time.setText("00:00:01")
    view.txt_end_time.setText("00:00:02.5")

    dec = decode(cut_now(view))

    assert dec.frames == int(1.5 * 44100)


def test_text_file_with_unknown_extension_is_not_offered(tmp_path):
    source = tmp_path / "notes.xyz"
    source.write_text("this is not a sound", encoding="utf-8")
    view = open_in_cut_view(tmp_path, source)
    assert not view.btn_cut_now.isEnabled()
