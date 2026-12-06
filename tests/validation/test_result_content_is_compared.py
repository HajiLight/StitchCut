"""The validator compares the content where an exact comparison exists.

Lossless results by their samples, stream copies by their packets, for merges and for cuts.
Every "wrong" result here has the right length: that is what the old check could not see.
Hard but correct files must never be rejected, so they are here too.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.models import AudioOutputConfig, AudioOutputFormat, CutMode, CutTaskConfig, MergeTaskConfig, TimeRange
from stitchcut.i18n.catalog import format_verification_badge
from stitchcut.services.audio_validator import validate_cut_result, validate_merge_result
from stitchcut.services.ffmpeg_builder import build_cut_command, build_merge_command
from tests.merge.test_merge_mixed_params_content import merge_through_ui
from tests.cut.test_cut_video_audio_and_unknown_files import cut_now, open_in_cut_view

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")

SAMPLES = "weryfikacja: dokładna"
PACKETS = "weryfikacja: te same pakiety"
LOSSLESS = {"flac": ["-c:a", "flac"], "m4a": ["-c:a", "alac"]}
COPIED = {
    "mp3": ["-c:a", "libmp3lame", "-b:a", "128k"],
    "m4a": ["-c:a", "aac", "-b:a", "128k"],
    "aac": ["-c:a", "aac", "-b:a", "128k"],
    "opus": ["-c:a", "libopus", "-b:a", "96k"],
    "wma": ["-c:a", "wmav2"],
    "ac3": ["-c:a", "ac3"],
}


def noise(path: Path, seed: int, codec_args: list[str], seconds: float = 1.0, rate: int = 44100) -> Path:
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
         "-i", f"anoisesrc=d={seconds}:c=pink:r={rate}:a=0.4:s={seed}", "-ac", "2", *codec_args, str(path)],
        check=True, timeout=120,
    )
    return path


def merge(files: list[Path], out: Path, target: str = "auto", use_filter: bool = False):
    cmd = build_merge_command(
        MergeTaskConfig(input_paths=tuple(files), output_path=out, target_format=target, use_filter_complex=use_filter),
        temp_dir=out.parent,
    )
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=300)
    return cmd


def check_merge(out: Path, files: list[Path], cmd):
    return validate_merge_result(out, files, language="en", stream_copied=cmd.stream_copied)


def wrong_order_with_right_length(files: list[Path], out: Path) -> None:
    """The same inputs the other way round, made the way the program makes the result."""
    merge(list(reversed(files)), out)


# ---- Merges: samples ------------------------------------------------------------------- #

@pytest.mark.parametrize("ext", sorted(LOSSLESS))
def test_lossless_merge_is_compared_sample_by_sample(tmp_path, ext):
    files = [noise(tmp_path / f"{n}.{ext}", s, LOSSLESS[ext]) for n, s in (("a", 1), ("b", 2), ("c", 3))]
    out = tmp_path / f"out.{ext}"
    cmd = merge(files, out)

    result = check_merge(out, files, cmd)
    assert result.is_valid, result.error_message
    assert result.verification_level.startswith(SAMPLES), result.verification_level

    wrong_order_with_right_length(files, out)
    result = check_merge(out, files, cmd)
    assert not result.is_valid
    assert "a." + ext in result.error_message


def test_other_sound_of_the_right_length_is_rejected(tmp_path):
    files = [noise(tmp_path / f"{n}.flac", s, ["-c:a", "flac"]) for n, s in (("a", 1), ("b", 2))]
    out = tmp_path / "out.flac"
    merge([files[0], noise(tmp_path / "other.flac", 9, ["-c:a", "flac"])], out)
    result = validate_merge_result(out, files, language="pl")
    assert not result.is_valid
    assert "b.flac" in result.user_message


@pytest.mark.parametrize("extra_samples", [16, 100])
def test_a_lossless_result_with_a_few_samples_too_many_is_rejected(tmp_path, extra_samples):
    """A few samples behind the last file are within the length tolerance: the content check finds them."""
    files = [noise(tmp_path / f"{n}.flac", s, ["-c:a", "flac"]) for n, s in (("a", 1), ("b", 2))]
    tail = noise(tmp_path / "ogon.flac", 7, ["-c:a", "flac"], seconds=extra_samples / 44100)
    out = tmp_path / "out.flac"
    merge([*files, tail], out)
    result = validate_merge_result(out, files, language="en")
    assert not result.is_valid
    assert "b.flac" in result.error_message


@pytest.mark.parametrize(
    "first, second, target",
    [
        (["-c:a", "flac"], ["-c:a", "pcm_s16le"], "flac"),
        (["-c:a", "pcm_s16le"], ["-c:a", "flac"], "wav"),
        (["-c:a", "pcm_s16le"], ["-c:a", "pcm_s24le"], "flac"),
        (["-af", "aformat=sample_fmts=s16", "-c:a", "flac"], ["-af", "aformat=sample_fmts=s32", "-c:a", "flac"], "flac"),
    ],
    ids=["flac+wav", "wav+flac_to_wav", "16+24_to_flac", "flac16+flac24"],
)
def test_mixed_lossless_sources_are_compared(tmp_path, first, second, target):
    ext_of = lambda args: "flac" if "flac" in args else "wav"
    a = noise(tmp_path / f"a.{ext_of(first)}", 1, first)
    b = noise(tmp_path / f"b.{ext_of(second)}", 2, second)
    out = tmp_path / f"out.{target}"
    cmd = merge([a, b], out, target, use_filter=True)
    result = check_merge(out, [a, b], cmd)
    assert result.is_valid, result.error_message
    assert result.verification_level.startswith(SAMPLES), result.verification_level


def test_source_converted_on_its_way_in_is_not_compared_but_the_next_one_is(tmp_path):
    """Mono in a stereo result has no samples to compare; the file behind it still has its place."""
    mono = tmp_path / "a.flac"
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "anoisesrc=d=1:c=pink:r=44100:a=0.4:s=1", "-ac", "1", "-c:a", "flac", str(mono)],
        check=True, timeout=60,
    )
    stereo = noise(tmp_path / "b.flac", 2, ["-c:a", "flac"])
    out = tmp_path / "out.flac"
    cmd = merge([mono, stereo], out, use_filter=True)
    result = check_merge(out, [mono, stereo], cmd)
    assert result.is_valid, result.error_message
    assert not result.verification_level.startswith(SAMPLES)

    other = noise(tmp_path / "other.flac", 9, ["-c:a", "flac"])
    merge([mono, other], out, use_filter=True)
    assert not check_merge(out, [mono, stereo], cmd).is_valid


def test_resampled_source_is_not_rejected(tmp_path):
    a = noise(tmp_path / "a.flac", 1, ["-c:a", "flac"], rate=44100)
    b = noise(tmp_path / "b.flac", 2, ["-c:a", "flac"], rate=48000)
    out = tmp_path / "out.flac"
    cmd = merge([a, b], out, use_filter=True)
    result = check_merge(out, [a, b], cmd)
    assert result.is_valid, result.error_message
    assert not result.verification_level.startswith(SAMPLES)


def test_lossy_conversion_is_only_checked_by_length(tmp_path):
    files = [noise(tmp_path / f"{n}.wav", s, ["-c:a", "pcm_s16le"]) for n, s in (("a", 1), ("b", 2))]
    out = tmp_path / "out.mp3"
    cmd = merge(files, out, "mp3", use_filter=True)
    assert not cmd.stream_copied
    result = check_merge(out, files, cmd)
    assert result.is_valid, result.error_message
    assert not result.verification_level.startswith((SAMPLES, PACKETS))


# ---- Merges: packets ------------------------------------------------------------------- #

# M4A (AAC) from several files is encoded again, not copied (see test_merge_joints_of_lossy_copies).
@pytest.mark.parametrize("ext", sorted(set(COPIED) - {"m4a"}))
def test_copy_is_compared_packet_by_packet(tmp_path, ext):
    files = [noise(tmp_path / f"{n}.{ext}", s, COPIED[ext]) for n, s in (("a", 1), ("b", 2), ("c", 3))]
    out = tmp_path / f"out.{ext}"
    cmd = merge(files, out)
    assert cmd.stream_copied

    result = check_merge(out, files, cmd)
    assert result.is_valid, result.error_message
    assert result.verification_level.startswith(PACKETS), result.verification_level

    wrong_order_with_right_length(files, out)
    result = check_merge(out, files, cmd)
    assert not result.is_valid
    assert "a." + ext in result.error_message


def test_copy_with_a_damaged_packet_is_rejected(tmp_path):
    files = [noise(tmp_path / f"{n}.mp3", s, COPIED["mp3"]) for n, s in (("a", 1), ("b", 2))]
    out = tmp_path / "out.mp3"
    cmd = merge(files, out)
    blob = bytearray(out.read_bytes())
    blob[len(blob) * 3 // 4] ^= 0x10
    out.write_bytes(bytes(blob))
    assert not check_merge(out, files, cmd).is_valid


def _hard_mp3s(tmp_path: Path) -> dict[str, Path]:
    plain = noise(tmp_path / "plain.mp3", 1, COPIED["mp3"])
    no_xing = noise(tmp_path / "noxing.mp3", 2, [*COPIED["mp3"], "-write_xing", "0"])
    tagged = tmp_path / "tag.mp3"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(plain), "-c", "copy", "-metadata", "title=Zażółć", str(tagged)], check=True, timeout=60)
    picture = tmp_path / "cover.png"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=64x64:d=1", "-frames:v", "1", str(picture)], check=True, timeout=60)
    cover = tmp_path / "cover.mp3"
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-i", str(plain), "-i", str(picture), "-map", "0", "-map", "1", "-c", "copy",
         "-disposition:v", "attached_pic", str(cover)],
        check=True, timeout=60,
    )
    tail = tmp_path / "tail.mp3"
    tail.write_bytes(plain.read_bytes() + b"APETAGEX" + bytes(120))
    junk = tmp_path / "junk.mp3"
    junk.write_bytes(bytes(300) + plain.read_bytes())
    return {"plain": plain, "no_xing": no_xing, "tagged": tagged, "cover": cover, "tail": tail, "junk": junk}


@pytest.mark.parametrize("first", ["no_xing", "tagged", "cover", "tail", "junk"])
def test_hard_but_correct_mp3_is_not_rejected(tmp_path, first):
    files = _hard_mp3s(tmp_path)
    inputs = [files[first], files["plain"], files[first]]
    out = tmp_path / "out.mp3"
    cmd = merge(inputs, out)
    result = check_merge(out, inputs, cmd)
    assert result.is_valid, result.error_message
    assert result.verification_level.startswith(PACKETS)


def test_short_and_mixed_frame_opus_is_not_rejected(tmp_path):
    long = noise(tmp_path / "a.opus", 1, ["-c:a", "libopus"])
    short = noise(tmp_path / "b.opus", 2, ["-c:a", "libopus", "-frame_duration", "60"], seconds=0.03)
    inputs = [long, short, long]
    out = tmp_path / "out.opus"
    cmd = merge(inputs, out)
    result = check_merge(out, inputs, cmd)
    assert result.is_valid, result.error_message
    assert result.verification_level.startswith(PACKETS)


def test_m4a_with_cover_and_other_layouts_is_not_rejected(tmp_path):
    a = noise(tmp_path / "a.m4a", 1, COPIED["m4a"])
    fragmented = tmp_path / "frag.m4a"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(noise(tmp_path / "b.m4a", 2, COPIED["m4a"])), "-c", "copy", "-movflags", "frag_keyframe+empty_moov", str(fragmented)], check=True, timeout=60)
    out = tmp_path / "out.m4a"
    cmd = merge([a, fragmented], out)
    result = check_merge(out, [a, fragmented], cmd)
    assert result.is_valid, result.error_message


def test_real_merge_tab_reports_the_level(tmp_path):
    files = [noise(tmp_path / f"{n}.mp3", s, COPIED["mp3"]) for n, s in (("a", 1), ("b", 2))]
    done = merge_through_ui(files, tmp_path / "out")
    assert done.task.verification_level.startswith(PACKETS)
    assert "packets" in format_verification_badge(done.task.verification_level)


# ---- Cuts ------------------------------------------------------------------------------ #

def cut(source: Path, out: Path, start: float, end: float | None, fmt=AudioOutputFormat.ORIGINAL, mode=CutMode.ORIGINAL):
    tr = TimeRange(start_seconds=start, end_seconds=end, is_to_end=end is None)
    cmd = build_cut_command(CutTaskConfig(source_path=source, time_range=tr, output_path=out, cut_mode=mode, output_config=AudioOutputConfig(format=fmt)))
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    return cmd


def check_cut(out: Path, source: Path, cmd, start: float):
    return validate_cut_result(
        out, source, start, expected_duration=cmd.expected_duration, stream_copied=cmd.stream_copied, language="en"
    )


RANGES = [(0.0, 1.0), (1.0 / 3.0, 1.1), (1.000001, 2.5), (2.2, None)]


@pytest.mark.parametrize("ext, args", [("wav", ["-c:a", "pcm_s16le"]), ("wav24", ["-c:a", "pcm_s24le"]), ("flac", ["-c:a", "flac"])])
@pytest.mark.parametrize("start, end", RANGES)
def test_lossless_cut_is_compared_sample_by_sample(tmp_path, ext, args, start, end):
    real_ext = "wav" if ext.startswith("wav") else ext
    source = noise(tmp_path / f"a.{real_ext}", 1, args, seconds=3.0)
    out = tmp_path / f"out.{real_ext}"
    cmd = cut(source, out, start, end)
    result = check_cut(out, source, cmd, start)
    assert result.is_valid, result.error_message
    assert result.verification_level.startswith(SAMPLES), result.verification_level


@pytest.mark.parametrize("rate", [8000, 48000, 96000])
def test_lossless_cut_at_other_rates(tmp_path, rate):
    source = noise(tmp_path / "a.flac", 1, ["-c:a", "flac"], seconds=2.0, rate=rate)
    for start in (0.1, 1.0 / 3.0, 1.0 / 7.0, 1.2345678):
        out = tmp_path / "out.flac"
        cmd = cut(source, out, start, start + 0.3)
        result = check_cut(out, source, cmd, start)
        assert result.is_valid, f"{start}: {result.error_message}"


def test_lossless_cut_from_another_place_is_rejected(tmp_path):
    source = noise(tmp_path / "a.flac", 1, ["-c:a", "flac"], seconds=3.0)
    out = tmp_path / "out.flac"
    cmd = cut(source, out, 1.0, 2.0)
    result = check_cut(out, source, cmd, 1.5)
    assert not result.is_valid
    assert "a.flac" in result.error_message


def test_one_sample_off_is_rejected(tmp_path):
    source = noise(tmp_path / "a.wav", 1, ["-c:a", "pcm_s16le"], seconds=2.0)
    out = tmp_path / "out.wav"
    cmd = cut(source, out, 1.0, 1.5)
    assert not check_cut(out, source, cmd, 1.0 + 1.0 / 44100).is_valid


@pytest.mark.parametrize("ext", sorted(COPIED))
@pytest.mark.parametrize("start, end", RANGES)
def test_copied_cut_is_a_run_of_source_packets(tmp_path, ext, start, end):
    source = noise(tmp_path / f"a.{ext}", 1, COPIED[ext], seconds=3.0)
    out = tmp_path / f"out.{ext}"
    cmd = cut(source, out, start, end)
    assert cmd.stream_copied
    result = check_cut(out, source, cmd, start)
    assert result.is_valid, result.error_message
    assert result.verification_level.startswith(PACKETS), result.verification_level


def test_copied_cut_of_another_file_is_rejected(tmp_path):
    source = noise(tmp_path / "a.mp3", 1, COPIED["mp3"], seconds=3.0)
    other = noise(tmp_path / "b.mp3", 2, COPIED["mp3"], seconds=3.0)
    out = tmp_path / "out.mp3"
    cmd = cut(other, out, 1.0, 2.0)
    result = check_cut(out, source, cmd, 1.0)
    assert not result.is_valid
    assert "a.mp3" in result.error_message


def test_cut_from_a_film_copies_its_sound(tmp_path):
    film = tmp_path / "film.mp4"
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=10:duration=5",
         "-f", "lavfi", "-i", "anoisesrc=d=5:c=pink:a=0.3:r=48000", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-g", "20", str(film)],
        check=True, timeout=120,
    )
    out = tmp_path / "out.m4a"
    cmd = cut(film, out, 1.3, 3.1, mode=CutMode.AUDIO_EXTRACT)
    assert cmd.stream_copied
    result = check_cut(out, film, cmd, 1.3)
    assert result.is_valid, result.error_message
    assert result.verification_level.startswith(PACKETS)


@pytest.mark.parametrize("fmt, ext", [(AudioOutputFormat.MP3, "mp3"), (AudioOutputFormat.OPUS, "opus"), (AudioOutputFormat.M4A, "m4a")])
def test_lossy_conversion_in_a_cut_is_only_checked_by_length(tmp_path, fmt, ext):
    source = noise(tmp_path / "a.wav", 1, ["-c:a", "pcm_s16le"], seconds=2.0)
    out = tmp_path / f"out.{ext}"
    cmd = cut(source, out, 0.5, 1.5, fmt=fmt, mode=CutMode.AUDIO_EXTRACT)
    assert not cmd.stream_copied
    result = check_cut(out, source, cmd, 0.5)
    assert result.is_valid, result.error_message
    assert result.verification_level is None


def test_flac_to_wav_in_a_cut_is_compared(tmp_path):
    source = noise(tmp_path / "a.flac", 1, ["-c:a", "flac"], seconds=2.0)
    out = tmp_path / "out.wav"
    cmd = cut(source, out, 0.5, 1.5, fmt=AudioOutputFormat.WAV, mode=CutMode.AUDIO_EXTRACT)
    result = check_cut(out, source, cmd, 0.5)
    assert result.is_valid, result.error_message
    assert result.verification_level.startswith(SAMPLES)


# ---- Floating point: compared bit by bit as well (they were checked by length only) ------ #

FLOATS = {"f32": ["-c:a", "pcm_f32le"], "f64": ["-c:a", "pcm_f64le"]}
FLOAT_WAVPACK = ["-c:a", "wavpack", "-sample_fmt", "fltp"]


@pytest.mark.parametrize("kind", sorted(FLOATS))
def test_float_wav_cut_is_compared_sample_by_sample(tmp_path, kind):
    source = noise(tmp_path / "a.wav", 1, FLOATS[kind], seconds=3.0)
    out = tmp_path / "out.wav"
    cmd = cut(source, out, 1.0, 2.0)
    result = check_cut(out, source, cmd, 1.0)
    assert result.is_valid, result.error_message
    assert result.verification_level.startswith(SAMPLES), result.verification_level

    cut(source, out, 1.5, 2.5)  # the right length, from another place
    result = check_cut(out, source, cmd, 1.0)
    assert not result.is_valid
    assert "a.wav" in result.error_message


def test_float_cut_with_one_bit_changed_is_rejected(tmp_path):
    """Compared as floats: as 32-bit integers this quiet sound would be the same."""
    source = tmp_path / "a.wav"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "anoisesrc=d=2:c=pink:r=44100:a=0.000001:s=1",
                    *FLOATS["f32"], str(source)], check=True, timeout=120)
    out = tmp_path / "out.wav"
    cmd = cut(source, out, 0.5, 1.5)
    assert check_cut(out, source, cmd, 0.5).is_valid
    data = bytearray(out.read_bytes())
    data[-4000] ^= 1  # the lowest bit of a sample near the end
    out.write_bytes(bytes(data))
    assert not check_cut(out, source, cmd, 0.5).is_valid


def test_float_wavpack_merge_is_compared_sample_by_sample(tmp_path):
    files = [noise(tmp_path / f"{n}.wv", s, FLOAT_WAVPACK) for n, s in (("a", 1), ("b", 2))]
    out = tmp_path / "out.wv"
    cmd = merge(files, out)
    result = check_merge(out, files, cmd)
    assert result.is_valid, result.error_message
    assert result.verification_level.startswith(SAMPLES), result.verification_level

    wrong_order_with_right_length(files, out)
    result = check_merge(out, files, cmd)
    assert not result.is_valid
    assert "a.wv" in result.error_message


def _floats(path: Path) -> bytes:
    return subprocess.run([FFMPEG, "-v", "error", "-i", str(path), "-f", "f32le", "-c:a", "pcm_f32le", "-"],
                          capture_output=True, check=True, timeout=120).stdout


def test_float_wavpack_merge_keeps_the_floats(tmp_path):
    """The join ran in 32-bit integers: 45 557 of 88 200 samples of a quiet file changed, the plan said lossless."""
    from stitchcut.core.audio_metadata import probe_media_file
    from stitchcut.services.conversion_plan import build_conversion_plan

    quiet = tmp_path / "a.wv"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", "anoisesrc=d=1:c=pink:r=44100:a=0.0001:s=1", "-ac", "2",
                    *FLOAT_WAVPACK, str(quiet)], check=True, timeout=120)
    loud = noise(tmp_path / "b.wv", 2, FLOAT_WAVPACK)
    plan = build_conversion_plan([probe_media_file(quiet), probe_media_file(loud)], "auto")
    assert not plan.has_lossy_operations and not any(s.float_to_integer for s in plan.steps)
    out = tmp_path / "out.wv"
    merge([quiet, loud], out)
    assert _floats(out) == _floats(quiet) + _floats(loud)


def test_float_wavpack_with_a_32_bit_integer_says_the_floats_become_integers(tmp_path):
    from stitchcut.core.audio_metadata import probe_media_file
    from stitchcut.services.conversion_plan import build_conversion_plan

    a = noise(tmp_path / "a.wv", 1, FLOAT_WAVPACK)
    b = noise(tmp_path / "b.wv", 2, ["-c:a", "wavpack", "-sample_fmt", "s32p"])
    plan = build_conversion_plan([probe_media_file(a), probe_media_file(b)], "auto")
    assert [s.float_to_integer for s in plan.steps] == [True, False]
    assert plan.has_lossy_operations


@pytest.mark.parametrize("float_args, other_args, ext", [
    (FLOATS["f32"], ["-c:a", "flac"], "flac"),
    (FLOAT_WAVPACK, ["-c:a", "wavpack", "-sample_fmt", "s32p"], "wv"),  # 32-bit integers: floats do not fit
])
def test_float_source_in_an_integer_result_is_not_rejected(tmp_path, float_args, other_args, ext):
    """A float stored as an integer is a conversion: not compared, and not called wrong."""
    a = noise(tmp_path / ("a.wav" if ext == "flac" else "a.wv"), 1, float_args)
    b = noise(tmp_path / f"b.{ext}", 2, other_args)
    out = tmp_path / f"out.{ext}"
    cmd = merge([a, b], out, ext, use_filter=True)
    result = check_merge(out, [a, b], cmd)
    assert result.is_valid, result.error_message
    assert not result.verification_level.startswith(SAMPLES), result.verification_level


def test_real_cut_tab_reports_the_level(tmp_path):
    source = noise(tmp_path / "a.flac", 1, ["-c:a", "flac"], seconds=2.0)
    view = open_in_cut_view(tmp_path, source)
    view.chk_to_end.setChecked(False)
    view.txt_start_time.setText("00:00:00.5")
    view.txt_end_time.setText("00:00:01.5")
    cut_now(view)
    task = view.queue_manager.get_tasks()[-1]
    assert task.verification_level.startswith(SAMPLES), task.verification_level


def test_missing_ffmpeg_for_the_comparison_is_not_a_verdict(tmp_path, monkeypatch):
    """The check cannot run: the file is not called wrong, it just is not called exact."""
    files = [noise(tmp_path / f"{n}.flac", s, ["-c:a", "flac"]) for n, s in (("a", 1), ("b", 2))]
    out = tmp_path / "out.flac"
    merge(files, out)
    result = validate_merge_result(out, files, language="en", ffmpeg_bin=str(tmp_path / "nothing.exe"))
    assert result.is_valid, result.error_message
    assert not result.verification_level.startswith(SAMPLES)
