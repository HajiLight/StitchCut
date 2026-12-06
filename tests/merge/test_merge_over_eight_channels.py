"""More than 8 channels: a correct result where the format holds them, an honest refusal elsewhere.

WAV, AIFF and OGG hold them, and every channel is measured here.  FLAC, M4A, OPUS and MKA stop at 8,
MP3 and WMA at 2 and AC-3 at 6.  FFmpeg either failed there after the plan had promised the result,
or quietly dropped channels when mixing down (the top channels of 5.1.4 reached stereo with no
sound at all), so the plan refuses at once and names what will work.
"""

from __future__ import annotations

from array import array
import math
from pathlib import Path
import shutil
import subprocess
import wave

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import (
    AudioOutputConfig,
    AudioOutputFormat,
    CutMode,
    CutTaskConfig,
    MergeTaskConfig,
    TimeRange,
)
from stitchcut.services.conversion_plan import build_conversion_plan
from stitchcut.services.ffmpeg_builder import build_cut_command, build_merge_command
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files
from tests.merge.test_merge_mixed_params_content import merge_directly, merge_through_ui

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")

SECONDS = 0.5
RATE = 48000
AMPLITUDE = 4000
COUNTS = [9, 16, 17]
HOLDERS = ["wav", "aiff", "ogg"]
LIMITED = ["flac", "m4a", "mp3", "opus", "mka", "wma", "ac3"]
SILENT = 3.0  # RMS in 16-bit units; a lossy encoder leaves a little noise in an empty channel
TOLERANCE = 0.12


def freq_of(channel: int) -> float:
    return 300.0 + 170.0 * channel


def write_tones(path: Path, channels: int, rate: int = RATE, seconds: float = SECONDS) -> Path:
    """A plain WAV without a channel mask: every channel its own tone, no speakers named."""
    samples = array("h")
    for n in range(int(rate * seconds)):
        for ch in range(channels):
            samples.append(int(AMPLITUDE * math.sin(2 * math.pi * freq_of(ch) * n / rate)))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(samples.tobytes())
    return path


def transcode(source: Path, target: Path, *args: str) -> Path:
    subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(source), *args, str(target)], check=True, timeout=120)
    return target


def source_as(tmp_path: Path, name: str, channels: int, target: str, **kw) -> Path:
    wav = write_tones(tmp_path / f"{name}.wav", channels, **kw)
    if target == "wav":
        return wav
    return transcode(wav, tmp_path / f"{name}.{target}", *(["-c:a", "libvorbis", "-q:a", "6"] if target == "ogg" else []))


