"""An MP3 or AAC merge encoded again keeps the bitrate of its best file, and never goes below 192 kb/s.

The old fixed 192 kb/s made better files worse (a 320 kb/s MP3 came out at 192).  The rule is
the one of OGG: the best input decides, a lossless input asks for the highest setting, and
nothing goes below 192 kb/s.  MP3 at sample rates under 32 kHz has no such bitrates (the
encoder stops at 160 or 64 kb/s), so the plan says what the file really gets.  The plan names
the chosen bitrate and its reason; the results are measured on the files FFmpeg writes.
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
from stitchcut.ui.conversion_plan_dialog import ConversionPlanDialog
from tests.merge.test_merge_mixed_params_content import merge_directly, merge_through_ui
from tests.plan_words import LOSSY, quality, shown

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="ffmpeg not available")

SECONDS = 2.0


def _ffmpeg(*args: str) -> None:
    subprocess.run([FFMPEG, "-y", "-v", "error", *args], check=True, timeout=120)


def _noise(rate: int, channels: int = 2, seed: int = 1) -> tuple[str, ...]:
    return (
        "-f", "lavfi", "-i", f"anoisesrc=color=white:amplitude=0.25:seed={seed}:sample_rate={rate}:duration={SECONDS}",
        "-ac", str(channels),
    )


def _quality(setting: str) -> tuple[str, ...]:
    """'320k' is a constant bitrate, 'V0' the variable one of that level."""
    return ("-b:a", setting) if setting.endswith("k") else ("-q:a", setting[1:])


def mp3(path: Path, setting: str, rate: int = 44100, seed: int = 1) -> Path:
    _ffmpeg(*_noise(rate, seed=seed), "-c:a", "libmp3lame", *_quality(setting), str(path))
    return path


def aac(path: Path, setting: str, rate: int = 44100, channels: int = 2, seed: int = 1) -> Path:
    _ffmpeg(*_noise(rate, channels, seed), "-c:a", "aac", *_quality(setting), str(path))
    return path


def wav(path: Path, rate: int = 44100, channels: int = 2) -> Path:
    _ffmpeg(*_noise(rate, channels), "-c:a", "pcm_s16le", str(path))
    return path


def stream_kbps(path: Path) -> float:
    audio = probe_media_file(path).primary_audio
    assert audio is not None and audio.bit_rate
    return audio.bit_rate / 1000


def command_kbps(files: list[Path], out: Path) -> int:
    args = build_merge_command(MergeTaskConfig(input_paths=tuple(files), output_path=out), temp_dir=out.parent).args
    value = args[args.index("-b:a") + 1]
    assert value.endswith("k"), value
    return int(value[:-1])


def plan_for(files: list[Path], out: Path):
    return build_conversion_plan([probe_media_file(f) for f in files], "auto", out)


# A 44.1 kHz file next to a 48 kHz one: the merge has to encode again.
@pytest.mark.parametrize(
    ("setting", "expected"),
    [("128k", 192), ("192k", 192), ("256k", 256), ("320k", 320), ("V0", 192), ("V4", 192)],
)
def test_mp3_measured_the_result_keeps_the_bitrate_of_the_best_file(tmp_path, setting, expected):
    best = mp3(tmp_path / "a.mp3", setting, 44100)
    other = mp3(tmp_path / "b.mp3", "128k", 48000, seed=2)
    out = tmp_path / "out.mp3"

    assert plan_for([best, other], out).bitrate_kbps == expected
    merge_directly([best, other], out)
    assert stream_kbps(out) == expected  # MP3 is written at a constant bitrate


@pytest.mark.parametrize(
    ("setting", "expected"),
    [("128k", 192), ("192k", 192), ("256k", 224), ("320k", 224), ("Q2", 192)],
)
def test_aac_measured_the_result_keeps_the_bitrate_of_the_best_file(tmp_path, setting, expected):
    """FFmpeg's AAC encoder uses about 222 kb/s at most on this noise at 44.1 kHz, also for '320k'.

    So a file made with 256k or 320k really holds about 222 kb/s, and that decides.
    """
    best = aac(tmp_path / "a.m4a", setting, 44100)
    other = aac(tmp_path / "b.m4a", "128k", 48000, seed=2)
    out = tmp_path / "out.m4a"

    assert plan_for([best, other], out).bitrate_kbps == expected
    args = merge_directly([best, other], out)
    assert args[args.index("-b:a") + 1] == f"{expected}k"
    # The encoder reaches the setting at most; never less than the old fixed 192 for a better file.
    measured = stream_kbps(out)
    assert measured <= expected * 1.03, measured
    if expected > 192:
        assert measured > 195, measured


def test_aac_at_a_rate_where_the_encoder_has_room_reaches_the_bitrate(tmp_path):
    """At 96 kHz FFmpeg's AAC encoder is not capped: a 320 kb/s file stays at 320 kb/s."""
    best = aac(tmp_path / "a.m4a", "320k", 96000)
    other = aac(tmp_path / "b.m4a", "128k", 48000, seed=2)
    out = tmp_path / "out.m4a"
    merge_directly([best, other], out)
    assert command_kbps([best, other], out) == 320
    assert 300 < stream_kbps(out) < 335


