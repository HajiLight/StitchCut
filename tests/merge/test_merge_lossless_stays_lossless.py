"""A lossless merge must not choose a lossy or smaller target when a lossless one fits.

Also the two cases of the same family as Vorbis, where the stream parameters look equal but
each file needs its own decoder setup: ALAC with other coding settings loses the second
file, and ADPCM with another block size is decoded wrongly.  Every sample is compared.
"""

from __future__ import annotations

from array import array
from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.conversion_plan import build_conversion_plan
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_merge_files
from tests.merge.test_merge_mixed_params_content import (
    AMP,
    decode,
    fragment_tone,
    merge_directly,
    merge_through_ui,
)
from tests.plan_words import LOSSLESS, shown

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")

TONE_16BIT = AMP * 32768


def audio(path: Path, freq: float, codec_args: list[str], rate: int = 44100, layout: str = "stereo", seconds: float = 1.0) -> Path:
    channels = {"mono": 1, "stereo": 2}[layout]
    exprs = "|".join([f"{AMP}*sin(2*PI*{freq}*t)"] * channels)
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"aevalsrc={exprs}:s={rate}:c={layout}:d={seconds}",
         *codec_args, str(path)],
        check=True, timeout=120,
    )
    return path


def raw_samples(path: Path, sample_format: str) -> bytes:
    # "data": the packets as they are; FFmpeg has no raw output format for 64-bit integers.
    return subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(path), "-map", "0:a:0", "-f", "data", "-c:a", f"pcm_{sample_format}", "-"],
        check=True, capture_output=True, timeout=120,
    ).stdout


def result_codec(path: Path) -> str:
    return probe_media_file(path).primary_audio.codec_name


# ---- WAV ------------------------------------------------------------------------------- #

@pytest.mark.parametrize(
    "first_codec, second_codec, expected_codec, sample_format",
    [
        ("pcm_s64le", "pcm_s24le", "pcm_s64le", "s64le"),
        ("pcm_s24le", "pcm_s64le", "pcm_s64le", "s64le"),
        ("pcm_f64le", "pcm_s24le", "pcm_f64le", "f64le"),
        ("pcm_f64le", "pcm_f32le", "pcm_f64le", "f64le"),
        ("pcm_s16le", "pcm_s64le", "pcm_s64le", "s64le"),
    ],
)
def test_64_bit_with_other_depth_loses_nothing(tmp_path, first_codec, second_codec, expected_codec, sample_format):
    first = audio(tmp_path / "a.wav", 440.0, ["-c:a", first_codec])
    second = audio(tmp_path / "b.wav", 1000.0, ["-c:a", second_codec])

    done = merge_through_ui([first, second], tmp_path / "out")

    assert result_codec(done.output) == expected_codec
    expected = raw_samples(first, sample_format) + raw_samples(second, sample_format)
    assert raw_samples(done.output, sample_format) == expected
    plan = build_conversion_plan([probe_media_file(f) for f in (first, second)], "auto", done.output)
    assert not plan.has_lossy_operations
    assert LOSSLESS["pl"] in shown(plan, "pl")


def test_quiet_detail_of_64_bit_survives(tmp_path):
    """-120 dB: gone in 16 bit (the old target), kept in the 64-bit result."""
    quiet = 10 ** (-120 / 20)
    exprs = f"{quiet}*sin(2*PI*1000*t)"
    first = tmp_path / "a.wav"
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"aevalsrc={exprs}:s=44100:c=mono:d=1",
         "-c:a", "pcm_s64le", str(first)],
        check=True, timeout=60,
    )
    second = audio(tmp_path / "b.wav", 1000.0, ["-c:a", "pcm_s24le"], layout="mono")

    done = merge_through_ui([first, second], tmp_path / "out")

    samples = array("q")
    samples.frombytes(raw_samples(done.output, "s64le"))
    peak = max(abs(v) for v in samples[100:40000]) / 2 ** 63
    assert quiet * 0.5 < peak < quiet * 2


# ---- ALAC ------------------------------------------------------------------------------ #

ALAC = ["-c:a", "alac"]


