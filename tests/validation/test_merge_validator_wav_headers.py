"""The start and end content checks must work for every kind of WAV header FFmpeg writes.

FFmpeg writes 24 and 32 bit and more than two channels with a WAVE_FORMAT_EXTENSIBLE
header, float with format tag 3, and files above 4 GiB as RF64.  Python's ``wave`` module
(3.11) reads none of these, and the validator used to skip its checks without a word.

Every result here comes from a real merge (real FFmpeg, the application's own command).
The damage is one flipped bit in the sample data, so length, sample rate and channels of
the damaged file stay correct and only the content checks can catch it.
"""

from __future__ import annotations

import math
from pathlib import Path
import shutil
import struct
import subprocess

import pytest

from stitchcut.core.models import MergeTaskConfig
from stitchcut.services.audio_validator import validate_merged_file
from stitchcut.services.ffmpeg_builder import build_merge_command

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
pytestmark = pytest.mark.skipif(FFMPEG is None or FFPROBE is None, reason="ffmpeg not available")

RATE = 44100
DURATION = 0.25
WINDOW_FRAMES = 200  # how many frames at each end of the file the validator compares
START_ERROR = "start samples do not match first input"
END_ERROR = "end samples do not match last input"
SILENCE_ERROR = "unexpectedly silent"
UNREADABLE_ERROR = "Cannot read WAV samples"

TAG_PCM = 1
TAG_FLOAT = 3
TAG_EXTENSIBLE = 0xFFFE

CHANNEL_COUNT = {"mono": 1, "stereo": 2, "quad": 4, "5.1": 6, "5.1(side)": 6, "6.0": 6, "7.1": 8}


def _ffmpeg(*args: str | Path) -> None:
    subprocess.run([FFMPEG, "-y", "-v", "error", *map(str, args)], check=True, timeout=120)


def _make(path: Path, codec: str, layout: str, freq: float = 440.0, rate: int = RATE,
          rf64: bool = False, duration: float = DURATION) -> Path:
    """A real file with different sound on every channel, not silent from the first sample."""
    channels = "|".join(
        f"0.1*cos(2*PI*{freq * (ch + 1)}*t)" for ch in range(CHANNEL_COUNT[layout])
    )
    source = f"aevalsrc={channels}:c={layout}:s={rate}:d={duration}"
    extra = ["-rf64", "always"] if rf64 else []
    _ffmpeg("-f", "lavfi", "-i", source, "-c:a", codec, *extra, path)
    return path


def _merge(inputs: list[Path], out: Path, use_filter: bool = False) -> Path:
    cmd = build_merge_command(MergeTaskConfig(
        input_paths=tuple(inputs), output_path=out, target_format="wav", use_filter_complex=use_filter,
    ), temp_dir=out.parent)
    assert ("copy" in cmd.args) == (not use_filter), "the merge took a different route than this test expects"
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    return out


def _check(output: Path, inputs: list[Path]):
    return validate_merged_file(output, inputs, language="en")


# --------------------------------------------------------------------------- #
# The tests read the file layout on their own, not with the code under test
# --------------------------------------------------------------------------- #

def _chunks(blob: bytes) -> dict[bytes, tuple[int, int]]:
    """Maps chunk id to (payload offset, payload size) for a little-endian WAV."""
    assert blob[:4] in (b"RIFF", b"RF64", b"BW64") and blob[8:12] == b"WAVE"
    found: dict[bytes, tuple[int, int]] = {}
    pos = 12
    while pos + 8 <= len(blob):
        chunk_id = blob[pos:pos + 4]
        size = struct.unpack_from("<I", blob, pos + 4)[0]
        if chunk_id == b"data" and size == 0xFFFFFFFF:
            size = struct.unpack_from("<Q", blob, found[b"ds64"][0] + 8)[0] if b"ds64" in found else len(blob) - pos - 8
        found[chunk_id] = (pos + 8, size)
        pos += 8 + size + (size & 1)
    return found


def _format_tag(path: Path) -> int:
    blob = path.read_bytes()
    return struct.unpack_from("<H", blob, _chunks(blob)[b"fmt "][0])[0]


def _flip_bit(path: Path, data_index: int) -> None:
    """Flips the lowest bit of one byte of the sample data (negative: from the end)."""
    blob = bytearray(path.read_bytes())
    start, size = _chunks(bytes(blob))[b"data"]
    blob[start + (data_index if data_index >= 0 else size + data_index)] ^= 1
    path.write_bytes(bytes(blob))


def _damage_at_start(path: Path, frame_bytes: int, inner: bool) -> None:
    _flip_bit(path, (WINDOW_FRAMES * frame_bytes - 1) if inner else 0)


def _damage_at_end(path: Path, frame_bytes: int, inner: bool) -> None:
    _flip_bit(path, -(WINDOW_FRAMES * frame_bytes) if inner else -1)


def _append_chunk(path: Path, chunk_id: bytes, payload: bytes) -> None:
    """Adds a chunk behind the sample data, as tagging tools do."""
    blob = path.read_bytes()
    padded = payload + (b"\0" if len(payload) & 1 else b"")
    grown = bytearray(blob + chunk_id + struct.pack("<I", len(payload)) + padded)
    if blob[:4] == b"RIFF":
        struct.pack_into("<I", grown, 4, len(grown) - 8)
    else:
        struct.pack_into("<Q", grown, _chunks(blob)[b"ds64"][0], len(grown) - 8)
    path.write_bytes(bytes(grown))


def _to_rf64(path: Path) -> None:
    """Rewrites the file as RF64 with real FFmpeg; the samples stay the same."""
    temp = path.with_name(path.stem + "_rf64.wav")
    _ffmpeg("-i", path, "-c:a", "copy", "-rf64", "always", temp)
    temp.replace(path)
    assert path.read_bytes()[:4] == b"RF64"


# --------------------------------------------------------------------------- #
# A correct result passes; one flipped bit at either end is rejected
# --------------------------------------------------------------------------- #

