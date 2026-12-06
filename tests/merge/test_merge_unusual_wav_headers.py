"""Unusual but correct WAV files are merged and cut correctly.

FFmpeg reads some headers wrongly.  RIFX (big endian) is read as little endian, and a sample
stored in more bits than it uses (24 significant bits in 32) as another format with another
length.  The result was noise, stopped only by accident at the validator.  So these tests
compare every sample with what the file really holds, and the validator compares them too.
"""

from __future__ import annotations

from array import array
import math
from pathlib import Path
import shutil
import struct
import subprocess
import sys

import pytest

from stitchcut.core.audio_metadata import probe_media_file, probe_wav_fast
from stitchcut.core.models import AudioOutputConfig, AudioOutputFormat, CutMode, CutTaskConfig, MergeTaskConfig, TimeRange
from stitchcut.core.wav_samples import open_wav_samples
from stitchcut.services.audio_validator import validate_merged_file
from stitchcut.services.conversion_plan import build_conversion_plan
from stitchcut.services.ffmpeg_builder import build_cut_command, build_merge_command
from tests.merge.test_merge_mixed_params_content import merge_through_ui
from tests.plan_words import LOSSLESS, shown

FFMPEG = shutil.which("ffmpeg")
pytestmark = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg not available")

RATE = 44100
SECONDS = 0.5


def sine_ints(freq: float, bits: int, seconds: float = SECONDS) -> list[int]:
    return [int(math.sin(2 * math.pi * freq * i / RATE) * 0.25 * 2 ** (bits - 1)) for i in range(int(RATE * seconds))]


def plain_wav(path: Path, freq: float) -> Path:
    data = b"".join(struct.pack("<h", v) * 2 for v in sine_ints(freq, 16))
    fmt = struct.pack("<HHIIHH", 1, 2, RATE, RATE * 4, 4, 16)
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(data)) + data
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
    return path


def rifx_wav(path: Path, freq: float, bits: int = 16) -> Path:
    data = b"".join(v.to_bytes(bits // 8, "big", signed=True) * 2 for v in sine_ints(freq, bits))
    block = 2 * bits // 8
    fmt = struct.pack(">HHIIHH", 1, 2, RATE, RATE * block, block, bits)
    body = b"WAVEfmt " + struct.pack(">I", len(fmt)) + fmt + b"data" + struct.pack(">I", len(data)) + data
    path.write_bytes(b"RIFX" + struct.pack(">I", len(body)) + body)
    return path


def extensible_wav(path: Path, freq: float, container: int, valid: int) -> Path:
    """PCM samples of ``valid`` significant bits, stored at the top of ``container`` bits."""
    size = container // 8
    data = b"".join((v << (container - valid)).to_bytes(size, "little", signed=True) * 2 for v in sine_ints(freq, valid))
    block = 2 * size
    guid = struct.pack("<H", 1) + bytes.fromhex("000000001000800000AA00389B71")
    fmt = struct.pack("<HHIIHH", 0xFFFE, 2, RATE, RATE * block, block, container) + struct.pack("<HHI", 22, valid, 3) + guid
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(data)) + data
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
    return path


def extensible_float_wav(path: Path, freq: float, container: int, valid: int) -> Path:
    code = {32: "<f", 64: "<d"}[container]
    data = b"".join(struct.pack(code, v / 2 ** 15) * 2 for v in sine_ints(freq, 16))
    block = 2 * container // 8
    guid = struct.pack("<H", 3) + bytes.fromhex("000000001000800000AA00389B71")
    fmt = struct.pack("<HHIIHH", 0xFFFE, 2, RATE, RATE * block, block, container) + struct.pack("<HHI", 22, valid, 3) + guid
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(data)) + data
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)
    return path


def tone_of_decoded(path: Path, freq: float, start: float, end: float) -> float:
    """Amplitude of a tone in the first channel of what FFmpeg decodes from the result (full scale 1.0)."""
    raw = subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(path), "-map", "0:a:0", "-f", "f32le", "-c:a", "pcm_f32le", "-"],
        check=True, capture_output=True, timeout=120,
    ).stdout
    samples = array("f")
    samples.frombytes(raw[: len(raw) - len(raw) % 4])
    channels = probe_media_file(path).primary_audio.channels
    values = samples[int(start * RATE) * channels : int(end * RATE) * channels : channels]
    coeff = 2.0 * math.cos(2.0 * math.pi * freq / RATE)
    s1 = s2 = 0.0
    for v in values:
        s1, s2 = v + coeff * s1 - s2, s1
    return 2.0 * math.sqrt(max(s1 * s1 + s2 * s2 - coeff * s1 * s2, 0.0)) / max(len(values), 1)


