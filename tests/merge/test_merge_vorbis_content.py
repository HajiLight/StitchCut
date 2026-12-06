"""Merging OGG Vorbis keeps the sound of every file and the plan says it is encoded again.

Every Vorbis file has its own coding tables in its header.  A stream copy keeps the tables
of the first file, so the next files decode to noise or near silence.  Even with equal
settings the copy gets a wrong length in its header, and short files fail validation.
These tests measure the content of every fragment, through the real Merge tab and queue.
"""

from __future__ import annotations

import math
from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.conversion_plan import build_conversion_plan
from stitchcut.services.ffmpeg_builder import build_merge_command
from stitchcut.core.models import MergeTaskConfig
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_merge_files
from tests.merge.test_merge_mixed_params_content import (
    AMP,
    assert_close,
    decode,
    fragment_tone,
    merge_through_ui,
    rms_16bit,
)
from tests.plan_words import LOSSY, shown

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="ffmpeg not available")

TONE_16BIT = AMP * 32768
LOSSY_TOL = 0.10
SAMPLE_RATE = 44100


def vorbis(path: Path, freq: float, quality: float | None = 6, seconds: float = 2.0, bitrate: str | None = None) -> Path:
    settings = ["-b:a", bitrate] if bitrate else ["-q:a", str(quality)]
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
         "-i", f"aevalsrc={AMP}*sin(2*PI*{freq}*t)|{AMP}*sin(2*PI*{freq}*t):s={SAMPLE_RATE}:c=stereo:d={seconds}",
         "-c:a", "libvorbis", *settings, str(path)],
        check=True, timeout=120,
    )
    return path


def header_duration(path: Path) -> float:
    """What players read from the file: ffprobe itself, without the program's own correction."""
    res = subprocess.run(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True, timeout=60,
    )
    return float(res.stdout.strip())


def assert_every_fragment_sounds(dec, fragments: list[tuple[float, float]]) -> None:
    """``fragments``: (frequency, seconds) of each input, in order; both channels are measured."""
    start = 0.0
    for i, (freq, seconds) in enumerate(fragments):
        for ch in range(dec.channels):
            measured = fragment_tone(dec, ch, freq, start, start + seconds)
            assert_close(measured, TONE_16BIT, LOSSY_TOL, f"file {i + 1}, channel {ch}, {freq:.0f} Hz")
        start += seconds


@pytest.mark.parametrize(
    "qualities",
    [(1, 9), (9, 1), (3, 6), (0, 10)],
    ids=["q1+q9", "q9+q1", "q3+q6", "q0+q10"],
)
def test_different_quality_keeps_the_sound_of_every_file(tmp_path, qualities):
    first = vorbis(tmp_path / "a.ogg", 440.0, qualities[0])
    second = vorbis(tmp_path / "b.ogg", 1000.0, qualities[1])

    done = merge_through_ui([first, second], tmp_path / "out")

    assert done.output.suffix == ".ogg"
    assert_every_fragment_sounds(decode(done.output), [(440.0, 2.0), (1000.0, 2.0)])


def test_three_bitrates_in_a_row(tmp_path):
    files = [
        vorbis(tmp_path / "a.ogg", 440.0, bitrate="64k"),
        vorbis(tmp_path / "b.ogg", 1000.0, bitrate="192k"),
        vorbis(tmp_path / "c.ogg", 660.0, bitrate="96k"),
    ]
    done = merge_through_ui(files, tmp_path / "out")
    assert_every_fragment_sounds(decode(done.output), [(440.0, 2.0), (1000.0, 2.0), (660.0, 2.0)])


