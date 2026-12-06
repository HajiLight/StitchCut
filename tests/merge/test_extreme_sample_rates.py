"""Sample rates an encoder does not take: the plan refuses at once and suggests WAV; nothing ends in an FFmpeg error.

Measured on the FFmpeg the tests run with: Vorbis takes 200 000 Hz at most, FLAC 1 048 575 Hz
(the format stores 20 bits), WMA at least 3 Hz.  FLAC between 655 360 Hz and that limit, and
under 160 Hz, failed only because FFmpeg chose a block size FLAC does not have; that is fixed.
WMA above 48 kHz failed although the plan said 48 000 Hz; the result now gets that rate.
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
from stitchcut.core.models import AudioOutputConfig, AudioOutputFormat, CutMode, CutTaskConfig, MergeTaskConfig, TimeRange
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.conversion_plan import build_conversion_plan
from stitchcut.services.ffmpeg_builder import build_cut_command, build_merge_command
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.cut_view import CutView
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_cut_source, wait_for_merge_files
from tests.merge.test_merge_mixed_params_content import merge_directly

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="ffmpeg not available")

MERGE_TARGETS = ("wav", "flac", "mp3", "m4a", "aac", "opus", "ogg", "wma", "ac3", "eac3", "mka", "aiff")
RATES = (1, 2, 3, 100, 159, 160, 48001, 200000, 200001, 655359, 655360, 1048575, 1048576, 4000000)


def refused(target: str, rate: int) -> bool:
    """What FFmpeg's encoders do not take (measured), so the plan has to refuse."""
    return (
        (target == "ogg" and rate > 200000)
        or (target in ("flac", "mka") and rate > 1048575)
        or (target == "wma" and rate < 8000)
    )


def tone_wav(path: Path, rate: int, channels: int, samples: int | None = None) -> Path:
    """A slow sine, so every rate holds the same shape."""
    count = samples if samples is not None else max(800, rate // 20)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(
            int(8000 * math.sin(i * 0.01)).to_bytes(2, "little", signed=True) * channels for i in range(count)
        ))
    return path


def pair(tmp_path: Path, rate: int, samples: int | None = None) -> list[Path]:
    """Mono + stereo: the merge has to encode."""
    return [tone_wav(tmp_path / "a.wav", rate, 1, samples), tone_wav(tmp_path / "b.wav", rate, 2, samples)]


def merge_config(files: list[Path], out: Path, target: str) -> MergeTaskConfig:
    return MergeTaskConfig(input_paths=tuple(files), output_path=out, target_format=target)


def pcm(path: Path) -> array:
    raw = subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(path), "-f", "s16le", "-c:a", "pcm_s16le", "-"],
        check=True, capture_output=True, timeout=120,
    ).stdout
    out = array("h")
    out.frombytes(raw)
    return out


@pytest.mark.parametrize("rate", RATES)
def test_every_merge_is_refused_by_the_plan_or_ends_without_an_ffmpeg_error(tmp_path, rate):
    """No target is promised and then refused by FFmpeg (all formats, rates around each limit)."""
    files = pair(tmp_path, rate)
    metas = [probe_media_file(f) for f in files]
    wrong: list[str] = []
    for target in MERGE_TARGETS:
        out = tmp_path / f"out.{target}"
        refuses = build_conversion_plan(metas, target, out).unsupported_rate is not None
        if refuses != refused(target, rate):
            wrong.append(f"{target}: plan refuses={refuses}")
            continue
        if refuses:
            with pytest.raises(ValueError, match="WAV"):
                build_merge_command(merge_config(files, out, target), temp_dir=tmp_path)
            continue
        args = build_merge_command(merge_config(files, out, target), temp_dir=tmp_path).args
        proc = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=300)
        if proc.returncode != 0:
            wrong.append(f"{target}: FFmpeg {proc.returncode}: {proc.stderr[-300:]}")
        out.unlink(missing_ok=True)
    assert not wrong, wrong