def assert_both_tones(result: Path) -> None:
    for freq, start in ((440.0, 0.0), (1000.0, SECONDS)):
        level = tone_of_decoded(result, freq, start + 0.05, start + SECONDS - 0.05)
        assert abs(level - 0.25) < 0.01, f"{freq} Hz: level {level:.3f}, expected 0.25"
    wav = open_wav_samples(result)
    assert wav.frame_count == int(RATE * SECONDS) * 2


RIFX_MAKERS = {
    "rifx16": lambda p, f: rifx_wav(p, f, 16),
    "rifx24": lambda p, f: rifx_wav(p, f, 24),
    "rifx32": lambda p, f: rifx_wav(p, f, 32),
}
MAKERS = {
    **RIFX_MAKERS,
    "32bit_24": lambda p, f: extensible_wav(p, f, 32, 24),
    "32bit_20": lambda p, f: extensible_wav(p, f, 32, 20),
    "32bit_16": lambda p, f: extensible_wav(p, f, 32, 16),
    "24bit_16": lambda p, f: extensible_wav(p, f, 24, 16),
    "16bit_8": lambda p, f: extensible_wav(p, f, 16, 8),
    "float32_24": lambda p, f: extensible_float_wav(p, f, 32, 24),
    "float64_32": lambda p, f: extensible_float_wav(p, f, 64, 32),
}


@pytest.mark.parametrize("kind", sorted(MAKERS))
def test_unusual_with_itself(tmp_path, kind):
    files = [MAKERS[kind](tmp_path / "a.wav", 440.0), MAKERS[kind](tmp_path / "b.wav", 1000.0)]
    done = merge_through_ui(files, tmp_path / "out")  # fails on a validation error or an FFmpeg error
    assert_both_tones(done.output)


@pytest.mark.parametrize("kind", sorted(MAKERS))
def test_unusual_first_with_plain(tmp_path, kind):
    files = [MAKERS[kind](tmp_path / "a.wav", 440.0), plain_wav(tmp_path / "b.wav", 1000.0)]
    done = merge_through_ui(files, tmp_path / "out")
    assert_both_tones(done.output)


def test_plain_first_with_unusual(tmp_path):
    files = [plain_wav(tmp_path / "a.wav", 440.0), extensible_wav(tmp_path / "b.wav", 1000.0, 32, 24)]
    done = merge_through_ui(files, tmp_path / "out")
    assert_both_tones(done.output)


def merge_without_validation(files: list[Path], out: Path) -> Path:
    cmd = build_merge_command(MergeTaskConfig(input_paths=tuple(files), output_path=out), temp_dir=out.parent)
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    return out


@pytest.mark.parametrize("kind", sorted(RIFX_MAKERS))
def test_rifx_is_decoded_correctly(tmp_path, kind):
    """The sound itself: until now FFmpeg read these bytes the wrong way round, as noise."""
    make = RIFX_MAKERS[kind]
    out = merge_without_validation([make(tmp_path / "a.wav", 440.0), make(tmp_path / "b.wav", 1000.0)], tmp_path / "out.wav")
    assert_both_tones(out)


@pytest.mark.parametrize("first_is_rifx", [True, False], ids=["rifx_first", "plain_first"])
def test_rifx_with_plain_is_decoded_correctly(tmp_path, first_is_rifx):
    first = rifx_wav(tmp_path / "a.wav", 440.0) if first_is_rifx else plain_wav(tmp_path / "a.wav", 440.0)
    second = plain_wav(tmp_path / "b.wav", 1000.0) if first_is_rifx else rifx_wav(tmp_path / "b.wav", 1000.0)
    assert_both_tones(merge_without_validation([first, second], tmp_path / "out.wav"))


def test_rifx_samples_are_exact(tmp_path):
    files = [rifx_wav(tmp_path / "a.wav", 440.0), rifx_wav(tmp_path / "b.wav", 1000.0)]
    wav = open_wav_samples(merge_without_validation(files, tmp_path / "out.wav"))
    assert (wav.sample_format, wav.bits) == ("pcm", 16)
    expected = b"".join(struct.pack("<h", v) * 2 for f in (440.0, 1000.0) for v in sine_ints(f, 16))
    assert wav.read_frames(0, wav.frame_count) == expected


def test_rifx_through_the_merge_tab(tmp_path):
    files = [rifx_wav(tmp_path / "a.wav", 440.0), plain_wav(tmp_path / "b.wav", 1000.0)]
    done = merge_through_ui(files, tmp_path / "out")
    assert_both_tones(done.output)
    assert done.task.verification_level.startswith("weryfikacja: dokładna")


