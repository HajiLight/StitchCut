"""Every channel layout reaches OPUS and OGG with each channel in its place.

The Opus encoder takes a few layouts only: for 2.1 and 4.0 FFmpeg stopped with "Invalid
channel layout" after the plan had promised the result.  Two more traps were found while
measuring: FFmpeg moves the channels of 5.0 and 6.1 in Opus, and the Vorbis encoder takes
any layout and renames its speakers by number.  Every channel is measured here, for merging
and for cutting.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import AudioOutputConfig, AudioOutputFormat, CutMode, CutTaskConfig, TimeRange
from stitchcut.services.conversion_plan import build_conversion_plan
from stitchcut.services.ffmpeg_builder import build_cut_command
from tests.merge.test_merge_mixed_params_content import (
    AMP,
    decode,
    make_audio,
    merge_directly,
    merge_through_ui,
    tone_16bit,
)

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")

CHANNELS = {
    "mono": ["FC"],
    "stereo": ["FL", "FR"],
    "2.1": ["FL", "FR", "LFE"],
    "3.0": ["FL", "FR", "FC"],
    "3.0(back)": ["FL", "FR", "BC"],
    "3.1": ["FL", "FR", "FC", "LFE"],
    "4.0": ["FL", "FR", "FC", "BC"],
    "quad": ["FL", "FR", "BL", "BR"],
    "quad(side)": ["FL", "FR", "SL", "SR"],
    "4.1": ["FL", "FR", "FC", "LFE", "BC"],
    "5.0": ["FL", "FR", "FC", "BL", "BR"],
    "5.0(side)": ["FL", "FR", "FC", "SL", "SR"],
    "5.1": ["FL", "FR", "FC", "LFE", "BL", "BR"],
    "5.1(side)": ["FL", "FR", "FC", "LFE", "SL", "SR"],
    "6.0": ["FL", "FR", "FC", "BC", "SL", "SR"],
    "6.0(front)": ["FL", "FR", "FLC", "FRC", "SL", "SR"],
    "hexagonal": ["FL", "FR", "FC", "BL", "BR", "BC"],
    "6.1": ["FL", "FR", "FC", "LFE", "BC", "SL", "SR"],
    "6.1(back)": ["FL", "FR", "FC", "LFE", "BL", "BR", "BC"],
    "7.0": ["FL", "FR", "FC", "BL", "BR", "SL", "SR"],
    "7.1": ["FL", "FR", "FC", "LFE", "BL", "BR", "SL", "SR"],
    "7.1(wide)": ["FL", "FR", "FC", "LFE", "BL", "BR", "FLC", "FRC"],
}
# Result layout for every layout above: where a named channel exists it must stay itself; a
# name missing there goes to its nearest speakers (a back center to both back speakers).
OPUS_RESULT = {
    "mono": "mono", "stereo": "stereo", "2.1": "5.1", "3.0": "3.0", "3.0(back)": "quad", "3.1": "5.1",
    "4.0": "5.1", "quad": "quad", "quad(side)": "quad", "4.1": "5.1", "5.0": "5.1", "5.0(side)": "5.1",
    "5.1": "5.1", "5.1(side)": "5.1", "6.0": "7.1", "6.0(front)": "7.1", "hexagonal": "7.1",
    "6.1": "7.1", "6.1(back)": "7.1", "7.0": "7.1", "7.1": "7.1", "7.1(wide)": "7.1",
}
# Vorbis keeps 5.0 and 6.1, which come back unchanged there.
OGG_RESULT = {**OPUS_RESULT, "5.0": "5.0", "6.1": "6.1"}
SECONDS = 0.6
FULL_SCALE = AMP * 32768


def freq_of(index: int, name: str) -> float:
    """The subwoofer channel carries low sound only, the others a tone of their own."""
    return 60.0 if name == "LFE" else 500.0 + 300.0 * index


def every_channel_has_a_tone(path: Path, layout: str) -> Path:
    exprs = [f"{AMP}*sin(2*PI*{freq_of(i, name)}*t)" for i, name in enumerate(CHANNELS[layout])]
    return make_audio(path, exprs, layout=layout, rate=48000, seconds=SECONDS)


def assert_every_channel_in_place(result: Path, source_layout: str, expected_layout: str) -> None:
    assert probe_media_file(result).primary_audio.channel_layout == expected_layout
    dec = decode(result)
    result_names = CHANNELS[expected_layout]
    first = int(0.15 * dec.rate) * dec.channels
    last = int((SECONDS - 0.1) * dec.rate) * dec.channels
    for i, name in enumerate(CHANNELS[source_layout]):
        freq = freq_of(i, name)
        levels = [
            tone_16bit(dec.samples[first + ch : last : dec.channels], freq, dec.rate)
            for ch in range(dec.channels)
        ]
        if name in result_names:
            measured = levels[result_names.index(name)]
            # Eight channels share 128 kbps and pairs are coded together, hence the wide limit.
            assert abs(measured - FULL_SCALE) < FULL_SCALE * 0.45, f"{name}: {levels}, expected {FULL_SCALE}"
            others = [v for ch, v in enumerate(levels) if ch != result_names.index(name)]
            assert max(others, default=0.0) < measured, f"{name} is louder elsewhere: {levels}"
        else:
            assert max(levels) > FULL_SCALE * 0.3, f"{name} is lost: {levels}"


@pytest.mark.parametrize("layout", sorted(CHANNELS))
def test_merge_to_opus_keeps_every_channel_in_place(tmp_path, layout):
    files = [every_channel_has_a_tone(tmp_path / f"{n}.wav", layout) for n in "ab"]
    merge_directly(files, tmp_path / "out.opus", target_format="opus")
    assert_every_channel_in_place(tmp_path / "out.opus", layout, OPUS_RESULT[layout])


@pytest.mark.parametrize("layout", sorted(CHANNELS))
def test_merge_to_ogg_keeps_every_channel_in_place(tmp_path, layout):
    files = [every_channel_has_a_tone(tmp_path / f"{n}.wav", layout) for n in "ab"]
    merge_directly(files, tmp_path / "out.ogg", target_format="ogg")
    assert_every_channel_in_place(tmp_path / "out.ogg", layout, OGG_RESULT[layout])


@pytest.mark.parametrize("layout", ["2.1", "4.0"])
def test_real_merge_tab_takes_the_layouts_ffmpeg_refused(tmp_path, layout):
    files = [every_channel_has_a_tone(tmp_path / f"{n}.wav", layout) for n in "ab"]
    done = merge_through_ui(files, tmp_path / "out", "opus")  # fails when FFmpeg refuses the layout
    assert_every_channel_in_place(done.output, layout, OPUS_RESULT[layout])


@pytest.mark.parametrize(
    "layout, fmt, expected",
    [
        ("2.1", AudioOutputFormat.OPUS, "5.1"),
        ("4.0", AudioOutputFormat.OPUS, "5.1"),
        ("5.0", AudioOutputFormat.OPUS, "5.1"),
        ("6.1", AudioOutputFormat.OPUS, "7.1"),
        ("7.1", AudioOutputFormat.OPUS, "7.1"),
        ("2.1", AudioOutputFormat.OGG, "5.1"),
        ("4.0", AudioOutputFormat.OGG, "5.1"),
        ("7.0", AudioOutputFormat.OGG, "7.1"),
    ],
)
def test_cut_keeps_every_channel_in_place(tmp_path, layout, fmt, expected):
    source = every_channel_has_a_tone(tmp_path / "a.wav", layout)
    out = tmp_path / f"out.{fmt.value}"
    cmd = build_cut_command(
        CutTaskConfig(
            source_path=source,
            time_range=TimeRange(start_seconds=0.0, end_seconds=SECONDS),
            output_path=out,
            cut_mode=CutMode.AUDIO_EXTRACT,
            output_config=AudioOutputConfig(format=fmt),
        )
    )
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    assert_every_channel_in_place(out, layout, expected)


@pytest.mark.parametrize(
    "layout, target, promised",
    [("2.1", "opus", "5.1"), ("4.0", "opus", "5.1"), ("5.0", "opus", "5.1"), ("6.1", "opus", "7.1"), ("4.0", "ogg", "5.1")],
)
def test_plan_promises_what_the_file_really_gets(tmp_path, layout, target, promised):
    files = [every_channel_has_a_tone(tmp_path / f"{n}.wav", layout) for n in "ab"]
    plan = build_conversion_plan([probe_media_file(f) for f in files], target, tmp_path / f"out.{target}")

    assert plan.get_channel_layout() == promised
    assert plan.output_channels == len(CHANNELS[promised])
    details = plan.get_detailed_description("pl")
    assert f"({promised})" in details
    assert f"{layout} → {promised}" in details


def test_other_targets_do_not_change_the_layout(tmp_path):
    files = [every_channel_has_a_tone(tmp_path / f"{n}.wav", "2.1") for n in "ab"]
    plan = build_conversion_plan([probe_media_file(f) for f in files], "flac", tmp_path / "out.flac")
    assert plan.get_channel_layout() == "2.1"
    assert plan.output_channels == 3