@pytest.mark.parametrize(("target", "rate"), [("flac", 700000), ("flac", 1048575), ("flac", 159), ("flac", 1), ("mka", 1048575), ("flac", 100)])
def test_flac_at_these_rates_keeps_every_sample(tmp_path, target, rate):
    """One second, so FFmpeg uses its own block size; before, these ended in 'invalid block size'."""
    files = pair(tmp_path, rate, samples=max(rate, 800))
    out = tmp_path / f"out.{target}"
    merge_directly(files, out, target_format=target)  # the validator compares the samples too
    assert probe_media_file(out).primary_audio.sample_rate == rate
    stereo = pcm(files[1])
    result = pcm(out)
    assert len(result) == 2 * len(pcm(files[0])) + len(stereo)
    assert result[-len(stereo):] == stereo


@pytest.mark.parametrize("rate", [48001, 96000, 192000])
def test_wma_gets_the_rate_its_plan_says(tmp_path, rate):
    files = pair(tmp_path, rate)
    out = tmp_path / "out.wma"
    plan = build_conversion_plan([probe_media_file(f) for f in files], "wma", out)
    merge_directly(files, out, target_format="wma")
    assert probe_media_file(out).primary_audio.sample_rate == plan.output_sample_rate == min(rate, 48000)


@pytest.mark.parametrize(
    ("target", "rate", "words_pl", "words_en"),
    [
        ("ogg", 384000, ("384000 Hz", "OGG", "200000 Hz", "WAV"), ("384000 Hz", "OGG", "200000 Hz", "WAV")),
        ("flac", 1100000, ("1100000 Hz", "FLAC", "1048575 Hz", "WAV"), ("1100000 Hz", "FLAC", "1048575 Hz", "WAV")),
        ("wma", 2, ("2 Hz", "WMA", "8000 Hz", "WAV"), ("2 Hz", "WMA", "8000 Hz", "WAV")),
    ],
)
def test_the_refusal_names_the_rate_the_limit_and_wav(tmp_path, target, rate, words_pl, words_en):
    metas = [probe_media_file(f) for f in pair(tmp_path, rate)]
    plan = build_conversion_plan(metas, target, tmp_path / f"o.{target}")
    pl, en = plan.unsupported_rate_text("pl"), plan.unsupported_rate_text("en")
    assert all(w in pl for w in words_pl) and "częstotliwo" in pl, pl
    assert all(w in en for w in words_en) and "sample rate" in en, en


@pytest.mark.parametrize("language", ["pl", "en"])
def test_the_merge_tab_says_it_at_once_and_blocks_the_buttons(tmp_path, language):
    set_application_language(language)
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    big = tone_wav(tmp_path / "big.wav", 1100000, 2)
    view.set_files([big, tone_wav(tmp_path / "small.wav", 1100000, 1)])
    wait_for_merge_files(view)
    assert view.btn_merge_now.isEnabled(), "WAV keeps the rate"

    view.combo_target_format.setCurrentIndex(view.combo_target_format.findData("flac"))
    assert not view.btn_merge_now.isEnabled()
    assert not view.btn_add_to_queue.isEnabled()
    label = view.lbl_compatibility.text()
    assert "1100000 Hz" in label and "FLAC" in label and "WAV" in label
    assert ("częstotliwo" in label) == (language == "pl")

    view.combo_target_format.setCurrentIndex(view.combo_target_format.findData("wav"))
    assert view.btn_merge_now.isEnabled()


@pytest.mark.parametrize("language", ["pl", "en"])
def test_an_ogg_list_with_a_file_beyond_vorbis_is_refused_in_the_tab(tmp_path, language):
    """OGG is not in the list: it is the target when the first file is OGG ("Auto")."""
    set_application_language(language)
    first = tmp_path / "first.ogg"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "sine=duration=0.5", "-c:a", "libvorbis", str(first)], check=True, timeout=60)
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.set_files([first, tone_wav(tmp_path / "hi.wav", 384000, 2)])
    wait_for_merge_files(view)
    assert not view.btn_merge_now.isEnabled()
    label = view.lbl_compatibility.text()
    assert "384000 Hz" in label and "OGG" in label and "200000 Hz" in label and "WAV" in label

    view.combo_target_format.setCurrentIndex(view.combo_target_format.findData("wav"))
    assert view.btn_merge_now.isEnabled()