FORMATS = [
    pytest.param("pcm_s24le", "stereo", 6, TAG_EXTENSIBLE, id="24bit"),
    pytest.param("pcm_s32le", "stereo", 8, TAG_EXTENSIBLE, id="32bit"),
    pytest.param("pcm_s16le", "5.1", 12, TAG_EXTENSIBLE, id="5.1_16bit"),
    pytest.param("pcm_s24le", "5.1", 18, TAG_EXTENSIBLE, id="5.1_24bit"),
    pytest.param("pcm_s32le", "7.1", 32, TAG_EXTENSIBLE, id="7.1_32bit"),
    pytest.param("pcm_s24le", "mono", 3, TAG_EXTENSIBLE, id="mono_24bit"),
    pytest.param("pcm_f32le", "stereo", 8, TAG_FLOAT, id="float_stereo"),
    pytest.param("pcm_f32le", "5.1", 24, TAG_EXTENSIBLE, id="float_5.1"),
    pytest.param("pcm_f64le", "stereo", 16, TAG_FLOAT, id="float64_stereo"),
]
# FFmpeg's conversion plan turns float into integer, so only the stream copy keeps it.
INTEGER_FORMATS = [p for p in FORMATS if not p.values[0].startswith("pcm_f")]


def _parts(tmp_path: Path, codec: str, layout: str, rf64: bool = False) -> list[Path]:
    return [
        _make(tmp_path / "first.wav", codec, layout, freq=440.0, rf64=rf64),
        _make(tmp_path / "last.wav", codec, layout, freq=660.0, rf64=rf64),
    ]


@pytest.mark.parametrize("inner", [False, True], ids=["outer_edge", "inner_edge"])
@pytest.mark.parametrize("codec, layout, frame_bytes, tag", FORMATS)
def test_stream_copy_result_is_checked_at_both_ends(tmp_path, codec, layout, frame_bytes, tag, inner):
    inputs = _parts(tmp_path, codec, layout)
    out = _merge(inputs, tmp_path / "out.wav")
    assert _format_tag(out) == tag, "the file does not have the header this test is about"
    pristine = out.read_bytes()

    res = _check(out, inputs)
    assert res.is_valid, res.error_message

    _damage_at_start(out, frame_bytes, inner)
    res = _check(out, inputs)
    assert not res.is_valid, "a damaged start was accepted"
    assert START_ERROR in res.error_message
    assert "Start of output file" in res.user_message

    out.write_bytes(pristine)
    _damage_at_end(out, frame_bytes, inner)
    res = _check(out, inputs)
    assert not res.is_valid, "a damaged end was accepted"
    assert END_ERROR in res.error_message
    assert "End of output file" in res.user_message


@pytest.mark.parametrize("codec, layout, frame_bytes, tag", INTEGER_FORMATS)
def test_filter_result_is_checked_at_both_ends(tmp_path, codec, layout, frame_bytes, tag):
    inputs = _parts(tmp_path, codec, layout)
    out = _merge(inputs, tmp_path / "out.wav", use_filter=True)
    assert _format_tag(out) == tag
    pristine = out.read_bytes()

    res = _check(out, inputs)
    assert res.is_valid, res.error_message

    _damage_at_start(out, frame_bytes, inner=False)
    assert START_ERROR in (_check(out, inputs).error_message or "")

    out.write_bytes(pristine)
    _damage_at_end(out, frame_bytes, inner=False)
    assert END_ERROR in (_check(out, inputs).error_message or "")


@pytest.mark.parametrize("codec, layout, frame_bytes", [
    pytest.param("pcm_s16le", "stereo", 4, id="16bit"),
    pytest.param("pcm_s24le", "stereo", 6, id="24bit"),
    pytest.param("pcm_s16le", "5.1", 12, id="5.1"),
])
def test_rf64_result_and_inputs_are_checked_at_both_ends(tmp_path, codec, layout, frame_bytes):
    """RF64 keeps the real data size in the ds64 chunk, the data chunk itself says 0xFFFFFFFF."""
    inputs = _parts(tmp_path, codec, layout, rf64=True)
    out = _merge(inputs, tmp_path / "out.wav")
    _to_rf64(out)
    pristine = out.read_bytes()

    res = _check(out, inputs)
    assert res.is_valid, res.error_message

    _damage_at_start(out, frame_bytes, inner=False)
    assert START_ERROR in (_check(out, inputs).error_message or "")

    out.write_bytes(pristine)
    _damage_at_end(out, frame_bytes, inner=False)
    assert END_ERROR in (_check(out, inputs).error_message or "")


def test_chunk_behind_the_samples_of_rf64_is_not_taken_for_samples(tmp_path):
    """Only the ds64 chunk tells where the samples of an RF64 file end."""
    inputs = _parts(tmp_path, "pcm_s24le", "stereo", rf64=True)
    out = _merge(inputs, tmp_path / "out.wav")
    _to_rf64(out)
    _append_chunk(out, b"id3 ", b"tagged by another tool")
    pristine = out.read_bytes()
    res = _check(out, inputs)
    assert res.is_valid, res.error_message

    _damage_at_end(out, 6, inner=False)
    assert END_ERROR in (_check(out, inputs).error_message or "")

    out.write_bytes(pristine)
    _flip_bit(out, 0)
    assert START_ERROR in (_check(out, inputs).error_message or "")


def test_bw64_magic_is_read_like_rf64(tmp_path):
    """BW64 is RF64 under another name; FFmpeg reads it, so a good result must not fail."""
    inputs = _parts(tmp_path, "pcm_s24le", "stereo", rf64=True)
    out = _merge(inputs, tmp_path / "out.wav")
    _to_rf64(out)
    out.write_bytes(b"BW64" + out.read_bytes()[4:])
    assert _check(out, inputs).is_valid

    _damage_at_end(out, 6, inner=False)
    assert END_ERROR in (_check(out, inputs).error_message or "")


