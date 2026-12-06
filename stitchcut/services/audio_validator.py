"""Post-processing media validation service for StitchCut.

Verifies:
- File existence and non-zero byte size.
- Decodability and structural integrity via ffprobe.
- Accurate total duration (specifically ensuring merged FLAC headers reflect the full duration).
- Sample accuracy (duration_ts) on WAV PCM merges: requires exact 0-sample tolerance.
- ADPCM is counted by what its decoder returns, so the same exact check applies to it.
- Every input of a merged PCM WAV against its place in the result (all WAV header kinds).
- Other lossless results by their decoded samples, stream copies by their packets, also for
  cuts (see content_check).  A conversion with loss makes a new sound: only its length is known.
- Narrow exception handling: never masks programming errors as ffprobe failures.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
import logging
from pathlib import Path
from typing import Sequence

from stitchcut.core.audio_metadata import FFprobeNotFoundError, count_decoded_samples, probe_media_file
from stitchcut.core.models import AudioStreamInfo, MediaMetadata, ffmpeg_wma_delay, is_block_coded, is_lossy_codec
from stitchcut.services.content_check import (
    ContentResult,
    compare_cut_packets,
    compare_cut_samples,
    compare_merged_packets,
    compare_merged_samples,
    is_exactly_decoded,
)
from stitchcut.core.wav_samples import WavReadError, WavSamples, frames_are_equal, open_wav_samples

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ValidationResult:
    """Result of post-processing file validation."""
    is_valid: bool
    duration: float = 0.0
    size_bytes: int = 0
    sample_count: int | None = None
    error_message: str | None = None
    user_message: str | None = None
    verification_level: str | None = None


# Merge duration tolerance (seconds).
# Every input adds its own small, legitimate deviation at the joint:
# - lossy codecs (MP3, AAC, Opus, ...) work in frames of ~1024-1152 samples plus encoder
#   priming/padding, so a decoded file can be up to ~2 frames longer or shorter
#   (~50 ms at 44.1 kHz);
# - lossless/PCM inputs only lose at most a sample or two when resampled.
_MERGE_BASE_TOLERANCE_SEC = 0.05
_MERGE_PER_LOSSY_INPUT_SEC = 0.06
_MERGE_PER_LOSSLESS_INPUT_SEC = 0.005
# A cut may differ from its range by this much; a lossy source by two of its frames, if longer.
_CUT_TOLERANCE_SEC = 0.35
# Cuts shorter than this are decoded once more to see that they give sound (validate_cut_length).
_EMPTY_CUT_CHECK_SEC = 1.0


def codec_frame_samples(codec_name: str | None, sample_rate: int) -> int:
    """Samples in one frame of a lossy codec, as FFmpeg codes it (0 when not known).

    A lossy file is as exact as its frame: the encoder fills the last one and its decoder may
    leave out the first.  At 44.1 kHz a frame is 20-50 ms, at low rates much more: AAC at
    8 kHz 128 ms, WMA at 4 kHz 128 ms (it has 512-sample frames up to 16 kHz).
    """
    codec = (codec_name or "").lower()
    if codec == "aac":
        return 1024
    if codec == "mp3":
        return 1152 if sample_rate >= 32000 else 576
    if codec == "mp2":
        return 1152
    if codec == "mp1":
        return 384
    if codec in ("wmav1", "wmav2", "wma"):
        # as FFmpeg's ff_wma_get_frame_len_bits
        if sample_rate <= 16000:
            return 512
        if sample_rate <= 22050 or (codec == "wmav1" and sample_rate <= 32000):
            return 1024
        return 2048
    if codec in ("ac3", "eac3"):
        return 1536
    if codec in ("vorbis", "ogg"):
        return 2048  # the long block of libvorbis
    if codec == "opus":
        return 960
    if codec == "dts":
        return 512
    return 0


def _frame_seconds(audio: AudioStreamInfo | None) -> float:
    if audio is None or audio.sample_rate <= 0:
        return 0.0
    return codec_frame_samples(audio.codec_name, audio.sample_rate) / audio.sample_rate


def _decoder_shortfall(audio: AudioStreamInfo) -> float:
    """Seconds a lossy file decodes shorter than its header says: one frame for WMA (and ASF's
    rounding to milliseconds), nothing worth counting for the others."""
    if (audio.codec_name or "").lower() in ("wmav1", "wmav2"):
        return _frame_seconds(audio) + 0.001
    return 0.0


def _encoder_padding(meta: MediaMetadata) -> tuple[float, float]:
    """(least, most) seconds a freshly encoded result is longer than its sound, by its container.

    Most containers say where the sound ends (MP4 edit list, Ogg granule, LAME header), so the
    filled end of the last frame is not counted.  Three have no such place and keep it, and
    raw ADTS AAC also keeps the encoder delay of 1024 samples; ASF (WMA) counts in whole
    milliseconds.  Measured on FFmpeg's encoders: AAC 1024-2047 samples longer, WMA up to a
    frame less one sample, AC-3 and E-AC-3 up to 1535 samples.
    """
    audio = meta.primary_audio
    if audio is None or audio.sample_rate <= 0:
        return 0.0, 0.0
    codec = (audio.codec_name or "").lower()
    containers = set(meta.format_name.split(","))
    rate = audio.sample_rate
    frame = codec_frame_samples(codec, rate)
    if codec == "aac" and "aac" in containers:
        return 1024 / rate, (1024 + frame - 1) / rate
    if codec in ("wmav1", "wmav2") and "asf" in containers:
        return 0.0, (frame - 1) / rate + 0.001
    if codec in ("ac3", "eac3") and containers & {"ac3", "eac3"}:
        return 0.0, (frame - 1) / rate
    return 0.0, 0.0


def cut_duration_tolerance(source: MediaMetadata | None) -> float:
    """Allowed |measured - expected| for a cut: 0.35 s, or two frames of a lossy source.

    A copy starts and ends on whole packets, a frame too early at the start and a frame too
    late at the end; a WMA decoded from the middle is also a frame short.  Measured at 1 kHz:
    copy of 1-3.5 s +0.57 s, converted -0.54 s (WMA frame 0.512 s).  At usual rates two
    frames are less than 0.35 s, so nothing changes there.
    """
    audio = source.primary_audio if source is not None else None
    if audio is None or not is_lossy_codec(audio.codec_name):
        return _CUT_TOLERANCE_SEC
    return max(_CUT_TOLERANCE_SEC, 2 * _frame_seconds(audio))

# How many frames at each end of a merged WAV are looked at first, for a clearer message.
_CONTENT_CHECK_FRAMES = 200

_LEVEL_EXACT_SAMPLES = "weryfikacja: dokładna (0 próbek) / 0.0 ms"
_LEVEL_SAMPLE_COUNT = "weryfikacja: liczba próbek, różnica 0 próbek"
_LEVEL_SAME_PACKETS = "weryfikacja: te same pakiety dźwięku"


_FIXED_FRAME_CODECS = ("gsm",)


def _probe_with_decoded_length(path: Path, without_padding: bool = False) -> MediaMetadata:
    """``probe_media_file``, with a block-coded stream as long as its decoder makes it.

    ADPCM, GSM and G.723.1 are stored in blocks or frames of fixed size.  The header keeps
    the real length of the recording, but the decoder returns every block whole, also the
    unused end of the last one.  No header says how much it will be, so the samples are
    counted by decoding.  ``without_padding``: only the real recording is in the result (a
    merge to PCM drops the rest), and never more than decoding gives.  Other codecs are not
    touched.
    """
    meta = probe_media_file(path)
    audio = meta.primary_audio
    codec = audio.codec_name or "" if audio else ""
    if audio is None or audio.sample_rate <= 0 or not (is_block_coded(codec) or codec in _FIXED_FRAME_CODECS):
        return meta
    samples = count_decoded_samples(path)
    recording = audio.calculate_samples(audio.sample_rate)
    if without_padding and 0 < recording < samples:
        samples = recording
    decoded = dataclasses.replace(
        audio,
        duration=samples / audio.sample_rate,
        duration_ts=samples,
        time_base=f"1/{audio.sample_rate}",
    )
    return dataclasses.replace(meta, audio_streams=(decoded, *meta.audio_streams[1:]))


def audio_stream_duration(meta: MediaMetadata) -> float:
    """Duration of the first audio stream in seconds (container duration if no audio).

    The container duration of a video file follows its longest stream (often the
    video), so it is not what an audio-only merge result should be compared against.
    """
    a = meta.primary_audio
    if a is not None:
        if a.duration is not None and a.duration > 0:
            return a.duration
        if a.duration_ts and a.time_base and "/" in a.time_base:
            try:
                num_s, den_s = a.time_base.split("/", 1)
                return a.duration_ts * int(num_s) / int(den_s)
            except (ValueError, ZeroDivisionError):
                pass
    return meta.duration


def merge_duration_tolerance(input_metas: Sequence[MediaMetadata]) -> float:
    """Allowed |measured - expected| for a merge, growing with file count and codec.

    A lossy input counts 60 ms, and WMA one frame more: its decoder returns exactly one frame
    less than the header says (measured 1-48 kHz), 128 ms at 4 kHz, where frames have 512
    samples.  AAC, MP3 and AC-3 decode to their header's length, Vorbis and Opus within 20 ms.
    """
    tol = _MERGE_BASE_TOLERANCE_SEC
    for m in input_metas:
        audio = m.primary_audio
        if audio is not None and is_lossy_codec(audio.codec_name):
            tol += _MERGE_PER_LOSSY_INPUT_SEC + _decoder_shortfall(audio)
        else:
            tol += _MERGE_PER_LOSSLESS_INPUT_SEC
    return tol


def validate_output_file(
    output_path: Path,
    expected_duration: float | None = None,
    tolerance_sec: float = _CUT_TOLERANCE_SEC,
    language: str | None = None,
    measure_audio_stream: bool = False,
    stream_copied: bool = True,
) -> ValidationResult:
    """Validates that a generated output file exists, is readable, and matches expected duration.

    Args:
        output_path: Path to the created file.
        expected_duration: Optional expected duration in seconds.
        tolerance_sec: Allowed deviation in seconds.
        language: Language code ('en' or 'pl') for user-facing error messages.
            Defaults to current application language.
        measure_audio_stream: Compare the first audio stream's duration instead of
            the container duration.
        stream_copied: False when the result was encoded here: then the part of the last
            frame its container keeps (raw AAC, WMA, AC-3) is expected on top, see
            ``_encoder_padding``.

    Returns:
        ValidationResult indicating success or failure with descriptive reason.
    """
    if language is None:
        from stitchcut.i18n.catalog import get_application_language
        language = get_application_language()
    is_pl = (language == "pl")

    path_obj = Path(output_path)
    if not path_obj.exists():
        err = f"Output file does not exist: {path_obj}"
        logger.error(err)
        return ValidationResult(
            is_valid=False,
            error_message=err,
            user_message="Plik wynikowy nie istnieje na dysku." if is_pl else "Output file does not exist on disk.",
        )

    try:
        size = path_obj.stat().st_size
    except OSError as e:
        err = f"Failed to inspect output file stats: {e}"
        logger.error(err)
        return ValidationResult(
            is_valid=False,
            error_message=err,
            user_message="Nie udało się odczytać informacji o pliku wynikowym." if is_pl else "Failed to read output file information.",
        )

    if size == 0:
        err = f"Output file is empty (0 bytes): {path_obj}"
        logger.error(err)
        return ValidationResult(
            is_valid=False,
            error_message=err,
            user_message="Plik wynikowy jest pusty (0 bajtów)." if is_pl else "Output file is empty (0 bytes).",
        )

    try:
        meta = _probe_with_decoded_length(path_obj) if measure_audio_stream else probe_media_file(path_obj)
    except FFprobeNotFoundError:
        raise  # a missing tool says nothing about the file
    except (RuntimeError, FileNotFoundError, OSError, ValueError) as e:
        err = f"ffprobe integrity check failed on '{path_obj.name}': {e}"
        logger.error(err)
        return ValidationResult(
            is_valid=False,
            size_bytes=size,
            error_message=err,
            user_message="Plik wynikowy jest uszkodzony lub nie można go odtworzyć." if is_pl else "Output file is corrupted or cannot be played.",
        )

    dur = audio_stream_duration(meta) if measure_audio_stream else meta.duration
    sample_count: int | None = None
    if meta.primary_audio and meta.primary_audio.duration_ts:
        sample_count = meta.primary_audio.duration_ts

    if expected_duration is not None and expected_duration > 0.0:
        least, most = (0.0, 0.0) if stream_copied else _encoder_padding(meta)
        diff = abs(dur - expected_duration)
        if not (expected_duration + least - tolerance_sec <= dur <= expected_duration + most + tolerance_sec):
            padding = f", the encoder's last frame adds {least:.3f}-{most:.3f}s" if most else ""
            err = (
                f"Duration mismatch in output '{path_obj.name}': "
                f"measured {dur:.3f}s, expected {expected_duration:.3f}s (delta: {diff:.3f}s > {tolerance_sec:.3f}s{padding})"
            )
            logger.error(err)
            return ValidationResult(
                is_valid=False,
                duration=dur,
                size_bytes=size,
                sample_count=sample_count,
                error_message=err,
                user_message=(
                    f"Czas trwania pliku wynikowego różni się od oczekiwanego o {diff:.2f} s. Wynik nie przeszedł weryfikacji, szczegóły w logu."
                    if is_pl
                    else f"Output file duration differs from expected by {diff:.2f} s. Validation failed, details in log."
                ),
            )

    return ValidationResult(
        is_valid=True,
        duration=dur,
        size_bytes=size,
        sample_count=sample_count,
    )


def cut_tolerance_for_source(source_path: Path) -> float:
    """``cut_duration_tolerance`` of the file a cut was made from (the default if unreadable)."""
    try:
        source = probe_media_file(source_path)
    except FFprobeNotFoundError:
        raise  # a missing tool says nothing about the file
    except (RuntimeError, FileNotFoundError, OSError, ValueError) as e:
        logger.warning("Source '%s' not probed for the cut tolerance: %s", Path(source_path).name, e)
        source = None
    return cut_duration_tolerance(source)


def validate_cut_length(
    output_path: Path,
    source_path: Path,
    expected_duration: float | None = None,
    language: str | None = None,
) -> ValidationResult:
    """``validate_output_file`` for a cut, with the tolerance its source's codec needs.

    A short cut must also give sound when decoded: a copy of a range inside one packet can keep
    just that packet, marked to be skipped whole, and its header length passes the tolerance
    (measured: AAC, Vorbis and ALAC copies of 9 samples gave 0 samples).
    """
    base = validate_output_file(
        output_path, expected_duration=expected_duration,
        tolerance_sec=cut_tolerance_for_source(source_path), language=language,
    )
    if expected_duration is None or not 0.0 < expected_duration < _EMPTY_CUT_CHECK_SEC:
        return base
    if not base.is_valid:
        # A copy of fewer samples than one frame of a lossy codec (e.g. 9 samples of OGG, Opus or
        # MP3) is a file no player can read: say why, not just "damaged".
        if expected_duration < _source_frame_seconds(source_path):
            return _no_sound_result(base, base.error_message, language)
        return base
    try:
        count_decoded_samples(output_path)
        return base
    except FFprobeNotFoundError:
        raise  # a missing tool says nothing about the file
    except RuntimeError as e:
        err = f"Cut '{Path(output_path).name}' gives no sound when decoded: {e}"
    logger.error(err)
    return _no_sound_result(base, err, language)


def _source_frame_seconds(source_path: Path) -> float:
    """Length of one frame of the lossy codec of the source; 0 when not known or not lossy."""
    try:
        audio = probe_media_file(source_path).primary_audio
    except FFprobeNotFoundError:
        raise
    except (RuntimeError, FileNotFoundError, OSError, ValueError):
        return 0.0
    if audio is None or not audio.sample_rate:
        return 0.0
    return codec_frame_samples(audio.codec_name, audio.sample_rate) / audio.sample_rate


def _no_sound_result(base: ValidationResult, err: str | None, language: str | None) -> ValidationResult:
    if language is None:
        from stitchcut.i18n.catalog import get_application_language
        language = get_application_language()
    return dataclasses.replace(
        base,
        is_valid=False,
        error_message=err,
        user_message=(
            "Plik wynikowy nie zawiera dźwięku: zakres jest krótszy niż ramka kodeka. "
            "Wybierz dłuższy zakres albo format WAV lub FLAC."
            if language == "pl"
            else "The output file contains no sound: the range is shorter than a frame of the codec. "
            "Choose a longer range, or WAV or FLAC as the format."
        ),
    )


def _find_wav_content_problem(
    output_path: Path,
    input_paths: Sequence[Path],
) -> tuple[tuple[str, str, str] | None, bool]:
    """Compares a merged WAV with its inputs, each at the place where it should be.

    Returns (problem, every_input_compared).  The problem is (log message, Polish user
    message, English user message) or None.  A file that cannot be read is a problem: it
    was not checked, so it must not pass as checked.

    An input with other parameters than the result was converted on its way in, so equal
    sound is not equal bytes and it is not compared.  Its place is still known when its
    sample rate is the one of the result (the number of frames stays).  After a resampled
    file the place is not known exactly, so the inputs behind it are counted from the end.
    """
    try:
        out = open_wav_samples(output_path)
        inputs = [open_wav_samples(p) for p in input_paths]

        for wav in (out, *inputs):
            if not wav.is_linear:
                logger.warning("WAV content check not possible for compressed audio in '%s'", wav.path.name)
        if not out.is_linear:
            return None, False

        first, last = inputs[0], inputs[-1]
        check_len = min(_CONTENT_CHECK_FRAMES, out.frame_count)
        out_start = out.read_frames(0, check_len)

        if first.is_linear:
            first_start = first.read_frames(0, min(check_len, first.frame_count))
            if not first.is_silence(first_start) and out.is_silence(out_start):
                return (
                    f"Merged output '{output_path.name}' is unexpectedly silent (zero RMS)",
                    "Plik wynikowy zaczyna się od niespodziewanej ciszy. Wynik nie przeszedł weryfikacji, szczegóły w logu.",
                    "Output file starts with unexpected silence. Validation failed, details in log.",
                ), False
            if first.has_same_sample_layout_as(out) and out_start[: len(first_start)] != first_start:
                return (
                    f"Merged output '{output_path.name}' start samples do not match first input (swapped tracks)",
                    "Początek pliku wynikowego nie odpowiada zawartości pierwszego pliku wejściowego. Wynik nie przeszedł weryfikacji, szczegóły w logu.",
                    "Start of output file does not match content of first input file. Validation failed, details in log.",
                ), False

        if last.has_same_sample_layout_as(out):
            last_check = min(check_len, last.frame_count)
            last_end = last.read_frames(last.frame_count - last_check, last_check)
            out_end = out.read_frames(out.frame_count - last_check, last_check)
            if out_end != last_end:
                return (
                    f"Merged output '{output_path.name}' end samples do not match last input (swapped tracks)",
                    "Koniec pliku wynikowego nie odpowiada zawartości ostatniego pliku wejściowego. Wynik nie przeszedł weryfikacji, szczegóły w logu.",
                    "End of output file does not match content of last input file. Validation failed, details in log.",
                ), False

        places = _input_places_in_output(out, inputs)
        for wav, place in zip(inputs, places):
            if place is None or not wav.has_same_sample_layout_as(out):
                continue
            if place < 0 or place + wav.frame_count > out.frame_count or not frames_are_equal(
                out, place, wav, 0, wav.frame_count
            ):
                return (
                    f"Merged output '{output_path.name}' does not contain the samples of input "
                    f"'{wav.path.name}' at frame {place} (wrong order or damaged)",
                    f"Fragment pliku wynikowego nie odpowiada plikowi wejściowemu '{wav.path.name}'. Wynik nie przeszedł weryfikacji, szczegóły w logu.",
                    f"Part of the output file does not match input file '{wav.path.name}'. Validation failed, details in log.",
                ), False
    except WavReadError as e:
        return (
            f"Cannot read WAV samples for the content check of '{output_path.name}': {e}",
            "Nie udało się odczytać próbek do sprawdzenia treści pliku wynikowego. Wynik nie przeszedł weryfikacji, szczegóły w logu.",
            "Could not read the audio samples needed to check the output file. Validation failed, details in log.",
        ), False
    every_input_compared = all(
        place is not None and wav.has_same_sample_layout_as(out) for wav, place in zip(inputs, places)
    )
    return None, every_input_compared


def _input_places_in_output(out: WavSamples, inputs: Sequence[WavSamples]) -> list[int | None]:
    """First frame of each input inside the merged file; None where it cannot be known."""

    def keeps_frame_count(wav: WavSamples) -> bool:
        return wav.is_linear and wav.sample_rate == out.sample_rate

    places: list[int | None] = [None] * len(inputs)
    from_start = 0
    for i, wav in enumerate(inputs):
        if not keeps_frame_count(wav):
            break
        places[i] = from_start
        from_start += wav.frame_count
    from_end = out.frame_count
    for i in range(len(inputs) - 1, -1, -1):
        wav = inputs[i]
        if places[i] is not None or not keeps_frame_count(wav):
            break
        from_end -= wav.frame_count
        places[i] = from_end
    return places


def validate_merged_file(
    output_path: Path,
    input_paths: Sequence[Path],
    tolerance_sec: float | None = None,
    language: str | None = None,
    stream_copied: bool = False,
) -> ValidationResult:
    """Validates that a merged file's duration and sample count accurately match the sum of its inputs.

    Critical for:
    - Catching FLAC STREAMINFO header corruption.
    - WAV PCM exact sample count verification with 0-sample tolerance on pure lossless concat.
    - Accurate sample calculation converting time_base for mixed containers (MP3, AAC, FLAC).

    Durations are measured on the audio streams.  ``tolerance_sec=None`` (default)
    derives the tolerance from the number of inputs and their codecs.  ``stream_copied``:
    the packets of the inputs were copied, so the result has no encoder frame of its own.
    """
    if language is None:
        from stitchcut.i18n.catalog import get_application_language
        language = get_application_language()
    is_pl = (language == "pl")

    total_expected_duration = 0.0
    input_metas = []
    output_is_wav = output_path.suffix.lower() == ".wav"

    # A block-coded result is a copy of whole blocks; any other holds only the real recordings.
    try:
        output_audio = probe_media_file(output_path).primary_audio
    except FFprobeNotFoundError:
        raise  # a missing tool says nothing about the file
    except (RuntimeError, FileNotFoundError, OSError, ValueError):
        output_audio = None  # reported by the checks below, with the reason
    inputs_without_padding = not (output_audio is not None and is_block_coded(output_audio.codec_name))

    for p in input_paths:
        try:
            m = _probe_with_decoded_length(p, without_padding=inputs_without_padding)
            input_metas.append(m)
            total_expected_duration += audio_stream_duration(m)
        except FFprobeNotFoundError:
            raise  # a missing tool says nothing about the file
        except (RuntimeError, FileNotFoundError, OSError, ValueError) as e:
            err = f"Cannot probe input file '{p.name}' for duration verification: {e}"
            logger.error(err)
            return ValidationResult(
                is_valid=False,
                error_message=err,
                user_message=f"Nie można odczytać pliku wejściowego '{p.name}'." if is_pl else f"Cannot read input file '{p.name}'.",
            )

    if tolerance_sec is None:
        tolerance_sec = merge_duration_tolerance(input_metas)

    # First validate file decodability and duration
    base_res = validate_output_file(
        output_path=output_path,
        expected_duration=total_expected_duration,
        tolerance_sec=tolerance_sec,
        language=language,
        measure_audio_stream=True,
        stream_copied=stream_copied,
    )
    if not base_res.is_valid:
        return base_res

    verification_level = f"weryfikacja: czasowa (±{tolerance_sec * 1000:.0f} ms)"

    # If output is WAV, perform detailed sample count verification
    if output_is_wav:
        try:
            out_meta = _probe_with_decoded_length(output_path)
            out_audio = out_meta.primary_audio
            if out_audio and out_audio.sample_rate > 0:
                out_sr = out_audio.sample_rate
                is_all_wav = all(p.suffix.lower() == ".wav" for p in input_paths)
                wav_srs = {
                    m.primary_audio.sample_rate
                    for m in input_metas
                    if m.primary_audio and not is_lossy_codec(m.primary_audio.codec_name)
                }
                if is_all_wav and len(wav_srs) == 1:
                    expected_sr = next(iter(wav_srs))
                    if out_sr != expected_sr:
                        err = (
                            f"Sample rate mismatch on merged WAV '{output_path.name}': "
                            f"output sample rate is {out_sr} Hz, but all input WAV files are {expected_sr} Hz"
                        )
                        logger.error(err)
                        return ValidationResult(
                            is_valid=False,
                            duration=out_meta.duration,
                            size_bytes=output_path.stat().st_size,
                            sample_count=out_audio.duration_ts or out_audio.calculate_samples(),
                            error_message=err,
                            user_message=(
                                f"Częstotliwość próbkowania pliku wynikowego ({out_sr} Hz) różni się od plików wejściowych ({expected_sr} Hz). Wynik nie przeszedł weryfikacji, szczegóły w logu."
                                if is_pl
                                else f"Sample rate of output file ({out_sr} Hz) differs from input files ({expected_sr} Hz). Validation failed, details in log."
                            ),
                            verification_level=verification_level,
                        )

                measured_samples = out_audio.calculate_samples(target_sample_rate=out_sr)

                total_expected_samples = 0
                lossy_input_count = 0
                resample_input_count = 0
                silent_input_count = 0

                for i, (p, m) in enumerate(zip(input_paths, input_metas)):
                    if m.primary_audio:
                        in_samples = m.primary_audio.calculate_samples(target_sample_rate=out_sr)
                        total_expected_samples += in_samples

                        is_lossy = is_lossy_codec(m.primary_audio.codec_name)
                        if is_lossy:
                            lossy_input_count += 1
                        if m.primary_audio.sample_rate != out_sr:
                            resample_input_count += 1

                        logger.info(
                            "Input [%d] '%s': codec=%s, sample_rate=%d, time_base=%s, duration_ts=%s, duration=%.3f, calculated_samples=%d",
                            i,
                            p.name,
                            m.primary_audio.codec_name,
                            m.primary_audio.sample_rate,
                            m.primary_audio.time_base,
                            m.primary_audio.duration_ts,
                            m.duration,
                            in_samples,
                        )
                    else:
                        # A file without audio gets silence of its own length (see ffmpeg_builder).
                        total_expected_samples += int(round(m.duration * out_sr))
                        silent_input_count += 1

                # Tolerance evaluation based on empirical measurements:
                # - Strict 0 tolerance (0.0 ms) when all inputs are WAV PCM with the same sample_rate and no lossy codecs
                is_pure_wav_concat = (
                    all(p.suffix.lower() == ".wav" for p in input_paths)
                    and lossy_input_count == 0
                    and resample_input_count == 0
                )

                if is_pure_wav_concat:
                    allowed_sample_tolerance = 0
                    # Says "exact" only after the samples themselves were compared, below.
                    verification_level = _LEVEL_SAMPLE_COUNT
                else:
                    # Mixed codecs / lossy inputs or resampling:
                    # Pure lossless resampling (WAV/FLAC) has measured delta <= 1 sample (filter delay < 64 samples).
                    # Lossy codecs (e.g. MP3 LAME) have frame priming/padding (~1152-2304 samples).
                    # Silence comes from a length in microseconds, so it can be off by a rounding.
                    allowed_sample_tolerance = (2304 * lossy_input_count) + (64 * resample_input_count) + silent_input_count
                    tolerance_ms = (allowed_sample_tolerance / out_sr) * 1000 if out_sr > 0 else 0.0
                    verification_level = (
                        f"weryfikacja: tolerancyjna ({allowed_sample_tolerance} próbek) / {tolerance_ms:.1f} ms"
                        if allowed_sample_tolerance
                        else _LEVEL_SAMPLE_COUNT  # no tolerance at all: the count must match exactly
                    )

                sample_delta = abs(measured_samples - total_expected_samples)
                if sample_delta > allowed_sample_tolerance:
                    err = (
                        f"Sample count mismatch in merged WAV '{output_path.name}': "
                        f"measured {measured_samples} samples, expected sum of {total_expected_samples} samples "
                        f"(delta: {sample_delta} samples > tolerance {allowed_sample_tolerance} samples)"
                    )
                    logger.error(err)
                    return ValidationResult(
                        is_valid=False,
                        duration=out_meta.duration,
                        size_bytes=output_path.stat().st_size,
                        sample_count=measured_samples,
                        error_message=err,
                        user_message=(
                            "Liczba próbek audio w scalonym pliku różni się od oczekiwanej sumy. Wynik nie przeszedł weryfikacji, szczegóły w logu."
                            if is_pl
                            else "Audio sample count in merged file differs from expected sum. Validation failed, details in log."
                        ),
                        verification_level=verification_level,
                    )
        except FFprobeNotFoundError:
            raise  # a missing tool says nothing about the file
        except (RuntimeError, FileNotFoundError, OSError, ValueError) as e:
            err = f"Failed to verify sample count on merged file '{output_path.name}': {e}"
            logger.error(err)
            return ValidationResult(
                is_valid=False,
                error_message=err,
                user_message=(
                    "Nie udało się zweryfikować liczby próbek w pliku wynikowym. Wynik nie przeszedł weryfikacji, szczegóły w logu."
                    if is_pl
                    else "Could not verify sample count in output file. Validation failed, details in log."
                ),
                verification_level=verification_level,
            )

    # For WAV files where all inputs are valid WAV files, perform continuity and non-silence sanity checks.
    # The name alone is not enough: FFmpeg reads an MP3 called .wav as MP3, and then the
    # result is correct but has no WAV to be compared with.
    all_inputs_are_wav = (
        output_is_wav
        and len(input_paths) >= 2
        and all(p.suffix.lower() == ".wav" for p in input_paths)
        and all("wav" in m.format_name.split(",") for m in input_metas)
    )
    if all_inputs_are_wav:
        problem, every_input_compared = _find_wav_content_problem(output_path, input_paths)
        if every_input_compared and verification_level == _LEVEL_SAMPLE_COUNT:
            verification_level = _LEVEL_EXACT_SAMPLES
        if problem is not None:
            err, message_pl, message_en = problem
            logger.error(err)
            return ValidationResult(
                is_valid=False,
                duration=base_res.duration,
                size_bytes=base_res.size_bytes,
                error_message=err,
                user_message=message_pl if is_pl else message_en,
                verification_level=verification_level,
            )

    return ValidationResult(
        is_valid=True,
        duration=base_res.duration,
        size_bytes=base_res.size_bytes,
        sample_count=base_res.sample_count,
        verification_level=verification_level,
    )


def _with_content_result(
    base: ValidationResult, compared: ContentResult, output_name: str, language: str | None, sample_compare: bool
) -> ValidationResult:
    if compared.different is not None:
        err = f"Result '{output_name}' does not hold the content of '{compared.different}' where it should be"
        logger.error(err)
        is_pl = _is_polish(language)
        return dataclasses.replace(
            base,
            is_valid=False,
            error_message=err,
            user_message=(
                f"Fragment pliku wynikowego nie odpowiada plikowi '{compared.different}'. Wynik nie przeszedł weryfikacji, szczegóły w logu."
                if is_pl
                else f"Part of the output file does not match file '{compared.different}'. Validation failed, details in log."
            ),
        )
    if compared.every_source_compared:
        return dataclasses.replace(base, verification_level=_LEVEL_EXACT_SAMPLES if sample_compare else _LEVEL_SAME_PACKETS)
    return base


def _is_polish(language: str | None) -> bool:
    if language is None:
        from stitchcut.i18n.catalog import get_application_language
        language = get_application_language()
    return language == "pl"


def check_merged_content(
    base: ValidationResult,
    output_path: Path,
    input_paths: Sequence[Path],
    stream_copied: bool = False,
    ffmpeg_bin: str | None = None,
    language: str | None = None,
) -> ValidationResult:
    """Adds the comparison of the content to the verdict on a merged file."""
    try:
        output = probe_media_file(output_path)
        sources = [probe_media_file(p) for p in input_paths]
    except FFprobeNotFoundError:
        raise  # a missing tool says nothing about the file
    except (RuntimeError, FileNotFoundError, OSError, ValueError) as e:
        logger.warning("Content of '%s' not compared: %s", Path(output_path).name, e)
        return base
    wav_inputs_already_compared = Path(output_path).suffix.lower() == ".wav" and all(
        "wav" in m.format_name.split(",") for m in sources
    )
    if wav_inputs_already_compared:
        return base
    if is_exactly_decoded(output.primary_audio):
        compared = compare_merged_samples(output, sources, ffmpeg_bin)
        return _with_content_result(base, compared, output.path.name, language, sample_compare=True)
    if stream_copied:
        compared = compare_merged_packets(output.path, [m.path for m in sources])
        return _with_content_result(base, compared, output.path.name, language, sample_compare=False)
    return base


def cut_packet_lead(source: MediaMetadata) -> float:
    """Seconds the packet times of a source run ahead of its sound: the encoder delay of a WMA made
    by FFmpeg (its copied cut starts that much earlier, see ``_wma_cut_args``), 0 for any other file."""
    audio = source.primary_audio
    delay = ffmpeg_wma_delay(source)
    return delay / audio.sample_rate if delay and audio is not None and audio.sample_rate > 0 else 0.0


def check_cut_content(
    base: ValidationResult,
    output_path: Path,
    source_path: Path,
    start_seconds: float,
    stream_copied: bool = False,
    ffmpeg_bin: str | None = None,
    language: str | None = None,
) -> ValidationResult:
    """Adds the comparison of the content to the verdict on a cut."""
    try:
        output = probe_media_file(output_path)
        source = probe_media_file(source_path)
    except FFprobeNotFoundError:
        raise  # a missing tool says nothing about the file
    except (RuntimeError, FileNotFoundError, OSError, ValueError) as e:
        logger.warning("Content of '%s' not compared: %s", Path(output_path).name, e)
        return base
    if is_exactly_decoded(output.primary_audio):
        compared = compare_cut_samples(output, source, start_seconds, ffmpeg_bin)
        if compared.different is None or not stream_copied:
            return _with_content_result(base, compared, output.path.name, language, sample_compare=True)
        # A copy begins on a packet: from a film, on the first one after the start of the range
        # (``-copypriorss 0``), so its samples begin up to a packet late.  It is a copy.
    if stream_copied:
        compared = compare_cut_packets(output.path, source.path, start_seconds, lead_seconds=cut_packet_lead(source))
        return _with_content_result(base, compared, output.path.name, language, sample_compare=False)
    return base


def validate_merge_result(
    output_path: Path,
    input_paths: Sequence[Path],
    stream_copied: bool = False,
    ffmpeg_bin: str | None = None,
    language: str | None = None,
) -> ValidationResult:
    """All the checks of a merged file, the content included."""
    base = validate_merged_file(output_path, input_paths, language=language, stream_copied=stream_copied)
    if not base.is_valid:
        return base
    return check_merged_content(base, output_path, input_paths, stream_copied, ffmpeg_bin, language)


def validate_cut_result(
    output_path: Path,
    source_path: Path,
    start_seconds: float,
    expected_duration: float | None = None,
    stream_copied: bool = False,
    ffmpeg_bin: str | None = None,
    language: str | None = None,
) -> ValidationResult:
    """All the checks of a cut, the content included."""
    base = validate_cut_length(output_path, source_path, expected_duration=expected_duration, language=language)
    if not base.is_valid:
        return base
    return check_cut_content(base, output_path, source_path, start_seconds, stream_copied, ffmpeg_bin, language)
