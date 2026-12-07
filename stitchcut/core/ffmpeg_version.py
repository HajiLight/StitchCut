"""The version of the FFmpeg the program runs, read from the first line of ``ffmpeg -version``.

StitchCut needs FFmpeg 7.0 or newer: a merge of very many files gives FFmpeg its filter
graph as ``-/filter_complex <file>`` (see ``ffmpeg_builder``), a form of option that
FFmpeg 7.0 introduced ("ffmpeg CLI options may now be used as -/opt <path>", Changelog of
version 7.0).

A version that cannot be read (a build from the development tree, "ffmpeg version
N-118000-g...", or a program that is not FFmpeg) is let through with a warning in the log:
only a version known to be too old stops a task.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import re
import shutil
import subprocess

from stitchcut.core.process_utils import run_process

logger = logging.getLogger(__name__)

MINIMUM_FFMPEG_VERSION: tuple[int, int] = (7, 0)

# "ffmpeg version 9.0.2-full_build-www.gyan.dev Copyright ...", "ffmpeg version n7.1.1-12-g...",
# "ffmpeg version 4.4.2-0ubuntu0.22.04.1 ...", "ffmpeg version 7.1 Copyright ...".
_VERSION_LINE = re.compile(r"^ffmpeg version n?(\d+)\.(\d+)(?:\.(\d+))?(?![\d.])", re.IGNORECASE)

_TOO_OLD = {
    "pl": (
        "Ten FFmpeg ma wersję {0}, a StitchCut potrzebuje FFmpeg {1} lub nowszego, więc nic nie zostało uruchomione. "
        "Zainstaluj nowszy FFmpeg ('winget install Gyan.FFmpeg --source winget') albo wskaż jego plik w Ustawieniach."
    ),
    "en": (
        "This FFmpeg is version {0}, and StitchCut needs FFmpeg {1} or newer, so nothing was started. "
        "Install a newer FFmpeg ('winget install Gyan.FFmpeg --source winget') or set its path in Settings."
    ),
}

# Key: the executable and its size and time of change, so a replaced file is read again.
_VERSION_CACHE: dict[tuple[str, int, int], tuple[int, ...] | None] = {}


class FFmpegTooOldError(RuntimeError):
    """The FFmpeg set for the tasks is older than ``MINIMUM_FFMPEG_VERSION``."""

    def __init__(self, version: tuple[int, ...], language: str | None = None) -> None:
        if language is None:
            from stitchcut.i18n.catalog import get_application_language
            language = get_application_language()
        self.version = version
        super().__init__(too_old_sentence(version, language))


def format_version(version: tuple[int, ...]) -> str:
    return ".".join(str(part) for part in version)


def minimum_version_text() -> str:
    return format_version(MINIMUM_FFMPEG_VERSION)


def too_old_sentence(version: tuple[int, ...], language: str) -> str:
    text = _TOO_OLD["pl" if language == "pl" else "en"]
    return text.format(format_version(version), minimum_version_text())


def parse_ffmpeg_version(version_output: str) -> tuple[int, ...] | None:
    """The release number from the output of ``ffmpeg -version``; None when it has none."""
    first_line = version_output.lstrip().splitlines()[0] if version_output.strip() else ""
    match = _VERSION_LINE.match(first_line)
    if match is None:
        return None
    return tuple(int(part) for part in match.groups() if part is not None)


def is_too_old(version: tuple[int, ...] | None) -> bool:
    return version is not None and version[:2] < MINIMUM_FFMPEG_VERSION


def read_ffmpeg_version(ffmpeg_bin: str) -> tuple[int, ...] | None:
    """Runs ``ffmpeg -version`` once per executable; None when the version cannot be read."""
    found = shutil.which(ffmpeg_bin) or (ffmpeg_bin if Path(ffmpeg_bin).is_file() else None)
    if found is None:
        return None
    try:
        stat = os.stat(found)
    except OSError:
        return None
    key = (os.path.normcase(os.path.abspath(found)), stat.st_size, stat.st_mtime_ns)
    if key in _VERSION_CACHE:
        return _VERSION_CACHE[key]
    try:
        result = run_process(
            [found, "-version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.warning("Could not read the version of %s: %s", found, e)
        return None
    version = parse_ffmpeg_version(result.stdout or "") if result.returncode == 0 else None
    if version is None:
        first = (result.stdout or "").strip().splitlines()[:1]
        logger.warning(
            "The version of %s could not be read (exit code %s, first line %r); StitchCut needs FFmpeg %s or newer.",
            found, result.returncode, first[0] if first else "", minimum_version_text(),
        )
    _VERSION_CACHE[key] = version
    return version


def check_ffmpeg_version(ffmpeg_bin: str) -> None:
    """Raises ``FFmpegTooOldError`` when the FFmpeg is known to be too old; else returns."""
    version = read_ffmpeg_version(ffmpeg_bin)
    if is_too_old(version):
        raise FFmpegTooOldError(version)