def test_same_settings_long_list_has_the_right_length_in_its_header(tmp_path):
    """Ten files of 5 s with equal settings: the stream copy said 12.3 s in its header."""
    freqs = [300.0 + 100.0 * i for i in range(10)]
    files = [vorbis(tmp_path / f"{i:02d}.ogg", f, 6, seconds=5.0) for i, f in enumerate(freqs)]

    done = merge_through_ui(files, tmp_path / "out")

    assert abs(header_duration(done.output) - 50.0) < 0.5, header_duration(done.output)
    dec = decode(done.output)
    assert abs(dec.frames / dec.rate - 50.0) < 0.5
    assert_every_fragment_sounds(dec, [(f, 5.0) for f in freqs])


def test_thirty_short_files_are_not_rejected(tmp_path):
    """0.01 to 0.3 s: the copy failed with a false 'duration differs by 130 s'."""
    lengths = [0.01 + i * 0.01 for i in range(30)]
    files = [vorbis(tmp_path / f"{i:02d}.ogg", 440.0, 6, seconds=s) for i, s in enumerate(lengths)]

    done = merge_through_ui(files, tmp_path / "out")  # raises when validation rejects the result

    expected = sum(lengths)
    assert abs(header_duration(done.output) - expected) < 1.0, header_duration(done.output)
    dec = decode(done.output)
    assert abs(dec.frames / dec.rate - expected) < 1.0
    # Each file starts its sine again, so the level is measured, not one continuous tone.
    assert_close(rms_16bit(dec.channel(0, 0.5, expected - 0.5)), TONE_16BIT / math.sqrt(2), 0.25, "whole result")


def test_equal_settings_are_encoded_again_too(tmp_path):
    files = [vorbis(tmp_path / "a.ogg", 440.0), vorbis(tmp_path / "b.ogg", 1000.0)]
    args = build_merge_command(MergeTaskConfig(input_paths=tuple(files), output_path=tmp_path / "out.ogg")).args
    assert "-filter_complex" in args
    assert args[args.index("-c:a") + 1] == "libvorbis"
    assert "copy" not in args


@pytest.mark.parametrize("target", ["ogg", "mp3", "flac", "wav"])
def test_any_target_decodes_each_file_with_its_own_tables(tmp_path, target):
    first = vorbis(tmp_path / "a.ogg", 440.0, 1)
    second = vorbis(tmp_path / "b.ogg", 1000.0, 9)
    done = merge_through_ui([first, second], tmp_path / "out", "auto" if target == "ogg" else target)
    assert_every_fragment_sounds(decode(done.output), [(440.0, 2.0), (1000.0, 2.0)])


def test_plan_says_the_files_are_encoded_again_with_loss(tmp_path):
    files = [vorbis(tmp_path / "a.ogg", 440.0), vorbis(tmp_path / "b.ogg", 1000.0)]
    plan = build_conversion_plan([probe_media_file(f) for f in files], "auto", tmp_path / "out.ogg")

    assert not plan.is_stream_copy
    assert plan.has_lossy_operations
    assert plan.target_codec == "libvorbis"
    assert LOSSY["pl"] in shown(plan, "pl")
    assert LOSSY["en"] in shown(plan, "en")
    details = plan.get_detailed_description("pl")
    assert "bezstratn" not in details.lower().replace("nieodwracalną", "")
    assert "kodowane od nowa" in details
    assert "encoded again" in plan.get_detailed_description("en")


@pytest.mark.parametrize(
    "language, expected, forbidden",
    [
        ("en", "Re-encoding required", "Compatible"),
        ("pl", "Wymagana konwersja", "Zgodne"),
        ("en", "own coding settings", "lossless"),
        ("pl", "własne ustawienia kodowania", "bezstratn"),
    ],
)
def test_label_does_not_call_it_lossless(tmp_path, language, expected, forbidden):
    set_application_language(language)
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.retranslate_ui()
    view.set_files([vorbis(tmp_path / "a.ogg", 440.0), vorbis(tmp_path / "b.ogg", 1000.0)])
    wait_for_merge_files(view)

    label = view.lbl_compatibility.text()

    assert view.btn_merge_now.isEnabled()
    assert expected in label, label
    assert forbidden not in label, label
