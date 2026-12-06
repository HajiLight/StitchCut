"""Two validator false alarms on correct merges.

GSM and G.723.1 in WAV: the header says one length, the decoder returns whole frames.  A
correct merge was rejected because the validator believed the headers of the inputs.

A video without audio gets silence of its own length, which the sample count of a WAV
result did not know about, so a correct WAV + silent video result was rejected.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import count_decoded_samples, probe_media_file
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.audio_validator import validate_merged_file
from stitchcut.services.conversion_plan import build_conversion_plan
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_merge_files
from tests.merge.test_merge_mixed_params_content import (
    AMP,
    decode,
    fragment_rms,
    fragment_tone,
    merge_through_ui,
    video_without_audio,
)

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")

TONE_16BIT = AMP * 32768


def sine_in_codec(path: Path, freq: float, seconds: float, codec_args: list[str], rate: int = 8000) -> Path:
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
         "-i", f"aevalsrc={AMP}*sin(2*PI*{freq}*t):s={rate}:c=mono:d={seconds}", *codec_args, str(path)],
        check=True, timeout=120,
    )
    return path


GSM = ["-c:a", "libgsm_ms"]
G723 = ["-c:a", "g723_1", "-b:a", "6300"]


@pytest.mark.parametrize("name, codec_args", [("gsm_ms", GSM), ("g723_1", G723)])
@pytest.mark.parametrize("seconds", [(1.0, 1.0), (0.3, 0.77), (0.07, 0.03)], ids=["equal", "short", "very_short"])
def test_merge_is_accepted_and_keeps_both_files(tmp_path, name, codec_args, seconds):
    first = sine_in_codec(tmp_path / "a.wav", 440.0, seconds[0], codec_args)
    second = sine_in_codec(tmp_path / "b.wav", 1000.0, seconds[1], codec_args)

    done = merge_through_ui([first, second], tmp_path / "out")  # raises when validation rejects it

    assert probe_media_file(done.output).primary_audio.codec_name == "pcm_s16le"
    # Only the real recordings, without the padding of their last frames.
    real_first = min(count_decoded_samples(first), probe_media_file(first).primary_audio.calculate_samples(8000))
    real_second = min(count_decoded_samples(second), probe_media_file(second).primary_audio.calculate_samples(8000))
    dec = decode(done.output)
    assert dec.frames == real_first + real_second
    if seconds[0] >= 0.3:
        split = real_first / 8000
        assert fragment_tone(dec, 0, 440.0, 0.0, split) > TONE_16BIT * 0.4, "first file"
        assert fragment_tone(dec, 0, 1000.0, split, dec.frames / 8000) > TONE_16BIT * 0.4, "second file"


@pytest.mark.parametrize("codec_args", [GSM, G723], ids=["gsm_ms", "g723_1"])
def test_validator_still_notices_a_missing_part(tmp_path, codec_args):
    first = sine_in_codec(tmp_path / "a.wav", 440.0, 1.0, codec_args)
    second = sine_in_codec(tmp_path / "b.wav", 1000.0, 1.0, codec_args)
    # A correct-looking WAV of the same codec, but only as long as the first file.
    wrong_result = sine_in_codec(tmp_path / "out.wav", 440.0, 1.0, codec_args)

    result = validate_merged_file(wrong_result, [first, second], language="en")

    assert not result.is_valid


# ---- WAV + video without audio ------------------------------------------------------- #

def wav_tone(path: Path, freq: float, seconds: float = 1.0, rate: int = 44100) -> Path:
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
         "-i", f"aevalsrc={AMP}*sin(2*PI*{freq}*t)|{AMP}*sin(2*PI*{freq}*t):s={rate}:c=stereo:d={seconds}",
         "-c:a", "pcm_s16le", str(path)],
        check=True, timeout=60,
    )
    return path


@pytest.mark.parametrize("target", ["wav", "flac", "m4a"])
def test_wav_then_silent_video_is_accepted_with_silence_of_its_length(tmp_path, target):
    audio = wav_tone(tmp_path / "a.wav", 440.0)
    video = video_without_audio(tmp_path / "v.mp4", seconds=2.0)

    done = merge_through_ui([audio, video], tmp_path / "out", target)

    dec = decode(done.output)
    assert abs(dec.frames / dec.rate - 3.0) < 0.05
    assert fragment_tone(dec, 0, 440.0, 0.0, 1.0) > TONE_16BIT * 0.8
    assert max(fragment_rms(dec, 1.1, 2.9)) < 2.0


def test_silent_video_then_wav_keeps_the_sample_count(tmp_path):
    video = video_without_audio(tmp_path / "v.mp4", seconds=2.0)
    audio = wav_tone(tmp_path / "a.wav", 440.0)

    done = merge_through_ui([video, audio], tmp_path / "out", "wav")

    dec = decode(done.output)
    assert dec.frames == 3 * 44100
    assert max(fragment_rms(dec, 0.1, 1.9)) < 2.0
    assert fragment_tone(dec, 0, 440.0, 2.0, 3.0) > TONE_16BIT * 0.99


def test_validator_counts_the_silence_exactly(tmp_path):
    """Too short or too long by more than a few samples is still an error."""
    audio = wav_tone(tmp_path / "a.wav", 440.0)
    video = video_without_audio(tmp_path / "v.mp4", seconds=2.0)
    done = merge_through_ui([audio, video], tmp_path / "ok", "wav")
    assert validate_merged_file(done.output, [audio, video], language="en").is_valid

    too_short = wav_tone(tmp_path / "short.wav", 440.0, seconds=2.9)
    assert not validate_merged_file(too_short, [audio, video], language="en").is_valid


def test_plan_says_how_much_silence_is_added(tmp_path):
    audio = wav_tone(tmp_path / "a.wav", 440.0)
    video = video_without_audio(tmp_path / "v.mp4", seconds=2.0)
    plan = build_conversion_plan([probe_media_file(f) for f in (audio, video)], "wav", tmp_path / "out.wav")

    details_pl = plan.get_detailed_description("pl")
    assert "v.mp4" in details_pl
    assert "cisza" in details_pl.lower() and "2.0 s" in details_pl
    details_en = plan.get_detailed_description("en")
    assert "silence" in details_en.lower() and "2.0 s" in details_en
    assert "v.mp4: " + "bez zmian" not in details_pl


@pytest.mark.parametrize("language, expected", [("en", "silence"), ("pl", "cisz")])
def test_label_says_silence_is_added(tmp_path, language, expected):
    set_application_language(language)
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.retranslate_ui()
    view.set_files([wav_tone(tmp_path / "a.wav", 440.0), video_without_audio(tmp_path / "v.mp4", seconds=2.0)])
    wait_for_merge_files(view)
    assert expected in view.lbl_compatibility.text().lower(), view.lbl_compatibility.text()