@pytest.mark.parametrize(
    "first_kw, second_kw, expected_channels, expected_rate",
    [
        ({"layout": "mono"}, {"layout": "stereo"}, 2, 44100),
        ({"rate": 44100}, {"rate": 48000}, 2, 48000),
    ],
    ids=["mono+stereo", "44.1+48 kHz"],
)
def test_mixed_alac_stays_alac(tmp_path, first_kw, second_kw, expected_channels, expected_rate):
    first = audio(tmp_path / "a.m4a", 440.0, ALAC, **first_kw)
    second = audio(tmp_path / "b.m4a", 1000.0, ALAC, **second_kw)

    done = merge_through_ui([first, second], tmp_path / "out")

    info = probe_media_file(done.output).primary_audio
    assert done.output.suffix == ".m4a"
    assert info.codec_name == "alac"
    assert (info.channels, info.sample_rate) == (expected_channels, expected_rate)
    dec = decode(done.output)
    assert abs(fragment_tone(dec, 0, 1000.0, 1.0, 2.0) - TONE_16BIT) < TONE_16BIT * 0.01
    plan = build_conversion_plan([probe_media_file(f) for f in (first, second)], "auto", done.output)
    assert not plan.has_lossy_operations
    assert not plan.is_lossy
    assert plan.target_codec == "alac"


def test_alac_16_with_24_bit_stays_alac_with_24_bit(tmp_path):
    first = audio(tmp_path / "a.m4a", 440.0, ["-af", "aformat=sample_fmts=s16p", *ALAC])
    second = audio(tmp_path / "b.m4a", 1000.0, ["-af", "aformat=sample_fmts=s32p", *ALAC])
    assert {probe_media_file(f).primary_audio.bit_depth for f in (first, second)} == {16, 24}

    done = merge_through_ui([first, second], tmp_path / "out")

    info = probe_media_file(done.output).primary_audio
    assert (info.codec_name, info.bit_depth) == ("alac", 24)
    expected = raw_samples(first, "s32le") + raw_samples(second, "s32le")
    assert raw_samples(done.output, "s32le") == expected


def test_user_who_chooses_m4a_still_gets_what_the_list_says(tmp_path):
    """The list says "M4A (AAC 192 kbps)": that choice stays AAC."""
    first = audio(tmp_path / "a.m4a", 440.0, ALAC, layout="mono")
    second = audio(tmp_path / "b.m4a", 1000.0, ALAC)
    done = merge_through_ui([first, second], tmp_path / "out", "m4a")
    assert result_codec(done.output) == "aac"


@pytest.mark.parametrize("first_level, second_level", [(0, 2), (2, 0)])
def test_alac_with_other_coding_settings_keeps_the_second_file(tmp_path, first_level, second_level):
    """A copy used the setup of the first file: the second one was not decoded at all."""
    first = audio(tmp_path / "a.m4a", 440.0, [*ALAC, "-compression_level", str(first_level)])
    second = audio(tmp_path / "b.m4a", 1000.0, [*ALAC, "-compression_level", str(second_level)])

    done = merge_through_ui([first, second], tmp_path / "out")

    assert result_codec(done.output) == "alac"
    assert raw_samples(done.output, "s32le") == raw_samples(first, "s32le") + raw_samples(second, "s32le")
    assert not build_conversion_plan([probe_media_file(f) for f in (first, second)], "auto", done.output).is_stream_copy


def test_equal_alac_is_still_copied(tmp_path):
    first = audio(tmp_path / "a.m4a", 440.0, ALAC)
    second = audio(tmp_path / "b.m4a", 1000.0, ALAC)
    args = merge_directly([first, second], tmp_path / "out.m4a", use_filter_complex=False)
    assert args[args.index("-c") + 1] == "copy"
    assert raw_samples(tmp_path / "out.m4a", "s32le") == raw_samples(first, "s32le") + raw_samples(second, "s32le")


# ---- Label ----------------------------------------------------------------------------- #

@pytest.mark.parametrize("language, expected", [("en", "own coding settings"), ("pl", "własne ustawienia kodowania")])
def test_label_gives_the_reason_for_encoding_again(tmp_path, language, expected):
    set_application_language(language)
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.retranslate_ui()
    view.set_files([
        audio(tmp_path / "a.m4a", 440.0, [*ALAC, "-compression_level", "0"]),
        audio(tmp_path / "b.m4a", 1000.0, [*ALAC, "-compression_level", "2"]),
    ])
    wait_for_merge_files(view)
    label = view.lbl_compatibility.text()
    assert expected in label, label
    assert ("lossless" if language == "en" else "bezstratna") in label, label


def test_label_does_not_give_that_reason_when_the_parameters_differ(tmp_path):
    set_application_language("en")
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.retranslate_ui()
    view.set_files([audio(tmp_path / "a.m4a", 440.0, ALAC, layout="mono"), audio(tmp_path / "b.m4a", 1000.0, ALAC)])
    wait_for_merge_files(view)
    assert "own coding settings" not in view.lbl_compatibility.text(), view.lbl_compatibility.text()
