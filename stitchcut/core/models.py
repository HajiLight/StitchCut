"""Domain data models and enums for StitchCut.

This module contains strictly typed dataclasses and enums representing
media files, stream specifications, time ranges, and processing tasks.
It must NOT contain localized UI text or import Qt GUI widgets.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Iterable
import uuid


class TaskType(Enum):
    """Type of processing task."""
    MERGE = "merge"
    CUT = "cut"


class TaskStatus(Enum):
    """Lifecycle status of a processing task."""
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


class CutMode(Enum):
    """Cut processing strategy."""
    ORIGINAL = "original"       # Lossless stream copy / direct PCM
    AUDIO_EXTRACT = "audio_extract"  # Extract or transcode audio track (-vn)

    @classmethod
    def from_saved(cls, value: object) -> CutMode:
        """The mode read from a saved file.  An unknown one, also the removed "video_exact"
        of earlier versions, is the original mode: the output format decides the rest."""
        try:
            return cls(value)
        except ValueError:
            return cls.ORIGINAL


class AudioOutputFormat(Enum):
    """Supported output audio format types."""
    ORIGINAL = "original"
    WAV = "wav"
    FLAC = "flac"
    MP3 = "mp3"
    M4A = "m4a"
    OPUS = "opus"
    OGG = "ogg"


class CompatibilityStatus(Enum):
    """Stream compatibility evaluation result."""
    COMPATIBLE = "compatible"
    INCOMPATIBLE = "incompatible"


class RangeWarningCode(Enum):
    """Structured code identifying a range parsing issue or warning."""
    INVERTED_RANGE = "inverted_range"
    OVERLAPPING_RANGE = "overlapping_range"
    EXCEEDS_DURATION = "exceeds_duration"
    UNPARSABLE_LINE = "unparsable_line"
    AMBIGUOUS_LINE = "ambiguous_line"
    INVALID_START_TIME = "invalid_start_time"
    INVALID_END_TIME = "invalid_end_time"
    NEGATIVE_TIME = "negative_time"
    DUPLICATE_RANGE = "duplicate_range"


LOSSY_AUDIO_CODECS: set[str] = {
    "mp3", "aac", "opus", "vorbis", "ogg", "wma", "wmav1", "wmav2",
    "ac3", "eac3", "dts", "mp2", "mp1", "amr_nb", "amr_wb",
}


def is_lossy_codec(codec_name: str | None) -> bool:
    """Returns True if the audio codec is lossy."""
    if not codec_name:
        return False
    return codec_name.lower().strip() in LOSSY_AUDIO_CODECS


PCM_CODECS_WAV_CAN_HOLD = frozenset(
    {"pcm_u8", "pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_s64le", "pcm_f32le", "pcm_f64le", "pcm_alaw", "pcm_mulaw"}
)


# What a file of each type holds when its extension tells the truth.  FFmpeg reads a file by its
# content, not by its name: an MP3 called .wav was copied into "result.wav" as MP3, and AAC
# called .mp3 made the MP3 muxer stop (-22).  Types not listed (MKA, W64, CAF, ...) hold anything.
_CODECS_BY_EXTENSION: dict[str, frozenset[str]] = {
    "wav": PCM_CODECS_WAV_CAN_HOLD,
    "mp3": frozenset({"mp3"}),
    "aac": frozenset({"aac"}),
    "m4a": frozenset({"aac", "alac"}),
    "opus": frozenset({"opus"}),
    "ogg": frozenset({"vorbis", "opus", "flac"}),
    "flac": frozenset({"flac"}),
    "wma": frozenset({"wmav1", "wmav2", "wmapro", "wmalossless"}),
    "ac3": frozenset({"ac3"}),
    "eac3": frozenset({"eac3"}),
    "wv": frozenset({"wavpack"}),
    **dict.fromkeys(("aiff", "aif", "aifc"), frozenset(
        {"pcm_s8", "pcm_s16be", "pcm_s24be", "pcm_s32be", "pcm_f32be", "pcm_f64be", "pcm_alaw", "pcm_mulaw"}
    )),
}


def extension_fits_content(extension: str, codec_name: str | None) -> bool:
    """False when a file's extension ("wav", ".mp3") names another format than the codec inside it."""
    ext = extension.lower().lstrip(".")
    codec = (codec_name or "").lower()
    if ext == "wav" and is_block_coded(codec):
        return True  # ADPCM, GSM, G.723: real WAV files, converted to PCM (see can_join_by_copy)
    allowed = _CODECS_BY_EXTENSION.get(ext)
    return allowed is None or codec in allowed