def decoded(path: Path, channels: int) -> list[array]:
    """Every channel of the result, by position."""
    raw = subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(path), "-f", "s16le", "-c:a", "pcm_s16le", "-"],
        check=True, capture_output=True, timeout=120,
    ).stdout
    samples = array("h")
    samples.frombytes(raw[: len(raw) // 2 * 2])
    return [samples[ch::channels] for ch in range(channels)]


def tone_level(samples: array, freq: float, rate: int) -> float:
    """RMS of the given frequency alone, so a neighbouring channel's tone cannot pass for it."""
    if not samples:
        return 0.0
    re = sum(s * math.cos(2 * math.pi * freq * n / rate) for n, s in enumerate(samples))
    im = sum(s * math.sin(2 * math.pi * freq * n / rate) for n, s in enumerate(samples))
    return 2 * math.hypot(re, im) / len(samples) / math.sqrt(2)


def rms(samples: array) -> float:
    return math.sqrt(sum(s * s for s in samples) / len(samples)) if samples else 0.0


def assert_fragment(channels: list[array], first: int, last: int, rate: int, sounding: int, total: int) -> None:
    margin = int(0.05 * rate)
    expected = AMPLITUDE / math.sqrt(2)
    for ch in range(total):
        part = channels[ch][first + margin : last - margin]
        if ch < sounding:
            measured = tone_level(part, freq_of(ch), rate)
            assert abs(measured - expected) < expected * TOLERANCE, f"channel {ch}: {measured:.0f} instead of {expected:.0f}"
        else:
            assert rms(part) < SILENT, f"channel {ch} should be silent: {rms(part):.1f}"


@pytest.mark.parametrize("target", HOLDERS)
@pytest.mark.parametrize("count", COUNTS)
def test_files_with_the_same_count_keep_every_channel(tmp_path, count, target):
    a = source_as(tmp_path, "a", count, target)
    b = source_as(tmp_path, "b", count, target)
    out = tmp_path / f"out.{target}"
    merge_directly([a, b], out, use_filter_complex=target == "ogg", target_format=target)

    audio = probe_media_file(out).primary_audio
    assert audio.channels == count
    channels = decoded(out, count)
    half = len(channels[0]) // 2
    assert_fragment(channels, 0, half, RATE, count, count)
    assert_fragment(channels, half, len(channels[0]), RATE, count, count)


@pytest.mark.parametrize(
    ("count", "other", "target"),
    [
        *[(c, o, t) for t in HOLDERS for c, o in [(9, 2), (9, 1), (16, 2), (17, 2), (17, 1), (10, 2), (12, 2)]],
        # A 6-channel OGG is 5.1 and Vorbis itself keeps only low sound in its LFE, before any merge.
        (10, 6, "wav"), (10, 6, "aiff"),
    ],
)
def test_a_file_with_fewer_channels_takes_the_first_ones_and_the_rest_are_silent(tmp_path, count, other, target):
    big = source_as(tmp_path, "big", count, target)
    small = source_as(tmp_path, "small", other, target)
    out = tmp_path / f"out.{target}"
    merge_directly([big, small], out, target_format=target)

    assert probe_media_file(out).primary_audio.channels == count
    channels = decoded(out, count)
    half = len(channels[0]) // 2
    assert_fragment(channels, 0, half, RATE, count, count)
    assert_fragment(channels, half, len(channels[0]), RATE, other, count)


@pytest.mark.parametrize("count", COUNTS)
def test_other_sample_rate_keeps_every_channel(tmp_path, count):
    a = write_tones(tmp_path / "a.wav", count, rate=44100)
    b = write_tones(tmp_path / "b.wav", count, rate=48000)
    out = tmp_path / "out.wav"
    merge_directly([a, b], out)
    channels = decoded(out, count)
    half = int(48000 * SECONDS)
    assert_fragment(channels, 0, half, 48000, count, count)
    assert_fragment(channels, half, len(channels[0]), 48000, count, count)


def test_a_video_without_sound_becomes_silence_in_every_channel(tmp_path):
    a = write_tones(tmp_path / "a.wav", 9)
    video = tmp_path / "v.mp4"
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=10:duration=0.5",
         "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video)],
        check=True, timeout=120,
    )
    out = tmp_path / "out.wav"
    merge_directly([a, video], out)
    channels = decoded(out, 9)
    half = int(RATE * SECONDS)
    assert_fragment(channels, 0, half, RATE, 9, 9)
    assert_fragment(channels, half, len(channels[0]), RATE, 0, 9)


def test_through_the_real_tab_and_the_label_is_honest(tmp_path):
    done = merge_through_ui([write_tones(tmp_path / "a.wav", 9), write_tones(tmp_path / "b.wav", 2)], tmp_path / "out")
    assert done.output.suffix == ".wav"
    assert probe_media_file(done.output).primary_audio.channels == 9
    assert "9" in done.task.conversion_plan_text
    text = done.task.conversion_plan_text
    assert "ciche" in text or "silent" in text


@pytest.mark.parametrize("target", LIMITED)
@pytest.mark.parametrize("count", COUNTS)
def test_a_format_that_cannot_hold_them_is_refused_before_anything_runs(tmp_path, count, target):
    a = write_tones(tmp_path / "a.wav", count)
    b = write_tones(tmp_path / "b.wav", 2)
    out = tmp_path / f"out.{target}"

    plan = build_conversion_plan([probe_media_file(a), probe_media_file(b)], target, out)
    assert plan.too_many_channels is not None
    for language, word in (("pl", "kanał"), ("en", "channel")):
        sentence = plan.too_many_channels_text(language)
        assert word in sentence and str(count) in sentence and "WAV" in sentence
    with pytest.raises(ValueError, match="WAV"):
        build_merge_command(MergeTaskConfig(input_paths=(a, b), output_path=out, target_format=target), temp_dir=tmp_path)


@pytest.mark.parametrize(("layout", "count"), [("5.1.4", 10), ("7.1.4", 12)])
@pytest.mark.parametrize("target", ["mp3", "ac3", "flac", "m4a"])
def test_named_layouts_are_refused_too(tmp_path, layout, count, target):
    """FFmpeg can mix these down, but their top channels reach the result with no sound at all."""
    exprs = "|".join(f"0.1*sin(2*PI*{freq_of(i)}*t)" for i in range(count))
    named = tmp_path / "named.wav"
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", f"aevalsrc={exprs}:c={layout}:s=48000:d=0.3", str(named)],
        check=True, timeout=60,
    )
    assert build_conversion_plan([probe_media_file(named)], target, tmp_path / f"o.{target}").too_many_channels


@pytest.mark.parametrize("target", ["flac", "m4a", "opus", "ogg", "wav"])
def test_eight_channels_are_not_refused(tmp_path, target):
    a = write_tones(tmp_path / "a.wav", 8)
    plan = build_conversion_plan([probe_media_file(a)], target, tmp_path / f"o.{target}")
    assert plan.too_many_channels is None


