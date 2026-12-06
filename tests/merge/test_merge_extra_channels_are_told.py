"""When OPUS or OGG give the result more channels than its source, the plan says so.

These formats store fixed layouts, so 2.1 becomes 5.1 with the extra channels silent.
The sound is right, but the user who chooses the format has to know what the file will hold.
"""

from __future__ import annotations

import shutil

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.services.conversion_plan import build_conversion_plan
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.conversion_plan_dialog import ConversionPlanDialog
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files
from tests.merge.test_merge_mixed_params_content import decode, merge_through_ui, rms_16bit
from tests.merge.test_merge_opus_channel_layouts import every_channel_has_a_tone

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not available")

SENTENCE = {"pl": "dodatkowe kanały będą ciche", "en": "the extra channels are silent"}


def plan_for(tmp_path, layout: str, target: str):
    files = [every_channel_has_a_tone(tmp_path / f"{i}.wav", layout) for i in range(2)]
    return build_conversion_plan([probe_media_file(f) for f in files], target, tmp_path / f"out.{target}")


@pytest.mark.parametrize(
    ("layout", "target", "result"),
    [
        ("2.1", "opus", "5.1"),
        ("3.0(back)", "opus", "quad"),
        ("4.0", "ogg", "5.1"),
        ("6.0", "opus", "7.1"),
        ("hexagonal", "ogg", "7.1"),
    ],
)
@pytest.mark.parametrize("language", ["pl", "en"])
def test_the_plan_says_what_is_added(tmp_path, layout, target, result, language):
    plan = plan_for(tmp_path, layout, target)
    details = plan.get_detailed_description(language=language)
    assert SENTENCE[language] in details
    assert f"{layout} → {result}" in details
    assert "0.wav" in details


@pytest.mark.parametrize(("layout", "target"), [("stereo", "opus"), ("5.1", "opus"), ("7.1", "ogg"), ("5.0", "ogg"), ("mono", "ogg")])
def test_nothing_is_said_when_no_channel_is_added(tmp_path, layout, target):
    details = plan_for(tmp_path, layout, target).get_detailed_description(language="en")
    assert SENTENCE["en"] not in details


def test_the_plan_window_says_it_too(tmp_path):
    dialog = ConversionPlanDialog(plan=plan_for(tmp_path, "2.1", "opus"))
    text = dialog._build_plan_text()
    assert "extra channels are silent" in text and "2.1 → 5.1" in text


def test_a_smaller_file_next_to_a_bigger_one_is_named(tmp_path):
    big = every_channel_has_a_tone(tmp_path / "big.wav", "5.1")
    small = every_channel_has_a_tone(tmp_path / "small.wav", "stereo")
    plan = build_conversion_plan([probe_media_file(big), probe_media_file(small)], "opus", tmp_path / "out.opus")
    line = next(x for x in plan.get_detailed_description(language="en").splitlines() if SENTENCE["en"] in x)
    assert "small.wav" in line and "big.wav" not in line


def test_mono_in_a_stereo_result_keeps_its_own_note(tmp_path):
    """Both channels carry the mono sound there, so "silent" would be untrue."""
    mono = every_channel_has_a_tone(tmp_path / "m.wav", "mono")
    stereo = every_channel_has_a_tone(tmp_path / "s.wav", "stereo")
    plan = build_conversion_plan([probe_media_file(mono), probe_media_file(stereo)], "opus", tmp_path / "out.opus")
    details = plan.get_detailed_description(language="en")
    assert SENTENCE["en"] not in details
    assert "3 dB" in details


def test_measured_through_the_tab_the_extra_channels_are_silent_and_the_label_says_it(tmp_path):
    files = [every_channel_has_a_tone(tmp_path / f"{i}.wav", "2.1") for i in range(2)]
    done = merge_through_ui(files, tmp_path / "out", target_format="opus")

    assert "extra channels are silent" in done.view.lbl_compatibility.text()
    assert "2.1 → 5.1" in done.task.conversion_plan_text
    result = decode(done.output)
    assert result.channels == 6
    # 5.1 is FL FR FC LFE BL BR: FC, BL and BR are the additions.
    for channel in (2, 4, 5):
        assert rms_16bit(result.channel(channel)) < 2.0


def test_the_label_is_quiet_for_a_layout_that_fits(tmp_path):
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = MergeView(queue_manager=qm)
    view.set_files([every_channel_has_a_tone(tmp_path / f"{i}.wav", "5.1") for i in range(2)])
    wait_for_merge_files(view)
    view.combo_target_format.setCurrentIndex(view.combo_target_format.findData("opus"))
    assert "extra channels" not in view.lbl_compatibility.text()


def test_the_cut_tab_says_it_for_opus_only_while_opus_is_chosen(tmp_path):
    qm = QueueManager(config_dir=tmp_path / "cfg")
    view = CutView(queue_manager=qm)
    view.set_source(every_channel_has_a_tone(tmp_path / "a.wav", "2.1"))
    wait_for_cut_source(view)
    view.chk_to_end.setChecked(True)
    assert "extra channels" not in view.lbl_range_validation.text()

    view.chk_fmt_opus.setChecked(True)
    assert "extra channels are silent" in view.lbl_range_validation.text()
    assert "5.1" in view.lbl_range_validation.text()

    view.chk_fmt_opus.setChecked(False)
    assert "extra channels" not in view.lbl_range_validation.text()