@pytest.mark.parametrize("bits", [16, 24, 32])
def test_validator_compares_the_samples_of_rifx(tmp_path, bits):
    files = [rifx_wav(tmp_path / "a.wav", 440.0, bits), rifx_wav(tmp_path / "b.wav", 1000.0, bits)]
    out = merge_without_validation(files, tmp_path / "out.wav")
    result = validate_merged_file(out, files, language="en")
    assert result.is_valid, result.error_message
    assert result.verification_level.startswith("weryfikacja: dokładna"), result.verification_level

    # One bit in the middle of the second file: the length is still right.
    blob = bytearray(out.read_bytes())
    pristine = bytes(blob)
    blob[len(blob) - len(blob) // 4] ^= 0x01
    out.write_bytes(bytes(blob))
    assert not validate_merged_file(out, files, language="en").is_valid

    # The same files in the other order.
    out.write_bytes(pristine)
    assert not validate_merged_file(out, list(reversed(files)), language="en").is_valid


def test_rifx_read_directly_equals_the_little_endian_file(tmp_path):
    rifx = open_wav_samples(rifx_wav(tmp_path / "a.wav", 440.0, 24))
    assert rifx.big_endian and rifx.is_linear
    expected = b"".join(v.to_bytes(3, "little", signed=True) * 2 for v in sine_ints(440.0, 24))
    assert rifx.read_frames(0, rifx.frame_count) == expected


def test_other_unreadable_wav_is_still_rejected(tmp_path):
    good = rifx_wav(tmp_path / "a.wav", 440.0)
    second = rifx_wav(tmp_path / "b.wav", 1000.0)
    out = merge_without_validation([good, second], tmp_path / "out.wav")
    # RIFX with a block align that does not fit its samples.
    blob = bytearray(good.read_bytes())
    blob[32:34] = struct.pack(">H", 3)
    good.write_bytes(bytes(blob))
    assert not validate_merged_file(out, [good, second], language="en").is_valid


def test_24_significant_bits_in_32_keep_every_sample(tmp_path):
    files = [extensible_wav(tmp_path / "a.wav", 440.0, 32, 24), extensible_wav(tmp_path / "b.wav", 1000.0, 32, 24)]
    done = merge_through_ui(files, tmp_path / "out")
    wav = open_wav_samples(done.output)
    assert (wav.sample_format, wav.bits) == ("pcm", 32)
    expected = b"".join((v << 8).to_bytes(4, "little", signed=True) * 2 for f in (440.0, 1000.0) for v in sine_ints(f, 24))
    assert wav.read_frames(0, wav.frame_count) == expected


def test_wrong_samples_are_still_rejected_for_an_unusual_input(tmp_path):
    """The fix must not weaken the validator: a result of noise does not pass."""
    good = extensible_wav(tmp_path / "a.wav", 440.0, 32, 24)
    second = extensible_wav(tmp_path / "b.wav", 1000.0, 32, 24)
    out = tmp_path / "out.wav"
    cmd = build_merge_command(MergeTaskConfig(input_paths=(good, second), output_path=out), temp_dir=tmp_path)
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    assert validate_merged_file(out, [good, second], language="en").is_valid

    blob = bytearray(out.read_bytes())
    blob[-4000] ^= 0x40
    out.write_bytes(bytes(blob))
    assert not validate_merged_file(out, [good, second], language="en").is_valid


def test_plan_calls_it_lossless_and_not_a_copy(tmp_path):
    files = [rifx_wav(tmp_path / "a.wav", 440.0), rifx_wav(tmp_path / "b.wav", 1000.0)]
    plan = build_conversion_plan([probe_media_file(f) for f in files], "auto", tmp_path / "out.wav")
    assert not plan.is_stream_copy
    assert not plan.has_lossy_operations
    assert LOSSLESS["pl"] in shown(plan, "pl")
    assert plan.target_codec == "pcm_s16le"


def test_program_sees_the_real_format_and_length(tmp_path):
    meta = probe_media_file(extensible_wav(tmp_path / "a.wav", 440.0, 32, 24))
    audio = meta.primary_audio
    assert audio.codec_name == "pcm_s32le"
    assert audio.bit_depth == 32
    assert abs(meta.duration - SECONDS) < 0.001
    meta = probe_media_file(rifx_wav(tmp_path / "b.wav", 440.0))
    assert meta.primary_audio.codec_name == "pcm_s16be"
    assert abs(meta.duration - SECONDS) < 0.001


@pytest.mark.parametrize("kind", ["rifx16", "32bit_24", "24bit_16"])
@pytest.mark.parametrize("fmt", [AudioOutputFormat.ORIGINAL, AudioOutputFormat.FLAC])
def test_cut_reads_the_samples_correctly(tmp_path, kind, fmt):
    source = {**MAKERS, **RIFX_MAKERS}[kind](tmp_path / "a.wav", 440.0)
    out = tmp_path / ("out.wav" if fmt == AudioOutputFormat.ORIGINAL else "out.flac")
    cmd = build_cut_command(
        CutTaskConfig(
            source_path=source,
            time_range=TimeRange(start_seconds=0.1, end_seconds=0.4),
            output_path=out,
            cut_mode=CutMode.ORIGINAL,
            output_config=AudioOutputConfig(format=fmt),
        )
    )
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    assert abs(tone_of_decoded(out, 440.0, 0.0, 0.3) - 0.25) < 0.01
    assert abs(probe_media_file(out).duration - 0.3) < 0.002


# ---- AIFF with the wrong extension ----------------------------------------------------- #

def aiff_named_wav(path: Path, freq: float) -> Path:
    subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
         "-i", f"aevalsrc=0.25*sin(2*PI*{freq}*t)|0.25*sin(2*PI*{freq}*t):s={RATE}:c=stereo:d={SECONDS}",
         "-c:a", "pcm_s16be", "-f", "aiff", str(path)],
        check=True, timeout=60,
    )
    return path