@pytest.mark.parametrize(("target", "channels", "expected"), [("mp3", 2, 320), ("m4a", 2, 320), ("m4a", 1, 192), ("m4a", 6, 960)])
def test_a_lossless_file_asks_for_the_highest_setting(tmp_path, target, channels, expected):
    lossless = wav(tmp_path / "a.wav", 44100, channels)
    lossy = mp3(tmp_path / "b.mp3", "128k", 48000) if target == "mp3" else aac(tmp_path / "b.m4a", "128k", 48000, channels)
    assert command_kbps([lossy, lossless], tmp_path / f"out.{target}") == expected


def test_other_lossy_files_count_by_their_bitrate(tmp_path):
    vorbis = tmp_path / "a.ogg"
    _ffmpeg(*_noise(44100), "-c:a", "libvorbis", "-q:a", "9", str(vorbis))  # about 320 kb/s
    other = mp3(tmp_path / "b.mp3", "128k", 48000)
    assert command_kbps([other, vorbis], tmp_path / "out.mp3") == 320


@pytest.mark.parametrize(("rate", "expected"), [(22050, 160), (16000, 160), (24000, 160), (11025, 64), (8000, 64)])
def test_mp3_below_32_khz_the_plan_says_what_the_file_really_gets(tmp_path, rate, expected):
    """MP3 has no 192 kb/s under 32 kHz: the old plan said 192, the file had 160 (or 64)."""
    best = mp3(tmp_path / "a.mp3", "320k", rate)  # the encoder writes its own maximum
    other = mp3(tmp_path / "b.mp3", "64k", rate, seed=2)
    mono = tmp_path / "c.mp3"
    _ffmpeg(*_noise(rate, 1), "-c:a", "libmp3lame", "-b:a", "64k", str(mono))
    files = [best, other, mono]  # mono + stereo: encoded again
    out = tmp_path / "out.mp3"

    plan = plan_for(files, out)
    assert plan.bitrate_kbps == expected
    merge_directly(files, out)
    assert stream_kbps(out) == expected
    for language, words in (("pl", "najwyższa"), ("en", "highest")):
        details = plan.get_detailed_description(language=language)
        assert f"{expected} kbps" in details and words in details and f"{rate} Hz" in details


@pytest.mark.parametrize(
    ("language", "best_word"),
    [("pl", "najlepszego"), ("en", "best")],
)
@pytest.mark.parametrize("target", ["mp3", "m4a"])
def test_the_plan_names_the_bitrate_and_the_best_file(tmp_path, language, best_word, target):
    make = mp3 if target == "mp3" else aac
    files = [make(tmp_path / f"a.{target}", "128k", 48000), make(tmp_path / f"najlepszy.{target}", "256k", 44100, seed=2)]
    plan = plan_for(files, tmp_path / f"out.{target}")
    expected = 256 if target == "mp3" else 224

    assert plan.has_lossy_operations
    assert LOSSY[language] in shown(plan, language) and f"{expected} kbps" in quality(plan, language)
    details = plan.get_detailed_description(language=language)
    assert f"{expected} kbps" in details and best_word in details and "najlepszy." in details


@pytest.mark.parametrize(("language", "words"), [("pl", "najniższa"), ("en", "lowest")])
def test_the_plan_says_when_the_minimum_was_used(tmp_path, language, words):
    files = [mp3(tmp_path / "a.mp3", "128k", 44100), mp3(tmp_path / "b.mp3", "96k", 48000, seed=2)]
    plan = plan_for(files, tmp_path / "out.mp3")
    assert plan.bitrate_kbps == 192
    details = plan.get_detailed_description(language=language)
    assert "192 kbps" in details and words in details


def test_the_plan_window_names_the_bitrate(tmp_path):
    files = [mp3(tmp_path / "a.mp3", "128k", 48000), mp3(tmp_path / "najlepszy.mp3", "320k", 44100, seed=2)]
    plan = plan_for(files, tmp_path / "out.mp3")
    text = ConversionPlanDialog(plan=plan)._build_plan_text()
    assert "320 kbps" in text and "najlepszy.mp3" in text


def test_measured_through_the_real_tab_a_320_kbps_mp3_stays_at_320(tmp_path):
    """The report's case: MP3 320 kb/s at 44.1 + 48 kHz came out at 192 kb/s."""
    best = mp3(tmp_path / "a.mp3", "320k", 44100)
    other = mp3(tmp_path / "b.mp3", "320k", 48000, seed=2)

    done = merge_through_ui([best, other], tmp_path / "out")
    assert done.output.suffix == ".mp3"
    assert stream_kbps(done.output) == 320
    assert "320 kbps" in done.task.conversion_plan_text