# --------------------------------------------------------------------------- #
# The other content faults, on the new headers
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("codec, layout, frame_bytes, tag", INTEGER_FORMATS[:3])
def test_swapped_files_are_rejected(tmp_path, codec, layout, frame_bytes, tag):
    first, last = _parts(tmp_path, codec, layout)
    out = _merge([last, first], tmp_path / "out.wav")
    res = _check(out, [first, last])
    assert not res.is_valid
    assert START_ERROR in res.error_message


@pytest.mark.parametrize("codec, layout, frame_bytes, tag", INTEGER_FORMATS[:3])
def test_silent_start_is_rejected(tmp_path, codec, layout, frame_bytes, tag):
    inputs = _parts(tmp_path, codec, layout)
    out = _merge(inputs, tmp_path / "out.wav")
    blob = bytearray(out.read_bytes())
    start = _chunks(bytes(blob))[b"data"][0]
    blob[start:start + WINDOW_FRAMES * frame_bytes] = bytes(WINDOW_FRAMES * frame_bytes)
    out.write_bytes(bytes(blob))

    res = _check(out, inputs)
    assert not res.is_valid
    assert SILENCE_ERROR in res.error_message


def test_silent_first_file_with_silent_result_start_passes(tmp_path):
    """Silence at the start is fine when the first file really starts silent."""
    silent = tmp_path / "silent.wav"
    _ffmpeg("-f", "lavfi", "-i", f"anullsrc=r={RATE}:cl=stereo", "-t", DURATION, "-c:a", "pcm_s24le", silent)
    tone = _make(tmp_path / "tone.wav", "pcm_s24le", "stereo")
    out = _merge([silent, tone], tmp_path / "out.wav")
    res = _check(out, [silent, tone])
    assert res.is_valid, res.error_message


# --------------------------------------------------------------------------- #
# File layout: the samples must be found exactly, wherever they are
# --------------------------------------------------------------------------- #

def test_chunk_behind_the_samples_is_not_taken_for_samples(tmp_path):
    inputs = _parts(tmp_path, "pcm_s24le", "stereo")
    out = _merge(inputs, tmp_path / "out.wav")
    _append_chunk(inputs[-1], b"id3 ", b"tagged by another tool")
    _append_chunk(out, b"id3 ", b"odd-sized")

    res = _check(out, inputs)
    assert res.is_valid, res.error_message

    _damage_at_end(out, 6, inner=False)
    assert END_ERROR in (_check(out, inputs).error_message or "")


def test_tags_in_front_of_the_samples_are_skipped(tmp_path):
    inputs = [
        _make(tmp_path / f"{n}.wav", "pcm_s24le", "5.1", freq=f)
        for n, f in (("first", 440.0), ("last", 660.0))
    ]
    tagged = tmp_path / "tagged.wav"
    _ffmpeg("-i", inputs[0], "-c:a", "copy", "-metadata", "title=odd", tagged)
    tagged.replace(inputs[0])
    out = _merge(inputs, tmp_path / "out.wav")
    pristine = out.read_bytes()
    assert _check(out, inputs).is_valid

    _damage_at_start(out, 18, inner=False)
    assert START_ERROR in (_check(out, inputs).error_message or "")

    out.write_bytes(pristine)
    _damage_at_end(out, 18, inner=False)
    assert END_ERROR in (_check(out, inputs).error_message or "")


def test_odd_sized_chunk_in_front_of_the_samples_is_skipped_with_its_pad_byte(tmp_path):
    inputs = _parts(tmp_path, "pcm_s24le", "stereo")
    out = _merge(inputs, tmp_path / "out.wav")
    blob = out.read_bytes()
    data_offset = _chunks(blob)[b"data"][0]
    extra = b"note" + struct.pack("<I", 3) + b"abc\0"
    grown = blob[:data_offset - 8] + extra + blob[data_offset - 8:]
    out.write_bytes(grown[:4] + struct.pack("<I", len(grown) - 8) + grown[8:])

    res = _check(out, inputs)
    assert res.is_valid, res.error_message

    _damage_at_start(out, 6, inner=False)
    assert START_ERROR in (_check(out, inputs).error_message or "")


def test_odd_data_size_of_the_last_file(tmp_path):
    """An odd data chunk has a pad byte behind it, which is not part of the samples."""
    odd_duration = 1001 / RATE  # 1001 frames of 3 bytes: an odd number of bytes
    first = _make(tmp_path / "first.wav", "pcm_s24le", "mono", freq=440.0)
    last = _make(tmp_path / "last.wav", "pcm_s24le", "mono", freq=660.0, duration=odd_duration)
    assert _chunks(last.read_bytes())[b"data"][1] == 3003

    out = _merge([first, last], tmp_path / "out.wav")
    res = _check(out, [first, last])
    assert res.is_valid, res.error_message

    _damage_at_end(out, 3, inner=False)
    assert END_ERROR in (_check(out, [first, last]).error_message or "")


def test_wav_streamed_to_a_pipe_is_measured_by_what_the_file_holds(tmp_path):
    """A WAV written to a pipe claims 0xFFFFFFFF bytes of data; see ``probe_wav_fast``."""
    first = tmp_path / "first.wav"
    source = "aevalsrc=0.1*cos(2*PI*440*t):c=mono:s=44100:d=0.25"
    with open(first, "wb") as sink:
        subprocess.run(
            [FFMPEG, "-v", "error", "-f", "lavfi", "-i", source, "-c:a", "pcm_s24le", "-f", "wav", "pipe:1"],
            stdout=sink, check=True, timeout=120,
        )
    assert struct.unpack_from("<I", first.read_bytes(), 4)[0] == 0xFFFFFFFF
    last = _make(tmp_path / "last.wav", "pcm_s24le", "mono", freq=660.0)
    out = _merge([first, last], tmp_path / "out.wav", use_filter=True)
    pristine = out.read_bytes()
    assert _check(out, [first, last]).is_valid

    _damage_at_start(out, 3, inner=False)
    assert START_ERROR in (_check(out, [first, last]).error_message or "")

    # The same stream header on the result itself must not hide the real end of the file.
    data_offset = _chunks(pristine)[b"data"][0]
    streamed = pristine[:data_offset - 4] + struct.pack("<I", 0xFFFFFFFF) + pristine[data_offset:]
    out.write_bytes(streamed)
    assert _check(out, [first, last]).is_valid

    out.write_bytes(streamed[:-1] + bytes([streamed[-1] ^ 1]))
    assert END_ERROR in (_check(out, [first, last]).error_message or "")


