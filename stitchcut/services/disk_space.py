"""Free disk space check before a task starts.

FFmpeg writes to a temporary file next to the final output, so on a full disk the
final file is never damaged - but the task would fail only after minutes of work, with
FFmpeg's low-level error.  This check estimates the output size first and stops the
task at once with a clear message when the target drive clearly lacks the space.

The estimate is deliberately simple and on the generous side:
- PCM WAV/AIFF output: duration x sample rate x channels x bytes per sample (exact);
- FLAC/ALAC output: 70 % of the PCM size (lossless compression of real audio is
  typically 50-70 %);
- lossy output (MP3, AAC, Opus, ...): duration at 320 kbit/s;
- stream copy: the (proportional) size of the inputs.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path
import re
import shutil
from typing import Sequence

from stitchcut.core.audio_metadata import probe_media_file, probe_wav_fast
from stitchcut.core.models import MediaMetadata

logger = logging.getLogger(__name__)

# Space kept free in addition to the estimate (file system metadata, other programs).
SAFETY_MARGIN_BYTES = 50 * 1024 * 1024

_PCM_EXTS = {".wav", ".aiff", ".aif"}
_LOSSLESS_EXTS = {".flac", ".alac"}
_LOSSY_EXTS = {".mp3", ".m4a", ".aac", ".opus", ".ogg", ".wma"}
_LOSSY_MAX_BITRATE = 320_000  # bit/s


class InsufficientDiskSpaceError(OSError):
    """The target drive does not have enough free space for the expected output."""


@dataclass(frozen=True)
class SpaceEstimate:
    needed_bytes: int
    free_bytes: int
    folder: Path

    @property
    def is_enough(self) -> bool:
        return self.free_bytes >= self.needed_bytes + SAFETY_MARGIN_BYTES


def _probe(path: Path) -> MediaMetadata | None:
    meta = probe_wav_fast(path) if path.suffix.lower() == ".wav" else None
    if meta is not None:
        return meta
    try:
        return probe_media_file(path)
    except (RuntimeError, FileNotFoundError, OSError, ValueError) as e:
        logger.debug("Disk space estimate: cannot probe %s: %s", path, e)
        return None


def _pcm_bytes_per_sample(args: Sequence[str]) -> int:
    """Bytes per sample of the PCM codec chosen in the command (default 16-bit)."""
    for i, a in enumerate(args[:-1]):
        if a == "-c:a":
            m = re.match(r"pcm_[su]?f?(\d+)", args[i + 1])
            if m:
                return max(1, int(m.group(1)) // 8)
    return 2


def estimate_output_bytes(
    args: Sequence[str],
    output_path: Path,
    input_paths: Sequence[Path],
    expected_duration: float | None,
    target_sample_rate: int | None = None,
    target_channels: int | None = None,
) -> int:
    """Upper-bound estimate of the size of the file the command will write."""
    ext = output_path.suffix.lower()
    metas = [_probe(Path(p)) for p in input_paths]
    known = [m for m in metas if m is not None]
    duration = expected_duration or sum(m.duration for m in known) or 0.0

    if ext in _PCM_EXTS | _LOSSLESS_EXTS and duration > 0:
        audio = next((m.primary_audio for m in known if m.primary_audio), None)
        sr = target_sample_rate or (audio.sample_rate if audio else 48000) or 48000
        ch = target_channels or (audio.channels if audio else 2) or 2
        # +1 % and 64 KiB: container header and decoder padding of lossy inputs
        pcm = int(duration * sr * ch * _pcm_bytes_per_sample(args) * 1.01) + 64 * 1024
        return pcm if ext in _PCM_EXTS else int(pcm * 0.7)

    if ext in _LOSSY_EXTS and "copy" not in args and duration > 0:
        return int(duration * _LOSSY_MAX_BITRATE / 8)

    # Stream copy (or unknown format): proportional share of the inputs.
    total_in = sum(m.size_bytes for m in known)
    total_dur = sum(m.duration for m in known)
    if expected_duration and total_dur > 0:
        return int(total_in * min(1.0, expected_duration / total_dur))
    return total_in


def _existing_folder(path: Path) -> Path:
    folder = path.parent
    while not folder.exists() and folder.parent != folder:
        folder = folder.parent
    return folder


def check_free_space(output_path: Path, needed_bytes: int) -> SpaceEstimate:
    """Measures free space on the drive of ``output_path``.

    Raises:
        InsufficientDiskSpaceError: free space < estimate + safety margin.
    """
    folder = _existing_folder(Path(output_path))
    free = shutil.disk_usage(folder).free
    estimate = SpaceEstimate(needed_bytes=needed_bytes, free_bytes=free, folder=folder)
    if not estimate.is_enough:
        from stitchcut.i18n.catalog import get_application_language

        need_mb = (needed_bytes + SAFETY_MARGIN_BYTES) / (1024 * 1024)
        free_mb = free / (1024 * 1024)
        if get_application_language() == "pl":
            msg = (f"Za mało miejsca na dysku: potrzeba ok. {need_mb:.0f} MB, wolne {free_mb:.0f} MB "
                   f"({folder}). Zwolnij miejsce albo wybierz inny folder wyjściowy.")
        else:
            msg = (f"Not enough disk space: about {need_mb:.0f} MB needed, {free_mb:.0f} MB free "
                   f"({folder}). Free some space or choose another output folder.")
        raise InsufficientDiskSpaceError(msg)
    return estimate