@pytest.mark.parametrize("target", ["mp3", "wma", "ac3"])
def test_mixing_eight_or_fewer_down_stays_as_it_was(tmp_path, target):
    a = write_tones(tmp_path / "a.wav", 6)
    assert build_conversion_plan([probe_media_file(a)], target, tmp_path / f"o.{target}").too_many_channels is None


def test_the_merge_tab_says_it_at_once_and_blocks_the_buttons(tmp_path):
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.set_files([write_tones(tmp_path / "a.wav", 9), write_tones(tmp_path / "b.wav", 2)])
    wait_for_merge_files(view)
    assert view.btn_merge_now.isEnabled(), "WAV holds them"

    view.combo_target_format.setCurrentIndex(view.combo_target_format.findData("m4a"))
    assert not view.btn_merge_now.isEnabled()
    assert not view.btn_add_to_queue.isEnabled()
    label = view.lbl_compatibility.text()
    assert "WAV" in label and "9" in label

    view.combo_target_format.setCurrentIndex(view.combo_target_format.findData("wav"))
    assert view.btn_merge_now.isEnabled()


def test_a_task_from_an_earlier_session_fails_with_the_sentence(tmp_path):
    a = write_tones(tmp_path / "a.wav", 9)
    with pytest.raises(ValueError, match="9"):
        build_merge_command(MergeTaskConfig(input_paths=(a, a), output_path=tmp_path / "o.flac", target_format="flac"), temp_dir=tmp_path)


@pytest.mark.parametrize("fmt", [AudioOutputFormat.MP3, AudioOutputFormat.M4A, AudioOutputFormat.OPUS, AudioOutputFormat.FLAC])
def test_a_cut_to_a_format_that_cannot_hold_them_is_refused(tmp_path, fmt):
    source = write_tones(tmp_path / "a.wav", 9)
    config = CutTaskConfig(
        source_path=source, time_range=TimeRange(0.0, 0.2), output_path=tmp_path / f"o.{fmt.value}",
        cut_mode=CutMode.AUDIO_EXTRACT, output_config=AudioOutputConfig(format=fmt),
    )
    with pytest.raises(ValueError, match="WAV"):
        build_cut_command(config)


def test_a_cut_of_nine_channels_to_wav_keeps_them(tmp_path):
    source = write_tones(tmp_path / "a.wav", 9)
    out = tmp_path / "o.wav"
    config = CutTaskConfig(
        source_path=source, time_range=TimeRange(0.0, 0.3), output_path=out,
        cut_mode=CutMode.AUDIO_EXTRACT, output_config=AudioOutputConfig(format=AudioOutputFormat.WAV),
    )
    subprocess.run(build_cut_command(config).args, check=True, capture_output=True, timeout=60)
    channels = decoded(out, 9)
    assert_fragment(channels, 0, len(channels[0]), RATE, 9, 9)


def test_the_cut_tab_says_it_and_blocks_while_such_a_format_is_chosen(tmp_path):
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.set_source(write_tones(tmp_path / "a.wav", 9))
    wait_for_cut_source(view)
    view.chk_to_end.setChecked(True)
    assert view.btn_cut_now.isEnabled()

    view.chk_fmt_mp3.setChecked(True)
    assert not view.btn_cut_now.isEnabled()
    assert "WAV" in view.lbl_range_validation.text()

    view.chk_fmt_mp3.setChecked(False)
    assert view.btn_cut_now.isEnabled()


def test_the_most_channels_a_conversion_can_keep(tmp_path):
    big = write_tones(tmp_path / "big.wav", 36, seconds=0.25)
    small = write_tones(tmp_path / "small.wav", 2, seconds=0.25)
    out = tmp_path / "out.wav"
    merge_directly([big, small], out)
    channels = decoded(out, 36)
    half = len(channels[0]) // 2
    assert_fragment(channels, 0, half, RATE, 36, 36)
    assert_fragment(channels, half, len(channels[0]), RATE, 2, 36)


def test_beyond_that_a_conversion_is_refused_and_a_plain_copy_still_works(tmp_path):
    big = write_tones(tmp_path / "big.wav", 37, seconds=0.25)
    small = write_tones(tmp_path / "small.wav", 2, seconds=0.25)
    with pytest.raises(ValueError, match="37"):
        build_merge_command(MergeTaskConfig(input_paths=(big, small), output_path=tmp_path / "o.wav"), temp_dir=tmp_path)

    twin = write_tones(tmp_path / "twin.wav", 37, seconds=0.25)
    out = tmp_path / "copy.wav"
    merge_directly([big, twin], out, use_filter_complex=False)
    assert probe_media_file(out).primary_audio.channels == 37
