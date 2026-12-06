"""A file with several audio tracks: the merge uses the track the table shows, the first one.

Without a choice FFmpeg takes the track it finds "best", here the one with most channels,
and the table's first track disappears from the result without a word.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.i18n.catalog import set_application_language
import stitchcut.services.ffmpeg_builder as builder
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_merge_files
from tests.merge.test_merge_mixed_params_content import (
    AMP,
    assert_close,
    decode,
    fragment_tone,
    merge_directly,
    merge_through_ui,
)

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")

TONE_16BIT = AMP * 32768
LOSSY_TOL = 0.10
LOSSLESS_TOL = 0.01
SECONDS = 1.0


def two_tracks(path: Path, first_freq: float, second_freq: float, codec_args: list[str], rate: int = 48000) -> Path:
    """First track: mono with its own tone.  Second track: 5.1, the one FFmpeg would prefer."""
    second = "|".join(f"{AMP}*sin(2*PI*{second_freq}*t)" for _ in range(6))
    subprocess.run(
        [FFMPEG, "-y", "-v", "error",
         "-f", "lavfi", "-i", f"aevalsrc={AMP}*sin(2*PI*{first_freq}*t):s={rate}:c=mono:d={SECONDS}",
         "-f", "lavfi", "-i", f"aevalsrc={second}:s=48000:c=5.1:d={SECONDS}",
         "-map", "0:a", "-map", "1:a", *codec_args, str(path)],
        check=True, timeout=120,
    )
    return path


def assert_first_tracks_in_result(result: Path, tol: float) -> None:
    dec = decode(result)
    assert dec.channels == 1, f"the result has {dec.channels} channels: not the track shown in the table"
    assert probe_media_file(result).audio_streams[0].channels == 1
    assert_close(fragment_tone(dec, 0, 440.0, 0.0, SECONDS), TONE_16BIT, tol, "first file")
    assert_close(fragment_tone(dec, 0, 1000.0, SECONDS, 2 * SECONDS), TONE_16BIT, tol, "second file")


@pytest.mark.parametrize(
    "ext, codec_args, tol",
    [
        (".m4a", ["-c:a", "aac", "-b:a", "128k"], LOSSY_TOL),
        (".mka", ["-c:a", "flac"], LOSSLESS_TOL),
        (".mkv", ["-c:a", "aac", "-b:a", "128k"], LOSSY_TOL),
    ],
)
def test_real_merge_tab_uses_the_first_track(tmp_path, ext, codec_args, tol):
    files = [
        two_tracks(tmp_path / f"a{ext}", 440.0, 3000.0, codec_args),
        two_tracks(tmp_path / f"b{ext}", 1000.0, 5000.0, codec_args),
    ]
    done = merge_through_ui(files, tmp_path / "out")
    assert_first_tracks_in_result(done.output, tol)


def test_the_copy_stays_a_copy(tmp_path):
    """Equal parameters still mean no encoding: the first track is copied.  (MKA: AAC from
    several files in M4A is encoded again, see test_merge_joints_of_lossy_copies.)"""
    files = [
        two_tracks(tmp_path / "a.mka", 440.0, 3000.0, ["-c:a", "aac", "-b:a", "128k"]),
        two_tracks(tmp_path / "b.mka", 1000.0, 5000.0, ["-c:a", "aac", "-b:a", "128k"]),
    ]
    args = merge_directly(files, tmp_path / "out.mka", use_filter_complex=False)
    assert args[args.index("-c") + 1] == "copy"
    assert_first_tracks_in_result(tmp_path / "out.mka", LOSSY_TOL)


def test_conversion_uses_the_first_track(tmp_path):
    files = [
        two_tracks(tmp_path / "a.m4a", 440.0, 3000.0, ["-c:a", "aac", "-b:a", "128k"]),
        two_tracks(tmp_path / "b.m4a", 1000.0, 5000.0, ["-c:a", "aac", "-b:a", "128k"]),
    ]
    merge_directly(files, tmp_path / "out.flac", target_format="flac")
    assert_first_tracks_in_result(tmp_path / "out.flac", LOSSY_TOL)


def test_very_long_list_uses_the_first_track(tmp_path, monkeypatch):
    """Above the command-line limit, different inputs are opened inside a filter script."""
    monkeypatch.setattr(builder, "_MAX_COMMAND_LINE", 100)
    files = [
        two_tracks(tmp_path / "a.m4a", 440.0, 3000.0, ["-c:a", "aac", "-b:a", "128k"]),
        two_tracks(tmp_path / "b.m4a", 1000.0, 5000.0, ["-c:a", "aac", "-b:a", "128k"], rate=44100),
    ]
    args = merge_directly(files, tmp_path / "out.flac", target_format="flac")
    assert "-/filter_complex" in args
    assert_first_tracks_in_result(tmp_path / "out.flac", LOSSY_TOL)


@pytest.mark.parametrize("language, expected", [("en", "first audio track"), ("pl", "pierwsza ścieżka dźwięku")])
def test_label_says_only_the_first_track_is_used(tmp_path, language, expected):
    set_application_language(language)
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.retranslate_ui()
    view.set_files([
        two_tracks(tmp_path / "a.m4a", 440.0, 3000.0, ["-c:a", "aac", "-b:a", "128k"]),
        two_tracks(tmp_path / "b.m4a", 1000.0, 5000.0, ["-c:a", "aac", "-b:a", "128k"]),
    ])
    wait_for_merge_files(view)
    assert expected in view.lbl_compatibility.text(), view.lbl_compatibility.text()


def test_single_track_files_get_no_note(tmp_path):
    set_application_language("en")
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.retranslate_ui()
    files = []
    for name, freq in (("a.m4a", 440.0), ("b.m4a", 1000.0)):
        subprocess.run(
            [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={freq}:duration=0.3", "-c:a", "aac", str(tmp_path / name)],
            check=True, timeout=60,
        )
        files.append(tmp_path / name)
    view.set_files(files)
    wait_for_merge_files(view)
    assert "first audio track" not in view.lbl_compatibility.text()
