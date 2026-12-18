"""Media metadata extraction using ffprobe and stream compatibility verification.

Responsible for:
- Probing audio and video stream attributes using ffprobe (JSON output).
- Extracting exact sample counts (duration_ts / nb_samples) and sample rates.
- Determining accurate audio bit depth from bits_per_raw_sample, bits_per_sample,
  sample_fmt, or PCM codec name.
- Evaluating compatibility across multiple media files for lossless concatenation (stream copy),
  checking all audio and video stream tracks.
- Emitting structured compatibility reports with detailed difference tracking.
"""

from __future__ import annotations

from datetime import datetime
import concurrent.futures
import dataclasses
import json
import logging
from pathlib import Path
import shutil
import struct
import subprocess
import threading
from typing import Sequence
import wave

from stitchcut.core.filename_utils import extract_date_from_filename
from stitchcut.core.models import (
    AudioStreamInfo,
    CompatibilityReport,
    CompatibilityStatus,
    MediaMetadata,
    StreamDifference,
    VideoStreamInfo,
    is_block_coded,
    is_lossy_codec,
)
from stitchcut.core.paths import path_length_limit
from stitchcut.core.process_utils import popen_process, run_process
from stitchcut.core.wav_samples import WavReadError, open_wav_samples

logger = logging.getLogger(__name__)

_PROBE_CACHE: dict[tuple[str, int, float], MediaMetadata] = {}
# The answers kept, oldest dropped first.  Every result is a new file, so without a limit the
# cache grew with every task for as long as the program ran (Stage 9, hours of work).  5000 holds
# the files of the biggest merge many times over and stays a few MB.
PROBE_CACHE_LIMIT = 5000
_PROBE_CACHE_LOCK = threading.Lock()


def _remember_probe(key: tuple[str, int, float], meta: MediaMetadata) -> None:
    with _PROBE_CACHE_LOCK:
        _PROBE_CACHE.pop(key, None)
        _PROBE_CACHE[key] = meta
        while len(_PROBE_CACHE) > PROBE_CACHE_LIMIT:
            del _PROBE_CACHE[next(iter(_PROBE_CACHE))]
_PROBE_EXECUTOR = concurrent.futures.ThreadPoolExecutor(max_workers=4, thread_name_prefix="ProbeWorker")
_DECODED_COUNT_TIMEOUT_SEC = 600
_UNKNOWN_DATA_SIZE = 0xFFFFFFFF


def clear_probe_cache() -> None:
    """Clears the in-memory ffprobe metadata cache."""
    with _PROBE_CACHE_LOCK:
        _PROBE_CACHE.clear()


def get_probe_cache_size() -> int:
    """Returns the number of cached ffprobe metadata entries."""
    return len(_PROBE_CACHE)


def _wav_data_offset(path: Path) -> int | None:
    """Byte offset of the WAV 'data' chunk payload, or None if it cannot be found."""
    try:
        with open(path, "rb") as f:
            header = f.read(12)
            if len(header) < 12 or header[:4] not in (b"RIFF", b"RF64") or header[8:12] != b"WAVE":
                return None
            pos = 12
            while True:
                f.seek(pos)
                chunk = f.read(8)
                if len(chunk) < 8:
                    return None
                size = int.from_bytes(chunk[4:8], "little")
                if chunk[:4] == b"data":
                    return pos + 8
                pos += 8 + size + (size & 1)
    except OSError:
        return None


def probe_wav_fast(path: Path) -> MediaMetadata | None:
    """Fast in-process probing of standard PCM WAV files without launching ffprobe.

    A WAV written to a pipe (e.g. ``ffmpeg ... -f wav pipe:1 > file``) cannot have its
    sizes filled in afterwards, so its header claims 0xFFFFFFFF bytes of audio.  The
    frame count is therefore limited to what the file really contains.
    """
    try:
        with wave.open(str(path), "rb") as w:
            channels = w.getnchannels()
            sample_rate = w.getframerate()
            sampwidth = w.getsampwidth()
            bit_depth = sampwidth * 8
            n_frames = w.getnframes()
            size_bytes = path.stat().st_size
            block = channels * sampwidth
            data_offset = _wav_data_offset(path)
            if block > 0 and data_offset is not None:
                real_frames = max(0, size_bytes - data_offset) // block
                # The largest size a header can say means "unknown": FFmpeg reads to the end.
                if n_frames > real_frames or n_frames == _UNKNOWN_DATA_SIZE // block:
                    logger.info(
                        "WAV header of '%s' claims %d frames, file holds %d (stream/pipe WAV); using the real count",
                        path.name, n_frames, real_frames,
                    )
                    n_frames = real_frames
            duration = n_frames / float(sample_rate) if sample_rate > 0 else 0.0
            codec_name = (
                "pcm_s16le"
                if bit_depth == 16
                else ("pcm_s24le" if bit_depth == 24 else ("pcm_s32le" if bit_depth == 32 else "pcm_u8"))
            )
            stream = AudioStreamInfo(
                index=0,
                codec_name=codec_name,
                sample_rate=sample_rate,
                channels=channels,
                channel_layout="stereo" if channels == 2 else ("mono" if channels == 1 else None),
                bit_depth=bit_depth,
                duration=duration,
                duration_ts=n_frames,
            )
            return MediaMetadata(
                path=path,
                format_name="wav",
                duration=duration,
                size_bytes=size_bytes,
                audio_streams=(stream,),
            )
    except (OSError, EOFError, wave.Error, ValueError, RuntimeError, struct.error, ArithmeticError):
        # The wave module raises all of these for damaged headers (RuntimeError for some chunks).
        return None


def probe_media_file_worker(
    file_path: Path, ffprobe_bin: str | Path | None = None
) -> MediaMetadata:
    """Probes media metadata with caching."""
    path_obj = Path(file_path).resolve()
    try:
        stat_res = path_obj.stat()
        cache_key = (str(path_obj), stat_res.st_size, stat_res.st_mtime)
        if cache_key in _PROBE_CACHE:
            return _PROBE_CACHE[cache_key]
    except OSError:
        pass

    return probe_media_file(path_obj, ffprobe_bin=ffprobe_bin)


