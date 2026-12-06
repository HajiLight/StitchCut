"""FFmpeg command construction for concatenation and slicing operations.

- FLAC merge: encoded again (-c:a flac), so FFmpeg writes a STREAMINFO header with the
  real sample count of the whole result (a copied header keeps the first file's length).
- WAV merge: uses -c:a copy -rf64 auto (supporting files >4 GB).
- WAV cut: preserves original bit-depth/PCM codec (e.g. pcm_s24le, pcm_s32le, pcm_f32le)
  instead of hardcoding pcm_s16le.
- MP4/M4A: uses -movflags +faststart.
- Lossless cut vs audio extraction (-vn).
- When cutting to end of file (is_to_end=True), does not append -t flag.
- Concat manifest safety: rejects paths with newline characters.
- Always injects -progress pipe:1 -nostats for machine-readable progress tracking.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import logging
import math
from pathlib import Path
import re
import subprocess
from typing import Sequence
import uuid

from stitchcut.core.audio_metadata import (
    FFprobeNotFoundError,
    compare_merge_compatibility,
    probe_media_file,
    probe_wav_fast,
)
from stitchcut.core.paths import get_app_data_dir
from stitchcut.core.process_utils import run_process
from stitchcut.services.audio_validator import codec_frame_samples
from stitchcut.services.conversion_plan import (
    ConversionPlan,
    build_conversion_plan,
    channel_limit_for,
    cut_rate_problem,
    cut_vorbis_quality,
    layout_for_encoder,
    too_many_channels_sentence,
    unsupported_rate_sentence,
    low_rate_wma_file,
    low_rate_wma_sentence,
)
from stitchcut.core.models import (
    AudioOutputFormat,
    AudioStreamInfo,
    CutMode,
    CutTaskConfig,
    MediaMetadata,
    MergeTaskConfig,
    TaskType,
    PCM_CODECS_WAV_CAN_HOLD,
    can_join_by_copy,
    ffmpeg_wma_delay,
    is_block_coded,
    is_lossy_codec,
    extension_fits_content,
)

logger = logging.getLogger(__name__)


# Duration used for a synthesised silent track when a file without audio has no
# numeric duration in its container.
_SILENT_TRACK_FALLBACK_SEC = 1.0

_VIDEO_OUTPUT_EXTENSIONS = frozenset({".mp4", ".mkv", ".mov", ".avi", ".webm"})


class MergeInputUnreadableError(RuntimeError):
    """A merge input could not be read by ffprobe, so no merge command is built.

    An unreadable file is an error, never "a file without audio": replacing it with
    silence (or silently leaving it out of the concat list) would produce a merge that
    lacks that file's content.
    """

    def __init__(self, path: Path, reason: str, language: str | None = None) -> None:
        if language is None:
            from stitchcut.i18n.catalog import get_application_language
            language = get_application_language()
        self.path = path
        self.reason = reason
        if language == "pl":
            message = (
                f"Nie można odczytać pliku wejściowego '{path.name}', scalanie nie zostało uruchomione.\n"
                f"Przyczyna (ffprobe): {reason}\n"
                f"Plik: {path}"
            )
        else:
            message = (
                f"Cannot read input file '{path.name}'; the merge was not started.\n"
                f"Reason (ffprobe): {reason}\n"
                f"File: {path}"
            )
        super().__init__(message)


def _user_text(polish: str, english: str) -> str:
    from stitchcut.i18n.catalog import get_application_language

    return polish if get_application_language() == "pl" else english


# After a cut the first frame is a few samples long; FLAC takes its block size from it ("invalid
# block size: 3"), so the frames are made whole again (the samples themselves stay, no padding).
_WHOLE_FRAMES = "asetnsamples=n=1024:p=0"


def _real_samples_filter(meta: MediaMetadata) -> str:
    """Leaves only the recording: of a block-coded file without the unused end of its last block,
    of a WMA made by FFmpeg without its encoder delay (see ``ffmpeg_wma_delay``)."""
    delay = ffmpeg_wma_delay(meta)
    if delay:
        return f"atrim=start_sample={delay},asetpts=PTS-STARTPTS,{_WHOLE_FRAMES},"
    audio = meta.primary_audio
    if audio is None or not is_block_coded(audio.codec_name) or audio.sample_rate <= 0:
        return ""
    samples = audio.calculate_samples(audio.sample_rate)
    return f"atrim=end_sample={samples}," if samples > 0 else ""


# Tags that describe the sound of one file: its loudness (ReplayGain, R128, iTunNORM), its
# length (TLEN) and its encoder delay (iTunSMPB).  FFmpeg gives a merge the tags of the first
# file, so a player that levels loudness turned every other file down or up by the gain of the
# first (measured: -9.9 dB).  An empty value removes a tag, whatever its case; the other tags stay.
_ONE_FILE_TAGS = (
    "REPLAYGAIN_TRACK_GAIN", "REPLAYGAIN_TRACK_PEAK", "REPLAYGAIN_TRACK_RANGE",
    "REPLAYGAIN_ALBUM_GAIN", "REPLAYGAIN_ALBUM_PEAK", "REPLAYGAIN_ALBUM_RANGE",
    "REPLAYGAIN_REFERENCE_LOUDNESS", "R128_TRACK_GAIN", "R128_ALBUM_GAIN",
    "iTunNORM", "iTunSMPB", "TLEN",
)


def _one_file_tags_removed() -> list[str]:
    """Output options removing _ONE_FILE_TAGS from the file and from its audio stream (Ogg, Opus)."""
    args: list[str] = []
    for key in _ONE_FILE_TAGS:
        args.extend(["-metadata", f"{key}=", "-metadata:s:a", f"{key}="])
    return args


def _copies_audio(args: list[str]) -> bool:
    return any(option in ("-c", "-c:a") and value == "copy" for option, value in zip(args, args[1:]))


def _input_args(path: Path, meta: MediaMetadata | None) -> list[str]:
    """``-i`` for one input, naming the decoder when FFmpeg misreads the file's header."""
    audio = meta.primary_audio if meta else None
    if audio is not None and audio.decoder_override:
        return ["-c:a", audio.decoder_override, "-i", str(path)]
    if ffmpeg_wma_delay(meta):
        # Every frame, the delay is cut in the filter (_real_samples_filter, _wma_cut_filter).
        return ["-flags2", "+skip_manual", "-i", str(path)]
    return ["-i", str(path)]


def _silent_track_duration(meta: MediaMetadata) -> float:
    """Returns how long a synthetic silent track should be for an input without audio.

    Prefers the probed duration of the input itself so the replacement stream stays
    time-aligned with the real file instead of silently truncating or padding it.
    """
    if meta.duration and meta.duration > 0:
        return float(meta.duration)
    logger.warning(
        "Input %s has no audio stream and an unknown duration; using %.1f s of silence.",
        meta.path,
        _SILENT_TRACK_FALLBACK_SEC,
    )
    return _SILENT_TRACK_FALLBACK_SEC


def _silent_track_source(plan: ConversionPlan, meta: MediaMetadata) -> str:
    """Filter source replacing the audio of an input that really has no audio stream."""
    return (
        f"anullsrc=channel_layout={plan.get_channel_layout()}:sample_rate={plan.target_sample_rate},"
        f"atrim=duration={_silent_track_duration(meta):.6f}"
    )


def _tracks_by_position(metas: Sequence[MediaMetadata]) -> list[list[AudioStreamInfo]]:
    """The first audio tracks of all files, the second ones, ...: a copy joins a track only
    with the tracks in its place, so only they must share a decoder header (a mono and a 5.1
    track of one file never do)."""
    tracks: list[list[AudioStreamInfo]] = []
    for meta in metas:
        for i, audio in enumerate(meta.audio_streams):
            if i == len(tracks):
                tracks.append([])
            tracks[i].append(audio)
    return tracks


def _can_join_without_filter(metas: Sequence[MediaMetadata], out_ext: str) -> bool:
    """True when the concat demuxer may read the inputs as one continuous stream.

    Stricter than ``compare_merge_compatibility``: that report treats mono and stereo
    as compatible, but the demuxer would read the samples of a stereo file with the
    channel count of the first file.  The demuxer gives a single decoder all packets, so
    AAC joined into M4A goes through the filter: one decoder per file, each with the edit
    list of its file (see ``aac_joined_in_mp4``).  A video result keeps its copy.
    """
    channel_counts = {tuple(a.channels for a in m.audio_streams) for m in metas}
    container = None if out_ext in _VIDEO_OUTPUT_EXTENSIONS and any(m.video_streams for m in metas) else out_ext
    return (
        len(channel_counts) <= 1
        and all(can_join_by_copy(track, container) for track in _tracks_by_position(metas))
        and compare_merge_compatibility(metas).is_compatible
    )


# The format the user chose in the window, named after the encoder this module writes
# into the command for it (and the codec_map of the conversion plan).  PCM encoders are
# part of every FFmpeg build; they are named after their container below.
ENCODER_FORMAT_NAMES = {
    "libmp3lame": "MP3",
    "aac": "M4A (AAC)",
    "alac": "M4A (ALAC)",
    "libopus": "OPUS",
    "libvorbis": "OGG (Vorbis)",
    "flac": "FLAC",
    "wmav2": "WMA",
    "ac3": "AC3",
    "eac3": "E-AC3",
    "wavpack": "WavPack (WV)",
    "libx264": "MP4 (H.264)",
}


