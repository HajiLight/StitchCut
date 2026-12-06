"""Direct access to the samples of a WAV file, for every header FFmpeg writes.

Python's ``wave`` module (3.11) only opens plain integer PCM.  FFmpeg also writes
WAVE_FORMAT_EXTENSIBLE (24 and 32 bit, more than two channels), float (format tag 3) and,
above 4 GiB, RF64.  This reader walks the RIFF chunks itself and handles all of them.

Three outcomes, kept apart on purpose:
- linear PCM or float: the frames can be read;
- another codec in a WAV (A-law, ADPCM, ...): the file is understood, but its bytes are not
  samples, so ``is_linear`` is False and there is nothing to read;
- anything else (I/O error, broken header, no sample data): ``WavReadError``.

The frames of a big-endian RIFX file are always returned as little endian, so they can be
compared with any other file.  ``header_codec`` says what a linear file really holds.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from stitchcut.core.process_utils import raise_if_cancelled

_TAG_PCM = 1
_TAG_FLOAT = 3
_TAG_EXTENSIBLE = 0xFFFE
_FMT_BASE_SIZE = 16
_FMT_EXTENSIBLE_SIZE = 40
_FMT_MAX_READ = 256
# Sub-format GUID of WAVE_FORMAT_EXTENSIBLE: the format tag, then this fixed tail.
_SUBFORMAT_TAIL = bytes.fromhex("000010008000 00AA00389B71")
_SIZE_IN_DS64_OR_UNKNOWN = 0xFFFFFFFF  # RF64 (real size in ds64) or a WAV streamed to a pipe
_IMPLIED_CHANNEL_MASK = {1: 0x4, 2: 0x3}  # front center; front left + front right
_COMPARE_CHUNK_BYTES = 1024 * 1024


class WavReadError(Exception):
    """The samples of a WAV file cannot be read.  The message names the file."""


@dataclass(frozen=True)
class WavSamples:
    """Format of a WAV file and the position of its samples."""

    path: Path
    sample_format: str | None  # "pcm", "float", or None for any other codec
    channels: int
    sample_rate: int
    bits: int  # size of the sample in the file, also when fewer of its bits are in use
    channel_mask: int | None  # None: the file does not say which channels it has
    frame_bytes: int
    data_offset: int
    frame_count: int
    header_codec: str | None = None  # FFmpeg's name for the samples the header describes
    big_endian: bool = False  # RIFX
    fact_frames: int | None = None  # length of the recording kept in the "fact" chunk, if any

    @property
    def is_linear(self) -> bool:
        """True when the bytes of the file are the samples themselves."""
        return self.sample_format is not None

    def has_same_sample_layout_as(self, other: WavSamples) -> bool:
        """True when equal sound must be equal bytes in both files."""
        return (
            self.is_linear
            and self.sample_format == other.sample_format
            and self.channels == other.channels
            and self.sample_rate == other.sample_rate
            and self.bits == other.bits
            and (
                self.channel_mask == other.channel_mask
                or self.channel_mask is None
                or other.channel_mask is None
            )
        )

    def is_silence(self, frames: bytes) -> bool:
        """True when ``frames`` of this file hold nothing but silence.

        Samples of one byte are unsigned, so their silence is the middle value 0x80.
        All larger samples are signed or float, where silence is zero bytes.
        """
        silence = 0x80 if (self.bits + 7) // 8 == 1 else 0
        return frames.count(silence) == len(frames)

    def to_little_endian(self, data: bytes) -> bytes:
        """Whole frames as they are stored in this file, with their samples in little endian."""
        if not self.big_endian:
            return data
        size = (self.bits + 7) // 8
        if size == 1:
            return data
        swapped = bytearray(len(data))
        for i in range(size):
            swapped[i::size] = data[size - 1 - i :: size]
        return bytes(swapped)

    def read_frames(self, first_frame: int, count: int) -> bytes:
        """Reads exactly ``count`` frames starting at ``first_frame``."""
        if not self.is_linear:
            raise WavReadError(f"'{self.path.name}': the data is compressed, it has no samples to read")
        wanted = count * self.frame_bytes
        try:
            with open(self.path, "rb") as f:
                f.seek(self.data_offset + first_frame * self.frame_bytes)
                data = f.read(wanted)
        except OSError as e:
            raise WavReadError(f"'{self.path.name}': {e}") from e
        if len(data) != wanted:
            raise WavReadError(f"'{self.path.name}': expected {wanted} bytes of samples, got {len(data)}")
        return self.to_little_endian(data)


def frames_are_equal(a: WavSamples, a_first: int, b: WavSamples, b_first: int, count: int) -> bool:
    """Compares ``count`` frames of two files, reading them piece by piece.

    Both files must have the same layout (``has_same_sample_layout_as``).  Raises
    WavReadError when the frames cannot be read.
    """
    if not a.is_linear or not b.is_linear:
        raise WavReadError(f"'{a.path.name}', '{b.path.name}': compressed data has no samples to compare")
    remaining = count * a.frame_bytes
    whole_frames_chunk = _COMPARE_CHUNK_BYTES - _COMPARE_CHUNK_BYTES % a.frame_bytes
    try:
        with open(a.path, "rb") as fa, open(b.path, "rb") as fb:
            fa.seek(a.data_offset + a_first * a.frame_bytes)
            fb.seek(b.data_offset + b_first * b.frame_bytes)
            while remaining > 0:
                raise_if_cancelled()
                size = min(remaining, whole_frames_chunk)
                chunk_a = fa.read(size)
                chunk_b = fb.read(size)
                if len(chunk_a) != size or len(chunk_b) != size:
                    raise WavReadError(f"'{a.path.name}', '{b.path.name}': fewer samples than the header says")
                if a.to_little_endian(chunk_a) != b.to_little_endian(chunk_b):
                    return False
                remaining -= size
    except OSError as e:
        raise WavReadError(f"'{a.path.name}', '{b.path.name}': {e}") from e
    return True


def open_wav_samples(path: Path) -> WavSamples:
    """Reads the header of a WAV file.  Raises WavReadError when it cannot be understood."""
    path = Path(path)
    try:
        with open(path, "rb") as f:
            return _parse(path, f)
    except OSError as e:
        raise WavReadError(f"'{path.name}': {e}") from e


def _parse(path: Path, f) -> WavSamples:
    def broken(reason: str) -> WavReadError:
        return WavReadError(f"'{path.name}': {reason}")

    header = f.read(12)
    if len(header) < 12 or header[:4] not in (b"RIFF", b"RF64", b"BW64", b"RIFX") or header[8:12] != b"WAVE":
        raise broken("not a RIFF/RF64 WAVE file")
    big_endian = header[:4] == b"RIFX"
    order = "big" if big_endian else "little"
    file_size = f.seek(0, 2)

    fmt: bytes | None = None
    ds64_data_size: int | None = None
    fact_frames: int | None = None
    pos = 12
    while True:
        f.seek(pos)
        chunk_head = f.read(8)
        if len(chunk_head) < 8:
            raise broken("no data chunk")
        chunk_id = chunk_head[:4]
        size = int.from_bytes(chunk_head[4:], order)
        if chunk_id == b"data":
            break
        if chunk_id == b"fmt ":
            fmt = f.read(min(size, _FMT_MAX_READ))
        elif chunk_id == b"fact" and size >= 4:
            fact_frames = int.from_bytes(f.read(4), order) or None
        elif chunk_id == b"ds64":
            ds64 = f.read(24)
            if len(ds64) < 24:
                raise broken("ds64 chunk is too short")
            ds64_data_size = int.from_bytes(ds64[8:16], "little")
        pos += 8 + size + (size & 1)

    if fmt is None:
        raise broken("no fmt chunk in front of the data")
    if len(fmt) < _FMT_BASE_SIZE:
        raise broken("fmt chunk is too short")

    tag = int.from_bytes(fmt[0:2], order)
    channels = int.from_bytes(fmt[2:4], order)
    sample_rate = int.from_bytes(fmt[4:8], order)
    block_align = int.from_bytes(fmt[12:14], order)
    bits = int.from_bytes(fmt[14:16], order)
    channel_mask = _IMPLIED_CHANNEL_MASK.get(channels)

    if tag == _TAG_EXTENSIBLE:
        if len(fmt) < _FMT_EXTENSIBLE_SIZE:
            raise broken("fmt chunk is too short for WAVE_FORMAT_EXTENSIBLE")
        channel_mask = int.from_bytes(fmt[20:24], "little") or None
        subformat = fmt[24:40]
        tag = int.from_bytes(subformat[:2], "little") if subformat[2:] == bytes(2) + _SUBFORMAT_TAIL else None

    sample_format = {_TAG_PCM: "pcm", _TAG_FLOAT: "float"}.get(tag)

    data_offset = pos + 8
    frame_bytes = 0
    frame_count = 0
    if sample_format is not None:
        frame_bytes = channels * ((bits + 7) // 8)
        if frame_bytes == 0 or block_align != frame_bytes:
            raise broken(f"block align {block_align} does not match {channels} channels of {bits} bit")
        data_left = max(0, file_size - data_offset)
        if size == _SIZE_IN_DS64_OR_UNKNOWN:
            # RF64 keeps the real size in ds64.  Without it the size is simply unknown (a WAV
            # streamed to a pipe, or over 4 GiB): FFmpeg reads to the end of the file.
            size = ds64_data_size if ds64_data_size is not None else data_left
        # A WAV streamed to a pipe or cut short claims more than the file holds.
        frame_count = min(size, data_left) // frame_bytes

    header_codec = _codec_of_header(sample_format, (bits + 7) // 8 * 8, big_endian)

    return WavSamples(
        path=path,
        sample_format=sample_format,
        channels=channels,
        sample_rate=sample_rate,
        bits=bits,
        channel_mask=channel_mask,
        frame_bytes=frame_bytes,
        data_offset=data_offset,
        frame_count=frame_count,
        header_codec=header_codec,
        big_endian=big_endian,
        fact_frames=fact_frames,
    )


def _codec_of_header(sample_format: str | None, stored_bits: int, big_endian: bool) -> str | None:
    if stored_bits == 8 and sample_format == "pcm":
        return "pcm_u8"
    letter = {"pcm": "s", "float": "f"}.get(sample_format or "")
    if letter is None or stored_bits not in (16, 24, 32, 64) or (letter == "f" and stored_bits < 32):
        return None
    return f"pcm_{letter}{stored_bits}{'be' if big_endian else 'le'}"