def file_stamp(path: Path) -> tuple[int, int] | None:
    """(size, modification time in ns): another file under the same name has another stamp."""
    try:
        stat_res = Path(path).stat()
    except OSError:
        return None
    return stat_res.st_size, stat_res.st_mtime_ns


def unreadable_reason(path: Path) -> str:
    """Why a file could not be read: "too_long", "missing", "empty", "locked" or "damaged".

    Called on a worker thread after a failed probe: it only looks at the file itself.  A path
    over 259 characters is "not found" when long paths are off in Windows, although it is there.
    """
    path = Path(path)
    limit = path_length_limit()
    if limit is not None and len(str(path)) > limit:
        return "too_long"
    try:
        size = path.stat().st_size
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "locked"
    if path.is_dir():
        return "damaged"
    if size == 0:
        return "empty"
    try:
        with path.open("rb") as handle:
            handle.read(1)
    except OSError:
        return "locked"
    return "damaged"


def probe_media_files_batch_worker(
    paths: Sequence[Path], ffprobe_bin: str | Path | None = None
) -> dict[Path, MediaMetadata | None]:
    """Probes multiple media files in background worker threads off the GUI thread."""
    results: dict[Path, MediaMetadata | None] = {}
    to_probe: list[Path] = []

    for p in paths:
        path_obj = Path(p).resolve()
        try:
            stat_res = path_obj.stat()
            cache_key = (str(path_obj), stat_res.st_size, stat_res.st_mtime)
            if cache_key in _PROBE_CACHE:
                results[p] = _PROBE_CACHE[cache_key]
                continue
        except OSError:
            pass

        if path_obj.suffix.lower() == ".wav":
            fast_meta = probe_wav_fast(path_obj)
            if fast_meta:
                try:
                    stat_res = path_obj.stat()
                    _remember_probe((str(path_obj), stat_res.st_size, stat_res.st_mtime), fast_meta)
                except OSError:
                    pass
                results[p] = fast_meta
                continue

        to_probe.append(p)

    if to_probe:
        unique_to_probe = list(dict.fromkeys(to_probe))
        for item in unique_to_probe:
            try:
                meta = probe_media_file(item, ffprobe_bin=ffprobe_bin)
                results[item] = meta
            except Exception as e:
                logger.warning("Could not probe file %s: %s", item, e)
                results[item] = None

        # Guarantee all requested path representations (including duplicates) are mapped
        for p in paths:
            if p not in results:
                results[p] = results.get(p) or results.get(Path(p).resolve())

    return results


# ffprobe path chosen in Settings.  One process-wide value, read by every probe that
# does not pass an explicit path (validator, command builder, views), so a change in
# Settings takes effect immediately, without a restart.
_configured_ffprobe_path: str | None = None


class FFprobeNotFoundError(FileNotFoundError):
    """ffprobe is not installed, or the path from Settings points at nothing.

    The first line of the message is the sentence for the user, in the application language.
    """

    def __init__(self, detail: str) -> None:
        from stitchcut.i18n.catalog import get_application_language

        sentence = (
            "Nie znaleziono FFmpeg ani ffprobe. Zainstaluj FFmpeg albo wskaż jego pliki w zakładce Ustawienia."
            if get_application_language() == "pl"
            else "FFmpeg and ffprobe were not found. Install FFmpeg or set their paths in the Settings tab."
        )
        super().__init__(f"{sentence}\n{detail}")


def set_configured_ffprobe_path(path: Path | str | None) -> None:
    """Sets (or clears, with None/empty) the ffprobe path from the user's settings."""
    global _configured_ffprobe_path
    new_value = str(path).strip() if path else None
    if new_value != _configured_ffprobe_path:
        _configured_ffprobe_path = new_value or None
        # Results from a different ffprobe binary must not be reused.
        clear_probe_cache()


def find_ffprobe_executable(custom_path: Path | str | None = None) -> str:
    """Finds ffprobe: explicit path, else the path from Settings, else system PATH.

    A path set by the user is used exactly as given: if it does not exist this raises
    instead of silently falling back to another copy on PATH.

    Raises:
        FileNotFoundError: If ffprobe cannot be found.
    """
    if not custom_path:
        custom_path = _configured_ffprobe_path
    if custom_path:
        p = Path(custom_path)
        if p.is_file():
            return str(p)
        cand = shutil.which(str(custom_path))
        if cand:
            return cand
        raise FFprobeNotFoundError(f"Configured ffprobe path does not exist: {custom_path}")

    found = shutil.which("ffprobe")
    if found:
        return found
    raise FFprobeNotFoundError(
        "ffprobe executable not found on system PATH. Please ensure FFmpeg is installed."
    )


def ffprobe_is_available() -> bool:
    """True when ffprobe can be found the same way every probe looks for it."""
    try:
        find_ffprobe_executable()
    except FFprobeNotFoundError:
        return False
    return True


_DURATION_ESTIMATED_MARKER = "Estimating duration from bitrate"