# --------------------------------------------------------------------------- #
# Correct results that must not be rejected now that the checks really run
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("first_spec, last_spec", [
    pytest.param(("pcm_s24le", "stereo"), ("pcm_s16le", "stereo"), id="24bit_16bit"),
    pytest.param(("pcm_s16le", "stereo"), ("pcm_s24le", "stereo"), id="16bit_24bit"),
    pytest.param(("pcm_s32le", "stereo"), ("pcm_s24le", "stereo"), id="32bit_24bit"),
    pytest.param(("pcm_f32le", "stereo"), ("pcm_s32le", "stereo"), id="float_32bit"),
    pytest.param(("pcm_s32le", "stereo"), ("pcm_f32le", "stereo"), id="32bit_float"),
    pytest.param(("pcm_f32le", "5.1"), ("pcm_s32le", "5.1"), id="float_32bit_5.1"),
    pytest.param(("pcm_s32le", "5.1"), ("pcm_f32le", "5.1"), id="32bit_float_5.1"),
    pytest.param(("pcm_s16le", "5.1"), ("pcm_s16le", "stereo"), id="5.1_stereo"),
    pytest.param(("pcm_s16le", "stereo"), ("pcm_s16le", "5.1"), id="stereo_5.1"),
    pytest.param(("pcm_s24le", "5.1"), ("pcm_s24le", "5.1(side)"), id="5.1_5.1side"),
    pytest.param(("pcm_s24le", "5.1(side)"), ("pcm_s24le", "5.1"), id="5.1side_5.1"),
    pytest.param(("pcm_s16le", "5.1"), ("pcm_s16le", "6.0"), id="5.1_6.0"),
    pytest.param(("pcm_s16le", "6.0"), ("pcm_s16le", "5.1"), id="6.0_5.1"),
    pytest.param(("pcm_s24le", "quad"), ("pcm_s16le", "7.1"), id="quad_7.1"),
])
def test_correct_mixed_merge_is_accepted(tmp_path, first_spec, last_spec):
    inputs = [
        _make(tmp_path / "first.wav", *first_spec, freq=440.0),
        _make(tmp_path / "last.wav", *last_spec, freq=660.0),
    ]
    res = _check(_merge(inputs, tmp_path / "out.wav", use_filter=True), inputs)
    assert res.is_valid, res.error_message


def _without_channel_mask(path: Path) -> None:
    """Rewrites EXTENSIBLE as a plain 16-byte fmt chunk, as some other tools write it."""
    blob = path.read_bytes()
    offset, size = _chunks(blob)[b"fmt "]
    plain = struct.pack("<H", TAG_PCM) + blob[offset + 2:offset + 16]
    grown = blob[:offset - 4] + struct.pack("<I", 16) + plain + blob[offset + size:]
    path.write_bytes(grown[:4] + struct.pack("<I", len(grown) - 8) + grown[8:])


def test_file_that_does_not_name_its_channels_is_still_compared(tmp_path):
    """Without a channel mask FFmpeg takes the default layout and keeps the samples as they are."""
    inputs = _parts(tmp_path, "pcm_s16le", "5.1")
    _without_channel_mask(inputs[0])
    assert _format_tag(inputs[0]) == TAG_PCM
    out = _merge(inputs, tmp_path / "out.wav", use_filter=True)
    assert _check(out, inputs).is_valid

    _damage_at_start(out, 12, inner=False)
    assert START_ERROR in (_check(out, inputs).error_message or "")


def test_file_without_channel_names_and_other_channel_count_is_not_compared(tmp_path):
    """Quad becomes 5.1 in the result: no channel mask must not make them look comparable."""
    inputs = [
        _make(tmp_path / "first.wav", "pcm_s16le", "quad", freq=440.0),
        _make(tmp_path / "last.wav", "pcm_s16le", "5.1", freq=660.0),
    ]
    _without_channel_mask(inputs[0])
    res = _check(_merge(inputs, tmp_path / "out.wav", use_filter=True), inputs)
    assert res.is_valid, res.error_message


def test_sample_size_that_is_not_a_whole_number_of_bytes_is_read(tmp_path):
    """A plain header may say 20 bit: each sample then takes 3 bytes, as block align says."""
    inputs = _parts(tmp_path, "pcm_s24le", "stereo")
    _without_channel_mask(inputs[0])
    blob = bytearray(inputs[0].read_bytes())
    struct.pack_into("<H", blob, _chunks(bytes(blob))[b"fmt "][0] + 14, 20)
    inputs[0].write_bytes(bytes(blob))
    res = _check(_merge(inputs, tmp_path / "out.wav", use_filter=True), inputs)
    assert res.is_valid, res.error_message


def test_fewer_used_bits_than_the_sample_size_is_still_compared(tmp_path):
    """20 bits used in a 24-bit sample: FFmpeg reads and writes the same 24-bit samples."""
    inputs = _parts(tmp_path, "pcm_s24le", "stereo")
    blob = bytearray(inputs[0].read_bytes())
    struct.pack_into("<H", blob, _chunks(bytes(blob))[b"fmt "][0] + 18, 20)
    inputs[0].write_bytes(bytes(blob))
    out = _merge(inputs, tmp_path / "out.wav", use_filter=True)
    res = _check(out, inputs)
    assert res.is_valid, res.error_message

    _damage_at_start(out, 6, inner=False)
    assert START_ERROR in (_check(out, inputs).error_message or "")


