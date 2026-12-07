"""Compares the content of a result with its sources where an exact comparison exists.

Three kinds of result:
- lossless result of lossless sources (FLAC, ALAC, WavPack, PCM, also floating point): the
  decoded samples are compared, bit by bit;
- stream copy of anything else (MP3, AAC, Opus, ...): the packets of the sources are the
  packets of the result, byte by byte;
- a conversion with loss: the sound is a new one, nothing can be compared exactly.

A comparison that cannot be made is not a verdict on the file: the result then keeps the
level of the checks that did run, and the reason goes to the log.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import math
from pathlib import Path
import shutil
import subprocess
from typing import Callable, Sequence

from stitchcut.core.audio_metadata import find_ffprobe_executable, stores_float_samples
from stitchcut.core.models import AudioStreamInfo, MediaMetadata
from stitchcut.core.process_utils import popen_process, run_process
from stitchcut.core.wav_samples import WavReadError, open_wav_samples

logger = logging.getLogger(__name__)

_READ_BYTES = 1024 * 1024
_MAX_COMPARED_BITS = 32  # integers; floats of 32 and 64 bits are compared as they are
_PROBE_TIMEOUT_SEC = 600
_START_ROUNDING = 0.001  # samples: a start exactly between two samples may fall on either
_START_TOLERANCE_SEC = 0.001  # packet times are rounded (ASF: whole milliseconds)


@dataclass(frozen=True)
class ContentResult:
    """``different``: name of the source whose content is not where it should be."""

    different: str | None = None
    every_source_compared: bool = False


NOT_COMPARED = ContentResult()


def _is_exactly_decoded(audio: AudioStreamInfo | None) -> bool:
    """True when decoding gives the very samples of the source: integers, or floats bit by bit."""
    if audio is None:
        return False
    codec = (audio.codec_name or "").lower()
    return codec in ("flac", "alac", "wavpack") or codec.startswith("pcm_")


def is_exactly_decoded(audio: AudioStreamInfo | None) -> bool:
    return _is_exactly_decoded(audio)


def _bits(audio: AudioStreamInfo) -> int:
    return audio.bit_depth or 16


def _comparable_bits(audio: AudioStreamInfo) -> bool:
    return _bits(audio) <= (64 if stores_float_samples(audio) else _MAX_COMPARED_BITS)


def _keeps_samples(source: AudioStreamInfo, result: AudioStreamInfo) -> bool:
    """True when the samples of ``source`` must appear unchanged in ``result``.

    Floats only in floats: an integer stored as a float (or the other way round) is a
    conversion, compared by its length only.
    """
    return (
        _is_exactly_decoded(source)
        and stores_float_samples(source) == stores_float_samples(result)
        and source.sample_rate == result.sample_rate
        and source.channels == result.channels
        and (not source.channel_layout or not result.channel_layout or source.channel_layout == result.channel_layout)
        and _bits(source) <= _bits(result)
        and _comparable_bits(result)
    )


def _sample_format(result: AudioStreamInfo) -> tuple[str, str, int]:
    """(FFmpeg format, codec, bytes) every file of one comparison is decoded to: 32-bit integers,
    or the floats of the result (a float of 32 bits holds every float the sources may have)."""
    if not stores_float_samples(result):
        return "s32le", "pcm_s32le", 4
    if _bits(result) > 32:
        return "f64le", "pcm_f64le", 8
    return "f32le", "pcm_f32le", 4


class _Decoder:
    """A running FFmpeg that hands over the samples of the first audio stream."""

    def __init__(self, ffmpeg_bin: str, meta: MediaMetadata, sample_format: tuple[str, str, int]) -> None:
        audio = meta.primary_audio
        override = ["-c:a", audio.decoder_override] if audio and audio.decoder_override else []
        self._start(ffmpeg_bin, override, meta.path, sample_format)

    def _start(self, ffmpeg_bin: str, input_args: list[str], path: Path, sample_format: tuple[str, str, int]) -> None:
        fmt, codec, _ = sample_format
        self._process = popen_process(
            [ffmpeg_bin, "-v", "error", *input_args, "-i", str(path), "-map", "0:a:0",
             "-f", fmt, "-c:a", codec, "-"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )

    def read(self, size: int) -> bytes:
        """Exactly ``size`` bytes; fewer only at the end of the stream."""
        return self._process.stdout.read(size)

    def close(self) -> None:
        self._process.stdout.close()
        self._process.kill()
        self._process.wait()


class _WavFrom(_Decoder):
    """The samples of a WAV file from ``first_frame`` on, without reading what is before them.

    The place of the frame is counted here from the header, and FFmpeg gets the file as raw
    samples from that byte on: its own seek, which made the cut, has no part in the check.
    """

    def __init__(
        self, ffmpeg_bin: str, meta: MediaMetadata, sample_format: tuple[str, str, int], first_frame: int
    ) -> None:
        """Raises WavReadError when the place of the frame is not certain."""
        wav = open_wav_samples(meta.path)
        audio = meta.primary_audio
        if (
            audio is None or audio.decoder_override or wav.header_codec is None or wav.header_codec != audio.codec_name
            or (wav.channels, wav.sample_rate) != (audio.channels, audio.sample_rate)
            or first_frame >= wav.frame_count
        ):
            raise WavReadError(f"'{meta.path.name}': the place of sample {first_frame} is not certain")
        # Chunks after the samples (tags) are not sound.
        self._left = (wav.frame_count - first_frame) * wav.channels * sample_format[2]
        skipped = wav.data_offset + first_frame * wav.frame_bytes
        self._start(
            ffmpeg_bin,
            ["-skip_initial_bytes", str(skipped), "-f", wav.header_codec.removeprefix("pcm_"),
             "-ar", str(wav.sample_rate), "-ac", str(wav.channels)],
            meta.path, sample_format,
        )

    def read(self, size: int) -> bytes:
        data = super().read(min(size, self._left))
        self._left -= len(data)
        return data


class _InSilence:
    """The samples of a film as a cut of it holds them: silence, the sound, silence without end.

    The length of a cut is checked on its own; here the silence only has to be where it is.
    """

    def __init__(self, decoder: _Decoder, lead_bytes: int) -> None:
        self._decoder = decoder
        self._lead = lead_bytes

    def read(self, size: int) -> bytes:
        silence = min(size, self._lead)
        self._lead -= silence
        data = bytes(silence) + self._decoder.read(size - silence)
        return data + bytes(size - len(data))

    def close(self) -> None:
        self._decoder.close()


def _ffmpeg_path(ffmpeg_bin: str | None) -> str | None:
    return ffmpeg_bin or shutil.which("ffmpeg")


def compare_merged_samples(
    output: MediaMetadata, sources: Sequence[MediaMetadata], ffmpeg_bin: str | None = None
) -> ContentResult:
    """Walks through a lossless result, each source at its place.

    A source converted on its way in has no samples to compare; its place is still known when
    its sample rate stays.  After a source of unknown length the walk ends here.
    """
    result_audio = output.primary_audio
    ffmpeg = _ffmpeg_path(ffmpeg_bin)
    if ffmpeg is None or not _is_exactly_decoded(result_audio) or not _comparable_bits(result_audio):
        return NOT_COMPARED

    sample_format = _sample_format(result_audio)
    frame_bytes = result_audio.channels * sample_format[2]
    every_source = True
    try:
        decoder = _Decoder(ffmpeg, output, sample_format)
    except OSError as e:
        logger.warning("Could not start FFmpeg to compare '%s': %s", output.path.name, e)
        return NOT_COMPARED
    try:
        for source in sources:
            audio = source.primary_audio
            if audio is not None and _keeps_samples(audio, result_audio):
                if not _same_stream(ffmpeg, source, decoder, sample_format):
                    return ContentResult(different=source.path.name)
            elif audio is not None and audio.sample_rate == result_audio.sample_rate and _has_exact_length(audio):
                every_source = False
                left = audio.calculate_samples(audio.sample_rate) * frame_bytes
                while left > 0:
                    skipped = decoder.read(min(left, _READ_BYTES))
                    if not skipped:
                        return ContentResult(different=source.path.name)
                    left -= len(skipped)
            else:
                return ContentResult(every_source_compared=False)
        if every_source and decoder.read(frame_bytes):
            return ContentResult(different=sources[-1].path.name)
        return ContentResult(every_source_compared=every_source)
    except OSError as e:
        logger.warning("Comparing the samples of '%s' failed: %s", output.path.name, e)
        return NOT_COMPARED
    finally:
        decoder.close()


def _has_exact_length(audio: AudioStreamInfo) -> bool:
    codec = (audio.codec_name or "").lower()
    return codec in ("flac", "alac") or codec.startswith("pcm_")


def _same_stream(ffmpeg: str, source: MediaMetadata, result: _Decoder, sample_format: tuple[str, str, int]) -> bool:
    """Compares a whole source with the next samples of the result."""
    decoder = _Decoder(ffmpeg, source, sample_format)
    try:
        while True:
            chunk = decoder.read(_READ_BYTES)
            if not chunk:
                return True
            if result.read(len(chunk)) != chunk:
                return False
    finally:
        decoder.close()


def compare_cut_samples(
    output: MediaMetadata, source: MediaMetadata, start_seconds: float, ffmpeg_bin: str | None = None
) -> ContentResult:
    """A lossless cut must be the samples of the source from its first sample on."""
    result_audio = output.primary_audio
    source_audio = source.primary_audio
    ffmpeg = _ffmpeg_path(ffmpeg_bin)
    if ffmpeg is None or result_audio is None or source_audio is None or not _keeps_samples(source_audio, result_audio):
        return NOT_COMPARED

    sample_format = _sample_format(result_audio)
    frame_bytes = result_audio.channels * sample_format[2]
    # The command line gives FFmpeg the start with six decimals.  FFmpeg seeks a film on its own
    # clock, so in a film whose sound starts late the cut begins that much earlier in the sound.
    delay = source.sound_delay
    position = (round(start_seconds, 6) - delay) * source_audio.sample_rate
    # The start of a late sound is a rounded time (ffprobe: microseconds, Matroska: milliseconds)
    # and FFmpeg rounds it to a sample on its own: measured with FFmpeg 9.0.2, a Matroska film
    # whose sound starts 6 ms late is cut one sample before the nearest one.
    rounding = _START_ROUNDING + (1.0 if delay else 0.0)
    # A cut of a film keeps the time of the film: silence where the film has no sound, before
    # its sound and after it (``ffmpeg_builder.film_silence``).  The source is read so.
    lead = max(0, math.ceil(rounding - position)) if source.has_video else 0
    position += lead
    lowest = max(0, round(position - rounding))
    first_frames = range(lowest, max(lowest, round(position + rounding)) + 1)
    offsets = {(frame - lowest) * frame_bytes for frame in first_frames}

    if lowest > 0 and not source.has_video:
        try:
            wav = _WavFrom(ffmpeg, source, sample_format, lowest)
            if _cut_is_in(wav, lambda: _Decoder(ffmpeg, output, sample_format), 0, offsets):
                return ContentResult(every_source_compared=True)
            logger.info("'%s' is not at its place in the WAV file; reading the source from its start", output.path.name)
        except (OSError, WavReadError) as e:
            logger.debug("The source of '%s' is read from its start: %s", output.path.name, e)
    try:
        src: _Decoder | _InSilence = _Decoder(ffmpeg, source, sample_format)
        if source.has_video:
            src = _InSilence(src, lead * frame_bytes)
        if _cut_is_in(src, lambda: _Decoder(ffmpeg, output, sample_format), lowest * frame_bytes, offsets):
            return ContentResult(every_source_compared=True)
        return ContentResult(different=source.path.name)
    except OSError as e:
        logger.warning("Comparing the samples of '%s' failed: %s", output.path.name, e)
        return NOT_COMPARED


def _cut_is_in(
    src: _Decoder | _InSilence, open_result: Callable[[], _Decoder], skip: int, offsets: set[int]
) -> bool:
    """True when all of the result follows in ``src`` at one of ``offsets`` after ``skip`` bytes.

    Closes both.
    """
    margin = max(offsets)
    out = None
    try:
        out = open_result()
        while skip > 0:
            skipped = src.read(min(skip, _READ_BYTES))
            if not skipped:
                return False
            skip -= len(skipped)
        window = b""
        while True:
            chunk = out.read(_READ_BYTES)
            if not chunk:
                return True
            window += src.read(len(chunk) + margin - len(window))
            offsets = {o for o in offsets if window[o : o + len(chunk)] == chunk}
            if not offsets:
                return False
            window = window[len(chunk) :]
    finally:
        if out is not None:
            out.close()
        src.close()


def packet_hashes(path: Path) -> list[str] | None:
    """MD5 of every packet of the first audio stream, or None when they cannot be read."""
    try:
        res = run_process(
            [find_ffprobe_executable(), "-v", "error", "-select_streams", "a:0", "-show_data_hash", "MD5",
             "-show_entries", "packet=data_hash", "-of", "csv=p=0", str(path)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", errors="replace", check=False, timeout=_PROBE_TIMEOUT_SEC,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.warning("Could not read the packets of '%s': %s", Path(path).name, e)
        return None
    if res.returncode != 0:
        logger.warning("Could not read the packets of '%s': %s", Path(path).name, res.stderr.strip())
        return None
    return [line.split(",")[0].strip() for line in res.stdout.splitlines() if line.strip()]


def compare_merged_packets(output_path: Path, source_paths: Sequence[Path]) -> ContentResult:
    """The result of a stream copy holds the packets of each source, in order."""
    result = packet_hashes(output_path)
    if not result:
        return NOT_COMPARED
    position = 0
    for path in source_paths:
        packets = packet_hashes(path)
        if not packets:
            return NOT_COMPARED
        if result[position : position + len(packets)] != packets:
            return ContentResult(different=Path(path).name)
        position += len(packets)
    if position != len(result):
        return ContentResult(different=Path(source_paths[-1]).name)
    return ContentResult(every_source_compared=True)


def _packets_with_times(path: Path) -> list[tuple[str, float, float]] | None:
    """(MD5, start, length in seconds) of every packet of the first audio stream; None when unreadable."""
    try:
        res = run_process(
            [find_ffprobe_executable(), "-v", "error", "-select_streams", "a:0", "-show_data_hash", "MD5",
             "-show_entries", "packet=pts_time,duration_time,data_hash", "-of", "compact=p=0", str(path)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", errors="replace", check=False, timeout=_PROBE_TIMEOUT_SEC,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.warning("Could not read the packets of '%s': %s", Path(path).name, e)
        return None
    if res.returncode != 0:
        logger.warning("Could not read the packets of '%s': %s", Path(path).name, res.stderr.strip())
        return None
    packets: list[tuple[str, float, float]] = []
    for line in res.stdout.splitlines():
        fields = dict(part.split("=", 1) for part in line.strip().split("|") if "=" in part)
        if "data_hash" not in fields:
            continue
        try:
            start = float(fields.get("pts_time", "0"))
            length = float(fields.get("duration_time", "0"))
        except ValueError:  # "N/A": a packet without a time is not before the start
            start, length = 0.0, 0.0
        packets.append((fields["data_hash"].strip(), start, length))
    return packets


def compare_cut_packets(
    output_path: Path, source_path: Path, start_seconds: float | None = None, lead_seconds: float = 0.0
) -> ContentResult:
    """A stream-copied cut is an unbroken run of the packets of its source, starting at the range.

    With ``start_seconds``, the first packet of the cut must be the one the range begins in: it
    may start before the range by at most its own length (one frame).  A copy that kept the
    packets FFmpeg read from its seek point holds sound from before the range, also when the
    container hides it from the length (Ogg with negative times, ASF shifted to zero), and every
    program based on FFmpeg plays it.  ``lead_seconds``: how far the packet times of the source
    run ahead of its sound (the encoder delay of a WMA made by FFmpeg); 0 for every other file.
    """
    packets = _packets_with_times(output_path)
    source = _packets_with_times(source_path)
    if not packets or not source:
        return NOT_COMPARED
    result = "|" + "|".join(digest for digest, _, _ in packets) + "|"
    joined = "|" + "|".join(digest for digest, _, _ in source) + "|"
    # Every hash has the same length, so a match of the joined text starts at a packet.
    at = joined.find(result)
    if at < 0:
        return ContentResult(different=Path(source_path).name)
    if start_seconds is not None:
        # A steady sound has many equal packets, so the run may match in several places: one of
        # them has to be where the range begins.
        step = len(packets[0][0]) + 1
        nearest = None
        while at >= 0:
            _, first_start, first_length = source[at // step]
            if start_seconds - first_start <= first_length + lead_seconds + _START_TOLERANCE_SEC:
                return ContentResult(every_source_compared=True)
            nearest = start_seconds - first_start
            at = joined.find(result, at + step)
        logger.error(
            "Cut '%s' begins %.3f s before its range in '%s' (more than its first packet)",
            Path(output_path).name, nearest, Path(source_path).name,
        )
        return ContentResult(different=Path(source_path).name)
    return ContentResult(every_source_compared=True)