def is_block_coded(codec_name: str | None) -> bool:
    """Sound stored in blocks of fixed size, the decoder returns even the last one whole."""
    codec = (codec_name or "").lower()
    return codec.startswith("adpcm_") or codec in ("gsm_ms", "g723_1")


class _BitReader:
    """Reads a byte string bit by bit, most significant bit first."""

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._pos = 0

    def left(self) -> int:
        return len(self._data) * 8 - self._pos

    def read(self, count: int) -> int:
        if count > self.left():
            raise ValueError("AAC audio config ends early")
        value = 0
        for _ in range(count):
            byte = self._data[self._pos // 8]
            value = (value << 1) | ((byte >> (7 - self._pos % 8)) & 1)
            self._pos += 1
        return value


_AAC_SAMPLE_RATES = (96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350)
# Object types whose config is the GASpecificConfig (AAC Main, LC, SSR, LTP, Scalable, TwinVQ).
_AAC_GA_OBJECT_TYPES = (1, 2, 3, 4, 6, 7)


def _aac_object_type(bits: _BitReader) -> int:
    kind = bits.read(5)
    return 32 + bits.read(6) if kind == 31 else kind


def _aac_sample_rate(bits: _BitReader) -> int:
    index = bits.read(4)
    if index == 15:
        return bits.read(24)
    return _AAC_SAMPLE_RATES[index] if index < len(_AAC_SAMPLE_RATES) else -index


def _aac_audio_config(data: bytes) -> tuple:
    """(object type, core rate, channels, frame length, SBR, SBR rate, PS) of an AAC
    AudioSpecificConfig (ISO/IEC 14496-3, 1.6.2.1).

    HE-AAC (SBR, PS) is told either by the object type (5, 29) or by an extension after the
    main config, which ffprobe still reports as profile "LC".  The same config can be written
    in 2 bytes or with an explicit "no SBR" extension (FFmpeg's encoder), so the bytes alone
    are not compared.  ValueError for a config this does not read (e.g. with its own channel
    elements).
    """
    bits = _BitReader(data)
    kind = _aac_object_type(bits)
    rate = _aac_sample_rate(bits)
    channels = bits.read(4)
    sbr = ps = False
    sbr_rate: int | None = None
    if kind in (5, 29):
        sbr, ps = True, kind == 29
        sbr_rate = _aac_sample_rate(bits)
        kind = _aac_object_type(bits)
    if kind not in _AAC_GA_OBJECT_TYPES or channels == 0:
        raise ValueError("AAC audio config not read here")
    frame_length = bits.read(1)
    if bits.read(1):  # dependsOnCoreCoder
        bits.read(14)
    extension = bits.read(1)
    if kind == 6:
        bits.read(3)
    if extension:
        raise ValueError("AAC audio config not read here")
    if not sbr and bits.left() >= 16 and bits.read(11) == 0x2B7 and _aac_object_type(bits) == 5:
        sbr = bool(bits.read(1))
        if sbr:
            sbr_rate = _aac_sample_rate(bits)
            if bits.left() >= 12 and bits.read(11) == 0x548:
                ps = bool(bits.read(1))
    return (kind, rate, channels, frame_length, sbr, sbr_rate, ps)


def _decoder_setup(stream: AudioStreamInfo) -> object:
    """What a decoder must get from the file's header to read its packets; None: nothing here.

    A copy keeps the header of the first file, so all files must agree on this.  ALAC also
    keeps its largest frame size and average bitrate there; they differ from file to file
    and do not change how packets are read, so they are left out.  AAC: the profile and the
    audio config.  HE-AAC packets read with the header of AAC-LC (or the other way round)
    end in an FFmpeg error or a result of the wrong length.  Opus: the output gain.
    """
    codec = (stream.codec_name or "").lower()
    data = stream.extradata
    if codec == "aac":
        if not data:
            return stream.profile
        try:
            return stream.profile, _aac_audio_config(data)
        except ValueError:
            return stream.profile, data
    if data is None:
        return None
    if codec == "opus" and data[:8] == b"OpusHead":
        # The output gain (bytes 16-17), e.g. written by tools that level loudness: the decoder
        # applies the gain of the first file to every packet of a copy.
        return data[16:18]
    if codec == "alac":
        cookie = data[12:] if data[4:8] == b"alac" else data
        return cookie[:12] + cookie[20:24]
    return None


def wma_frame_samples(codec_name: str | None, sample_rate: int) -> int:
    """Samples in a frame of WMA v1/v2, as FFmpeg's ff_wma_get_frame_len_bits."""
    if sample_rate <= 16000:
        return 512
    if sample_rate <= 22050 or ((codec_name or "").lower() == "wmav1" and sample_rate <= 32000):
        return 1024
    return 2048


def ffmpeg_wma_delay(meta: MediaMetadata | None) -> int:
    """Samples of encoder delay to cut from a WMA made by FFmpeg when it is read with all its frames.

    FFmpeg's WMA decoder leaves out the first two frames of a file, as Microsoft's encoder puts
    two frames of delay in front of the sound.  FFmpeg's own encoder puts a frame less three
    samples there (measured, 8 to 48 kHz, mono and stereo), so a file it made lost the first
    frame of its sound (46 ms at 44.1 kHz).  Such a file is read with every frame
    (``-flags2 +skip_manual``) and this many samples are cut.  0 for any other file.
    """
    audio = meta.primary_audio if meta is not None else None
    if meta is None or meta.wma_maker != "ffmpeg" or audio is None or (audio.codec_name or "").lower() not in ("wmav1", "wmav2"):
        return 0
    return wma_frame_samples(audio.codec_name, audio.sample_rate) - 3


def unknown_wma_maker(meta: MediaMetadata | None) -> bool:
    """A WMA v1/v2 file whose metadata says neither FFmpeg nor Microsoft."""
    audio = meta.primary_audio if meta is not None else None
    return bool(audio and (audio.codec_name or "").lower() in ("wmav1", "wmav2") and meta.wma_maker is None)


# Containers of the MP4 family: one edit list for the whole file.
MP4_CONTAINERS = frozenset({"m4a", "m4b", "mp4", "mov", "3gp"})


def aac_joined_in_mp4(streams: Iterable[AudioStreamInfo], container: str | None) -> bool:
    """AAC from two or more files copied into one MP4 (M4A) file.

    Each AAC file starts with the encoder delay and ends with the padding of its last frame;
    its own edit list hides both.  A copy has one edit list, for the start and the end of the
    whole: every joint kept about 44 ms of silence, and the header did not match the samples
    (200 files of 1 s: 200.02 s in the header, 208.96 s of samples).  So it is encoded again.
    """
    streams = list(streams)
    return (
        (container or "").lower().lstrip(".") in MP4_CONTAINERS
        and len(streams) > 1
        and any((s.codec_name or "").lower() == "aac" for s in streams)
    )


def can_join_by_copy(streams: Iterable[AudioStreamInfo], container: str | None = None) -> bool:
    """False when equal stream parameters still do not allow copying the streams together.

    ``container``: the file type of the result, when known (see ``aac_joined_in_mp4``).

    Every Vorbis file carries its own coding tables in its header.  A copy keeps the tables
    of the first file, so the next ones decode to noise or near silence, and the length in
    the header of the copy is wrong even when the settings of all files are equal.
    ALAC has the same weakness when its coding settings differ.  Block-coded sound would keep
    the unused end of each last block as a gap at the joint.  Every WavPack block carries the
    number of its first sample: copied, the blocks of the next file count from zero again
    (FFmpeg: "non monotonically increasing dts"), so WavPack is encoded again, losslessly.
    """
    streams = list(streams)
    if any(
        (s.codec_name or "").lower() in ("vorbis", "wavpack") or s.decoder_override or is_block_coded(s.codec_name)
        for s in streams
    ) or aac_joined_in_mp4(streams, container):
        return False
    return len({_decoder_setup(s) for s in streams}) <= 1


def format_user_friendly_codec(codec_name: str | None, bit_depth: int | None = None) -> str:
    """Returns a clean, human-readable display name for audio/video codecs and formats."""
    if not codec_name:
        return "Unknown"
    c = codec_name.lower().strip()
    if c == "pcm_s16le":
        return "WAV (16-bit)"
    if c == "pcm_s24le":
        return "WAV (24-bit)"
    if c == "pcm_s32le":
        return "WAV (32-bit)"
    if c == "pcm_f32le":
        return "WAV (32-bit float)"
    if c.startswith("pcm_") and c.endswith("be"):
        # Big endian: AIFF, or RIFX, not a usual WAV.
        return f"PCM ({bit_depth}-bit)" if bit_depth else "PCM"
    if c.startswith("pcm_"):
        return f"WAV ({bit_depth}-bit)" if bit_depth else "WAV (PCM)"
    if c == "wav":
        return f"WAV ({bit_depth}-bit)" if bit_depth else "WAV"
    if c == "flac":
        return "FLAC"
    if c in ("mp3", "libmp3lame"):
        return "MP3"
    if c in ("opus", "libopus"):
        return "OPUS"
    if c in ("vorbis", "libvorbis", "ogg"):
        return "OGG"
    if c == "aac":
        return "AAC"
    if c == "m4a":
        return "M4A"
    if c == "alac":
        return "ALAC"
    if c == "wavpack":
        return "WavPack"
    if c in ("wma", "wmav1", "wmav2"):
        return "WMA"
    if c in ("ac3", "libac3"):
        return "AC-3"
    if c in ("eac3", "libeac3"):
        return "E-AC-3"
    if c in ("h264", "libx264"):
        return "H.264"
    if c in ("hevc", "h265", "libx265"):
        return "H.265"
    if c in ("vp9", "libvpx-vp9"):
        return "VP9"
    if c in ("av1", "libsvtav1", "libaom-av1"):
        return "AV1"
    return c.upper()


@dataclass(frozen=True)
class AudioStreamInfo:
    """Details of an audio stream inside a media container."""
    index: int
    codec_name: str
    sample_rate: int
    channels: int
    channel_layout: str | None = None
    bit_depth: int | None = None
    bits_per_sample: int | None = None
    sample_fmt: str | None = None
    bit_rate: int | None = None
    duration: float | None = None
    duration_ts: int | None = None  # Raw duration in time_base units
    time_base: str | None = None    # Stream time_base e.g. "1/44100" or "1/14112000"
    extradata: bytes | None = None  # Decoder setup stored in the header of the file
    profile: str | None = None  # ffprobe's profile of the codec, e.g. "LC" or "HE-AAC" for AAC
    # FFmpeg misreads this file's header; it must be told how to decode it (see probe_media_file).
    decoder_override: str | None = None
    start_time: float | None = None  # seconds, on the clock of the container

    def calculate_samples(self, target_sample_rate: int | None = None) -> int:
        """Calculates exact audio samples, correctly converting duration_ts with time_base.

        If target_sample_rate is specified, scales the sample count to target frequency.
        """
        sr = target_sample_rate if (target_sample_rate and target_sample_rate > 0) else self.sample_rate
        if sr <= 0:
            return 0

        # 1. If time_base is provided (e.g. "1/14112000") and duration_ts is given
        if self.time_base and "/" in self.time_base and self.duration_ts is not None:
            try:
                num_s, den_s = self.time_base.split("/", 1)
                num, den = float(num_s), float(den_s)
                if den > 0:
                    dur_sec = self.duration_ts * (num / den)
                    return int(round(dur_sec * sr))
            except (ValueError, ZeroDivisionError):
                pass

        # 2. If duration in seconds is provided
        if self.duration is not None and self.duration > 0:
            return int(round(self.duration * sr))

        # 3. Fallback: if duration_ts is provided and stream has sample_rate
        if self.duration_ts is not None and self.duration_ts > 0:
            if self.sample_rate > 0:
                return int(round(self.duration_ts * (sr / self.sample_rate)))
            return self.duration_ts

        return 0


@dataclass(frozen=True)
class VideoStreamInfo:
    """Details of a video stream inside a media container."""
    index: int
    codec_name: str
    width: int
    height: int
    r_frame_rate: str | None = None
    fps: float | None = None
    pix_fmt: str | None = None
    bit_rate: int | None = None
    duration: float | None = None


@dataclass(frozen=True)
class MediaMetadata:
    """Complete metadata for an analyzed audio or video file."""
    path: Path
    format_name: str
    duration: float
    size_bytes: int
    audio_streams: tuple[AudioStreamInfo, ...] = field(default_factory=tuple)
    video_streams: tuple[VideoStreamInfo, ...] = field(default_factory=tuple)
    recorder_date: datetime | None = None
    mtime: datetime = field(default_factory=datetime.now)
    # WMA only: "ffmpeg" or "microsoft" by the metadata of the file, None when it does not say.
    wma_maker: str | None = None
    # Cover art of an audio file (not in video_streams): (stream index, codec), e.g. (1, "mjpeg").
    cover_streams: tuple[tuple[int, str], ...] = field(default_factory=tuple)
    start_time: float | None = None  # seconds: where the container's clock begins (its first stream)

    @property
    def has_audio(self) -> bool:
        return len(self.audio_streams) > 0

    @property
    def has_video(self) -> bool:
        return len(self.video_streams) > 0

    @property
    def primary_audio(self) -> AudioStreamInfo | None:
        return self.audio_streams[0] if self.audio_streams else None

    @property
    def primary_video(self) -> VideoStreamInfo | None:
        return self.video_streams[0] if self.video_streams else None

    @property
    def sound_delay(self) -> float:
        """Seconds from the start of a film to its first sound (0 for a file without picture).

        FFmpeg seeks a film on its own clock, so a range of a film is a range of what is heard
        with the picture: a sound that starts 0.5 s late starts 0.5 s into the range.
        """
        audio = self.primary_audio
        if not self.video_streams or audio is None or audio.start_time is None:
            return 0.0
        return max(0.0, audio.start_time - (self.start_time or 0.0))

    @property
    def sound_duration(self) -> float:
        """Where the sound ends.  The sound of a film can be shorter than its picture, which is
        what the length of the container follows; it can also start later than the picture."""
        audio = self.primary_audio
        if self.video_streams and audio is not None and audio.duration and audio.duration > 0:
            return self.sound_delay + audio.duration
        return self.duration

    @property
    def cut_end(self) -> float:
        """How far a cut can reach: the end of a film, the end of the sound of any other file.

        A cut of a film keeps the time of the film: where the film has no sound (its sound
        starts after the picture or ends before it) the cut has silence.
        """
        if self.video_streams and self.primary_audio is not None:
            return max(self.duration, self.sound_duration)
        return self.sound_duration


@dataclass(frozen=True)
class StreamDifference:
    """Discrepancy detected between two media files during compatibility check."""
    field_name: str
    file_a: str
    value_a: Any
    file_b: str
    value_b: Any


@dataclass(frozen=True)
class CompatibilityReport:
    """Report on stream compatibility across a list of media files."""
    status: CompatibilityStatus
    differences: tuple[StreamDifference, ...] = field(default_factory=tuple)

    @property
    def is_compatible(self) -> bool:
        return self.status == CompatibilityStatus.COMPATIBLE


@dataclass(frozen=True)
class TimeRange:
    """A time interval for slicing."""
    start_seconds: float
    end_seconds: float | None = None  # None indicates slicing until end of file
    is_to_end: bool = False
    label: str | None = None

    def __post_init__(self) -> None:
        if self.start_seconds < 0:
            raise ValueError(f"start_seconds cannot be negative: {self.start_seconds}")
        if not self.is_to_end and self.end_seconds is not None:
            if self.end_seconds <= self.start_seconds:
                raise ValueError(
                    f"end_seconds ({self.end_seconds}) must be greater than start_seconds ({self.start_seconds})"
                )

    def get_duration(self, total_duration: float | None = None) -> float | None:
        """Returns the duration of the range in seconds, or None if end is unbounded."""
        if self.end_seconds is not None:
            return max(0.0, self.end_seconds - self.start_seconds)
        if total_duration is not None:
            return max(0.0, total_duration - self.start_seconds)
        return None


@dataclass(frozen=True)
class MP3Config:
    """Configuration parameters for MP3 encoding."""
    bitrate_kbps: int = 192
    vbr: bool = False
    channels: str | int | None = "original"  # "original", "mono", "stereo", 1, 2
    sample_rate: int | None = None

    def __post_init__(self) -> None:
        if not (32 <= self.bitrate_kbps <= 320):
            raise ValueError(f"MP3 bitrate must be between 32 and 320 kbps, got {self.bitrate_kbps}")
        valid_channels = (None, 1, 2, "1", "2", "original", "mono", "stereo")
        if self.channels not in valid_channels:
            raise ValueError(f"Invalid MP3 channels: {self.channels}. Expected one of {valid_channels}")


@dataclass(frozen=True)
class AACConfig:
    """Configuration parameters for AAC/M4A encoding."""
    bitrate_kbps: int = 192

    def __post_init__(self) -> None:
        if not (64 <= self.bitrate_kbps <= 256):
            raise ValueError(f"AAC bitrate must be between 64 and 256 kbps, got {self.bitrate_kbps}")


@dataclass(frozen=True)
class AudioOutputConfig:
    """Output configuration for audio transcodes or extractions."""
    format: AudioOutputFormat
    mp3_config: MP3Config = field(default_factory=MP3Config)
    aac_config: AACConfig = field(default_factory=AACConfig)


@dataclass(frozen=True)
class MergeTaskConfig:
    """Parameters defining a file concatenation task."""
    input_paths: tuple[Path, ...]
    output_path: Path
    reencode_flac: bool = True
    target_format: str = "auto"
    use_filter_complex: bool = False
    conversion_plan_text: str | None = None


@dataclass(frozen=True)
class CutTaskConfig:
    """Parameters defining a slicing/cutting task."""
    source_path: Path
    time_range: TimeRange
    output_path: Path
    cut_mode: CutMode = CutMode.ORIGINAL
    output_config: AudioOutputConfig = field(
        default_factory=lambda: AudioOutputConfig(format=AudioOutputFormat.ORIGINAL)
    )


@dataclass
class TaskItem:
    """Task queued or executed in StitchCut queue manager."""
    task_id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    task_type: TaskType = TaskType.CUT
    source_description: str = ""
    target_description: str = ""
    status: TaskStatus = TaskStatus.PENDING
    merge_config: MergeTaskConfig | None = None
    cut_config: CutTaskConfig | None = None
    progress: float = 0.0
    error_message: str | None = None
    output_path: Path | None = None
    created_at: datetime = field(default_factory=datetime.now)
    completed_at: datetime | None = None
    ffmpeg_command: list[str] = field(default_factory=list)
    stderr_log: str = ""
    name: str = ""
    conversion_plan_text: str | None = None
    verification_level: str | None = None
    # Files the running task makes for its own use, saved before FFmpeg starts: what a later start
    # may remove if the program was killed.  Nothing else may ever be removed.
    temp_files: list[str] = field(default_factory=list)
    # Saved just before the checked result gets its final name: {"path", "size", "verification_level"}.
    # After a kill at that moment the next start finds the finished file by it.
    result_being_saved: dict | None = None

    def __post_init__(self) -> None:
        if self.name and not self.source_description:
            self.source_description = self.name
        if not self.task_id:
            self.task_id = uuid.uuid4().hex[:8]