def test_mixed_merge_checks_the_file_that_kept_its_format(tmp_path):
    """24 + 16 bit: the 24-bit file is unchanged in the result, so it can be compared."""
    inputs = [
        _make(tmp_path / "first.wav", "pcm_s24le", "stereo", freq=440.0),
        _make(tmp_path / "last.wav", "pcm_s16le", "stereo", freq=660.0),
    ]
    out = _merge(inputs, tmp_path / "out.wav", use_filter=True)
    _flip_bit(out, 0)
    res = _check(out, inputs)
    assert not res.is_valid
    assert START_ERROR in res.error_message


@pytest.mark.parametrize("real_format, extension", [
    pytest.param(["-c:a", "flac"], "flac", id="flac"),
    pytest.param(["-c:a", "libmp3lame"], "mp3", id="mp3"),
])
def test_other_format_named_wav_is_not_a_wav_to_compare(tmp_path, real_format, extension):
    """FFmpeg reads the real format whatever the name says, so this merge is correct."""
    source = _make(tmp_path / "source.wav", "pcm_s16le", "stereo", freq=440.0)
    encoded = tmp_path / f"encoded.{extension}"
    _ffmpeg("-i", source, *real_format, encoded)
    misnamed = encoded.rename(tmp_path / "misnamed.wav")
    last = _make(tmp_path / "last.wav", "pcm_s16le", "stereo", freq=660.0)
    inputs = [misnamed, last]

    res = _check(_merge(inputs, tmp_path / "out.wav", use_filter=True), inputs)
    assert res.is_valid, res.error_message


@pytest.mark.parametrize("use_filter", [False, True], ids=["stream_copy", "filter"])
@pytest.mark.parametrize("codec", ["pcm_alaw", "pcm_mulaw"])
def test_wav_with_a_compressed_codec_is_not_compared_as_samples(tmp_path, codec, use_filter):
    """Compressed data in a WAV has no zero-means-silence samples to compare."""
    inputs = [
        _make(tmp_path / "first.wav", codec, "mono", freq=440.0),
        _make(tmp_path / "last.wav", codec, "mono", freq=660.0),
    ]
    res = _check(_merge(inputs, tmp_path / "out.wav", use_filter=use_filter), inputs)
    assert res.is_valid, res.error_message


def test_silent_compressed_first_file_is_not_reported_as_lost_sound(tmp_path):
    """Silence in mu-law is 0xFF bytes and decodes to zero samples, which is correct."""
    first = tmp_path / "first.wav"
    _ffmpeg("-f", "lavfi", "-i", f"anullsrc=r={RATE}:cl=mono", "-t", DURATION, "-c:a", "pcm_mulaw", first)
    last = _make(tmp_path / "last.wav", "pcm_s16le", "mono")
    res = _check(_merge([first, last], tmp_path / "out.wav", use_filter=True), [first, last])
    assert res.is_valid, res.error_message


# --------------------------------------------------------------------------- #
# A file that cannot be read is never reported as checked
# --------------------------------------------------------------------------- #

def _zero_block_align(blob: bytes) -> bytes:
    offset = _chunks(blob)[b"fmt "][0] + 12
    return blob[:offset] + b"\0\0" + blob[offset + 2:]


def _wrong_block_align(blob: bytes) -> bytes:
    offset = _chunks(blob)[b"fmt "][0] + 12
    return blob[:offset] + struct.pack("<H", 5) + blob[offset + 2:]


def _zero_sample_size(blob: bytes) -> bytes:
    """Block align and bits per sample both zero, so they agree and still say nothing."""
    offset = _chunks(blob)[b"fmt "][0] + 12
    return blob[:offset] + bytes(4) + blob[offset + 4:]


def _short_extensible_format(blob: bytes) -> bytes:
    """Tag says EXTENSIBLE, but the fmt chunk ends before the extension."""
    offset, size = _chunks(blob)[b"fmt "]
    return blob[:offset - 4] + struct.pack("<I", 18) + blob[offset:offset + 16] + b"\0\0" + blob[offset + size:]


def _probes_correctly(path: Path, frames: int) -> None:
    """FFprobe accepts the file, so only the content check can notice the broken header."""
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-show_entries", "stream=duration_ts", "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True, timeout=60,
    ).stdout.strip().rstrip(",")
    assert int(out) == frames


@pytest.mark.parametrize("break_header", [_zero_block_align, _wrong_block_align, _zero_sample_size, _short_extensible_format])
def test_unreadable_result_fails_with_a_clear_message(tmp_path, break_header):
    inputs = [_make(tmp_path / n, "pcm_s24le", "mono", freq=f) for n, f in (("a.wav", 440.0), ("b.wav", 660.0))]
    out = _merge(inputs, tmp_path / "out.wav")
    out.write_bytes(break_header(out.read_bytes()))

    res = validate_merged_file(out, inputs, language="en")
    assert not res.is_valid, "a result that could not be read was reported as checked"
    assert UNREADABLE_ERROR in res.error_message
    assert "out.wav" in res.error_message
    assert "Could not read the audio samples" in res.user_message

    res_pl = validate_merged_file(out, inputs, language="pl")
    assert not res_pl.is_valid
    assert "Nie udało się odczytać próbek" in res_pl.user_message


@pytest.mark.parametrize("position", [0, -1], ids=["first_input", "last_input"])
@pytest.mark.parametrize("break_header", [_zero_block_align, _wrong_block_align, _short_extensible_format])
def test_unreadable_input_fails_with_a_clear_message(tmp_path, break_header, position):
    inputs = [_make(tmp_path / n, "pcm_s24le", "mono", freq=f) for n, f in (("a.wav", 440.0), ("b.wav", 660.0))]
    out = _merge(inputs, tmp_path / "out.wav")
    frames = round(RATE * DURATION)
    broken = inputs[position]
    broken.write_bytes(break_header(broken.read_bytes()))
    _probes_correctly(broken, frames)

    res = _check(out, inputs)
    assert not res.is_valid, "an input that could not be read was reported as checked"
    assert UNREADABLE_ERROR in res.error_message
    assert broken.name in res.error_message