def _measure_audio_stream_duration(
    ffprobe_cmd: str, path_obj: Path, time_base: str | None, sample_rate: int = 0
) -> tuple[int, float] | None:
    """Sums the packet durations of the first audio stream (demux only, no decoding).

    Returns (duration in time_base units, duration in seconds), or None when the
    measurement is not possible.  Failure is logged; the caller keeps ffprobe's estimate.

    A packet holds whole samples, but its duration is rounded down to the time base: raw
    AC-3 at 44.1 kHz has 3134 ticks of 1/90000 s for 1536 samples (3134.7), and over 30
    minutes the plain sum is 0.4 s short.  With the sample rate known and a tick no longer
    than a sample, each packet is counted in whole samples.
    """
    if not time_base or "/" not in time_base:
        return None
    try:
        num_s, den_s = time_base.split("/", 1)
        tb = int(num_s) / int(den_s)
    except (ValueError, ZeroDivisionError):
        return None

    cmd = [
        ffprobe_cmd, "-v", "error", "-select_streams", "a:0",
        "-show_entries", "packet=duration", "-of", "csv=p=0", str(path_obj),
    ]
    try:
        res = run_process(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", errors="replace", check=False, timeout=60,
        )
    except (subprocess.TimeoutExpired, OSError) as e:
        logger.warning("Could not measure audio packets of %s: %s", path_obj, e)
        return None
    if res.returncode != 0:
        logger.warning("ffprobe packet scan failed on %s: %s", path_obj, res.stderr.strip())
        return None

    durations = [int(line) for line in (raw.strip().rstrip(",") for raw in res.stdout.splitlines()) if line.isdigit()]
    total = sum(durations)
    if total <= 0:
        return None
    if sample_rate > 0 and tb * sample_rate <= 1.0:
        samples = sum(round(d * tb * sample_rate) for d in durations)
        return round(samples / sample_rate / tb), samples / sample_rate
    return total, total * tb


def _measure_audio_stream_end(ffprobe_cmd: str, path_obj: Path, stream: str = "a:0") -> float | None:
    """Seconds at which the last packet of a stream (the first audio one) ends (demux only); None when unknown."""
    cmd = [
        ffprobe_cmd, "-v", "error", "-select_streams", stream,
        "-show_entries", "packet=pts_time,duration_time", "-of", "csv=p=0", str(path_obj),
    ]
    try:
        res = run_process(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", errors="replace", check=False, timeout=60,
        )
    except (subprocess.TimeoutExpired, OSError) as e:
        logger.warning("Could not measure audio packets of %s: %s", path_obj, e)
        return None
    if res.returncode != 0:
        logger.warning("ffprobe packet scan failed on %s: %s", path_obj, res.stderr.strip())
        return None
    end = None
    for line in res.stdout.splitlines():
        start, _, length = line.strip().rstrip(",").partition(",")
        try:
            packet_end = float(start) + float(length)
        except ValueError:  # "N/A"
            continue
        end = packet_end if end is None else max(end, packet_end)
    return end


def stores_float_samples(audio: AudioStreamInfo | None) -> bool:
    """True for sound stored as floating point numbers: float PCM (WAV, AIFF, ...) or WavPack."""
    if audio is None:
        return False
    codec = (audio.codec_name or "").lower()
    return codec.startswith("pcm_f") or (codec == "wavpack" and (audio.sample_fmt or "").startswith("flt"))


_DAMAGED_SAMPLES_CACHE: dict[tuple[str, int, int, str], int] = {}


# A float sample this far beyond full scale (+60 dB) is damage, not sound.
DAMAGED_SAMPLE_LIMIT = 1000.0


def count_damaged_samples(meta: MediaMetadata, ffmpeg_bin: str = "ffmpeg") -> int | None:
    """Damaged values in the first audio track of a file stored as floats: NaN, infinity, and
    any value of 1000 times full scale or more.

    Such a value is no sound, and FFmpeg's encoders handle it badly (measured): the MP3
    encoder crashes FFmpeg (NaN, from 1e10), AAC and WMA stop with an error, WAV, FLAC and
    AIFF get a click of full scale, Vorbis and Opus bursts of noise thousands of times louder
    than full scale.  So a file with them is not taken.  Integer and lossy sound cannot hold
    them: 0 at once.

    FFmpeg's astats filter looks at the whole file first, about 2.5 s for an hour of stereo
    at 48 kHz; only a file it finds something in is counted value by value.  On a worker
    thread; a file is counted once per size and time of change.  None when it could not be
    counted (no FFmpeg): the encoders then decide, as before.
    """
    audio = meta.primary_audio
    if not stores_float_samples(audio):
        return 0
    stamp = file_stamp(meta.path)
    key = (str(meta.path), *(stamp or (-1, -1)), str(ffmpeg_bin))
    if stamp is not None and key in _DAMAGED_SAMPLES_CACHE:
        return _DAMAGED_SAMPLES_CACHE[key]
    cmd = [
        str(ffmpeg_bin), "-hide_banner", "-nostats", "-v", "info", "-i", str(meta.path), "-map", "0:a:0",
        "-af", "astats=measure_perchannel=Number_of_NaNs+Number_of_Infs+Min_level+Max_level:measure_overall=none",
        "-f", "null", "-",
    ]
    try:
        res = run_process(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                          encoding="utf-8", errors="replace", check=False, timeout=1800)
    except (subprocess.TimeoutExpired, OSError) as e:
        logger.warning("Damaged samples of %s not counted: %s", meta.path, e)
        return None
    stats: dict[str, list[float]] = {}
    for line in (res.stderr or "").splitlines():
        for name in ("Number of NaNs", "Number of Infs", "Min level", "Max level"):
            if f"{name}:" in line:
                try:
                    stats.setdefault(name, []).append(float(line.rsplit(":", 1)[1]))
                except ValueError:
                    pass
    if res.returncode != 0 or "Number of NaNs" not in stats:
        logger.warning("Damaged samples of %s not counted (FFmpeg %s)", meta.path, res.returncode)
        return None
    nonfinite = sum(stats.get("Number of NaNs", [])) + sum(stats.get("Number of Infs", []))
    levels = stats.get("Min level", []) + stats.get("Max level", [])
    huge = any(not -DAMAGED_SAMPLE_LIMIT < v < DAMAGED_SAMPLE_LIMIT for v in levels)
    total = int(nonfinite)
    if nonfinite or huge:
        counted = _count_values_beyond_limit(meta, ffmpeg_bin)
        if counted is None:
            return None
        total = counted
    if stamp is not None:
        _DAMAGED_SAMPLES_CACHE[key] = total
    if total:
        logger.warning("%s holds %d damaged samples (NaN, infinity or beyond %g)", meta.path.name, total, DAMAGED_SAMPLE_LIMIT)
    return total