def test_measured_through_the_real_tab_a_320_kbps_m4a_is_not_cut_to_192(tmp_path):
    best = aac(tmp_path / "a.m4a", "320k", 96000)
    other = aac(tmp_path / "b.m4a", "320k", 48000, seed=2)

    done = merge_through_ui([best, other], tmp_path / "out")
    assert done.output.suffix == ".m4a"
    assert stream_kbps(done.output) > 300
    assert "320 kbps" in done.task.conversion_plan_text


def test_a_video_merge_uses_the_bitrate_of_the_plan(tmp_path):
    first, second = tmp_path / "a.mp4", tmp_path / "b.mp4"
    for path, rate in ((first, 44100), (second, 48000)):
        _ffmpeg(
            "-f", "lavfi", "-i", "testsrc=size=64x64:rate=10:duration=1",
            *_noise(rate), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "320k", "-shortest", str(path),
        )
    out = tmp_path / "out.mp4"
    plan = plan_for([first, second], out)
    args = build_merge_command(MergeTaskConfig(input_paths=(first, second), output_path=out), temp_dir=tmp_path).args
    assert args[args.index("-b:a") + 1] == f"{plan.bitrate_kbps}k"
    assert plan.bitrate_kbps >= 192


def test_an_aac_target_names_its_bitrate_too(tmp_path):
    files = [aac(tmp_path / "a.m4a", "320k", 96000), aac(tmp_path / "b.m4a", "128k", 48000, seed=2)]
    out = tmp_path / "out.aac"
    plan = plan_for(files, out)
    assert plan.bitrate_kbps == 320 and "320 kbps" in quality(plan, "en")
    assert command_kbps(files, out) == 320


def test_a_merge_to_a_lossless_format_has_no_bitrate(tmp_path):
    files = [mp3(tmp_path / "a.mp3", "320k", 44100), mp3(tmp_path / "b.mp3", "320k", 48000)]
    plan = plan_for(files, tmp_path / "out.flac")
    assert plan.bitrate_kbps is None
    assert quality(plan, "pl") == ""


@pytest.mark.parametrize(
    ("language", "mp3_text", "m4a_text"),
    [("pl", "MP3 (192–320 kbps)", "M4A (AAC, 192 kbps i więcej)"), ("en", "MP3 (192–320 kbps)", "M4A (AAC, 192 kbps or more)")],
)
def test_the_list_of_formats_says_the_range_the_program_uses(tmp_path, language, mp3_text, m4a_text):
    """The list said "MP3 (192 kbps)" and "M4A (AAC 192 kbps)", which is no longer what happens."""
    from stitchcut.i18n.catalog import set_application_language
    from stitchcut.services.queue_manager import QueueManager
    from stitchcut.ui.merge_view import MergeView

    set_application_language(language)
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.retranslate_ui()
    combo = view.combo_target_format
    assert combo.itemText(combo.findData("mp3")) == mp3_text
    assert combo.itemText(combo.findData("m4a")) == m4a_text


def test_a_lossless_5_1_file_chosen_as_m4a_gets_more_than_320(tmp_path):
    """ "192 kbps or more": the upper end depends on the channels (160 kb/s per channel without loss)."""
    surround = tmp_path / "a.wav"
    _ffmpeg("-f", "lavfi", "-i", "anoisesrc=amplitude=0.25:duration=1", "-af", "aformat=channel_layouts=5.1", str(surround))
    other = tmp_path / "b.wav"
    _ffmpeg("-f", "lavfi", "-i", "anoisesrc=amplitude=0.25:duration=1:sample_rate=48000", "-af", "aformat=channel_layouts=5.1", str(other))
    plan = build_conversion_plan([probe_media_file(surround), probe_media_file(other)], "m4a", tmp_path / "o.m4a")
    assert plan.bitrate_kbps == 960


@pytest.mark.parametrize("use_filter_complex", [False, True], ids=["files_that_fit", "filter"])
def test_files_that_fit_together_converted_to_mp3_get_the_bitrate_of_the_plan_too(tmp_path, use_filter_complex):
    """Equal WAV files turned into MP3 are joined without a filter: that way must use the plan's bitrate too."""
    files = [wav(tmp_path / "a.wav"), wav(tmp_path / "b.wav")]
    out = tmp_path / "wynik.mp3"
    plan = plan_for(files, out)
    args = merge_directly(files, out, use_filter_complex=use_filter_complex, target_format="mp3")
    assert args[args.index("-b:a") + 1] == f"{plan.bitrate_kbps}k" == "320k"
    assert stream_kbps(out) > 300
