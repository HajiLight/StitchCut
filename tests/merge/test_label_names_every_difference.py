"""The Merge tab names the difference that makes it convert, also beyond the first audio track.

Before, an M4A with two audio tracks next to a plain M4A said "Different stream parameters
(different stream parameters)": the check had found another number of tracks, but the label
looked at the first track only.  The same for a difference in a second track and in the
picture of films (resolution, frame rate, a file without picture).
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_merge_files
from tests.merge.test_merge_multiple_audio_tracks import two_tracks

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None or shutil.which("ffprobe") is None, reason="needs ffmpeg")


def run(*args: str) -> None:
    subprocess.run([FFMPEG, "-y", "-v", "error", *args], check=True, timeout=120)


def label(tmp_path: Path, files: list[Path]) -> str:
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.set_files(files)
    wait_for_merge_files(view)
    return view.lbl_compatibility.text()


def plain_m4a(path: Path) -> Path:
    run("-f", "lavfi", "-i", "sine=f=660:r=48000:d=1", "-ac", "1", "-c:a", "aac", str(path))
    return path


def film(path: Path, size: str, rate: int) -> Path:
    run("-f", "lavfi", "-i", f"testsrc=size={size}:rate={rate}:duration=1", "-f", "lavfi", "-i", "sine=d=1:r=48000",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path))
    return path


WORDS = {
    "pl": {"vague": "(różne parametry)", "tracks": "liczba ścieżek dźwięku: 2, 1", "second": "ścieżka dźwięku 2, kanały: 6, 2",
           "picture": ("rozdzielczość: 320x240, 640x480", "liczba klatek: 25, 30 kl./s"), "no_picture": "liczba ścieżek obrazu: 1, 0"},
    "en": {"vague": "(different stream parameters)", "tracks": "audio tracks: 2, 1", "second": "audio track 2, channels: 6, 2",
           "picture": ("resolution: 320x240, 640x480", "frame rate: 25, 30 fps"), "no_picture": "video tracks: 1, 0"},
}


@pytest.mark.parametrize("language", ["pl", "en"])
def test_another_number_of_audio_tracks_is_named(tmp_path, language):
    set_application_language(language)
    text = label(tmp_path, [two_tracks(tmp_path / "dwie.m4a", 440, 1000, ["-c:a", "aac"]), plain_m4a(tmp_path / "zwykly.m4a")])
    assert WORDS[language]["tracks"] in text and WORDS[language]["vague"] not in text, text


@pytest.mark.parametrize("language", ["pl", "en"])
def test_a_difference_in_the_second_track_is_named(tmp_path, language):
    set_application_language(language)
    other = tmp_path / "dwie_stereo.m4a"
    run("-f", "lavfi", "-i", "sine=f=440:r=48000:d=1", "-f", "lavfi", "-i", "sine=f=550:r=48000:d=1",
        "-map", "0:a", "-map", "1:a", "-ac:a:0", "1", "-ac:a:1", "2", "-c:a", "aac", str(other))
    text = label(tmp_path, [two_tracks(tmp_path / "dwie.m4a", 440, 1000, ["-c:a", "aac"]), other])
    assert WORDS[language]["second"] in text and WORDS[language]["vague"] not in text, text


@pytest.mark.parametrize("language", ["pl", "en"])
def test_differences_of_the_picture_are_named(tmp_path, language):
    set_application_language(language)
    text = label(tmp_path, [film(tmp_path / "a.mp4", "320x240", 25), film(tmp_path / "b.mp4", "640x480", 30)])
    assert all(w in text for w in WORDS[language]["picture"]) and WORDS[language]["vague"] not in text, text


@pytest.mark.parametrize("language", ["pl", "en"])
def test_a_file_without_picture_next_to_a_film_is_named(tmp_path, language):
    set_application_language(language)
    sound = tmp_path / "dzwiek.mp4"
    run("-f", "lavfi", "-i", "sine=d=1:r=48000", "-c:a", "aac", str(sound))
    text = label(tmp_path, [film(tmp_path / "a.mp4", "320x240", 25), sound])
    assert WORDS[language]["no_picture"] in text and WORDS[language]["vague"] not in text, text


def test_the_first_track_differences_are_named_as_before(tmp_path):
    set_application_language("en")
    first = plain_m4a(tmp_path / "a.m4a")
    other = tmp_path / "b.m4a"
    run("-f", "lavfi", "-i", "sine=f=660:r=44100:d=1", "-ac", "1", "-c:a", "aac", str(other))
    text = label(tmp_path, [first, other])
    assert "sample rate: 48000, 44100 Hz" in text and "audio tracks" not in text, text
