"""ADPCM, GSM and G.723.1: a merge has no gaps at its joints, and the plan says what it costs.

These codecs store sound in blocks of fixed size.  The decoder returns every block whole, also
the unused end of the last one, so a copy leaves almost silence at each joint: up to 200 ms at
8 kHz.  The author's decision: the result is PCM, with only the real samples of every file.
"""

from __future__ import annotations

from array import array
import math
from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.audio_metadata import probe_media_file
from stitchcut.core.models import MergeTaskConfig
from stitchcut.i18n.catalog import set_application_language
from stitchcut.services.audio_validator import validate_merged_file
from stitchcut.services.conversion_plan import build_conversion_plan
import stitchcut.services.ffmpeg_builder as builder
from stitchcut.services.ffmpeg_builder import build_merge_command
from stitchcut.services.queue_manager import QueueManager
from stitchcut.ui.merge_view import MergeView
from tests.qt_wait import wait_for_merge_files
from tests.merge.test_merge_mixed_params_content import merge_through_ui

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")

BLOCK_CODECS = [
    pytest.param("adpcm_ms", ["-c:a", "adpcm_ms"], 44100, id="ms_44k"),
    pytest.param("adpcm_ms", ["-c:a", "adpcm_ms"], 8000, id="ms_8k"),
    pytest.param("adpcm_ima_wav", ["-c:a", "adpcm_ima_wav"], 44100, id="ima_44k"),
    pytest.param("adpcm_ima_wav", ["-c:a", "adpcm_ima_wav"], 8000, id="ima_8k"),
    pytest.param("adpcm_yamaha", ["-c:a", "adpcm_yamaha"], 44100, id="yamaha_44k"),
    pytest.param("gsm_ms", ["-c:a", "libgsm_ms"], 8000, id="gsm_8k"),
    pytest.param("g723_1", ["-c:a", "g723_1", "-b:a", "6300"], 8000, id="g723_8k"),
]
LEVEL = 0.25
SECONDS = 0.31
GAP_WINDOW_SEC = 0.01


def tone(path: Path, freq: float, codec_args: list[str], rate: int, seconds: float = SECONDS) -> Path:
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
         "-i", f"aevalsrc={LEVEL}*sin(2*PI*{freq}*t):s={rate}:c=mono:d={seconds}", *codec_args, str(path)],
        check=True, timeout=120,
    )
    return path


def samples(path: Path) -> array:
    raw = subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(path), "-map", "0:a:0", "-f", "s16le", "-c:a", "pcm_s16le", "-"],
        check=True, capture_output=True, timeout=120,
    ).stdout
    out = array("h")
    out.frombytes(raw)
    return out


def quietest_window_rms(values: array, rate: int, skip_sec: float = 0.05) -> float:
    """RMS of the quietest short window: a gap at a joint shows up here, and nowhere else."""
    size = int(GAP_WINDOW_SEC * rate)
    skip = int(skip_sec * rate)
    lowest = float("inf")
    for start in range(skip, len(values) - size - skip, size // 2):
        window = values[start : start + size]
        lowest = min(lowest, math.sqrt(sum(v * v for v in window) / size))
    return lowest


@pytest.mark.parametrize("codec, codec_args, rate", BLOCK_CODECS)
def test_merge_gives_pcm_with_only_the_real_samples(tmp_path, codec, codec_args, rate):
    first = tone(tmp_path / "a.wav", 440.0, codec_args, rate)
    second = tone(tmp_path / "b.wav", 440.0, codec_args, rate, seconds=0.77)

    done = merge_through_ui([first, second], tmp_path / "out")  # includes validation

    info = probe_media_file(done.output).primary_audio
    assert info.codec_name == "pcm_s16le"
    assert info.sample_rate == rate
    real = [round(SECONDS * rate), round(0.77 * rate)]  # the length of the recordings, not of the blocks
    decoded = [samples(f) for f in (first, second)]
    expected = decoded[0][: real[0]] + decoded[1][: real[1]]
    assert samples(done.output) == expected


@pytest.mark.parametrize("codec, codec_args, rate", BLOCK_CODECS)
def test_no_gap_at_the_joint(tmp_path, codec, codec_args, rate):
    first = tone(tmp_path / "a.wav", 440.0, codec_args, rate)
    second = tone(tmp_path / "b.wav", 440.0, codec_args, rate)
    third = tone(tmp_path / "c.wav", 440.0, codec_args, rate)
    full_rms = LEVEL * 32768 / math.sqrt(2)

    done = merge_through_ui([first, second, third], tmp_path / "out")

    values = samples(done.output)
    assert quietest_window_rms(values, rate) > full_rms * 0.15  # G.723.1 starts softly
    assert len(values) == 3 * round(SECONDS * rate)


def test_copy_would_have_had_a_gap(tmp_path):
    """The measurement above can see a gap: the plain copy has one."""
    codec_args, rate = ["-c:a", "adpcm_ms"], 8000
    first = tone(tmp_path / "a.wav", 440.0, codec_args, rate)
    second = tone(tmp_path / "b.wav", 440.0, codec_args, rate)
    listing = tmp_path / "list.txt"
    listing.write_text(f"file '{first.as_posix()}'\nfile '{second.as_posix()}'\n", encoding="utf-8")
    out = tmp_path / "copy.wav"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(out)], check=True, timeout=60)
    assert quietest_window_rms(samples(out), rate) < LEVEL * 32768 / math.sqrt(2) * 0.15