# --------------------------------------------------------------------------- #
# 8 bit: samples are unsigned, so silence is 0x80 bytes, not zero bytes
# --------------------------------------------------------------------------- #

SILENCE_8BIT = 0x80


def _make_constant(path: Path, codec: str, layout: str, level: float) -> Path:
    """A real file holding one sample value from start to end."""
    channels = "|".join(str(level) for _ in range(CHANNEL_COUNT[layout]))
    _ffmpeg("-f", "lavfi", "-i", f"aevalsrc={channels}:c={layout}:s={RATE}:d={DURATION}", "-c:a", codec, path)
    return path


def _samples(path: Path) -> bytes:
    blob = path.read_bytes()
    start, size = _chunks(blob)[b"data"]
    return blob[start:start + size]


def _overwrite_start(path: Path, frame_bytes: int, byte_value: int) -> None:
    blob = bytearray(path.read_bytes())
    start = _chunks(bytes(blob))[b"data"][0]
    blob[start:start + WINDOW_FRAMES * frame_bytes] = bytes([byte_value]) * (WINDOW_FRAMES * frame_bytes)
    path.write_bytes(bytes(blob))


def _bits_per_sample(path: Path) -> int:
    blob = path.read_bytes()
    return struct.unpack_from("<H", blob, _chunks(blob)[b"fmt "][0] + 14)[0]


def _block_align(path: Path) -> int:
    blob = path.read_bytes()
    return struct.unpack_from("<H", blob, _chunks(blob)[b"fmt "][0] + 12)[0]


def _join_as_8bit_stereo(first: Path, last: Path, out: Path) -> Path:
    """An 8-bit result from files of different layouts.

    The application's filter route writes such a merge as 16 bit, so this is plain FFmpeg.
    The validator has to judge any file it is given, whichever way it was made.
    """
    _ffmpeg(
        "-i", first, "-i", last,
        "-filter_complex", "[0:a]aformat=channel_layouts=stereo[a];[1:a]aformat=channel_layouts=stereo[b];[a][b]concat=n=2:v=0:a=1[out]",
        "-map", "[out]", "-c:a", "pcm_u8", out,
    )
    assert _bits_per_sample(out) == 8
    return out


@pytest.mark.parametrize("layout", ["mono", "stereo", "5.1"])
def test_silent_8bit_first_file_with_16bit_last_file_is_accepted(tmp_path, layout):
    """The 8-bit silence becomes zero bytes in the 16-bit result, which is correct."""
    first = _make_constant(tmp_path / "first.wav", "pcm_u8", layout, 0.0)
    last = _make(tmp_path / "last.wav", "pcm_s16le", layout, freq=660.0)
    assert set(_samples(first)) == {SILENCE_8BIT}, "the first file is not the 8-bit silence this test is about"

    out = _merge([first, last], tmp_path / "out.wav", use_filter=True)
    assert _bits_per_sample(out) == 16
    assert not any(_samples(out)[:WINDOW_FRAMES])

    res = _check(out, [first, last])
    assert res.is_valid, res.error_message


def test_silent_8bit_files_joined_by_stream_copy_are_accepted(tmp_path):
    first = _make_constant(tmp_path / "first.wav", "pcm_u8", "mono", 0.0)
    last = _make(tmp_path / "last.wav", "pcm_u8", "mono", freq=660.0)
    res = _check(_merge([first, last], tmp_path / "out.wav"), [first, last])
    assert res.is_valid, res.error_message


def test_8bit_result_turned_silent_is_rejected_when_the_first_file_has_sound(tmp_path):
    """Other channel count than the result, so only the silence check can see this."""
    first = _make(tmp_path / "first.wav", "pcm_u8", "mono", freq=440.0)
    last = _make(tmp_path / "last.wav", "pcm_u8", "stereo", freq=660.0)
    out = _join_as_8bit_stereo(first, last, tmp_path / "out.wav")
    res = _check(out, [first, last])
    assert res.is_valid, res.error_message

    _overwrite_start(out, 2, SILENCE_8BIT)
    res = _check(out, [first, last])
    assert not res.is_valid, "an 8-bit result that lost its sound was accepted"
    assert SILENCE_ERROR in res.error_message


def test_8bit_result_turned_silent_is_rejected_with_the_same_format_too(tmp_path):
    first = _make(tmp_path / "first.wav", "pcm_u8", "mono", freq=440.0)
    last = _make(tmp_path / "last.wav", "pcm_u8", "mono", freq=660.0)
    out = _merge([first, last], tmp_path / "out.wav")
    _overwrite_start(out, 1, SILENCE_8BIT)
    res = _check(out, [first, last])
    assert not res.is_valid
    assert SILENCE_ERROR in res.error_message


def test_zero_bytes_in_8bit_are_loud_not_silent(tmp_path):
    """A sample of 0x00 is the lowest 8-bit value: the first file does have sound."""
    first = _make_constant(tmp_path / "first.wav", "pcm_u8", "mono", -1.0)
    last = _make(tmp_path / "last.wav", "pcm_u8", "stereo", freq=660.0)
    assert set(_samples(first)) == {0}
    out = _join_as_8bit_stereo(first, last, tmp_path / "out.wav")
    _overwrite_start(out, 2, SILENCE_8BIT)
    res = _check(out, [first, last])
    assert not res.is_valid
    assert SILENCE_ERROR in res.error_message


def test_0x80_bytes_in_16bit_are_loud_not_silent(tmp_path):
    """A 16-bit sample of 0x8080 is close to full scale, so 0x80 only means silence in 8 bit."""
    first = _make_constant(tmp_path / "first.wav", "pcm_s16le", "mono", -0.99609375)
    last = _make(tmp_path / "last.wav", "pcm_s16le", "stereo", freq=660.0)
    assert set(_samples(first)) == {SILENCE_8BIT}
    out = _merge([first, last], tmp_path / "out.wav", use_filter=True)
    _overwrite_start(out, 4, 0)
    res = _check(out, [first, last])
    assert not res.is_valid
    assert SILENCE_ERROR in res.error_message


