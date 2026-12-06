"""Files with the same number of channels but another layout are different parameters.

A stream copy joins the channels by their number, so a sound in the back center of a 6.0
file lands in the subwoofer channel of a 5.1 result.  These tests measure every channel.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import compare_merge_compatibility, probe_media_file
from stitchcut.core.models import MergeTaskConfig
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.conversion_plan import build_conversion_plan
from stitchcut.services.ffmpeg_builder import build_merge_command
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_merge_files
from tests.merge.test_merge_mixed_params_content import (
    AMP,
    decode,
    fragment_rms,
    make_audio,
    merge_through_ui,
)
from tests.plan_words import NOT_BIT_EXACT, shown

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")

SINE = f"{AMP}*sin(2*PI*1000*t)"
SOURCE_RMS = AMP * 32768 / 2 ** 0.5
SILENT = 2.0  # RMS in 16-bit units


def tone_in(path: Path, layout: str, channel_names: list[str], name: str, seconds: float = 1.0) -> Path:
    """A real WAV with the given layout and a tone in one of its channels only."""
    exprs = [SINE if ch == name else "0" for ch in channel_names]
    return make_audio(path, exprs, layout=layout, seconds=seconds)


CH_51 = ["FL", "FR", "FC", "LFE", "BL", "BR"]
CH_60 = ["FL", "FR", "FC", "BC", "SL", "SR"]
CH_QUAD = ["FL", "FR", "BL", "BR"]
CH_40 = ["FL", "FR", "FC", "BC"]
CH_21 = ["FL", "FR", "LFE"]
CH_30 = ["FL", "FR", "FC"]
CH_HEX = ["FL", "FR", "FC", "BL", "BR", "BC"]


@pytest.mark.parametrize(
    "first_layout, first_names, second_layout, second_names, tone, silent_in_result, loud_in_result",
    [
        ("5.1", CH_51, "6.0", CH_60, "BC", ["FL", "FR", "FC", "LFE"], ["BL", "BR"]),
        ("quad", CH_QUAD, "4.0", CH_40, "FC", ["BL", "BR"], ["FL", "FR"]),
        ("2.1", CH_21, "3.0", CH_30, "FC", ["LFE"], ["FL", "FR"]),
        ("5.1", CH_51, "hexagonal", CH_HEX, "BC", ["FL", "FR", "FC", "LFE"], ["BL", "BR"]),
    ],
    ids=["5.1+6.0", "quad+4.0", "2.1+3.0", "5.1+hexagonal"],
)
def test_sound_stays_where_it_belongs(
    tmp_path, first_layout, first_names, second_layout, second_names, tone, silent_in_result, loud_in_result
):
    first = tone_in(tmp_path / "a.wav", first_layout, first_names, "FL")
    second = tone_in(tmp_path / "b.wav", second_layout, second_names, tone)

    done = merge_through_ui([first, second], tmp_path / "out")
    dec = decode(done.output)

    assert probe_media_file(done.output).primary_audio.channel_layout == first_layout
    # The first file is untouched.
    rms = fragment_rms(dec, 0.0, 1.0)
    assert abs(rms[first_names.index("FL")] - SOURCE_RMS) < SOURCE_RMS * 0.01
    # The second file: nothing in the wrong channels, the sound where the layout puts it.
    rms = fragment_rms(dec, 1.0, 2.0)
    for name in silent_in_result:
        assert rms[first_names.index(name)] < SILENT, f"{name}: {rms}"
    for name in loud_in_result:
        assert rms[first_names.index(name)] > SOURCE_RMS * 0.3, f"{name}: {rms}"


def test_sixth_channel_layout_of_the_target_is_kept_with_stereo(tmp_path):
    """6.0 + stereo used to become 5.1, although the plan spoke of the 6-channel file."""
    surround = tone_in(tmp_path / "a.wav", "6.0", CH_60, "BC")
    stereo = make_audio(tmp_path / "b.wav", [SINE, "0"], layout="stereo")

    done = merge_through_ui([surround, stereo], tmp_path / "out")
    dec = decode(done.output)

    assert probe_media_file(done.output).primary_audio.channel_layout == "6.0"
    rms = fragment_rms(dec, 0.0, 1.0)
    assert abs(rms[CH_60.index("BC")] - SOURCE_RMS) < SOURCE_RMS * 0.01
    assert max(rms[i] for i, name in enumerate(CH_60) if name != "BC") < SILENT


def test_other_layout_is_a_difference_in_report_plan_and_command(tmp_path):
    files = [tone_in(tmp_path / "a.wav", "5.1", CH_51, "FL"), tone_in(tmp_path / "b.wav", "6.0", CH_60, "BC")]
    metas = [probe_media_file(f) for f in files]

    assert not compare_merge_compatibility(metas).is_compatible
    plan = build_conversion_plan(metas, "auto", tmp_path / "out.wav")
    assert not plan.is_stream_copy
    assert plan.changes_sample_values
    assert NOT_BIT_EXACT["pl"] in shown(plan, "pl")
    details = plan.get_detailed_description("pl")
    assert "6.0 → 5.1" in details
    assert "(5.1)" in details
    args = build_merge_command(MergeTaskConfig(input_paths=tuple(files), output_path=tmp_path / "out.wav")).args
    assert "copy" not in args
    assert "channel_layouts=5.1" in " ".join(args)


@pytest.mark.parametrize("language, forbidden", [("en", "Compatible"), ("pl", "Zgodne")])
def test_label_names_the_layouts(tmp_path, language, forbidden):
    set_application_language(language)
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.retranslate_ui()
    view.set_files([tone_in(tmp_path / "a.wav", "5.1", CH_51, "FL"), tone_in(tmp_path / "b.wav", "6.0", CH_60, "BC")])
    wait_for_merge_files(view)

    label = view.lbl_compatibility.text()

    assert forbidden not in label, label
    assert "5.1, 6.0" in label, label


def test_same_layout_is_still_joined_without_encoding(tmp_path):
    a = tone_in(tmp_path / "a.wav", "6.0", CH_60, "FL")
    b = tone_in(tmp_path / "b.wav", "6.0", CH_60, "BC")
    metas = [probe_media_file(p) for p in (a, b)]
    assert compare_merge_compatibility(metas).is_compatible
    assert build_conversion_plan(metas, "auto", tmp_path / "out.wav").is_stream_copy

    out = tmp_path / "out.wav"
    args = build_merge_command(MergeTaskConfig(input_paths=(a, b), output_path=out), temp_dir=tmp_path).args
    assert args[args.index("-c:a") + 1] == "copy"


def test_file_that_does_not_name_its_layout_is_not_a_difference(tmp_path):
    """A plain WAV with six channels has no layout: nothing says it differs from a 5.1 file."""
    named = tone_in(tmp_path / "a.wav", "5.1", CH_51, "FL")
    plain = tmp_path / "b.wav"
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=5.1", "-t", "0.2",
         "-c:a", "pcm_s16le", "-rf64", "never", str(plain)],
        check=True, timeout=60,
    )
    # Header rewritten as a plain PCM format without a channel mask.
    data = subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(plain), "-f", "s16le", "-c:a", "pcm_s16le", "-"],
        check=True, capture_output=True, timeout=60,
    ).stdout
    import wave

    with wave.open(str(plain), "wb") as w:
        w.setnchannels(6)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(data)

    from stitchcut.core.audio_metadata import probe_wav_fast

    meta_plain = probe_wav_fast(plain)
    assert meta_plain is not None and meta_plain.primary_audio.channel_layout is None
    report = compare_merge_compatibility([probe_media_file(named), meta_plain])
    assert not [d for d in report.differences if d.field_name == "channel_layout"]