def _count_values_beyond_limit(meta: MediaMetadata, ffmpeg_bin: str) -> int | None:
    """Every NaN, infinite or too large value, one by one (only for a file astats found damaged).

    The decoded floats are read in pieces; a piece whose sum, minimum and maximum are fine is
    skipped at once, only the others are looked at value by value.
    """
    from array import array
    import math

    cmd = [str(ffmpeg_bin), "-hide_banner", "-nostats", "-v", "error", "-i", str(meta.path), "-map", "0:a:0",
           "-f", "f32le", "-c:a", "pcm_f32le", "-"]
    limit = DAMAGED_SAMPLE_LIMIT
    total = 0
    try:
        with popen_process(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
            while chunk := proc.stdout.read(4 * 2**20):
                values = array("f")
                values.frombytes(chunk[: len(chunk) // 4 * 4])
                if values and math.isfinite(sum(values)) and -limit < min(values) and max(values) < limit:
                    continue
                total += sum(1 for v in values if not -limit < v < limit)
            if proc.wait(timeout=60) != 0:
                return None
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.warning("Damaged samples of %s not counted: %s", meta.path, e)
        return None
    return total


class DamagedSamplesError(ValueError):
    """A file stored as floats holds NaN, infinite or far too large values: nothing is started with it."""

    def __init__(self, path: Path, count: int, language: str | None = None) -> None:
        if language is None:
            from stitchcut.i18n.catalog import get_application_language
            language = get_application_language()
        self.path = Path(path)
        self.count = count
        if language == "pl":
            message = (
                f"Plik {self.path.name} ma uszkodzone próbki (NaN, nieskończoność albo ponad 1000 razy pełna skala): {count}. "
                "Wynik miałby trzaski albo głośny szum, więc nic nie zostało uruchomione. "
                "Napraw plik w programie do edycji dźwięku albo usuń go z listy.\n"
                f"Plik: {self.path}"
            )
        else:
            message = (
                f"The file {self.path.name} has damaged samples (NaN, infinity or over 1000 times full scale): {count}. "
                "The result would have clicks or loud noise, so nothing was started. "
                "Repair the file in an audio editor, or remove it from the list.\n"
                f"File: {self.path}"
            )
        super().__init__(message)


def check_for_damaged_samples(path: Path, ffmpeg_bin: str = "ffmpeg") -> None:
    """Raises DamagedSamplesError for a file with NaN or infinite samples (worker thread).

    A file that cannot be read is left to the reading itself, which says why.
    """
    try:
        meta = probe_media_file_worker(Path(path))
    except FFprobeNotFoundError:
        raise
    except (RuntimeError, FileNotFoundError, OSError, ValueError):
        return
    count = count_damaged_samples(meta, ffmpeg_bin)
    if count:
        raise DamagedSamplesError(meta.path, count)


# Complete files of 21 formats (MP3, AAC, M4A, Opus, OGG, WMA, AC-3, FLAC, WavPack, ALAC,
# Matroska, ...) end their audio data at most 0.023 s before the length their header gives.
INCOMPLETE_FILE_MARGIN_SEC = 0.25

_SOUND_END_CACHE: dict[tuple[str, int, int], float | None] = {}


def measured_sound_end(meta: MediaMetadata) -> float | None:
    """Where the audio data of a file really ends, in seconds; None when it cannot be read."""
    try:
        stat = meta.path.stat()
    except OSError:
        return None
    key = (str(meta.path), stat.st_size, stat.st_mtime_ns)
    if key not in _SOUND_END_CACHE:
        _SOUND_END_CACHE[key] = _measure_audio_stream_end(find_ffprobe_executable(), meta.path)
    return _SOUND_END_CACHE[key]


class IncompleteFileError(ValueError):
    """The header of a file promises more sound than the file holds: a download or a recording
    that was cut off.  Joined, it left a hole in the times of the result or failed the check."""

    def __init__(self, path: Path, header_seconds: float, data_seconds: float, language: str | None = None) -> None:
        if language is None:
            from stitchcut.i18n.catalog import get_application_language
            language = get_application_language()
        self.path = Path(path)
        self.header_seconds = header_seconds
        self.data_seconds = data_seconds
        if language == "pl":
            header, data = (f"{v:.1f}".replace(".", ",") for v in (header_seconds, data_seconds))
            message = (
                f"Plik {self.path.name} jest niepełny: według nagłówka ma {header} s, a jego dźwięk kończy się po {data} s "
                "(przerwane pobieranie albo nagrywanie). Wynik miałby dziurę albo nie przeszedłby weryfikacji, "
                "więc nic nie zostało uruchomione. Pobierz albo zapisz plik jeszcze raz, albo usuń go z listy.\n"
                f"Plik: {self.path}"
            )
        else:
            message = (
                f"The file {self.path.name} is incomplete: its header says {header_seconds:.1f} s, but its sound ends at "
                f"{data_seconds:.1f} s (a download or recording that was cut off). The result would have a gap or fail "
                "the check, so nothing was started. Download or save the file again, or remove it from the list.\n"
                f"File: {self.path}"
            )
        super().__init__(message)


def check_for_incomplete_file(path: Path) -> None:
    """Raises IncompleteFileError when the audio data of a file ends well before its header says (worker thread).

    A file that cannot be read is left to the reading itself, which says why.
    """
    try:
        if Path(path).suffix.lower() == ".wav" and probe_wav_fast(Path(path)) is not None:
            return  # PCM WAV: its length is the data it holds (no ffprobe for 200 WAV files)
        meta = probe_media_file_worker(Path(path))
    except FFprobeNotFoundError:
        raise
    except (RuntimeError, FileNotFoundError, OSError, ValueError):
        return
    if not isinstance(meta, MediaMetadata) or meta.primary_audio is None:
        return
    if not _HEADER_LENGTH_FORMATS.intersection(meta.format_name.split(",")):
        return  # WAV, Ogg, raw AAC/AC-3: the length is read from the data itself (or measured)
    end = measured_sound_end(meta)
    if end is not None and meta.sound_duration - end > INCOMPLETE_FILE_MARGIN_SEC:
        raise IncompleteFileError(meta.path, meta.sound_duration, end)


# Containers whose header states the length (Xing/Info, STREAMINFO, moov, ASF, Matroska, WavPack,
# AIFF, CAF): a file cut off keeps the length of the whole one.
_HEADER_LENGTH_FORMATS = frozenset({"mp3", "flac", "mov", "mp4", "asf", "matroska", "wv", "aiff", "caf"})


def check_for_incomplete_files(paths: Sequence[Path]) -> None:
    """``check_for_incomplete_file`` for every file, a few at a time (a merge of 200 MP3s: 2 s, not 14 s).

    Raises for the first incomplete file of the list.
    """
    paths = list(dict.fromkeys(Path(p) for p in paths))
    if len(paths) <= 1:
        for path in paths:
            check_for_incomplete_file(path)
        return
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(paths))) as pool:
        for future in [pool.submit(check_for_incomplete_file, path) for path in paths]:
            future.result()


def count_decoded_samples(file_path: Path, ffprobe_bin: str | Path | None = None) -> int:
    """Samples per channel that decoding the first audio stream really returns.

    Slower than reading the headers, as the whole stream is decoded.  Raises RuntimeError
    when the count cannot be made.
    """
    cmd = [
        find_ffprobe_executable(ffprobe_bin), "-v", "error", "-select_streams", "a:0",
        "-show_entries", "frame=nb_samples", "-of", "csv=p=0", str(file_path),
    ]
    try:
        res = run_process(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", errors="replace", check=False, timeout=_DECODED_COUNT_TIMEOUT_SEC,
        )
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"ffprobe timed out while decoding: {file_path}") from e
    if res.returncode != 0:
        raise RuntimeError(f"ffprobe error decoding '{Path(file_path).name}': {res.stderr.strip()}")

    lines = (line.strip().rstrip(",") for line in res.stdout.splitlines())
    total = sum(int(line) for line in lines if line.isdigit())
    if total <= 0:
        raise RuntimeError(f"No audio could be decoded from '{Path(file_path).name}'")
    return total


