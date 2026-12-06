"""The compatibility label and the conversion plan describe what really happens to the sound.

Files and results come from real FFmpeg.  Where the plan promises the format of the result,
the promise is compared with a real merge made by the command the program builds.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import MergeTaskConfig
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.conversion_plan import build_conversion_plan
from stitchcut.services.ffmpeg_builder import build_merge_command
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.conversion_plan_dialog import ConversionPlanDialog
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_merge_files
from tests.plan_words import LOSSLESS, LOSSY, STREAM_COPY, shown, target_parameters

pytestmark = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg and ffprobe"
)


def _audio(path: Path, layout: str = "stereo", rate: int = 44100, codec: str | None = None, fmt: str | None = None) -> Path:
    args = ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate={rate}:duration=0.4"]
    af = f"aformat=channel_layouts={layout}"
    if fmt:
        af += f":sample_fmts={fmt}"
    args += ["-af", af]
    if codec:
        args += ["-c:a", codec]
    subprocess.run([*args, str(path)], check=True, timeout=60)
    return path


def _video(path: Path, audio_codec: str) -> Path:
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=10:duration=0.4",
         "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=0.4",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", audio_codec, "-shortest", str(path)],
        check=True, timeout=60,
    )
    return path


def _label(tmp_path: Path, files: list[Path], target: str = "auto", language: str = "en") -> str:
    set_application_language(language)
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.retranslate_ui()
    view.set_files(files)
    wait_for_merge_files(view)
    view.combo_target_format.setCurrentIndex(view.combo_target_format.findData(target))
    assert view.btn_merge_now.isEnabled()
    return view.lbl_compatibility.text()


def _plan(files: list[Path], target: str):
    return build_conversion_plan([probe_media_file(f) for f in files], target, Path(f"out.{target}"))


def _merge_and_probe(tmp_path: Path, files: list[Path], target: str) -> dict:
    out = tmp_path / f"merged.{target}"
    cmd = build_merge_command(MergeTaskConfig(
        input_paths=tuple(files), output_path=out, target_format=target, use_filter_complex=True,
    ), temp_dir=tmp_path)
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=channels,sample_rate,bits_per_raw_sample,sample_fmt",
         "-of", "json", str(out)],
        check=True, capture_output=True, text=True, timeout=60,
    )
    return json.loads(res.stdout)["streams"][0]


# --- label above the Merge button -----------------------------------------------------


def test_same_files_joined_by_copy_stay_compatible(tmp_path):
    wavs = [_audio(tmp_path / "a.wav"), _audio(tmp_path / "b.wav")]
    assert "Compatible (Lossless concatenation supported)" in _label(tmp_path, wavs)
    mp3s = [_audio(tmp_path / "a.mp3"), _audio(tmp_path / "b.mp3")]
    assert "Compatible (copied without re-encoding; each joint gets a short silence" in _label(tmp_path, mp3s)


@pytest.mark.parametrize("language, words", [("en", "two or more files"), ("pl", "co najmniej dwóch plików")])
def test_one_file_says_a_second_one_is_needed(tmp_path, language, words):
    """One file: the label said "Compatible (Lossless concatenation supported)" next to disabled buttons."""
    set_application_language(language)
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.retranslate_ui()
    view.set_files([_audio(tmp_path / "a.flac")])
    wait_for_merge_files(view)
    assert not view.btn_merge_now.isEnabled()
    label = view.lbl_compatibility.text()
    assert words in label and "ompatib" not in label and "Zgodne" not in label, label


def test_flac_says_it_is_encoded_again_without_loss(tmp_path):
    files = [_audio(tmp_path / "a.flac"), _audio(tmp_path / "b.flac")]
    label = _label(tmp_path, files)
    assert "Compatible" in label
    assert "encoded again" in label
    assert "Lossless concatenation" not in label


def test_two_mp4_files_are_reencoded_and_the_label_says_so(tmp_path):
    files = [_video(tmp_path / "a.mp4", "aac"), _video(tmp_path / "b.mp4", "aac")]
    label = _label(tmp_path, files)
    assert "Compatible" not in label
    assert "M4A (lossy)" in label


def test_two_mkv_with_ac3_are_reencoded_and_the_label_says_so(tmp_path):
    files = [_video(tmp_path / "a.mkv", "ac3"), _video(tmp_path / "b.mkv", "ac3")]
    label = _label(tmp_path, files)
    assert "Compatible" not in label
    assert "OPUS (lossy)" in label


def test_wav_to_m4a_is_lossy_in_both_languages(tmp_path):
    files = [_audio(tmp_path / "a.wav"), _audio(tmp_path / "b.wav")]
    assert "M4A (lossy)" in _label(tmp_path, files, "m4a")
    assert "M4A (stratna)" in _label(tmp_path, files, "m4a", language="pl")


def test_aac_with_m4a_names_the_real_target(tmp_path):
    files = [_audio(tmp_path / "a.aac", codec="aac"), _audio(tmp_path / "b.m4a", codec="aac")]
    label = _label(tmp_path, files)
    assert "AUTO" not in label
    assert "(lossy)" in label


def test_mono_with_stereo_is_a_conversion_and_mentions_the_level(tmp_path):
    files = [_audio(tmp_path / "a.wav", "mono"), _audio(tmp_path / "b.wav", "stereo")]
    label = _label(tmp_path, files)
    assert "Compatible" not in label
    assert "1, 2" in label
    assert "3 dB" in label
    label_pl = _label(tmp_path, files, language="pl")
    assert "Zgodne" not in label_pl
    assert "3 dB" in label_pl and "ciszej" in label_pl


def test_flac_16_with_24_bit_is_a_conversion(tmp_path):
    files = [
        _audio(tmp_path / "a.flac", fmt="s16", codec="flac"),
        _audio(tmp_path / "b.flac", fmt="s32", codec="flac"),
    ]
    label = _label(tmp_path, files)
    assert "Compatible" not in label
    assert "16, 24" in label


def test_format_list_does_not_promise_lossless_for_auto(tmp_path):
    set_application_language("en")
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.retranslate_ui()
    assert "Lossless" not in view.combo_target_format.itemText(0)
    set_application_language("pl")
    view.retranslate_ui()
    assert "ezstrat" not in view.combo_target_format.itemText(0)


# --- conversion plan ------------------------------------------------------------------


def test_plan_flac_16_with_24_is_not_called_a_stream_copy(tmp_path):
    files = [
        _audio(tmp_path / "a.flac", fmt="s16", codec="flac"),
        _audio(tmp_path / "b.flac", fmt="s32", codec="flac"),
    ]
    plan = _plan(files, "flac")
    assert plan.is_stream_copy is False
    assert STREAM_COPY["en"] not in shown(plan, "en")
    assert STREAM_COPY["pl"] not in shown(plan, "pl")
    assert LOSSLESS["en"] in shown(plan, "en")
    assert _merge_and_probe(tmp_path, files, "flac")["bits_per_raw_sample"] == "24"


def test_plan_flac_same_parameters_does_not_claim_a_direct_copy(tmp_path):
    files = [_audio(tmp_path / "a.flac"), _audio(tmp_path / "b.flac")]
    plan = _plan(files, "flac")
    assert "direct stream copy" not in plan.get_detailed_description(language="en")
    assert "bezpośredniego kopiowania" not in plan.get_detailed_description(language="pl")


def test_plan_wav_32_bit_to_flac_is_not_lossless(tmp_path):
    files = [_audio(tmp_path / "a.wav", codec="pcm_s32le"), _audio(tmp_path / "b.wav", codec="pcm_s32le")]
    plan = _plan(files, "flac")
    assert plan.target_bit_depth == 24
    assert plan.has_lossy_operations is True
    assert LOSSY["en"] in shown(plan, "en")
    assert LOSSY["pl"] in shown(plan, "pl")
    assert "a.wav" in plan.get_detailed_description(language="en")
    assert _merge_and_probe(tmp_path, files, "flac")["bits_per_raw_sample"] == "24"


def test_plan_stereo_with_surround_to_mp3_promises_two_channels(tmp_path):
    files = [_audio(tmp_path / "a.wav", "stereo"), _audio(tmp_path / "b.wav", "5.1")]
    plan = _plan(files, "mp3")
    assert plan.output_channels == 2
    assert "6 " not in target_parameters(plan, "en")
    assert "6 " not in target_parameters(plan, "pl")
    assert "2 ch (stereo)" in plan.get_detailed_description(language="en")
    assert "b.wav" in plan.get_detailed_description(language="en")
    assert "mono" not in plan.get_detailed_description(language="pl")
    assert ConversionPlanDialog(plan=plan).txt_plan.toPlainText().count("mono") == 0
    assert _merge_and_probe(tmp_path, files, "mp3")["channels"] == 2


def test_plan_surround_is_not_described_as_mono(tmp_path):
    files = [_audio(tmp_path / "a.wav", "stereo"), _audio(tmp_path / "b.wav", "5.1")]
    plan = _plan(files, "wav")
    for language in ("en", "pl"):
        text = plan.get_detailed_description(language=language)
        assert "(5.1)" in text
        assert "mono" not in text
    assert "kan." not in target_parameters(plan, "en")


@pytest.mark.parametrize(
    ("target", "rate", "expected"),
    [("opus", 44100, 48000), ("mp3", 96000, 48000), ("mp3", 44100, 44100), ("m4a", 96000, 96000)],
)
def test_plan_promises_the_sample_rate_the_encoder_really_gives(tmp_path, target, rate, expected):
    files = [_audio(tmp_path / "a.wav", rate=rate), _audio(tmp_path / "b.wav", rate=rate)]
    plan = _plan(files, target)
    assert plan.output_sample_rate == expected
    assert f"{expected} Hz" in target_parameters(plan, "en")
    assert int(_merge_and_probe(tmp_path, files, target)["sample_rate"]) == expected


def test_plan_mono_in_stereo_is_not_called_lossless(tmp_path):
    files = [_audio(tmp_path / "a.wav", "mono"), _audio(tmp_path / "b.wav", "stereo")]
    plan = _plan(files, "wav")
    assert plan.has_lossy_operations is False
    assert LOSSLESS["en"] not in shown(plan, "en")
    assert LOSSLESS["pl"] not in shown(plan, "pl")
    assert "3 dB" in plan.get_detailed_description(language="en")
    assert "3 dB" in plan.get_detailed_description(language="pl")
    assert "mathematically lossless" not in plan.get_detailed_description(language="en")


def test_plan_resampling_is_not_called_lossless(tmp_path):
    files = [_audio(tmp_path / "a.wav", rate=44100), _audio(tmp_path / "b.wav", rate=48000)]
    plan = _plan(files, "wav")
    assert LOSSLESS["en"] not in shown(plan, "en")
    assert "bezstratna" not in plan.get_detailed_description(language="pl")


def test_plan_float_to_integer_is_not_called_lossless(tmp_path):
    files = [_audio(tmp_path / "a.wav", codec="pcm_f32le"), _audio(tmp_path / "b.wav", codec="pcm_s16le")]
    plan = _plan(files, "wav")
    assert plan.has_lossy_operations is True
    assert LOSSY["en"] in shown(plan, "en")
    assert "a.wav" in plan.get_detailed_description(language="en")


def test_plan_wider_samples_stay_lossless(tmp_path):
    files = [_audio(tmp_path / "a.wav", codec="pcm_s16le"), _audio(tmp_path / "b.wav", codec="pcm_s24le")]
    plan = _plan(files, "wav")
    assert LOSSLESS["en"] in shown(plan, "en")
    assert plan.changes_sample_values is False


def test_dialog_offers_to_hide_itself_only_for_really_lossless_plans(tmp_path):
    set_application_language("en")
    changed = _plan([_audio(tmp_path / "a.wav", "mono"), _audio(tmp_path / "b.wav", "stereo")], "wav")
    dialog = ConversionPlanDialog(plan=changed)
    assert dialog.chk_do_not_show is None
    assert "Lossless" not in dialog.lbl_banner.text()
    assert "3 dB" in dialog.txt_plan.toPlainText()
    assert "mathematically" not in dialog.txt_plan.toPlainText()

    exact = _plan([_audio(tmp_path / "c.flac"), _audio(tmp_path / "d.flac")], "wav")
    assert ConversionPlanDialog(plan=exact).chk_do_not_show is not None