def test_aiff_named_wav_merged_with_itself(tmp_path):
    files = [aiff_named_wav(tmp_path / "a.wav", 440.0), aiff_named_wav(tmp_path / "b.wav", 1000.0)]
    done = merge_through_ui(files, tmp_path / "out")
    assert_both_tones(done.output)


def test_real_aiff_still_copies_in_aiff(tmp_path):
    first = tmp_path / "a.aiff"
    second = tmp_path / "b.aiff"
    aiff_named_wav(first, 440.0)
    aiff_named_wav(second, 1000.0)
    args = build_merge_command(MergeTaskConfig(input_paths=(first, second), output_path=tmp_path / "out.aiff"), temp_dir=tmp_path).args
    assert args[args.index("-c") + 1] == "copy"


# ---- Over 4 GiB without RF64 ----------------------------------------------------------- #

def _sparse(f) -> None:
    """Marks an open file sparse on NTFS: the zeros in the middle are then not written to disk.

    Without it Windows fills 5 GiB with zeros before the tone at the end (26 min on this disk).
    The file is the same for every reader: the same size and the same bytes.
    """
    if sys.platform != "win32":
        return  # other file systems leave a gap behind a seek past the end unwritten anyway
    import ctypes
    from ctypes import wintypes
    import msvcrt

    fsctl_set_sparse = 0x900C4
    returned = wintypes.DWORD()
    if not ctypes.windll.kernel32.DeviceIoControl(
        wintypes.HANDLE(msvcrt.get_osfhandle(f.fileno())), fsctl_set_sparse, None, 0, None, 0, ctypes.byref(returned), None
    ):
        raise ctypes.WinError()


def over_4gib_without_rf64(path: Path, freq: float, size: int) -> Path:
    """The header says 0xFFFFFFFF, FFmpeg reads to the end of the file: a tone at both ends."""
    fmt = struct.pack("<HHIIHH", 1, 2, 48000, 192000, 4, 16)
    header = b"RIFF" + struct.pack("<I", 0xFFFFFFFF) + b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", 0xFFFFFFFF)
    tone = b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * freq * i / 48000))) * 2 for i in range(4800))
    with open(path, "wb") as f:
        _sparse(f)
        f.write(header + tone)
        # No truncate(): on Windows it writes the zeros itself.  Writing past the end leaves a gap.
        f.seek(len(header) + size - len(tone))
        f.write(tone)
    return path


FIVE_GIB = 5 * 1024 ** 3


def test_length_of_a_file_over_4gib_without_rf64_is_what_it_holds(tmp_path):
    path = over_4gib_without_rf64(tmp_path / "a.wav", 440.0, FIVE_GIB)
    try:
        assert open_wav_samples(path).frame_count == FIVE_GIB // 4
        meta = probe_wav_fast(path)
        assert meta.primary_audio.duration_ts == FIVE_GIB // 4
        assert abs(meta.duration - FIVE_GIB / 192000) < 0.001
    finally:
        path.unlink()


@pytest.mark.slow
def test_merge_of_files_over_4gib_without_rf64(tmp_path):
    first = over_4gib_without_rf64(tmp_path / "a.wav", 440.0, FIVE_GIB)
    second = over_4gib_without_rf64(tmp_path / "b.wav", 1000.0, FIVE_GIB)
    out = tmp_path / "out.wav"
    try:
        cmd = build_merge_command(MergeTaskConfig(input_paths=(first, second), output_path=out), temp_dir=tmp_path)
        subprocess.run(cmd.args, check=True, capture_output=True, timeout=600)
        result = validate_merged_file(out, [first, second], language="en")
        assert result.is_valid, result.error_message
        assert open_wav_samples(out).frame_count == 2 * FIVE_GIB // 4
    finally:
        for path in (first, second, out):
            path.unlink(missing_ok=True)
