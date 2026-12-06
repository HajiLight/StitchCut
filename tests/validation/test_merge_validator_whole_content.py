"""The validator compares every input of a PCM merge with its place in the result.

Merges are made by real FFmpeg with the commands the program builds; the damaged results are
real files changed afterwards in one place.  Other formats have no such check: see the
README and ``test_flac_result_is_checked_by_length_only`` below.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest

from stitchcut.core.models import MergeTaskConfig
from stitchcut.core.wav_samples import open_wav_samples
from stitchcut.i18n.catalog import format_verification_badge
from stitchcut.services.audio_validator import validate_merged_file
from stitchcut.services.ffmpeg_builder import build_merge_command

pytestmark = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg and ffprobe"
)


def _wav(path: Path, freq: int, codec: str = "pcm_s16le", layout: str = "stereo", rate: int = 44100,
         seconds: float = 0.5) -> Path:
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate={rate}:duration={seconds}",
         "-af", f"aformat=channel_layouts={layout}", "-c:a", codec, str(path)],
        check=True, timeout=60,
    )
    return path


def _merge(tmp_path: Path, files: list[Path], name: str = "merged.wav") -> Path:
    out = tmp_path / name
    cmd = build_merge_command(MergeTaskConfig(input_paths=tuple(files), output_path=out), temp_dir=tmp_path)
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    return out


def _flip_byte(path: Path, frame: int) -> None:
    wav = open_wav_samples(path)
    with open(path, "r+b") as f:
        f.seek(wav.data_offset + frame * wav.frame_bytes)
        value = f.read(1)[0]
        f.seek(-1, 1)
        f.write(bytes([value ^ 0x40]))


@pytest.mark.parametrize("codec", ["pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_f32le", "pcm_u8"])
def test_correct_merge_passes_with_the_exact_badge(tmp_path, codec):
    files = [_wav(tmp_path / f"{i}.wav", 300 + i * 100, codec) for i in range(4)]
    result = validate_merged_file(_merge(tmp_path, files), files, language="en")
    assert result.is_valid, result.error_message
    assert "dokładna" in result.verification_level
    assert format_verification_badge(result.verification_level, lambda s: s) == "[verification: exact PCM samples]"


@pytest.mark.parametrize("codec", ["pcm_s16le", "pcm_s24le"])
def test_swapped_middle_files_are_detected_and_named(tmp_path, codec):
    a, b, c, d = [_wav(tmp_path / f"{n}.wav", f, codec) for n, f in zip("abcd", (300, 500, 700, 900))]
    wrong_order = _merge(tmp_path, [a, c, b, d])

    result = validate_merged_file(wrong_order, [a, b, c, d], language="en")

    assert result.is_valid is False
    assert "b.wav" in result.user_message
    result_pl = validate_merged_file(wrong_order, [a, b, c, d], language="pl")
    assert "b.wav" in result_pl.user_message and "nie odpowiada" in result_pl.user_message


def test_swapped_files_with_silence_at_their_ends_are_detected(tmp_path):
    """Files that begin and end the same way differ only inside: sampling the edges would miss it."""
    def with_silent_edges(path: Path, freq: int) -> Path:
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=44100:duration=0.5",
             "-af", "adelay=100|100,apad=whole_dur=0.8,volume='if(lt(t,0.05)+gt(t,0.75),0,1)':eval=frame",
             "-ac", "2", "-c:a", "pcm_s16le", str(path)],
            check=True, timeout=60,
        )
        return path

    a = _wav(tmp_path / "a.wav", 300, seconds=0.8)
    b = with_silent_edges(tmp_path / "b.wav", 500)
    c = with_silent_edges(tmp_path / "c.wav", 700)
    d = _wav(tmp_path / "d.wav", 900, seconds=0.8)

    assert not validate_merged_file(_merge(tmp_path, [a, c, b, d]), [a, b, c, d], language="en").is_valid


@pytest.mark.parametrize("which", ["first_file", "middle_file", "last_file"])
def test_one_damaged_byte_anywhere_is_detected(tmp_path, which):
    files = [_wav(tmp_path / f"{i}.wav", 300 + i * 100) for i in range(3)]
    out = _merge(tmp_path, files)
    frames_per_file = open_wav_samples(files[0]).frame_count
    frame = {"first_file": 5000, "middle_file": frames_per_file + 5000, "last_file": 2 * frames_per_file + 5000}[which]
    _flip_byte(out, frame)

    assert not validate_merged_file(out, files, language="en").is_valid


def test_mixed_merge_is_compared_where_equal_sound_means_equal_bytes(tmp_path):
    mono = _wav(tmp_path / "mono.wav", 300, layout="mono")
    stereo = _wav(tmp_path / "stereo.wav", 500)
    last = _wav(tmp_path / "last.wav", 700)
    files = [mono, stereo, last]
    out = _merge(tmp_path, files)

    good = validate_merged_file(out, files, language="en")
    assert good.is_valid, good.error_message
    # Mono was converted, so its samples were not compared: the badge must not say they were.
    assert "dokładna" not in good.verification_level
    assert format_verification_badge(good.verification_level, lambda s: s) == "[verification: sample count]"

    _flip_byte(out, open_wav_samples(mono).frame_count + 5000)  # inside the stereo file
    assert not validate_merged_file(out, files, language="en").is_valid


def test_resampled_file_does_not_break_the_check_of_the_others(tmp_path):
    files = [
        _wav(tmp_path / "a.wav", 300, rate=48000),
        _wav(tmp_path / "b.wav", 500, rate=44100),
        _wav(tmp_path / "c.wav", 700, rate=48000),
    ]
    out = _merge(tmp_path, files)
    result = validate_merged_file(out, files, language="en")
    assert result.is_valid, result.error_message

    frames = open_wav_samples(out).frame_count
    _flip_byte(out, frames - 3000)  # inside the last file, counted from the end
    assert not validate_merged_file(out, files, language="en").is_valid


def test_flac_result_is_checked_by_length_only(tmp_path):
    """What the validator does not do, written down: a swap inside FLAC is not detected."""
    a, b, c, d = [_wav(tmp_path / f"{n}.wav", f) for n, f in zip("abcd", (300, 500, 700, 900))]
    wrong_order = _merge(tmp_path, [a, c, b, d], name="merged.flac")
    result = validate_merged_file(wrong_order, [a, b, c, d], language="en")
    assert result.is_valid
    assert "czasowa" in result.verification_level