def _stream_as_the_wav_header_says(path: Path, audio: AudioStreamInfo) -> AudioStreamInfo | None:
    """The stream as its header describes it, when FFmpeg reads that header wrongly.

    FFmpeg reads RIFX as little endian, and a sample stored in more bits than it uses (e.g.
    24 significant bits in 32) as another format with another length.  Decoding by that
    gives noise, so the right decoder has to be named on the command line.
    """
    try:
        wav = open_wav_samples(path)
    except WavReadError:
        return None
    if is_block_coded(audio.codec_name) and wav.fact_frames and wav.sample_rate > 0:
        # FFmpeg ignores the length in "fact" when it is far from what the blocks hold.
        return dataclasses.replace(
            audio,
            duration=wav.fact_frames / wav.sample_rate,
            duration_ts=wav.fact_frames,
            time_base=f"1/{wav.sample_rate}",
        )
    if wav.header_codec is None or wav.header_codec == audio.codec_name or wav.sample_rate <= 0:
        return None
    logger.info("FFmpeg reads '%s' as %s, its header says %s", path.name, audio.codec_name, wav.header_codec)
    return dataclasses.replace(
        audio,
        codec_name=wav.header_codec,
        bit_depth=wav.bits,
        duration=wav.frame_count / wav.sample_rate,
        duration_ts=wav.frame_count,
        time_base=f"1/{wav.sample_rate}",
        decoder_override=wav.header_codec,
    )


def _parse_seconds(value: object) -> float | None:
    """ffprobe's seconds ("0.500000"), None for "N/A" or nothing."""
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _parse_duration_tag(tag: str | None) -> float | None:
    """Seconds of a Matroska DURATION tag ("00:00:04.021000000")."""
    if not tag:
        return None
    try:
        hours, minutes, seconds = tag.strip().split(":")
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    except ValueError:
        return None


def _parse_hexdump(dump: str | None) -> bytes | None:
    """Bytes of ffprobe's ``-show_data`` text ("00000000: 0000 0024 616c 6163  ...$alac")."""
    if not dump:
        return None
    data = bytearray()
    for line in dump.splitlines():
        _, colon, rest = line.partition(": ")
        if not colon:
            continue
        # The offset, then 16 bytes in 39 characters (8 groups), then the same as text.
        try:
            data += bytes.fromhex(rest[:39])
        except ValueError:
            return None
    return bytes(data) or None