def encoder_format_name(encoder: str) -> str:
    """The format name of the window for an FFmpeg encoder; an unknown encoder keeps its own name."""
    if encoder.startswith("pcm_"):
        return "AIFF" if encoder.endswith("be") else "WAV"
    return ENCODER_FORMAT_NAMES.get(encoder, encoder)


@dataclass(frozen=True)
class FFmpegCommand:
    """Represents a generated FFmpeg command invocation."""
    args: list[str]
    # Temporary input-list file written for this command (concat demuxer list or, for
    # very large merges, the filter script; for a cut the ffmetadata file of its cover);
    # removed when the task ends.
    concat_file_path: Path | None = None
    expected_duration: float | None = None
    temp_output_path: Path | None = None
    task_type: TaskType | None = None
    input_paths: tuple[Path, ...] = ()
    conversion_plan: ConversionPlan | None = None
    conversion_plan_text: str | None = None
    # The audio packets of the sources reach the result unchanged (not for WAV: its samples are
    # compared directly and its packet borders do not stay).
    stream_copied: bool = False
    cut_start_seconds: float | None = None


def generate_concat_file(input_paths: Sequence[Path], directory: Path) -> Path:
    """Generates an FFmpeg concat demuxer file with properly escaped paths.

    Uses POSIX style paths and single quote escaping to prevent errors across
    Windows and Linux. Rejects paths with newlines to prevent manifest injection/corruption.
    """
    if directory.exists() and not directory.is_dir():
        raise ValueError(f"Directory path points to an existing file: {directory}")
    directory.mkdir(parents=True, exist_ok=True)
    unique_id = uuid.uuid4().hex[:8]
    concat_file = directory / f"concat_{unique_id}.txt"

    lines = []
    for p in input_paths:
        path_str = str(p)
        if "\n" in path_str or "\r" in path_str:
            raise ValueError(f"Input path cannot contain newline characters: {path_str!r}")
        resolved = p.resolve()
        posix_path = resolved.as_posix().replace("'", "'\\''")
        lines.append(f"file '{posix_path}'\n")

    concat_file.write_text("".join(lines), encoding="utf-8")
    return concat_file


# Longest command line CreateProcess accepts is 32 767 characters; keep a margin.
_MAX_COMMAND_LINE = 32000


def _escape_filtergraph_path(path: Path | str) -> str:
    """Escapes a file path for use as a filter option value inside a filter graph.

    Two levels (FFmpeg "filtergraph escaping"): the option value is single-quoted (so
    the drive colon and spaces need nothing) and the graph level then escapes
    ``\\ ' [ ] , ;``.  Forward slashes avoid backslash escaping of Windows paths.
    """
    value = str(path).replace("\\", "/")
    quoted = "'" + value.replace("'", "'\\''") + "'"
    return re.sub(r"([\\'\[\],;])", r"\\\1", quoted)


def _build_long_audio_filter_merge(
    config: MergeTaskConfig,
    ffmpeg_bin: str,
    meta_by_path: dict[Path, MediaMetadata],
    plan: ConversionPlan,
    final_output: Path,
    out_ext: str,
    temp_dir: Path | None,
    expected_duration: float | None,
    output_args: list[str],
) -> FFmpegCommand:
    """Audio merge whose inputs are opened by ``amovie`` sources inside a filter script.

    Used when one ``-i`` per input would exceed the Windows command-line limit and the
    inputs cannot use the concat demuxer (different sample rates, codecs, ...).  The
    command line then stays short whatever the number of files.
    """
    convert = plan.get_input_conversion_filter()
    if any(ffmpeg_wma_delay(m) for m in meta_by_path.values()):
        # amovie takes no decoder options, and such a file would lose its first frame.
        raise ValueError(
            _user_text(
                "Za dużo plików na jedno scalanie, a wśród nich są pliki WMA zrobione programem opartym na FFmpeg. Scal je w mniejszych grupach.",
                "Too many files for one merge, and some of them are WMA files made by a program based on FFmpeg. Merge them in smaller groups.",
            )
        )
    if any(m.primary_audio and m.primary_audio.decoder_override for m in meta_by_path.values()):
        # amovie cannot be told how to decode, and such a file would turn into noise.
        raise ValueError(
            _user_text(
                "Za dużo plików na jedno scalanie, a wśród nich są pliki WAV o nietypowym nagłówku. Scal je w mniejszych grupach.",
                "Too many files for one merge, and some of them are WAV files with an unusual header. Merge them in smaller groups.",
            )
        )
    parts: list[str] = []
    labels: list[str] = []
    for i, p in enumerate(config.input_paths):
        m = meta_by_path[p]
        # "a:0": the track the file list shows; amovie alone would take the "best" one.
        source = (
            f"amovie={_escape_filtergraph_path(p)}:streams={_escape_filtergraph_path('a:0')}"
            if m.audio_streams
            else _silent_track_source(plan, m)
        )
        parts.append(f"{source},{_real_samples_filter(m)}{plan.get_input_channel_filter(m.primary_audio, i)}{convert}[s{i}]")
        labels.append(f"[s{i}]")
    graph = ";\n".join(parts) + ";\n" + "".join(labels) + f"concat=n={len(labels)}:v=0:a=1[aout]"

    work_dir = temp_dir or config.output_path.parent
    work_dir.mkdir(parents=True, exist_ok=True)
    script = work_dir / f"filter_{uuid.uuid4().hex[:8]}.txt"
    script.write_text(graph, encoding="utf-8")
    logger.warning(
        "Merge of %d files would exceed the Windows command-line limit; inputs read through filter script %s",
        len(config.input_paths), script,
    )
    cmd = [ffmpeg_bin, "-y", "-stats_period", "0.001", "-/filter_complex", str(script), *output_args]
    return FFmpegCommand(
        args=cmd,
        concat_file_path=script,  # removed by the runner like a concat list
        expected_duration=expected_duration,
        temp_output_path=final_output,
        task_type=TaskType.MERGE,
        input_paths=tuple(config.input_paths),
        conversion_plan=plan,
        conversion_plan_text=plan.get_detailed_description(),
    )