def test_real_length_comes_from_the_header_of_the_file(tmp_path):
    """At 8 kHz FFmpeg gives the length of the blocks, 0.512 s; the "fact" chunk says 0.31 s."""
    meta = probe_media_file(tone(tmp_path / "a.wav", 440.0, ["-c:a", "adpcm_ms"], 8000))
    assert meta.primary_audio.duration_ts == round(SECONDS * 8000)
    assert abs(meta.duration - SECONDS) < 0.001


def test_next_to_pcm_the_padding_is_gone_too(tmp_path):
    adpcm = tone(tmp_path / "a.wav", 440.0, ["-c:a", "adpcm_ms"], 8000)
    pcm = tone(tmp_path / "b.wav", 440.0, ["-c:a", "pcm_s16le"], 8000)

    done = merge_through_ui([adpcm, pcm], tmp_path / "out")

    values = samples(done.output)
    assert len(values) == round(SECONDS * 8000) * 2
    assert quietest_window_rms(values, 8000) > LEVEL * 32768 / math.sqrt(2) * 0.3


@pytest.mark.parametrize("target", ["flac", "mp3"])
def test_other_target_has_no_gap_either(tmp_path, target):
    files = [tone(tmp_path / f"{n}.wav", 440.0, ["-c:a", "adpcm_ms"], 44100) for n in "ab"]
    done = merge_through_ui(files, tmp_path / "out", target)
    values = samples(done.output)
    assert quietest_window_rms(values, probe_media_file(done.output).primary_audio.sample_rate) > 2000


def test_very_long_list_has_no_gap(tmp_path, monkeypatch):
    monkeypatch.setattr(builder, "_MAX_COMMAND_LINE", 100)
    files = [tone(tmp_path / f"{n}.wav", 440.0, ["-c:a", "adpcm_ms"], 8000) for n in "abc"]
    out = tmp_path / "out.wav"
    cmd = build_merge_command(MergeTaskConfig(input_paths=tuple(files), output_path=out), temp_dir=tmp_path)
    assert "-/filter_complex" in cmd.args
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    assert validate_merged_file(out, files, language="en").is_valid
    assert len(samples(out)) == round(SECONDS * 8000) * 3


def test_validator_still_counts_every_sample(tmp_path):
    files = [tone(tmp_path / f"{n}.wav", 440.0, ["-c:a", "adpcm_ms"], 8000) for n in "ab"]
    out = tmp_path / "out.wav"
    subprocess.run(build_merge_command(MergeTaskConfig(input_paths=tuple(files), output_path=out), temp_dir=tmp_path).args, check=True, capture_output=True, timeout=120)
    assert validate_merged_file(out, files, language="en").is_valid

    too_short = tmp_path / "short.wav"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(out), "-af", "atrim=end_sample=4950", str(too_short)], check=True, timeout=60)
    assert not validate_merged_file(too_short, files, language="en").is_valid


@pytest.mark.parametrize(
    "codec_args, rate, least, most",
    [(["-c:a", "adpcm_ms"], 44100, 3.0, 5.0), (["-c:a", "libgsm_ms"], 8000, 7.0, 12.0), (["-c:a", "g723_1", "-b:a", "6300"], 8000, 12.0, 25.0)],
    ids=["adpcm", "gsm", "g723"],
)
def test_plan_says_the_format_changes_and_the_file_grows(tmp_path, codec_args, rate, least, most):
    files = [tone(tmp_path / f"{n}.wav", 440.0, codec_args, rate, seconds=2.0) for n in "ab"]
    plan = build_conversion_plan([probe_media_file(f) for f in files], "auto", tmp_path / "out.wav")

    assert not plan.is_stream_copy
    assert not plan.has_lossy_operations
    assert plan.target_codec == "pcm_s16le"
    assert least <= plan.pcm_size_ratio <= most, plan.pcm_size_ratio
    times = round(plan.pcm_size_ratio)
    details_pl = plan.get_detailed_description("pl")
    assert "WAV PCM" in details_pl and f"około {times} razy większy" in details_pl and "bez przerw" in details_pl
    details_en = plan.get_detailed_description("en")
    assert "PCM WAV" in details_en and f"about {times} times larger" in details_en and "no gaps" in details_en

    out = tmp_path / "real.wav"
    subprocess.run(build_merge_command(MergeTaskConfig(input_paths=tuple(files), output_path=out), temp_dir=tmp_path).args, check=True, capture_output=True, timeout=120)
    measured = out.stat().st_size / sum(f.stat().st_size for f in files)
    assert abs(measured - plan.pcm_size_ratio) < plan.pcm_size_ratio * 0.15, measured


def test_pcm_a_law_is_still_copied(tmp_path):
    files = [tone(tmp_path / f"{n}.wav", 440.0, ["-c:a", "pcm_alaw"], 8000) for n in "ab"]
    args = build_merge_command(MergeTaskConfig(input_paths=tuple(files), output_path=tmp_path / "out.wav"), temp_dir=tmp_path).args
    assert args[args.index("-c:a") + 1] == "copy"


@pytest.mark.parametrize("language, expected, forbidden", [("en", "PCM WAV", "Compatible"), ("pl", "WAV PCM", "Zgodne")])
def test_label_says_it_before_the_merge(tmp_path, language, expected, forbidden):
    set_application_language(language)
    view = MergeView(queue_manager=QueueManager(config_dir=tmp_path / "cfg"))
    view.retranslate_ui()
    view.set_files([tone(tmp_path / f"{n}.wav", 440.0, ["-c:a", "adpcm_ms"], 44100) for n in "ab"])
    wait_for_merge_files(view)
    label = view.lbl_compatibility.text()
    assert expected in label, label
    assert forbidden not in label, label
    assert view.btn_merge_now.isEnabled()