# --------------------------------------------------------------------------- #
# ADPCM: the header says the real length, the decoder returns whole blocks; a merge keeps
# only the real recording of every file
# --------------------------------------------------------------------------- #

SAMPLE_COUNT_ERROR = "Sample count mismatch"


def _make_blocks(path: Path, codec: str = "adpcm_ms", layout: str = "mono", freq: float = 440.0,
                 rate: int = RATE, block_size: int | None = None) -> Path:
    channels = "|".join(f"0.1*cos(2*PI*{freq * (ch + 1)}*t)" for ch in range(CHANNEL_COUNT[layout]))
    extra = ["-block_size", str(block_size)] if block_size else []
    _ffmpeg("-f", "lavfi", "-i", f"aevalsrc={channels}:c={layout}:s={rate}:d={DURATION}", "-c:a", codec, *extra, path)
    return path


def _decoded(path: Path) -> bytes:
    return subprocess.run(
        [FFMPEG, "-v", "error", "-i", str(path), "-f", "s16le", "-c:a", "pcm_s16le", "-"],
        check=True, capture_output=True, timeout=120,
    ).stdout


def _recorded_frames(rate: int) -> int:
    """FFmpeg's source ends after the first frame that reaches the duration."""
    return math.ceil(rate * DURATION)


def _recording(path: Path, rate: int, layout: str) -> bytes:
    """What was recorded into a file made by ``_make_blocks``, without the end of its last block."""
    return _decoded(path)[: _recorded_frames(rate) * 2 * CHANNEL_COUNT[layout]]


def _header_frames(path: Path) -> int:
    """What the file says about its length, as ffprobe reports it."""
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-show_entries", "stream=duration_ts", "-of", "csv=p=0", str(path)],
        check=True, capture_output=True, text=True, timeout=60,
    ).stdout.strip().rstrip(",")
    return int(out)


def _change_sample_data(path: Path, change_bytes: int) -> None:
    """Makes the data chunk longer (zero bytes) or shorter and keeps the header truthful."""
    blob = path.read_bytes()
    start, size = _chunks(blob)[b"data"]
    data = blob[start:start + size]
    data = data + bytes(change_bytes) if change_bytes > 0 else data[:change_bytes]
    grown = bytearray(blob[:start] + data + blob[start + size + (size & 1):])
    struct.pack_into("<I", grown, start - 4, len(data))
    struct.pack_into("<I", grown, 4, len(grown) - 8)
    path.write_bytes(bytes(grown))


ADPCM_MERGES = [
    pytest.param("adpcm_ms", "mono", RATE, None, 2, id="ms_2_files"),
    pytest.param("adpcm_ms", "mono", RATE, None, 5, id="ms_5_files"),
    pytest.param("adpcm_ms", "stereo", RATE, None, 3, id="ms_stereo"),
    pytest.param("adpcm_ms", "mono", 8000, None, 3, id="ms_8kHz"),
    pytest.param("adpcm_ms", "mono", RATE, 4096, 3, id="ms_big_blocks"),
    pytest.param("adpcm_ms", "mono", RATE, 256, 3, id="ms_small_blocks"),
    pytest.param("adpcm_ima_wav", "mono", RATE, None, 3, id="ima"),
    pytest.param("adpcm_ima_wav", "stereo", 22050, None, 2, id="ima_stereo_22kHz"),
]


def _adpcm_inputs(tmp_path, codec, layout, rate, block_size, count) -> list[Path]:
    return [
        _make_blocks(tmp_path / f"in{i}.wav", codec, layout, freq=300.0 + 100.0 * i, rate=rate, block_size=block_size)
        for i in range(count)
    ]


@pytest.mark.parametrize("codec, layout, rate, block_size, count", ADPCM_MERGES)
def test_adpcm_filter_merge_is_accepted_and_checked_to_the_sample(tmp_path, codec, layout, rate, block_size, count):
    inputs = _adpcm_inputs(tmp_path, codec, layout, rate, block_size, count)
    out = _merge(inputs, tmp_path / "out.wav", use_filter=True)
    frame_bytes = 2 * CHANNEL_COUNT[layout]

    # The result is the recordings of all inputs, one after another, without the unused end
    # of their last blocks: nothing more and nothing less.
    assert _decoded(out) == b"".join(_recording(p, rate, layout) for p in inputs)
    assert _header_frames(out) == count * _recorded_frames(rate)

    res = _check(out, inputs)
    assert res.is_valid, res.error_message
    assert "0 próbek" in res.verification_level

    pristine = out.read_bytes()
    _change_sample_data(out, -frame_bytes)
    res = _check(out, inputs)
    assert not res.is_valid, "one lost frame was accepted"
    assert SAMPLE_COUNT_ERROR in res.error_message

    out.write_bytes(pristine)
    _change_sample_data(out, frame_bytes)
    res = _check(out, inputs)
    assert not res.is_valid, "one extra frame was accepted"
    assert SAMPLE_COUNT_ERROR in res.error_message


@pytest.mark.parametrize("codec, layout, rate, block_size, count", ADPCM_MERGES)
def test_adpcm_stream_copy_merge_is_accepted(tmp_path, codec, layout, rate, block_size, count):
    """Asked for without the filter, as for files that fit: ADPCM is still not copied."""
    inputs = _adpcm_inputs(tmp_path, codec, layout, rate, block_size, count)
    out = tmp_path / "out.wav"
    cmd = build_merge_command(MergeTaskConfig(
        input_paths=tuple(inputs), output_path=out, target_format="wav", use_filter_complex=False,
    ), temp_dir=out.parent)
    assert "copy" not in cmd.args
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    assert _decoded(out) == b"".join(_recording(p, rate, layout) for p in inputs)
    res = _check(out, inputs)
    assert res.is_valid, res.error_message

    _change_sample_data(out, -_block_align(out))
    res = _check(out, inputs)
    assert not res.is_valid, "a lost block was accepted"