def build_merge_command(
    config: MergeTaskConfig,
    temp_dir: Path | None = None,
    ffmpeg_bin: str = "ffmpeg",
    temp_output_path: Path | None = None,
) -> FFmpegCommand:
    """Builds the FFmpeg command line arguments for merging media files.

    Guarantees:
        - When input files have mixed formats/codecs or a specific target format requiring conversion,
          uses filter_complex concat with re-encoding, and every input is converted to the
          target format on its own before the join ([0:a]aresample,aformat[a0];...concat=n=N:v=0:a=1).
        - When input files are compatible and same format:
          * FLAC: uses '-c:a flac' so STREAMINFO header accurately reflects total duration.
          * WAV: uses '-c:a copy -rf64 auto'.
          * MP4/M4A: uses '-c copy -movflags +faststart'.
          * Other containers (MP3, OGG, OPUS, MKV): uses '-c copy'.
    """
    if not config.input_paths:
        raise ValueError("Cannot build merge command with empty input files list")

    if config.output_path.parent.exists() and not config.output_path.parent.is_dir():
        raise ValueError(
            f"{_user_text(f'Folder docelowy {config.output_path.parent} jest plikiem, a nie folderem. Wybierz inny folder.', f'The output folder {config.output_path.parent} is a file, not a folder. Choose another folder.')}\n"
            f"Destination folder is an existing file, not a directory: {config.output_path.parent}"
        )

    out_ext = config.output_path.suffix.lower()
    final_output = temp_output_path or config.output_path

    # Probe metadata to compute total expected duration and check compatibility.
    # Every input must be readable: a file ffprobe cannot read stops the build here
    # (MergeInputUnreadableError), before FFmpeg is started.  Only a file that was
    # read and really has no audio stream gets a synthetic silent track below.
    # Metadata is keyed by input *path* so filtergraph index i always gets file i.
    probed_metadatas: list[MediaMetadata] = []
    meta_by_path: dict[Path, MediaMetadata] = {}
    total_duration = 0.0
    for p in config.input_paths:
        if p in meta_by_path:
            cached_m = meta_by_path[p]
            probed_metadatas.append(cached_m)
            if cached_m.duration and cached_m.duration > 0:
                total_duration += cached_m.duration
            continue
        try:
            # PCM WAV without starting ffprobe (also handles WAVs streamed to a pipe).
            fast = probe_wav_fast(p) if p.suffix.lower() == ".wav" and p.is_file() else None
            if fast is not None:
                total_duration += fast.duration
                probed_metadatas.append(fast)
                meta_by_path[p] = fast
                continue
            m = probe_media_file(p)
            probed_metadatas.append(m)
            meta_by_path[p] = m
            if m.duration and m.duration > 0:
                total_duration += m.duration
        except FFprobeNotFoundError:
            raise  # the tool is missing, there is nothing wrong with this file
        except Exception as e:
            logger.error("Cannot read merge input %s; merge command not built: %s", p, e)
            raise MergeInputUnreadableError(p, str(e).strip() or type(e).__name__) from e

    expected_duration = total_duration if total_duration > 0.0 else None

    # Determine if filter_complex is required (mixed formats or incompatible streams)
    input_exts = {p.suffix.lower() for p in config.input_paths}
    is_mixed_containers = len(input_exts) > 1
    first_ext = config.input_paths[0].suffix.lstrip(".").lower()
    first_ext_with_dot = config.input_paths[0].suffix.lower()
    is_format_conversion = (
        (config.target_format not in ("auto", "", None) and config.target_format.lower() != first_ext)
        or (out_ext != first_ext_with_dot)
    )

    needs_filter = bool(config.use_filter_complex or is_mixed_containers)
    if not needs_filter and not _can_join_without_filter(probed_metadatas, out_ext):
        needs_filter = True
    if out_ext == ".wav" and any(
        (m.primary_audio.codec_name or "").startswith("pcm_") and m.primary_audio.codec_name not in PCM_CODECS_WAV_CAN_HOLD
        for m in probed_metadatas if m.primary_audio
    ):
        needs_filter = True  # PCM a WAV cannot hold as it is, e.g. big endian from an AIFF
    if not all(extension_fits_content(m.path.suffix, m.primary_audio.codec_name) for m in probed_metadatas if m.primary_audio):
        needs_filter = True  # a file named as another format than it holds (AAC called .mp3 made the muxer stop)

    plan = build_conversion_plan(probed_metadatas, target_format=config.target_format, custom_target_path=final_output)
    if not plan.is_stream_copy and any(ffmpeg_wma_delay(m) for m in probed_metadatas):
        needs_filter = True  # one decoder per file, each with its encoder delay cut
    if plan.too_many_channels is not None:
        raise ValueError(plan.too_many_channels_text())
    if plan.unsupported_rate is not None or plan.low_rate_wma is not None:
        raise ValueError(plan.unsupported_rate_text())

    if needs_filter:
        cmd = [ffmpeg_bin, "-y", "-stats_period", "0.001"]
        for p in config.input_paths:
            cmd.extend(_input_args(p, meta_by_path[p]))

        video_exts = {".mp4", ".mkv", ".mov", ".avi", ".webm"}
        has_video = any(p.suffix.lower() in video_exts for p in config.input_paths) and out_ext in video_exts

        n = len(config.input_paths)
        if has_video:
            has_audio = any(meta_by_path[p].audio_streams for p in config.input_paths)
            if has_audio:
                # Honour the conversion plan the user confirmed: never silently downmix
                # a 5.1/7.1 project to stereo or resample it to a hardcoded rate.
                convert = plan.get_input_conversion_filter()
                audio_prep = []
                for i, p in enumerate(config.input_paths):
                    m = meta_by_path[p]
                    source = f"[{i}:a]" if m.audio_streams else f"{_silent_track_source(plan, m)},"
                    audio_prep.append(f"{source}{_real_samples_filter(m)}{plan.get_input_channel_filter(m.primary_audio, i)}{convert}[a{i}]")
                prep_str = ";".join(audio_prep) + ";" if audio_prep else ""
                concat_str = "".join(f"[{i}:v][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[vout][aout]"
                filter_str = prep_str + concat_str
                cmd.extend([
                    "-filter_complex", filter_str,
                    "-map", "[vout]",
                    "-map", "[aout]",
                    "-c:v", "libx264",
                    "-preset", "veryfast",
                    "-crf", "20",
                    "-c:a", "aac",
                    "-b:a", f"{plan.bitrate_kbps or 192}k",
                    "-movflags", "+faststart",
                ])
            else:
                filter_str = "".join(f"[{i}:v]" for i in range(n)) + f"concat=n={n}:v=1:a=0[vout]"
                cmd.extend([
                    "-filter_complex", filter_str,
                    "-map", "[vout]",
                    "-c:v", "libx264",
                    "-preset", "veryfast",
                    "-crf", "20",
                    "-movflags", "+faststart",
                ])
        else:
            # Audio-only target: an input without an audio stream must never be
            # referenced as [i:a].  A synthetic silent track is generated for it and
            # exposed under the same link name, keeping the graph index-stable.
            # Every input is converted on its own before concat (see ConversionPlan).
            convert = plan.get_input_conversion_filter()
            audio_prep = []
            for i, p in enumerate(config.input_paths):
                m = meta_by_path[p]
                if not m.audio_streams:
                    audio_prep.append(f"{_silent_track_source(plan, m)}[{i}:a]")
                audio_prep.append(f"[{i}:a]{_real_samples_filter(m)}{plan.get_input_channel_filter(m.primary_audio, i)}{convert}[a{i}]")

            concat_str = "".join(f"[a{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1[aout]"
            filter_str = ";".join(audio_prep) + ";" + concat_str
            cmd.extend(["-filter_complex", filter_str, "-map", "[aout]"])

            if out_ext == ".flac":
                cmd.extend(["-c:a", "flac", *_flac_block_args(plan.target_sample_rate)])
            elif out_ext == ".wav":
                cmd.extend(["-c:a", plan.target_codec, "-rf64", "auto"])
            elif out_ext == ".mp3":
                cmd.extend(["-c:a", "libmp3lame", "-b:a", f"{plan.bitrate_kbps}k"])
            elif plan.target_codec == "alac":
                cmd.extend(["-c:a", "alac", "-movflags", "+faststart"])
            elif out_ext in (".m4a", ".aac"):
                cmd.extend(["-c:a", "aac", "-b:a", f"{plan.bitrate_kbps}k", "-movflags", "+faststart"])
            elif out_ext == ".opus":
                cmd.extend(["-c:a", "libopus", "-b:a", "128k"])
            elif out_ext == ".ogg":
                cmd.extend(["-c:a", "libvorbis", "-q:a", str(plan.vorbis_quality)])
            elif out_ext == ".mp4":
                cmd.extend(["-c:a", "aac", "-b:a", f"{plan.bitrate_kbps}k", "-movflags", "+faststart"])
            else:
                cmd.extend(["-c:a", plan.target_codec, *_encoder_rate_args(plan)])
                if plan.bitrate_kbps:
                    cmd.extend(["-b:a", f"{plan.bitrate_kbps}k"])

        cmd.extend([
            *_one_file_tags_removed(),
            "-progress", "pipe:1",
            "-nostats",
            str(final_output),
        ])

        # Windows CreateProcess limit (32 767 characters): one "-i <path>" per input
        # makes a large merge (a few hundred files with long paths) impossible to start.
        cmd_len = len(subprocess.list2cmdline(cmd))
        if cmd_len >= _MAX_COMMAND_LINE:
            inputs_compatible = (
                not is_mixed_containers
                and len(probed_metadatas) == len(config.input_paths)
                and _can_join_without_filter(probed_metadatas, out_ext)
            )
            if inputs_compatible:
                # Same stream parameters: the concat demuxer reads every input from one
                # list file (format conversion, if any, is handled on that path below).
                logger.warning(
                    "Merge command is %d characters (Windows limit %d); using the concat demuxer list instead",
                    cmd_len, _MAX_COMMAND_LINE,
                )
                needs_filter = False
            elif has_video:
                raise ValueError(
                    f"{_user_text('Za dużo plików wideo na jedno scalanie. Scal je w mniejszych grupach.', 'Too many video files for one merge. Merge them in smaller groups.')}\n"
                    f"Too many video files for one merge on Windows: the FFmpeg command would be {cmd_len} "
                    f"characters (limit {_MAX_COMMAND_LINE}). Merge the files in smaller groups."
                )
            else:
                return _build_long_audio_filter_merge(
                    config, ffmpeg_bin, meta_by_path, plan, final_output, out_ext, temp_dir,
                    expected_duration, cmd[cmd.index("-map") :],
                )
        if needs_filter:
            return FFmpegCommand(
                args=cmd,
                concat_file_path=None,
                expected_duration=expected_duration,
                temp_output_path=final_output,
                task_type=TaskType.MERGE,
                input_paths=tuple(config.input_paths),
                conversion_plan=plan,
                conversion_plan_text=plan.get_detailed_description(),
            )

    # Concat demuxer path for identical/compatible containers
    work_dir = temp_dir or config.output_path.parent
    concat_file = generate_concat_file(config.input_paths, work_dir)

    cmd = [
        ffmpeg_bin,
        "-y",
        "-stats_period", "0.001",
        "-f", "concat",
        "-safe", "0",
        "-i", str(concat_file),
    ]
    # The track the file list shows.  Left alone, FFmpeg takes the one with the most channels.
    if out_ext in _VIDEO_OUTPUT_EXTENSIONS:
        cmd.extend(["-map", "0:v:0?"])
    cmd.extend(["-map", "0:a:0?"])

    if is_format_conversion:
        if out_ext == ".flac":
            cmd.extend(["-vn", "-c:a", "flac", *_flac_block_args(plan.target_sample_rate)])
        elif out_ext == ".wav":
            # Execute exactly the codec the ConversionPlan promised the user
            # (e.g. pcm_s24le for 24-bit sources) instead of truncating to 16 bits.
            cmd.extend(["-vn", "-c:a", plan.target_codec])
            if plan.target_codec.startswith("pcm_"):
                cmd.extend(["-rf64", "auto"])
        elif out_ext == ".mp3":
            cmd.extend(["-vn", "-c:a", "libmp3lame", "-b:a", f"{plan.bitrate_kbps}k"])
        elif out_ext in (".m4a", ".aac"):
            cmd.extend(["-vn", "-c:a", "aac", "-b:a", f"{plan.bitrate_kbps}k", "-movflags", "+faststart"])
        elif out_ext == ".opus":
            cmd.extend(["-vn", "-c:a", "libopus", "-b:a", "128k"])
        elif out_ext == ".ogg":
            cmd.extend(["-vn", "-c:a", "libvorbis", "-q:a", str(plan.vorbis_quality)])
        elif out_ext == ".mp4":
            cmd.extend(["-c:v", "libx264", "-c:a", "aac", "-b:a", f"{plan.bitrate_kbps}k", "-movflags", "+faststart"])
        else:
            cmd.extend(["-vn", "-c:a", plan.target_codec, *_encoder_rate_args(plan)])
            if plan.bitrate_kbps:
                cmd.extend(["-b:a", f"{plan.bitrate_kbps}k"])
    else:
        # Cover art is an extra video stream.  An audio file must not get it from the join:
        # the M4A container cannot even store it as a stream, so FFmpeg would stop with an error.
        if out_ext not in _VIDEO_OUTPUT_EXTENSIONS:
            cmd.append("-vn")
        # Same format copy or flac header fix
        if out_ext == ".flac" and config.reencode_flac:
            cmd.extend(["-c:a", "flac", *_flac_block_args(plan.target_sample_rate)])
        elif out_ext == ".wav":
            cmd.extend(["-c:a", "copy", "-rf64", "auto"])
        elif out_ext in (".mp4", ".m4a"):
            cmd.extend(["-c", "copy", "-movflags", "+faststart"])
        else:
            cmd.extend(["-c", "copy"])

    # Progress and output
    cmd.extend([
        *_one_file_tags_removed(),
        "-progress", "pipe:1",
        "-nostats",
        str(final_output),
    ])

    return FFmpegCommand(
        args=cmd,
        concat_file_path=concat_file,
        expected_duration=expected_duration,
        temp_output_path=final_output,
        task_type=TaskType.MERGE,
        input_paths=tuple(config.input_paths),
        conversion_plan=plan,
        conversion_plan_text=plan.get_detailed_description(),
        stream_copied=out_ext != ".wav" and _copies_audio(cmd),
    )


_PCM_CODEC_BY_BIT_DEPTH = {8: "pcm_u8", 16: "pcm_s16le", 24: "pcm_s24le", 32: "pcm_s32le"}


def _wav_pcm_codec_for_source(audio: AudioStreamInfo | None) -> str:
    """PCM codec for a WAV made from ``audio`` without losing bit depth."""
    if audio is None:
        return "pcm_s16le"
    codec = audio.codec_name or ""
    if codec.startswith("pcm_"):
        # WAV stores little-endian PCM only (e.g. AIFF's pcm_s24be -> pcm_s24le).
        little_endian = codec[:-2] + "le" if codec.endswith("be") else codec
        if little_endian in PCM_CODECS_WAV_CAN_HOLD:
            return little_endian
    if not is_lossy_codec(codec) and audio.bit_depth in _PCM_CODEC_BY_BIT_DEPTH:
        return _PCM_CODEC_BY_BIT_DEPTH[audio.bit_depth]
    return "pcm_s16le"


def _stored_layout_filter(target_format: str, meta: MediaMetadata | None) -> list[str]:
    """Filter giving the encoder a layout it stores correctly (see ``layout_for_encoder``)."""
    audio = meta.primary_audio if meta else None
    if audio is None:
        return []
    layout = layout_for_encoder(target_format, audio.channel_layout, audio.channels)
    if layout is None or layout == audio.channel_layout:
        return []
    return ["-af", f"aformat=channel_layouts={layout}"]


# FFmpeg's FLAC encoder refuses a stream shorter than its frame unless the frame size is given.
_FLAC_MIN_FRAME_SAMPLES = 16


# FFmpeg's FLAC encoder takes blocks of a tenth of a second.  Under 160 Hz that is fewer than the
# 16 samples FLAC needs, from 655 360 Hz more than its 65 535 ("invalid block size", measured).
_FLAC_DEFAULT_BLOCK_RATES = (160, 655_360)
_FLAC_LARGE_BLOCK = 32768


def _flac_block_args(sample_rate: int) -> list[str]:
    """A block size FLAC has, at the rates where FFmpeg's own choice is refused."""
    if 0 < sample_rate < _FLAC_DEFAULT_BLOCK_RATES[0]:
        return ["-frame_size", str(_FLAC_MIN_FRAME_SAMPLES)]
    if sample_rate >= _FLAC_DEFAULT_BLOCK_RATES[1]:
        return ["-frame_size", str(_FLAC_LARGE_BLOCK)]
    return []


def _encoder_rate_args(plan: ConversionPlan) -> list[str]:
    """MKA holds FLAC (block size); WMA converts nothing itself, so it gets the rate of the plan."""
    if plan.target_codec == "flac":
        return _flac_block_args(plan.target_sample_rate)
    if plan.target_codec == "wmav2" and plan.output_sample_rate != plan.target_sample_rate:
        return ["-ar", str(plan.output_sample_rate)]
    return []


def _flac_cut_args(duration_sec: float | None, meta: MediaMetadata | None) -> list[str]:
    """Encoder arguments for a FLAC cut, also of a range of only a few samples."""
    audio = meta.primary_audio if meta else None
    rate = audio.sample_rate if audio and audio.sample_rate > 0 else 8000
    if duration_sec is not None and duration_sec * rate < _FLAC_MIN_FRAME_SAMPLES + 1:
        return ["-c:a", "flac", "-frame_size", str(_FLAC_MIN_FRAME_SAMPLES)]
    return ["-c:a", "flac", *_flac_block_args(rate)]


# AIFF holds a cover in an ID3 tag, which FFmpeg writes only when asked (``-write_id3v2 1``):
# without it the picture stream was dropped, and a cut of an AIFF had no cover.
_AIFF_OUTPUTS = frozenset({".aiff", ".aif", ".aifc"})
_AIFF_COVER_ARGS = ("-write_id3v2", "1")
# Result files FFmpeg writes a cover into, and covers each of them takes (FLAC, ID3, MP4 "covr").
_COVER_OUTPUTS = frozenset({".flac", ".mp3", ".m4a", ".mp4"}) | _AIFF_OUTPUTS
_COVER_CODECS = frozenset({"mjpeg", "png"})


def _cover_maps(meta: MediaMetadata | None, out_ext: str) -> list[str]:
    """Streams of a converted cut of an audio file with cover art: the sound and the cover.

    Without them a converted cut had no cover (``-vn``), also MP3 to MP3.  WAV, Ogg, Opus and
    WavPack files of FFmpeg cannot hold one ("does not support any stream of type video").
    """
    if meta is None or meta.has_video or out_ext not in _COVER_OUTPUTS:
        return []
    covers = [index for index, codec in meta.cover_streams if codec in _COVER_CODECS]
    if not covers or meta.primary_audio is None:
        return []
    maps = ["-map", "0:a:0"]
    for index in covers:
        maps += ["-map", f"0:{index}"]
    return maps + ["-c:v", "copy", *(_AIFF_COVER_ARGS if out_ext in _AIFF_OUTPUTS else ())]


def _covers_left_out(meta: MediaMetadata | None, out_ext: str) -> list[str]:
    """Maps leaving the cover art out of an "Original" cut whose result cannot hold it as a stream.

    "Original" maps every stream of the source, and the files of WAV, WavPack, Ogg and Opus take
    no picture: such a cut of a WAV with an ID3 cover, a WavPack with an APE cover or an OGG or
    Opus with one stopped with an FFmpeg error ("Encoder not found", "Unsupported codec id").
    """
    if meta is None or meta.has_video or out_ext in _COVER_OUTPUTS:
        return []
    return [arg for index, _ in meta.cover_streams for arg in ("-map", f"-0:{index}")]


# Result files of FFmpeg's Ogg muxer.  It takes no picture stream ("Unsupported codec id"), so their
# cover goes where Vorbis and Opus players look for it: a METADATA_BLOCK_PICTURE comment, holding
# a FLAC PICTURE block in base64.
_OGG_OUTPUTS = frozenset({".ogg", ".opus"})
_FLAC_PICTURE_BLOCK = 6
_FRONT_COVER = 3
_COVER_READ_TIMEOUT_SEC = 60


def _flac_picture_blocks(stream: bytes) -> list[bytes]:
    """The PICTURE blocks of the metadata at the start of a FLAC stream."""
    blocks: list[bytes] = []
    if stream[:4] != b"fLaC":
        return blocks
    pos = 4
    while pos + 4 <= len(stream):
        header = stream[pos]
        length = int.from_bytes(stream[pos + 1:pos + 4], "big")
        if header & 0x7F == _FLAC_PICTURE_BLOCK and pos + 4 + length <= len(stream):
            blocks.append(stream[pos + 4:pos + 4 + length])
        pos += 4 + length
        if header & 0x80:  # the last metadata block
            break
    return blocks


def _cover_picture_block(src_path: Path, covers: list[int], ffmpeg_bin: str) -> bytes | None:
    """The FLAC PICTURE block of the cover of ``src_path``: the front one, or the first.

    FFmpeg's FLAC muxer writes it from the cover as it is (the image bytes unchanged, with their
    type, description and size), with one frame of silence as the sound.  It leaves out a picture
    whose block would not fit FLAC's 24-bit length ("Picture block too big", 16 MiB): such a cut
    is made without a cover.  Measured with FFmpeg 9.0.2: 7.4 MB in 0.1 s, 19.5 MB left out.
    """
    maps = [arg for index in covers for arg in ("-map", f"0:{index}")]
    cmd = [ffmpeg_bin, "-v", "error", "-i", str(src_path), "-filter_complex", "anullsrc=r=8000:cl=mono[s]",
           "-map", "[s]", *maps, "-c:v", "copy", "-c:a", "flac", "-frames:a", "1", "-f", "flac", "pipe:1"]
    try:
        result = run_process(cmd, capture_output=True, timeout=_COVER_READ_TIMEOUT_SEC)
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.warning("Cover of %s not read, the cut is made without it: %s", src_path, e)
        return None
    blocks = _flac_picture_blocks(result.stdout or b"")
    if not blocks:
        reason = (result.stderr or b"").decode("utf-8", "replace").strip() or f"exit code {result.returncode}"
        logger.warning("Cover of %s not written to the cut (too large or unreadable): %s", src_path, reason)
        return None
    return next((b for b in blocks if int.from_bytes(b[:4], "big") == _FRONT_COVER), blocks[0])


def _write_ogg_cover_metadata(
    meta: MediaMetadata | None, src_path: Path, out_ext: str, ffmpeg_bin: str, work_dir: Path
) -> Path | None:
    """An ffmetadata file giving an OGG or Opus cut the cover of its source; None without one.

    The comment is far too long for a command line (a cover of 100 kB is 140 000 characters of
    base64, Windows takes 32 767), so FFmpeg reads it from this file, written to the program's
    data folder.  Ogg comments hold one picture (FFmpeg keeps one value per tag).
    """
    if meta is None or meta.has_video or meta.primary_audio is None or out_ext not in _OGG_OUTPUTS:
        return None
    covers = [index for index, codec in meta.cover_streams if codec in _COVER_CODECS]
    if not covers:
        return None
    block = _cover_picture_block(src_path, covers, ffmpeg_bin)
    if block is None:
        return None
    # ffmetadata escapes "=" (the padding of base64) with a backslash; base64 has no other such sign.
    value = base64.b64encode(block).decode("ascii").replace("=", "\\=")
    work_dir.mkdir(parents=True, exist_ok=True)
    path = work_dir / f"ffmetadata_{uuid.uuid4().hex[:8]}.txt"
    path.write_text(f";FFMETADATA1\nMETADATA_BLOCK_PICTURE={value}\n", encoding="ascii")
    return path


def _with_cover_metadata(args: list[str], metadata_file: Path) -> list[str]:
    """``args`` reading ``metadata_file`` as a second input and adding its tags to the source's.

    The log of the task stays short: FFmpeg lists a tag with at most 255 characters of its value.
    """
    out = list(args)
    after_input = out.index("-i") + 2
    # Given any -map_metadata, FFmpeg no longer copies the tags of the first input by itself.
    keep = [] if "-map_metadata" in out else ["-map_metadata", "0"]
    out[after_input:after_input] = ["-f", "ffmetadata", "-i", str(metadata_file), *keep, "-map_metadata", "1"]
    return out


def _stream_tags_of_ogg(meta: MediaMetadata | None) -> list[str]:
    """Ogg keeps the tags (title, artist, ...) with its stream, other files with the whole file:
    converted without this, a cut of an OGG or Opus had none."""
    if meta is None or "ogg" not in (meta.format_name or "").lower().split(","):
        return []
    return ["-map_metadata", "0:s:a:0"]


_ALAC_DEFAULT_FRAME = 4096


def _alac_frame_length(audio: AudioStreamInfo) -> int:
    """Samples in a frame of an ALAC stream, from its magic cookie (4096 when it does not say)."""
    cookie = audio.extradata or b""
    # FFmpeg keeps the cookie as an atom: size, "alac", version, then the frame length.
    if len(cookie) >= 16 and cookie[4:8] == b"alac":
        length = int.from_bytes(cookie[12:16], "big")
        if length > 0:
            return length
    return _ALAC_DEFAULT_FRAME


def _alac_range_inside_a_frame(meta: MediaMetadata | None, duration_sec: float | None) -> bool:
    """True for an ALAC range shorter than one frame, which a copy can keep without any sound.

    A copy keeps the packets the range touches; one that lies inside a single packet came out
    as that packet with all of it marked to be skipped (measured: 9 samples at 1.0001 s gave
    0 samples, "Completed").  Encoded again, ALAC stays without loss and exact to the sample.
    FFmpeg writes ALAC of at most 24 bits, so a deeper one is still copied.
    """
    audio = meta.primary_audio if meta else None
    if audio is None or (audio.codec_name or "").lower() != "alac" or duration_sec is None or audio.sample_rate <= 0:
        return False
    if (audio.bit_depth or 16) > 24:
        return False
    return round(duration_sec * audio.sample_rate) < _alac_frame_length(audio)


# FFmpeg's WavPack encoder takes its block size from the first frame and refuses one under 128
# samples ("invalid block size: 9"); a shorter range gets that size, its only block is short.
_WAVPACK_MIN_BLOCK_SAMPLES = 128


def _wavpack_cut_args(duration_sec: float | None, meta: MediaMetadata | None) -> list[str]:
    """Encoder arguments for a WavPack cut, also of a range of only a few samples."""
    audio = meta.primary_audio if meta else None
    rate = audio.sample_rate if audio and audio.sample_rate > 0 else 8000
    if duration_sec is not None and round(duration_sec * rate) < _WAVPACK_MIN_BLOCK_SAMPLES:
        return ["-c:a", "wavpack", "-frame_size", str(_WAVPACK_MIN_BLOCK_SAMPLES)]
    return ["-c:a", "wavpack"]


def _wma_cut_args(
    cmd: list[str], src_path: Path, meta: MediaMetadata | None, delay: int, start: float, duration: float | None,
    pad: str = "",
) -> list[str]:
    """The cut of a WMA made by FFmpeg.

    Decoded: read with every frame, the encoder delay and then the range cut in the filter, to the
    sample (seeking the input started the range about 25 ms early).  Copied: whole packets from
    the range on (``-copypriorss 0``), the seek moved back by the encoder delay: the packet times
    of such a file run the delay ahead of its sound.  Measured with FFmpeg 9.0.2 at 44.1 and 48 kHz:
    players based on FFmpeg begin 9-47 ms late, every frame decoded (as Windows does) 0-38 ms early,
    so both within about one frame (42.7-46.4 ms); without the move FFmpeg's players lost 47-72 ms.
    """
    at = cmd.index("-i")
    rate = meta.primary_audio.sample_rate if meta and meta.primary_audio else 0
    if _copies_audio(cmd):
        seek_at = max(0.0, start - delay / rate) if rate > 0 else start
        seek = ["-ss", f"{seek_at:.6f}", *(["-t", f"{duration:.6f}"] if duration is not None else [])]
        return cmd[:at] + seek + ["-i", str(src_path)] + cmd[at + 2:]
    # In samples: the times of an ASF file are whole milliseconds, a range in seconds was 18 samples off.
    first = delay + round(start * rate)
    last = first + round(duration * rate) if duration is not None else None
    if meta is not None and meta.has_video:
        # A film keeps its clock: decoded sample i plays at sound_delay + i / rate, its encoder
        # delay included, so the sound itself starts at sample ``delay``.  Before it, ``pad``.
        sample = round(start * rate) - round(meta.sound_delay * rate)
        first = max(delay, sample)
        last = max(first, sample + round(duration * rate)) if duration is not None else None
    trim = f"atrim=start_sample={first}"
    if last is not None:
        trim += f":end_sample={last}"
    trim += f",asetpts=PTS-STARTPTS,{pad + ',' if pad else ''}{_WHOLE_FRAMES}"
    return _with_first_audio_filter(cmd[:at] + _input_args(src_path, meta) + cmd[at + 2:], trim)


def _with_first_audio_filter(args: list[str], audio_filter: str) -> list[str]:
    """``args`` with ``audio_filter`` put before the audio filters they already have."""
    out = list(args)
    # Output options only: before the input a "-c:a" names the decoder (``_input_args``).
    after_input = out.index("-i") + 2
    if "-af" in out[after_input:]:
        i = out.index("-af", after_input) + 1
        out[i] = f"{audio_filter},{out[i]}"
    else:
        i = out.index("-c:a", after_input)
        out[i:i] = ["-af", audio_filter]
    return out


# A decoded cut is read from at least this many seconds before its range, on a whole second.
# What a decoder needs before the first sample it gets right lies there: the pre-roll of Opus
# (80 ms), the bit reservoir of MP3, the frame AAC gives no sound for after a seek, the previous
# block of Vorbis.  Started at the range itself (-ss before -i), the first 5-18 ms of an MP3 rose
# from silence, the first 104-114 ms of an Opus were about 8 dB too quiet and an AAC began 3-23 ms
# late (measured with FFmpeg 9.0.2, compared with decoding the whole file).
_DECODED_CUT_LEAD_SEC = 1

# Frames of the decoded range given to the encoder.  The first one after the trim can be a few
# samples long, and FLAC and WavPack take their block size from it ("invalid block size: 2").
_DECODED_CUT_FRAMES = "asetnsamples=n=4096:p=0"


def _times_follow_samples(meta: MediaMetadata | None) -> bool:
    """False for files whose packet times FFmpeg does not take from their samples.

    Ogg Vorbis: where a long block meets a short one FFmpeg times some packets 448 samples off
    (a range there began 2.7-4.0 ms early).  Raw AC-3 and E-AC-3: see ``_raw_ac3_time_scale``.
    Such a file is decoded from its start and the range counted in samples, as decoding the whole
    file gives.
    """
    audio = meta.primary_audio if meta else None
    if audio is None:
        return True
    codec = (audio.codec_name or "").lower()
    formats = set((meta.format_name or "").lower().split(","))
    if codec == "vorbis" and "ogg" in formats:
        return False
    return _raw_ac3_time_scale(meta) == 1.0


# AC-3 frames hold 1536 samples; a raw AC-3 or E-AC-3 file is timed by FFmpeg in 1/90 000 s.
_AC3_FRAME_SAMPLES = 1536
_RAW_AC3_TICKS = 90_000


def _raw_ac3_time_scale(meta: MediaMetadata | None) -> float:
    """Packet time of a raw AC-3 or E-AC-3 file per second of its sound (1.0 for any other file).

    FFmpeg gives every frame a whole number of 1/90 000 s: at 48 and 32 kHz that is exact, at
    44.1 kHz it is 3134 instead of 3134.69, so the packet times run 0.22 ms a second behind the
    sound.  A cut by those times began later the later its range: 60 ms at 270 s, 255 ms at
    1150 s (measured with FFmpeg 9.0.2).
    """
    audio = meta.primary_audio if meta else None
    if audio is None or audio.sample_rate <= 0 or (audio.codec_name or "").lower() not in ("ac3", "eac3"):
        return 1.0
    if not set((meta.format_name or "").lower().split(",")) & {"ac3", "eac3"}:
        return 1.0
    exact = _AC3_FRAME_SAMPLES * _RAW_AC3_TICKS / audio.sample_rate
    return math.floor(exact) / exact


def _decoded_cut_args(
    cmd: list[str], src_path: Path, meta: MediaMetadata | None, start: float, end: float | None, pad: str = ""
) -> list[str]:
    """The cut of a file whose sound is decoded: as decoding the whole file gives, to the sample.

    The input is read from a whole second at least ``_DECODED_CUT_LEAD_SEC`` before the range (from
    its start for a range in the first two seconds), the range itself is cut in the filter: by the
    times of the frames, or counted in samples where those times are wrong (``_times_follow_samples``).
    The first sample is the one FFmpeg rounds the start to, the last one is before the sample of
    the end, so ranges that meet join without a gap.
    """
    at = cmd.index("-i")
    audio = meta.primary_audio if meta else None
    rate = audio.sample_rate if audio is not None else 0
    seek: list[str] = []
    if rate > 0 and not _times_follow_samples(meta):
        # Counted from the first sample of the sound; that of a film (Ogg with Theora) plays at
        # its sound_delay, so the range is moved by it.  Before it, ``pad``.
        shift = round(meta.sound_delay * rate) if meta.has_video else 0
        first = max(0, _sample_at(start, rate) - shift)
        trim = f"atrim=start_sample={first}"
        if end is not None:
            trim += f":end_sample={max(first, _sample_at(end, rate) - shift)}"
    else:
        seek_at = max(0, math.floor(start) - _DECODED_CUT_LEAD_SEC)
        if seek_at > 0:
            seek = ["-ss", str(seek_at)]
        # Whole microseconds, as FFmpeg reads a time from its command line; from a whole second the
        # seek moves every sample by a whole number of them.
        trim = f"atrim=start={round(start * 1_000_000) - seek_at * 1_000_000}us"
        if end is not None:
            trim += f":end={round(end * 1_000_000) - seek_at * 1_000_000}us"
    # ``pad``: the silence of a film (``_film_silence_filter``), on the sound moved to start at 0.
    trim += f",asetpts=PTS-STARTPTS,{pad + ',' if pad else ''}{_DECODED_CUT_FRAMES}"
    return _with_first_audio_filter(cmd[:at] + seek + _input_args(src_path, meta) + cmd[at + 2:], trim)


def _copied_cut_args(
    cmd: list[str], src_path: Path, meta: MediaMetadata | None, start: float, duration: float | None
) -> list[str]:
    """The cut of a file whose packets are copied: FFmpeg seeks to the range and keeps whole packets."""
    at = cmd.index("-i")
    seek = ["-ss", f"{start:.6f}", *(["-t", f"{duration:.6f}"] if duration is not None else [])]
    return cmd[:at] + seek + _input_args(src_path, meta) + cmd[at + 2:]


# Codecs whose copied cut kept the packets FFmpeg read from its seek point: Vorbis and Opus up to
# about 1 s before the range, with negative times that Ogg cannot hide (an MP4 edit list does);
# WMA up to about 150 ms, which ASF shifts to start at zero.  Every program based on FFmpeg plays
# them.  Without them the cut starts up to one packet late (measured: 19-35 ms).
_COPY_WITHOUT_PRIOR_PACKETS = frozenset({"vorbis", "opus", "wmav1", "wmav2"})


def _drop_packets_before_the_range(meta: MediaMetadata | None) -> list[str]:
    audio = meta.primary_audio if meta else None
    if audio is not None and (audio.codec_name or "").lower() in _COPY_WITHOUT_PRIOR_PACKETS:
        return ["-copypriorss", "0"]
    return []


_PLAIN_PCM = re.compile(r"pcm_(s8|u8|alaw|mulaw|[su](16|24|32|64)[lb]e|f(32|64)[lb]e)")


def _is_plain_pcm(meta: MediaMetadata | None) -> bool:
    """The sound of ``meta`` is PCM that FFmpeg also writes (not e.g. the PCM of a Blu-ray)."""
    audio = meta.primary_audio if meta else None
    return audio is not None and _PLAIN_PCM.fullmatch((audio.codec_name or "").lower()) is not None


def _sample_at(seconds: float, rate: int) -> int:
    """The sample FFmpeg starts at for a time given on its command line: the time in whole
    microseconds (six decimals), rounded to the nearest sample, a half up."""
    return (round(seconds * 1_000_000) * rate + 500_000) // 1_000_000


def _range_length(start: float, end: float, meta: MediaMetadata | None) -> float:
    """Length of a range from its first sample to its end, both rounded to a sample.

    FFmpeg rounds the start and a length each on its own; the length of ``end - start`` then
    ended a range one sample before or after the next one began (measured at 44.1 kHz: 1.333-3.667
    and 3.667-5.001 missed sample 161 714).  From the samples of both ends, ranges that meet
    join without a gap or a repeated sample.
    """
    audio = meta.primary_audio if meta else None
    rate = audio.sample_rate if audio is not None else 0
    if rate <= 0:
        return end - start
    return (_sample_at(end, rate) - _sample_at(start, rate)) / rate


@dataclass(frozen=True)
class FilmSilence:
    """Silence in a cut of a film where the film has no sound, in seconds."""

    lead: float  # the range starts before the sound of the film does
    tail: float  # the range ends after the sound of the film does
    sound_start: float = 0.0  # on the clock of the film
    sound_end: float = 0.0


def _film_sound_start(meta: MediaMetadata) -> float:
    """Where the sound of a film starts on its clock.  A WMA made by FFmpeg starts with its encoder
    delay, which the cut leaves out (``ffmpeg_wma_delay``): its sound starts that much later."""
    delay = ffmpeg_wma_delay(meta)
    return meta.sound_delay + (delay / meta.primary_audio.sample_rate if delay else 0.0)


def film_silence(meta: MediaMetadata | None, start: float, end: float | None) -> FilmSilence | None:
    """The silence of a cut of a film from ``start`` to ``end`` (None: to the end of the film).

    A cut of a film keeps the time of the film, as FFmpeg seeks it: a sound that starts 0.5 s
    after the picture starts 0.5 s into a range from 0 s, and a range may reach past the end of
    the sound up to the end of the film, never further.  Without the silence such a cut began
    with the sound, 0.5 s short.  None for a file without picture and a range all within the sound.
    """
    audio = meta.primary_audio if meta else None
    if audio is None or not meta.has_video or audio.sample_rate <= 0:
        return None
    stop = meta.cut_end if end is None else min(end, meta.cut_end)
    lead = max(0.0, min(_film_sound_start(meta), stop) - start)
    tail = max(0.0, stop - max(meta.sound_duration, start))
    half_sample = 0.5 / audio.sample_rate
    lead = lead if lead >= half_sample else 0.0
    tail = tail if tail >= half_sample else 0.0
    if not lead and not tail:
        return None
    return FilmSilence(lead=lead, tail=tail, sound_start=_film_sound_start(meta), sound_end=meta.sound_duration)


def _film_silence_filter(meta: MediaMetadata, start: float, end: float | None) -> tuple[str, int]:
    """Filters giving a decoded cut of a film its silence, exact to the sample, and its samples.

    The sound comes after ``asetpts=PTS-STARTPTS``, so it begins at 0: ``adelay`` puts the
    silence before it (the samples from the start of the range to the first one of the sound),
    ``apad`` after it, and the second ``atrim`` keeps the length of the range (to the end of the
    film at most).  A range with no sound at all is only the silence of ``apad``.
    """
    rate = meta.primary_audio.sample_rate
    stop = meta.cut_end if end is None else min(end, meta.cut_end)
    first = _sample_at(start, rate)
    total = max(0, (round(stop * rate) if end is None else _sample_at(stop, rate)) - first)
    lead = max(0, round(_film_sound_start(meta) * rate) - first)
    parts = [f"adelay=delays={lead}S:all=1"] if lead else []
    parts.append(f"apad=whole_len={total},atrim=end_sample={total}")
    return ",".join(parts), total


# Packet times are rounded (Matroska: milliseconds), so is the silence a copy leaves out.
_COPY_SILENCE_MARGIN_SEC = 0.001


def _copy_keeps_film_silence(meta: MediaMetadata, silence: FilmSilence) -> bool:
    """A copy of the packets is exact to a frame of its codec (README): silence of at most one
    frame is left out of it, as a copy leaves out the rest of a frame.  Natural films often have
    sound a few milliseconds shorter or later than the picture; encoding their "Original" cut
    again for that would lose quality for nothing."""
    audio = meta.primary_audio
    codec = (audio.codec_name or "").lower()
    samples = _alac_frame_length(audio) if codec == "alac" else codec_frame_samples(codec, audio.sample_rate)
    frame = samples / audio.sample_rate + _COPY_SILENCE_MARGIN_SEC
    return silence.lead <= frame and silence.tail <= frame


# FFmpeg writes ALAC of at most 24 bits (32 bits came out as 24), and an M4A takes no FLAC.
_ALAC_ENCODER_MAX_BITS = 24


def film_original_keeps_no_silence(
    meta: MediaMetadata | None, out_ext: str, start: float, end: float | None
) -> int | None:
    """Bits of an ALAC deeper than FFmpeg writes whose "Original" cut of a film needs silence.

    Such a sound cannot be encoded again without loss, and a copy cannot hold the silence: the
    cut stays a copy of the sound alone, and the tab says so.  None for every other cut.
    """
    audio = meta.primary_audio if meta else None
    silence = film_silence(meta, start, end)
    if audio is None or silence is None or (audio.codec_name or "").lower() != "alac" or out_ext not in (".m4a", ".mp4"):
        return None
    bits = audio.bit_depth or 16
    if bits <= _ALAC_ENCODER_MAX_BITS or _copy_keeps_film_silence(meta, silence):
        return None
    return bits


@dataclass(frozen=True)
class FilmOriginalEncoding:
    """How an "Original" cut of a film is encoded when the silence cannot be added to a copy."""

    args: tuple[str, ...]
    format_name: str  # as the window names it, e.g. "M4A (AAC)"
    quality: str  # e.g. "192 kb/s"; empty when the encoder chooses
    lossy: bool
    reason: str = "silence"  # or "wma": a copy would begin early (see film_original_encoding)


def film_original_encoding(
    meta: MediaMetadata | None, out_ext: str, start: float, end: float | None
) -> FilmOriginalEncoding | None:
    """The encoder of an "Original" cut of a film that needs silence a copy cannot hold.

    "Original" copies the packets of lossy sound (and of ALAC); silence cannot be put into a copy
    without encoding.  The codec stays: ALAC is encoded again without loss, a lossy codec as the
    program encodes it in a conversion (bitrate of the source, at least 192 kb/s for MP3 and AAC,
    Vorbis of the quality of the source, at least q6, Opus 128 kb/s), a codec FFmpeg cannot
    write (e.g. MP2 in an MKA) as FLAC, without loss.  PCM, FLAC and WavPack are decoded anyway.
    A WMA made by FFmpeg in a film is never copied (``reason="wma"``): a copy of its packets began
    about two frames early (86 ms at 44.1 kHz, measured with FFmpeg 9.0.2; its decoder leaves out
    two frames at the start, where the encoder put one).  Decoded with every frame it is exact
    (``_wma_cut_args``), stored as FLAC in the MKA without loss.
    None when the cut is not such a cut.
    """
    audio = meta.primary_audio if meta else None
    if audio is not None and meta.has_video and ffmpeg_wma_delay(meta) and out_ext == ".mka":
        return FilmOriginalEncoding(("-c:a", "flac", *_flac_block_args(audio.sample_rate)), "MKA (FLAC)", "",
                                    lossy=False, reason="wma")
    silence = film_silence(meta, start, end)
    if audio is None or silence is None or _copy_keeps_film_silence(meta, silence):
        return None
    codec = (audio.codec_name or "").lower()
    if (codec.startswith("pcm_") and out_ext == ".wav") or (codec, out_ext) in (("flac", ".flac"), ("wavpack", ".wv")):
        return None
    if codec == "alac":
        if (audio.bit_depth or 16) > _ALAC_ENCODER_MAX_BITS:
            return None  # stays a copy without the silence, see film_original_keeps_no_silence
        return FilmOriginalEncoding(("-c:a", "alac"), ENCODER_FORMAT_NAMES["alac"], "", lossy=False)
    plan = build_conversion_plan([meta], target_format=out_ext.lstrip("."))
    encoder = plan.target_codec
    if encoder == "libmp3lame" or encoder == "aac":
        args, quality = ["-c:a", encoder, "-b:a", f"{plan.bitrate_kbps}k"], f"{plan.bitrate_kbps} kb/s"
    elif encoder == "libopus":
        args, quality = [*_stored_layout_filter("opus", meta), "-c:a", "libopus", "-b:a", "128k"], "128 kb/s"
    elif encoder == "libvorbis":
        args, quality = [*_stored_layout_filter("ogg", meta), "-c:a", "libvorbis", "-q:a", str(plan.vorbis_quality)], f"q{plan.vorbis_quality}"
    else:
        args = ["-c:a", encoder, *_encoder_rate_args(plan), *(["-b:a", f"{plan.bitrate_kbps}k"] if plan.bitrate_kbps else [])]
        quality = f"{plan.bitrate_kbps} kb/s" if plan.bitrate_kbps else ""
    name = ENCODER_FORMAT_NAMES.get(encoder, encoder)
    if out_ext == ".mka":
        name = f"MKA ({name})"
    return FilmOriginalEncoding(tuple(args), name, quality, lossy=encoder != "flac" and not encoder.startswith("pcm_"))


def build_cut_command(
    config: CutTaskConfig,
    ffmpeg_bin: str = "ffmpeg",
    temp_output_path: Path | None = None,
    source_metadata: MediaMetadata | None = None,
    temp_dir: Path | None = None,
) -> FFmpegCommand:
    """Builds the FFmpeg command line arguments for slicing/cutting a media file.

    ``temp_dir`` (by default the program's data folder) gets the ffmetadata file of the cover of
    an OGG or Opus result; the command names it in ``concat_file_path``, removed after the task.

    Supports:
        - Original mode: lossless stream copy, or direct PCM sample-accurate cut for WAV preserving bit-depth.
        - Video exact mode: frame-accurate re-encode (H.264 + AAC).
        - Audio extract / transcode: strips video (-vn) and encodes to requested audio format.
        - Slicing to end (is_to_end=True) avoids passing -t even when source_metadata is present.
    """
    tr = config.time_range
    final_output = temp_output_path or config.output_path
    src_path = config.source_path.resolve()

    # Probe metadata if not provided to compute duration and determine PCM codec
    meta = source_metadata
    if meta is None and src_path.is_file():
        try:
            # PCM WAV without starting ffprobe (also handles WAVs streamed to a pipe).
            if src_path.suffix.lower() == ".wav":
                meta = probe_wav_fast(src_path)
            if meta is None:
                meta = probe_media_file(src_path)
        except Exception as e:
            logger.debug("Could not probe source file %s: %s", src_path, e)

    start_sec = max(0.0, tr.start_seconds)
    duration_sec: float | None = None
    pass_t = False

    # To the end of a film, which a cut of it reaches (``MediaMetadata.cut_end``), with silence.
    if tr.end_seconds is not None:
        duration_sec = max(0.0, _range_length(start_sec, tr.end_seconds, meta))
        pass_t = True
    elif tr.is_to_end:
        if meta and meta.cut_end:
            duration_sec = max(0.0, meta.cut_end - start_sec)
        pass_t = False
    elif meta and meta.cut_end:
        duration_sec = max(0.0, meta.cut_end - start_sec)
        pass_t = True
    silence = film_silence(meta, start_sec, tr.end_seconds)

    wma_delay = ffmpeg_wma_delay(meta)
    pad, padded_samples = "", 0  # the filter giving a decoded cut of a film its silence
    # The input is replaced below, once it is known whether the sound is copied or decoded.
    cmd = [ffmpeg_bin, "-y", "-stats_period", "0.001", "-i", str(src_path)]

    mode = config.cut_mode
    out_ext = config.output_path.suffix.lower()

    low_wma = low_rate_wma_file([meta]) if meta else None
    if low_wma is not None:
        raise ValueError(low_rate_wma_sentence(*low_wma))

    if meta and meta.primary_audio and (mode == CutMode.AUDIO_EXTRACT or config.output_config.format != AudioOutputFormat.ORIGINAL):
        target_format = out_ext.lstrip(".")
        copies = config.output_config.format == AudioOutputFormat.ORIGINAL and target_format != "wav"
        limit = None if copies else channel_limit_for(target_format, meta.primary_audio.channels)
        if limit is not None:
            raise ValueError(too_many_channels_sentence(target_format, meta.primary_audio.channels, limit))
        rate_problem = None if copies else cut_rate_problem(target_format, meta.primary_audio.sample_rate)
        if rate_problem is not None:
            raise ValueError(unsupported_rate_sentence(target_format, *rate_problem))

    # PCM codec for WAV output that preserves the source bit depth: the source PCM codec
    # itself, or for lossless sources (FLAC, ALAC, ...) the PCM width of their bit depth.
    pcm_codec = _wav_pcm_codec_for_source(meta.primary_audio if meta else None)

    if mode == CutMode.ORIGINAL and config.output_config.format != AudioOutputFormat.ORIGINAL:
        mode = CutMode.AUDIO_EXTRACT

    if mode == CutMode.ORIGINAL:
        cmd.extend(["-map", "0", *_covers_left_out(meta, out_ext)])
        src_ext = config.source_path.suffix.lower()
        if src_ext == ".wav" and out_ext == ".wav":
            # For uncompressed WAV, preserve bit-depth / PCM codec accurately
            cmd.extend(["-c:a", pcm_codec, "-rf64", "auto"])
        elif src_ext == ".flac" and out_ext == ".flac":
            # FLAC lossless cut; the cover is copied (encoded again, the seek dropped it).
            cmd.extend(["-c:v", "copy", *_flac_cut_args(duration_sec, meta)])
        elif src_ext == ".wv" and out_ext == ".wv":
            # WavPack lossless cut: copied, it would start on a whole block
            cmd.extend(_wavpack_cut_args(duration_sec, meta))
        elif src_ext == out_ext and _is_plain_pcm(meta):
            # PCM in another file (AIFF and the like) is stored again as it is, to the sample:
            # copied, it ended on a whole packet of 1024 samples (an AIFF up to 23 ms late).
            cmd.extend(["-c:v", "copy", "-c:a", meta.primary_audio.codec_name])
        elif out_ext in (".mp4", ".m4a") and _alac_range_inside_a_frame(meta, duration_sec):
            cmd.extend(["-c:v", "copy", "-c:a", "alac", "-movflags", "+faststart"])
        elif out_ext in (".mp4", ".m4a"):
            cmd.extend(["-c", "copy", "-movflags", "+faststart"])
        else:
            cmd.extend(["-c", "copy", *_drop_packets_before_the_range(meta)])
        if out_ext in _AIFF_OUTPUTS and meta is not None and meta.cover_streams:
            cmd.extend(_AIFF_COVER_ARGS)  # the cover, copied, in the ID3 tag of the AIFF

    elif mode == CutMode.AUDIO_EXTRACT:
        cmd.extend(_cover_maps(meta, out_ext) or ["-vn"])
        cmd.extend(_stream_tags_of_ogg(meta))
        out_fmt = config.output_config.format
        if out_fmt == AudioOutputFormat.ORIGINAL:
            # "Original" = the source audio as it is, in a file chosen for its codec by the
            # view.  FFmpeg seeks a video to a keyframe, seconds before the start.  Packets
            # from there on are dropped only with -copypriorss 0.  Lossless audio is decoded
            # and stored again instead: that is exact to the sample, and a copied FLAC would
            # keep the total length of the whole source in its header.
            source_codec = (meta.primary_audio.codec_name or "") if meta and meta.primary_audio else ""
            encoded_for_silence = film_original_encoding(meta, out_ext, start_sec, tr.end_seconds)
            if encoded_for_silence is not None:
                # The silence of a film cannot be put into a copy: the codec is encoded again.
                cmd.extend(encoded_for_silence.args)
            elif source_codec.startswith("pcm_") and out_ext == ".wav":
                cmd.extend(["-c:a", pcm_codec, "-rf64", "auto"])
            elif source_codec == "flac" and out_ext == ".flac":
                cmd.extend(_flac_cut_args(duration_sec, meta))
            elif source_codec == "wavpack" and out_ext == ".wv":
                cmd.extend(_wavpack_cut_args(duration_sec, meta))
            elif out_ext in (".m4a", ".mp4") and _alac_range_inside_a_frame(meta, duration_sec):
                cmd.extend(["-c:a", "alac"])
            else:
                cmd.extend(["-c:a", "copy", "-copypriorss", "0"])
            if out_ext == ".mka":
                cmd.append("-sn")  # Matroska would take the subtitles of the video along
            if out_ext in (".m4a", ".mp4"):
                cmd.extend(["-movflags", "+faststart"])
        elif out_fmt == AudioOutputFormat.WAV or out_ext == ".wav":
            cmd.extend(["-c:a", pcm_codec, "-rf64", "auto"])
        elif out_fmt == AudioOutputFormat.FLAC or out_ext == ".flac":
            cmd.extend(_flac_cut_args(duration_sec, meta))
        elif out_fmt == AudioOutputFormat.MP3 or out_ext == ".mp3":
            cmd.extend(["-c:a", "libmp3lame"])
            mp3_cfg = config.output_config.mp3_config
            if mp3_cfg.vbr:
                cmd.extend(["-q:a", "2"])
            else:
                cmd.extend(["-b:a", f"{mp3_cfg.bitrate_kbps}k"])
            if mp3_cfg.channels in (1, "1", "mono"):
                cmd.extend(["-ac", "1"])
            elif mp3_cfg.channels in (2, "2", "stereo"):
                cmd.extend(["-ac", "2"])
            if mp3_cfg.sample_rate:
                cmd.extend(["-ar", str(mp3_cfg.sample_rate)])
        elif out_fmt == AudioOutputFormat.M4A or out_ext == ".m4a":
            cmd.extend([
                "-c:a", "aac",
                "-b:a", f"{config.output_config.aac_config.bitrate_kbps}k",
                "-movflags", "+faststart",
            ])
        elif out_fmt == AudioOutputFormat.OPUS or out_ext == ".opus":
            cmd.extend(_stored_layout_filter("opus", meta))
            cmd.extend(["-c:a", "libopus", "-b:a", "128k"])
        elif out_fmt == AudioOutputFormat.OGG or out_ext == ".ogg":
            cmd.extend(_stored_layout_filter("ogg", meta))
            cmd.extend(["-c:a", "libvorbis", "-q:a", str(cut_vorbis_quality(meta))])
        else:
            cmd.extend(["-c:a", "copy"])

    if wma_delay:
        if silence is not None and not _copies_audio(cmd):
            pad, padded_samples = _film_silence_filter(meta, start_sec, tr.end_seconds)
        cmd = _wma_cut_args(cmd, src_path, meta, wma_delay, start_sec, duration_sec if pass_t else None, pad)
    elif _copies_audio(cmd):
        # The packets are chosen by their times; where those run behind the sound (raw AC-3 at
        # 44.1 kHz) the range is given in them, and so is the start the copy is checked against.
        scale = _raw_ac3_time_scale(meta)
        start_sec *= scale
        copied = duration_sec * scale if pass_t and duration_sec is not None else None
        cmd = _copied_cut_args(cmd, src_path, meta, start_sec, copied)
    else:
        end_sec = None
        if pass_t and duration_sec is not None:
            end_sec = tr.end_seconds if tr.end_seconds is not None else start_sec + duration_sec
        if silence is not None:
            pad, padded_samples = _film_silence_filter(meta, start_sec, tr.end_seconds)
        cmd = _decoded_cut_args(cmd, src_path, meta, start_sec, end_sec, pad)

    cover_metadata = _write_ogg_cover_metadata(meta, src_path, out_ext, ffmpeg_bin, temp_dir or get_app_data_dir())
    if cover_metadata is not None:
        cmd = _with_cover_metadata(cmd, cover_metadata)

    cmd.extend([
        "-progress", "pipe:1",
        "-nostats",
        str(final_output),
    ])

    expected_duration = duration_sec
    if pad:
        expected_duration = padded_samples / meta.primary_audio.sample_rate
    elif expected_duration is not None and silence is not None:
        # A copy without the silence of the film (at most a frame, see above): the sound alone.
        expected_duration = max(0.0, expected_duration - silence.lead - silence.tail)

    return FFmpegCommand(
        args=cmd,
        concat_file_path=cover_metadata,
        expected_duration=expected_duration,
        temp_output_path=final_output,
        task_type=TaskType.CUT,
        input_paths=(config.source_path,),
        stream_copied=_copies_audio(cmd),
        cut_start_seconds=start_sec,
    )