def test_two_flac_files_at_such_a_rate_are_encoded_again_without_an_error(tmp_path):
    """FLAC + FLAC is encoded again for its header: that encoder gets the block size too."""
    files = []
    for name, freq in (("a", 0.01), ("b", 0.02)):
        wav = tone_wav(tmp_path / f"{name}.wav", 700000, 2, samples=700000)
        flac = tmp_path / f"{name}.flac"
        subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(wav), "-c:a", "flac", "-frame_size", "32768", str(flac)], check=True, timeout=120)
        files.append(flac)
    out = tmp_path / "out.flac"
    plan = build_conversion_plan([probe_media_file(f) for f in files], "auto", out)
    assert plan.reencodes_same_format and plan.unsupported_rate is None
    merge_directly(files, out)
    assert pcm(out) == pcm(files[0]) + pcm(files[1])


def _cut(source: Path, out: Path, fmt: AudioOutputFormat) -> CutTaskConfig:
    return CutTaskConfig(
        source_path=source, time_range=TimeRange(0.0, None, is_to_end=True), output_path=out,
        cut_mode=CutMode.AUDIO_EXTRACT, output_config=AudioOutputConfig(format=fmt),
    )


@pytest.mark.parametrize("rate", [1, 100, 159, 160, 200000, 200001, 655360, 700000, 1048575, 1048576, 4000000])
def test_every_cut_is_refused_or_ends_without_an_ffmpeg_error(tmp_path, rate):
    source = tone_wav(tmp_path / "s.wav", rate, 2, samples=max(2000, rate // 5))
    meta = probe_media_file(source)
    wrong: list[str] = []
    for fmt in AudioOutputFormat:
        if fmt is AudioOutputFormat.ORIGINAL:
            continue
        out = tmp_path / f"o.{fmt.value}"
        expected_refusal = refused(fmt.value, rate)
        try:
            args = build_cut_command(_cut(source, out, fmt), source_metadata=meta).args
        except ValueError as error:
            if not expected_refusal or "WAV" not in str(error):
                wrong.append(f"{fmt.value}: refused: {error}")
            continue
        if expected_refusal:
            wrong.append(f"{fmt.value}: not refused")
            continue
        proc = subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=300)
        if proc.returncode != 0:
            wrong.append(f"{fmt.value}: FFmpeg {proc.returncode}: {proc.stderr[-300:]}")
        out.unlink(missing_ok=True)
    assert not wrong, wrong


@pytest.mark.parametrize("rate", [100, 700000])
def test_a_flac_cut_at_these_rates_is_exact_to_the_sample(tmp_path, rate):
    source = tone_wav(tmp_path / "s.wav", rate, 2, samples=max(2000, rate))
    out = tmp_path / "o.flac"
    subprocess.run(build_cut_command(_cut(source, out, AudioOutputFormat.FLAC), source_metadata=probe_media_file(source)).args,
                   check=True, capture_output=True, timeout=300)
    assert pcm(out) == pcm(source)


@pytest.mark.parametrize("language", ["pl", "en"])
def test_the_cut_tab_says_it_and_blocks_while_such_a_format_is_chosen(tmp_path, language):
    set_application_language(language)
    view = CutView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.set_source(tone_wav(tmp_path / "s.wav", 1100000, 2, samples=110000))
    wait_for_cut_source(view)
    view.chk_to_end.setChecked(True)
    assert view.btn_cut_now.isEnabled()

    view.chk_fmt_flac.setChecked(True)
    assert not view.btn_cut_now.isEnabled()
    text = view.lbl_range_validation.text()
    assert "1100000 Hz" in text and "FLAC" in text and "WAV" in text
    assert ("częstotliwo" in text) == (language == "pl")

    view.chk_fmt_flac.setChecked(False)
    assert view.btn_cut_now.isEnabled()
