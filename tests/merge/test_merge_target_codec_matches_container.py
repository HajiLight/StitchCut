"""The result of a conversion holds what its file type promises.

The first file of a mixture decides the file type.  For .wma, .aiff, .mka, .ac3 and .eac3
the plan had no codec, so a .wma file got PCM inside, a 24-bit AIFF was cut to 16 bits while
the plan said lossless, and .ac3 ended with an FFmpeg error.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import MergeTaskConfig
from stitchcut.services.conversion_plan import build_conversion_plan
from stitchcut.services.ffmpeg_builder import build_merge_command
from tests.merge.test_merge_mixed_params_content import AMP, decode, fragment_tone, merge_through_ui
from tests.plan_words import target_format, target_parameters

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")

TONE_16BIT = AMP * 32768


def audio(path: Path, freq: float, codec_args: list[str], rate: int = 44100) -> Path:
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
         "-i", f"aevalsrc={AMP}*sin(2*PI*{freq}*t)|{AMP}*sin(2*PI*{freq}*t):s={rate}:c=stereo:d=1",
         *codec_args, str(path)],
        check=True, timeout=120,
    )
    return path


def assert_both_tones(result: Path, tol: float) -> None:
    dec = decode(result)
    assert abs(fragment_tone(dec, 0, 440.0, 0.0, 1.0) - TONE_16BIT) < TONE_16BIT * tol, "first file"
    assert abs(fragment_tone(dec, 0, 1000.0, 1.0, 2.0) - TONE_16BIT) < TONE_16BIT * tol, "second file"


@pytest.mark.parametrize(
    "ext, codec_args, expected_codec, summary_word, lossy, tol",
    [
        (".wma", ["-c:a", "wmav2"], "wmav2", "WMA", True, 0.1),
        (".aiff", ["-c:a", "pcm_s16be"], "pcm_s16be", "PCM (16-bit)", False, 0.01),
        (".mka", ["-c:a", "flac"], "flac", "FLAC", False, 0.01),
        (".ac3", ["-c:a", "ac3"], "ac3", "AC-3", True, 0.1),
        (".eac3", ["-c:a", "eac3"], "eac3", "E-AC-3", True, 0.1),
    ],
)
def test_first_file_decides_the_type_and_the_inside_matches(tmp_path, ext, codec_args, expected_codec, summary_word, lossy, tol):
    first = audio(tmp_path / f"a{ext}", 440.0, codec_args)
    second = audio(tmp_path / "b.wav", 1000.0, ["-c:a", "pcm_s16le"])

    done = merge_through_ui([first, second], tmp_path / "out")

    assert done.output.suffix == ext
    assert probe_media_file(done.output).primary_audio.codec_name == expected_codec
    assert_both_tones(done.output, tol)

    plan = build_conversion_plan([probe_media_file(f) for f in (first, second)], "auto", done.output)
    head = target_format(plan, "en")
    assert summary_word in head, head
    assert "WAV" not in head, head
    assert plan.has_lossy_operations is lossy


def test_aiff_with_24_bit_keeps_24_bit(tmp_path):
    first = audio(tmp_path / "a.aiff", 440.0, ["-c:a", "pcm_s16be"])
    second = audio(tmp_path / "b.aiff", 1000.0, ["-c:a", "pcm_s24be"])

    done = merge_through_ui([first, second], tmp_path / "out")

    info = probe_media_file(done.output).primary_audio
    assert info.codec_name == "pcm_s24be"
    assert info.bit_depth == 24
    raw = lambda p: subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(p), "-f", "s32le", "-c:a", "pcm_s32le", "-"],
        check=True, capture_output=True, timeout=60,
    ).stdout
    assert raw(done.output) == raw(first) + raw(second)


@pytest.mark.parametrize(("first_name", "codec_args", "expected_codec"), [
    ("a.aif", ["-c:a", "pcm_s24be"], "pcm_s24be"),
    ("a.aifc", ["-c:a", "pcm_s24be", "-f", "aiff"], "pcm_s24be"),
    ("a.w64", ["-c:a", "pcm_s24le"], "pcm_s24le"),
    ("a.caf", ["-c:a", "pcm_s24le"], "pcm_s24le"),
])
def test_other_pcm_file_types_keep_24_bit(tmp_path, first_name, codec_args, expected_codec):
    """Redteam 3, A-06: .aif (the usual AIFF extension), .w64 and .caf first got 16-bit PCM
    (87 808 of 88 200 samples of the 24-bit file changed) while the plan said 24-bit and lossless."""
    first = audio(tmp_path / first_name, 440.0, codec_args)
    second = audio(tmp_path / "b.wav", 1000.0, ["-c:a", "pcm_s16le"])
    plan = build_conversion_plan([probe_media_file(f) for f in (first, second)], "auto", tmp_path / "x")
    assert plan.target_bit_depth == 24 and not plan.has_lossy_operations

    done = merge_through_ui([first, second], tmp_path / "out")

    info = probe_media_file(done.output).primary_audio
    assert done.output.suffix == Path(first_name).suffix
    assert info.codec_name == expected_codec and info.bit_depth == 24
    raw = lambda p: subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(p), "-f", "s32le", "-c:a", "pcm_s32le", "-"],
        check=True, capture_output=True, timeout=60,
    ).stdout
    assert raw(done.output) == raw(first) + raw(second)


def test_equal_aiff_is_still_copied(tmp_path):
    first = audio(tmp_path / "a.aiff", 440.0, ["-c:a", "pcm_s16be"])
    second = audio(tmp_path / "b.aiff", 1000.0, ["-c:a", "pcm_s16be"])
    args = build_merge_command(MergeTaskConfig(input_paths=(first, second), output_path=tmp_path / "out.aiff"), temp_dir=tmp_path).args
    assert args[args.index("-c") + 1] == "copy"


def test_wma_with_other_sample_rate_is_real_wma(tmp_path):
    first = audio(tmp_path / "a.wma", 440.0, ["-c:a", "wmav2"])
    second = audio(tmp_path / "b.wma", 1000.0, ["-c:a", "wmav2"], rate=48000)

    done = merge_through_ui([first, second], tmp_path / "out")

    info = probe_media_file(done.output).primary_audio
    assert info.codec_name == "wmav2"
    assert info.sample_rate == 48000


def test_plan_promises_the_rate_of_the_encoder(tmp_path):
    first = audio(tmp_path / "a.ac3", 440.0, ["-c:a", "ac3"])
    second = audio(tmp_path / "b.wav", 1000.0, ["-c:a", "pcm_s16le"], rate=96000)
    plan = build_conversion_plan([probe_media_file(f) for f in (first, second)], "auto", tmp_path / "out.ac3")
    assert plan.output_sample_rate == 48000


def test_compatible_opus_to_ogg_is_vorbis_not_flac(tmp_path):
    """A format conversion of compatible files: the plan says Vorbis, so the command must too."""
    first = audio(tmp_path / "a.opus", 440.0, ["-c:a", "libopus"])
    second = audio(tmp_path / "b.opus", 1000.0, ["-c:a", "libopus"])
    out = tmp_path / "out.ogg"
    cmd = build_merge_command(MergeTaskConfig(input_paths=(first, second), output_path=out, target_format="ogg"), temp_dir=tmp_path)
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    assert probe_media_file(out).primary_audio.codec_name == "vorbis"
    assert cmd.conversion_plan.target_codec == "libvorbis"


def surround(path: Path, freq: float, layout: str, channels: int) -> Path:
    exprs = "|".join([f"{AMP}*sin(2*PI*{freq}*t)"] * channels)
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"aevalsrc={exprs}:s=48000:c={layout}:d=1",
         "-c:a", "pcm_s16le", str(path)],
        check=True, timeout=60,
    )
    return path


def test_wma_with_surround_is_stereo_and_the_plan_says_so(tmp_path):
    first = audio(tmp_path / "a.wma", 440.0, ["-c:a", "wmav2"], rate=48000)
    second = surround(tmp_path / "b.wav", 1000.0, "5.1", 6)

    done = merge_through_ui([first, second], tmp_path / "out")

    info = probe_media_file(done.output).primary_audio
    assert (info.codec_name, info.channels) == ("wmav2", 2)
    plan = build_conversion_plan([probe_media_file(f) for f in (first, second)], "auto", done.output)
    assert plan.output_channels == 2
    assert "stereo" in target_parameters(plan, "en")
    dec = decode(done.output)
    assert fragment_tone(dec, 0, 1000.0, 1.0, 2.0) > TONE_16BIT * 0.3, "the surround file is lost"


@pytest.mark.parametrize("ext, codec", [(".ac3", "ac3"), (".eac3", "eac3")])
def test_ac3_with_7_1_promises_the_six_channels_it_gets(tmp_path, ext, codec):
    first = audio(tmp_path / f"a{ext}", 440.0, ["-c:a", codec], rate=48000)
    second = surround(tmp_path / "b.wav", 1000.0, "7.1", 8)

    done = merge_through_ui([first, second], tmp_path / "out")

    assert probe_media_file(done.output).primary_audio.channels == 6
    plan = build_conversion_plan([probe_media_file(f) for f in (first, second)], "auto", done.output)
    assert plan.output_channels == 6
