"""The start and end content checks of ``validate_merged_file`` must really work.

The report (mutations) showed that switching off either check went unnoticed by the
whole test suite.  Each test here rejects a result that only one of the two checks can
catch: length, sample rate and channels of the bad file are correct, and the other end
of the file is correct as well.
"""

from __future__ import annotations

import math
from pathlib import Path
import shutil
import struct
import subprocess
import wave

import pytest

from stitchcut.core.models import MergeTaskConfig
from stitchcut.services.audio_validator import validate_merged_file
from stitchcut.services.ffmpeg_builder import build_merge_command

FFMPEG = shutil.which("ffmpeg")
requires_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")

RATE = 44100
FRAMES = RATE // 2
START_ERROR = "start samples do not match first input"
END_ERROR = "end samples do not match last input"


def _tone(freq: float) -> bytes:
    return b"".join(
        struct.pack("<h", int(8000 * math.sin(2 * math.pi * freq * i / RATE)))
        for i in range(FRAMES)
    )


def _write(path: Path, pcm: bytes, rate: int = RATE, channels: int = 1) -> Path:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return path


@pytest.fixture
def parts(tmp_path) -> tuple[Path, Path, bytes, bytes, bytes]:
    pcm_a, pcm_b, pcm_other = _tone(440.0), _tone(660.0), _tone(880.0)
    return _write(tmp_path / "a.wav", pcm_a), _write(tmp_path / "b.wav", pcm_b), pcm_a, pcm_b, pcm_other


def _check(output: Path, inputs: list[Path]):
    return validate_merged_file(output, inputs, language="en")


def test_correct_merge_passes(tmp_path, parts):
    """The same kind of file with the right content is accepted."""
    a, b, pcm_a, pcm_b, _ = parts
    res = _check(_write(tmp_path / "out.wav", pcm_a + pcm_b), [a, b])
    assert res.is_valid, res.error_message


def test_wrong_start_is_rejected_when_only_the_start_differs(tmp_path, parts):
    a, b, _, pcm_b, pcm_other = parts
    res = _check(_write(tmp_path / "out.wav", pcm_other + pcm_b), [a, b])
    assert not res.is_valid, "a result that does not start with the first file was accepted"
    assert START_ERROR in res.error_message
    assert "Start of output file" in res.user_message


def test_wrong_end_is_rejected_when_only_the_end_differs(tmp_path, parts):
    a, b, pcm_a, _, pcm_other = parts
    res = _check(_write(tmp_path / "out.wav", pcm_a + pcm_other), [a, b])
    assert not res.is_valid, "a result that does not end with the last file was accepted"
    assert END_ERROR in res.error_message
    assert "End of output file" in res.user_message


def test_swapped_files_are_rejected(tmp_path, parts):
    a, b, pcm_a, pcm_b, _ = parts
    assert not _check(_write(tmp_path / "out.wav", pcm_b + pcm_a), [a, b]).is_valid


def test_single_changed_sample_at_the_very_end_is_rejected(tmp_path, parts):
    a, b, pcm_a, pcm_b, _ = parts
    changed = pcm_b[:-2] + struct.pack("<h", struct.unpack("<h", pcm_b[-2:])[0] ^ 1)
    res = _check(_write(tmp_path / "out.wav", pcm_a + changed), [a, b])
    assert not res.is_valid
    assert END_ERROR in res.error_message


def test_single_changed_sample_at_the_very_start_is_rejected(tmp_path):
    pcm_a = struct.pack("<h", 1000) + _tone(440.0)[2:]
    a = _write(tmp_path / "a.wav", pcm_a)
    pcm_b = _tone(660.0)
    b = _write(tmp_path / "b.wav", pcm_b)
    changed = struct.pack("<h", 1001) + pcm_a[2:]
    res = _check(_write(tmp_path / "out.wav", changed + pcm_b), [a, b])
    assert not res.is_valid
    assert START_ERROR in res.error_message


# --------------------------------------------------------------------------- #
# Mixed parameters: a real merge, then real damage to the end that matches the target
# --------------------------------------------------------------------------- #

def _real_merge(inputs: list[Path], out: Path) -> Path:
    cmd = build_merge_command(MergeTaskConfig(
        input_paths=tuple(inputs), output_path=out, target_format="wav", use_filter_complex=True,
    ), temp_dir=out.parent)
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    return out


def _params_and_frames(path: Path) -> tuple[int, int, bytes]:
    with wave.open(str(path), "rb") as w:
        return w.getnchannels(), w.getframerate(), w.readframes(w.getnframes())


def _damage(path: Path, at_start: bool) -> None:
    """Flips the lowest bit of one sample in the part the validator compares."""
    channels, rate, pcm = _params_and_frames(path)
    index = 2 if at_start else len(pcm) - 2
    value = struct.unpack_from("<h", pcm, index)[0]
    damaged = pcm[:index] + struct.pack("<h", value ^ 1) + pcm[index + 2 :]
    _write(path, damaged, rate=rate, channels=channels)


def _make(path: Path, rate: int, channels: int) -> Path:
    frames = rate // 2
    samples = [int(8000 * math.sin(2 * math.pi * 440.0 * i / rate)) for i in range(frames)]
    pcm = b"".join(struct.pack("<h", s) * channels for s in samples)
    return _write(path, pcm, rate=rate, channels=channels)


@requires_ffmpeg
@pytest.mark.parametrize(
    "first, last, damaged_at_start",
    [
        pytest.param((44100, 1), (44100, 2), False, id="mono_stereo_end"),
        pytest.param((44100, 2), (44100, 1), True, id="stereo_mono_start"),
        pytest.param((44100, 1), (48000, 1), False, id="44k_48k_end"),
        pytest.param((48000, 1), (44100, 1), True, id="48k_44k_start"),
    ],
)
def test_mixed_merge_still_has_its_start_and_end_checked(tmp_path, first, last, damaged_at_start):
    """The file that already has the target parameters is compared with the result."""
    inputs = [_make(tmp_path / "first.wav", *first), _make(tmp_path / "last.wav", *last)]
    out = _real_merge(inputs, tmp_path / "out.wav")

    res = _check(out, inputs)
    assert res.is_valid, res.error_message

    _damage(out, at_start=damaged_at_start)
    res = _check(out, inputs)
    assert not res.is_valid, "damage in the checked part of a mixed merge was accepted"
    assert (START_ERROR if damaged_at_start else END_ERROR) in res.error_message