@pytest.mark.parametrize("adpcm_first", [True, False], ids=["adpcm_first", "pcm_first"])
def test_adpcm_with_pcm_is_accepted_and_the_pcm_part_is_still_exact(tmp_path, adpcm_first):
    adpcm = _make_blocks(tmp_path / "adpcm.wav", freq=440.0)
    pcm = _make(tmp_path / "pcm.wav", "pcm_s16le", "mono", freq=660.0)
    inputs = [adpcm, pcm] if adpcm_first else [pcm, adpcm]
    out = _merge(inputs, tmp_path / "out.wav", use_filter=True)

    res = _check(out, inputs)
    assert res.is_valid, res.error_message
    assert "0 próbek" in res.verification_level

    _change_sample_data(out, -2)
    res = _check(out, inputs)
    assert not res.is_valid, "with ADPCM next to it, a lost PCM frame was accepted"
    assert SAMPLE_COUNT_ERROR in res.error_message


def test_adpcm_with_other_sample_rate_than_the_result_is_accepted(tmp_path):
    adpcm = _make_blocks(tmp_path / "adpcm.wav", rate=22050)
    pcm = _make(tmp_path / "pcm.wav", "pcm_s16le", "mono", freq=660.0)
    res = _check(_merge([adpcm, pcm], tmp_path / "out.wav", use_filter=True), [adpcm, pcm])
    assert res.is_valid, res.error_message


@pytest.mark.parametrize("target", ["flac", "m4a"])
def test_many_adpcm_files_merged_to_another_format_are_accepted(tmp_path, target):
    """Only the duration check runs here; it must not count on the header length either."""
    inputs = _adpcm_inputs(tmp_path, "adpcm_ms", "mono", RATE, None, 5)
    out = tmp_path / f"out.{target}"
    cmd = build_merge_command(
        MergeTaskConfig(input_paths=tuple(inputs), output_path=out, target_format=target, use_filter_complex=True),
        temp_dir=tmp_path,
    )
    subprocess.run(cmd.args, check=True, capture_output=True, timeout=120)
    res = _check(out, inputs)
    assert res.is_valid, res.error_message


@pytest.mark.parametrize("extension, codec", [("mov", "adpcm_ima_qt"), ("flv", "adpcm_swf")])
def test_adpcm_outside_wav_is_counted_the_same_way(tmp_path, extension, codec):
    """Here too the file says less than the decoder returns."""
    inputs = [
        _make_blocks(tmp_path / f"{name}.{extension}", codec, freq=freq)
        for name, freq in (("first", 440.0), ("last", 660.0))
    ]
    res = _check(_merge(inputs, tmp_path / "out.wav", use_filter=True), inputs)
    assert res.is_valid, res.error_message


def test_adpcm_last_block_cut_short_is_counted_by_what_it_decodes_to(tmp_path):
    """Other tools may not fill the last block; the decoder then returns fewer samples."""
    inputs = _adpcm_inputs(tmp_path, "adpcm_ms", "mono", RATE, None, 2)
    _change_sample_data(inputs[0], -500)
    res = _check(_merge(inputs, tmp_path / "out.wav", use_filter=True), inputs)
    assert res.is_valid, res.error_message


@pytest.mark.parametrize("position", [0, -1], ids=["first_input", "last_input"])
def test_adpcm_input_that_decodes_to_nothing_is_rejected(tmp_path, position):
    """Without any samples to count, the input was not checked, so it must not pass as checked."""
    inputs = _adpcm_inputs(tmp_path, "adpcm_ms", "mono", RATE, None, 2)
    out = _merge(inputs, tmp_path / "out.wav", use_filter=True)
    empty = inputs[position]
    _change_sample_data(empty, -_chunks(empty.read_bytes())[b"data"][1])
    res = _check(out, inputs)
    assert not res.is_valid
    assert empty.name in res.error_message


def test_adpcm_result_that_decodes_to_nothing_is_rejected(tmp_path):
    inputs = _adpcm_inputs(tmp_path, "adpcm_ms", "mono", RATE, None, 2)
    out = _merge(inputs, tmp_path / "out.wav", use_filter=True)
    _change_sample_data(out, -_chunks(out.read_bytes())[b"data"][1])
    res = _check(out, inputs)
    assert not res.is_valid
    assert "out.wav" in res.error_message


@pytest.mark.parametrize("codec, layout", [
    pytest.param("pcm_s16le", "mono", id="16bit"),
    pytest.param("pcm_s16le", "stereo", id="16bit_stereo"),
    pytest.param("pcm_s24le", "stereo", id="24bit"),
    pytest.param("pcm_u8", "mono", id="8bit"),
    pytest.param("pcm_alaw", "mono", id="alaw"),
])
@pytest.mark.parametrize("use_filter", [False, True], ids=["stream_copy", "filter"])
@pytest.mark.parametrize("frames", [-1, 1], ids=["one_frame_lost", "one_frame_extra"])
def test_pcm_sample_count_stays_exact(tmp_path, codec, layout, use_filter, frames):
    """The ADPCM fix must leave no room for PCM: one frame off is still a failure."""
    inputs = [
        _make(tmp_path / "first.wav", codec, layout, freq=440.0),
        _make(tmp_path / "last.wav", codec, layout, freq=660.0),
    ]
    out = _merge(inputs, tmp_path / "out.wav", use_filter=use_filter)
    res = _check(out, inputs)
    assert res.is_valid, res.error_message
    assert "0 próbek" in res.verification_level

    _change_sample_data(out, frames * _block_align(out))
    res = _check(out, inputs)
    assert not res.is_valid, "a wrong PCM sample count was accepted"
    assert SAMPLE_COUNT_ERROR in res.error_message