def probe_media_file(
    file_path: Path, ffprobe_bin: str | Path | None = None
) -> MediaMetadata:
    """Probes a media file using ffprobe and extracts comprehensive audio/video metadata.

    Args:
        file_path: Path to the media file.
        ffprobe_bin: Optional explicit path to the ffprobe executable.

    Returns:
        MediaMetadata containing stream specifications, duration, and file stats.

    Raises:
        FileNotFoundError: If the media file or ffprobe executable does not exist.
        RuntimeError: If ffprobe returns an error or invalid JSON.
    """
    path_obj = Path(file_path).resolve()
    if not path_obj.is_file():
        raise FileNotFoundError(f"Media file does not exist: {path_obj}")

    try:
        stat_res = path_obj.stat()
        cache_key = (str(path_obj), stat_res.st_size, stat_res.st_mtime)
        if cache_key in _PROBE_CACHE:
            logger.debug("Cache hit for ffprobe: %s", path_obj)
            return _PROBE_CACHE[cache_key]
    except OSError:
        cache_key = None

    ffprobe_cmd = find_ffprobe_executable(ffprobe_bin)

    # "-v warning" (not "error") so that ffprobe's "Estimating duration from bitrate"
    # notice reaches stderr: it tells us the reported duration is only a guess.
    cmd = [
        ffprobe_cmd,
        "-v", "warning",
        "-show_entries",
        "format=format_name,start_time,duration,size,bit_rate:format_tags:"
        "stream=index,codec_type,codec_name,profile,start_time,sample_rate,channels,channel_layout,"
        "bits_per_raw_sample,bits_per_sample,sample_fmt,bit_rate,duration,duration_ts,time_base,nb_samples,"
        "width,height,r_frame_rate,pix_fmt,extradata:stream_disposition=attached_pic:stream_tags=DURATION",
        "-show_data",
        "-of", "json",
        str(path_obj),
    ]

    try:
        res = run_process(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=30,
        )
    except subprocess.TimeoutExpired as e:
        logger.error("ffprobe timed out probing %s: %s", path_obj, e)
        raise RuntimeError(f"ffprobe timed out while analyzing: {path_obj}") from e
    except OSError as e:
        logger.error("OS error executing ffprobe: %s", e)
        raise RuntimeError(f"Failed to execute ffprobe: {e}") from e

    if res.returncode != 0:
        err_msg = res.stderr.strip() or f"ffprobe exited with returncode {res.returncode}"
        logger.error("ffprobe failed on %s: %s", path_obj, err_msg)
        raise RuntimeError(f"ffprobe error reading '{path_obj.name}': {err_msg}")

    try:
        clean_stdout = res.stdout.replace("\x00", "")
        data = json.loads(clean_stdout, strict=False)
    except json.JSONDecodeError as e:
        logger.error("ffprobe returned invalid JSON for %s: %s", path_obj, e)
        raise RuntimeError(f"Invalid JSON returned by ffprobe for {path_obj.name}: {e}") from e

    fmt = data.get("format", {})
    format_name = fmt.get("format_name", "unknown")
    try:
        duration = float(fmt.get("duration", 0.0))
    except (ValueError, TypeError):
        duration = 0.0
    format_start = _parse_seconds(fmt.get("start_time"))

    stat_result = path_obj.stat()
    size_bytes = stat_result.st_size
    mtime = datetime.fromtimestamp(stat_result.st_mtime)

    # Attempt to extract recorded date
    recorder_date_str = extract_date_from_filename(path_obj, mtime)
    recorder_date: datetime | None = None
    try:
        recorder_date = datetime.strptime(recorder_date_str, "%Y.%m.%d")
    except ValueError:
        recorder_date = None

    audio_streams: list[AudioStreamInfo] = []
    video_streams: list[VideoStreamInfo] = []
    cover_streams: list[tuple[int, str]] = []
    first_length_is_its_end = False

    for s in data.get("streams", []):
        codec_type = s.get("codec_type")
        idx = int(s.get("index", 0))
        codec_name = s.get("codec_name", "unknown")

        if codec_type == "audio":
            sample_rate = int(s.get("sample_rate", 0))
            channels = int(s.get("channels", 0))
            channel_layout = s.get("channel_layout")
            sample_fmt = s.get("sample_fmt")

            # Determine bit depth from bits_per_raw_sample, bits_per_sample, sample_fmt, or codec name
            bits_per_raw = s.get("bits_per_raw_sample")
            bits_per_sample_raw = s.get("bits_per_sample")
            bits_per_sample: int | None = (
                int(bits_per_sample_raw)
                if bits_per_sample_raw and str(bits_per_sample_raw).isdigit()
                else None
            )

            bit_depth: int | None = None
            if not is_lossy_codec(codec_name):
                if bits_per_raw and str(bits_per_raw).isdigit() and int(bits_per_raw) > 0:
                    bit_depth = int(bits_per_raw)
                elif bits_per_sample and bits_per_sample > 0:
                    bit_depth = bits_per_sample
                elif sample_fmt:
                    clean_fmt = sample_fmt.lower().rstrip("p")
                    if clean_fmt == "u8":
                        bit_depth = 8
                    elif clean_fmt == "s16":
                        bit_depth = 16
                    elif clean_fmt == "s24":
                        bit_depth = 24
                    elif clean_fmt in ("s32", "flt"):
                        bit_depth = 32
                    elif clean_fmt == "dbl":
                        bit_depth = 64

                if bit_depth is None and "pcm_" in codec_name:
                    if "s16" in codec_name or "u16" in codec_name:
                        bit_depth = 16
                    elif "s24" in codec_name or "u24" in codec_name:
                        bit_depth = 24
                    elif "s32" in codec_name or "u32" in codec_name or "f32" in codec_name:
                        bit_depth = 32
                    elif "s64" in codec_name or "f64" in codec_name:
                        bit_depth = 64
                    elif "u8" in codec_name or "s8" in codec_name:
                        bit_depth = 8

            br_raw = s.get("bit_rate")
            bit_rate = int(br_raw) if br_raw and str(br_raw).isdigit() else None
            dur_raw = s.get("duration")
            stream_dur: float | None = None
            if dur_raw:
                try:
                    stream_dur = float(dur_raw)
                except (ValueError, TypeError):
                    stream_dur = None

            dur_ts_raw = s.get("duration_ts")
            nb_samples_raw = s.get("nb_samples")
            time_base = s.get("time_base")
            duration_ts: int | None = None
            if dur_ts_raw and str(dur_ts_raw).isdigit() and int(dur_ts_raw) > 0:
                duration_ts = int(dur_ts_raw)
            elif nb_samples_raw and str(nb_samples_raw).isdigit() and int(nb_samples_raw) > 0:
                duration_ts = int(nb_samples_raw)
            elif stream_dur is not None and sample_rate > 0:
                duration_ts = int(round(stream_dur * sample_rate))
            stream_start = _parse_seconds(s.get("start_time"))
            length_from_tag = stream_dur is None
            if length_from_tag:
                # Matroska keeps the length of a stream in a tag, if at all.
                stream_dur = _parse_duration_tag((s.get("tags") or {}).get("DURATION"))

            audio_streams.append(
                AudioStreamInfo(
                    index=idx,
                    codec_name=codec_name,
                    sample_rate=sample_rate,
                    channels=channels,
                    channel_layout=channel_layout,
                    bit_depth=bit_depth,
                    bits_per_sample=bits_per_sample,
                    sample_fmt=sample_fmt,
                    bit_rate=bit_rate,
                    duration=stream_dur,
                    duration_ts=duration_ts,
                    time_base=time_base,
                    extradata=_parse_hexdump(s.get("extradata")),
                    profile=s.get("profile") if s.get("profile") not in (None, "unknown") else None,
                    start_time=stream_start,
                )
            )
            if len(audio_streams) == 1 and length_from_tag and (stream_start or 0.0) > (format_start or 0.0):
                # FFmpeg writes the end of the stream into that tag, not its length (a sound
                # starting 0.5 s into a film with 8 s of sound says 8.5 s); measured below.
                first_length_is_its_end = True

        elif codec_type == "video":
            disp = s.get("disposition", {})
            is_attached_pic = bool(disp.get("attached_pic"))
            is_audio_container = path_obj.suffix.lower() in (
                ".flac", ".mp3", ".m4a", ".ogg", ".opus", ".wav", ".wma", ".aac", ".aiff", ".wv"
            )
            is_image_codec = codec_name.lower() in ("mjpeg", "png", "bmp", "gif")
            if is_attached_pic or (is_audio_container and is_image_codec):
                # Album cover / attached picture inside audio container is not a playable video stream
                cover_streams.append((idx, codec_name.lower()))
                continue

            width = int(s.get("width", 0))
            height = int(s.get("height", 0))
            r_frame_rate = s.get("r_frame_rate")
            pix_fmt = s.get("pix_fmt")
            fps: float | None = None
            if r_frame_rate and "/" in r_frame_rate:
                num, den = r_frame_rate.split("/")
                try:
                    den_val = float(den)
                    if den_val != 0:
                        fps = round(float(num) / den_val, 3)
                except (ValueError, ZeroDivisionError):
                    fps = None

            br_raw = s.get("bit_rate")
            bit_rate = int(br_raw) if br_raw and str(br_raw).isdigit() else None
            dur_raw = s.get("duration")
            stream_dur = None
            if dur_raw:
                try:
                    stream_dur = float(dur_raw)
                except (ValueError, TypeError):
                    stream_dur = None

            video_streams.append(
                VideoStreamInfo(
                    index=idx,
                    codec_name=codec_name,
                    width=width,
                    height=height,
                    r_frame_rate=r_frame_rate,
                    fps=fps,
                    pix_fmt=pix_fmt,
                    bit_rate=bit_rate,
                    duration=stream_dur,
                )
            )

    # Files without a seek index / Xing header (e.g. VBR MP3 from recorders and
    # streams): ffprobe guesses the duration from the first frame's bitrate, which is
    # often several percent off.  Measure the real audio stream length from its packets.
    if audio_streams and _DURATION_ESTIMATED_MARKER in (res.stderr or ""):
        first = audio_streams[0]
        measured = _measure_audio_stream_duration(ffprobe_cmd, path_obj, first.time_base, first.sample_rate)
        if measured is not None:
            measured_ts, measured_sec = measured
            logger.info(
                "ffprobe estimated duration of '%s' from bitrate (%.3f s); measured audio packets: %.3f s",
                path_obj.name, duration, measured_sec,
            )
            audio_streams[0] = dataclasses.replace(first, duration=measured_sec, duration_ts=measured_ts)
            if not video_streams:
                duration = measured_sec

    # A film without a stream length (Matroska without tags): its sound may be shorter than
    # the picture, and that is the length a cut can reach.  Measured from the end of its last
    # packet: Matroska rounds every packet to a millisecond, and 8 s of FLAC summed to 7.924 s.
    # ASF gives every stream the length of the whole file (a WMV with 2.5 s of sound said 4.0 s).
    length_is_the_file = "asf" in format_name.split(",")
    if audio_streams and video_streams and (not audio_streams[0].duration or first_length_is_its_end or length_is_the_file):
        first = audio_streams[0]
        end = _measure_audio_stream_end(ffprobe_cmd, path_obj)
        if end is not None and end > (first.start_time or 0.0):
            audio_streams[0] = dataclasses.replace(first, duration=end - (first.start_time or 0.0))
        if length_is_the_file:
            # The film ends with its last stream, not with the length of the ASF file (a WMV with
            # 4 s of picture and its sound from 0.454 s said 4.454 s: silence after the last frame).
            picture_end = _measure_audio_stream_end(ffprobe_cmd, path_obj, str(video_streams[0].index))
            ends = [e for e in (picture_end, end) if e is not None]
            if ends:
                duration = max(ends) - (format_start or 0.0)

    if audio_streams and "wav" in format_name.split(","):
        corrected = _stream_as_the_wav_header_says(path_obj, audio_streams[0])
        if corrected is not None:
            audio_streams[0] = corrected
            duration = corrected.duration or duration

    if not audio_streams and not video_streams:
        # e.g. lyrics: FFmpeg takes a damaged file that begins with "[" for them.
        raise RuntimeError(
            f"ffprobe error reading '{path_obj.name}': Invalid data found when processing input (no sound and no picture)"
        )

    meta = MediaMetadata(
        path=path_obj,
        format_name=format_name,
        duration=duration,
        size_bytes=size_bytes,
        audio_streams=tuple(audio_streams),
        video_streams=tuple(video_streams),
        recorder_date=recorder_date,
        mtime=mtime,
        wma_maker=_wma_maker(audio_streams, fmt.get("tags") or {}),
        cover_streams=tuple(cover_streams),
        start_time=format_start,
    )
    if cache_key is not None:
        _remember_probe(cache_key, meta)
    return meta


