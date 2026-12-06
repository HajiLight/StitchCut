"""What a merge of MP3, Opus and M4A (AAC) files does at the joints, and what it says about them.

Every lossy file starts with the delay of its encoder and ends with the padding of its last
frame; alone, its own header hides both.  A copy keeps one header for the start and the end of
the whole, so each joint kept a short silence while the label said "Lossless concatenation".
MP3 and Opus are still copied (the packets stay as they are), but the label and the plan now
say that each joint gets a short silence.  AAC in M4A is encoded again: its copy also had a
header that did not match the samples (200 files: 200.02 s in the header, 208.96 s of sound).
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

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="ffmpeg not available")

TONE_16BIT = AMP * 32768
LOSSY_TOL = 0.10
AAC_FRAME = 1024


def lossy(path: Path, freq: float, codec_args: list[str], rate: int = 44100, seconds: float = 1.0) -> Path:
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
         "-i", f"aevalsrc={AMP}*sin(2*PI*{freq}*t)|{AMP}*sin(2*PI*{freq}*t):s={rate}:c=stereo:d={seconds}",
         *codec_args, str(path)],
        check=True, timeout=120,
    )
    return path


def header_seconds(path: Path) -> float:
    """The length players read from the header (for M4A: its edit list)."""
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True, timeout=60,
    ).stdout
    return float(out.strip())


def test_three_m4a_files_are_encoded_again_and_the_header_matches_the_sound(tmp_path):
    freqs = [440.0, 660.0, 1000.0]
    files = [lossy(tmp_path / f"{i}.m4a", f, ["-c:a", "aac", "-b:a", "128k"]) for i, f in enumerate(freqs)]

    done = merge_through_ui(files, tmp_path / "out")

    label = done.view.lbl_compatibility.text()
    assert "Compatible" not in label and "M4A (lossy)" in label, label
    assert "short silence at each joint" in label, label
    plan = build_conversion_plan([probe_media_file(f) for f in files], "auto", done.output)
    assert not plan.is_stream_copy and plan.has_lossy_operations
    assert "encoded again" in plan.get_detailed_description("en")
    assert "kodowany od nowa" in plan.get_detailed_description("pl")

    dec = decode(done.output)
    assert abs(header_seconds(done.output) * dec.rate - dec.frames) <= AAC_FRAME, (header_seconds(done.output), dec.frames)
    assert abs(dec.frames - 3 * 44100) <= AAC_FRAME, dec.frames
    for i, freq in enumerate(freqs):
        tone = fragment_tone(dec, 0, freq, i, i + 1)
        assert abs(tone - TONE_16BIT) < TONE_16BIT * LOSSY_TOL, (i, freq, tone)


def test_one_m4a_with_another_format_is_still_a_plain_conversion(tmp_path):
    files = [lossy(tmp_path / "a.m4a", 440.0, ["-c:a", "aac"]), lossy(tmp_path / "b.wav", 660.0, ["-c:a", "pcm_s16le"])]
    plan = build_conversion_plan([probe_media_file(f) for f in files], "auto", tmp_path / "out.m4a")
    assert not plan.mp4_aac_encoded_again


@pytest.mark.parametrize(("ext", "codec_args", "rate"), [
    ("mp3", ["-c:a", "libmp3lame", "-b:a", "128k"], 44100),
    ("mp3", ["-c:a", "libmp3lame", "-b:a", "64k"], 22050),
    ("opus", ["-c:a", "libopus", "-b:a", "96k"], 48000),
])
def test_mp3_and_opus_are_copied_and_say_how_long_the_silence_at_a_joint_can_be(tmp_path, ext, codec_args, rate):
    # 1.021 s: the length with the longest silence of those measured (MP3 at 44.1 kHz: 50 ms).
    files = [lossy(tmp_path / f"{i}.{ext}", f, codec_args, rate, 1.021) for i, f in enumerate((440.0, 660.0, 1000.0))]

    done = merge_through_ui(files, tmp_path / "out")

    plan = build_conversion_plan([probe_media_file(f) for f in files], "auto", done.output)
    assert plan.is_stream_copy and plan.joint_silence_ms is not None
    label = done.view.lbl_compatibility.text()
    assert f"each joint gets a short silence, up to about {plan.joint_silence_ms} ms" in label, label
    assert "Lossless concatenation" not in label, label
    assert f"do ok. {plan.joint_silence_ms} ms" in plan.get_detailed_description("pl")
    assert "bezstratnie" not in plan.get_detailed_description("pl")
    assert f"up to about {plan.joint_silence_ms} ms" in plan.get_detailed_description("en")
    assert "lossless" not in plan.get_detailed_description("en").lower()

    # The number is honest: the copy is longer than the files by at most that much per joint.
    extra = decode(done.output).frames - sum(decode(f).frames for f in files)
    extra_ms = extra * 1000 / decode(done.output).rate
    assert 0 < extra_ms <= 2 * plan.joint_silence_ms, (extra_ms, plan.joint_silence_ms)


def test_a_wav_copy_keeps_its_old_label(tmp_path):
    files = [lossy(tmp_path / f"{i}.wav", f, ["-c:a", "pcm_s16le"]) for i, f in enumerate((440.0, 660.0))]
    plan = build_conversion_plan([probe_media_file(f) for f in files], "auto", tmp_path / "out.wav")
    assert plan.is_stream_copy and plan.joint_silence_ms is None
    assert "bezstratnie" in plan.get_detailed_description("pl")


def test_the_command_itself_does_not_copy_m4a_files_together(tmp_path):
    """Also when the window does not ask for the filter: a very long list falls back to the
    concat list only for files that may be copied."""
    files = [lossy(tmp_path / f"{i}.m4a", 440.0, ["-c:a", "aac"]) for i in range(2)]
    cmd = build_merge_command(MergeTaskConfig(input_paths=tuple(files), output_path=tmp_path / "out.m4a"), temp_dir=tmp_path)
    assert not cmd.stream_copied and "-filter_complex" in cmd.args, cmd.args
