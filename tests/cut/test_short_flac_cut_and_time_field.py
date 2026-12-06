"""A cut of a few samples to FLAC works; the time field takes plain digits only."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.models import AudioOutputConfig, AudioOutputFormat, CutMode, CutTaskConfig, TimeRange
from stitchcut.core.time_utils import parse_time_to_seconds
from stitchcut.services.audio_validator import validate_output_file
from stitchcut.services.ffmpeg_builder import build_cut_command
from tests.cut.test_cut_video_audio_and_unknown_files import cut_now, open_in_cut_view

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")

RATE = 44100


def samples_of(path: Path) -> bytes:
    return subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(path), "-f", "s16le", "-c:a", "pcm_s16le", "-"],
        check=True, capture_output=True, timeout=60,
    ).stdout


def source(path: Path, codec: str) -> Path:
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate={RATE}:duration=1",
         "-c:a", codec, str(path)],
        check=True, timeout=60,
    )
    return path


@pytest.mark.parametrize("count", [1, 2, 3, 15, 16, 17, 100])
@pytest.mark.parametrize("fmt", [AudioOutputFormat.ORIGINAL, AudioOutputFormat.FLAC])
def test_few_samples_to_flac_are_cut_exactly(tmp_path, count, fmt):
    flac = source(tmp_path / "a.flac", "flac")
    out = tmp_path / "out.flac"
    start = 4410
    cmd = build_cut_command(
        CutTaskConfig(
            source_path=flac,
            time_range=TimeRange(start_seconds=start / RATE, end_seconds=(start + count) / RATE),
            output_path=out,
            cut_mode=CutMode.ORIGINAL,
            output_config=AudioOutputConfig(format=fmt),
        )
    )

    subprocess.run(cmd.args, check=True, capture_output=True, timeout=60)

    assert samples_of(out) == samples_of(flac)[start * 2 : (start + count) * 2]
    assert validate_output_file(out, expected_duration=cmd.expected_duration, language="en").is_valid


def test_wav_source_to_flac_with_one_sample(tmp_path):
    wav = source(tmp_path / "a.wav", "pcm_s16le")
    out = tmp_path / "out.flac"
    cmd = build_cut_command(
        CutTaskConfig(
            source_path=wav,
            time_range=TimeRange(start_seconds=0.1, end_seconds=0.1 + 1 / RATE),
            output_path=out,
            cut_mode=CutMode.AUDIO_EXTRACT,
            output_config=AudioOutputConfig(format=AudioOutputFormat.FLAC),
        )
    )
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=60)
    assert len(samples_of(out)) == 2


def test_long_flac_cut_does_not_change_its_frame_size(tmp_path):
    flac = source(tmp_path / "a.flac", "flac")
    cmd = build_cut_command(
        CutTaskConfig(
            source_path=flac,
            time_range=TimeRange(start_seconds=0.1, end_seconds=0.5),
            output_path=tmp_path / "out.flac",
            cut_mode=CutMode.ORIGINAL,
        )
    )
    assert "-frame_size" not in cmd.args


def test_one_sample_through_the_cut_tab(tmp_path):
    flac = source(tmp_path / "a.flac", "flac")
    view = open_in_cut_view(tmp_path, flac)
    view.chk_to_end.setChecked(False)
    view.txt_start_time.setText("00:00:00.1")
    view.txt_end_time.setText("00:00:00.100023")

    result = cut_now(view)

    assert samples_of(result) == samples_of(flac)[4410 * 2 : 4411 * 2]


# ---- Time field ------------------------------------------------------------------------ #

@pytest.mark.parametrize(
    "text",
    [
        "1e2", "1E2", "1e-2", "0x10", "+5", "1_000", "١٢", "۱۲", "१२", "１２", "١:٠٠", "１:００",
        "1:٣٠", "٢.٥", "1 2", "5s", "½", "²",
    ],
)
def test_other_than_plain_digits_is_not_a_time(text):
    with pytest.raises(ValueError):
        parse_time_to_seconds(text)


@pytest.mark.parametrize(
    "text, seconds",
    [
        ("100", 100.0), ("5", 5.0), ("5.", 5.0), (".5", 0.5), ("2,5", 2.5), ("01:30", 90.0), ("1:30.5", 90.5),
        ("01:00:00,500", 3600.5), ("105:00:00", 378000.0), (" 12 ", 12.0), ("1: 30", 90.0), ("0", 0.0),
        ("00:00:00.000023", 0.000023),
    ],
)
def test_usual_forms_are_still_a_time(text, seconds):
    assert parse_time_to_seconds(text) == pytest.approx(seconds)


def test_time_field_rejects_exponent_and_arabic_digits(tmp_path):
    view = open_in_cut_view(tmp_path, source(tmp_path / "a.wav", "pcm_s16le"))
    for text in ("1e0", "٠"):
        view.chk_to_end.setChecked(True)
        view.txt_start_time.setText(text)
        assert not view.btn_cut_now.isEnabled(), text
    view.txt_start_time.setText("0")
    assert view.btn_cut_now.isEnabled()