# Tags Microsoft's encoders write into a WMA file (Media Foundation, the Windows Media Format SDK).
_MICROSOFT_WMA_TAGS = ("mediafoundationversion", "wmfsdkversion", "wmfsdkneeded")


def _wma_maker(audio_streams: Sequence[AudioStreamInfo], tags: dict) -> str | None:
    """Who made a WMA v1/v2 file, by its metadata: "ffmpeg" (Lavf...), "microsoft", or None."""
    if not audio_streams or (audio_streams[0].codec_name or "").lower() not in ("wmav1", "wmav2"):
        return None
    keys = {str(k).lower(): str(v) for k, v in tags.items()}
    if any(k in keys for k in _MICROSOFT_WMA_TAGS):
        return "microsoft"
    if keys.get("encoder", "").startswith("Lavf"):
        return "ffmpeg"
    return None


def check_stream_compatibility(
    media_list: Sequence[MediaMetadata],
) -> CompatibilityReport:
    """Verifies whether all files in media_list share identical stream properties for concatenation.

    Compares stream counts and stream attributes for all audio and video tracks.
    """
    if len(media_list) <= 1:
        return CompatibilityReport(status=CompatibilityStatus.COMPATIBLE)

    differences: list[StreamDifference] = []
    baseline = media_list[0]

    for candidate in media_list[1:]:
        # Compare audio stream count
        if len(baseline.audio_streams) != len(candidate.audio_streams):
            differences.append(
                StreamDifference(
                    field_name="audio_stream_count",
                    file_a=baseline.path.name,
                    value_a=len(baseline.audio_streams),
                    file_b=candidate.path.name,
                    value_b=len(candidate.audio_streams),
                )
            )
        else:
            for i, (base_audio, cand_audio) in enumerate(
                zip(baseline.audio_streams, candidate.audio_streams)
            ):
                if base_audio.codec_name != cand_audio.codec_name:
                    differences.append(
                        StreamDifference(
                            field_name="audio_codec" if i == 0 else f"audio[{i}].codec_name",
                            file_a=baseline.path.name,
                            value_a=base_audio.codec_name,
                            file_b=candidate.path.name,
                            value_b=cand_audio.codec_name,
                        )
                    )
                if base_audio.sample_rate != cand_audio.sample_rate:
                    differences.append(
                        StreamDifference(
                            field_name="sample_rate" if i == 0 else f"audio[{i}].sample_rate",
                            file_a=baseline.path.name,
                            value_a=base_audio.sample_rate,
                            file_b=candidate.path.name,
                            value_b=cand_audio.sample_rate,
                        )
                    )
                if base_audio.channels != cand_audio.channels:
                    # Audio files with 1 (mono) and 2 (stereo) channels are compatible for merging
                    if not ({base_audio.channels, cand_audio.channels} <= {1, 2}):
                        differences.append(
                            StreamDifference(
                                field_name="channels" if i == 0 else f"audio[{i}].channels",
                                file_a=baseline.path.name,
                                value_a=base_audio.channels,
                                file_b=candidate.path.name,
                                value_b=cand_audio.channels,
                            )
                        )
                elif (
                    base_audio.channel_layout
                    and cand_audio.channel_layout
                    and base_audio.channel_layout != cand_audio.channel_layout
                ):
                    # The same number of channels, but other speakers: a copy joins them by number.
                    differences.append(
                        StreamDifference(
                            field_name="channel_layout" if i == 0 else f"audio[{i}].channel_layout",
                            file_a=baseline.path.name,
                            value_a=base_audio.channel_layout,
                            file_b=candidate.path.name,
                            value_b=cand_audio.channel_layout,
                        )
                    )
                if (
                    base_audio.bit_depth is not None
                    and cand_audio.bit_depth is not None
                    and base_audio.bit_depth != cand_audio.bit_depth
                ):
                    differences.append(
                        StreamDifference(
                            field_name="bit_depth" if i == 0 else f"audio[{i}].bit_depth",
                            file_a=baseline.path.name,
                            value_a=base_audio.bit_depth,
                            file_b=candidate.path.name,
                            value_b=cand_audio.bit_depth,
                        )
                    )

        # Compare video stream count
        if len(baseline.video_streams) != len(candidate.video_streams):
            differences.append(
                StreamDifference(
                    field_name="video_stream_count",
                    file_a=baseline.path.name,
                    value_a=len(baseline.video_streams),
                    file_b=candidate.path.name,
                    value_b=len(candidate.video_streams),
                )
            )
        else:
            for j, (base_video, cand_video) in enumerate(
                zip(baseline.video_streams, candidate.video_streams)
            ):
                if base_video.codec_name != cand_video.codec_name:
                    differences.append(
                        StreamDifference(
                            field_name="video_codec" if j == 0 else f"video[{j}].codec_name",
                            file_a=baseline.path.name,
                            value_a=base_video.codec_name,
                            file_b=candidate.path.name,
                            value_b=cand_video.codec_name,
                        )
                    )
                if (base_video.width, base_video.height) != (cand_video.width, cand_video.height):
                    differences.append(
                        StreamDifference(
                            field_name="resolution" if j == 0 else f"video[{j}].resolution",
                            file_a=baseline.path.name,
                            value_a=f"{base_video.width}x{base_video.height}",
                            file_b=candidate.path.name,
                            value_b=f"{cand_video.width}x{cand_video.height}",
                        )
                    )
                if (
                    base_video.fps is not None
                    and cand_video.fps is not None
                    and abs(base_video.fps - cand_video.fps) > 0.05
                ):
                    differences.append(
                        StreamDifference(
                            field_name="fps" if j == 0 else f"video[{j}].fps",
                            file_a=baseline.path.name,
                            value_a=base_video.fps,
                            file_b=candidate.path.name,
                            value_b=cand_video.fps,
                        )
                    )
                if (
                    base_video.pix_fmt is not None
                    and cand_video.pix_fmt is not None
                    and base_video.pix_fmt != cand_video.pix_fmt
                ):
                    differences.append(
                        StreamDifference(
                            field_name="pix_fmt" if j == 0 else f"video[{j}].pix_fmt",
                            file_a=baseline.path.name,
                            value_a=base_video.pix_fmt,
                            file_b=candidate.path.name,
                            value_b=cand_video.pix_fmt,
                        )
                    )

    status = (
        CompatibilityStatus.COMPATIBLE
        if not differences
        else CompatibilityStatus.INCOMPATIBLE
    )
    return CompatibilityReport(status=status, differences=tuple(differences))


compare_merge_compatibility = check_stream_compatibility
